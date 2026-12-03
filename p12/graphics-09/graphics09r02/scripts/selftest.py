#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — curve-digitizer 端到端自检（仅标准库）。

在一个临时目录里构造「合成曲线图 + case.json + task.md」，跑完整管线：
scaffold → discover → calibrate → trace → render → export → merge → validate。
退出码 0 表示通过；任何断言失败打印原因并以非 0 退出。
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
sys.path.insert(0, HERE)
import core as C  # noqa: E402

FAILS = []


def check(cond, msg):
    if cond:
        print("PASS  %s" % msg)
    else:
        print("FAIL  %s" % msg)
        FAILS.append(msg)


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args, cwd=cwd or HERE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace")


def main():
    tmp = tempfile.mkdtemp(prefix="curvedig_")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    try:
        img = os.path.join(inp, "case_curve.png")
        C.synth_image(img)
        case = {
            "case_id": "selftest-001",
            "task": "从曲线图片恢复数据并可编辑重绘",
            "materials": ["case_curve.png"],
            "output_contract": {
                "editable_source_files": [], "export_files": [],
                "sources": [], "uncertainty": [],
            },
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# selftest\n\n曲线图片的数据恢复与可编辑重绘。\n")

        base = ["--input", inp, "--work", work]
        r = run(["scaffold"] + base + ["--out", out])
        check(r.returncode == 0, "scaffold 退出码 0")
        res = C.load_json(os.path.join(out, "result.json"), {})
        check(res.get("case_id") == "selftest-001", "scaffold 回填 case_id")
        check(res.get("status") == "partial", "scaffold 先落 partial 骨架")

        r = run(["discover"] + base + ["--out", out])
        check(r.returncode == 0, "discover 退出码 0")
        analysis = C.load_json(os.path.join(work, "analysis.json"), {})
        frame = (analysis.get("images") or [{}])[0].get("analysis", {}).get("frame")
        check(bool(frame), "discover 检测到坐标轴框架")

        cal_input = {
            "x_scale": "linear", "y_scale": "linear",
            "x_anchors": [{"pixel": 90, "value": 0.0}, {"pixel": 760, "value": 6.283185307}],
            "y_anchors": [{"pixel": 490, "value": -1.0}, {"pixel": 40, "value": 1.0}],
            "x_label": "t", "y_label": "sin(t)",
        }
        C.save_json(os.path.join(work, "calibration_input.json"), cal_input)
        r = run(["calibrate", "--analysis", os.path.join(work, "analysis.json"),
                 "--cal", os.path.join(work, "calibration_input.json"),
                 "--out", os.path.join(work, "calibration.json")] + base)
        check(r.returncode == 0, "calibrate 退出码 0")
        cal = C.load_json(os.path.join(work, "calibration.json"), {})
        check(cal.get("calibration", {}).get("x", {}).get("b") is not None, "x 轴标定有系数")

        trace_input = {"series": [{"id": "s0", "color": "#dc2828", "label": "sin(t)"}]}
        C.save_json(os.path.join(work, "trace_input.json"), trace_input)
        r = run(["trace", "--analysis", os.path.join(work, "analysis.json"),
                 "--cal", os.path.join(work, "calibration.json"),
                 "--trace", os.path.join(work, "trace_input.json"),
                 "--out", os.path.join(work, "figure_spec.json"),
                 "--input-dir", inp] + base)
        check(r.returncode == 0, "trace 退出码 0")
        pts = C.load_json(os.path.join(work, "points_s0.json"), {})
        check(pts.get("n_points", 0) > 100, "trace 恢复足够采样点")

        # 数值复核：恢复曲线应接近 sin
        errs = []
        for p in pts.get("points", []):
            if 0 <= p[0] <= 6.2832:
                errs.append(abs(p[1] - math.sin(p[0])))
        check(len(errs) > 50 and sum(errs) / len(errs) < 0.02, "恢复数据误差 < 2%%")

        r = run(["render", "--spec", os.path.join(work, "figure_spec.json"),
                 "--svg", os.path.join(out, "figure.svg")] + base)
        check(r.returncode == 0, "render 退出码 0")
        try:
            ET.parse(os.path.join(out, "figure.svg"))
            check(True, "SVG 可解析")
        except Exception:
            check(False, "SVG 可解析")

        r = run(["export", "--svg", os.path.join(out, "figure.svg"),
                 "--spec", os.path.join(work, "figure_spec.json"),
                 "--out", out] + base)
        check(r.returncode == 0, "export 退出码 0")
        png = os.path.join(out, "figure.png")
        if os.path.exists(png):
            with open(png, "rb") as f:
                head = f.read(8)
            check(head.startswith(b"\x89PNG"), "兜底 PNG 头合法")
        else:
            check(False, "兜底 PNG 已生成")

        r = run(["merge", "--result", os.path.join(out, "result.json"),
                 "--evidence", os.path.join(work, "evidence_map.json"),
                 "--spec", os.path.join(work, "figure_spec.json"),
                 "--out", out] + base)
        check(r.returncode == 0, "merge 退出码 0")

        r = run(["validate", "--result", os.path.join(out, "result.json"),
                 "--output-dir", out] + base)
        check(r.returncode == 0, "validate 退出码 0")
        res = C.load_json(os.path.join(out, "result.json"), {})
        check(len(res.get("evidence_map", [])) >= 1, "evidence_map 非空")
        check(len(res.get("provenance", [])) >= 1, "provenance 非空")
        check(all(e.get("locator") and e.get("quote") for e in res.get("evidence_map", [])),
              "每条 evidence 带 locator + quote")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILS:
        print("\n%d check(s) failed" % len(FAILS))
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
