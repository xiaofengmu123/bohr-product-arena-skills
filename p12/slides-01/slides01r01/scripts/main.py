#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口（纯标准库，自定位包根）。

子命令为「可选单次工具」，不强求串成流水线：
  scaffold    立即落盘一版合法 partial result 骨架（前 3 分钟必须执行）
  inspect     扫描 /input，打印材料清单与 output_contract 键名
  validate    校验 draft.json 的证据账本 / 最终 result.json 的契约完整
  build-pptx  由 draft.json 生成可编辑 pptx（提供模板则继承其版式/主题）
  pdf-pages   统计 PDF 页数（验证「源文件页数 == 导出 PDF 页数」）
  finalize    合并骨架 + draft + 产物信息，写回最终 result.json

退出码：0=成功；1=业务性失败（输入缺失/校验不过，已写 errors）；2=意外异常。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core_impl as core  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEFAULT_INPUT = Path("/input")
DEFAULT_WORK = Path("/app/work")
DEFAULT_OUTPUT = Path("/app/output")


def _path_of(dest):
    if dest is None:
        return None
    p = Path(dest)
    return p if p.is_absolute() else (Path.cwd() / p)


def _load_case(input_root: Path):
    case, err = core.read_json(input_root / "case.json")
    if err:
        return {}, ["case.json unavailable: %s" % err]
    if not isinstance(case, dict):
        return {}, ["case.json not an object"]
    return case, []


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_scaffold(args) -> int:
    input_root = _path_of(getattr(args, "input", None)) or DEFAULT_INPUT
    output = _path_of(getattr(args, "output", None)) or DEFAULT_OUTPUT
    case, errs = _load_case(input_root)
    status = getattr(args, "status", "partial") or "partial"
    result = core.scaffold_result(case, status=status)
    for e in errs:
        result.setdefault("errors", []).append(e)
    core.ensure_dir(output)
    ok = core.write_json(output / "result.json", result)
    _emit({"ok": ok, "case_id": result.get("case_id"),
           "status": result.get("status"),
           "contract_keys": result.get("output_contract_keys"),
           "output": str(output / "result.json")})
    return 0 if ok else 1


def cmd_inspect(args) -> int:
    input_root = _path_of(getattr(args, "input", None)) or DEFAULT_INPUT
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
    draft, err = core.read_json(draft_path)
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    result_path = _path_of(getattr(args, "result", None))
    if result_path and result_path.is_file():
        res, rerr = core.read_json(result_path)
        if rerr is None and isinstance(res, dict):
            keys = res.get("output_contract_keys") or core.discover_contract(
                {"output_contract": res.get("output_contract")}
                if res.get("output_contract") else {})[1]
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    _emit({"ok": not errors, "findings": findings})
    return 0 if not errors else 1


def cmd_build(args) -> int:
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    template = _path_of(getattr(args, "template", None))
    draft, err = core.read_json(draft_path)
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        _emit({"ok": False, "errors": findings})
        return 1
    ok, err2, info = core.build_pptx(draft, out_path, template_path=template)
    if not ok:
        _emit({"ok": False, "errors": [err2]})
        return 1
    ok_v, verr = core.validate_pptx(out_path)
    _emit({
        "ok": ok_v,
        "slides": info.get("slides"),
        "inherited_template": info.get("inherited_template"),
        "pptx_validate": verr,
        "output": str(out_path),
    })
    return 0 if ok_v else 1


def cmd_pdfpages(args) -> int:
    n = core.pdf_page_count(_path_of(args.pdf))
    _emit({"pages": n, "valid": n >= 0})
    return 0


def cmd_finalize(args) -> int:
    output = _path_of(getattr(args, "output", None)) or DEFAULT_OUTPUT
    input_root = _path_of(getattr(args, "input", None)) or DEFAULT_INPUT
    draft_path = _path_of(getattr(args, "draft", None))
    pptx_path = _path_of(getattr(args, "pptx", None))
    pdf_path = _path_of(getattr(args, "pdf", None))

    case, errs = _load_case(input_root)
    draft = None
    if draft_path and draft_path.is_file():
        draft, derr = core.read_json(draft_path)
        if derr is not None:
            errs.append("draft.json unavailable: %s" % derr)
            draft = None

    result, findings, ok_write = core.finalize(
        input_root, output, DEFAULT_WORK, draft, pptx_path, pdf_path, case=case)
    for e in errs:
        result.setdefault("errors", []).append(e)
        if ok_write:
            core.write_json(output / "result.json", result)
    errors = [f for f in findings if f.get("level") == "error"]
    _emit({
        "ok": ok_write and not errors,
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "slides": len(result.get("content_map", [])),
        "evidence": len(result.get("evidence_map", [])),
        "numeric_facts": len(result.get("numeric_facts", [])),
        "findings": findings,
        "result": str(output / "result.json"),
    })
    return 0 if (ok_write and not errors) else 1


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="slides-01：论文转学术 PPT（证据账本强化版）",
    )
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scaffold", help="立即落盘 partial result 骨架")
    s.add_argument("--input", default=None)
    s.add_argument("--output", default=None)
    s.add_argument("--status", default="partial")
    s.set_defaults(func=cmd_scaffold)

    s = sub.add_parser("inspect", help="扫描输入材料与契约键名")
    s.add_argument("--input", default=None)
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("validate", help="校验 draft.json / result.json")
    s.add_argument("--draft", required=True)
    s.add_argument("--result", default=None)
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("build-pptx", help="由 draft.json 生成可编辑 pptx")
    s.add_argument("--draft", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--template", default=None)
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("pdf-pages", help="统计 PDF 页数")
    s.add_argument("--pdf", required=True)
    s.set_defaults(func=cmd_pdfpages)

    s = sub.add_parser("finalize", help="合并骨架+draft+产物信息写回 result.json")
    s.add_argument("--input", default=None)
    s.add_argument("--output", default=None)
    s.add_argument("--draft", default=None)
    s.add_argument("--pptx", default=None)
    s.add_argument("--pdf", default=None)
    s.set_defaults(func=cmd_finalize)

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print(traceback.format_exc(), file=sys.stderr)
        _emit({"ok": False, "errors": ["unexpected: %s: %s" % (type(e).__name__, e)]})
        return 2


if __name__ == "__main__":
    sys.exit(main())
