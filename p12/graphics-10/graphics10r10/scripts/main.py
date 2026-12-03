#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-exporter 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold   解析 output_contract，写 manifest.json 与一版合法 result.json
  extract    发现材料并抽取 PDF/文本，写 /app/work/extraction_report.json
  render     figure_spec -> 分层可编辑 SVG
  export     SVG -> PNG/PDF 并记录参数
  verify     校验 result.json 契约与产物可打开性
  finalize   把 manifest 合并进 result.json（置 status）

所有路径均为相对/绝对参数，缺省指向 /input、/app/output、/app/work。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    case = C.load_json(case_path) if case_path else None
    summary = C.scan_case_and_task(case_path, task_path)
    fields, cw = C.parse_output_contract(case or {})
    m = C.make_manifest(case, summary, fields, cw)
    m["_contract_specs"] = fields
    for w in warnings:
        m["degradations"].append({"item": "input", "reason": w,
                                  "detail": "发现材料时告警"})
    C.save_json(os.path.join(a.work, "manifest.json"), m)
    C.save_json(os.path.join(a.out, "result.json"), C.result_from_manifest(m))
    _emit({"ok": True, "case_id": m["case_id"],
           "contract_fields": fields,
           "manifest": os.path.join(a.work, "manifest.json"),
           "result": os.path.join(a.out, "result.json")})
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    report = C.build_extraction_report(a.input, a.work)
    # 若 manifest 已存在则保留，不覆盖
    manifest_path = os.path.join(a.work, "manifest.json")
    if not os.path.exists(manifest_path):
        case_path, task_path, _m, _w = C.discover_inputs(a.input)
        case = C.load_json(case_path) if case_path else None
        summary = C.scan_case_and_task(case_path, task_path)
        fields, cw = C.parse_output_contract(case or {})
        m = C.make_manifest(case, summary, fields, cw)
        m["_contract_specs"] = fields
        C.save_json(manifest_path, m)
        C.save_json(os.path.join(a.out, "result.json"),
                    C.result_from_manifest(m))
    _emit({"ok": True, "materials": len(report.get("materials", [])),
           "ocr_needed": report.get("ocr_needed", []),
           "report": os.path.join(a.work, "extraction_report.json")})
    return 0


def cmd_render(a):
    spec = None
    spec_path = a.spec or os.path.join(a.work, "manifest.json")
    data = C.load_json(spec_path)
    if isinstance(data, dict) and "figure_spec" in data:
        spec = data["figure_spec"]
    else:
        spec = data
    if not isinstance(spec, dict) or not spec.get("nodes"):
        _emit({"ok": False,
               "error": "figure_spec 缺失或无可渲染节点: %s" % spec_path})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    C.render_svg(spec, a.svg)
    _emit({"ok": True, "svg": a.svg, **C.svg_inventory(a.svg)})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    _emit({"ok": True, "records": records})
    return 0


def cmd_verify(a):
    case_path, _t, _m, _w = C.discover_inputs(a.input)
    issues, warnings = C.validate_result(a.result, a.output_dir, case_path)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_finalize(a):
    manifest_path = a.manifest or os.path.join(a.work, "manifest.json")
    if not os.path.exists(manifest_path):
        _emit({"ok": False, "error": "manifest 不存在: %s" % manifest_path})
        return 2
    res = C.finalize(a.result, manifest_path)
    if res is None:
        return 2
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py", description="科研绘图 · 规范导出与文件检查管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写契约骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取文本")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec -> SVG")
    r.add_argument("--spec", default="", help="缺省取 work/manifest.json 内 figure_spec")
    r.add_argument("--svg", default="/app/output/figure.svg")
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("verify", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", default="/app/output/result.json")
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_verify)

    f = sub.add_parser("finalize", parents=[common], help="合并 manifest 到 result.json")
    f.add_argument("--result", default="/app/output/result.json")
    f.add_argument("--manifest", default="")
    f.set_defaults(func=cmd_finalize)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except (OSError, ValueError, KeyError) as exc:
        _emit({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
