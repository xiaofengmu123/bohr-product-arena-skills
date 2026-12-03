#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口。

子命令为「可选单次工具」，不必串成流水线，便于 Agent 在 900 秒预算内
分阶段增量落盘：

  scaffold     立即落盘合法 partial 骨架（前 3 分钟必须执行）
  inspect      扫描 /input，打印材料清单与 output_contract 键名
  validate     校验 draft.json 的证据溯源 / 最终 result.json 的契约完整
  build-pptx   由 draft.json 生成可编辑 pptx（有模板则继承其 master/layout/theme）
  render-pdf   生成最小确定性 PDF 预览（一页一 slide；正式导出用 office-renderer）
  pdf-pages    统计 PDF 页数
  checkpoint   增量更新 result.json 状态与 change_log（不重建内容）
  finalize     合并骨架 + draft + 产物清单，写回最终 result.json + report.md

退出码：0=成功；1=业务性失败（输入缺失/校验不过，已写 errors）；2=意外异常。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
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


def _load_case(input_root: Path):
    case, err = core.read_json(input_root / "case.json")
    if err:
        return {}, [f"case.json unavailable: {err}"]
    return (case if isinstance(case, dict) else {}), []


def _path_of(dest):
    p = Path(dest)
    return p if p.is_absolute() else (Path.cwd() / p)


def _emit(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(args) -> int:
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    case, errs = _load_case(input_root)
    status = getattr(args, "status", "partial") or "partial"
    result = core.scaffold_result(case, status=status)
    for e in errs:
        result.setdefault("errors", []).append(e)
    if errs:
        result["status"] = "input_error"
        result["case_id"] = "unknown-case"
        result["change_log"].append({"rev": 0, "step": "scaffold",
                                     "status": "input_error", "note": "case.json unavailable"})
    core.ensure_dir(output)
    ok = core.write_json(output / "result.json", result)
    _emit({"ok": ok, "case_id": result.get("case_id"),
           "status": result.get("status"), "output": str(output / "result.json")})
    return 0 if ok else 1


def cmd_inspect(args) -> int:
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    case, errs = _load_case(input_root)
    case_id, keys, degraded = core.discover_contract(case)
    items = core.inventory_input(input_root)
    _emit({
        "case_id": case_id,
        "output_contract_keys": keys,
        "contract_degraded": degraded,
        "materials": items,
        "errors": errs,
    })
    return 0


def cmd_validate(args) -> int:
    draft_path = _path_of(args.draft)
    result_path = _path_of(args.result) if getattr(args, "result", None) else None
    draft, err = core.read_json(draft_path)
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    if result_path and Path(result_path).is_file():
        res, rerr = core.read_json(Path(result_path))
        if rerr is None and isinstance(res, dict):
            _, keys, _ = core.discover_contract(
                {"output_contract": res.get("output_contract")} if isinstance(res.get("output_contract"), dict) else {}
            )
            if not keys or keys == core.FALLBACK_CONTRACT_KEYS:
                keys = [k for k in res.keys() if k in core.ENVELOPE_KEYS or k in core.FALLBACK_CONTRACT_KEYS]
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    _emit({"ok": not errors, "errors": errors, "findings": findings})
    return 0 if not errors else 1


def cmd_build(args) -> int:
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    template = _path_of(args.template) if getattr(args, "template", None) else None
    draft, err = core.read_json(draft_path)
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    errors = [f for f in findings if f["level"] == "error"]
    if errors:
        _emit({"ok": False, "errors": errors, "findings": findings})
        return 1
    ok, err2, info = core.build_pptx(draft, out_path, template_path=template)
    if not ok:
        _emit({"ok": False, "errors": [err2]})
        return 1
    ok_v, verr = core.validate_pptx(out_path)
    _emit({"ok": ok_v, "slides": info.get("slides"),
           "inherited_template": info.get("inherited_template"),
           "pptx_validate": verr, "output": str(out_path)})
    return 0 if ok_v else 1


def cmd_renderpdf(args) -> int:
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    draft, err = core.read_json(draft_path)
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    ok, err2, pages = core.render_pdf_fallback(draft, out_path)
    _emit({"ok": ok, "pages": pages, "errors": [] if ok else [err2],
           "note": "fallback preview; use office-renderer for final CJK PDF",
           "output": str(out_path)})
    return 0 if ok else 1


def cmd_pdfpages(args) -> int:
    n = core.pdf_page_count(_path_of(args.pdf))
    _emit({"pages": n, "valid": n >= 0})
    return 0


def cmd_checkpoint(args) -> int:
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    result_path = output / "result.json"
    result, err = core.read_json(result_path)
    if err or not isinstance(result, dict):
        _emit({"ok": False, "errors": [err or "no result.json to update"]})
        return 1
    result = core.checkpoint_result(
        result,
        status=getattr(args, "status", "partial") or "partial",
        note=getattr(args, "note", "incremental update") or "incremental update",
        runtime=float(getattr(args, "runtime", 0.0) or 0.0),
    )
    ok = core.write_json(result_path, result)
    _emit({"ok": ok, "status": result.get("status"), "revision": result.get("revision")})
    return 0 if ok else 1


def _fill_common_contract(result, draft, pptx_ok, pdf_pages, slides_n):
    """把常见契约键自动回填（仅当键来自原 output_contract 时才写）。"""
    slides = draft.get("slides") or []
    if "editable_source" in result and pptx_ok:
        result["editable_source"] = "presentation.pptx"
    if "export_artifact" in result:
        result["export_artifact"] = "presentation.pdf"
    if "compliance_checks" in result:
        errors = [f for f in core.validate_draft(draft) if f["level"] == "error"]
        numeric_warns = [f for f in core.validate_draft(draft)
                         if f["code"] == "numeric_unverified"]
        result["compliance_checks"] = [
            {"check": "evidence_traceable", "passed": not errors,
             "detail": "every page has locator + verbatim quote" if not errors else str(len(errors)) + " errors"},
            {"check": "pptx_valid", "passed": bool(pptx_ok), "detail": "editable pptx opens"},
            {"check": "pdf_pages_match", "passed": pdf_pages == slides_n and pdf_pages > 0,
             "detail": "pdf %d pages vs pptx %d slides" % (pdf_pages, slides_n)},
            {"check": "numeric_verbatim", "passed": not numeric_warns,
             "detail": "numbers+units hit quotes verbatim"},
        ]
    if "exceptions" in result:
        if not result.get("exceptions"):
            result["exceptions"] = list(result.get("degradations", []) or [])
    return result


def cmd_finalize(args) -> int:
    t0 = time.monotonic()
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    draft_path = _path_of(args.draft) if getattr(args, "draft", None) else None
    pptx_path = _path_of(args.pptx) if getattr(args, "pptx", None) else None
    pdf_path = _path_of(args.pdf) if getattr(args, "pdf", None) else None

    result_path = output / "result.json"
    if result_path.is_file():
        result, err = core.read_json(result_path)
        result = result if isinstance(result, dict) else core.scaffold_result({})
    else:
        case, _ = _load_case(input_root)
        result = core.scaffold_result(case)

    draft = {}
    if draft_path and Path(draft_path).is_file():
        draft, derr = core.read_json(Path(draft_path))
        if derr is not None or not isinstance(draft, dict):
            draft = {}
            result.setdefault("errors", []).append("draft unreadable: %s" % derr)

    slides = draft.get("slides") or []
    slides_n = len(slides)
    pptx_ok = False
    if pptx_path and Path(pptx_path).is_file():
        pptx_ok, _ = core.validate_pptx(Path(pptx_path))
    pdf_pages = core.pdf_page_count(Path(pdf_path)) if pdf_path else -1

    # 状态判定：材料/内容/产物三要素齐备才 ok
    if not slides:
        status = "insufficient_evidence"
    elif pptx_ok and pdf_pages == slides_n and pdf_pages > 0:
        status = "ok"
    else:
        status = "partial"

    if getattr(args, "status", None) and args.status in core.ALLOWED_STATUS:
        status = args.status

    artifacts = core.artifact_manifest(
        output, [n for n in ("presentation.pptx", "presentation.pdf", "report.md", "draft.json")])
    elapsed = time.monotonic() - t0
    result = core.finalize_result(
        result, draft, artifacts, status,
        runtime=float(result.get("runtime", 0.0)) + elapsed,
        notes=["finalize"],
    )
    result = _fill_common_contract(result, draft, pptx_ok, pdf_pages, slides_n)
    result["runtime"] = round(result.get("runtime", 0.0), 3)

    ok = core.write_json(result_path, result)
    # 同时落盘 report.md（确定性）
    report_ok, _ = core.render_report(result, draft, output / "report.md")
    _emit({"ok": ok and report_ok, "status": status, "slides": slides_n,
           "pdf_pages": pdf_pages, "pptx_valid": pptx_ok,
           "revision": result.get("revision"), "output": str(result_path)})
    return 0 if ok and report_ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="main.py", description="slides-01 skill tools")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("scaffold")
    p.add_argument("--input")
    p.add_argument("--output")
    p.add_argument("--status", choices=sorted(core.ALLOWED_STATUS))

    p = sub.add_parser("inspect")
    p.add_argument("--input")

    p = sub.add_parser("validate")
    p.add_argument("--draft", required=True)
    p.add_argument("--result")

    p = sub.add_parser("build-pptx")
    p.add_argument("--draft", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--template")

    p = sub.add_parser("render-pdf")
    p.add_argument("--draft", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("pdf-pages")
    p.add_argument("--pdf", required=True)

    p = sub.add_parser("checkpoint")
    p.add_argument("--output")
    p.add_argument("--status", choices=sorted(core.ALLOWED_STATUS))
    p.add_argument("--note")
    p.add_argument("--runtime", type=float)

    p = sub.add_parser("finalize")
    p.add_argument("--input")
    p.add_argument("--output")
    p.add_argument("--draft")
    p.add_argument("--pptx")
    p.add_argument("--pdf")
    p.add_argument("--status", choices=sorted(core.ALLOWED_STATUS))

    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 0
    try:
        return {
            "scaffold": cmd_scaffold,
            "inspect": cmd_inspect,
            "validate": cmd_validate,
            "build-pptx": cmd_build,
            "render-pdf": cmd_renderpdf,
            "pdf-pages": cmd_pdfpages,
            "checkpoint": cmd_checkpoint,
            "finalize": cmd_finalize,
        }[args.cmd](args)
    except Exception as e:  # 意外异常 → 退出码 2，不崩溃
        sys.stderr.write("unexpected error: %s\n" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
