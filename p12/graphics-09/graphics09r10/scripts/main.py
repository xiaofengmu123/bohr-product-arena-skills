#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — curve-digitizer Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  calibrate  校验并规范化标定对象，报告几个测试像素的映射值
  transform  figure_spec.json(像素采样) -> recovered_data.json(数据坐标+误差)
  render     recovered_data.json -> figure.svg + recovered_data.csv
  export     figure.svg -> PNG/PDF（外部渲染器，诚实降级）
  validate   校验 result.json 契约与产物可打开性
  merge      把 recovered_data/calibration 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖已有 result.json。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    if warnings:
        summary.setdefault("warnings", []).extend(warnings)
    res = C.make_skeleton(summary, C.now_iso(), materials)
    out_path = os.path.join(a.out, "result.json")
    if os.path.exists(out_path):
        old = C.load_json(out_path)
        if old and old.get("status") == "complete":
            _emit({"ok": False, "error": "result.json 已 complete，拒绝覆盖",
                   "out": out_path})
            return 2
    C.save_json(out_path, res)
    _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
           "out": out_path, "materials": len(materials)})
    return 0


def cmd_calibrate(a):
    spec = C.load_json(a.spec)
    if not spec:
        _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    cal = spec.get("calibration") or {}
    issues, norm = C.validate_calibration(cal)
    probes = {}
    if norm.get("x_axis") and norm.get("y_axis"):
        for px, py in ((0, 0), (100, 100)):
            try:
                probes["%d,%d" % (px, py)] = [
                    C.axis_map_value(norm["x_axis"], px),
                    C.axis_map_value(norm["y_axis"], py),
                ]
            except Exception:
                pass
    out = {"ok": not issues, "issues": issues, "normalized": norm,
           "probe_px_to_data": probes}
    if a.out:
        C.save_json(a.out, out)
    _emit(out)
    return 0 if not issues else 1


def cmd_transform(a):
    spec = C.load_json(a.spec)
    if not spec:
        _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    data = C.transform_spec(spec)
    out_path = a.out or os.path.join(a.work, "recovered_data.json")
    C.save_json(out_path, data)
    npts = sum(len(s.get("points") or []) for s in data.get("series") or [])
    _emit({"ok": True, "out": out_path, "series": len(data.get("series") or []),
           "points": npts, "calibration_issues": data.get("calibration_issues")})
    return 0


def cmd_render(a):
    data = C.load_json(a.data)
    if not data:
        _emit({"ok": False, "error": "data 缺失或不可解析: %s" % a.data})
        return 2
    info = C.render_svg(data, a.svg, a.width, a.height)
    csv_info = None
    if a.csv:
        csv_info = C.write_csv(data, a.csv)
    _emit({"ok": True, **info, "csv": csv_info})
    return 0


def cmd_export(a):
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    os.makedirs(a.out, exist_ok=True)
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _emit({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    _emit({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在: %s" % a.result})
        return 2
    res = C.merge_result(a.result, a.data, a.calibration, a.work, C.now_iso())
    C.save_json(a.result, res)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", [])),
           "series": len(res.get("series", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="曲线图数据恢复与可编辑重绘 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.add_argument("--out", default="/app/output")
    s.set_defaults(func=cmd_scaffold)

    c = sub.add_parser("calibrate", parents=[common], help="校验标定并预览映射")
    c.add_argument("--spec", required=True)
    c.add_argument("--out", default="")
    c.set_defaults(func=cmd_calibrate)

    t = sub.add_parser("transform", parents=[common], help="像素采样 -> 数据坐标")
    t.add_argument("--spec", required=True)
    t.add_argument("--out", default="")
    t.set_defaults(func=cmd_transform)

    r = sub.add_parser("render", parents=[common], help="recovered_data -> SVG/CSV")
    r.add_argument("--data", required=True)
    r.add_argument("--svg", required=True)
    r.add_argument("--csv", default="")
    r.add_argument("--width", type=int, default=800)
    r.add_argument("--height", type=int, default=560)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--out", default="/app/output")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 recovered_data/calibration")
    m.add_argument("--result", required=True)
    m.add_argument("--data", default="")
    m.add_argument("--calibration", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as e:  # 任何异常都不得让进程静默崩溃
        _emit({"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
        return 3


if __name__ == "__main__":
    sys.exit(main())
