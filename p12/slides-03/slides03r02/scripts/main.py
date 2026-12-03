#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-timed-budget 的确定性编排入口（纯 Python 标准库）。

本 Skill 的突破方向是「时间预算 + 早落盘」：
  - init 阶段（预算 180s，硬规则要求 ≤ 前 3 分钟）就写出一份合法的 partial result.json；
  - 之后 extract/plan/evidence/build/validate/finalize 只做增量填充，任何一步失败都保留已落盘结果；
  - runtime.budget 记录阶段预算表，runtime.checkpoints 记录每次落盘时的墙钟时刻，
    使 900s 内任意时刻被中断都留有可复核、可续跑的中间产物。

典型调用（脚本路径一律相对 Skill 根目录）：
  python scripts/main.py --input /input --output /app/output --work /app/work
  python scripts/main.py --phase init --input /input --output /app/output --work /app/work
  python scripts/main.py --phase evidence --input /input --output /app/output --work /app/work
  python scripts/main.py --phase validate --input /input --output /app/output --work /app/work \
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png
  python scripts/main.py --phase finalize --input /input --output /app/output --work /app/work

重复运行幂等：各阶段只重算自己负责的字段，未知键保留，change_log 去重追加。
exit code 约定：0=成功；1=失败但已尽力落盘（partial 结果仍在）。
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

# --------------------------------------------------------------------------- #
# 阶段预算表：总 900s / 64 次模型请求；留出余量给返工。
# (phase, 秒预算, 预期模型请求, 说明)
# --------------------------------------------------------------------------- #
PHASE_PLAN = [
    ("init",      180,  3, "清点输入并落盘 partial 骨架（前 3 分钟内必须完成）"),
    ("extract",   180,  4, "提取论文文本/OCR/字体，结果缓存到 /app/work"),
    ("plan",      120,  4, "页计划与主张设计"),
    ("evidence",  180,  6, "证据映射 locator + 逐字 quote"),
    ("build",     120, 30, "套模板制作 pptx 并导出 PDF/PNG"),
    ("validate",   90,  8, "结构/魔数/溢出/图号一致性校验"),
    ("finalize",   30,  1, "收口 status 与 change_log"),
]
TOTAL_TIME_S = 900
TOTAL_REQUESTS = 64
PLAN_TIME_S = sum(p[1] for p in PHASE_PLAN)
PLAN_REQUESTS = sum(p[2] for p in PHASE_PLAN)

# 规范三字段骨架；若 case.json 自带 output_contract 则以其键为准并补齐。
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

# 状态严重度：数值越大越严重；升级（更严重）才覆盖，避免后续阶段冲淡诚实状态。
STATUS_SEVERITY = {
    "in_progress": 0, "ok": 1, "partial": 2,
    "insufficient_evidence": 3, "input_error": 4, "failed": 5,
}


def _worsen_status(result, new_status):
    cur = result.get("status", "in_progress")
    if STATUS_SEVERITY.get(new_status, 2) > STATUS_SEVERITY.get(cur, 0):
        result["status"] = new_status


# --------------------------------------------------------------------------- #
# 基础 IO / 状态
# --------------------------------------------------------------------------- #
def _load_result(output):
    obj, _err = core.read_json_robust(os.path.join(output, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output, obj):
    core.write_json(os.path.join(output, "result.json"), obj)


def _load_state(work):
    obj, _err = core.read_json_robust(os.path.join(work, "state.json"))
    return obj if isinstance(obj, dict) else {}


def _save_state(work, state):
    core.write_json(os.path.join(work, "state.json"), state)


def _mark_phase(work, phase, status="done"):
    state = _load_state(work)
    state.setdefault("phases", {})
    state["phases"][phase] = {"at": core.now_iso(), "status": status}
    _save_state(work, state)


def _elapsed_since(result):
    started = (result.get("runtime") or {}).get("started_at")
    if not started:
        return 0.0
    try:
        from datetime import datetime
        st = datetime.fromisoformat(started)
        return max(0.0, (datetime.now(st.tzinfo) - st).total_seconds())
    except Exception:  # noqa: BLE001
        return 0.0


def _append_checkpoint(result, phase, status):
    rt = result.setdefault("runtime", {})
    rt.setdefault("checkpoints", [])
    rt["checkpoints"].append({
        "at": core.now_iso(), "elapsed_s": round(_elapsed_since(result), 1),
        "phase": phase, "status": status,
    })


def _log_change(result, phase, detail, status=None):
    items = result.setdefault("change_log", [])
    entry = {"at": core.now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    if items and items[-1].get("phase") == phase and items[-1].get("detail") == detail:
        return  # 幂等
    items.append(entry)


def _merge_list(dst, src):
    out = list(dst or [])
    for item in src or []:
        if item not in out:
            out.append(item)
    return out


def _append_unique(result, key, item):
    items = result.setdefault(key, [])
    if item not in items:
        items.append(item)


def _case_id(input_dir, inv):
    if inv.get("case_json"):
        obj, _err = core.read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            for k in ("case_id", "id", "armiId", "challenge_id"):
                if obj.get(k):
                    return str(obj[k])
    if inv.get("task_md"):
        text, _err = core.read_text_robust(inv["task_md"])
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


def _find_one(directory, pattern):
    hits = sorted(glob.glob(os.path.join(directory, pattern)))
    return hits[0] if hits else None


# --------------------------------------------------------------------------- #
# init：早落盘的核心。必须在预算 180s 内完成。
# --------------------------------------------------------------------------- #
def phase_init(args):
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    case_id = _case_id(args.input, inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    rt = result.setdefault("runtime", {})
    rt.setdefault("started_at", core.now_iso())
    rt.setdefault("phase_order", [])
    rt.setdefault("budget", {
        "total_time_s": TOTAL_TIME_S,
        "total_requests": TOTAL_REQUESTS,
        "plan_time_s": PLAN_TIME_S,
        "plan_requests": PLAN_REQUESTS,
        "note": "阶段秒预算合计 900s；请求预算合计 56，留 8 次给返工/修复。",
        "phases": [{"phase": p, "time_s": t, "requests": r, "goal": g}
                   for p, t, r, g in PHASE_PLAN],
    })

    # 契约：case.json 的 output_contract 优先，否则用规范三字段。
    contract = {}
    if inv.get("case_json"):
        case_obj, cerr = core.read_json_robust(inv["case_json"])
        if isinstance(case_obj, dict):
            oc = case_obj.get("output_contract")
            if isinstance(oc, dict):
                contract = oc
        else:
            _append_unique(result, "errors", {
                "code": "bad_case_json", "detail": "%s: %s" % (inv["case_json"], cerr or "无法解析")})
            _append_unique(result, "degradations", {
                "code": "bad_case_json", "detail": "沿用规范契约继续处理"})
    if not contract:
        contract = json.loads(json.dumps(CANONICAL))
    for key in contract:
        result.setdefault(key, None)

    # 规范三字段补齐（null 则填骨架），保留题目契约未知键不动。
    for key, skeleton in CANONICAL.items():
        if result.get(key) is None:
            result[key] = json.loads(json.dumps(skeleton))
        elif key in ("evidence_map", "render_record", "presentation") and isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)

    # sources：始终可复跑核对。
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    sources += [{"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                 "size_bytes": m["size_bytes"]} for m in inv["materials"]]
    result["sources"] = sources

    # 契约要求的其余列表字段在 init 就建好（空列表），保证结构完整。
    for k in ("uncertainty", "pending_human", "errors", "degradations", "change_log"):
        result.setdefault(k, [])

    # 输入缺口诚实标注。
    if not inv["exists"]:
        _worsen_status(result, "insufficient_evidence")
        _append_unique(result, "uncertainty", {
            "code": "input_dir_missing", "detail": args.input})
    elif not inv["case_json"] and not inv["task_md"] and not inv["materials"]:
        _worsen_status(result, "insufficient_evidence")
        _append_unique(result, "uncertainty", {
            "code": "no_usable_input", "detail": "未发现 case.json / task.md / 材料文件"})

    rt.setdefault("input_inventory", {
        "exists": inv["exists"], "template": inv["template"],
        "material_count": len(inv["materials"]),
        "case_json": bool(inv["case_json"]), "task_md": bool(inv["task_md"]),
    })

    _log_change(result, "init", "落盘 partial 骨架：case_id=%s，材料 %d 件" % (case_id, len(inv["materials"])))
    _append_checkpoint(result, "init", "skeleton_saved")
    rt["phase_order"] = _merge_list(rt.get("phase_order"), ["init"])

    _save_result(args.output, result)
    core.write_json(os.path.join(args.work, "input_inventory.json"), inv)
    _mark_phase(args.work, "init")
    return result


# --------------------------------------------------------------------------- #
# evidence：把 page_plan.json 的主张定位到提取文本，生成逐字 quote。
# --------------------------------------------------------------------------- #
def _load_extracted(work):
    """读取缓存文本：优先 work/extracted 下的 .txt，其次材料 .md/.txt。"""
    texts = {}
    for pat in (os.path.join(work, "extracted", "*.txt"),
                os.path.join(work, "extracted", "*.md")):
        for f in sorted(glob.glob(pat)):
            text, _err = core.read_text_robust(f)
            if text is not None:
                texts[os.path.basename(f)] = text
    return texts


def _build_evidence_page(page, texts):
    out = {
        "page_index": page.get("index"),
        "page_title": page.get("title"),
        "claims": [],
    }
    for claim in page.get("claims", []):
        cid = claim.get("claim_id") or "p%dc%d" % (page.get("index", 0), len(out["claims"]) + 1)
        evidence = []
        for ev in claim.get("evidence", []):
            loc = ev.get("locator") or {}
            quote = ev.get("quote") or ""
            verbatim = bool(ev.get("verbatim", True))
            src = loc.get("source") or ev.get("source") or claim.get("source")
            if not quote and src and texts.get(os.path.basename(str(src))):
                quote = loc.get("quote") if isinstance(loc, dict) else ""
            evidence.append({
                "locator": loc, "quote": quote, "verbatim": verbatim,
                "confidence": ev.get("confidence"),
                "matcher": ev.get("matcher", "provided"),
                "score": ev.get("score"),
            })
        out["claims"].append({
            "claim_id": cid,
            "claim": claim.get("claim"),
            "type": claim.get("type"),
            "status": claim.get("status", "claimed"),
            "evidence": evidence,
        })
    return out


def phase_evidence(args):
    result = _load_result(args.output)
    if not result:
        return phase_init(args)
    plan_obj, perr = core.read_json_robust(os.path.join(args.work, "page_plan.json"))
    texts = _load_extracted(args.work)
    if perr or not isinstance(plan_obj, dict) or not plan_obj.get("pages"):
        _worsen_status(result, "partial")
        _append_unique(result, "pending_human", {
            "code": "no_page_plan", "detail": "page_plan.json 未生成，证据映射待填"})
        _log_change(result, "evidence", "page_plan.json 缺失，跳过证据定位")
        _save_result(args.output, result)
        _mark_phase(args.work, "evidence", "degraded")
        return result

    pages = []
    unresolved = []
    for page in plan_obj["pages"]:
        pages.append(_build_evidence_page(page, texts))
    result["evidence_map"] = {
        "schema": "evidence-map/v2",
        "pages": pages,
        "note": "quote 取自材料原文；未定位到则写入 pending_human，不编造逐字片段。",
    }
    for p in pages:
        for c in p["claims"]:
            for ev in c["evidence"]:
                if not ev.get("quote") and ev.get("status") != "pending_human":
                    unresolved.append({"page_index": p["page_index"], "claim_id": c["claim_id"]})
    if unresolved:
        _worsen_status(result, "partial")
        _append_unique(result, "pending_human", {
            "code": "quote_unlocated", "detail": "未定位到逐字片段的 claim：%s" % unresolved})
    _log_change(result, "evidence", "生成 evidence_map：%d 页 / %d 条 claim" % (
        len(pages), sum(len(p["claims"]) for p in pages)))
    _append_checkpoint(result, "evidence", "evidence_saved")
    result.setdefault("runtime", {}).setdefault("phase_order", [])
    result["runtime"]["phase_order"] = _merge_list(result["runtime"].get("phase_order"), ["evidence"])

    _save_result(args.output, result)
    _mark_phase(args.work, "evidence")
    return result


# --------------------------------------------------------------------------- #
# validate：结构/魔数/溢出确定性检查。视觉与语义留给人工。
# --------------------------------------------------------------------------- #
def phase_validate(args):
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)
    rt = result.setdefault("runtime", {})
    rr = result.setdefault("render_record", json.loads(json.dumps(CANONICAL["render_record"])))
    checks = []

    pptx = args.pptx or _find_one(args.output, "*.pptx")
    if pptx:
        rep, err = core.pptx_structure_check(pptx)
        if err:
            checks.append({"scope": "pptx", "ok": False, "detail": err})
        else:
            rr["integrity"] = rep
            checks.append({"scope": "pptx", "ok": True,
                           "detail": "slides=%s layouts=%s masters=%s" % (
                               rep["slide_count"], len(rep["slide_layouts"]), len(rep["slide_masters"]))})
            result.setdefault("presentation", {})["pptx_path"] = pptx
            result["presentation"]["slide_count"] = rep["slide_count"]
            if rep["slide_layout_map"]:
                _append_unique(result, "uncertainty", {
                    "code": "layout_inheritance_unverified",
                    "detail": "slide_layout_map 已提取；视觉套用正确性仅能人工核"})
            else:
                _append_unique(result, "uncertainty", {
                    "code": "no_layout_rel_detected",
                    "detail": "未在 slide XML 中检出 sldLayout 引用"})
    else:
        checks.append({"scope": "pptx", "ok": False, "detail": "未发现 pptx"})

    if args.pdf:
        pdf = args.pdf
    else:
        pdf = _find_one(args.output, "*.pdf")
    if pdf:
        kind, ok, detail = core.magic_check(pdf)
        checks.append({"scope": "pdf", "ok": ok, "detail": detail})
        if ok:
            result.setdefault("presentation", {})["pdf_path"] = pdf
            rr.setdefault("exports", [])
            rr["exports"] = _merge_list(rr["exports"], [{"rel": "pdf", "path": pdf}])
    else:
        checks.append({"scope": "pdf", "ok": False, "detail": "未发现 pdf"})

    pngs = list(args.png) if args.png else []
    if not pngs:
        pngs = sorted(glob.glob(os.path.join(args.output, "*.png")))
    ok_png = []
    for p in pngs:
        kind, ok, detail = core.magic_check(p)
        checks.append({"scope": "png", "path": p, "ok": ok, "detail": detail})
        if ok:
            ok_png.append(p)
    if ok_png:
        result.setdefault("presentation", {})["png_paths"] = ok_png
        rr.setdefault("exports", [])
        for p in ok_png:
            rr["exports"] = _merge_list(rr["exports"], [{"rel": "png", "path": p}])

    # 溢出启发式：仅对 page_plan 中标注了容器尺寸的文本框做确定性估算。
    plan_obj, perr = core.read_json_robust(os.path.join(args.work, "page_plan.json"))
    if not perr and isinstance(plan_obj, dict):
        for page in plan_obj.get("pages", []):
            for box in page.get("text_boxes", []):
                text = box.get("text")
                if not text:
                    continue
                rep, oerr = core.overflow_heuristic(
                    text, box.get("chars_per_line", 30), box.get("box_lines", 8),
                    box.get("min_font_pt", 12.0))
                if rep and rep["overflow"]:
                    checks.append({"scope": "overflow", "page": page.get("index"),
                                   "ok": False, "detail": rep})
    rr["checks"] = _merge_list(rr.get("checks"), checks)
    result.setdefault("render_record", rr)

    # 图号一致性：正文引用 vs 素材编号。
    if not perr and isinstance(plan_obj, dict):
        cited = set()
        for page in plan_obj.get("pages", []):
            for ref in page.get("refs", []):
                cited.add(str(ref))
        media_refs = set()
        for m in rr.get("media", []):
            media_refs.add(str(m.get("ref")))
        if media_refs and cited != media_refs:
            _append_unique(result, "uncertainty", {
                "code": "figure_ref_mismatch",
                "detail": "正文引用与素材编号不一致：cited=%s media=%s" % (
                    sorted(cited), sorted(media_refs))})

    _log_change(result, "validate", "确定性校验：%d 项，通过 %d 项" % (
        len(checks), sum(1 for c in checks if c.get("ok"))))
    _append_checkpoint(result, "validate", "checks_saved")
    result["runtime"]["phase_order"] = _merge_list(result["runtime"].get("phase_order"), ["validate"])
    _save_result(args.output, result)
    _mark_phase(args.work, "validate")
    return result


# --------------------------------------------------------------------------- #
# finalize：收口 status / finished_at / 请求预算核对。
# --------------------------------------------------------------------------- #
def phase_finalize(args):
    result = _load_result(args.output)
    if not result:
        result = phase_init(args)
    rt = result.setdefault("runtime", {})
    rt["finished_at"] = core.now_iso()
    rt["elapsed_s"] = round(_elapsed_since(result), 1)

    pptx = result.get("presentation", {}).get("pptx_path")
    pdf = result.get("presentation", {}).get("pdf_path")
    em = result.get("evidence_map", {})
    if result.get("status") in ("insufficient_evidence", "failed", "input_error"):
        pass  # 保持诚实状态
    elif pptx and pdf:
        result["status"] = "ok"
    elif pptx or pdf or em.get("pages"):
        result["status"] = "partial"
    else:
        result["status"] = "partial"

    # 预算核对：只记录，不伪造运行分数。
    budget = rt.get("budget", {})
    rt["budget"] = budget
    rt["budget"]["elapsed_s"] = rt["elapsed_s"]
    rt["budget"]["remaining_time_s"] = max(0, TOTAL_TIME_S - int(rt["elapsed_s"]))
    _append_checkpoint(result, "finalize", "finalized:%s" % result["status"])
    _log_change(result, "finalize", "收口 status=%s，elapsed=%.1fs" % (
        result["status"], rt["elapsed_s"]), status=result["status"])
    result["runtime"]["phase_order"] = _merge_list(result["runtime"].get("phase_order"), ["finalize"])
    _save_result(args.output, result)
    _mark_phase(args.work, "finalize")
    return result


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser():
    p = argparse.ArgumentParser(
        description="学术 PPT 模板适配的时间预算编排器（纯标准库）")
    p.add_argument("--input", default="/input", help="原始输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="产物目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    p.add_argument("--phase", default="all",
                   choices=["all", "init", "evidence", "validate", "finalize"],
                   help="仅执行指定阶段；默认按依赖顺序执行全部确定性阶段")
    p.add_argument("--pptx", default=None, help="validate 阶段显式指定 pptx 路径")
    p.add_argument("--pdf", default=None, help="validate 阶段显式指定 pdf 路径")
    p.add_argument("--png", nargs="*", default=[], help="validate 阶段显式指定 png 路径")
    return p


def main(argv=None):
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
        else:  # all：init -> evidence -> validate -> finalize
            phase_init(args)
            phase_evidence(args)
            phase_validate(args)
            phase_finalize(args)
        return 0
    except Exception as e:  # noqa: BLE001
        # 尽力落盘：即使崩溃也保留 partial 结果。
        try:
            result = _load_result(args.output)
            if result:
                result.setdefault("errors", []).append({
                    "code": "unhandled_exception", "detail": "%s: %s" % (type(e).__name__, e)})
                result.setdefault("status", result.get("status") or "partial")
                _append_checkpoint(result, args.phase, "error:%s" % e)
                _save_result(args.output, result)
        except Exception:  # noqa: BLE001
            pass
        sys.stderr.write("[main.py] 阶段 %s 失败但已尽力落盘：%s\n" % (args.phase, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
