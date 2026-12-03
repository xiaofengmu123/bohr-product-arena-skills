#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-limitation-aware 的确定性编排入口（纯 Python 标准库）。

按「先骨架、后增量」原则驱动：init 阶段即落盘一版合法的 partial result.json，
之后 evidence / validate / finalize 只做增量填充；任何一步异常都保留已落盘的部分结果。

典型调用（脚本路径一律相对 Skill 根目录）：
  python scripts/main.py --help
  python scripts/main.py --phase init     --input /input --output /app/output --work /app/work
  python scripts/main.py --phase evidence --input /input --output /app/output --work /app/work
  python scripts/main.py --phase validate --input /input --output /app/output --work /app/work \\
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png
  python scripts/main.py --phase finalize --input /input --output /app/output --work /app/work

重复运行幂等：各阶段只重算自己负责的字段，未知键保留，change_log 去重追加。
退出码：0=成功；1=失败但已尽力落盘部分结果；2=参数用法错误。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402

# 规范契约骨架；若 case.json 自带 output_contract，则以其键为准并补齐。
CANONICAL = {
    "presentation": {
        "pptx_path": None, "pdf_path": None, "png_paths": [],
        "slide_count": None, "page_plan": [],
    },
    "evidence_map": {"schema": core.EVIDENCE_SCHEMA, "pages": []},
    "render_record": {
        "source_files": [], "template_file": None, "layouts_used": [],
        "fonts": [], "exports": [], "integrity": None, "media": [],
        "checks": [],
    },
}
TOP_LEVEL = ("case_id", "status", "sources", "uncertainty", "pending_human",
             "limitations", "errors", "degradations", "change_log", "runtime",
             "fabrication_guard")
LIST_KEYS = ("sources", "uncertainty", "pending_human", "limitations",
             "errors", "degradations", "change_log")


def _load_result(output: str) -> dict:
    obj, _err = core.read_json_robust(os.path.join(output, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output: str, obj: dict) -> None:
    # 内部键不落盘
    obj.pop("_contract_keys", None)
    core.write_json(os.path.join(output, "result.json"), obj)


def _load_state(work: str) -> dict:
    obj, _ = core.read_json_robust(os.path.join(work, "state.json"))
    return obj if isinstance(obj, dict) else {}


def _save_state(work: str, st: dict) -> None:
    core.write_json(os.path.join(work, "state.json"), st)


def _mark(work: str, phase: str) -> None:
    st = _load_state(work)
    st.setdefault("phases", {})
    st["phases"][phase] = core.now_iso()
    _save_state(work, st)


def _log_change(result: dict, phase: str, detail: str, status=None) -> None:
    items = result.setdefault("change_log", [])
    entry = {"at": core.now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    if items and items[-1].get("phase") == phase and items[-1].get("detail") == detail:
        return  # 幂等：相同阶段重复运行不重复记账
    items.append(entry)


def _merge_list(dst: list, src: list) -> list:
    out = list(dst or [])
    for item in src or []:
        if item not in out:
            out.append(item)
    return out


def _case_id(inv: dict) -> str:
    if inv.get("case_json"):
        obj, _ = core.read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            for k in ("case_id", "id", "armiId", "challenge_id"):
                if obj.get(k):
                    return str(obj[k])
    if inv.get("task_md"):
        text, _ = core.read_text_robust(inv["task_md"])
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


# --------------------------------------------------------------------------- #
# init：先落骨架，后增量
# --------------------------------------------------------------------------- #
def phase_init(args) -> dict:
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    case_id = _case_id(inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    result.setdefault("runtime", {})
    result["runtime"]["started_at"] = result["runtime"].get("started_at") or core.now_iso()
    result.setdefault("change_log", [])

    # 契约：case.json 的 output_contract 优先，否则用规范三字段。
    contract = {}
    case_obj = None
    if inv.get("case_json"):
        case_obj, cerr = core.read_json_robust(inv["case_json"])
        if isinstance(case_obj, dict):
            oc = case_obj.get("output_contract")
            if isinstance(oc, dict) and oc:
                contract = oc
            result["_contract_keys"] = sorted(list(contract.keys())) if contract \
                else sorted(list(CANONICAL.keys()))
        else:
            result.setdefault("errors", []).append(
                {"code": "bad_case_json",
                 "detail": "%s: %s" % (inv["case_json"], cerr or "无法解析")})
            result.setdefault("degradations", []).append(
                {"code": "bad_case_json", "detail": "沿用规范契约继续处理"})
            result["_contract_keys"] = sorted(list(CANONICAL.keys()))
    if not contract:
        contract = json.loads(json.dumps(CANONICAL))
        result["_contract_keys"] = sorted(list(CANONICAL.keys()))

    # 回填契约键：不改名、不删未知键；缺值给 None/[]。
    for key in contract:
        if key not in result:
            result[key] = None

    # 规范三字段补齐（值为 null 时填骨架），保留题目契约未知键不动。
    for key, skeleton in CANONICAL.items():
        if result.get(key) is None:
            result[key] = json.loads(json.dumps(skeleton))
        elif key in ("evidence_map", "render_record") and isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)
        elif key == "presentation" and isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)

    # sources：真实输入文件清单
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    sources += [{"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                 "size_bytes": m["size_bytes"]} for m in inv["materials"]]
    result["sources"] = sources

    # 空输入诚实标注：不编造材料
    if not inv.get("case_json") and not inv.get("task_md") and not inv["materials"]:
        core.add_limitation(result, "no_input", "blocking", "global",
                            "输入目录未发现 case.json / task.md / 材料文件",
                            "核对 /input 挂载与文件权限")
        result["status"] = "insufficient_evidence"

    # 记录模板文件（若有）
    templates = [m for m in inv["materials"] if m["kind"] == "template"]
    result.setdefault("render_record", {})["template_file"] = templates[0]["rel"] if templates else None

    core.write_json(os.path.join(args.work, "input_inventory.json"), inv)
    _mark(args.work, "init")
    _log_change(result, "init", "落盘结果骨架，case_id=%s，材料=%d 个" % (case_id, len(inv["materials"])))
    return result


# --------------------------------------------------------------------------- #
# evidence：从提取文本生成页级证据映射
# --------------------------------------------------------------------------- #
def phase_evidence(args) -> dict:
    result = _load_result(args.output)
    inv_path = os.path.join(args.work, "input_inventory.json")
    inv, _ = core.read_json_robust(inv_path)
    if not isinstance(inv, dict):
        inv = core.discover_input(args.input)

    # 读取页面计划（若存在）与提取文本
    plan, _ = core.read_json_robust(os.path.join(args.work, "page_plan.json"))
    pages = (plan or {}).get("pages", []) if isinstance(plan, dict) else []

    extracted_dir = os.path.join(args.work, "extracted")
    texts = {}
    for fp in glob.glob(os.path.join(extracted_dir, "*.txt")):
        text, _ = core.read_text_robust(fp)
        texts[os.path.basename(fp)] = text
    if not texts:
        # 直接从材料里的 txt/md 文本兜底
        for m in (inv or {}).get("materials", []) if isinstance(inv, dict) else []:
            if m.get("kind") in ("text", "markdown"):
                text, _ = core.read_text_robust(m["path"])
                texts[os.path.basename(m["path"])] = text

    ev_pages = []
    for p in pages:
        claims = []
        for c in p.get("claims", []):
            quote = c.get("quote")
            source = c.get("source") or c.get("locator", {}).get("source")
            target_text = None
            if source and source in texts:
                target_text = texts[source]
            elif len(texts) == 1:
                target_text = next(iter(texts.values()))
            elif texts:
                # 全量拼接兜底定位
                target_text = "\n\n".join(texts.values())
            ev = core.locate_quote(target_text or "", quote, source=source,
                                   page=c.get("page"))
            claims.append({
                "claim_id": c.get("claim_id", "claim-%d-%d" % (p.get("index", 0), len(claims) + 1)),
                "claim": c.get("claim"),
                "type": c.get("type"),
                "status": "verified" if ev["disposition"] == "verified"
                          else ("weakened" if ev["disposition"] == "weakened"
                                else "pending_human"),
                "evidence": [ev],
            })
            if ev["disposition"] == "pending_human":
                core.add_pending_human(
                    result, "quote_unlocated", "page:%d" % (p.get("index", 0)),
                    "claim=%s 未定位到逐字 quote，留空待人工，不编造" % c.get("claim_id"))
        ev_pages.append({
            "page_index": p.get("index"),
            "page_title": p.get("title"),
            "claims": claims,
        })

    emap = result.setdefault("evidence_map", {})
    emap["schema"] = core.EVIDENCE_SCHEMA
    if ev_pages:
        emap["pages"] = ev_pages

    _mark(args.work, "evidence")
    _log_change(result, "evidence", "生成 evidence_map，页数=%d" % len(ev_pages))
    return result


# --------------------------------------------------------------------------- #
# validate：文件体检与渲染核对
# --------------------------------------------------------------------------- #
def phase_validate(args) -> dict:
    result = _load_result(args.output)
    rr = result.setdefault("render_record", {})
    checks = rr.setdefault("checks", [])

    # 导出件魔数检查
    exports = []
    for label, path in (("pptx", args.pptx), ("pdf", args.pdf)):
        if path:
            kind, err = core.magic_number(path)
            expected = label
            ok = (kind == expected)
            exports.append({"rel": label, "path": path, "kind": kind,
                            "magic_ok": ok, "error": err})
            if not ok:
                core.add_limitation(result, "bad_export_magic", "major", label,
                                    "导出件魔数不符：期望 %s，实得 %s，err=%s"
                                    % (expected, kind, err or "无"),
                                    "重新导出 %s 并复核" % label)
        else:
            exports.append({"rel": label, "path": None, "kind": None,
                            "magic_ok": False, "error": "path_not_provided"})
    for png in (args.png or []):
        kind, err = core.magic_number(png)
        ok = (kind == "png")
        exports.append({"rel": "png", "path": png, "kind": kind,
                        "magic_ok": ok, "error": err})
        if not ok:
            core.add_limitation(result, "bad_png_magic", "minor", "png",
                                "PNG 预览魔数不符：%s" % (err or kind),
                                "重新渲染该页 PNG")
    rr["exports"] = exports

    # pptx 结构检查
    if args.pptx and os.path.exists(args.pptx):
        report = core.inspect_pptx(args.pptx)
        rr["integrity"] = {
            "valid": report["valid"], "slide_count": report["slide_count"],
            "slide_layout_map": report["slides"],
            "media": report["media"], "themes": report["themes"],
            "master_relationship": report["master_relationship"],
            "error": report["error"],
        }
        rr["layouts_used"] = report["layouts_used"]
        rr["media"] = report["media"]
        if not report["valid"]:
            core.add_limitation(result, "pptx_invalid", "major", "global",
                                "pptx 结构检查未通过：%s" % (report["error"] or "无版式继承"),
                                "复核母版/版式关系后重新生成")
        for chk in report["checks"]:
            if chk not in checks:
                checks.append(chk)
        pres = result.setdefault("presentation", {})
        pres["slide_count"] = report["slide_count"] if report["slide_count"] else pres.get("slide_count")
        pres["pptx_path"] = args.pptx
    else:
        core.add_limitation(result, "pptx_missing", "major", "global",
                            "未提供或不存在 pptx 文件，无法做结构检查",
                            "先完成 pptx 生成再跑 validate")

    # 校验页数与计划一致性（启发式，不硬判）
    plan, _ = core.read_json_robust(os.path.join(args.work, "page_plan.json"))
    if isinstance(plan, dict) and isinstance(rr.get("integrity"), dict):
        planned = len(plan.get("pages", []))
        actual = rr["integrity"].get("slide_count") or 0
        if planned and actual and planned != actual:
            core.add_uncertainty(result, "page_count_mismatch", "global",
                                 "计划页数=%d，实际页数=%d，需人工核对" % (planned, actual))

    _mark(args.work, "validate")
    _log_change(result, "validate", "文件体检完成，exports=%d" % len(exports))
    return result


# --------------------------------------------------------------------------- #
# finalize：诚实 status + 守卫
# --------------------------------------------------------------------------- #
def phase_finalize(args) -> dict:
    result = _load_result(args.output)
    contract_keys = result.get("_contract_keys") or sorted(list(CANONICAL.keys()))

    # 记录源文件相对路径与 hash，供他人复跑核对
    rr = result.setdefault("render_record", {})
    sources = result.get("sources") or []
    source_files = []
    for s in sources:
        if s.get("path"):
            source_files.append({
                "rel": s.get("rel"), "path": s.get("path"),
                "kind": s.get("kind"),
                "sha256": core.file_sha256(s["path"]),
            })
    rr["source_files"] = source_files
    if args.pptx:
        rr["exports"] = [e for e in (rr.get("exports") or [])
                         if e.get("rel") != "pptx"]
        rr["exports"].append({"rel": "pptx", "path": args.pptx,
                              "kind": "pptx", "sha256": core.file_sha256(args.pptx)})

    result["status"] = core.derive_status(result)
    result["fabrication_guard"] = core.fabrication_guard(result, contract_keys)
    result["runtime"]["finished_at"] = core.now_iso()
    result["runtime"]["phase_order"] = sorted((_load_state(args.work).get("phases") or {}).keys())

    _mark(args.work, "finalize")
    _log_change(result, "finalize", "status=%s" % result["status"], status=result["status"])
    return result


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def build_parser():
    p = argparse.ArgumentParser(
        description="academic-slides-limitation-aware 分阶段编排",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--phase", choices=["init", "evidence", "validate", "finalize", "all"],
                   default="all")
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--pptx", default=None)
    p.add_argument("--pdf", default=None)
    p.add_argument("--png", nargs="*", default=None)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    order = (["init", "evidence", "validate", "finalize"]
             if args.phase == "all" else [args.phase])
    result = None
    for phase in order:
        try:
            if phase == "init":
                result = phase_init(args)
            elif phase == "evidence":
                result = phase_evidence(args)
            elif phase == "validate":
                result = phase_validate(args)
            elif phase == "finalize":
                result = phase_finalize(args)
            if result is not None:
                _save_result(args.output, result)
        except Exception as exc:  # noqa: BLE001 —— 尽力落盘，不崩进程
            obj = _load_result(args.output)
            obj.setdefault("errors", []).append(
                {"code": "phase_error", "phase": phase, "detail": repr(exc)})
            obj.setdefault("degradations", []).append(
                {"code": "phase_error", "phase": phase,
                 "detail": "阶段异常，已保留部分结果"})
            _log_change(obj, phase, "异常：%r" % exc)
            _save_result(args.output, obj)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
