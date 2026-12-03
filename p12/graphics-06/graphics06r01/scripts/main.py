#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 电池充放电与循环性能作图 Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并解析 CSV/TXT 数据表，写 /app/work 的数据索引与证据
  spec      由数据索引构建 figure_spec.json（图例/坐标轴/数值同源）
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF 并测量真实参数
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance / sources 合并进 result.json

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
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    for w in warnings:
        summary.setdefault("warnings", []).append(w)
    res = C.make_skeleton(summary, C.now_iso())
    # 题面里若有标题式信息，作为 figure 标题候选
    title = _extract_title(summary.get("task_text", ""))
    if title:
        res.setdefault("plot_spec", {})["title"] = title
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res.get("case_id"), "out": out_path},
                     ensure_ascii=False))
    return 0


def _extract_title(task_text):
    for ln in (task_text or "").splitlines():
        ln = ln.strip().strip("#").strip()
        if ln and not ln.startswith(("challenge", "赛道", "学科", "出题")):
            return ln[:80]
    return ""


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    for w in warnings:
        summary.setdefault("warnings", []).append(w)
    data_index, evidence = C.build_data_index(materials, a.input)
    report = {
        "case": summary, "materials": [],
        "data_index": data_index, "warnings": warnings,
        "evidence_count": len(evidence),
    }
    for m in materials:
        report["materials"].append({
            "path": m, "rel": os.path.relpath(m, a.input),
            "bytes": os.path.getsize(m),
        })
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "data_index.json"), data_index)
    C.save_json(os.path.join(a.work, "evidence_map.json"),
                {"evidence_map": evidence})
    # 骨架仍以 case_id 为准，不覆盖已存在的正式产物
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    print(json.dumps({
        "ok": True, "materials": len(materials),
        "data_files": len(data_index.get("files", [])),
        "evidence": len(evidence),
        "report": os.path.join(a.work, "extraction_report.json"),
    }, ensure_ascii=False))
    return 0


def cmd_spec(a):
    summary = {"case_id": "unknown"}
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    data_path = a.data_index or os.path.join(a.work, "data_index.json")
    evidence_path = a.evidence or os.path.join(a.work, "evidence_map.json")
    data_index = C.read_json_any(data_path) or {"files": []}
    ev = C.read_json_any(evidence_path) or {}
    evidence = ev.get("evidence_map", []) if isinstance(ev, dict) else ev
    spec = C.build_figure_spec(summary, data_index, evidence)
    # 把数据索引路径记录进 spec，供 provenance/sources 溯源
    srcs = []
    for f in data_index.get("files", []):
        srcs.append({"ref": f.get("rel", ""), "path": f.get("path", ""),
                     "used_for": f.get("kind", "data")})
    spec["_sources"] = srcs
    C.save_json(a.out, spec)
    C.save_json(os.path.join(a.work, "evidence_map.json"), {"evidence_map": evidence})
    print(json.dumps({"ok": True, "plot_kind": spec.get("plot_kind"),
                      "panels": len(spec.get("panels", [])),
                      "out": a.out}, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.read_json_any(a.spec)
    if not isinstance(spec, dict) or not spec:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    C.render_svg(spec, a.svg)
    inv = C.svg_inventory(a.svg)
    print(json.dumps({"ok": True, "out": a.svg,
                      "counts": inv.get("counts", {})}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    spec = None
    if a.spec and os.path.exists(a.spec):
        spec = C.read_json_any(a.spec)
    records = C.export_svg(a.svg, a.out, a.work, spec)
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


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="电池充放电与循环性能作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析数据表")
    e.set_defaults(func=cmd_extract)

    sp = sub.add_parser("spec", parents=[common], help="数据索引 -> figure_spec.json")
    sp.add_argument("--data-index", default="")
    sp.add_argument("--evidence", default="")
    sp.set_defaults(func=cmd_spec)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="svg", required=True)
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
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as e:  # 兜底：不裸崩，尽量写错误
        try:
            print(json.dumps({"ok": False, "error": "%s: %s" % (type(e).__name__, e)},
                             ensure_ascii=False))
        except Exception:
            print("error: %s: %s" % (type(e).__name__, e))
        return 2


if __name__ == "__main__":
    sys.exit(main())
