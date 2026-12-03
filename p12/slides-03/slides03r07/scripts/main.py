#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-robust 的确定性编排入口（纯 Python 标准库）。

按「先骨架、后增量」原则驱动：init 阶段即落盘一份合法的 partial result.json，
之后 evidence / validate / finalize 只做增量填充；任何一步失败都保留已落盘的部分结果。
所有阶段函数都不抛异常，返回 exit code 语义：0=成功，1=失败但已尽力落盘。

典型调用（脚本路径一律相对 Skill 根目录）：
  python scripts/main.py --input /input --output /app/output --work /app/work
  python scripts/main.py --phase init      --input /input --output /app/output --work /app/work
  python scripts/main.py --phase evidence  --input /input --output /app/output --work /app/work --claims /app/work/claims.json
  python scripts/main.py --phase validate  --input /input --output /app/output --work /app/work \
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png
  python scripts/main.py --phase finalize  --input /input --output /app/output --work /app/work

重复运行幂等：各阶段只重算自己负责的字段，未知键保留，change_log 去重追加。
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
    "evidence_map": {"schema": "evidence-map/v2", "pages": []},
    "render_record": {
        "source_files": [], "template_file": None, "layouts_used": [],
        "fonts": [], "exports": [], "integrity": None, "media": [],
        "checks": [],
    },
}
LIST_KEYS = ("sources", "uncertainty", "pending_human", "errors",
             "degradations", "change_log")


# --------------------------------------------------------------------------- #
# 结果读写与幂等合并
# --------------------------------------------------------------------------- #
def _load_result(output: str) -> dict:
    obj, _ = core.read_json_robust(os.path.join(output, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output: str, obj: dict) -> str:
    return core.write_json(os.path.join(output, "result.json"), obj)


def _state(args) -> dict:
    obj, _ = core.read_json_robust(os.path.join(args.work, "state.json"))
    return obj if isinstance(obj, dict) else {}


def _mark(args, phase: str) -> None:
    st = _state(args)
    order = st.setdefault("phase_order", [])
    if phase not in order:
        order.append(phase)
    st.setdefault("phases", {})
    st["phases"][phase] = core.now_iso()
    core.write_json(os.path.join(args.work, "state.json"), st)


def _log_change(result: dict, phase: str, detail: str, status=None) -> None:
    items = result.setdefault("change_log", [])
    entry = {"at": core.now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    if items and items[-1].get("phase") == phase and items[-1].get("detail") == detail:
        return  # 幂等：相同阶段重复运行不重复记账
    items.append(entry)


def _merge_list(dst, src) -> list:
    out = list(dst or [])
    for item in src or []:
        if item not in out:
            out.append(item)
    return out


def _append_unique(dst, key, item) -> None:
    """把 dict 项去重追加到 result 的列表字段。"""
    items = dst.setdefault(key, [])
    if item not in items:
        items.append(item)


def _ensure_skeleton(result: dict, contract: dict) -> None:
    """按题目 output_contract 或规范三字段补齐骨架；未知键不动。"""
    if not contract:
        contract = json.loads(json.dumps(CANONICAL))
    for key in contract:
        if key not in result:
            result[key] = None
    for key, skeleton in CANONICAL.items():
        if result.get(key) is None:
            result[key] = json.loads(json.dumps(skeleton))
        elif key in ("evidence_map", "render_record") and isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)
        elif key == "presentation" and isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)
    result.setdefault("sources", [])
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("errors", [])
    result.setdefault("degradations", [])
    result.setdefault("change_log", [])


# --------------------------------------------------------------------------- #
# 阶段实现
# --------------------------------------------------------------------------- #
def phase_init(args) -> int:
    """落盘 partial 结果骨架 + 输入清单。永远先写一份合法 result.json。"""
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)

    inv = core.discover_input(args.input)
    result.setdefault("runtime", {})
    result["runtime"]["started_at"] = result["runtime"].get("started_at") or core.now_iso()

    contract = {}
    case_obj = None
    if inv.get("case_json"):
        case_obj, cerr = core.read_json_robust(inv["case_json"])
        if isinstance(case_obj, dict):
            if cerr:
                _append_unique(result, "degradations",
                               {"code": "json_repaired", "detail": "%s: %s" % (inv["case_json"], cerr)})
            oc = case_obj.get("output_contract")
            if isinstance(oc, dict):
                contract = oc
        else:
            _append_unique(result, "errors",
                           {"code": "bad_case_json", "detail": "%s: %s" % (inv["case_json"], cerr or "无法解析")})
            _append_unique(result, "degradations",
                           {"code": "bad_case_json", "detail": "沿用规范契约继续处理"})

    result.setdefault("case_id", core.extract_case_id(case_obj, inv.get("task_md")))
    result.setdefault("status", "in_progress")
    _ensure_skeleton(result, contract)

    # sources：case.json / task.md / 材料，材料带 size 与读取错误。
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    for m in inv["materials"]:
        src = {"rel": m["rel"], "path": m["path"], "kind": m["kind"], "size_bytes": m.get("size_bytes")}
        if m.get("error"):
            src["error"] = m["error"]
        sources.append(src)
    result["sources"] = sources

    # 缺输入文件：记录缺口并降 status，但骨架照常落盘。
    missing = [k for k in ("case_json", "task_md") if not inv.get(k)]
    for k in missing:
        _append_unique(result, "errors", {"code": "missing_input", "detail": k})
    if missing:
        result["status"] = "insufficient_evidence" if not inv.get("case_json") and not inv.get("task_md") else "partial"

    _log_change(result, "init", "落盘 result.json 骨架 + input_inventory.json")
    err = _save_result(args.output, result)
    if err:
        _append_unique(result, "errors", {"code": "result_write_failed", "detail": err})
    inv_path = os.path.join(args.work, "input_inventory.json")
    inv_err = core.write_json(inv_path, {"case_id": result.get("case_id"),
                                         "contract_keys": sorted(contract) or sorted(CANONICAL),
                                         "materials": inv["materials"], "errors": inv["errors"]})
    if inv_err:
        _append_unique(result, "errors", {"code": "inventory_write_failed", "detail": inv_err})
        _save_result(args.output, result)
    _mark(args, "init")
    return 0


def phase_evidence(args) -> int:
    """把 claims.json 中每条 claim 定位到提取文本，生成 evidence_map 并入 result。"""
    result = _load_result(args.output)
    if not result:
        result = {"case_id": "unknown_case", "status": "in_progress"}
        _ensure_skeleton(result, {})

    claims_path = args.claims or os.path.join(args.work, "claims.json")
    claims, cerr = core.read_json_robust(claims_path)
    if not isinstance(claims, dict):
        _append_unique(result, "degradations",
                       {"code": "claims_missing_or_bad", "detail": "%s: %s" % (claims_path, cerr or "无法解析")})
        result.setdefault("evidence_map", json.loads(json.dumps(CANONICAL["evidence_map"])))
        _log_change(result, "evidence", "无 claims.json，evidence_map 保持空骨架", "partial")
        _save_result(args.output, result)
        _mark(args, "evidence")
        return 0

    extracted = os.path.join(args.work, "extracted")
    pages_out = []
    for page in claims.get("pages", []) or []:
        page_out = {"page_index": page.get("page_index"), "page_title": page.get("page_title", ""), "claims": []}
        for claim in page.get("claims", []) or []:
            located = core.locate_in_texts(extracted, claim)
            status = claim.get("status", "pending")
            if located["matcher"] == "not_found":
                located["status"] = "pending_human"
            elif not located["verbatim"]:
                located["status"] = "fuzzy"
            else:
                located["status"] = claim.get("status") or "verified"
            page_out["claims"].append({
                "claim_id": claim.get("claim_id"),
                "claim": claim.get("claim"),
                "type": claim.get("type"),
                "status": located.pop("status", status),
                "evidence": [located],
            })
        pages_out.append(page_out)

    emap = result.get("evidence_map") or {}
    emap["schema"] = "evidence-map/v2"
    emap["pages"] = pages_out
    result["evidence_map"] = emap
    pending = sum(1 for p in pages_out for c in p["claims"] if c["status"] == "pending_human")
    if pending:
        _append_unique(result, "uncertainty",
                       {"code": "pending_quotes", "detail": "%d 条 quote 未定位，需人工核对" % pending})
    _log_change(result, "evidence", "生成 evidence_map（schema v2，claim 级 + evidence 级）")
    _save_result(args.output, result)
    _mark(args, "evidence")
    return 0


def phase_validate(args) -> int:
    """校验产物：pptx 结构、PDF/PNG 魔数、溢出启发式；全部写入 render_record.checks。"""
    result = _load_result(args.output)
    if not result:
        result = {"case_id": "unknown_case", "status": "in_progress"}
        _ensure_skeleton(result, {})

    rr = result.setdefault("render_record", json.loads(json.dumps(CANONICAL["render_record"])))
    checks = rr.setdefault("checks", [])
    integrity = {}

    # pptx 结构（母版/版式/占位符继承关系）
    pptx = getattr(args, "pptx", None)
    if pptx:
        struct = core.pptx_structure(pptx)
        integrity["pptx"] = {
            "path": pptx, "ok": struct.get("ok"), "error": struct.get("error"),
            "slide_count": struct.get("slide_count"),
            "slide_size": struct.get("slide_size"),
            "masters": struct.get("masters"), "layouts": struct.get("layouts"),
        }
        checks.append({"check": "pptx_structure", "ok": struct.get("ok"),
                       "slide_count": struct.get("slide_count"), "error": struct.get("error")})
        if struct.get("ok"):
            rr["layout_map"] = struct.get("slides")
            rr.setdefault("layouts_used", [])
            for s in struct.get("slides", []):
                if s.get("layout") and s["layout"] not in rr["layouts_used"]:
                    rr["layouts_used"].append(s["layout"])
        else:
            _append_unique(result, "degradations", {"code": "pptx_structure_check_failed", "detail": struct.get("error")})
    else:
        _append_unique(result, "degradations", {"code": "pptx_missing", "detail": "validate 未提供 --pptx"})

    # PDF/PNG 魔数
    exports = []
    pdf = getattr(args, "pdf", None)
    if pdf:
        r = core.is_pdf(pdf)
        checks.append({"check": "pdf_magic", "ok": r["ok"], "error": r["error"], "path": pdf})
        exports.append({"kind": "pdf", "path": pdf, "ok": r["ok"]})
        if not r["ok"]:
            _append_unique(result, "degradations", {"code": "pdf_bad_or_missing", "detail": r["error"]})
    for png in (getattr(args, "png", None) or []):
        r = core.is_png(png)
        checks.append({"check": "png_magic", "ok": r["ok"], "error": r["error"], "path": png})
        exports.append({"kind": "png", "path": png, "ok": r["ok"]})
        if not r["ok"]:
            _append_unique(result, "degradations", {"code": "png_bad_or_missing", "detail": r["error"]})
    rr["exports"] = exports
    rr["integrity"] = integrity

    # 溢出启发式（若 result 里记录了文本框约束）
    for plan in (result.get("presentation", {}).get("page_plan") or []):
        box = plan.get("text_box")
        if isinstance(box, dict) and box.get("cx_emu") and box.get("cy_emu"):
            est = core.estimate_overflow(plan.get("body_text") or "", box["cx_emu"],
                                         box["cy_emu"], box.get("font_pt") or 18)
            checks.append({"check": "overflow_heuristic", "page": plan.get("index"),
                           "ok": not est.get("overflow"), "detail": est.get("detail"),
                           "error": est.get("error")})
            if est.get("overflow"):
                _append_unique(result, "uncertainty",
                               {"code": "possible_overflow", "page": plan.get("index"), "detail": est.get("detail")})

    result["render_record"] = rr
    _log_change(result, "validate", "结构/魔数/溢出启发式校验完成")
    _save_result(args.output, result)
    _mark(args, "validate")
    return 0


def phase_finalize(args) -> int:
    """收口：按检查结果定 status，落 change_log，保证所有字段非空。"""
    result = _load_result(args.output)
    if not result:
        result = {"case_id": "unknown_case"}
        _ensure_skeleton(result, {})

    errors = result.get("errors") or []
    deg = result.get("degradations") or []
    status = result.get("status")
    if status in (None, "in_progress"):
        if errors and not deg:
            status = "failed"
        elif deg or (result.get("uncertainty")):
            status = "partial"
        else:
            status = "ok"
        result["status"] = status

    result["runtime"]["finished_at"] = core.now_iso()
    _mark(args, "finalize")
    result["runtime"]["phase_order"] = list(_state(args).get("phase_order") or [])
    _log_change(result, "finalize", "收口 status=%s" % status, status)
    err = _save_result(args.output, result)
    if err:
        _append_unique(result, "errors", {"code": "finalize_write_failed", "detail": err})
        return 1
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _pairs_to_list(s: str):
    """--png 支持单个路径或以逗号/空格分隔的多个路径。"""
    if not s:
        return []
    parts = s.replace(",", " ").split()
    return [p for p in parts if p]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="academic-slides-robust 编排入口")
    p.add_argument("--phase", choices=("init", "evidence", "validate", "finalize", "all"),
                   default="all", help="要执行的阶段；all 按 init→evidence→validate→finalize 顺序")
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--claims", default=None, help="claims.json 路径（evidence 阶段用）")
    p.add_argument("--pptx", default=None)
    p.add_argument("--pdf", default=None)
    p.add_argument("--png", default=None, help="单个或多个 PNG 路径，逗号/空格分隔")
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.png = _pairs_to_list(args.png) if isinstance(getattr(args, "png", None), str) else (args.png or [])

    phases = ("init", "evidence", "validate", "finalize") if args.phase == "all" else (args.phase,)
    rc = 0
    for ph in phases:
        try:
            handler = {"init": phase_init, "evidence": phase_evidence,
                       "validate": phase_validate, "finalize": phase_finalize}[ph]
            rc = handler(args) or rc
        except Exception as exc:  # noqa: BLE001 —— 鲁棒性要求：任何异常不中断
            result = _load_result(args.output)
            if not result:
                result = {"case_id": "unknown_case"}
                _ensure_skeleton(result, {})
            _append_unique(result, "errors", {"code": "phase_crash", "phase": ph, "detail": repr(exc)})
            _append_unique(result, "degradations", {"code": "phase_crash", "phase": ph, "detail": repr(exc)})
            result.setdefault("runtime", {})["last_error"] = repr(exc)
            _save_result(args.output, result)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
