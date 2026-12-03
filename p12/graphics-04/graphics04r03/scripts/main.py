#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-text-bilingual Skill 入口（薄调度层）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract    发现材料并抽取 SVG/PDF 文字，写 /app/work 下的清单
  render     把 text_plan.json 应用为修正/双语 SVG
  export     把 SVG 导出为 PNG/PDF（缺渲染器时如实标 failed）
  validate   校验 result.json 契约与产物可打开性
  merge      把 evidence_map / provenance / export 记录合并进 result.json

默认（无子命令）：打印帮助，退出 0；不静默覆盖已有产物。
所有脚本只用 Python 标准库，路径用相对路径从 Skill 根目录调用。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _dump(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    C.save_json is not None
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法回填案例标识与 output_contract", "mitigation": "补足输入后重跑 scaffold"})
    for w in warnings:
        res["degradations"].append({"item": "input", "reason": w, "impact": "跳过", "mitigation": ""})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _dump({"ok": True, "case_id": res["case_id"], "out": out_path})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "svg_texts": {}, "pdf_pages": {}, "raster_files": []}
    for m in materials:
        rel = os.path.relpath(m, a.input)
        low = m.lower()
        item = {"path": m, "rel": rel, "bytes": os.path.getsize(m)}
        if low.endswith(".svg"):
            texts, note = C.extract_svg_texts(m)
            item["text_count"] = len(texts)
            item["note"] = note
            report["svg_texts"][rel] = texts
        elif low.endswith(".pdf"):
            pages, note = C.extract_pdf_texts(m)
            item["pages"] = len(pages)
            item["note"] = note
            report["pdf_pages"][rel] = pages
        elif low.endswith((".png", ".jpg", ".jpeg")):
            item["note"] = "栅格图，无文本层；需 OCR 或人工读图抽取文字"
            report["raster_files"].append(rel)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.isfile(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    _dump({"ok": True, "materials": len(materials),
           "svg_texts": {k: len(v) for k, v in report["svg_texts"].items()},
           "raster_files": report["raster_files"],
           "report": os.path.join(a.work, "extraction_report.json")})


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        _dump({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    try:
        note = C.render_svg(a.spec, a.out, a.input)
    except ValueError as e:
        _dump({"ok": False, "error": str(e)})
        return 2
    inv = C.svg_inventory(a.out)
    os.makedirs(a.work, exist_ok=True)
    C.save_json(os.path.join(a.work, "render_records.json"),
                {"svg": a.out, "inventory": inv, "note": note, "time": C.now_iso()})
    _dump({"ok": True, "out": a.out, "note": note, "text_count": inv.get("text_count", 0)})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.isfile(a.svg):
        _dump({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    _dump({"ok": True, "records": records})


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    _dump({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.isfile(a.result):
        _dump({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    _dump({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", []))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研图表文字修正与双语排版 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取文字")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="text_plan.json -> 双语 SVG")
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

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/provenance")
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
    return a.func(a) or 0


if __name__ == "__main__":
    sys.exit(main())
