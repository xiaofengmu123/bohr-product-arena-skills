#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — curve-digitizer Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  立即落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  discover  发现材料并解码图片：检测坐标轴框架、刻度、候选曲线颜色
  calibrate 由 Agent 提供的锚点拟合像素<->数据坐标变换
  trace     按颜色提取曲线像素，采样并换算为数据坐标
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PDF（外部工具），并栅格化为兜底 PNG
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map / provenance 合并进 result.json

默认（无子命令）：打印帮助退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core as C  # noqa: E402


def _out_json(payload):
    print(json.dumps(payload, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    summary["materials_found"] = materials
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续", "mitigation": "补足输入后重跑 scaffold",
        })
    for w in warnings:
        res["degradations"].append(w)
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _out_json({"ok": True, "case_id": res["case_id"], "out": out_path,
               "status": res["status"]})
    return 0


def _load_image_to_png(src, work_dir, cache_name):
    """把任意图片/PDF 转成可解析的 PNG，写 work_dir 缓存；失败返回 (None, note)。"""
    low = src.lower()
    if low.endswith(".png"):
        try:
            C.read_png(src)
            return src, "png-read-native"
        except Exception as e:
            return None, "png-decode-failed: %s" % e
    dst = os.path.join(work_dir, cache_name)
    if low.endswith(".pdf"):
        cmd = ["pdftoppm", "-png", "-r", "150", "-singlefile", src,
               os.path.splitext(dst)[0]]
    else:
        for tool in (["magick"], ["convert"]):
            try:
                if C._which(tool[0]):
                    cmd = tool + [src, dst]
                    subprocess.run(cmd, check=True, timeout=180,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    C.read_png(dst)
                    return dst, "converted:%s" % tool[0]
            except Exception:
                continue
        return None, "no-converter-for:%s" % os.path.basename(src)
    try:
        subprocess.run(cmd, check=True, timeout=180,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        C.read_png(dst)
        return dst, "converted:pdftoppm"
    except Exception as e:
        return None, "conversion-failed: %s" % e


def cmd_discover(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    summary["materials_found"] = materials
    report = {"case": summary, "images": [], "warnings": warnings}
    for m in materials:
        low = m.lower()
        if not low.endswith(tuple(C._IMAGE_EXT)):
            continue
        item = {"path": m, "rel": os.path.relpath(m, a.input)}
        png, note = _load_image_to_png(m, a.work, "img_%d.png" % len(report["images"]))
        item["png"] = png
        item["note"] = note
        if png:
            try:
                info = C.read_png(png)
                w, h, rgba = info["width"], info["height"], info["rgba"]
                mask = C.gray_mask(w, h, rgba)
                frame = C.detect_frame(w, h, mask)
                xt, yt = C.detect_ticks(w, h, mask, frame)
                colors = C.cluster_colors(w, h, rgba)
                item["analysis"] = {
                    "width": w, "height": h, "frame": frame,
                    "x_ticks_px": xt, "y_ticks_px": yt,
                    "curve_candidates": colors,
                }
                item["png"] = png
                item["png_rel"] = os.path.relpath(png, a.work)
            except Exception as e:
                item["analysis"] = {"error": str(e)}
                item["note"] = (item["note"] + "; " + str(e)).strip()
        report["images"].append(item)
    C.save_json(os.path.join(a.work, "analysis.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    _out_json({"ok": True, "images": len(report["images"]),
               "report": os.path.join(a.work, "analysis.json")})
    return 0


def cmd_calibrate(a):
    analysis = C.load_json(a.analysis, {}) or {}
    cal_input = C.load_json(a.cal, {}) or {}
    frame = None
    for img in analysis.get("images", []):
        if img.get("analysis", {}).get("frame"):
            frame = img["analysis"]["frame"]
            break
    cal, warnings = C.build_calibration(cal_input, frame)
    # 附上刻度（供渲染网格/刻度标签）
    for img in analysis.get("images", []):
        an = img.get("analysis", {})
        if an.get("x_ticks_px"):
            for ax in ("x", "y"):
                ticks = []
                scale = cal[ax]["scale"]
                for px in an.get(ax + "_ticks_px", []):
                    val = C.pixel_to_data(cal[ax], px)
                    if val is not None:
                        ticks.append((val, px))
                cal[ax]["ticks"] = ticks
            break
    C.save_json(a.out, {"calibration": cal, "warnings": warnings})
    _out_json({"ok": not warnings, "warnings": warnings, "out": a.out})
    return 0


def cmd_trace(a):
    analysis = C.load_json(a.analysis, {}) or {}
    cal = C.load_json(a.cal, {}) or {}
    trace_input = C.load_json(a.trace, None)
    work_dir = os.path.dirname(os.path.abspath(a.out)) or "."
    series_out = []
    evidence = []
    img = None
    for im in analysis.get("images", []):
        if im.get("png"):
            img = im
            break
    if not img:
        _out_json({"ok": False, "error": "no decoded image in analysis"})
        return 2
    png = img["png"]
    if not os.path.isabs(png):
        png = os.path.join(work_dir, png)
    info = C.read_png(png)
    w, h, rgba = info["width"], info["height"], info["rgba"]
    frame = (cal.get("calibration", {}).get("frame")
             or img.get("analysis", {}).get("frame"))
    specs = (trace_input or {}).get("series")
    if not specs:
        cand = (img.get("analysis", {}).get("curve_candidates") or [])
        specs = [{"id": "s%d" % i, "color": c, "label": "curve-%d" % (i + 1)}
                 for i, (c, _n) in enumerate(cand[:4])]
    for s in specs:
        color = C.hex_rgb(s.get("color"))
        if not color:
            continue
        px = C.color_pixels(w, h, rgba, color, tol=s.get("tol", 40))
        pts_px = C.trace_single_valued(px, w, h, frame)
        pts = []
        for (xx, yy) in pts_px:
            dx = C.pixel_to_data(cal["calibration"]["x"], xx)
            dy = C.pixel_to_data(cal["calibration"]["y"], yy)
            if dx is not None and dy is not None:
                pts.append([round(dx, 6), round(dy, 6)])
        sid = s.get("id", "s0")
        base = "points_%s" % sid
        C.save_json(os.path.join(work_dir, base + ".json"), {
            "id": sid, "label": s.get("label", ""), "color": s.get("color"),
            "source_ref": s.get("source_ref", os.path.basename(img["path"])),
            "n_points": len(pts), "points": pts,
        })
        C.write_points_csv(os.path.join(work_dir, base + ".csv"), pts)
        ev = {
            "id": "ev_%s" % sid, "claim_kind": "curve",
            "claim": "恢复曲线 %s（%s，%d 个采样点）" % (sid, s.get("label", ""), len(pts)),
            "source_ref": os.path.basename(img["path"]),
            "locator": {"kind": "pixel_region", "frame": frame,
                        "color": s.get("color"), "n_pixels": len(px)},
            "quote": "pixel trace color=%s n=%d; sampled n=%d"
                     % (s.get("color"), len(px), len(pts)),
            "status": "confirmed" if pts else "not_reported",
            "basis": "pixel", "maps_to": [sid], "notes": "",
        }
        evidence.append(ev)
        series_out.append({"id": sid, "label": s.get("label", ""),
                           "color": s.get("color", "#c0392b"),
                           "points": pts, "evidence_id": ev["id"],
                           "source_ref": ev["source_ref"]})
    C.save_json(os.path.join(work_dir, "evidence_map.json"), evidence)
    spec = C.make_spec(cal["calibration"], series_out,
                       title=(analysis.get("case", {}).get("task_text") or "")[:80],
                       source_ref=",".join(sorted({os.path.basename(i["path"]) for i in analysis.get("images", [])})))
    C.save_json(os.path.join(work_dir, "figure_spec.json"), spec)
    _out_json({"ok": True, "series": len(series_out), "evidence": len(evidence),
               "spec": os.path.join(work_dir, "figure_spec.json")})
    return 0


def cmd_render(a):
    spec = C.load_json(a.spec)
    if not spec:
        _out_json({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    d = os.path.dirname(os.path.abspath(a.svg)) or "."
    os.makedirs(d, exist_ok=True)
    C.render_svg(spec, a.svg)
    _out_json({"ok": True, "svg": a.svg})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _out_json({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    spec = C.load_json(a.spec, {}) or {}
    records = []
    # 1) 纯标准库兜底 PNG：只要 spec 可解析就一定能出真图
    png = os.path.join(a.out, "figure.png")
    try:
        C.rasterize_png(spec, png)
        records.append({"path": "figure.png", "format": "png", "width_px": 1600,
                        "height_px": 1000, "dpi": 300, "color_space": "RGB",
                        "font_check": "rasterized", "tool": "stdlib-png-writer",
                        "status": "ok", "note": "数据栅格预览；文字标签仅存于 SVG"})
    except Exception as e:
        records.append({"path": "figure.png", "format": "png", "tool": "stdlib",
                        "status": "failed", "note": str(e)})
    # 2) 矢量 PDF：外部工具，找不到就诚实降级
    pdf_records, used = C.try_external_pdf(a.svg, a.out, a.work)
    records.extend(pdf_records)
    if not pdf_records:
        records.append({"path": "figure.pdf", "format": "pdf", "tool": ",".join(used) or "none",
                        "status": "failed", "note": "no PDF renderer available"})
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _out_json({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    _out_json({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _out_json({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work, a.out)
    _out_json({"ok": True, "status": res.get("status"),
               "evidence": len(res.get("evidence_map", [])),
               "provenance": len(res.get("provenance", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="curve-digitizer Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.add_argument("--out", default="/app/output")
    s.set_defaults(func=cmd_scaffold)

    d = sub.add_parser("discover", parents=[common], help="发现材料并检测框架/刻度/候选颜色")
    d.add_argument("--out", default="/app/output")
    d.set_defaults(func=cmd_discover)

    c = sub.add_parser("calibrate", parents=[common], help="拟合像素<->数据坐标变换")
    c.add_argument("--analysis", default="/app/work/analysis.json")
    c.add_argument("--cal", default="/app/work/calibration_input.json")
    c.add_argument("--out", default="/app/work/calibration.json")
    c.set_defaults(func=cmd_calibrate)

    t = sub.add_parser("trace", parents=[common], help="提取曲线并采样为数据坐标")
    t.add_argument("--analysis", default="/app/work/analysis.json")
    t.add_argument("--cal", default="/app/work/calibration.json")
    t.add_argument("--trace", default="/app/work/trace_input.json")
    t.add_argument("--out", default="/app/work/figure_spec.json")
    t.add_argument("--input-dir", default="/input")
    t.set_defaults(func=cmd_trace)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", required=True, dest="svg")
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--out", default="/app/output")
    x.add_argument("--svg", required=True)
    x.add_argument("--spec", default="/app/work/figure_spec.json")
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--out", default="/app/output")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
