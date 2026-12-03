#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 command-line entry point.

Subcommands are single-purpose tools, not a forced pipeline:
  scaffold    drop a valid partial result skeleton immediately (first deliverable)
  inspect     scan /input; print contract keys + material inventory
  validate    check draft.json evidence traceability / result.json contract
  build       render an editable PPTX from draft.json (--template for inheritance)
  pdf-pages   count pages of an exported PDF for slide-count verification
  finalize    merge skeleton + draft + artifacts into the final result.json

Exit codes: 0 = ok; 1 = business failure (missing input / failed check,
already written to errors); 2 = unexpected exception.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _path_of(dest: str | None) -> Path:
    if not dest:
        return Path.cwd() / "."
    p = Path(dest)
    return p if p.is_absolute() else (Path.cwd() / p)


def _load_case(input_root: Path) -> tuple[dict, list[str]]:
    case, err = core.read_json(input_root / "case.json")
    if err:
        return {}, [f"case.json unavailable: {err}"]
    if not isinstance(case, dict):
        return {}, ["case.json is not an object"]
    return case, []


def cmd_scaffold(args) -> int:
    output = _path_of(args.output) if args.output else core.DEFAULT_OUTPUT
    input_root = _path_of(args.input) if args.input else core.DEFAULT_INPUT
    case, errs = _load_case(input_root)
    status = getattr(args, "status", "partial") or "partial"
    result = core.scaffold_result(case, status=status)
    for err in errs:
        result.setdefault("errors", []).append(err)
    ok = core.write_json(output / "result.json", result)
    print(json.dumps({
        "ok": ok,
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "output": str(output / "result.json"),
    }, ensure_ascii=False))
    return 0 if ok else 1


def cmd_inspect(args) -> int:
    input_root = _path_of(args.input) if args.input else core.DEFAULT_INPUT
    case, errs = _load_case(input_root)
    case_id, keys, degraded = core.discover_contract(case)
    report = {
        "case_id": case_id,
        "output_contract_keys": keys,
        "contract_degraded": degraded,
        "materials": core.inventory_input(input_root),
        "errors": errs,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_validate(args) -> int:
    draft, derr = core.read_json(_path_of(args.draft))
    if derr:
        print(json.dumps({"ok": False, "errors": [derr]}, ensure_ascii=False))
        return 1
    findings = core.validate_draft(draft)
    result_path = _path_of(args.result) if args.result else None
    if result_path and result_path.is_file():
        result, rerr = core.read_json(result_path)
        if rerr is None and isinstance(result, dict):
            _, keys, _ = core.discover_contract(
                {"output_contract": result.get("output_contract")}
                if result.get("output_contract") else {})
            findings += core.validate_result(result, keys)
    errors = [f for f in findings if f["level"] == "error"]
    print(json.dumps({"ok": not errors, "findings": findings}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def cmd_build(args) -> int:
    draft, derr = core.read_json(_path_of(args.draft))
    if derr:
        print(json.dumps({"ok": False, "errors": [derr]}, ensure_ascii=False))
        return 1
    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        print(json.dumps({"ok": False, "errors": findings}, ensure_ascii=False, indent=2))
        return 1
    template = _path_of(args.template) if args.template else None
    out_path = _path_of(args.out)
    ok, err, info = core.build_pptx(draft, out_path, template_path=template)
    if not ok:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    ok_v, verr = core.validate_pptx(out_path)
    print(json.dumps({
        "ok": ok_v,
        "slides": info.get("slides"),
        "inherited_template": info.get("inherited_template"),
        "layout": info.get("layout"),
        "pptx_validate": verr,
        "output": str(out_path),
    }, ensure_ascii=False))
    return 0 if ok_v else 1


def cmd_pdfpages(args) -> int:
    pages = core.pdf_page_count(_path_of(args.pdf))
    print(json.dumps({"pages": pages, "valid": pages >= 0}, ensure_ascii=False))
    return 0


def cmd_finalize(args) -> int:
    output = _path_of(args.output) if args.output else core.DEFAULT_OUTPUT
    input_root = _path_of(args.input) if args.input else core.DEFAULT_INPUT
    result_path = output / "result.json"

    if result_path.is_file():
        result, rerr = core.read_json(result_path)
        result = result if isinstance(result, dict) else core.scaffold_result({})
    else:
        case, _ = _load_case(input_root)
        result = core.scaffold_result(case)

    draft = None
    if args.draft and Path(_path_of(args.draft)).is_file():
        draft, derr = core.read_json(_path_of(args.draft))
        if derr is not None:
            result.setdefault("errors", []).append(f"draft.json: {derr}")
            draft = None

    pptx = str(_path_of(args.pptx)) if args.pptx and Path(_path_of(args.pptx)).is_file() else None
    pdf = str(_path_of(args.pdf)) if args.pdf and Path(_path_of(args.pdf)).is_file() else None

    if pptx:
        ok_v, verr = core.validate_pptx(Path(pptx))
        core.ensure_list(result, "compliance_checks").append({
            "check": "pptx_valid", "ok": ok_v, "detail": verr or "ok"})
    if pdf:
        pages = core.pdf_page_count(Path(pdf))
        slide_count = None
        if isinstance(draft, dict) and isinstance(draft.get("slides"), list):
            slide_count = len(draft["slides"])
        core.ensure_list(result, "compliance_checks").append({
            "check": "pdf_pages", "ok": slide_count is None or pages == slide_count,
            "pages": pages, "slides": slide_count,
            "detail": "page count matches slide count" if pages == slide_count else
                      "page count mismatch or undetermined"})

    result = core.fill_contract(result, draft or {}, pptx, pdf)

    # Recompute an honest status from what actually exists.
    if not (isinstance(draft, dict) and draft.get("slides")):
        result["status"] = "insufficient_evidence"
        result.setdefault("pending_human", []).append(
            "no draft slides: material reading / evidence extraction still required")
    elif pptx and pdf:
        result["status"] = "ok" if not result.get("pending_human") else "partial"
    else:
        result["status"] = "partial"
    result["runtime"]["updated_at"] = core.now_ts()
    result.setdefault("change_log", []).append({
        "at": core.now_ts(), "action": "finalize",
        "pptx": bool(pptx), "pdf": bool(pdf)})

    ok = core.write_json(result_path, result)
    print(json.dumps({
        "ok": ok, "case_id": result.get("case_id"), "status": result.get("status"),
        "output": str(result_path),
    }, ensure_ascii=False))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py", description="slides-01: paper -> traceable academic deck")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("scaffold", help="drop a partial result skeleton now")
    p.add_argument("--input", default=None)
    p.add_argument("--output", default=None)
    p.add_argument("--status", default="partial")
    p.set_defaults(func=cmd_scaffold)

    p = sub.add_parser("inspect", help="scan input and print contract")
    p.add_argument("--input", default=None)
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("validate", help="validate draft / result")
    p.add_argument("--draft", required=True)
    p.add_argument("--result", default=None)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("build", help="build editable pptx")
    p.add_argument("--draft", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--template", default=None)
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("pdf-pages", help="count pages in an exported PDF")
    p.add_argument("--pdf", required=True)
    p.set_defaults(func=cmd_pdfpages)

    p = sub.add_parser("finalize", help="write final result.json")
    p.add_argument("--input", default=None)
    p.add_argument("--output", default=None)
    p.add_argument("--draft", default=None)
    p.add_argument("--pptx", default=None)
    p.add_argument("--pdf", default=None)
    p.set_defaults(func=cmd_finalize)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # never leave without a salvageable result
        print(json.dumps({"ok": False, "unexpected": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
