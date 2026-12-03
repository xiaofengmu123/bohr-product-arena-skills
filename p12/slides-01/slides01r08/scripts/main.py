#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口。子命令为「可选单次工具」，不必串成流水线：

  scaffold    立即落盘一版合法 partial 结果骨架（前 3 分钟必须执行）
  inspect     扫描 /input，打印材料清单与 output_contract 键名
  validate    校验 draft.json 证据溯源 / result.json 契约完整
  build-pptx  由 draft.json 生成可编辑 pptx（提供模板则沿用其 master/layout/theme）
  pdf-pages   统计 PDF 页数（验证「源文件页数 == 导出 PDF 页数」）
  finalize    合并骨架 + draft + 产物信息，写回最终 result.json

退出码约定：0=成功；1=业务性失败（输入缺失/校验不过，已写 errors）；2=意外异常。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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


def _load_case(input_root):
    case, err = core.read_json(input_root / "case.json")
    if err:
        return {}, [f"case.json unavailable: {err}"]
    return (case if isinstance(case, dict) else {}), []


def cmd_scaffold(args):
    input_root = _path_of(getattr(args, "input", None)) or DEFAULT_INPUT
    output = _path_of(getattr(args, "output", None)) or DEFAULT_OUTPUT
    case, errs = _load_case(input_root)
    result = core.scaffold_result(case, status=getattr(args, "status", "partial") or "partial")
    for e in errs:
        result.setdefault("errors", []).append(e)
    core.ensure_dir(output)
    ok = core.write_json(output / "result.json", result)
    print(json.dumps({"ok": ok, "case_id": result.get("case_id"),
                      "status": result.get("status"), "output": str(output / "result.json")},
                     ensure_ascii=False))
    return 0 if ok else 1


def cmd_inspect(args):
    input_root = _path_of(getattr(args, "input", None)) or DEFAULT_INPUT
    case, errs = _load_case(input_root)
    case_id, keys, degraded = core.discover_contract(case)
    items, degradations = core.inventory_input(input_root)
    report = {
        "case_id": case_id,
        "output_contract_keys": keys,
        "contract_degraded": degraded,
        "materials": items,
        "degradations": degradations,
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
    if result_path and result_path.is_file():
        res, rerr = core.read_json(result_path)
        if rerr is None and isinstance(res, dict):
            keys, _, _ = core.discover_contract({"output_contract": res.get("output_contract")} if res.get("output_contract") else {})
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    print(json.dumps({"ok": not errors, "findings": findings}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def cmd_build(args):
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    template = _path_of(getattr(args, "template", None))
    media_root = _path_of(getattr(args, "media_root", None)) or Path("/input")
    draft, err = core.read_json(draft_path)
    if err:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        print(json.dumps({"ok": False, "errors": findings}, ensure_ascii=False, indent=2))
        return 1
    ok, err2, info = core.build_pptx(draft, out_path, template_path=template, media_root=str(media_root))
    if not ok:
        print(json.dumps({"ok": False, "errors": [err2]}, ensure_ascii=False))
        return 1
    ok_v, verr = core.validate_pptx(out_path)
    print(json.dumps({"ok": ok_v, "slides": info.get("slides"),
                      "inherited_template": info.get("inherited_template"),
                      "layout": info.get("layout"),
                      "degradations": info.get("degradations", []),
                      "pptx_validate": verr, "output": str(out_path)}, ensure_ascii=False))
    return 0 if ok_v else 1


def cmd_pdfpages(args):
    n = core.pdf_page_count(_path_of(args.pdf))
    print(json.dumps({"pages": n, "valid": n >= 0}, ensure_ascii=False))
    return 0


def cmd_finalize(args):
    output = _path_of(getattr(args, "output", None)) or DEFAULT_OUTPUT
    input_root = _path_of(getattr(args, "input", None)) or DEFAULT_INPUT
    draft_path = _path_of(getattr(args, "draft", None))
    pptx_path = _path_of(getattr(args, "pptx", None))
    pdf_path = _path_of(getattr(args, "pdf", None))

    result_path = output / "result.json"
    if result_path.is_file():
        result, err = core.read_json(result_path)
        result = result if isinstance(result, dict) else core.scaffold_result({})
    else:
        case, _ = _load_case(input_root)
        result = core.scaffold_result(case)

    case, _ = _load_case(input_root)
    case_id, keys, _ = core.discover_contract(case)
    if case_id != "unknown-case":
        result["case_id"] = case_id
    for key in keys:
        result.setdefault(key, None)

    draft = None
    if draft_path and draft_path.is_file():
        draft, derr = core.read_json(draft_path)
        if derr is not None:
            result.setdefault("errors", []).append("draft read failed: %s" % derr)

    if draft and isinstance(draft, dict):
        slides = draft.get("slides") or []
        content_map = []
        evidence_map = []
        for s in slides:
            content_map.append({
                "page_id": s.get("index"),
                "role": s.get("role"),
                "claim": s.get("claim"),
                "title": s.get("title"),
                "bullets": s.get("bullets") or [],
                "speaker_notes": s.get("speaker_notes"),
            })
            evidence_map.append({
                "page_id": s.get("index"),
                "role": s.get("role"),
                "claim": s.get("claim"),
                "numeric_inference": bool(s.get("numeric_inference")),
                "evidence": s.get("evidence") or [],
            })
        # 回填 content_map 契约键（按值类型自适应）
        for key in keys:
            if key == "content_map":
                result[key] = content_map
            elif key in ("evidence_map", "evidence"):
                result[key] = evidence_map
        result["evidence_map"] = evidence_map
        meta = draft.get("meta") if isinstance(draft.get("meta"), dict) else {}
        if meta.get("title"):
            result.setdefault("title", meta["title"])

    if pptx_path and pptx_path.is_file():
        result["editable_source"] = "presentation.pptx"
        ok_v, verr = core.validate_pptx(pptx_path)
        result["pptx_validate"] = {"ok": ok_v, "detail": verr}
    if pdf_path and pdf_path.is_file():
        result["export_artifact"] = "presentation.pdf"
        pdf_n = core.pdf_page_count(pdf_path)
        pptx_n = None
        if pptx_path and pptx_path.is_file():
            _, _tmp = core.validate_pptx(pptx_path)
            m = __import__("re").search(r"(\d+) slide parts", _tmp or "")
            pptx_n = int(m.group(1)) if m else None
        result["page_count_check"] = {"pdf_pages": pdf_n, "pptx_slides": pptx_n,
                                      "consistent": (pdf_n == pptx_n) if pptx_n is not None else None}

    # 来源与运行时
    items, _ = core.inventory_input(input_root)
    sources = [{"path": i["path"], "kind": i["kind"]} for i in items if i["kind"] in ("pdf", "template_pptx", "markdown", "text", "json")]
    if sources:
        result["sources"] = sources
    rt = result.get("runtime") if isinstance(result.get("runtime"), dict) else {"started": core._timestamp()}
    rt["seconds"] = int(time.time() - _parse_ts(rt.get("started"))) if rt.get("started") else 0
    rt["finished"] = core._timestamp()
    result["runtime"] = rt
    result.setdefault("change_log", []).append({"t": core._timestamp(), "action": "finalize"})

    # 状态决策：有 errors 且无产物 → input_error / partial
    if not result.get("status") or result.get("status") == "partial":
        result["status"] = "ok" if (result.get("editable_source") or result.get("content_map")) else "partial"
    ok = core.write_json(result_path, result)
    print(json.dumps({"ok": ok, "case_id": result.get("case_id"), "status": result.get("status"),
                      "output": str(result_path)}, ensure_ascii=False))
    return 0 if ok else 1


def _parse_ts(s):
    if not s:
        return 0.0
    try:
        from datetime import datetime
        return datetime.fromisoformat(s).timestamp()
    except (ValueError, TypeError):
        return 0.0


def build_parser():
    p = argparse.ArgumentParser(prog="slides-01", description="论文转学术 PPT Skill 工具集")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scaffold", help="落盘 partial result 骨架")
    s.add_argument("--input", default=None)
    s.add_argument("--output", default=None)
    s.add_argument("--status", default="partial")
    s.set_defaults(func=cmd_scaffold)

    s = sub.add_parser("inspect", help="扫描输入目录")
    s.add_argument("--input", default=None)
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("validate", help="校验 draft/result")
    s.add_argument("--draft", required=True)
    s.add_argument("--result", default=None)
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("build-pptx", help="由 draft 生成 pptx")
    s.add_argument("--draft", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--template", default=None)
    s.add_argument("--media-root", default=None)
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("pdf-pages", help="统计 PDF 页数")
    s.add_argument("--pdf", required=True)
    s.set_defaults(func=cmd_pdfpages)

    s = sub.add_parser("finalize", help="合并写入最终 result.json")
    s.add_argument("--input", default=None)
    s.add_argument("--output", default=None)
    s.add_argument("--draft", default=None)
    s.add_argument("--pptx", default=None)
    s.add_argument("--pdf", default=None)
    s.set_defaults(func=cmd_finalize)
    return p


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        return args.func(args)
    except SystemExit:
        raise
    except Exception as exc:  # 意外异常 → 退出码 2，不吞掉 SystemExit
        print(json.dumps({"ok": False, "fatal": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
