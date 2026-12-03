#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-graph-arrow-layout Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并解析 SVG 元素 / 抽取 PDF 文本，写 /app/work/extraction_report.json
  plan      由 figure_model + 证据生成空校正计划骨架（Agent 后续填充 decisions）
  render    把 figure_model.json 渲染为分层可编辑 SVG
  export    把 figure_model/SVG 导出为 PNG 与 PDF（外部渲染器优先，纯 Python 兜底）
  validate  校验 result.json 契约与产物可打开性、模型↔图元一致性
  merge     把 evidence_map / plan / provenance 合并进 result.json
  pipeline  一条龙：scaffold -> extract -> render(占位模型) -> export -> validate

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out_json(payload):
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _out_json({"ok": True, "case_id": res["case_id"], "out": out_path})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "svg_index": {}, "pdf_index": {}}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m)}
        try:
            if low.endswith(".svg"):
                nodes, edges, markers, note = C.parse_svg_elements(m)
                item["svg"] = {"nodes": len(nodes), "edges": len(edges),
                               "markers": list(markers), "note": note}
                if nodes or edges or markers:
                    report["svg_index"][item["rel"]] = {
                        "nodes": nodes, "edges": edges, "markers": markers,
                        "note": note}
            elif low.endswith(".pdf"):
                index, note = C.extract_pdf_text(m, a.work)
                item["pdf"] = {"pages": list(index.keys()), "note": note}
                if index:
                    report["pdf_index"][item["rel"]] = index
                else:
                    item["pdf"]["no_text_layer"] = True
                    report.setdefault("ocr_needed", []).append(m)
        except Exception as e:  # noqa: BLE001
            item["error"] = "%s: %s" % (type(e).__name__, e)
            report.setdefault("degradations", []).append(item["path"])
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    return _out_json({"ok": True, "materials": len(materials),
                      "ocr_needed": report.get("ocr_needed", []),
                      "report": os.path.join(a.work, "extraction_report.json")})


def cmd_plan(a):
    spec = C.load_json(a.spec)
    if not spec:
        return _out_json({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec}) or 2
    plan = C.make_plan_skeleton(spec, a.evidence)
    os.makedirs(a.work, exist_ok=True)
    C.save_json(os.path.join(a.work, "plan.json"), plan)
    return _out_json({"ok": True, "decisions": len(plan.get("decisions", [])),
                      "out": os.path.join(a.work, "plan.json")})


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        return _out_json({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec}) or 2
    spec = C.normalize_model(spec)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    C.save_json(os.path.join(a.work, "figure_model.json"), spec)
    return _out_json({"ok": True, "out": a.out, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    spec = C.load_json(a.spec) if (a.spec and os.path.exists(a.spec)) else None
    records = C.export_figure(spec, a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _out_json({"ok": True, "records": records})


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    return _out_json({"ok": not issues, "errors": issues, "warnings": warnings})


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _out_json({"ok": False, "error": "result.json 不存在"}) or 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.plan, a.work)
    return _out_json({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))})


def cmd_pipeline(a):
    rc = cmd_scaffold(a)
    if rc:
        return rc
    rc = cmd_extract(a)
    if rc:
        return rc
    model = C.build_placeholder_model(a.input)
    spec_path = os.path.join(a.work, "figure_model.json")
    C.save_json(spec_path, model)
    plan = C.make_plan_skeleton(model, "")
    C.save_json(os.path.join(a.work, "plan.json"), plan)
    C.save_json(os.path.join(a.work, "evidence_map.json"), [])
    svg_path = os.path.join(a.out, "figure.svg")
    C.render_svg(model, svg_path)
    C.export_figure(model, svg_path, a.out, a.work)
    C.merge_result(os.path.join(a.out, "result.json"),
                   os.path.join(a.work, "evidence_map.json"),
                   spec_path, os.path.join(a.work, "plan.json"), a.work)
    issues, warnings = C.validate_result(os.path.join(a.out, "result.json"), a.out)
    return _out_json({"ok": not issues, "errors": issues, "warnings": warnings,
                      "svg": svg_path})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="科研关系图箭头校正与重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析 SVG/PDF")
    e.set_defaults(func=cmd_extract)

    p = sub.add_parser("plan", parents=[common], help="由模型生成校正计划骨架")
    p.add_argument("--spec", required=True)
    p.add_argument("--evidence", default="")
    p.set_defaults(func=cmd_plan)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="导出 PNG/PDF")
    x.add_argument("--spec", default="")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/plan/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--plan", default="")
    m.set_defaults(func=cmd_merge)

    pl = sub.add_parser("pipeline", parents=[common], help="一条龙骨架流水线")
    pl.set_defaults(func=cmd_pipeline)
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
