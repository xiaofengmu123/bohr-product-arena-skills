#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 电池充放电与循环性能作图 Skill 入口（薄调度层）。

子命令：
  scaffold  前 3 分钟内先落盘 partial 结果骨架（必须先调用一次）
  extract   发现材料、解析数据、写 evidence_map / figure_spec
  render    figure_spec.json -> 分层可编辑 SVG
  export    SVG -> PNG / PDF（缺工具时如实降级）
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json
  run       一键串联 scaffold -> extract -> render -> export -> merge -> validate

默认（无子命令）：打印帮助并退出 0；不静默覆盖已存在产物。
"""
import argparse
import json
import os
import sys

# 显式把 stdio 设为 UTF-8，避免最小 Linux 容器 locale=C 时打印中文报错
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
    if warnings:
        res["degradations"] += [{"item": w} for w in warnings]
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    plot_hint = a.plot_type or summary.get("plot_type")
    specs, evidence_map, sources, swarnings = C.build_specs(
        case_path, task_path, materials, plot_hint)
    all_warnings = list(warnings) + list(swarnings)
    spec_path = os.path.join(a.work, "figure_spec.json")
    evidence_path = os.path.join(a.work, "evidence_map.json")
    report_path = os.path.join(a.work, "extraction_report.json")
    C.save_json(spec_path, {"case_id": summary.get("case_id"), "specs": specs})
    C.save_json(evidence_path, {"evidence_map": evidence_map, "sources": sources})
    C.save_json(report_path, {
        "case": {"case_id": summary.get("case_id"), "plot_type": summary.get("plot_type")},
        "materials": [os.path.basename(m) for m in materials],
        "specs": [{"plot_type": s["plot_type"], "series": len(s["series"]),
                   "points": sum(len(x["points"]) for x in s["series"])} for s in specs],
        "warnings": all_warnings,
    })
    # 不覆盖已存在的正式 result.json；仅当缺失时补骨架
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    print(json.dumps({
        "ok": True, "materials": len(materials), "specs": len(specs),
        "plot_types": [s["plot_type"] for s in specs],
        "evidence_count": len(evidence_map), "sources": len(sources),
        "warnings": all_warnings,
        "spec": spec_path, "evidence": evidence_path,
    }, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec_obj = C.load_json(a.spec)
    if not spec_obj:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    specs = spec_obj.get("specs") or ([spec_obj] if isinstance(spec_obj, dict) else [])
    if isinstance(spec_obj, list):
        specs = spec_obj
    rendered = []
    for i, spec in enumerate(specs):
        name = a.name or ("figure_%s.svg" % spec.get("plot_type", i))
        if len(specs) == 1 and not a.name:
            name = "figure.svg"
        out_path = os.path.join(a.outdir or os.path.dirname(os.path.abspath(a.out)),
                                name)
        C.render_svg(spec, out_path)
        rendered.append(out_path)
    print(json.dumps({"ok": True, "rendered": rendered}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg}, ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work, a.dpi)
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
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键串联整条管线。任一步失败都继续写能写的产物并返回最大错误码。"""
    code = 0
    code = max(code, cmd_scaffold(a))
    code = max(code, cmd_extract(a))
    spec_path = os.path.join(a.work, "figure_spec.json")
    if not os.path.exists(spec_path):
        print(json.dumps({"ok": False, "error": "spec 不存在: %s" % spec_path}, ensure_ascii=False))
        return 2
    rendered = []
    all_records = []
    spec_obj = C.load_json(spec_path)
    specs = spec_obj.get("specs", []) if isinstance(spec_obj, dict) else spec_obj
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        ptype = spec.get("plot_type", "figure")
        name = "figure.svg" if len(specs) == 1 else "figure_%s.svg" % ptype
        out_path = os.path.join(a.out, name)
        C.render_svg(spec, out_path)
        rendered.append(out_path)
        all_records.extend(C.export_svg(out_path, a.out, a.work, a.dpi))
    if not rendered:
        code = max(code, 2)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": rendered, "records": all_records, "time": C.now_iso()})
    a.result = os.path.join(a.out, "result.json")
    a.evidence = os.path.join(a.work, "evidence_map.json")
    a.spec = spec_path
    a.output_dir = a.out
    code = max(code, cmd_merge(a))
    code = max(code, cmd_validate(a))
    return code


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="电池充放电与循环性能作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    common.add_argument("--plot-type", default=None)
    common.add_argument("--dpi", type=int, default=300)
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析数据")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.add_argument("--name", default=None)
    r.add_argument("--outdir", default=None)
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

    run = sub.add_parser("run", parents=[common], help="一键串联整条管线")
    run.set_defaults(func=cmd_run)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    # 为 run 的子步骤补齐必要属性
    if args.cmd == "run":
        args.result = os.path.join(args.out, "result.json")
        args.evidence = os.path.join(args.work, "evidence_map.json")
        args.spec = os.path.join(args.work, "figure_spec.json")
        args.output_dir = args.out
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
