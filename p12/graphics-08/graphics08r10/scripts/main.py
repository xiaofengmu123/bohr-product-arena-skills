#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 生物实验样本计数与误差线 Skill 的薄调度层。

子命令（实现见 engine.py，全部只用 Python 标准库）：
  scaffold  解析 output_contract 并落盘契约键齐全的 partial 结果骨架
  extract   发现材料、解析表格、计算统计量，写 measurements/evidence/model
  check     机械校验 figure_model.json（结构、误差语义、quote 逐字命中）
  render    figure_model.json -> 分层可编辑 SVG
  export    SVG -> PNG/PDF（优先外部渲染器，缺失纯标准库兜底）
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence/provenance/content_map/compliance 合并进 result.json
  run       一键流水线（无人工介入基线，selftest 使用）

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
设计原则：任何一步中断或异常都保证 /app/output/result.json 是可解析的契约交付。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import engine as E  # noqa: E402


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    E.step("scaffold")
    E.record_change("scaffold", "skeleton", "解析契约并落盘 partial 骨架")
    inp = Path(a.input) if a.input else E.DEFAULT_INPUT
    out = Path(a.out) if a.out else E.DEFAULT_OUTPUT
    work = Path(a.work) if a.work else E.DEFAULT_WORK
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    case_path, task_path, materials, warnings = E.discover_inputs(inp)
    summary = E.scan_case(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)
    res = E.make_skeleton(summary, E.now_iso())
    if not summary.get("case_id") or summary["case_id"] == "unknown":
        res["uncertainty"].append({"item": "case.json", "reason": "未找到 case_id",
                                   "impact": "无法确认案例身份", "mitigation": "补足输入后重跑"})
    out_path = out / "result.json"
    E.write_json(out_path, res)
    _print({"ok": True, "case_id": res["case_id"], "out": str(out_path),
            "contract_keys": res.get("runtime", {}).get("contract_keys", [])})
    return 0


def cmd_extract(a):
    E.step("extract")
    inp = Path(a.input) if a.input else E.DEFAULT_INPUT
    out = Path(a.out) if a.out else E.DEFAULT_OUTPUT
    work = Path(a.work) if a.work else E.DEFAULT_WORK
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    case_path, task_path, materials, warnings = E.discover_inputs(inp)
    summary = E.scan_case(case_path, task_path)
    tables = []
    for m in materials:
        t = E.parse_table(m, work)
        if t:
            tables.append(t)
    best = max((t for t in tables if t.get("rows")),
               key=lambda t: len(t.get("rows")), default=None)
    measurements = E.build_measurements([best], summary["case_id"]) if best else []
    model = (E.build_figure_model_auto(summary["case_id"], summary["task_title"],
                                       measurements) if measurements else None)
    evidence = E.build_evidence_map(measurements, model) if model else []
    E.write_json(work / "measurements.json",
                 {"case_id": summary["case_id"], "measurements": measurements})
    if model:
        E.write_json(work / "figure_model.json", model)
    E.write_json(work / "evidence_map.json", evidence)
    E.write_json(work / "schema_notes.json",
                 {"case_id": summary["case_id"], "materials": len(materials),
                  "tables": len(tables), "measurements": len(measurements),
                  "auto_model_generated": bool(model),
                  "warnings": summary["warnings"] + warnings})
    # 骨架仍存在则不动，否则写一份 partial 骨架
    result_path = out / "result.json"
    if not result_path.exists():
        E.write_json(result_path, E.make_skeleton(summary, E.now_iso()))
    _print({"ok": True, "materials": len(materials), "tables": len(tables),
            "measurements": len(measurements),
            "auto_model": bool(model),
            "notes": str(work / "schema_notes.json")})
    return 0


def cmd_check(a):
    E.step("check")
    inp = Path(a.input) if a.input else E.DEFAULT_INPUT
    work = Path(a.work) if a.work else E.DEFAULT_WORK
    model, err = E.read_json(work / "figure_model.json")
    if err:
        _print({"ok": False, "error": err})
        return 2
    _, _, materials, _ = E.discover_inputs(inp)
    corpus = E.build_corpus(materials)
    fail_count, warn_count, items = E.check_model(model, corpus)
    E.write_json(work / "check_report.json",
                 {"fail": fail_count, "warn": warn_count, "items": items})
    for it in items:
        print("[%s] %s: %s" % (it["level"], it["id"], it["detail"]))
    _print({"stage": "check", "fail": fail_count, "warn": warn_count,
            "report": str(work / "check_report.json")})
    return 0 if fail_count == 0 else 1


def cmd_render(a):
    E.step("render")
    model, err = E.read_json(Path(a.model))
    if err or not isinstance(model, dict):
        _print({"ok": False, "error": "model 缺失或不可解析: %s" % (err or a.model)})
        return 2
    out_path = Path(a.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    E.write_text(out_path, E.render_svg(model))
    inv = E.svg_inventory(out_path)
    _print({"ok": True, "out": str(out_path), **inv})
    return 0


def cmd_export(a):
    E.step("export")
    out = Path(a.out) if a.out else E.DEFAULT_OUTPUT
    work = Path(a.work) if a.work else E.DEFAULT_WORK
    out.mkdir(parents=True, exist_ok=True)
    if not Path(a.svg).is_file():
        _print({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = E.export_svg(a.svg, out, work)
    _print({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    E.step("validate")
    issues, warnings = E.validate_result(a.result, a.output_dir)
    _print({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    E.step("merge")
    res = E.merge_result(a.result, a.evidence, a.model, a.work)
    _print({"ok": True, "status": res.get("status"),
            "evidence": len(res.get("evidence_map", [])),
            "provenance": len(res.get("provenance", []))})
    return 0


def cmd_run(a):
    res = E.run_pipeline(a.input, a.out, a.work)
    _print({"ok": True, "case_id": res.get("case_id"), "status": res.get("status"),
            "out": str(Path(a.out) / "result.json")})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="生物实验样本计数与误差线绘图 Skill")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default=None, help="输入目录（默认 /input）")
    common.add_argument("--case", default=None, help="case.json 路径")
    common.add_argument("--out", default=None, help="产物目录（默认 /app/output）")
    common.add_argument("--work", default=None, help="工作目录（默认 /app/work）")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析数据表")
    e.set_defaults(func=cmd_extract)

    c = sub.add_parser("check", parents=[common], help="机械校验 figure_model.json")
    c.set_defaults(func=cmd_check)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
    r.add_argument("--model", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default=None, help="产物目录")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/model 进 result.json")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--model", default="")
    m.set_defaults(func=cmd_merge)

    u = sub.add_parser("run", parents=[common], help="一键流水线")
    u.set_defaults(func=cmd_run)
    return ap


def _emergency(a, tb):
    try:
        inp = Path(a.input) if getattr(a, "input", None) else E.DEFAULT_INPUT
        out = Path(a.out) if getattr(a, "out", None) else E.DEFAULT_OUTPUT
        work = Path(a.work) if getattr(a, "work", None) else E.DEFAULT_WORK
    except Exception:
        inp, out, work = E.DEFAULT_INPUT, Path.cwd(), Path.cwd()
    try:
        case_path, task_path, _, _ = E.discover_inputs(inp)
        summary = E.scan_case(case_path, task_path)
    except Exception:
        summary = {"case_id": "unknown", "case_keys": [], "output_contract": None,
                   "task_title": "", "warnings": []}
    res = E.make_skeleton(summary, E.now_iso())
    res["status"] = "input_error"
    last = tb.strip().splitlines()[-1] if tb.strip() else "unknown"
    res["errors"] = ["未捕获异常: %s" % last]
    res["pending_human"] = ["查看 errors 字段定位问题"]
    try:
        E.write_json(out / "result.json", res)
    except OSError:
        pass
    _print({"stage": "emergency", "status": "input_error", "error": last})


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 0
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    handlers = {"scaffold": cmd_scaffold, "extract": cmd_extract,
                "check": cmd_check, "render": cmd_render, "export": cmd_export,
                "validate": cmd_validate, "merge": cmd_merge, "run": cmd_run}
    try:
        return handlers[args.cmd](args)
    except BaseException:
        _emergency(args, traceback.format_exc())
        return 0


if __name__ == "__main__":
    sys.exit(main())
