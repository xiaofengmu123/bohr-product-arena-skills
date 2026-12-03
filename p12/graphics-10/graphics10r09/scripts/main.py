#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-lean 命令入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取 PDF 文本，写 /app/work 下的抽取报告
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF 并做文件检查
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings:
        res["uncertainty"].append({
            "item": "input", "reason": w,
            "impact": "可能缺少输入材料，无法继续完整抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out = os.path.join(a.out, "result.json")
    C.save_json(out, res)
    _print({"ok": True, "case_id": res["case_id"], "out": out,
            "materials": len(materials)})
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if m.lower().endswith(".pdf"):
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": sorted(index.keys()), "note": note,
                           "no_text_layer": not bool(index)}
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        os.makedirs(a.out, exist_ok=True)
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    _print({"ok": True, "materials": len(materials),
            "report": os.path.join(a.work, "extraction_report.json")})
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        _print({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    _print({"ok": True, "out": a.out, **inv})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _print({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _print({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    _print({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _print({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    _print({"ok": True, "status": res.get("status"),
            "evidence": len(res.get("evidence_map", [])),
            "provenance": len(res.get("provenance", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研绘图与规范导出 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取 PDF 文本")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as e:  # noqa: BLE001
        _print({"ok": False, "error": "未处理异常: %s" % e})
        return 3


if __name__ == "__main__":
    sys.exit(main())
