#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-contract 的确定性编排入口（纯 Python 标准库）。

按「先骨架、后增量」原则驱动：init 阶段即落盘一份字段完整的 partial result.json，
之后 evidence / validate / finalize 只做增量填充；任何一步失败都保留已落盘的部分结果。

契约优先：init 解析 case.json 的 output_contract 并与规范契约合并生成骨架；
validate/finalize 用 schema 逐字段校验，缺字段/类型错记入 errors；
每次字段写入都通过 core.add_change 记字段级 change_log。

典型调用（脚本路径一律相对 Skill 根目录）：
  python3 -B scripts/main.py --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --phase init --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --phase evidence --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --phase validate --input /input --output /app/output --work /app/work \
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png /app/output/s2.png
  python3 -B scripts/main.py --phase finalize --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --phase all --input /input --output /app/output --work /app/work

退出码语义：0=成功；1=部分/失败但已尽力落盘 result.json；2=参数/用法错误。
"""
from __future__ import annotations

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402


def _load_result(output: str):
    obj, _ = core.read_json_robust(os.path.join(output, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output: str, obj) -> None:
    ok, err = core.write_json(os.path.join(output, "result.json"), obj)
    if not ok:
        sys.stderr.write("WARN: cannot save result.json: %s\n" % err)


def _load_state(work: str):
    obj, _ = core.read_json_robust(os.path.join(work, "state.json"))
    return obj if isinstance(obj, dict) else {}


def _save_state(work: str, state) -> None:
    core.write_json(os.path.join(work, "state.json"), state)


def _mark_phase(work: str, phase: str, result) -> None:
    state = _load_state(work)
    phases = state.setdefault("phases", {})
    phases[phase] = core.now_iso()
    _save_state(work, state)
    rt = result.setdefault("runtime", {})
    order = rt.setdefault("phase_order", [])
    if phase not in order:
        order.append(phase)
    # 保留首次时间戳，重复运行幂等。
    rt.setdefault("phase_timings", {}).setdefault(phase, core.now_iso())


def _case_id(input_dir: str, inv) -> str:
    if inv.get("case_json"):
        obj, _ = core.read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            for key in ("case_id", "id", "armiId"):
                if obj.get(key):
                    return str(obj[key])
    if inv.get("task_md"):
        text, _ = core.read_text_robust(inv["task_md"])
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


def _append_issue(result, bucket: str, code: str, detail: str, field: str = None) -> None:
    items = result.setdefault(bucket, [])
    entry = {"code": code, "detail": detail}
    if field:
        entry["field"] = field
    if not isinstance(items, list):
        items = []
        result[bucket] = items
    if entry not in items:
        items.append(entry)


# --------------------------------------------------------------------------- #
# 阶段实现
# --------------------------------------------------------------------------- #
def phase_init(args) -> dict:
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    case_obj = None
    case_err = None
    if inv.get("case_json"):
        case_obj, case_err = core.read_json_robust(inv["case_json"])

    # 契约骨架：case.json output_contract 优先，否则规范契约，并补齐全字段。
    skeleton = core.build_skeleton(case_obj)
    for key, default in skeleton.items():
        if key not in result:
            result[key] = core._deep_copy(default)
        elif key in ("presentation", "evidence_map", "render_record", "runtime") \
                and isinstance(result.get(key), dict) and isinstance(default, dict):
            for sub, sval in default.items():
                result[key].setdefault(sub, core._deep_copy(sval))

    result["case_id"] = _case_id(args.input, inv)

    # 初始化 runtime 与 change_log。
    rt = result.setdefault("runtime", {})
    rt["started_at"] = rt.get("started_at") or core.now_iso()
    rt.setdefault("phase_order", [])
    rt.setdefault("phase_timings", {})
    result.setdefault("change_log", [])

    # 输入异常如实记录。
    if case_err and inv.get("case_json"):
        _append_issue(result, "errors", "bad_case_json", "%s: %s" % (inv["case_json"], case_err))
        _append_issue(result, "degradations", "bad_case_json", "沿用规范契约继续处理")

    # sources：先 case.json/task.md，再材料清单。
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    sources += [{"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                 "size_bytes": m["size_bytes"]} for m in inv["materials"]]
    old_sources = result.get("sources")
    if old_sources != sources:
        core.add_change(result["change_log"], "init", "sources", old_sources, sources,
                        "输入清点完成，材料 %d 项" % len(inv["materials"]))
        result["sources"] = sources

    # 落 input_inventory.json。
    core.write_json(os.path.join(args.work, "input_inventory.json"), inv)
    _mark_phase(args.work, "init", result)
    core.add_change(result["change_log"], "init", "status",
                    result.get("status"), "in_progress", "落盘契约骨架")
    result["status"] = "in_progress"
    _save_result(args.output, result)
    return result


def phase_evidence(args) -> dict:
    result = _load_result(args.output)
    if not result:
        return result
    page_plan = None
    evidence_map = None
    pp_obj, _ = core.read_json_robust(os.path.join(args.work, "page_plan.json"))
    if isinstance(pp_obj, dict):
        page_plan = pp_obj
    ev_obj, _ = core.read_json_robust(os.path.join(args.work, "evidence_map.json"))
    if isinstance(ev_obj, dict):
        evidence_map = ev_obj

    presentation = result.setdefault("presentation", {})
    if page_plan:
        pages = page_plan.get("pages", page_plan.get("page_plan", []))
        if isinstance(pages, list):
            old = presentation.get("page_plan")
            if old != pages:
                core.add_change(result["change_log"], "evidence", "presentation.page_plan",
                                old, pages, "页计划并入")
                presentation["page_plan"] = pages

    if evidence_map:
        pages = evidence_map.get("pages")
        if isinstance(pages, list):
            em = result.setdefault("evidence_map", {})
            em.setdefault("schema", "evidence-map/v2")
            old = em.get("pages")
            if old != pages:
                core.add_change(result["change_log"], "evidence", "evidence_map.pages",
                                old, pages, "页级证据映射并入")
                em["pages"] = pages

    # 证据结构抽查：逐字 quote 不得编造——quote 非空时要求 verbatim 为 true。
    checked = []
    em = result.get("evidence_map") or {}
    for page in em.get("pages", []):
        if not isinstance(page, dict):
            continue
        for claim in page.get("claims", []):
            if not isinstance(claim, dict):
                continue
            for ev in claim.get("evidence", []):
                if not isinstance(ev, dict):
                    continue
                q = ev.get("quote")
                if q and ev.get("verbatim") is not True:
                    checked.append("non-verbatim quote: %s" % (ev.get("locator") or claim.get("claim_id")))
    if checked:
        for item in checked:
            _append_issue(result, "errors", "non_verbatim_quote", item)
    else:
        result.setdefault("errors", [])

    _mark_phase(args.work, "evidence", result)
    core.add_change(result["change_log"], "evidence", "status",
                    result.get("status"), "in_progress", "证据映射并入")
    result["status"] = "in_progress"
    _save_result(args.output, result)
    return result


def phase_validate(args) -> dict:
    result = _load_result(args.output)
    if not result:
        return result
    rr = result.setdefault("render_record", {})
    rr.setdefault("exports", [])
    rr.setdefault("checks", [])
    checks = []

    pptx_path = args.pptx or (result.get("presentation") or {}).get("pptx_path")
    pdf_path = args.pdf or (result.get("presentation") or {}).get("pdf_path")
    png_paths = list(args.png) if args.png else (result.get("presentation") or {}).get("png_paths", [])

    presentation = result.setdefault("presentation", {})
    for field, value in (("pptx_path", pptx_path), ("pdf_path", pdf_path),
                         ("png_paths", png_paths)):
        old = presentation.get(field)
        if value and old != value:
            core.add_change(result["change_log"], "validate",
                            "presentation.%s" % field, old, value, "产物路径回填")
            presentation[field] = value

    pptx_kind = core.sniff_file(pptx_path)
    integrity = None
    if pptx_path:
        integrity = core.inspect_pptx(pptx_path) if pptx_kind == "zip" else \
            {"valid": False, "detail": "not pptx zip (%s)" % pptx_kind}
        checks.append({"target": "pptx", "path": pptx_path, "kind": pptx_kind,
                       "integrity": integrity})
        if integrity and integrity.get("valid"):
            presentation["slide_count"] = integrity.get("slide_count")
    pdf_kind = core.sniff_file(pdf_path)
    if pdf_path:
        checks.append({"target": "pdf", "path": pdf_path, "kind": pdf_kind,
                       "magic_ok": pdf_kind == "pdf"})
    for png in png_paths:
        kind = core.sniff_file(png)
        checks.append({"target": "png", "path": png, "kind": kind,
                       "magic_ok": kind == "png"})

    old_integrity = rr.get("integrity")
    if old_integrity != integrity:
        core.add_change(result["change_log"], "validate", "render_record.integrity",
                        old_integrity, integrity, "pptx 结构检查")
    rr["integrity"] = integrity
    rr["checks"] = checks
    rr["exports"] = [c for c in checks]

    # 契约一致性校验：问题写入 errors，不阻断落盘。
    issues = core.validate_contract(result, core.build_skeleton(_case_obj(args.input)))
    old_issues = [e for e in result.get("errors", []) if e.get("code") != "contract_violation"]
    for issue in issues:
        item = {"code": "contract_violation", "field": issue.get("field"),
                "detail": issue.get("detail")}
        if item not in old_issues:
            old_issues.append(item)
    result["errors"] = old_issues

    _mark_phase(args.work, "validate", result)
    core.add_change(result["change_log"], "validate", "render_record.checks",
                    [], checks, "产物检查 %d 项" % len(checks))
    _save_result(args.output, result)
    return result


def phase_finalize(args) -> dict:
    result = _load_result(args.output)
    if not result:
        return result
    inv = core.discover_input(args.input)
    has_material = bool(inv.get("materials"))
    presentation = result.get("presentation") or {}
    pptx_path = presentation.get("pptx_path")
    integrity = (result.get("render_record") or {}).get("integrity")
    pptx_ok = bool(integrity and integrity.get("valid") and os.path.isfile(pptx_path or ""))

    issues = core.validate_contract(result, core.build_skeleton(_case_obj(args.input)))
    old_errors = [e for e in result.get("errors", []) if e.get("code") != "contract_violation"]
    for issue in issues:
        item = {"code": "contract_violation", "field": issue.get("field"),
                "detail": issue.get("detail")}
        if item not in old_errors:
            old_errors.append(item)
    result["errors"] = old_errors

    if not has_material and not inv.get("case_json") and not inv.get("task_md"):
        status = "insufficient_evidence"
        _append_issue(result, "uncertainty", "no_input", "输入目录为空，无材料可处理")
    elif issues:
        status = "partial"
    elif pptx_ok:
        status = "ok"
    else:
        status = "partial"
        _append_issue(result, "uncertainty", "no_pptx", "未检测到可打开的 pptx 主产物")

    old_status = result.get("status")
    if old_status != status:
        core.add_change(result["change_log"], "finalize", "status", old_status, status,
                        "终态判定：%d 项契约问题" % len(issues))
    result["status"] = status

    rt = result.setdefault("runtime", {})
    rt["finished_at"] = core.now_iso()
    _mark_phase(args.work, "finalize", result)
    _save_result(args.output, result)
    return result


def _case_obj(input_dir):
    inv = core.discover_input(input_dir)
    if inv.get("case_json"):
        obj, _ = core.read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            return obj
    return None


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="academic-slides-contract：契约优先的学术 PPT 适配编排器")
    p.add_argument("--phase", default="init",
                   choices=["init", "evidence", "validate", "finalize", "all"],
                   help="阶段；默认 init，all 按顺序执行 init→evidence→validate→finalize")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    p.add_argument("--pptx", default=None, help="pptx 路径（validate 阶段）")
    p.add_argument("--pdf", default=None, help="pdf 路径（validate 阶段）")
    p.add_argument("--png", nargs="*", default=None, help="png 路径（validate 阶段，可多个）")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    phases = ["init", "evidence", "validate", "finalize"] \
        if args.phase == "all" else [args.phase]
    runner = {
        "init": phase_init,
        "evidence": phase_evidence,
        "validate": phase_validate,
        "finalize": phase_finalize,
    }
    try:
        for ph in phases:
            runner[ph](args)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        # 任何异常都不留半成品：尽力落盘一条 partial 结果。
        try:
            result = _load_result(args.output)
            if isinstance(result, dict):
                _append_issue(result, "errors", "phase_crash",
                              "%s: %s" % (phases[-1] if phases else "?", exc))
                result["status"] = "partial"
                rt = result.setdefault("runtime", {})
                rt["finished_at"] = core.now_iso()
                _save_result(args.output, result)
        except Exception:  # noqa: BLE001
            pass
        sys.stderr.write("ERROR: %s\n" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
