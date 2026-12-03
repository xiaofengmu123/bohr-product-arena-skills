#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-rubric 确定性编排入口（纯 Python 标准库）。

「先骨架、后增量」：init 即落盘一份合法的 partial result.json，之后
evidence / validate / finalize 只做增量填充；任何一步失败都保留已落盘的部分结果。
重复运行幂等：各阶段只重算自己负责的字段，未知键保留，change_log 去重追加。

调用（脚本路径相对 Skill 根目录）：
  python scripts/main.py --phase init --input /input --output /app/output --work /app/work
  python scripts/main.py --phase evidence ...
  python scripts/main.py --phase validate --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf
  python scripts/main.py --phase finalize ...
  python scripts/main.py ...   # 缺省 --phase all，依次执行 init→evidence→validate→finalize
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402

# 三个规范契约字段骨架；case.json 自带 output_contract 时以其键为准并补齐。
CANONICAL = {
    "presentation": {
        "pptx_path": None, "pdf_path": None, "png_paths": [],
        "slide_count": None, "page_plan": [],
    },
    "evidence_map": {"schema": "evidence-map/v2", "pages": []},
    "render_record": {
        "source_files": [], "template_file": None, "layouts_used": [],
        "fonts": [], "exports": [], "integrity": None, "media": [],
        "checks": [],
    },
}
LIST_KEYS = ("sources", "uncertainty", "pending_human", "errors",
             "degradations", "change_log")


def _load_result(output):
    obj, _ = core.read_json_robust(os.path.join(output, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output, obj):
    ok, err = core.write_json(os.path.join(output, "result.json"), obj)
    return ok, err


def _load_state(work):
    obj, _ = core.read_json_robust(os.path.join(work, "state.json"))
    return obj if isinstance(obj, dict) else {}


def _mark(work, phase):
    st = _load_state(work)
    st.setdefault("phases", {})
    st["phases"][phase] = core.now_iso()
    core.write_json(os.path.join(work, "state.json"), st)


def _log_change(result, phase, detail, status=None):
    items = result.setdefault("change_log", [])
    entry = {"at": core.now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    if items and items[-1].get("phase") == phase and items[-1].get("detail") == detail:
        return
    items.append(entry)


def _case_id(input_dir, inv):
    if inv.get("case_json"):
        obj, _ = core.read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            for k in ("case_id", "id", "armiId"):
                if obj.get(k):
                    return str(obj[k])
    if inv.get("task_md"):
        text, _ = core.read_text_robust(inv["task_md"])
        m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text or "")
        if m:
            return m.group(1)
    return "unknown_case"


def _find_glob(directory, pattern):
    hits = sorted(glob.glob(os.path.join(directory, pattern)))
    return hits


# ------------------------------------------------------------------ 阶段实现

def phase_init(args):
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    case_id = _case_id(args.input, inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    result.setdefault("runtime", {})
    result["runtime"].setdefault("started_at", core.now_iso())
    result["runtime"].setdefault("phase_order", [])

    # 契约：case.json 的 output_contract 优先，否则用规范三字段。
    contract = {}
    if inv.get("case_json"):
        case_obj, cerr = core.read_json_robust(inv["case_json"])
        if cerr is not None:
            _log_change(result, "init", "case.json 无法解析，沿用规范契约", "degraded")
            result.setdefault("errors", []).append(
                {"code": "bad_case_json", "detail": cerr})
            result.setdefault("degradations", []).append(
                {"code": "bad_case_json", "detail": "沿用规范契约继续处理"})
        elif isinstance(case_obj, dict):
            oc = case_obj.get("output_contract")
            if isinstance(oc, dict):
                contract = oc
    if not contract:
        contract = json.loads(json.dumps(CANONICAL))
    for key in contract:
        if key not in result:
            result[key] = None

    # 规范三字段补齐（值 None 时填骨架），保留题目契约未知键。
    for key, skeleton in CANONICAL.items():
        if result.get(key) is None:
            result[key] = json.loads(json.dumps(skeleton))
        elif isinstance(result.get(key), dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)

    # 列表字段统一初始化。
    for key in LIST_KEYS:
        result.setdefault(key, [])

    # sources：case.json / task.md 之外，其余材料按发现结果记录。
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    for m in inv["materials"]:
        rel = m["rel"]
        if rel.lower().endswith((".pptx", ".ppt", ".potx", ".pot", ".thmx")):
            kind = "template"
        elif rel.lower().endswith(".pdf"):
            kind = "paper"
        elif rel.lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".emf", ".wmf", ".gif")):
            kind = "figure"
        else:
            kind = "material"
        sources.append({"rel": rel, "path": m["path"], "kind": kind,
                        "size_bytes": m["size_bytes"]})
    result["sources"] = sources

    # 模板文件显式登记（命令行 --template 优先于自动发现）。
    if getattr(args, "template", None) and os.path.isfile(args.template):
        result["render_record"]["template_file"] = args.template
    elif inv["template_files"]:
        result["render_record"]["template_file"] = inv["template_files"][0]["path"]

    # 命令行 --page-plan 传入的页计划优先于 result 内已存在的值。
    if getattr(args, "page_plan", None) and os.path.isfile(args.page_plan):
        pp, _ = core.read_json_robust(args.page_plan)
        if isinstance(pp, list):
            result["presentation"]["page_plan"] = pp

    # 材料不足/缺模板，先记 degradation，不阻断。
    if not inv["materials"]:
        result.setdefault("degradations", []).append(
            {"code": "no_materials", "detail": "输入目录未发现任何材料文件"})
    elif not inv["template_files"]:
        result.setdefault("degradations", []).append(
            {"code": "no_template", "detail": "未发现 .pptx/.ppt 模板，后续套用将退化"})

    core.write_json(os.path.join(args.work, "input_inventory.json"), inv)
    _mark(args.work, "init")
    result["runtime"]["phase_order"] = list(
        dict.fromkeys(result["runtime"].get("phase_order", []) + ["init"]))
    _log_change(result, "init", "写入 partial 结果骨架与 input_inventory")
    return result


def phase_evidence(args):
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)

    pages = result.get("evidence_map", {}).get("pages", [])
    # 若有 Agent 已写的中间证据文件，优先合并（比骨架更完整）。
    inter = None
    candidate = os.path.join(args.work, "evidence_map.json")
    if os.path.isfile(candidate):
        inter, _ = core.read_json_robust(candidate)
    if isinstance(inter, dict) and isinstance(inter.get("pages"), list):
        pages = inter["pages"]

    # 若仍无页计划，从 result.presentation.page_plan 生成页级骨架（诚实留空）。
    if not pages:
        plan = result.get("presentation", {}).get("page_plan", [])
        pages = [{"page_index": p.get("index"), "page_title": p.get("title"),
                  "claims": []} for p in plan]

    # 收集全部提取文本用于逐字 quote 定位（按文件记录来源）。
    corpus = {}
    for txt in sorted(_find_glob(args.work, os.path.join("extracted", "*.txt"))):
        text, _ = core.read_text_robust(txt)
        if text:
            corpus[os.path.relpath(txt, args.work).replace("\\", "/")] = text

    def _locate_in_corpus(quote):
        for rel, text in corpus.items():
            loc = core.locate_quote(text, quote)
            if loc:
                loc["source"] = rel
                return loc
        return None

    # 逐条证据做 verbatim 定位，缺失标 pending_human，不编造。
    for page in pages:
        for claim in page.get("claims", []):
            for ev in claim.get("evidence", []):
                quote = ev.get("quote")
                if quote:
                    loc = _locate_in_corpus(quote)
                    ev["locator"] = loc or ev.get("locator") or {
                        "source": None, "line_start": None, "line_end": None}
                    ev["verbatim"] = bool(loc)
                    ev["confidence"] = ev.get("confidence") if loc else "pending_human"
                else:
                    ev["verbatim"] = False
                    ev["confidence"] = "pending_human"
                    ev.setdefault("locator", {"source": None})

    result["evidence_map"] = {"schema": "evidence-map/v2", "pages": pages}
    core.write_json(os.path.join(args.work, "evidence_map.merged.json"),
                    result["evidence_map"])
    _mark(args.work, "evidence")
    result["runtime"]["phase_order"] = list(
        dict.fromkeys(result["runtime"].get("phase_order", []) + ["evidence"]))
    _log_change(result, "evidence", "合并证据映射并逐字定位")
    return result


def phase_validate(args):
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)
    rr = result.setdefault("render_record", {})
    checks = rr.setdefault("checks", [])
    preset = result.setdefault("presentation", {})

    # 1) pptx 结构 + 继承关系。
    pptx = args.pptx or preset.get("pptx_path")
    if pptx:
        preset["pptx_path"] = pptx
        struct, err = core.pptx_structure(pptx)
        if struct:
            rr["integrity"] = {
                "file": pptx,
                "inheritance_ok": struct["inheritance_ok"],
                "slide_count": struct["slide_count"],
                "layout_count": struct["layout_count"],
                "master_count": struct["master_count"],
                "slide_layout_map": [
                    {"slide": sl["file"], "layout": sl["layout"]}
                    for sl in struct["slides"]],
            }
            preset["slide_count"] = struct["slide_count"]
            checks.append({"scope": "pptx", "ok": struct["inheritance_ok"],
                           "detail": "母版/版式/占位符继承关系可查"})
            # 2) layout 契约核对。
            contract_path = os.path.join(args.work, "layout_contract.json")
            contract = None
            if os.path.isfile(contract_path):
                contract, _ = core.read_json_robust(contract_path)
            if not isinstance(contract, list):
                contract = core.build_layout_contract(struct, preset.get("page_plan", []))
                core.write_json(contract_path, contract)
            lc_checks = core.check_layout_contract(struct, contract)
            rr["layouts_used"] = [
                {"index": c.get("index"), "layout": c.get("chosen_layout"),
                 "requested": c.get("requested_layout"), "fallback": c.get("fallback")}
                for c in contract]
            rr["checks"] = rr["checks"] + [{"scope": "layout_contract", "ok": c["match"],
                                            "detail": c["detail"], "slide": c["slide"]}
                                           for c in lc_checks]
            # 3) 每页文本溢出启发式（仅对 slide 文本做一次粗估，供人工复核）。
            full, slide_texts, _ = core.extract_pptx_text(pptx)
            rr["media"] = rr.get("media") or []
            for st in slide_texts:
                est = core.estimate_overflow(st["text"], 18, 24.0, 13.0)
                if est["overflow"]:
                    rr["media"].append({
                        "slide": st["slide"], "kind": "overflow_heuristic",
                        "ratio": est["ratio"], "est_lines": est["est_lines"],
                        "max_lines": est["max_lines"],
                        "detail": "文本可能溢出，请人工核对并降字号/分页"})
        else:
            checks.append({"scope": "pptx", "ok": False,
                           "detail": "pptx 结构解析失败：%s" % err})
            result.setdefault("errors", []).append(
                {"code": "pptx_parse", "detail": err})

    # 4) PDF / PNG 魔数检查。
    pdf = args.pdf or preset.get("pdf_path")
    if pdf:
        preset["pdf_path"] = pdf
        ok, kind, err = core.magic_check(pdf)
        checks.append({"scope": "pdf", "ok": ok, "detail": "%s: %s" % (kind, err or "ok")})
    for png in args.png or preset.get("png_paths", []):
        if png:
            ok, kind, err = core.magic_check(png)
            checks.append({"scope": "png", "ok": ok, "file": png,
                           "detail": "%s: %s" % (kind, err or "ok")})
    if not preset.get("png_paths") and args.png:
        preset["png_paths"] = list(args.png)

    _mark(args.work, "validate")
    result["runtime"]["phase_order"] = list(
        dict.fromkeys(result["runtime"].get("phase_order", []) + ["validate"]))
    _log_change(result, "validate", "pptx 结构/契约/渲染魔数检查")
    return result


def _final_status(result):
    has_material = any(s.get("kind") not in ("data", "markdown")
                       for s in result.get("sources", []))
    if not has_material:
        return "insufficient_evidence"
    if result.get("presentation", {}).get("pptx_path"):
        return "ok" if not result.get("errors") else "partial"
    return "partial"


def phase_finalize(args):
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)
    result["status"] = _final_status(result)
    result.setdefault("runtime", {})["finished_at"] = core.now_iso()
    result.setdefault("rubric_map", core.rubric_map())
    _mark(args.work, "finalize")
    result["runtime"]["phase_order"] = list(
        dict.fromkeys(result["runtime"].get("phase_order", []) + ["finalize"]))
    _log_change(result, "finalize", "收口：status=%s" % result["status"])
    return result


# ------------------------------------------------------------------ 编排

PHASES = {"init": phase_init, "evidence": phase_evidence,
          "validate": phase_validate, "finalize": phase_finalize}


def main(argv=None):
    ap = argparse.ArgumentParser(description="academic-slides-rubric 编排器")
    ap.add_argument("--phase", choices=["init", "evidence", "validate", "finalize", "all"],
                    default="all")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--pptx", default=None)
    ap.add_argument("--pdf", default=None)
    ap.add_argument("--png", nargs="*", default=None)
    ap.add_argument("--template", default=None)
    ap.add_argument("--page-plan", default=None)
    args = ap.parse_args(argv)

    order = ["init", "evidence", "validate", "finalize"] if args.phase == "all" else [args.phase]
    result = None
    exit_code = 0
    for ph in order:
        try:
            result = PHASES[ph](args)
        except Exception as e:
            exit_code = 1
            result = _load_result(args.output)
            if not result:
                result = {"case_id": "unknown_case", "status": "failed"}
            result.setdefault("errors", []).append(
                {"code": "phase_%s" % ph, "detail": "%s: %s" % (type(e).__name__, e)})
            _log_change(result, ph, "阶段异常，已尽力落盘部分结果", "failed")
        # 每阶段即时落盘：后一阶段读前一阶段产物，实现真正的增量改进。
        if result is not None:
            _save_result(args.output, result)
    if result is not None:
        # 打印精简状态，便于 Agent/Harness 读取退出语义。
        print(json.dumps({"case_id": result.get("case_id"),
                          "status": result.get("status"),
                          "pptx_path": result.get("presentation", {}).get("pptx_path")},
                         ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
