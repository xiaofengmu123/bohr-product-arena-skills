#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — relation-arrow-fixer Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、解析 SVG、抽取关系真值、生成箭头校正计划与 graph.json
  render    把 graph.json 渲染/校正为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF 并测量参数
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json
  state     打印阶段时间戳（早落盘审计）

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    res = C.make_skeleton(summary)
    for w in warnings:
        res.setdefault("uncertainty", []).append({
            "item": "input", "reason": w, "impact": "可能无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    C.record_stage(a.work, "scaffold", "case_id=%s contract_keys=%d"
                   % (res["case_id"], len(res.get("runtime", {}).get("case_keys", []))))
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "materials": len(materials), "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)

    svg_files = [m for m in materials if m.lower().endswith(".svg")]
    graph = None
    if svg_files:
        src = svg_files[0]
        graph = C.parse_svg_graph(src)
        graph["mode"] = "edit"
        graph["source_svg"] = src
        graph["case_id"] = summary["case_id"]
        graph["warnings"] = graph.get("warnings", [])
    else:
        # 无 SVG：由 Agent 依据图片/文字重建图模型
        graph = {"mode": "rebuild", "source_svg": None,
                 "case_id": summary["case_id"], "nodes": [], "edges": [],
                 "warnings": ["未发现 SVG，需 Agent 重建图模型到 /app/work/graph.json"]}

    truth = C.extract_ground_truth(summary, materials)
    plan = C.build_correction_plan(graph, truth)
    graph["corrections"] = plan.get("corrections", [])
    graph["truth"] = truth
    graph["rules"] = summary.get("case_data", {}).get("rules") or {}
    graph["sources"] = summary.get("case_data", {}).get("sources") or []
    graph["source_ref"] = truth.get("source") or (os.path.basename(svg_files[0]) if svg_files else "")

    C.save_json(os.path.join(a.work, "graph.json"), C.sanitize_graph(graph))
    C.save_json(os.path.join(a.work, "correction_plan.json"), plan)

    report = {"case": {"case_id": summary["case_id"]},
              "materials": [os.path.basename(m) for m in materials],
              "warnings": warnings, "svg_parsed": bool(svg_files and graph.get("ok")),
              "corrections": len(plan.get("corrections", [])),
              "evidence": len(plan.get("evidence", []))}
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)

    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary))
    C.record_stage(a.work, "extract", "corrections=%d evidence=%d"
                   % (len(plan.get("corrections", [])), len(plan.get("evidence", []))))
    print(json.dumps({"ok": True, "case_id": summary["case_id"],
                      "svg": bool(svg_files), "corrections": len(plan.get("corrections", [])),
                      "evidence": len(plan.get("evidence", []))}, ensure_ascii=False))
    return 0


def cmd_render(a):
    result = C.render_svg(a.spec, a.out)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 2


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    C.record_stage(a.work, "export", "png=%s pdf=%s"
                   % (next((r["status"] for r in records if r["format"] == "png"), "?"),
                      next((r["status"] for r in records if r["format"] == "pdf"), "?")))
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.graph, a.plan, a.work)
    C.record_stage(a.work, "merge", "status=%s evidence=%d provenance=%d"
                   % (res.get("status"), len(res.get("evidence_map", [])),
                      len(res.get("provenance", []))))
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_state(a):
    st = C.load_json(os.path.join(a.work, "state.json"), {})
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="关系图箭头校正与版面重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取 SVG/真值")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="graph.json -> 校正后 SVG")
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
    m.add_argument("--graph", default="")
    m.add_argument("--plan", default="")
    m.set_defaults(func=cmd_merge)

    st = sub.add_parser("state", parents=[common], help="打印阶段时间戳")
    st.set_defaults(func=cmd_state)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": "%s: %s"
                          % (type(exc).__name__, exc)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
