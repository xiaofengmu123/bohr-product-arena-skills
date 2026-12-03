#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial result.json + plan.json（前 3 分钟门禁）
  inspect   发现材料、解析数据表、构造 figure_model.json
  check     figure_model.json -> findings.json（每条规则都记录，pass 也记录）
  render    figure_model.json -> 分层可编辑 SVG，并保存 figure_scene.json
  export    SVG -> PNG/PDF（无外部渲染器时走纯 Python PNG fallback）
  validate  校验 result.json 契约与评分维度 coverage，写 validation_report.json
  merge     把 evidence_map/findings/export 合并进 result.json 并重算 coverage

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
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
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    started = C.now_iso()
    res = C.make_skeleton(summary, started)
    plan = C.make_plan(summary, started)
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法继续",
            "mitigation": "补足输入后重跑 scaffold",
        })
    if warnings:
        res["degradations"].extend(warnings)
    C.save_json(os.path.join(a.out, "result.json"), res)
    C.save_json(os.path.join(a.work, "plan.json"), plan)
    C.save_json(os.path.join(a.work, "rubric.json"), C.RUBRIC)
    return _emit({"ok": True, "case_id": res["case_id"],
                  "result": os.path.join(a.out, "result.json"),
                  "plan": os.path.join(a.work, "plan.json")})


def cmd_inspect(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        if low.endswith((".csv", ".xy", ".txt", ".dat", ".xye", ".ras", ".asc")):
            pts, meta = C.parse_xy_table(m)
            item["table"] = meta
            item["table"]["points"] = pts
        else:
            item["image_or_other"] = True
        report["materials"].append(item)
    model = C.build_figure_model(summary.get("case_id"), materials, report, C.now_iso())
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "figure_model.json"), model)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    return _emit({"ok": True, "materials": len(materials),
                  "series": len(model.get("series", [])),
                  "model": os.path.join(a.work, "figure_model.json")})


def cmd_check(a):
    model = C.load_json(a.model)
    if not model:
        return _emit({"ok": False, "error": "figure_model 缺失或不可解析: %s" % a.model})
    findings = C.check_model(model)
    os.makedirs(a.out, exist_ok=True)
    C.save_json(os.path.join(a.out, "findings.json"), findings)
    return _emit({"ok": True, "findings": len(findings),
                  "errors": sum(1 for f in findings if f["severity"] == "error"),
                  "path": os.path.join(a.out, "findings.json")})


def cmd_render(a):
    model = C.load_json(a.model)
    if not model:
        return _emit({"ok": False, "error": "figure_model 缺失或不可解析: %s" % a.model})
    scene = C.build_scene(model)
    C.render_svg(scene, a.svg)
    C.save_json(os.path.join(a.work, "figure_scene.json"), scene)
    inv = C.svg_inventory(a.svg)
    return _emit({"ok": True, "svg": a.svg, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    records = C.export_svg(a.svg, a.out, a.work)
    return _emit({"ok": True, "records": records})


def cmd_validate(a):
    issues, warnings, coverage, report = C.validate_result(a.result, a.output_dir, a.work)
    return _emit({"ok": not issues, "errors": issues, "warnings": warnings,
                  "rubric_coverage": coverage})


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _emit({"ok": False, "error": "result.json 不存在"})
    res = C.merge_result(a.result, a.work, a.output_dir)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "findings": len(res.get("findings", [])),
                  "export_files": len(res.get("export_files", [])),
                  "rubric_coverage": res.get("rubric_coverage", [])})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="XRD 图稿自查与修复 Skill 管线（评分维度对齐版）")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架 + plan.json")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现材料并构造 figure_model")
    i.set_defaults(func=cmd_inspect)

    c = sub.add_parser("check", parents=[common], help="figure_model -> findings.json")
    c.add_argument("--model", required=True)
    c.set_defaults(func=cmd_check)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG + scene")
    r.add_argument("--model", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与评分维度 coverage")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/findings/export")
    m.add_argument("--result", required=True)
    m.add_argument("--output-dir", default="/app/output")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args) or 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 — 任何异常都不让进程裸崩
        _emit({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
