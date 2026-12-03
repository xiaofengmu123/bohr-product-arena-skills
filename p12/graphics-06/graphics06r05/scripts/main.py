#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 电池充放电与循环性能作图 Skill 的薄调度入口。

子命令（从 Skill 根目录用相对路径调用，缺省路径对齐运行时容器）：
  scaffold  先落盘一版合法的 partial result.json（前 3 分钟内必须调用一次）
  extract   发现材料并解析数据表，写 /app/work/extraction_report.json
  spec      由数据表构建 figure_spec.json（可编辑，改后重跑 render 即重绘）
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF 并测量参数，缺转换器时如实降级
  validate  校验 result.json 契约、证据溯源与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json
  run       全流程便捷入口（供自检与兜底；评审仍按分阶段执行）

无子命令时打印帮助并退出 0；不静默覆盖已存在的产物。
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
    summary = C.scan_case(case_path)
    res = C.make_skeleton(summary, C.now_iso())
    C.merge_contract(summary.get("contract"), res)
    if summary["case_id"] == "unknown" and not case_path:
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
    if warnings:
        res["degradations"].extend([{"item": w, "reason": "输入发现"} for w in warnings])
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path,
                      "materials": len(materials)}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path)
    task_text = C.scan_task(task_path)
    tables, errors = C.load_data_files(materials)
    report = {"case": summary, "materials": [
        {"path": m, "rel": os.path.relpath(m, a.input),
         "bytes": os.path.getsize(m), "source": os.path.basename(m)}
        for m in materials],
        "tables": {os.path.basename(m): t for m, t in tables.items()},
        "errors": errors, "warnings": warnings, "time": C.now_iso()}
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.merge_contract(summary.get("contract"), res)
        C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "tables": len(tables), "errors": len(errors),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_spec(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path)
    task_text = C.scan_task(task_path)
    tables, errors = C.load_data_files(materials)
    specs, spec_warnings, evidence = C.build_specs(summary, tables, task_text)
    C.save_json(os.path.join(a.work, "figure_spec.json"), {"specs": specs})
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)
    C.save_json(os.path.join(a.work, "spec_report.json"), {
        "n_specs": len(specs), "kinds": [s.get("kind") for s in specs],
        "warnings": spec_warnings, "errors": errors, "time": C.now_iso()})
    print(json.dumps({"ok": True, "specs": len(specs),
                      "kinds": [s.get("kind") for s in specs],
                      "evidence": len(evidence),
                      "spec": os.path.join(a.work, "figure_spec.json")},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    specs = spec.get("specs", [spec]) if isinstance(spec, dict) else []
    if not specs:
        print(json.dumps({"ok": False, "error": "spec 无可用图形"},
                         ensure_ascii=False))
        return 2
    os.makedirs(a.out, exist_ok=True)
    made = []
    for i, s in enumerate(specs, 1):
        kind = s.get("kind", "xy")
        fn = "fig%d_%s.svg" % (i, kind)
        out = os.path.join(a.out, fn)
        C.render_svg(s, out)
        inv = C.svg_inventory(out)
        made.append({"path": fn, **inv})
    print(json.dumps({"ok": True, "rendered": made}, ensure_ascii=False))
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
    case_path = os.path.join(a.input, "case.json")
    if not os.path.exists(case_path):
        _, case_path, _, _ = C.discover_inputs(a.input)
    issues, warnings = C.validate_result(a.result, a.output_dir, case_path)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    case_path, _, _, _ = C.discover_inputs(a.input)
    summary = C.scan_case(case_path)
    res = C.merge_result(a.result, a.evidence, a.spec, a.work, case_path,
                         summary.get("contract"), C.now_iso())
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def cmd_run(a):
    res = C.run_pipeline(a.input, a.out, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "case_id": res.get("case_id"),
                      "evidence": len(res.get("evidence_map", [])),
                      "export_files": len(res.get("export_files", []))},
                     ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="电池充放电与循环性能作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    help_map = {
        "scaffold": "写 partial 结果骨架",
        "extract": "发现材料并解析数据表",
        "spec": "构建 figure_spec.json",
        "render": "figure_spec.json -> 分层 SVG",
        "export": "SVG -> PNG/PDF（缺转换器则降级）",
        "validate": "校验 result.json 契约与产物",
        "merge": "合并 evidence_map/provenance",
        "run": "全流程便捷入口（自检/兜底）",
    }
    for name, fn in (("scaffold", cmd_scaffold), ("extract", cmd_extract),
                     ("spec", cmd_spec), ("render", cmd_render),
                     ("export", cmd_export), ("validate", cmd_validate),
                     ("merge", cmd_merge), ("run", cmd_run)):
        p = sub.add_parser(name, parents=[common], help=help_map[name])
        p.set_defaults(func=fn)
    r = sub.choices["render"]
    r.add_argument("--spec", required=True)
    x = sub.choices["export"]
    x.add_argument("--svg", required=True)
    v = sub.choices["validate"]
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    m = sub.choices["merge"]
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
