#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研绘图（样本计数与误差线）Skill 入口（薄调度层）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取数据，写 evidence_map.json + figure_spec.json
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF（缺外部渲染器时用纯 Python 降级）
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json
  auto      一键跑完 scaffold→extract→render→export→merge→validate

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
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
    started = C.now_iso()
    res = C.make_skeleton(summary, started)
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    summary, spec, evidence, provenance, sources, uncertainty, warnings = \
        C.run_extract(a.input, a.work)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "evidence_map.json"), {
        "evidence_map": evidence, "provenance": provenance,
        "sources": sources, "uncertainty": uncertainty,
        "warnings": warnings})
    report = {"case": summary, "series": len(spec.get("series", [])),
              "sources": sources, "uncertainty": uncertainty,
              "warnings": warnings,
              "spec": os.path.join(a.work, "figure_spec.json")}
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    if not os.path.exists(os.path.join(a.out, "result.json")):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(os.path.join(a.out, "result.json"), res)
    print(json.dumps({"ok": True, "series": len(spec.get("series", [])),
                      "report": os.path.join(a.work, "extraction_report.json"),
                      "warnings": warnings}, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    try:
        C.render_svg(spec, a.out)
        inv = C.svg_inventory(a.out)
        print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    spec_path = a.spec or os.path.join(a.work, "figure_spec.json")
    try:
        records = C.export_figure(spec_path, a.svg, a.out, a.work)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def cmd_auto(a):
    """一键管线：每步失败都不阻断后续，最终 status 如实标注。"""
    errors = []
    steps = []
    out_dir = a.out
    work_dir = a.work
    for name, fn in (("scaffold", lambda: cmd_scaffold(a)),
                     ("extract", lambda: cmd_extract(a))):
        try:
            rc = fn()
            steps.append({"step": name, "rc": rc})
        except Exception as e:
            steps.append({"step": name, "rc": -1, "error": str(e)})
            errors.append("%s: %s" % (name, e))

    spec_path = os.path.join(work_dir, "figure_spec.json")
    svg_path = os.path.join(out_dir, "figure.svg")
    if os.path.exists(spec_path):
        try:
            spec = C.load_json(spec_path)
            C.render_svg(spec, svg_path)
            steps.append({"step": "render", "rc": 0})
        except Exception as e:
            steps.append({"step": "render", "rc": -1, "error": str(e)})
            errors.append("render: %s" % e)
        if os.path.exists(svg_path):
            try:
                C.export_figure(spec_path, svg_path, out_dir, work_dir)
                steps.append({"step": "export", "rc": 0})
            except Exception as e:
                steps.append({"step": "export", "rc": -1, "error": str(e)})
                errors.append("export: %s" % e)
    else:
        steps.append({"step": "render", "rc": -1,
                      "error": "figure_spec.json 不存在，跳过渲染"})

    result_path = os.path.join(out_dir, "result.json")
    if os.path.exists(result_path):
        try:
            C.merge_result(result_path, os.path.join(work_dir, "evidence_map.json"),
                           spec_path, work_dir)
            steps.append({"step": "merge", "rc": 0})
        except Exception as e:
            steps.append({"step": "merge", "rc": -1, "error": str(e)})
            errors.append("merge: %s" % e)
        try:
            issues, warnings = C.validate_result(result_path, out_dir)
            steps.append({"step": "validate",
                          "rc": 0 if not issues else 1,
                          "errors": issues, "warnings": warnings})
            if issues:
                errors.extend("validate: %s" % i for i in issues)
        except Exception as e:
            steps.append({"step": "validate", "rc": -1, "error": str(e)})
            errors.append("validate: %s" % e)

    res = C.load_json(result_path)
    if isinstance(res, dict):
        res["errors"] = list(set((res.get("errors") or []) + errors))
        if res.get("export_files") and res.get("editable_source_files"):
            res["status"] = "complete" if not errors else "partial"
        res["change_log"].append({"time": C.now_iso(), "action": "auto",
                                  "detail": "auto 管线结束，steps=%s" % steps})
        C.save_json(result_path, res)
    print(json.dumps({"ok": not errors, "steps": steps, "errors": errors},
                     ensure_ascii=False))
    return 0 if not errors else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研绘图（样本计数与误差线）Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取数据")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--spec", default="")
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

    au = sub.add_parser("auto", parents=[common], help="一键跑完整管线")
    au.set_defaults(func=cmd_auto)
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
