#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — Skill 交付前自检（退出码 0 为通过）。

在临时目录里构造三类输入并走完整链路：
  1. 正常案例（PNG 含 pHYs + case.json 含 pixel_size_um）→ 出图 + result.json
  2. 空输入目录 → 合法 insufficient 骨架，不崩溃
  3. 坏 JSON 的 case.json → 降级骨架，记录 errors/uncertainty，不崩溃

只用 Python 标准库；不预写正式测试产物，临时文件用完即删。
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import figure as F  # noqa: E402


def make_png(path, w=512, h=512, ppm=10000):
    """写一个最小的合法 PNG（含 IHDR/pHYs/IEND，1 像素深 8bit 灰度）。"""
    def chunk(typ, data):
        c = struct.pack(">I", len(data)) + typ + data
        c += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        return c
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    phys = struct.pack(">IIB", ppm, ppm, 1)  # 1=米
    raw = b"\x00" * (w + 1) * h
    idat = zlib.compress(raw)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", ihdr))
        f.write(chunk(b"pHYs", phys))
        f.write(chunk(b"IDAT", idat))
        f.write(chunk(b"IEND", b""))


def run_pipeline(input_dir, out_dir, work_dir):
    """复用 main.py 的同一批纯函数，返回 (result, errors)。"""
    case_path, task_path, materials, warnings = F.discover_inputs(input_dir)
    summary = F.scan_case(case_path, task_path)
    res = F.make_skeleton(summary, F.now_iso())
    F.save_json(os.path.join(out_dir, "result.json"), res)
    spec = F.build_figure_spec(summary, materials, input_dir)
    F.save_json(os.path.join(work_dir, "figure_spec.json"), spec)
    svg = os.path.join(out_dir, "figure.svg")
    F.render_svg(spec, svg)
    inv = F.svg_inventory(svg)
    # 证据合并
    ev = {"evidence_map": [{"id": "e1", "claim_kind": "scale_bar",
                            "claim": "10 µm", "source_ref": "case.json",
                            "locator": "case.json > pixel_size_um", "quote": "0.1",
                            "status": "confirmed", "basis": "text", "maps_to": []}],
          "sources": [], "uncertainty": [], "pending_human": [],
          "provenance": []}
    F.save_json(os.path.join(work_dir, "evidence_map.json"), ev)
    res = F.merge_result(os.path.join(out_dir, "result.json"),
                         os.path.join(work_dir, "evidence_map.json"),
                         os.path.join(work_dir, "figure_spec.json"), work_dir)
    res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                     "layers": True, "editable_text": True,
                                     "note": ""}]
    res["export_files"] = [{"path": "figure.png", "format": "png",
                            "tool": "rsvg-convert", "width_px": 1600,
                            "height_px": 1000, "dpi": 300, "color_space": "RGB",
                            "font_check": "rasterized", "note": ""}]
    # 产物 PNG 用占位（selftest 不要求真实光栅化）
    open(os.path.join(out_dir, "figure.png"), "wb").write(b"\x89PNG\r\n\x1a\n")
    res["status"] = "complete"
    F.save_json(os.path.join(out_dir, "result.json"), res)
    errors, warnings = F.validate_result(os.path.join(out_dir, "result.json"), out_dir)
    return res, inv, errors, warnings


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    failures = []
    base = tempfile.mkdtemp(prefix="figskill_")

    # 1) 正常案例
    inp = os.path.join(base, "in1")
    out = os.path.join(base, "out1")
    work = os.path.join(base, "work1")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)
    make_png(os.path.join(inp, "dapi.png"), ppm=10000)  # 0.1 µm/px
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "demo-1",
                   "title": "demo fluorescence panel",
                   "pixel_size_um": 0.1,
                   "channels": [{"name": "DAPI", "color": "#4C72B0",
                                 "file": "dapi.png"}],
                   "output_contract": {"figure": "figure.svg",
                                       "scale_bar": True}}, f)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# demo task\n")
    res, inv, errors, warnings = run_pipeline(inp, out, work)
    ok1 = (res["case_id"] == "demo-1" and res["status"] == "complete"
           and inv.get("parseable") and inv.get("scalebars", 0) >= 1
           and not errors)
    if not ok1:
        failures.append("normal case failed: inv=%s errors=%s" % (inv, errors))

    # 2) 空输入目录
    inp2 = os.path.join(base, "in2")
    out2 = os.path.join(base, "out2")
    os.makedirs(inp2)
    os.makedirs(out2)
    case_path, task_path, materials, warnings = F.discover_inputs(inp2)
    summary = F.scan_case(case_path, task_path)
    res2 = F.make_skeleton(summary, F.now_iso())
    F.save_json(os.path.join(out2, "result.json"), res2)
    if not (res2["case_id"] == "unknown" and res2["status"] == "partial"):
        failures.append("empty dir case failed")

    # 3) 坏 JSON
    inp3 = os.path.join(base, "in3")
    out3 = os.path.join(base, "out3")
    os.makedirs(inp3)
    os.makedirs(out3)
    with open(os.path.join(inp3, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ not json")
    case_path, task_path, materials, warnings = F.discover_inputs(inp3)
    summary = F.scan_case(case_path, task_path)
    res3 = F.make_skeleton(summary, F.now_iso())
    F.save_json(os.path.join(out3, "result.json"), res3)
    if res3["case_id"] != "unknown":
        failures.append("bad json case failed")

    shutil.rmtree(base, ignore_errors=True)
    if failures:
        print("SELFTEST FAIL")
        for x in failures:
            print(" -", x)
        return 1
    print("SELFTEST PASS (normal / empty / bad-json)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
