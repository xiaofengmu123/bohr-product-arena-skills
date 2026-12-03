#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图与比例尺 Skill 入口（薄调度层）。

子命令
------
scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
extract    发现材料、解析标定/通道、读图像头、生成 evidence_map 与 figure_spec
render     把 figure_spec.json 渲染为可编辑 SVG 与像素 PNG
export     SVG -> PNG/PDF（外部渲染器经 subprocess，缺工具如实降级）
validate   校验 result.json 契约与产物存在性
merge      把 evidence_map / provenance / sources 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out_json(obj):
    return json.dumps(obj, ensure_ascii=False)


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, _s, _w = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与输出契约，无法继续",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(_out_json({"ok": True, "case_id": res["case_id"], "out": out_path}))
    return 0


def _case_data(a):
    case_path, task_path, materials, sidecars, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    case_obj = {}
    if case_path:
        case_obj, _note = C.load_json(case_path)
        if not isinstance(case_obj, dict):
            case_obj = {}
    return case_path, task_path, materials, sidecars, warnings, summary, case_obj


def _infer_channel_from_name(fname):
    base = os.path.splitext(os.path.basename(fname))[0].upper()
    for token in ("DAPI", "HOECHST", "NUCBLUE", "GFP", "EGFP", "FITC",
                  "ALEXA488", "CFP", "YFP", "RFP", "MCHERRY", "TDTOMATO",
                  "CY3", "CY5", "TRITC", "WGA", "LC3", "PHALLOIDIN",
                  "FM4-64", "BRIGHTFIELD", "MERGE", "MERGED"):
        if token in base:
            return token.title() if token != "FM4-64" else "FM4-64"
    return None


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    case_path, task_path, materials, sidecars, warnings, summary, case_obj = _case_data(a)

    evidence_map = []
    provenance = []
    sources = []
    uncertainty = list(warnings and [{"item": w, "reason": "输入发现",
                                      "impact": "可能缺材料", "mitigation": "检查 /input"}])
    pending, errors, degradations = [], [], []

    # 证据 0：case_id
    cid = summary.get("case_id", "unknown")
    evidence_map.append({
        "id": "ev_case", "claim_kind": "case_identity",
        "claim": "case_id=%s" % cid,
        "source_ref": "case.json" if case_path else "none",
        "locator": {"file": "case.json", "key_path": ["case_id"], "anchor": "json.key"},
        "quote": str(case_obj.get("case_id", "")) if case_obj else "",
        "status": "confirmed" if cid != "unknown" else "not_reported",
        "basis": "metadata", "maps_to": ["result.case_id"], "method": "读 case.json",
        "notes": "",
    })
    if case_path:
        sources.append({"ref": "case.json", "path": case_path,
                        "locator": "json", "used_for": "输出契约/标定/通道"})
    if task_path:
        sources.append({"ref": "task.md", "path": task_path,
                        "locator": "md", "used_for": "题目要求"})

    # 标定证据
    calib_hits = C._find_calib(case_obj) if case_obj else []
    um_per_px = None
    for i, (key_path, value, raw) in enumerate(calib_hits):
        ev = {
            "id": "ev_calib_%d" % i, "claim_kind": "calibration",
            "claim": "µm/px 标定 = %s" % value,
            "source_ref": "case.json", "locator": {
                "file": "case.json", "key_path": list(key_path), "anchor": "json.key"},
            "quote": json.dumps(raw, ensure_ascii=False),
            "status": "confirmed", "basis": "metadata",
            "maps_to": ["scale_bar"], "method": "递归查找标定键",
            "notes": "键路径 %s" % ".".join(str(k) for k in key_path),
        }
        evidence_map.append(ev)
        if um_per_px is None:
            um_per_px = value
    if um_per_px is None:
        uncertainty.append({
            "item": "um_per_px", "reason": "case.json/sidecar 未给 µm/px 标定",
            "impact": "无法计算真实比例尺，比例尺将被省略或标 not_reported",
            "mitigation": "在 case.json 补充标定后重跑 extract",
        })
    else:
        evidence_map.append({
            "id": "ev_calib_primary", "claim_kind": "calibration",
            "claim": "采用 µm/px = %s 计算比例尺" % um_per_px,
            "source_ref": "case.json", "locator": {
                "file": "case.json", "key_path": ["(detected)"], "anchor": "derived"},
            "quote": json.dumps(um_per_px),
            "status": "inferred" if len(calib_hits) > 1 else "confirmed",
            "basis": "calibration", "maps_to": ["scale_bar"],
            "method": "多命中取首个，其余保留为证据",
            "notes": "",
        })

    # 图像头证据 + 通道证据
    image_items = []
    seen_paths = set()
    for m in materials:
        try:
            img, fmt = C.read_image(m)
        except Exception as e:  # noqa: BLE001
            degradations.append({"item": m, "reason": str(e)})
            continue
        seen_paths.add(m)
        inf_name = _infer_channel_from_name(m)
        if fmt in ("jpeg", "bmp", "gif") and not img.pixels:
            degradations.append({
                "item": m, "reason": "%s 无法纯标准库解码像素，仅读尺寸" % fmt.upper()})
        evidence_map.append({
            "id": "ev_img_%d" % len(image_items), "claim_kind": "image_header",
            "claim": "%s: %d×%d px, %s, 通道=%d, 位深=%d" % (
                os.path.basename(m), img.width, img.height, fmt, img.channels, img.depth),
            "source_ref": os.path.basename(m),
            "locator": {"file": m, "tag": fmt, "anchor": "image.header"},
            "quote": "width=%d height=%d channels=%d depth=%d" % (
                img.width, img.height, img.channels, img.depth),
            "status": "confirmed", "basis": "image_header", "maps_to": ["panel"],
            "method": "解析 %s 头部" % fmt.upper(), "notes": img.note,
        })
        image_items.append({
            "path": m, "fmt": fmt, "width": img.width, "height": img.height,
            "channels": img.channels, "depth": img.depth, "note": img.note,
            "inferred_channel": inf_name,
        })
        sources.append({"ref": os.path.basename(m), "path": m,
                        "locator": fmt, "used_for": "显微图像/通道"})

    # 通道证据（case.json 显式 + 文件名推断）
    channel_meta = C._find_channels(case_obj) if case_obj else []
    for i, ch in enumerate(channel_meta):
        evidence_map.append({
            "id": "ev_ch_%d" % i, "claim_kind": "channel",
            "claim": "通道 %s%s" % (ch["name"],
                                    "（颜色 %s）" % ch["color"] if ch["color"] else ""),
            "source_ref": "case.json", "locator": {
                "file": "case.json", "key_path": ch["key_path"], "anchor": "json.key"},
            "quote": ch["quote"], "status": "confirmed", "basis": "metadata",
            "maps_to": ["panel", "legend"], "method": "读 case.json 通道字段",
            "notes": "",
        })

    # 构建 figure_spec（默认布局：一行 = 单通道面板 + 合并面板）
    panels = []
    # 先把 case.json 显式通道路径解析到实际图像文件
    explicit_channels = []
    case_dir = os.path.dirname(os.path.abspath(case_path)) if case_path else ""
    for ch in channel_meta:
        if ch.get("path"):
            p = ch["path"]
            if not os.path.isabs(p):
                p = os.path.join(case_dir, p)
            if os.path.exists(p):
                explicit_channels.append({"name": ch["name"], "color": ch["color"],
                                          "path": p})
    # 无显式路径时，用文件名推断 + 大小写不敏感匹配通道名
    inferred = {im["inferred_channel"].lower(): im for im in image_items
                if im["inferred_channel"]}
    if explicit_channels:
        for ch in explicit_channels:
            panels.append({
                "id": "panel_%s" % re.sub(r"[^a-z0-9]+", "_", ch["name"].lower()).strip("_"),
                "letter": None, "merged": False,
                "channels": [{"path": ch["path"], "color": ch["color"] or C.lut_for(ch["name"]),
                              "name": ch["name"]}],
                "evidence_id": "ev_panel_%s" % ch["name"].lower(),
            })
        # 合并面板 = 全部显式通道
        panels.append({
            "id": "panel_merge", "letter": None, "merged": True,
            "channels": [{"path": ch["path"], "color": ch["color"] or C.lut_for(ch["name"]),
                          "name": ch["name"]} for ch in explicit_channels],
            "evidence_id": "ev_panel_merge",
        })
    else:
        names = sorted({im["inferred_channel"] for im in image_items
                        if im["inferred_channel"]})
        for ch in names:
            im = inferred.get(ch.lower())
            if not im:
                continue
            panels.append({
                "id": "panel_%s" % re.sub(r"[^a-z0-9]+", "_", ch.lower()).strip("_"),
                "letter": None, "merged": False,
                "channels": [{"path": im["path"], "color": C.lut_for(ch), "name": ch}],
                "evidence_id": "ev_panel_%s" % ch.lower(),
            })
        # 合并面板 = 全部推断通道
        panels.append({
            "id": "panel_merge", "letter": None, "merged": True,
            "channels": [{"path": im["path"], "color": C.lut_for(im["inferred_channel"] or "merge"),
                          "name": im["inferred_channel"] or "merge"}
                         for im in image_items if im["inferred_channel"]],
            "evidence_id": "ev_panel_merge",
        })
    # 完全无法识别通道（仅单图/未命名）时：单合并面板
    if not panels:
        panels = [{
            "id": "panel_merge", "letter": None, "merged": True,
            "channels": [{"path": im["path"], "color": "#FFFFFF", "name": "merge"}
                         for im in image_items],
            "evidence_id": "ev_panel_merge",
        }]

    if panels:
        # 面板字母 A/B/C…
        for i, p in enumerate(panels):
            p["letter"] = chr(ord("A") + i) if i < 26 else None
        # 比例尺只画在合并面板（若存在），否则画在第一个面板
        sb_panel = next((p for p in panels if p.get("merged")), panels[0])
        if um_per_px:
            im = next((im for im in image_items), None)
            if im:
                bar_um, bar_px, field_um = C.compute_scale_bar(im["width"], um_per_px)
                sb_panel["scale_bar"] = {
                    "um": bar_um, "px": round(bar_px, 2), "um_per_px": um_per_px,
                    "label": C.format_um(bar_um), "field_um": round(field_um, 3),
                    "evidence_id": "ev_scalebar",
                }
                evidence_map.append({
                    "id": "ev_scalebar", "claim_kind": "scale_bar",
                    "claim": "标尺 %s（%.1f px @ %s µm/px；视场 %.2f µm，"
                             "取 1-2-5 序列 %s）" % (
                                 C.format_um(bar_um), bar_px, um_per_px,
                                 field_um, C.format_um(bar_um)),
                    "source_ref": "case.json+image.header",
                    "locator": {"file": "derived", "anchor": "formula",
                                "formula": "bar_um=nice_1_2_5(0.15..0.25*width*umppx); "
                                           "bar_px=bar_um/umppx"},
                    "quote": "um_per_px=%s width_px=%d" % (um_per_px, im["width"]),
                    "status": "inferred", "basis": "calibration",
                    "maps_to": ["scale_bar"], "method": "1-2-5×10ⁿ 取整",
                    "notes": "",
                })
                provenance.append({
                    "element": "scale_bar", "kind": "scale_bar",
                    "evidence_id": "ev_scalebar",
                    "source_ref": "case.json", "mapping": "label=%s px=%.1f" % (
                        C.format_um(bar_um), bar_px), "version": "v1",
                    "confirmed": True,
                })
        else:
            evidence_map.append({
                "id": "ev_scalebar", "claim_kind": "scale_bar",
                "claim": "无 µm/px 标定，比例尺未绘制",
                "source_ref": "case.json", "locator": {"file": "case.json",
                                                       "anchor": "absent"},
                "quote": "", "status": "not_reported", "basis": "metadata",
                "maps_to": ["scale_bar"], "method": "负向核验",
                "notes": "不编造比例尺数值",
            })

    # 图例：合并面板的通道（若 >1 通道），否则各单通道面板
    merged_panel = next((p for p in panels if p.get("merged")), None)
    legend_items = []
    if merged_panel and len(merged_panel["channels"]) > 1:
        legend_items = [{"name": ch["name"], "color": ch["color"]}
                        for ch in merged_panel["channels"]]
    else:
        for p in panels:
            for ch in p["channels"]:
                if not any(it["name"] == ch["name"] for it in legend_items):
                    legend_items.append({"name": ch["name"], "color": ch["color"]})
    legend = {"items": legend_items}

    spec = {
        "case_id": cid,
        "width": 1600,
        "height": 1000,
        "background": "#000000",
        "rows": 1,
        "cols": max(1, len(panels)),
        "margin": 20,
        "gap": 10,
        "um_per_px": um_per_px,
        "panels": panels,
        "legend": legend,
    }

    C.save_json(os.path.join(a.work, "extraction_report.json"), {
        "case": summary, "materials": [{"path": im["path"], "fmt": im["fmt"],
                                        "width": im["width"], "height": im["height"],
                                        "note": im["note"]} for im in image_items],
        "warnings": warnings, "degradations": degradations,
    })
    C.save_json(os.path.join(a.work, "evidence_map.json"), {
        "evidence_map": evidence_map, "provenance": provenance, "sources": sources,
        "uncertainty": uncertainty, "pending_human": pending,
        "errors": errors, "degradations": degradations,
    })
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)

    # 更新 result.json 骨架（不覆盖已有正式产物字段）
    result_path = os.path.join(a.out, "result.json")
    if os.path.exists(result_path):
        res, _n = C.load_json(result_path)
        if not isinstance(res, dict):
            res = C.make_skeleton(summary, C.now_iso())
    else:
        res = C.make_skeleton(summary, C.now_iso())
    res.setdefault("sources", sources)
    for u in uncertainty:
        if u not in res.setdefault("uncertainty", []):
            res["uncertainty"].append(u)
    for d in degradations:
        if d not in res.setdefault("degradations", []):
            res["degradations"].append(d)
    res["change_log"].append({"time": C.now_iso(), "action": "extract",
                              "detail": "材料=%d 证据=%d 标定=%s" % (
                                  len(image_items), len(evidence_map), um_per_px)})
    C.save_json(result_path, res)

    print(_out_json({"ok": True, "materials": len(image_items),
                     "um_per_px": um_per_px, "panels": len(panels),
                     "evidence": len(evidence_map),
                     "spec": os.path.join(a.work, "figure_spec.json"),
                     "evidence_file": os.path.join(a.work, "evidence_map.json")}))
    return 0


def cmd_render(a):
    spec = {}
    if a.spec and os.path.exists(a.spec):
        spec, _n = C.load_json(a.spec)
        if not isinstance(spec, dict):
            print(_out_json({"ok": False, "error": "spec 不可解析"}))
            return 2
    svg_path = a.out
    png_path = a.png or os.path.splitext(svg_path)[0] + ".png"
    os.makedirs(os.path.dirname(os.path.abspath(svg_path)) or ".", exist_ok=True)
    try:
        C.render_svg(spec, svg_path)
    except Exception as e:  # noqa: BLE001
        print(_out_json({"ok": False, "error": "SVG 渲染失败: %s" % e}))
        return 2
    png_ok = False
    png_err = None
    try:
        png_bytes = C.render_raster_png(spec)
        with open(png_path, "wb") as f:
            f.write(png_bytes)
        png_ok = True
    except Exception as e:  # noqa: BLE001
        png_err = str(e)
    inv = {"ok": True, "svg": svg_path, "png": png_path if png_ok else None,
           "png_error": png_err}
    print(_out_json(inv))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    records = []
    if not os.path.exists(a.svg):
        print(_out_json({"ok": False, "error": "SVG 不存在: %s" % a.svg}))
        return 2
    # 外部 SVG->PNG/PDF 渲染器探测
    tools = [("rsvg-convert", ["rsvg-convert", "-w", "1600", "-h", "1000",
                               a.svg, "-o"]),
             ("inkscape", ["inkscape", a.svg, "--export-filename"]),
             ("convert", ["convert", "-density", "150", a.svg])]
    for name, cmd in tools:
        exe = shutil.which(name)
        if not exe:
            records.append({"tool": name, "status": "failed",
                            "reason": "未安装", "format": "png"})
            continue
        dst = os.path.join(a.out, "figure_%s.png" % name)
        try:
            if name == "rsvg-convert":
                r = subprocess.run(cmd + [dst], capture_output=True, timeout=120)
            elif name == "inkscape":
                r = subprocess.run(cmd + [dst], capture_output=True, timeout=120)
            else:
                r = subprocess.run(cmd + [dst], capture_output=True, timeout=120)
            if r.returncode == 0 and os.path.exists(dst):
                records.append({"tool": name, "status": "ok",
                                "format": "png", "path": os.path.basename(dst)})
                break
            records.append({"tool": name, "status": "failed",
                            "reason": (r.stderr or b"").decode("utf-8", "replace")[:200]})
        except Exception as e:  # noqa: BLE001
            records.append({"tool": name, "status": "failed", "reason": str(e)})
    # 若已有纯标准库 PNG，直接视为可用导出
    std_png = os.path.join(a.out, "figure.png")
    if os.path.exists(std_png):
        records.insert(0, {"tool": "pure-stdlib", "status": "ok", "format": "png",
                           "path": "figure.png", "note": "内嵌位图字体渲染"})
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(_out_json({"ok": True, "records": records}))
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(_out_json({"ok": not errors, "errors": errors, "warnings": warnings}))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(_out_json({"ok": False, "error": "result.json 不存在"}))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(_out_json({"ok": True, "status": res.get("status"),
                     "evidence": len(res.get("evidence_map", [])),
                     "provenance": len(res.get("provenance", []))}))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="荧光显微组图与比例尺 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取标定/通道")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG/PNG")
    r.add_argument("--spec", default="")
    r.add_argument("--svg", dest="out", required=True)
    r.add_argument("--png", default="")
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF（外部渲染器）")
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
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print(_out_json({"ok": False, "error": "interrupted"}))
        return 130
    except Exception as e:  # noqa: BLE001
        print(_out_json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
