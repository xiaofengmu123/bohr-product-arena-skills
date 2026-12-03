#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 曲线数字化 Skill 的自检。

在临时目录构造一个合成「扫描曲线图」（真实 PNG：白底、黑坐标框、红色已知
曲线），并构造 case.json（含 output_contract）与 task.md，然后走完整管线：
scaffold → ingest → calibrate → trace → render → export → merge → validate，
逐项断言：
  1. frontmatter 齐备（name/description/version）
  2. result.json 契约键原样回填且不缺 case_id/status
  3. 恢复数据与真值曲线误差在容差内（验证标定+追踪数学正确）
  4. SVG 可被 XML 解析、含证据互指属性
  5. 空输入目录降级退出码 0 且不抛异常
  6. PNG 解码/编码往返一致（覆盖纯标准库图像路径）

用法：python -B scripts/selftest.py   （退出码 0 为 ALL PASS）
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import core as C  # noqa: E402

MAIN = os.path.join(HERE, "main.py")
PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("PASS  %-42s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("FAIL  %-42s %s" % (name, detail))


def draw_synthetic_plot(path, W=600, H=400):
    """画一个已知的合成曲线图：白底、黑框、红色 y=(x/100)^2 曲线。"""
    # 绘图坐标参数
    x0, y0, x1, y1 = 80, 40, 560, 360  # 像素框（y 向下）
    rows = []
    for y in range(H):
        row = bytearray(W * 3)
        for x in range(W):
            r = g = b = 255
            # 坐标框黑线
            on_border = (abs(x - x0) <= 1 and y0 <= y <= y1) or \
                        (abs(x - x1) <= 1 and y0 <= y <= y1) or \
                        (abs(y - y0) <= 1 and x0 <= x <= x1) or \
                        (abs(y - y1) <= 1 and x0 <= x <= x1)
            if on_border:
                r = g = b = 0
            row[x * 3:x * 3 + 3] = bytes((r, g, b))
        rows.append(row)

    # 红色曲线 y=(x/100)^2，x∈[0,100]，映射到像素；画 3x3 邻域模拟线宽
    def px_of_x(xd):
        return int(round(x0 + (xd / 100.0) * (x1 - x0)))

    def py_of_y(yd):
        return int(round(y1 - (yd / 1.0) * (y1 - y0)))  # y∈[0,1]

    for xd in range(0, 101):
        yd = (xd / 100.0) ** 2
        cx, cy = px_of_x(xd), py_of_y(yd)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                xx, yy = cx + dx, cy + dy
                if 0 <= xx < W and 0 <= yy < H:
                    i = xx * 3
                    rows[yy][i:i + 3] = bytes((220, 40, 40))
    C.encode_png(path, W, H, rows)


def make_case(input_dir):
    """写 case.json（含 output_contract）与 task.md，并生成合成图。"""
    img = os.path.join(input_dir, "figure.png")
    draw_synthetic_plot(img)
    case = {
        "case_id": "selftest-curve",
        "task": "recover the curve data and redraw it as an editable figure",
        "output_contract": {
            "recovered_data_files": [],
            "editable_source_files": [],
            "export_files": [],
            "provenance": [],
        },
        "materials": [{"path": "figure.png", "role": "curve image"}],
    }
    with open(os.path.join(input_dir, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False, indent=2)
    with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 合成曲线数字化自检\n恢复 figure.png 中的曲线数据并重绘。\n")

    # digitize_spec.json：由“视觉步骤”产生的标定与曲线声明
    spec = {
        "source": {"ref": "figure.png", "path": img},
        "plot_area": [80, 40, 560, 360],
        "axes": {
            "x": {"scale": "linear", "min": 0.0, "max": 100.0, "label": "x",
                  "unit": "", "tick_values": [0, 20, 40, 60, 80, 100],
                  "anchors": [{"px": 80, "value": 0.0}, {"px": 560, "value": 100.0}],
                  "evidence_id": "ev_axis_x", "quote": "x tick 0..100", "basis": "pixel"},
            "y": {"scale": "linear", "min": 0.0, "max": 1.0, "label": "y",
                  "unit": "", "tick_values": [0.0, 0.25, 0.5, 0.75, 1.0],
                  "anchors": [{"px": 360, "value": 0.0}, {"px": 40, "value": 1.0}],
                  "evidence_id": "ev_axis_y", "quote": "y tick 0..1", "basis": "pixel"},
        },
        "title": "Synthetic curve y=(x/100)^2",
        "curves": [
            {"id": "c1", "label": "truth curve", "color": [220, 40, 40],
             "tolerance": 60, "bbox": [80, 40, 560, 360], "trace_mode": "single",
             "style": {"line": True, "marker": "circle"},
             "evidence_id": "ev_curve_c1", "quote": "red curve pixels", "basis": "pixel"}
        ],
    }
    with open(os.path.join(input_dir, "digitize_spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    return img


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, timeout=240)
    return r.returncode, r.stdout, r.stderr


def test_png_roundtrip(tmp):
    """PNG 编码→解码往返一致。"""
    W, H = 37, 21
    rows = []
    for y in range(H):
        row = bytearray()
        for x in range(W):
            row += bytes((x * 5 % 256, y * 9 % 256, (x + y) * 3 % 256))
        rows.append(bytes(row))
    p = os.path.join(tmp, "rt.png")
    C.encode_png(p, W, H, rows)
    img = C.decode_png(p)
    ok = img.width == W and img.height == H and img.channels == 3
    for y in range(H):
        for x in range(W):
            r, g, b = img.rgb(x, y)
            if (r, g, b) != (x * 5 % 256, y * 9 % 256, (x + y) * 3 % 256):
                ok = False
    return ok


def test_full_pipeline(tmp):
    input_dir = os.path.join(tmp, "input")
    out_dir = os.path.join(tmp, "output")
    work_dir = os.path.join(tmp, "work")
    os.makedirs(input_dir)
    make_case(input_dir)

    base = [sys.executable, "-B", MAIN]
    common = ["--input", input_dir, "--out", out_dir, "--work", work_dir]

    def step(subcmd, *extra):
        return run(base + [subcmd] + common + list(extra))

    rc, so, se = step("scaffold")
    check("scaffold exit 0", rc == 0, se.strip()[:80])
    rc, so, se = step("ingest")
    check("ingest exit 0", rc == 0, se.strip()[:80])
    rc, so, se = step("calibrate", "--spec",
                      os.path.join(input_dir, "digitize_spec.json"))
    check("calibrate exit 0", rc == 0, se.strip()[:80])
    rc, so, se = step("trace", "--spec", os.path.join(input_dir, "digitize_spec.json"),
                      "--image", os.path.join(input_dir, "figure.png"))
    check("trace exit 0", rc == 0, se.strip()[:80])

    # 恢复数据正确性
    data, err = C.load_json(os.path.join(out_dir, "recovered_data.json"))
    check("recovered_data.json exists", data is not None and not err)
    if data and data.get("curves"):
        pts = data["curves"][0].get("points", [])
        check("curve has points", len(pts) > 50, "n=%d" % len(pts))
        # 找 x≈50 的点，y 应≈0.25
        best = min(pts, key=lambda p: abs(p["x"] - 50.0))
        dev = abs(best["y"] - 0.25)
        check("recovered y(50)≈0.25", dev < 0.03,
              "x=%.3f y=%.4f dev=%.5f" % (best["x"], best["y"], dev))
        check("per-point uncertainty present",
              best.get("uy") is not None and best["uy"] >= 0,
              "uy=%.5f" % (best["uy"] or 0))

    check("recovered_data.csv exists", os.path.exists(os.path.join(out_dir, "recovered_data.csv")))

    rc, so, se = step("render", "--spec", os.path.join(input_dir, "digitize_spec.json"),
                      "--data", os.path.join(out_dir, "recovered_data.json"),
                      "--svg", os.path.join(out_dir, "figure.svg"))
    check("render exit 0", rc == 0, se.strip()[:80])
    svg = os.path.join(out_dir, "figure.svg")
    check("figure.svg exists", os.path.exists(svg))
    if os.path.exists(svg):
        inv = C.svg_inventory(svg)
        check("svg parses", inv.get("ok"), str(inv)[:80])
        txt = open(svg, encoding="utf-8").read()
        check("svg has evidence ids", "data-evidence-id" in txt and "data-source-ref" in txt)

    rc, so, se = step("export", "--svg", svg)
    check("export exit 0 (graceful)", rc == 0, se.strip()[:80])

    rc, so, se = step("merge", "--result", os.path.join(out_dir, "result.json"),
                      "--spec", os.path.join(input_dir, "digitize_spec.json"),
                      "--data", os.path.join(out_dir, "recovered_data.json"),
                      "--calibration", os.path.join(work_dir, "calibration.json"))
    check("merge exit 0", rc == 0, se.strip()[:80])

    rc, so, se = step("validate", "--result", os.path.join(out_dir, "result.json"),
                      "--output-dir", out_dir)
    check("validate exit 0 (no errors)", rc == 0,
          (so.strip()[:120]))

    res, rerr = C.load_json(os.path.join(out_dir, "result.json"))
    check("result.json valid", res is not None and not rerr)
    if res and isinstance(res, dict):
        check("case_id present", bool(res.get("case_id")))
        check("status present", res.get("status") in ("partial", "complete", "failed"))
        # 契约键回填
        for k in ("recovered_data_files", "editable_source_files", "export_files", "provenance"):
            check("contract key %s backfilled" % k, k in res)
        check("evidence_map has locator+quote",
              all("locator" in e and "quote" in e for e in res.get("evidence_map", []))
              and len(res.get("evidence_map", [])) >= 3)
        check("change_log non-empty", len(res.get("change_log", [])) >= 1)


def test_empty_input(tmp):
    empty = os.path.join(tmp, "empty_in")
    out = os.path.join(tmp, "empty_out")
    work = os.path.join(tmp, "empty_work")
    os.makedirs(empty)
    rc, so, se = run([sys.executable, "-B", MAIN, "scaffold",
                      "--input", empty, "--out", out, "--work", work])
    check("empty input scaffold exit 0", rc == 0, se.strip()[:80])
    res, err = C.load_json(os.path.join(out, "result.json"))
    check("empty input writes partial skeleton",
          res is not None and res.get("status") == "partial" and res.get("case_id") == "unknown")


def test_frontmatter():
    p = os.path.join(ROOT, "SKILL.md")
    check("SKILL.md exists", os.path.exists(p))
    if not os.path.exists(p):
        return
    txt = open(p, encoding="utf-8").read()
    check("frontmatter has name", "\nname:" in txt and "---" in txt)
    check("frontmatter has description", "\ndescription:" in txt)
    check("frontmatter has version", "\nversion:" in txt)
    body = txt.split("---", 2)
    if len(body) >= 3:
        lines = [l for l in body[2].splitlines() if l.strip()]
        check("SKILL.md body <=180 lines", len(lines) <= 180, "%d lines" % len(lines))


def test_help():
    rc, so, se = run([sys.executable, "-B", MAIN, "--help"])
    check("main.py --help exit 0", rc == 0)


def main():
    tmp = tempfile.mkdtemp(prefix="curve_selftest_")
    try:
        test_frontmatter()
        test_help()
        check("png roundtrip", test_png_roundtrip(tmp))
        test_full_pipeline(tmp)
        test_empty_input(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n===== SELFTEST SUMMARY =====")
    print("PASS: %d   FAIL: %d" % (len(PASS), len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
