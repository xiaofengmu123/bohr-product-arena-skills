#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口。子命令为「可选单次工具」，不要求串成流水线：

  scaffold   立即落盘一版合法 partial result 骨架（开跑前 3 分钟必须执行）
  inspect    扫描 /input，打印材料清单与 output_contract 键名
  validate   校验 draft.json 的证据溯源 / result.json 的契约完整
  build-pptx 由 draft.json 生成可编辑 pptx（提供模板则继承其 master/layout/theme）
  pdf-pages  统计 PDF 页数（验证「源文件页数 == 导出 PDF 页数」）
  finalize   合并骨架 + draft + 产物信息，回填 output_contract 全部键 + 信封字段

退出码约定：0=成功；1=业务性失败（输入缺失/校验不过，已写 errors）；2=意外异常。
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
DEFAULT_OUTPUT = Path("/app/output")


def _load_case(input_root: Path):
    case, err = core.read_json(input_root / "case.json")
    if err:
        return {}, [f"case.json 不可用: {err}"]
    return (case if isinstance(case, dict) else {}), []


def cmd_scaffold(args) -> int:
    input_root = Path(args.input) if args.input else DEFAULT_INPUT
    output = Path(args.output) if args.output else DEFAULT_OUTPUT
    case, errs = _load_case(input_root)
    result = core.scaffold_result(case, status=getattr(args, "status", None) or "partial")
    for e in errs:
        result.setdefault("errors", []).append(e)
    ok = core.write_json(output / "result.json", result)
    print(json.dumps({
        "ok": ok, "case_id": result.get("case_id"), "status": result.get("status"),
        "contract_keys": [k for k in result if k not in
                          {"status", "sources", "uncertainty", "pending_human",
                           "errors", "degradations", "exceptions", "change_log",
                           "runtime", "evidence_map", "content_map", "artifacts"}],
        "output": str(output / "result.json"),
    }, ensure_ascii=False))
    return 0 if ok else 1


def cmd_inspect(args) -> int:
    input_root = Path(args.input) if args.input else DEFAULT_INPUT
    case, errs = _load_case(input_root)
    case_id, keys, degraded = core.discover_contract(case)
    items = core.inventory_input(input_root)
    print(json.dumps({
        "case_id": case_id,
        "output_contract_keys": keys,
        "contract_degraded": degraded,
        "materials": items,
        "errors": errs,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_validate(args) -> int:
    draft, err = core.read_json(Path(args.draft))
    if err:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    findings = core.validate_draft(draft)
    if getattr(args, "result", None):
        res, rerr = core.read_json(Path(args.result))
        if rerr is None and isinstance(res, dict):
            _, keys, _ = core.discover_contract(res if res.get("output_contract") else {})
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    print(json.dumps({"ok": not errors, "findings": findings},
                     ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def cmd_build(args) -> int:
    draft, err = core.read_json(Path(args.draft))
    if err:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        print(json.dumps({"ok": False, "errors": findings}, ensure_ascii=False, indent=2))
        return 1
    ok, err2, info = core.build_pptx(draft, Path(args.out),
                                     template_path=getattr(args, "template", None))
    if not ok:
        print(json.dumps({"ok": False, "errors": [err2]}, ensure_ascii=False))
        return 1
    ok_v, verr = core.validate_pptx(Path(args.out))
    print(json.dumps({
        "ok": ok_v, "slides": info.get("slides"),
        "inherited_template": info.get("inherited_template"),
        "pptx_validate": verr, "degradations": info.get("degradations"),
        "output": str(args.out),
    }, ensure_ascii=False))
    return 0 if ok_v else 1


def cmd_pdfpages(args) -> int:
    n = core.pdf_page_count(Path(args.pdf))
    print(json.dumps({"pages": n, "valid": n >= 0}, ensure_ascii=False))
    return 0


def cmd_finalize(args) -> int:
    output = Path(args.output) if args.output else DEFAULT_OUTPUT
    input_root = Path(args.input) if args.input else DEFAULT_INPUT
    draft = None
    if getattr(args, "draft", None):
        draft, _ = core.read_json(Path(args.draft))
    result_path = output / "result.json"
    if result_path.is_file():
        result, err = core.read_json(result_path)
        result = result if isinstance(result, dict) else {}
        contract_keys = None
    else:
        case, _ = _load_case(input_root)
        result = core.scaffold_result(case)
        _, contract_keys, _ = core.discover_contract(case)
    result = core.finalize_result(
        result, draft,
        pptx_path=getattr(args, "pptx", None),
        pdf_path=getattr(args, "pdf", None),
        input_root=input_root,
        contract_keys=contract_keys,
    )
    ok = core.write_json(result_path, result)
    print(json.dumps({
        "ok": ok, "case_id": result.get("case_id"), "status": result.get("status"),
        "change_log_entries": len(result.get("change_log") or []),
        "evidence_map_entries": len(result.get("evidence_map") or []),
        "output": str(result_path),
    }, ensure_ascii=False))
    return 0 if ok else 1


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="论文转学术 PPT Skill 的工具入口（纯标准库）",
    )
    sub = p.add_subparsers(dest="command")

    s = sub.add_parser("scaffold", help="落盘 partial result 骨架")
    s.add_argument("--input", default=None)
    s.add_argument("--output", default=None)
    s.add_argument("--status", default="partial")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", help="扫描输入材料与契约")
    i.add_argument("--input", default=None)
    i.set_defaults(func=cmd_inspect)

    v = sub.add_parser("validate", help="校验 draft/result")
    v.add_argument("--draft", required=True)
    v.add_argument("--result", default=None)
    v.set_defaults(func=cmd_validate)

    b = sub.add_parser("build-pptx", help="生成可编辑 pptx")
    b.add_argument("--draft", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--template", default=None)
    b.set_defaults(func=cmd_build)

    pp = sub.add_parser("pdf-pages", help="统计 PDF 页数")
    pp.add_argument("--pdf", required=True)
    pp.set_defaults(func=cmd_pdfpages)

    f = sub.add_parser("finalize", help="合并并回填最终 result.json")
    f.add_argument("--input", default=None)
    f.add_argument("--output", default=None)
    f.add_argument("--draft", default=None)
    f.add_argument("--pptx", default=None)
    f.add_argument("--pdf", default=None)
    f.set_defaults(func=cmd_finalize)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001 —— 意外异常也要落诊断，不静默崩溃
        print(json.dumps({"ok": False, "unexpected_error": repr(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
