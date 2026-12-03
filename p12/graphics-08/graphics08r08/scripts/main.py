#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 生物实验样本计数与误差线 Skill 的薄调度层（实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、解析数据表、计算统计量，写 figure_spec 与 evidence_map
  render    figure_spec.json -> 分层可编辑 SVG
  export    SVG -> PNG/PDF（多工具降级）
  validate  校验 result.json 契约与产物合法性
  merge     把 evidence_map / provenance 合并进 result.json 并判定 status
  run       一键完整管线（scaffold -> extract -> render -> export -> merge -> validate）

默认（无子命令）：打印帮助，退出 0；不静默覆盖正式产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary)
    if summary["case_id"] == "unknown" and not summary.get("contract_keys"):
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    groups, evidence, sources, parse_warnings = C.analyze_materials(
        materials, a.input, summary.get("hints", {}))
    all_warn = warnings + parse_warnings
    spec = C.build_spec(summary, groups, summary.get("hints", {}))
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)
    C.save_json(os.path.join(a.work, "extraction_report.json"), {
        "case": summary, "materials": [os.path.relpath(m, a.input) for m in materials],
        "groups": len(groups), "warnings": all_warn,
        "sources": sources, "time": C.now_iso(),
    })
    # 更新 result.json（保留骨架，增量写入）
    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path)
    if not isinstance(res, dict):
        res = C.make_skeleton(summary)
    res["sources"] = sources
    res["statistics"] = [{k: g.get(k) for k in
                          ("id", "label", "n", "mean", "sd", "sem", "ci95_lo", "ci95_hi")}
                         for g in groups]
    res["uncertainty"] = list(res.get("uncertainty", [])) + [
        w for w in all_warn if isinstance(w, dict)]
    # 默认误差类型未指定时如实记录
    if not (summary.get("hints", {}).get("error_type")
            or summary.get("hints", {}).get("errorbar_type")):
        res["uncertainty"].append({
            "item": "error_type",
            "reason": "case.json 未指定误差线类型",
            "impact": "图中误差线按默认 SEM 绘制",
            "mitigation": "在 case.json hints.error_type 中显式指定 SD/SEM/CI95",
        })
    C._record_change(res, "extract",
                     "发现材料 %d 个，解析 %d 组样本" % (len(materials), len(groups)))
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "groups": len(groups),
                      "evidence": len(evidence),
                      "spec": os.path.join(a.work, "figure_spec.json")},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键管线。"""
    r1 = cmd_scaffold(a)
    if r1:
        return r1
    r2 = cmd_extract(a)
    if r2:
        return r2
    spec_path = os.path.join(a.work, "figure_spec.json")
    if not os.path.isfile(spec_path):
        print(json.dumps({"ok": False, "error": "figure_spec.json 缺失"}, ensure_ascii=False))
        return 2
    svg_path = os.path.join(a.out, "figure.svg")
    r3 = cmd_render(argparse.Namespace(spec=spec_path, out=svg_path))
    if r3:
        return r3
    r4 = cmd_export(argparse.Namespace(svg=svg_path, out=a.out, work=a.work))
    if r4:
        return r4
    # 把 export_records 写回 result.json
    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path) or {}
    recs = C.load_json(os.path.join(a.work, "export_records.json"))
    if isinstance(recs, dict) and isinstance(recs.get("records"), list):
        res["export_files"] = recs["records"]
    res["editable_source_files"] = [{
        "path": "figure.svg", "kind": "svg", "layers": True,
        "editable_text": True, "note": "分层可编辑；图元带 data-evidence-id"}]
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    C.save_json(result_path, res)
    r5 = cmd_merge(argparse.Namespace(
        result=result_path,
        evidence=os.path.join(a.work, "evidence_map.json"),
        spec=spec_path, work=a.work))
    if r5:
        return r5
    issues, warnings = C.validate_result(result_path, a.out)
    ok = not issues
    print(json.dumps({"ok": ok, "errors": issues, "warnings": warnings,
                      "result": result_path}, ensure_ascii=False))
    return 0 if ok else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="生物实验样本计数与误差线 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析数据表")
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

    run = sub.add_parser("run", parents=[common], help="一键完整管线")
    run.set_defaults(func=cmd_run)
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
