#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 电池充放电与循环性能绘图 Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并解析数据表，写 figure_spec.json + evidence_map.json
  render    把 figure_spec.json 渲染为分层可编辑 SVG（可多图）
  export    把 SVG 导出为 PNG/PDF 并记录参数
  merge     把 provenance/evidence/export 合并进 result.json 并定 status
  validate  校验 result.json 契约与产物可打开性

所有脚本只用 Python 标准库，路径用相对脚本目录导入 core.py。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402


def _common(p):
    p.add_argument("--input", default="/input")
    p.add_argument("--out", default="/app/output")
    p.add_argument("--work", default="/app/work")
    return p


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, warnings = C.discover_inputs(a.input)
    case = C.load_json(case_path) if case_path else {}
    task = C.scan_task(task_path) if task_path else {}
    res = C.make_skeleton(case, task, warnings)
    out = os.path.join(a.out, "result.json")
    C.save_json(out, res)
    print(json.dumps({"ok": True, "case_id": res.get("case_id"), "out": out},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    case = C.load_json(case_path) if case_path else {}
    task = C.scan_task(task_path) if task_path else {}
    tables = [C.parse_table(m) for m in materials]
    specs = C.build_specs(case, task, tables)
    evidence = C.build_evidence(specs)
    C.save_json(os.path.join(a.work, "figure_spec.json"), {"figures": specs})
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)

    result_path = os.path.join(a.out, "result.json")
    res = C.load_json(result_path) if os.path.exists(result_path) \
        else C.make_skeleton(case, task, warnings)
    res["case_id"] = case.get("case_id") or case.get("id") or res.get("case_id", "unknown")
    for w in warnings:
        if not any(u.get("reason") == w for u in res.get("uncertainty", [])):
            res.setdefault("uncertainty", []).append(
                {"item": "输入", "reason": w, "impact": "可能影响结果完整性",
                 "mitigation": "补足输入后重跑"})
    n_series = sum(len(s.get("series", [])) for s in specs)
    C.append_log(res, "extract", "数据表解析: %d 文件, %d 图, %d 系列" %
                 (len(materials), len(specs), n_series))
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "materials": len(materials),
                      "figures": len(specs), "series": n_series,
                      "plot_types": [s.get("plot_type") for s in specs],
                      "error": specs[0].get("error") if specs else None,
                      "spec": os.path.join(a.work, "figure_spec.json")},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    specs = C.load_figure_specs(a.spec)
    if not specs:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(a.out, exist_ok=True)
    outs = []
    for i, spec in enumerate(specs):
        name = "figure.svg" if i == 0 else "figure_%d.svg" % (i + 1)
        out_path = os.path.join(a.out, name)
        C.render_svg(spec, out_path)
        inv = C.svg_inventory(out_path)
        outs.append({"path": name, "plot_type": spec.get("plot_type"),
                     "inventory": inv})
    C.save_json(os.path.join(a.work, "figure_outputs.json"),
                {"svg": [o["path"] for o in outs], "specs": specs, "time": C.now_iso()})
    print(json.dumps({"ok": True, "figures": outs}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    fig_out = os.path.join(a.work, "figure_outputs.json")
    if not os.path.exists(fig_out):
        print(json.dumps({"ok": False, "error": "先运行 render"}, ensure_ascii=False))
        return 2
    fig = C.load_json(fig_out)
    svgs = fig.get("svg", [])
    specs = fig.get("specs", [])
    all_records = []
    for i, name in enumerate(svgs):
        svg_path = os.path.join(a.out, name)
        if os.path.exists(svg_path):
            spec = specs[i] if i < len(specs) else {}
            all_records.extend(C.export_svg(svg_path, a.out, spec))
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": svgs, "records": all_records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": all_records}, ensure_ascii=False))
    return 0


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "figures": len(res.get("figures", [])),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", [])),
                      "exports": len(res.get("export_files", []))}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="电池充放电与循环性能绘图 Skill 管线")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", help="写 partial 结果骨架")
    _common(s)
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", help="解析数据表并生成 figure_spec/evidence")
    _common(e)
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", help="figure_spec.json -> SVG（可多图）")
    _common(r)
    r.add_argument("--spec", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", help="SVG -> PNG/PDF")
    _common(x)
    x.set_defaults(func=cmd_export)

    m = sub.add_parser("merge", help="合并 provenance/evidence/export 并定 status")
    _common(m)
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    v = sub.add_parser("validate", help="校验 result.json 契约与产物")
    _common(v)
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)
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
