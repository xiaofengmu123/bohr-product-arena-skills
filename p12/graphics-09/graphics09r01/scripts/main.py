#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 曲线图片数据恢复 Skill 的薄调度层。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  ingest    发现并解码输入图像，检测轴框/刻度/主色，写 /app/work 报告
  trace     依据 figure_spec.json 逐列追踪曲线，产出 recovered_data.json 与 CSV
  render    依据 spec + recovered_data.json 生成可编辑 SVG
  export    生成 PNG（自绘栅格 + 自编码）与极简矢量 PDF
  validate  校验 result.json 契约、证据溯源与产物可打开性
  merge     把 evidence_map / provenance / 产物清单合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _find_source(spec, input_dir):
    src = (spec or {}).get("source")
    if src:
        p = os.path.join(input_dir, os.path.basename(src))
        if os.path.exists(p):
            return p
    _case, _task, mats, _w = C.discover_inputs(input_dir)
    for m in mats:
        if m.lower().endswith((".png", ".pdf")):
            return m
    return None


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract", "mitigation": "补足输入后重跑 scaffold"})
    for w in warnings:
        res["degradations"].append({"item": "input", "reason": w, "impact": "降级处理"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path,
                      "materials": len(materials)}, ensure_ascii=False))
    return 0


def cmd_ingest(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path)
    src = _find_source(None, a.input)
    report = {"case": summary, "materials": materials, "warnings": warnings,
              "source": src, "image": None, "degradations": []}
    if src:
        try:
            r, note = C.raster_from_path(src, a.work)
            box = C.detect_plot_box(r)
            ticks_x, ticks_y = C.detect_ticks(r, box) if box else ([], [])
            colors = C.auto_colors(r, box, 6) if box else []
            report["image"] = {"path": src, "note": note, "width": r.w, "height": r.h,
                               "plot_box": box, "ticks_x": ticks_x, "ticks_y": ticks_y,
                               "auto_colors": colors}
        except Exception as e:
            report["degradations"].append({"item": "decode", "reason": str(e),
                                           "impact": "无法解码输入图像"})
    C.save_json(os.path.join(a.work, "ingest_report.json"), report)
    print(json.dumps({"ok": True, "report": os.path.join(a.work, "ingest_report.json"),
                      "image": report.get("image")}, ensure_ascii=False))
    return 0


def cmd_trace(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "figure_spec.json 缺失或不可解析"},
                         ensure_ascii=False))
        return 2
    src = _find_source(spec, a.input)
    if not src:
        print(json.dumps({"ok": False, "error": "未找到源图像（PNG/PDF）"},
                         ensure_ascii=False))
        return 2
    try:
        r, note = C.raster_from_path(src, a.work)
    except Exception as e:
        print(json.dumps({"ok": False, "error": "解码失败: %s" % e}, ensure_ascii=False))
        return 2
    box = spec.get("plot_box") or C.detect_plot_box(r)
    if not box:
        print(json.dumps({"ok": False, "error": "无法确定绘图区（请读图后填 plot_box）"},
                         ensure_ascii=False))
        return 2
    ax = spec.get("axes", {}).get("x", {})
    ay = spec.get("axes", {}).get("y", {})
    if "min" not in ax or "max" not in ax or "min" not in ay or "max" not in ay:
        print(json.dumps({"ok": False, "error": "spec 缺少 x/y 轴 min/max（读图后填写）"},
                         ensure_ascii=False))
        return 2
    traced = C.trace_curves(r, spec, box)
    curves_out = []
    os.makedirs(a.out, exist_ok=True)
    for i, t in enumerate(traced):
        cid = t["id"]
        meta = next((c for c in spec.get("curves", []) if c.get("id") == cid), {})
        xs, ys = [], []
        for px, py in t["pixels"]:
            xd, yd = C.pixel_to_data(px, py, box, ax, ay)
            xs.append(xd)
            ys.append(yd)
        csvname = "data_%s.csv" % (str(cid).replace("/", "_"))
        with open(os.path.join(a.out, csvname), "w", newline="", encoding="utf-8") as f:
            wcsv = csv.writer(f)
            wcsv.writerow(["x", "y"])
            wcsv.writerows(zip(xs, ys))
        curves_out.append({"id": cid, "label": meta.get("label", cid),
                           "color": meta.get("color"), "path": csvname,
                           "n": len(xs), "x": xs, "y": ys})
    data = {"source": os.path.basename(src), "note": note, "plot_box": box,
            "axes": spec.get("axes", {}), "curves": curves_out}
    C.save_json(os.path.join(a.out, "recovered_data.json"), data)
    ev, prov = C.build_evidence(spec, traced, box, os.path.basename(src), C.now_iso())
    C.save_json(os.path.join(a.work, "evidence_map.json"), ev)
    data["provenance"] = prov
    C.save_json(os.path.join(a.out, "recovered_data.json"), data)
    print(json.dumps({"ok": True, "curves": [c["id"] for c in curves_out],
                      "n_points": [c["n"] for c in curves_out]}, ensure_ascii=False))
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    data = C.load_json(a.data) or {"curves": []}
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析"}, ensure_ascii=False))
        return 2
    try:
        C.render_svg(spec, data, a.out)
    except Exception as e:
        print(json.dumps({"ok": False, "error": "SVG 渲染失败: %s" % e}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "out": a.out}, ensure_ascii=False))
    return 0


def cmd_export(a):
    spec = C.load_json(a.spec)
    data = C.load_json(a.data) or {"curves": []}
    if not isinstance(spec, dict):
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析"}, ensure_ascii=False))
        return 2
    os.makedirs(a.out, exist_ok=True)
    records = []
    try:
        C.render_png(spec, data, os.path.join(a.out, "figure.png"), scale=2)
        records.append({"path": "figure.png", "format": "png", "tool": "stdlib-png",
                        "ok": True})
    except Exception as e:
        records.append({"path": "figure.png", "format": "png", "ok": False,
                        "error": str(e)})
    try:
        C.render_pdf(spec, data, os.path.join(a.out, "figure.pdf"))
        records.append({"path": "figure.pdf", "format": "pdf", "tool": "stdlib-pdf",
                        "ok": True})
    except Exception as e:
        records.append({"path": "figure.pdf", "format": "pdf", "ok": False,
                        "error": str(e)})
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"records": records, "time": C.now_iso()})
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
    res = C.merge_result(a.result, a.evidence, a.spec, a.data, a.work, a.out)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", [])),
                      "editable": len(res.get("editable_source_files", [])),
                      "exports": len(res.get("export_files", []))}, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="曲线数据恢复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("ingest", parents=[common], help="解码图像并检测轴框/刻度/主色")
    e.set_defaults(func=cmd_ingest)

    t = sub.add_parser("trace", parents=[common], help="figure_spec.json -> 曲线数据点")
    t.add_argument("--spec", required=True)
    t.set_defaults(func=cmd_trace)

    r = sub.add_parser("render", parents=[common], help="spec+data -> 可编辑 SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--data", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="spec+data -> PNG/PDF")
    x.add_argument("--spec", required=True)
    x.add_argument("--data", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--data", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as e:
        print(json.dumps({"ok": False, "error": "未捕获异常: %s" % e}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
