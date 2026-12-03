#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-provenance 的确定性编排入口（纯 Python 标准库）。

原则：先骨架、后增量。init 阶段即落盘一份合法 partial result.json，之后
evidence / validate / finalize 只做增量填充；任何一步失败都保留已落盘部分结果。

典型调用（脚本路径一律相对 Skill 根目录）：
  python scripts/main.py --input /input --output /app/output --work /app/work
  python scripts/main.py --phase init     --input /input --output /app/output --work /app/work
  python scripts/main.py --phase evidence --input /input --output /app/output --work /app/work
  python scripts/main.py --phase validate --input /input --output /app/output --work /app/work \
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png
  python scripts/main.py --phase finalize --input /input --output /app/output --work /app/work

重复运行幂等：各阶段只重算自己负责的字段，未知键保留，change_log 去重追加。
退出码：0=成功（含诚实降级）；2=参数错误；1=已尽力落盘但出现异常。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402

# 三个契约字段的规范骨架；若 case.json 自带 output_contract，则以其键为准并补齐。
CANONICAL = {
    "presentation": {
        "pptx_path": None, "pdf_path": None, "png_paths": [],
        "slide_count": None, "page_plan": [],
    },
    "evidence_map": {"schema": "evidence-map/v2.1", "pages": []},
    "render_record": {
        "source_files": [], "template_file": None, "layouts_used": [],
        "fonts": [], "exports": [], "integrity": None, "media": [],
        "checks": [],
    },
}
# 列表型字段：重复运行追加去重，不覆盖。
LIST_KEYS = ("sources", "uncertainty", "pending_human", "errors",
             "degradations", "change_log")


def _load_result(output: str) -> dict:
    obj, _err = core.read_json_robust(os.path.join(output, "result.json"))
    return core.normalize_result_obj(obj)


def _save_result(output: str, obj: dict) -> str | None:
    return core.write_json(os.path.join(output, "result.json"), obj)


def _state(args) -> dict:
    obj, _ = core.read_json_robust(os.path.join(args.work, "state.json"))
    return core.normalize_result_obj(obj)


def _mark_phase(args, phase: str) -> None:
    st = _state(args)
    st.setdefault("phases", {})
    st["phases"][phase] = core.now_iso()
    core.write_json(os.path.join(args.work, "state.json"), st)


def _log_change(result: dict, phase: str, detail: str, status=None) -> None:
    items = result.setdefault("change_log", [])
    entry = {"at": core.now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    for it in items:
        if it.get("phase") == phase and it.get("detail") == detail:
            return  # 幂等：同阶段同内容不重复记账
    items.append(entry)


def _add_unique_item(result: dict, key: str, item) -> None:
    lst = result.setdefault(key, [])
    if item not in lst:
        lst.append(item)


def _has_code(items: list, code: str) -> bool:
    for it in items or []:
        if isinstance(it, dict) and it.get("code") == code:
            return True
    return False


def _find_one_glob(directory: str, *patterns: str):
    for pat in patterns:
        hit = core.find_one(directory, pat)
        if hit:
            return hit
    return None


# --------------------------------------------------------------------------- #
# 阶段实现
# --------------------------------------------------------------------------- #
def phase_init(args) -> dict:
    core.ensure_dir(args.work)
    core.ensure_dir(args.output)
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    case_id = core.extract_case_id(inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    result.setdefault("runtime", {})
    result["runtime"]["started_at"] = result["runtime"].get("started_at") or core.now_iso()

    # 契约：case.json 的 output_contract 优先，否则用规范三字段。
    contract = {}
    if inv.get("case_json"):
        oc, case_obj, cerr = core.read_case_contract(inv["case_json"])
        if case_obj is None and cerr:
            _add_unique_item(result, "errors",
                             {"code": "bad_case_json",
                              "detail": "%s: %s" % (inv["case_json"], cerr)})
            _add_unique_item(result, "degradations",
                             {"code": "bad_case_json", "detail": "沿用规范契约继续处理"})
        if oc is not None:
            contract = oc
    if not contract:
        contract = json.loads(json.dumps(CANONICAL))
    for key in contract:
        if key not in result:
            result[key] = None

    # 规范三字段补齐（null 填骨架），保留题目契约的未知键不动。
    for key, skeleton in CANONICAL.items():
        if not isinstance(result.get(key), dict):
            result[key] = json.loads(json.dumps(skeleton))
        else:
            core.fill_defaults(result[key], skeleton)

    # 页面骨架：若 presentation.page_plan 为空则预置空计划占位。
    pres = result.setdefault("presentation", {})
    pres.setdefault("page_plan", [])

    # sources
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"],
                        "kind": "data", "size_bytes": _size(inv["case_json"])})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"],
                        "kind": "markdown", "size_bytes": _size(inv["task_md"])})
    for m in inv["materials"]:
        sources.append({"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                        "size_bytes": m["size_bytes"]})
    result["sources"] = sources

    # 模板来源记录到 render_record.template_file（取第一个候选）
    rr = result.setdefault("render_record", {})
    if rr.get("template_file") is None and inv.get("templates"):
        rr["template_file"] = inv["templates"][0]["path"]

    # source_files 与 source 哈希（可复核）
    sf = []
    for s in sources:
        h = core.sha256_file(s["path"])
        sf.append({"rel": s["rel"], "path": s["path"], "sha256": h})
    rr["source_files"] = sf

    for k in ("uncertainty", "pending_human", "errors", "degradations"):
        result.setdefault(k, [])

    # 无任何输入来源时，诚实降级为 insufficient_evidence（不覆盖已有非空状态）。
    if not sources and result.get("status") in (None, "in_progress"):
        result["status"] = "insufficient_evidence"
        _add_unique_item(result, "uncertainty",
                         {"code": "no_input", "detail": "输入目录无可识别材料"})

    _log_change(result, "init", "落盘结果骨架并清点输入（材料 %d 项、模板 %d 项）"
                % (len(inv["materials"]), len(inv["templates"])))

    # 输入清单落盘到 work
    core.write_json(os.path.join(args.work, "input_inventory.json"), inv)

    _save_result(args.output, result)
    _mark_phase(args, "init")
    return result


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def phase_evidence(args) -> dict:
    """证据阶段：合并 work/evidence_map.json（或 work/page_plan.json 的 claim 引用），
    校验 schema v2.1，自动为有原文的 quote 计算 locator + score。"""
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)
    em = result.setdefault("evidence_map", {})
    em.setdefault("schema", "evidence-map/v2.1")
    pages = em.get("pages")
    if not isinstance(pages, list):
        pages = []
        em["pages"] = pages

    # 若 work/evidence_map.json 存在，则以其为增量来源（agent 语义产出）。
    candidate, _ = core.read_json_robust(os.path.join(args.work, "evidence_map.json"))
    cand_pages = candidate.get("pages", []) if isinstance(candidate, dict) else []

    # 若 work/page_plan.json 存在，则合并入 presentation.page_plan（agent 语义产出）。
    plan_candidate, _ = core.read_json_robust(os.path.join(args.work, "page_plan.json"))
    if isinstance(plan_candidate, list):
        pres = result.setdefault("presentation", {})
        plan = pres.get("page_plan")
        if not isinstance(plan, list):
            plan = []
        for item in plan_candidate:
            core.append_unique(plan, item)
        pres["page_plan"] = plan

    # 提取文本索引（work/extracted/*.txt），供 locator 计算。
    text_index = {}
    extracted_dir = os.path.join(args.work, "extracted")
    if os.path.isdir(extracted_dir):
        for fn in sorted(os.listdir(extracted_dir)):
            if not fn.lower().endswith(".txt"):
                continue
            p = os.path.join(extracted_dir, fn)
            txt, err = core.read_text_robust(p)
            if not err:
                text_index[fn] = txt

    merged = list(pages)
    for cp in cand_pages:
        merged.append(_normalize_page(cp, text_index))
    # 若没有候选，保留已有 pages 不动。
    if cand_pages:
        em["pages"] = merged

    # 从 sources 建立 source 名 -> 路径映射，用于 locator.source 归一。
    src_map = {}
    for s in result.get("sources", []):
        src_map[os.path.basename(s["path"])] = s["path"]

    for page in em["pages"]:
        for claim in page.get("claims", []):
            claim.setdefault("slide_refs", [page.get("page_index")])
            for ev in claim.get("evidence", []):
                loc = ev.setdefault("locator", {})
                loc.setdefault("source", "")
                # 若 quote 存在但未定位且原文可读，自动计算
                if ev.get("quote") and not ev.get("matcher"):
                    path = src_map.get(os.path.basename(loc.get("source", "")) or "")
                    if path and os.path.isfile(path):
                        auto = core.evidence_for_quote(path, ev["quote"])
                        ev.update(auto)
                    else:
                        ev.update({"matcher": "missing", "score": 0.0, "verbatim": False,
                                   "confidence": 0.0})

    _log_change(result, "evidence", "合并并校验 evidence_map（schema v2.1，%d 页）"
                % len(em["pages"]))
    core.write_json(os.path.join(args.work, "evidence_map.merged.json"), em)
    _save_result(args.output, result)
    _mark_phase(args, "evidence")
    return result


def _normalize_page(page: dict, text_index: dict) -> dict:
    """把 agent 给的 page 条目归一化为 schema v2.1 结构。"""
    p = {
        "page_index": page.get("page_index", page.get("index")),
        "page_title": page.get("page_title", page.get("title", "")),
        "claims": [],
    }
    for c in page.get("claims", []):
        claim = {
            "claim_id": c.get("claim_id", c.get("id", "")),
            "claim": c.get("claim", ""),
            "type": c.get("type", "finding"),
            "status": c.get("status", "pending_human"),
            "slide_refs": c.get("slide_refs", [p["page_index"]]),
            "evidence": [],
        }
        for ev in c.get("evidence", []):
            loc = ev.get("locator", {})
            quote = ev.get("quote", "")
            e = {
                "locator": {
                    "source": loc.get("source", ""),
                    "page": loc.get("page"),
                    "line_start": loc.get("line_start"),
                    "line_end": loc.get("line_end"),
                    "section": loc.get("section"),
                },
                "quote": quote,
                "verbatim": ev.get("verbatim", False),
                "confidence": ev.get("confidence", 0.0),
                "matcher": ev.get("matcher"),
                "score": ev.get("score", 0.0),
            }
            # 若 agent 未定位，尝试用 text_index 自动定位
            if quote and e["matcher"] is None:
                for fn, txt in text_index.items():
                    locres = core.locate_quote(txt, quote)
                    if locres["matcher"] != "missing":
                        e["locator"]["source"] = fn
                        e["locator"]["line_start"] = locres["line_start"]
                        e["locator"]["line_end"] = locres["line_end"]
                        e["verbatim"] = True
                        e["confidence"] = locres["score"]
                        e["matcher"] = locres["matcher"]
                        e["score"] = locres["score"]
                        break
            claim["evidence"].append(e)
        p["claims"].append(claim)
    return p


def phase_validate(args) -> dict:
    """校验阶段：pptx 结构、PDF/PNG 魔数、与 page_plan 一致性、溢出提示。"""
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)
    rr = result.setdefault("render_record", {})
    checks = rr.setdefault("checks", [])
    integrity = rr.get("integrity")
    if not isinstance(integrity, dict):
        integrity = {}
        rr["integrity"] = integrity

    pres = result.setdefault("presentation", {})
    pptx = args.pptx or rr.get("pptx_path") or pres.get("pptx_path")
    if pptx:
        info = core.inspect_pptx(pptx)
        integrity["pptx"] = info
        checks.append({"code": "pptx_structure", "detail": info.get("error") or "ok",
                       "slide_count": info.get("slide_count"),
                       "slide_layout_map": info.get("slide_layout_map")})
        if info.get("valid"):
            pres["slide_count"] = info.get("slide_count")
            pres["pptx_path"] = pptx
            if info.get("overflow_hints"):
                for hint in info["overflow_hints"]:
                    _add_unique_item(result, "uncertainty",
                                     {"code": "possible_overflow", "page": hint["slide"],
                                      "detail": "文本框可能溢出（估算比率 %.2f）" % hint["ratio"]})
    else:
        _add_unique_item(result, "uncertainty",
                         {"code": "no_pptx", "detail": "未提供 pptx 路径，跳过结构检查"})

    # PDF / PNG 魔数
    exports = rr.setdefault("exports", [])
    pdf = args.pdf or pres.get("pdf_path")
    if pdf:
        p = core.inspect_pdf(pdf)
        integrity["pdf"] = p
        checks.append({"code": "pdf_magic", "valid": p["valid"], "detail": p.get("path")})
        if p["valid"]:
            pres["pdf_path"] = pdf
            exports.append({"type": "pdf", "path": pdf})
    pngs = list(args.png) if args.png else list(pres.get("png_paths", []))
    for png in pngs:
        p = core.inspect_png(png)
        integrity.setdefault("pngs", []).append(p)
        checks.append({"code": "png_magic", "valid": p["valid"], "detail": png})
        if p["valid"]:
            pres.setdefault("png_paths", [])
            core.append_unique(pres["png_paths"], png)
            exports.append({"type": "png", "path": png})

    # 一致性：page_plan 页数与 pptx 页数
    plan = result.get("presentation", {}).get("page_plan", [])
    sc = result.get("presentation", {}).get("slide_count")
    if plan and sc is not None and sc != len(plan):
        _add_unique_item(result, "uncertainty",
                         {"code": "plan_slide_mismatch",
                          "detail": "page_plan %d 页 vs pptx %d 页" % (len(plan), sc)})

    rr["exports"] = exports
    _log_change(result, "validate", "pptx 结构/PDF/PNG 魔数/页数一致性校验")
    _save_result(args.output, result)
    _mark_phase(args, "validate")
    return result


def phase_finalize(args) -> dict:
    """收口阶段：按完整性设定诚实 status，确保字段齐全并写 final result.json。"""
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)
    status = _derive_status(result)
    result["status"] = status
    runtime = result.setdefault("runtime", {})
    runtime["finished_at"] = core.now_iso()
    runtime["phase_order"] = list((_state(args).get("phases") or {}).keys())

    # 证据缺口汇总
    gap_pages = 0
    for page in result.get("evidence_map", {}).get("pages", []):
        for claim in page.get("claims", []):
            if claim.get("status") == "pending_human" or not claim.get("evidence"):
                gap_pages += 1
    if gap_pages:
        _add_unique_item(result, "pending_human",
                         {"code": "evidence_gap",
                          "detail": "%d 条结论待人工核验或缺少 evidence" % gap_pages})

    _log_change(result, "finalize", "状态定级为 %s" % status, status=status)
    _save_result(args.output, result)
    _mark_phase(args, "finalize")
    return result


def _derive_status(result: dict) -> str:
    """诚实定级：缺证据/缺产物 → partial/failed；材料不足 → insufficient_evidence。"""
    pres = result.get("presentation", {})
    em = result.get("evidence_map", {})
    has_pptx = bool(pres.get("pptx_path"))
    has_pages = bool(em.get("pages"))
    has_plan = bool(pres.get("page_plan"))
    has_source = bool(result.get("sources"))
    errors = result.get("errors", [])
    if not has_source:
        return "insufficient_evidence"
    if errors and not has_pptx:
        return "input_error"
    if has_pptx and has_pages and has_plan:
        return "ok"
    if has_pptx or has_pages or has_plan:
        return "partial"
    return "failed"


# --------------------------------------------------------------------------- #
# 参数解析与分发
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="academic-slides-provenance 确定性编排（init/evidence/validate/finalize）")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    p.add_argument("--phase", default="init",
                   choices=["init", "evidence", "validate", "finalize"])
    p.add_argument("--pptx", default=None, help="validate 用：pptx 路径")
    p.add_argument("--pdf", default=None, help="validate 用：PDF 路径")
    p.add_argument("--png", action="append", default=None, help="validate 用：PNG 路径（可多次）")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.phase == "init":
            phase_init(args)
        elif args.phase == "evidence":
            phase_evidence(args)
        elif args.phase == "validate":
            phase_validate(args)
        elif args.phase == "finalize":
            phase_finalize(args)
        return 0
    except Exception as e:  # noqa: BLE001 —— 尽力落盘，不崩溃
        result = _load_result(args.output)
        if not result:
            result = {"case_id": "unknown_case", "status": "failed"}
        _add_unique_item(result, "errors",
                         {"code": "unexpected", "detail": "%s: %s"
                          % (args.phase, e)})
        result.setdefault("status", "failed")
        _log_change(result, args.phase, "异常: %s" % e, status="failed")
        _save_result(args.output, result)
        print("[main] %s 阶段异常，已尽力落盘部分结果: %s" % (args.phase, e),
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
