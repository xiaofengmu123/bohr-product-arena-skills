#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 生物实验样本计数与误差线绘图 Skill 的薄调度层（鲁棒性强化版）。

子命令（实现见 core_impl.py，全部只用 Python 标准库）：
  run       一键流水线：发现→解析→plan→model→render→export→merge（含全程防护）
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并解析数据表，写 extraction_report.json
  plan      生成 plan.json（抽取计划与决策）
  model     生成 figure_model.json（已解析值，渲染唯一事实来源）
  render    把 figure_model.json 确定性渲染为 figure.svg
  export    SVG -> PNG/PDF（探测外部渲染器，缺失如实降级）
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / figure_model 合并进 result.json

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


def cmd_run(a):
    res = C.run_pipeline(a.input, a.out, a.work)
    _emit({"ok": True, "case_id": res.get("case_id"), "status": res.get("status"),
           "degradation_level": res.get("robustness", {}).get("degradation_level"),
           "out": os.path.join(a.out, "result.json")})
    return 0


def cmd_scaffold(a):
    for d in (a.out, a.work):
        C.ensure_dir_safe(d)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.read_case_summary(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)
    res = C.make_skeleton(summary, C.now_iso())
    out_path = os.path.join(a.out, "result.json")
    C.write_json_failsafe(out_path, res, a.work)
    _emit({"ok": True, "case_id": res["case_id"], "out": out_path})
    return 0


def cmd_extract(a):
    C.ensure_dir_safe(a.work)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.read_case_summary(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)
    tables = []
    for m in materials:
        low = m.lower()
        if low.endswith(".json") and os.path.basename(m) != "case.json":
            tables.append(C.parse_table_safe(m))
        elif low.endswith((".csv", ".tsv", ".txt", ".dat", ".data", ".tab")):
            tables.append(C.parse_table_safe(m))
    report = {"case": summary, "materials": materials, "warnings": warnings,
              "tables": [{"path": t.get("path"), "kind": t.get("kind"),
                          "n_rows": len(t.get("rows") or []),
                          "header": t.get("header"), "warning": t.get("warnings")}
                         for t in tables]}
    C.write_json_atomic(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.write_json_failsafe(result_path, res, a.work)
    _emit({"ok": True, "materials": len(materials), "tables": len(tables),
           "report": os.path.join(a.work, "extraction_report.json")})
    return 0


def cmd_plan(a):
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.read_case_summary(case_path, task_path)
    tables = []
    for m in materials:
        low = m.lower()
        if low.endswith((".csv", ".tsv", ".txt", ".dat", ".data", ".tab")):
            tables.append(C.parse_table_safe(m))
        elif low.endswith(".json") and os.path.basename(m) != "case.json":
            tables.append(C.parse_table_safe(m))
    usable = [t for t in tables if t.get("rows")]
    if not usable:
        _emit({"ok": False, "error": "未解析到数据表"})
        return 2
    usable.sort(key=lambda t: (len(t.get("header") or []), len(t.get("rows") or [])),
                reverse=True)
    table = usable[0]
    mapping = C.detect_schema(table.get("header"), table.get("rows"))
    decisions = [{"subject": "figure_type", "decision": "bar_with_error",
                  "basis": "任务主题", "confidence": "confirmed"}]
    open_questions = []
    if mapping["error_col"] is None and mapping["error_lo_col"] is None \
            and mapping["error_hi_col"] is None:
        open_questions.append("未发现误差列")
    if mapping["n_col"] is None:
        open_questions.append("未发现 n 列")
    plan = C.build_plan(summary["case_id"],
                        {"materials": [os.path.basename(m) for m in materials]},
                        usable, mapping, decisions, open_questions)
    out = os.path.join(a.work, "plan.json")
    C.write_json_atomic(out, plan)
    _emit({"ok": True, "out": out, "schema": plan["schema"]})
    return 0


def cmd_model(a):
    plan = C.read_json_safe(a.plan).get("data")
    if not plan:
        _emit({"ok": False, "error": "plan.json 缺失或不可解析: %s" % a.plan})
        return 2
    tables = []
    for src in plan.get("data_sources", []):
        p = src.get("path")
        if p and os.path.exists(p):
            tables.append(C.parse_table_safe(p))
    usable = [t for t in tables if t.get("rows")]
    if not usable:
        _emit({"ok": False, "error": "plan 中无可用数据表"})
        return 2
    table = usable[0]
    schema = plan.get("schema", {})
    mapping = {k: schema.get(k) for k in C.FIELDS}
    mapping["confidence"] = schema.get("confidence", {})
    evidence = C.build_evidence_map(table, mapping)
    model = C.build_model(plan.get("case_id", "unknown"),
                          plan.get("title") or plan.get("task_title")
                          or "生物实验样本计数与误差线",
                          table, mapping, evidence, {"show_values": True})
    C.write_json_atomic(os.path.join(a.work, "evidence_map.json"), evidence)
    out = os.path.join(a.work, "figure_model.json")
    C.write_json_atomic(out, model)
    _emit({"ok": True, "out": out, "series": len(model["series"]),
           "categories": len(model["axes"]["x"]["categories"])})
    return 0


def cmd_render(a):
    model = C.read_json_safe(a.model).get("data")
    if not model:
        _emit({"ok": False, "error": "figure_model.json 缺失或不可解析: %s" % a.model})
        return 2
    C.ensure_dir_safe(os.path.dirname(os.path.abspath(a.out)) or ".")
    svg_text = C.render_svg(model, level=0)
    res = C.write_text_atomic(a.out, svg_text)
    if not res["ok"]:
        _emit({"ok": False, "error": res["error"]})
        return 2
    inv = C.svg_inventory(a.out)
    _emit({"ok": True, "out": a.out, **inv})
    return 0


def cmd_export(a):
    C.ensure_dir_safe(a.out)
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.write_json_atomic(os.path.join(a.work, "export_records.json"),
                        {"svg": a.svg, "records": records, "time": C.now_iso()})
    _emit({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.model, a.work)
    C.write_json_atomic(a.result, res)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="生物实验样本计数与误差线绘图 Skill")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    r = sub.add_parser("run", parents=[common], help="一键流水线")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析数据表")
    e.set_defaults(func=cmd_extract)

    p = sub.add_parser("plan", parents=[common], help="生成 plan.json")
    p.set_defaults(func=cmd_plan)

    m = sub.add_parser("model", parents=[common], help="生成 figure_model.json")
    m.add_argument("--plan", required=True)
    m.set_defaults(func=cmd_model)

    g = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
    g.add_argument("--model", required=True)
    g.add_argument("--svg", dest="out", required=True)
    g.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    mg = sub.add_parser("merge", parents=[common], help="合并 evidence_map/figure_model")
    mg.add_argument("--result", required=True)
    mg.add_argument("--evidence", default="")
    mg.add_argument("--model", default="")
    mg.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        _emit({"ok": False, "error": "被中断"})
        return 130
    except Exception as exc:  # noqa: BLE001 —— 命令行层兜底
        _emit({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
