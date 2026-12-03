#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口。子命令为可选单次工具，不强求串成流水线：

  scaffold     立即落盘合法 partial result 骨架（前 3 分钟必须执行）
  inspect      扫描 /input，打印材料清单与 output_contract 键名
  validate     校验 draft.json（证据溯源/不确定性台账）与 result.json 契约
  build-pptx   由 draft.json 生成可编辑 pptx（有模板则继承 master/layout/theme）
  pdf-preview  由 draft.json 生成确定性文本预览 PDF（office-renderer 不可用时降级）
  pdf-pages    统计 PDF 页数（校验「源文件页数 == 导出 PDF 页数」）
  finalize     合并骨架 + draft + 产物信息，推导诚实 status 并写 report.md

退出码：0=成功；1=业务性失败（已写 errors）；2=意外异常。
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


def _load_case(input_root):
    case, err = core.read_json(input_root / "case.json")
    if err:
        return {}, [f"case.json unavailable: {err}"]
    return (case if isinstance(case, dict) else {}), []


def _path_of(dest):
    p = Path(dest)
    return p if p.is_absolute() else (Path.cwd() / p)


def cmd_scaffold(args):
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    case, errs = _load_case(input_root)
    result = core.scaffold_result(case, status=getattr(args, "status", None) or "partial")
    for e in errs:
        result.setdefault("errors", []).append(e)
    ok = core.write_json(output / "result.json", result)
    print(json.dumps({"ok": ok, "case_id": result.get("case_id"),
                      "status": result.get("status"),
                      "contract_keys": result.get("contract", {}).get("keys", []),
                      "output": str(output / "result.json")}, ensure_ascii=False))
    return 0 if ok else 1


def cmd_inspect(args):
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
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


def cmd_validate(args):
    draft_path = _path_of(args.draft)
    result_path = _path_of(args.result) if getattr(args, "result", None) else None
    draft, err = core.read_json(draft_path)
    if err:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    findings = core.validate_draft(draft)
    if result_path and Path(result_path).is_file():
        res, rerr = core.read_json(result_path)
        if rerr is None and isinstance(res, dict):
            keys = res.get("contract", {}).get("keys", []) or []
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    print(json.dumps({"ok": not errors, "findings": findings}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def cmd_build(args):
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    template = _path_of(args.template) if getattr(args, "template", None) else None
    draft, err = core.read_json(draft_path)
    if err:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        print(json.dumps({"ok": False, "errors": findings}, ensure_ascii=False, indent=2))
        return 1
    ok, err2, info = core.build_pptx(draft, out_path, template_path=template)
    if not ok:
        print(json.dumps({"ok": False, "errors": [err2]}, ensure_ascii=False))
        return 1
    ok_v, verr = core.validate_pptx(out_path)
    print(json.dumps({"ok": ok_v, "slides": info.get("slides"),
                      "inherited_template": info.get("inherited_template"),
                      "layout": info.get("layout"),
                      "warnings": info.get("warnings", []),
                      "pptx_validate": verr, "output": str(out_path)},
                     ensure_ascii=False))
    return 0 if ok_v else 1


def cmd_pdfpreview(args):
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    draft, err = core.read_json(draft_path)
    if err:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    ok, err2 = core.build_pdf_preview(draft, out_path)
    if not ok:
        print(json.dumps({"ok": False, "errors": [err2]}, ensure_ascii=False))
        return 1
    n = core.pdf_page_count(out_path)
    print(json.dumps({"ok": True, "pages": n, "slides": len(draft.get("slides") or []),
                      "output": str(out_path)}, ensure_ascii=False))
    return 0


def cmd_pdfpages(args):
    n = core.pdf_page_count(_path_of(args.pdf))
    print(json.dumps({"pages": n, "valid": n >= 0}, ensure_ascii=False))
    return 0


def cmd_finalize(args):
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    draft_path = _path_of(args.draft)
    pptx = _path_of(args.pptx) if getattr(args, "pptx", None) else None
    pdf = _path_of(args.pdf) if getattr(args, "pdf", None) else None
    preview = _path_of(args.preview) if getattr(args, "preview", None) else None

    result_path = output / "result.json"
    if result_path.is_file():
        result, err = core.read_json(result_path)
        result = result if isinstance(result, dict) else core.scaffold_result({})
    else:
        case, _ = _load_case(input_root)
        result = core.scaffold_result(case)

    draft, derr = core.read_json(draft_path)
    if derr:
        result.setdefault("errors", []).append(f"draft unavailable: {derr}")
        result["status"] = "input_error"
        core.write_json(result_path, result)
        print(json.dumps({"ok": False, "errors": [derr]}, ensure_ascii=False))
        return 1

    case, _ = _load_case(input_root)
    case_id, keys, _ = core.discover_contract(case)
    if not keys:
        keys = result.get("contract", {}).get("keys", []) or []

    result = core.finalize(result, draft, keys, pptx_path=pptx, pdf_path=pdf,
                           preview_path=preview, case_id=case_id)
    core.write_json(result_path, result)
    core.render_report(result, draft, output / "report.md")
    print(json.dumps({"ok": True, "case_id": result.get("case_id"),
                      "status": result.get("status"),
                      "slides": len(draft.get("slides") or []),
                      "result": str(result_path)}, ensure_ascii=False))
    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="论文转学术 PPT（slides-01）：证据溯源 + 不确定性台账 + 模板继承")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scaffold", help="立即落盘 partial result 骨架")
    s.add_argument("--input", default="/input")
    s.add_argument("--output", default="/app/output")
    s.add_argument("--status", default="partial")
    s.set_defaults(fn=cmd_scaffold)

    s = sub.add_parser("inspect", help="扫描输入材料与契约键")
    s.add_argument("--input", default="/input")
    s.set_defaults(fn=cmd_inspect)

    s = sub.add_parser("validate", help="校验 draft/result")
    s.add_argument("--draft", required=True)
    s.add_argument("--result")
    s.set_defaults(fn=cmd_validate)

    s = sub.add_parser("build-pptx", help="生成可编辑 pptx")
    s.add_argument("--draft", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--template")
    s.set_defaults(fn=cmd_build)

    s = sub.add_parser("pdf-preview", help="生成降级文本预览 PDF")
    s.add_argument("--draft", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_pdfpreview)

    s = sub.add_parser("pdf-pages", help="统计 PDF 页数")
    s.add_argument("--pdf", required=True)
    s.set_defaults(fn=cmd_pdfpages)

    s = sub.add_parser("finalize", help="合并并写最终 result.json + report.md")
    s.add_argument("--input", default="/input")
    s.add_argument("--output", default="/app/output")
    s.add_argument("--draft", required=True)
    s.add_argument("--pptx")
    s.add_argument("--pdf")
    s.add_argument("--preview")
    s.set_defaults(fn=cmd_finalize)

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    started = time.time()
    try:
        code = args.fn(args)
    except SystemExit:
        raise
    except Exception as exc:  # 意外异常 → 退出码 2，尽量不崩
        try:
            output = _path_of(getattr(args, "output", "/app/output"))
            core.ensure_dir(output)
            core.write_json(output / "result.json",
                            {"case_id": "unknown-case", "status": "input_error",
                             "errors": [f"unhandled: {exc!r}"],
                             "degradations": ["unhandled exception"]})
        except Exception:
            pass
        print(json.dumps({"ok": False, "error": repr(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
