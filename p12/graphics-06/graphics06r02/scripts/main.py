#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — battery-cycle-plotter 的 CLI 调度层（薄封装，实现见 core.py）。

子命令（均从 Skill 根目录用相对路径调用，缺省指向 /input、/app/output、/app/work）：
  scaffold   前 3 分钟内先落盘合法 partial 结果骨架 + state.json
  extract    发现材料并抽取表格，写 extraction_report.json 与 plot_spec 草案
  data       把某数据表解析为 JSON 输出（agent 填 spec 前核验数据用）
  render     plot_spec.json -> 分层可编辑 SVG（折线图，单/双 Y 轴）
  export     SVG -> PNG/PDF（多工具降级，记录实际工具与尺寸）
  merge      把 evidence_map/provenance/sources 增量合并进 result.json
  validate   校验 result.json 契约与产物可打开性
  checkpoint 记录预算（时间/请求）checkpoint，支持断点续跑
  budget     查看剩余时间与请求预算

所有子命令退出码：0=成功，1=校验失败，2=参数/输入错误。
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj, exit_code=0):
    print(json.dumps(obj, ensure_ascii=False))
    return exit_code


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    started = C.now_iso()
    case_path, task_path, _m, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, started)
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与输出契约，无法继续",
            "mitigation": "补足输入后重跑 scaffold",
        })
    for w in warnings:
        res["degradations"].append({"item": "input", "detail": w})
    C.save_json(os.path.join(a.out, "result.json"), res)
    C.touch_state(a.work, "scaffold", "骨架已落盘，status=%s" % res["status"])
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": os.path.join(a.out, "result.json")})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = C.extraction_report(a.input, materials, summary)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    # 每张表产出一份 plot_spec 草案（series 留空待确认）
    specs = []
    for m in report["materials"]:
        if not m["headers"]:
            continue
        spec = C.build_draft_spec(summary["case_id"], m["headers"], m["preview_rows"],
                                  _roles_index(m), m["units"],
                                  m["plot_type_guess"], m["path"])
        out_spec = os.path.join(a.work, "plot_spec.json" if len(specs) == 0
                                else "plot_spec_%d.json" % len(specs))
        C.save_json(out_spec, spec)
        specs.append(out_spec)
    # 若 result.json 尚不存在，先写骨架（保证合法产物）
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    C.touch_state(a.work, "extract", "发现 %d 份材料，产出 %d 份 spec 草案" % (len(materials), len(specs)))
    return _emit({"ok": True, "materials": len(materials),
                  "specs": specs,
                  "report": os.path.join(a.work, "extraction_report.json"),
                  "warnings": warnings})


def _roles_index(m):
    """把 detected_roles 的列名转回列索引，供 build_draft_spec 使用。"""
    out = {}
    for role, cols in m.get("detected_roles", {}).items():
        idxs = []
        for c in cols:
            try:
                idxs.append(m["headers"].index(c))
            except ValueError:
                pass
        if idxs:
            out[role] = idxs
    return out


def cmd_data(a):
    headers, rows, note = C.load_table(a.file)
    return _emit({"ok": True, "file": a.file, "headers": headers,
                  "n_rows": len(rows), "note": note,
                  "rows": rows[: (a.limit or 200)]})


def cmd_render(a):
    spec, err = C.load_json_safe(a.spec)
    if err or not isinstance(spec, dict):
        return _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % (err or a.spec)}, 2)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(C.render_line_plot(spec))
    inv = C.svg_inventory(a.out)
    return _emit({"ok": True, "out": a.out, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg}, 2)
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _emit({"ok": True, "records": records})


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    return _emit({"ok": not errors, "errors": errors, "warnings": warnings},
                 0 if not errors else 1)


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _emit({"ok": False, "error": "result.json 不存在"}, 2)
    res = C.merge_result(a.result, a.spec, a.work)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "provenance": len(res.get("provenance", []))})


def cmd_checkpoint(a):
    st = C.touch_state(a.work, a.stage, a.detail,
                       requests_used=a.requests, elapsed_seconds=a.elapsed)
    return _emit({"ok": True, "state": st})


def cmd_budget(a):
    info = C.budget_summary(a.work)
    return _emit(info)


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="电池充放电与循环性能作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="落盘 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取表格")
    e.set_defaults(func=cmd_extract)

    d = sub.add_parser("data", parents=[common], help="解析数据表为 JSON")
    d.add_argument("--file", required=True)
    d.add_argument("--limit", type=int, default=200)
    d.set_defaults(func=cmd_data)

    r = sub.add_parser("render", parents=[common], help="plot_spec.json -> SVG")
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

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/provenance/sources")
    m.add_argument("--result", required=True)
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    c = sub.add_parser("checkpoint", parents=[common], help="记录预算 checkpoint")
    c.add_argument("--stage", required=True)
    c.add_argument("--detail", default="")
    c.add_argument("--requests", type=int, default=None)
    c.add_argument("--elapsed", type=float, default=None)
    c.set_defaults(func=cmd_checkpoint)

    b = sub.add_parser("budget", parents=[common], help="查看剩余预算")
    b.set_defaults(func=cmd_budget)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as e:  # noqa: BLE001
        return _emit({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 2)


if __name__ == "__main__":
    sys.exit(main())
