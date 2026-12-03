#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 曲线图片数据恢复 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  discover   发现输入材料与图像格式/尺寸
  calibrate  检测坐标框/刻度，生成标定（可注入坐标范围）
  digitize   按颜色追踪曲线，输出像素点 + 数据点
  render     曲线 → 可编辑 SVG + 原生 PNG/PDF + 数据 CSV/JSON
  export     尝试外部高清渲染器（cairosvg/rsvg-convert）升级 PNG/PDF
  merge      把标定/曲线/证据合并进 result.json 并回填契约字段
  validate   校验 result.json 契约与产物可打开性
  run        一键管线（自动发现 → 标定 → 追踪 → 渲染 → 合并 → 校验）
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _load_summary(a):
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    return case_path, task_path, materials, warnings, summary


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    # 预留 output_contract 字段
    case = C.load_json(case_path) if case_path else None
    contract, _loc = C.discover_contract(case)
    if contract is not None:
        res["_contract_fields"] = C.contract_default(contract)
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或无 case_id",
            "impact": "无法对齐案例输出契约", "mitigation": "补足输入后重跑 scaffold"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path,
                      "contract_fields": len(res.get("_contract_fields", {}))},
                     ensure_ascii=False))
    return 0


def cmd_discover(a):
    case_path, task_path, materials, warnings, summary = _load_summary(a)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        item = {"path": m, "rel": os.path.relpath(m, a.input), "bytes": os.path.getsize(m)}
        low = m.lower()
        if low.endswith(".pdf"):
            item["kind"] = "pdf"
            item["note"] = "PDF 需外部工具栅格化后追踪"
        else:
            try:
                img = C.load_image(m)
                item["kind"] = "image"
                item["width"] = img["width"]
                item["height"] = img["height"]
                item["format"] = img["format"]
            except Exception as e:
                item["kind"] = "image"
                item["error"] = str(e)
        report["materials"].append(item)
    os.makedirs(a.work, exist_ok=True)
    C.save_json(os.path.join(a.work, "discovery_report.json"), report)
    print(json.dumps({"ok": True, "materials": report["materials"],
                      "report": os.path.join(a.work, "discovery_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_calibrate(a):
    if not os.path.exists(a.image):
        print(json.dumps({"ok": False, "error": "图像不存在: %s" % a.image}, ensure_ascii=False))
        return 2
    try:
        img = C.load_image(a.image)
    except Exception as e:
        print(json.dumps({"ok": False, "error": "图像解码失败: %s" % e}, ensure_ascii=False))
        return 2
    while max(img["width"], img["height"]) > 2200:
        img = C.downsample2(img)
    bg = C.estimate_background(img)
    ink = C.build_masks(img, bg)
    line = C.build_line_mask(ink, img["width"], img["height"])
    frame = C.find_frame(line, img["width"], img["height"])
    if frame is None:
        print(json.dumps({"ok": False, "error": "未检测到坐标框"}, ensure_ascii=False))
        return 2
    ticks = C.find_ticks(ink, img["width"], img["height"], frame)
    limits = {"xmin": a.xmin, "xmax": a.xmax, "ymin": a.ymin, "ymax": a.ymax}
    scales = {"x": a.logx and "log" or "linear", "y": a.logy and "log" or "linear"}
    labels = {"x": a.xlabel or "", "y": a.ylabel or "", "title": a.title or ""}
    calib = C.make_calibration(frame, ticks, limits, scales, labels, a.image)
    os.makedirs(a.work, exist_ok=True)
    out = os.path.join(a.work, "calibration.json")
    C.save_json(out, calib)
    # 顺带把图像元数据一并记录，供后续阶段复用
    meta = {"image": a.image, "width": img["width"], "height": img["height"],
            "background": bg}
    C.save_json(os.path.join(a.work, "image_meta.json"), meta)
    print(json.dumps({"ok": True, "calib": out, "status": calib["status"],
                      "frame": calib["frame_px"]}, ensure_ascii=False))
    return 0


def cmd_digitize(a):
    calib = C.load_json(a.calib)
    if not calib:
        print(json.dumps({"ok": False, "error": "标定文件缺失: %s" % a.calib}, ensure_ascii=False))
        return 2
    img_path = calib.get("source_image") or a.image
    if not os.path.exists(img_path):
        print(json.dumps({"ok": False, "error": "图像不存在: %s" % img_path}, ensure_ascii=False))
        return 2
    img = C.load_image(img_path)
    while max(img["width"], img["height"]) > 2200:
        img = C.downsample2(img)
    bg = C.estimate_background(img)
    ink = C.build_masks(img, bg)
    line = C.build_line_mask(ink, img["width"], img["height"])
    frame = calib["frame_px"]
    seeds = C.cluster_colors(img, ink, line, frame, max_colors=a.max_curves)
    traced = C.trace_curves(img, ink, line, frame, seeds, min_points=a.min_component)
    curves = []
    for i, t in enumerate(traced):
        data_points = [C.apply_calib(calib, x, y) for (x, y) in t["series"]]
        cid = "c%d" % (i + 1)
        curves.append({
            "id": cid,
            "color_rgb": list(t["color"]),
            "color_hex": C.rgb_hex(t["color"]),
            "name": a.curve_names[i] if i < len(a.curve_names) else ("curve_%d" % (i + 1)),
            "n_points": len(data_points),
            "pixel_points": t["series"],
            "data_points": [[round(x, 6), round(y, 6)] for (x, y) in data_points],
            "multi_valued": t["multi_valued"],
            "coverage": t["coverage"],
            "source_ref": os.path.basename(img_path),
            "evidence_id": "ev_%s" % cid,
        })
    os.makedirs(a.work, exist_ok=True)
    out = os.path.join(a.work, "curves.json")
    C.save_json(out, {"source_image": img_path, "calibration": calib, "curves": curves,
                      "seed_colors": [list(s) for s in seeds]})
    print(json.dumps({"ok": True, "curves": out, "n_curves": len(curves),
                      "points": [c["n_points"] for c in curves]}, ensure_ascii=False))
    return 0


def cmd_render(a):
    calib = C.load_json(a.calib)
    bundle = C.load_json(a.curves)
    if not calib or not bundle:
        print(json.dumps({"ok": False, "error": "标定或曲线数据缺失"}, ensure_ascii=False))
        return 2
    curves = bundle.get("curves", [])
    scene = C.build_scene(calib, curves, {"title": calib.get("labels", {}).get("title", "")})
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    C.svg_from_scene(scene, a.svg)
    out_dir = os.path.dirname(os.path.abspath(a.svg))
    png = os.path.join(out_dir, "figure.png")
    pdf = os.path.join(out_dir, "figure.pdf")
    C.png_from_scene(scene, png)
    C.pdf_from_scene(scene, pdf)
    _write_data_files(out_dir, curves)
    print(json.dumps({"ok": True, "svg": a.svg, "png": png, "pdf": pdf,
                      "n_curves": len(curves)}, ensure_ascii=False))
    return 0


def _write_data_files(out_dir, curves):
    import csv
    rows = []
    header = ["curve_id", "x", "y"]
    for c in curves:
        for (x, y) in c.get("data_points", []):
            rows.append([c["id"], x, y])
    with open(os.path.join(out_dir, "recovered_data.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    C.save_json(os.path.join(out_dir, "recovered_data.json"),
                {"curves": [{"id": c["id"], "name": c["name"], "color_hex": c.get("color_hex"),
                             "points": c["data_points"]} for c in curves]})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg}, ensure_ascii=False))
        return 2
    png = os.path.join(a.out, "figure.png")
    pdf = os.path.join(a.out, "figure.pdf")
    records = C.try_export_svg(a.svg, png, pdf, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    calib = C.load_json(a.calib) if os.path.exists(a.calib) else {}
    bundle = C.load_json(a.curves) if os.path.exists(a.curves) else {"curves": []}
    res = C.merge_result(a.result, calib, bundle.get("curves", []), a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "curves": len(res.get("curves", [])),
                      "evidence": len(res.get("evidence_map", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键管线；未给坐标范围时按相对标定继续，诚实标注而非编造。"""
    r1 = cmd_scaffold(a)
    if r1 != 0:
        return r1
    case_path, _task, materials, _warnings, _summary = _load_summary(a)
    images = [m for m in materials if not m.lower().endswith(".pdf")]
    if not images:
        print(json.dumps({"ok": False, "error": "未发现可追踪图像（PDF 需先栅格化）"},
                         ensure_ascii=False))
        return 2
    image = a.image or images[0]
    if not os.path.isabs(image):
        image = os.path.join(a.input, image)
    a.image = image
    # run 子命令未声明的参数在这里补齐默认，避免复用其它子命令时缺属性
    a.max_curves = getattr(a, "max_curves", 8)
    a.min_component = getattr(a, "min_component", 20)
    a.output_dir = a.out
    if cmd_calibrate(a) != 0:
        return 2
    a.calib = os.path.join(a.work, "calibration.json")
    if cmd_digitize(a) != 0:
        return 2
    a.curves = os.path.join(a.work, "curves.json")
    a.svg = os.path.join(a.out, "figure.svg")
    if cmd_render(a) != 0:
        return 2
    a.result = os.path.join(a.out, "result.json")
    if cmd_merge(a) != 0:
        return 2
    return cmd_validate(a)


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="曲线图片数据恢复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common])
    s.set_defaults(func=cmd_scaffold)

    d = sub.add_parser("discover", parents=[common])
    d.set_defaults(func=cmd_discover)

    c = sub.add_parser("calibrate", parents=[common])
    c.add_argument("--image", required=True)
    c.add_argument("--xmin", type=float, default=None)
    c.add_argument("--xmax", type=float, default=None)
    c.add_argument("--ymin", type=float, default=None)
    c.add_argument("--ymax", type=float, default=None)
    c.add_argument("--logx", action="store_true")
    c.add_argument("--logy", action="store_true")
    c.add_argument("--xlabel", default="")
    c.add_argument("--ylabel", default="")
    c.add_argument("--title", default="")
    c.set_defaults(func=cmd_calibrate)

    g = sub.add_parser("digitize", parents=[common])
    g.add_argument("--calib", required=True)
    g.add_argument("--image", default="")
    g.add_argument("--max-curves", type=int, default=8)
    g.add_argument("--min-component", type=int, default=24)
    g.add_argument("--curve-names", nargs="*", default=[])
    g.set_defaults(func=cmd_digitize)

    r = sub.add_parser("render", parents=[common])
    r.add_argument("--calib", required=True)
    r.add_argument("--curves", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common])
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common])
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common])
    m.add_argument("--result", required=True)
    m.add_argument("--calib", default="")
    m.add_argument("--curves", default="")
    m.set_defaults(func=cmd_merge)

    run = sub.add_parser("run", parents=[common])
    run.add_argument("--image", default="")
    run.add_argument("--xmin", type=float, default=None)
    run.add_argument("--xmax", type=float, default=None)
    run.add_argument("--ymin", type=float, default=None)
    run.add_argument("--ymax", type=float, default=None)
    run.add_argument("--logx", action="store_true")
    run.add_argument("--logy", action="store_true")
    run.add_argument("--xlabel", default="")
    run.add_argument("--ylabel", default="")
    run.add_argument("--title", default="")
    run.add_argument("--curve-names", nargs="*", default=[])
    run.set_defaults(func=cmd_run)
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
