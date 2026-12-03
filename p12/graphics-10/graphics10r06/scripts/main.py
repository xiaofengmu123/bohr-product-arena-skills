#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研绘图·规范导出与文件检查 Skill 的薄调度层。

子命令：
  scaffold  读取 case.json + task.md，写 plan.json / figure_model.json（骨架）/
            result.json（partial）。前 3 分钟内必须先调用一次。
  extract   发现材料并抽取 PDF 文本，写 /app/work/materials_text.json。
  render    把 figure_model.json 渲染为分层可编辑 SVG。
  export    把 SVG + 同一模型导出为 PNG / PDF，写 export_records.json。
  validate  校验 result.json 与产物（文件检查，退出码 0=通过 / 1=有 error）。
  merge     把 plan / figure_model / export 记录合并进 result.json 终版。

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
所有脚本只用 Python 标准库，路径全部用相对/参数传入。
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
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    plan = C.build_plan(case_path, task_path, materials, warnings)
    started = C.now_iso()
    C.save_json(os.path.join(a.work, "plan.json"), plan)
    model = C.bootstrap_model(plan, started)
    C.save_json(os.path.join(a.work, "figure_model.json"), model)
    res = C.make_skeleton(plan, started, a.out)
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _emit({"ok": True, "case_id": plan["case_id"], "out": out_path,
                  "plan": os.path.join(a.work, "plan.json"),
                  "model": os.path.join(a.work, "figure_model.json")})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    report = C.discover_material_text(materials, a.work)
    report["warnings"] = warnings
    report["case_path"] = case_path
    C.save_json(os.path.join(a.work, "materials_text.json"), report)
    # 若 result.json 尚不存在则补骨架（不覆盖已有产物）
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        plan = C.build_plan(case_path, task_path, materials, warnings)
        C.save_json(result_path, C.make_skeleton(plan, C.now_iso(), a.out))
    return _emit({"ok": True, "materials": len(materials),
                  "ocr_needed": report.get("ocr_needed", []),
                  "report": os.path.join(a.work, "materials_text.json")})


def cmd_render(a):
    model, err = C.load_json(a.model)
    if err or not isinstance(model, dict):
        return _emit({"ok": False, "error": err or "figure_model.json 不可解析"}) and 2
    C.render_svg(model, a.svg)
    inv = C.svg_inventory(a.svg)
    return _emit({"ok": inv.get("ok"), "out": a.svg, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg}) and 2
    if not os.path.exists(a.model):
        return _emit({"ok": False, "error": "figure_model.json 不存在: %s" % a.model}) and 2
    plan, _ = C.load_json(a.plan) if os.path.exists(a.plan) else ({"export_spec": {}}, None)
    export_spec = (plan or {}).get("export_spec") or {}
    records = C.export_svg(a.svg, a.model, a.out, a.work, export_spec)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    failed = [r for r in records if r.get("status") == "failed"]
    return _emit({"ok": not failed, "records": records}) and (0 if not failed else 1)


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir, a.work)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _emit({"ok": False, "error": "result.json 不存在"}) and 2
    res = C.merge_result(a.result, a.plan, a.model, a.work, status=a.status or None)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "provenance": len(res.get("provenance", []))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="科研绘图·规范导出与文件检查 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 plan/model 与 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取文本/证据线索")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> 分层 SVG")
    r.add_argument("--model", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG + 模型 -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--model", required=True)
    x.add_argument("--plan", default="")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并中间表示到 result.json 终版")
    m.add_argument("--result", required=True)
    m.add_argument("--plan", default="")
    m.add_argument("--model", default="")
    m.add_argument("--status", default="")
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
    except Exception as exc:  # noqa: BLE001
        return _emit({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}) and 1


if __name__ == "__main__":
    sys.exit(main())
