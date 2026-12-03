#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研图「文字修正与中英双语排版」Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取 SVG/PDF 文本，写 /app/work/text_inventory.json
  prepare   由文本清单生成 figure_spec.json 模板（模型随后填写改字与双语）
  render    把 figure_spec.json 原位改写成可编辑双语 SVG
  export    把 SVG 导出为 PNG/PDF 并测量参数
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json
  pipeline  应急全自动：scaffold -> extract -> prepare（不替代模型语义工作）

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    for d in (a.out, a.work):
        os.makedirs(d, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
    for w in warnings:
        res["uncertainty"].append({"item": "input", "reason": w,
                                   "impact": "输入不完整", "mitigation": "补足输入"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _emit({"ok": True, "case_id": res["case_id"], "status": res["status"], "out": out_path})
    return 0


def cmd_extract(a):
    for d in (a.out, a.work):
        os.makedirs(d, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    inventory = C.build_inventory(materials, a.work)
    C.save_json(os.path.join(a.work, "text_inventory.json"), inventory)

    report = {"case": summary, "materials": [], "warnings": warnings,
              "pdf_index": {}, "ocr_needed": inventory.get("ocr_needed", [])}
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        item = {"path": m, "rel": os.path.basename(m), "bytes": os.path.getsize(m)}
        if ext == ".pdf":
            index, note = C.extract_pdf_text(m, a.work)
            item["pdf"] = {"pages": list(index.keys()), "note": note}
            if not index:
                item["pdf"]["no_text_layer"] = True
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)

    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    _emit({"ok": True, "materials": len(materials),
           "text_items": len(inventory.get("items", [])),
           "ocr_needed": inventory.get("ocr_needed", []),
           "report": os.path.join(a.work, "extraction_report.json"),
           "inventory": os.path.join(a.work, "text_inventory.json")})
    return 0


def cmd_prepare(a):
    for d in (a.out, a.work):
        os.makedirs(d, exist_ok=True)
    inv_path = os.path.join(a.work, "text_inventory.json")
    inventory = C.load_json(inv_path)
    if not inventory:
        # 无清单时重新抽取一次
        case_path, task_path, materials, _w = C.discover_inputs(a.input)
        inventory = C.build_inventory(materials, a.work)
        C.save_json(inv_path, inventory)
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    spec = C.build_spec_template(inventory, summary.get("case_id", "unknown"))
    spec_path = os.path.join(a.work, "figure_spec.json")
    C.save_json(spec_path, spec)
    _emit({"ok": True, "texts": len(spec.get("texts", [])), "spec": spec_path})
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    applied, missing = C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    _emit({"ok": True, "out": a.out, "applied": applied,
           "missing": missing, **inv})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    fonts = C.discover_fonts()
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "fonts": fonts, "time": C.now_iso()})
    _emit({"ok": True, "records": records, "fonts": fonts})
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", []))})
    return 0


def cmd_pipeline(a):
    res, _report, _inv, _spec = C.run_pipeline(a.input, a.out, a.work)
    _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
           "note": "pipeline 仅完成骨架/抽取/模板，语义改字与双语需模型填写 figure_spec.json"})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研图文字修正与中英双语排版 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    for name, help_txt in (
        ("scaffold", "写 partial 结果骨架（前 3 分钟必须先调用）"),
        ("extract", "发现材料并抽取 SVG/PDF 文本"),
        ("prepare", "由文本清单生成 figure_spec.json 模板"),
        ("pipeline", "应急全自动：scaffold+extract+prepare"),
    ):
        s = sub.add_parser(name, parents=[common], help=help_txt)
        s.set_defaults(func=globals()["cmd_" + name])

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
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
