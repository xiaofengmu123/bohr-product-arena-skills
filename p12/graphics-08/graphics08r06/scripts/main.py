#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 生物实验样本计数与误差线绘图 Skill 的薄调度层。

子命令（实现见 core_impl.py，全部只用 Python 标准库）：
  run       一键流水线：发现→解析→plan→model→render→export→merge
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


def cmd_run(a):
    res = C.run_pipeline(a.input, a.out, a.work)
    print(json.dumps({"ok": True, "case_id": res.get("case_id"),
                      "status": res.get("status"),
                      "out": os.path.join(a.out, "result.json")}, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)
    res = C.make_skeleton(summary, C.now_iso())
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    tables = []
    for m in materials:
        low = m.lower()
        if low.endswith((".csv", ".tsv", ".txt", ".dat", ".data", ".tab", ".json")):
            tables.append(C.parse_table(m))
    report = {"case": summary, "materials": materials, "warnings": warnings,
              "tables": [{"path": t.get("path"), "kind": t.get("kind"),
                          "n_rows": len(t.get("rows") or []),
                          "header": t.get("header"), "warning": t.get("warning")}
                         for t in tables]}
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "tables": len(tables),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_plan(a):
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    tables = []
    for m in materials:
        if m.lower().endswith((".csv", ".tsv", ".txt", ".dat", ".data", ".tab")):
            tables.append(C.parse_table(m))
    if not tables or not any(t.get("rows") for t in tables):
        print(json.dumps({"ok": False, "error": "未解析到数据表"}, ensure_ascii=False))
        return 2
    table = max((t for t in tables if t.get("rows")),
                key=lambda t: len(t.get("header") or []))
    mapping = C.detect_schema(table.get("header"), table.get("rows"))
    decisions = [{"subject": "figure_type", "decision": "bar_with_error",
                  "basis": "任务主题", "confidence": "confirmed"}]
    open_questions = [oq for oq in
                      (["未发现误差列"] if mapping["error_col"] is None and mapping["error_lo_col"] is None else [])
                      + (["未发现 n 列"] if mapping["n_col"] is None else [])]
    plan = C.build_plan(summary["case_id"],
                        {"materials": [os.path.basename(m) for m in materials]},
                        tables, mapping, decisions, open_questions)
    out = os.path.join(a.work, "plan.json")
    C.save_json(out, plan)
    print(json.dumps({"ok": True, "out": out, "schema": plan["schema"]}, ensure_ascii=False))
    return 0


def cmd_model(a):
    plan = C.load_json(a.plan)
    if not plan:
        print(json.dumps({"ok": False, "error": "plan.json 缺失: %s" % a.plan}, ensure_ascii=False))
        return 2
    tables = []
    for src in plan.get("data_sources", []):
        p = src.get("path")
        if p and os.path.exists(p):
            tables.append(C.parse_table(p))
    if not tables or not any(t.get("rows") for t in tables):
        print(json.dumps({"ok": False, "error": "plan 中无可用数据表"}, ensure_ascii=False))
        return 2
    table = tables[0]
    schema = plan.get("schema", {})
    mapping = {k: schema.get(k) for k in
               ("group_col", "value_col", "error_col", "error_lo_col", "error_hi_col",
                "n_col", "unit_col", "series_col")}
    mapping["confidence"] = schema.get("confidence", {})
    evidence = C.build_evidence_map(table, mapping)
    model = C.build_model(plan.get("case_id", "unknown"), plan.get("title") or
                          plan.get("task_title") or "生物实验样本计数与误差线",
                          table, mapping, evidence, {"show_values": True})
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)
    out = os.path.join(a.work, "figure_model.json")
    C.save_json(out, model)
    print(json.dumps({"ok": True, "out": out, "series": len(model["series"]),
                      "categories": len(model["axes"]["x"]["categories"])}, ensure_ascii=False))
    return 0


def cmd_render(a):
    model = C.load_json(a.model)
    if not model:
        print(json.dumps({"ok": False, "error": "figure_model.json 缺失或不可解析: %s" % a.model},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    svg_text = C.render_svg(model)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(svg_text)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg}, ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.model, a.work)
    C.save_json(a.result, res)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="生物实验样本计数与误差线绘图 Skill")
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
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
