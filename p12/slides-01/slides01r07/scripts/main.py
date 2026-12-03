#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口（纯标准库，路径相对 SKILL.md 所在根）。

子命令均为「可选单次工具」，不强制串成流水线；编排顺序由调用方（Agent）
依据 SKILL.md 的时间预算决定：

  scaffold    立即落盘一版合法 partial result 骨架（前 3 分钟必须执行）
  inspect     扫描 /input，打印 case_id、output_contract 键名与材料清单
  validate    校验 draft.json / 最终 result.json 的证据溯源与契约完整
  build-pptx  由 draft.json 生成可编辑 pptx（提供模板则继承其 master/layout/theme）
  pdf-pages   稳健估计 PDF 页数（核对「源文件页数 == 导出 PDF 页数」）
  finalize    合并骨架 + draft + 产物信息，写回最终 result.json

退出码约定：0=成功；1=业务性失败（输入缺失/校验不过，已写 errors）；2=意外异常。
所有命令在空输入、坏 JSON、缺参数、超大文件下都不会崩溃，而是返回可解释结果。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core_impl as core

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEFAULT_INPUT = Path("/input")
DEFAULT_WORK = Path("/app/work")
DEFAULT_OUTPUT = Path("/app/output")


def _path_of(dest, default=None):
    """把参数解析成绝对路径；None → 缺省值；相对路径 → 相对当前 cwd。"""
    if dest is None:
        return default
    p = Path(dest)
    return p if p.is_absolute() else (Path.cwd() / p).resolve()


def _load_case(input_root: Path):
    case, err = core.read_json(input_root / "case.json", core.MAX_CASE_BYTES)
    if err:
        return {}, [f"case.json unavailable: {err}"]
    return (case if isinstance(case, dict) else {}), []


def _load_task(input_root: Path):
    text, err, degs = core.read_text(input_root / "task.md", core.MAX_MATERIAL_BYTES)
    return text, err, degs


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_scaffold(args) -> int:
    input_root = _path_of(getattr(args, "input", None), DEFAULT_INPUT)
    output = _path_of(getattr(args, "output", None), DEFAULT_OUTPUT)
    case, errs = _load_case(input_root)
    if not isinstance(case, dict):
        case = {}
    status = getattr(args, "status", "partial") or "partial"
    result = core.scaffold_result(case, status=status)
    for e in errs:
        result.setdefault("errors", []).append(e)
    # 空输入目录 → 诚实降级为 insufficient_evidence
    items = core.inventory_input(input_root)
    if status == "partial" and not items:
        result["status"] = "insufficient_evidence"
        result.setdefault("uncertainty", []).append(
            "no materials found in input directory")
    core.ensure_dir(output)
    ok = core.write_json(output / "result.json", result)
    _print({"ok": ok, "case_id": result.get("case_id"),
            "status": result.get("status"),
            "output": str(output / "result.json"),
            "contract_keys": [k for k in result if k not in
                              ("case_id", "status", "sources", "uncertainty",
                               "pending_human", "change_log", "errors",
                               "degradations", "evidence_map",
                               "editable_source", "export_artifact", "runtime")]})
    return 0 if ok else 1


def cmd_inspect(args) -> int:
    input_root = _path_of(getattr(args, "input", None), DEFAULT_INPUT)
    case, errs = _load_case(input_root)
    case_id, keys, degraded = core.discover_contract(case)
    items = core.inventory_input(input_root)
    _, task_err, task_degs = _load_task(input_root)
    report = {
        "case_id": case_id,
        "output_contract_keys": keys,
        "contract_degraded": degraded,
        "materials": items,
        "material_count": len(items),
        "skipped_oversize": [m["path"] for m in items if m.get("skipped")],
        "task_md": None if task_err else "present",
        "errors": errs + ([task_err] if task_err else []),
        "degradations": task_degs,
    }
    _print(report)
    return 0


def cmd_validate(args) -> int:
    draft_path = _path_of(args.draft)
    result_path = _path_of(getattr(args, "result", None), None)
    draft, err = core.read_json(draft_path, core.MAX_DRAFT_BYTES)
    if err:
        _print({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    if result_path and result_path.is_file():
        res, rerr = core.read_json(result_path, core.MAX_CASE_BYTES)
        if rerr is None and isinstance(res, dict):
            case = {"output_contract": res.get("output_contract")} \
                if isinstance(res.get("output_contract"), dict) else {}
            keys, _, _ = core.discover_contract(case)
            if not keys:
                keys = [k for k in res if k not in
                        ("case_id", "status", "sources", "uncertainty",
                         "pending_human", "change_log", "errors",
                         "degradations", "evidence_map", "editable_source",
                         "export_artifact", "runtime")]
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    _print({"ok": not errors, "errors": len(errors),
            "warnings": len([f for f in findings if f["level"] == "warning"]),
            "findings": findings})
    return 0 if not errors else 1


def cmd_build(args) -> int:
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    template = _path_of(getattr(args, "template", None), None)
    draft, err = core.read_json(draft_path, core.MAX_DRAFT_BYTES)
    if err:
        _print({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        _print({"ok": False, "errors": findings})
        return 1
    ok, err2, info = core.build_pptx(draft, out_path, template_path=template)
    if not ok:
        _print({"ok": False, "errors": [err2]})
        return 1
    ok_v, verr = core.validate_pptx(out_path)
    _print({"ok": ok_v, "slides": info.get("slides"),
            "inherited_template": info.get("inherited_template"),
            "template_fallback_reason": info.get("template_fallback_reason"),
            "layout": info.get("layout"),
            "pptx_validate": verr, "output": str(out_path)})
    return 0 if ok_v else 1


def cmd_pdfpages(args) -> int:
    n = core.pdf_page_count(_path_of(args.pdf))
    _print({"pages": n, "valid": n >= 0})
    return 0


def cmd_finalize(args) -> int:
    input_root = _path_of(getattr(args, "input", None), DEFAULT_INPUT)
    output = _path_of(getattr(args, "output", None), DEFAULT_OUTPUT)
    draft_path = _path_of(getattr(args, "draft", None), None)
    pptx_path = _path_of(getattr(args, "pptx", None), None)
    pdf_path = _path_of(getattr(args, "pdf", None), None)

    result_path = output / "result.json"
    case, _ = _load_case(input_root)
    if result_path.is_file():
        result, rerr = core.read_json(result_path, core.MAX_CASE_BYTES)
        if rerr is not None or not isinstance(result, dict):
            result = core.scaffold_result(case)
    else:
        result = core.scaffold_result(case)

    core.ensure_dir(output)

    # 证据映射（细粒度，每条结论带 locator + 逐字 quote）
    if draft_path and draft_path.is_file():
        draft, derr = core.read_json(draft_path, core.MAX_DRAFT_BYTES)
        if derr is None and isinstance(draft, dict):
            slides = draft.get("slides") or []
            result["evidence_map"] = []
            for s in slides:
                if not isinstance(s, dict):
                    continue
                result["evidence_map"].append({
                    "page_id": s.get("index"),
                    "role": s.get("role"),
                    "claim": s.get("claim"),
                    "title": s.get("title"),
                    "speaker_notes": s.get("speaker_notes"),
                    "numeric_inference": bool(s.get("numeric_inference")),
                    "source_conflict": bool(s.get("source_conflict")),
                    "evidence": s.get("evidence") or [],
                })
            result["content_map"] = slides
            result["sources"] = _collect_sources(slides)
            # 语义化回填契约字段（不假设固定键名，按常见键名匹配）
            _fill_contract_semantics(result, slides, pptx_path, pdf_path)
            result["status"] = _derive_status(result, slides)

    if pptx_path and Path(pptx_path).is_file():
        result["editable_source"] = str(pptx_path)
    if pdf_path and Path(pdf_path).is_file():
        result["export_artifact"] = str(pdf_path)
        result["pdf_pages"] = core.pdf_page_count(Path(pdf_path))
    if pptx_path and Path(pptx_path).is_file():
        ok_v, verr = core.validate_pptx(Path(pptx_path))
        result["pptx_valid"] = ok_v
        result.setdefault("compliance_checks", [])
        if isinstance(result.get("compliance_checks"), list):
            result["compliance_checks"].append(
                {"check": "pptx opens & parses", "ok": ok_v,
                 "detail": verr or "valid"})
        if not ok_v and verr:
            result.setdefault("errors", []).append(f"pptx invalid: {verr}")

    result["runtime"] = result.get("runtime") or {}
    if isinstance(result["runtime"], dict):
        result["runtime"]["seconds"] = round(core.now(), 3)
    result.setdefault("change_log", [])
    if isinstance(result["change_log"], list):
        result["change_log"].append(
            {"step": "finalize", "at": round(core.now(), 3),
             "note": "merged draft + artifacts into result.json"})

    ok = core.write_json(result_path, result)
    _print({"ok": ok, "case_id": result.get("case_id"),
            "status": result.get("status"),
            "slides": len(result.get("content_map") or []),
            "evidence_entries": sum(
                len((e.get("evidence") or [])) for e in result.get("evidence_map") or []),
            "output": str(result_path)})
    return 0 if ok else 1


def _collect_sources(slides):
    seen, out = set(), []
    for s in slides:
        if not isinstance(s, dict):
            continue
        for e in s.get("evidence") or []:
            if not isinstance(e, dict):
                continue
            sid = e.get("source_id")
            if sid and sid not in seen:
                seen.add(sid)
                out.append({"source_id": sid, "kind": e.get("kind"),
                            "locator": e.get("locator")})
    return out


def _derive_status(result, slides):
    if result.get("errors"):
        return "partial"
    if not slides:
        return "insufficient_evidence"
    ev_missing = any(not (s.get("evidence")) for s in slides if isinstance(s, dict))
    if ev_missing:
        return "partial"
    if result.get("uncertainty") or result.get("pending_human"):
        return "partial"
    return "ok"


def _fill_contract_semantics(result, slides, pptx_path, pdf_path):
    """按键名语义回填未知的契约字段，避免改名/删键。"""
    editable = str(pptx_path) if pptx_path else None
    exported = str(pdf_path) if pdf_path else None
    for key, val in list(result.items()):
        if key in ("case_id", "status", "sources", "uncertainty",
                   "pending_human", "change_log", "errors", "degradations",
                   "evidence_map", "content_map", "runtime", "editable_source",
                   "export_artifact", "pdf_pages", "pptx_valid", "compliance_checks"):
            continue
        k = key.lower()
        if editable and (any(t in k for t in ("editable", "pptx", "deck"))
                         or k in ("source", "slide_source", "presentation_source")):
            if result.get(key) in (None, "", []):
                result[key] = editable
        elif exported and any(t in k for t in ("export", "pdf", "render", "preview", "artifact")):
            if result.get(key) in (None, "", []):
                result[key] = exported
        elif any(t in k for t in ("content", "outline", "plan", "slide_map", "page_map")):
            if result.get(key) in (None, "", []):
                result[key] = slides
        elif any(t in k for t in ("evidence", "trace", "provenance")):
            if result.get(key) in (None, "", []):
                result[key] = result.get("evidence_map", [])
        elif any(t in k for t in ("compliance", "check", "audit")):
            if result.get(key) in (None, "", []):
                result[key] = result.get("compliance_checks", [])
        elif any(t in k for t in ("exception", "limit", "degrad", "uncertain", "pending")):
            if result.get(key) in (None, "", []):
                result[key] = result.get("degradations", []) + result.get("uncertainty", [])


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="slides-01：论文转学术 PPT Skill 的可执行工具（纯标准库）")
    subp = p.add_subparsers(dest="cmd", required=True)

    def add(name, help_text, func):
        sp = subp.add_parser(name, help=help_text)
        sp.set_defaults(func=func)
        return sp

    add("scaffold", "落盘合法 partial result 骨架", cmd_scaffold).add_argument(
        "--input", default=None, help="输入目录（默认 /input）")
    p_scaffold = subp.choices["scaffold"]
    p_scaffold.add_argument("--output", default=None, help="输出目录（默认 /app/output）")
    p_scaffold.add_argument("--status", default="partial",
                            choices=list(core.STATUSES), help="初始状态")

    add("inspect", "扫描输入材料与契约键名", cmd_inspect).add_argument(
        "--input", default=None)

    p_val = add("validate", "校验 draft.json / result.json", cmd_validate)
    p_val.add_argument("--draft", required=True)
    p_val.add_argument("--result", default=None)

    p_build = add("build-pptx", "由 draft.json 生成可编辑 pptx", cmd_build)
    p_build.add_argument("--draft", required=True)
    p_build.add_argument("--out", required=True)
    p_build.add_argument("--template", default=None)

    add("pdf-pages", "稳健估计 PDF 页数", cmd_pdfpages).add_argument(
        "--pdf", required=True)

    p_fin = add("finalize", "合并骨架+draft+产物写回 result.json", cmd_finalize)
    p_fin.add_argument("--input", default=None)
    p_fin.add_argument("--output", default=None)
    p_fin.add_argument("--draft", default=None)
    p_fin.add_argument("--pptx", default=None)
    p_fin.add_argument("--pdf", default=None)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "errors": ["interrupted"]},
                         ensure_ascii=False))
        return 130
    except Exception as exc:  # noqa: BLE001 —— 兜底：任何异常都不崩进程
        print(json.dumps({"ok": False, "errors": [f"unexpected: {exc}"]},
                         ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
