#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — curve-digitizer 自检。

在临时目录内构造合成输入，端到端跑 scaffold -> calibrate -> transform ->
render -> export -> merge -> validate，并额外验证空输入目录与坏 JSON 的降级
路径。全部只用标准库，不依赖 numpy/matplotlib/外部渲染器（导出失败走诚实
降级路径，不判为自检失败）。退出码 0 表示通过。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
FAILURES = []


def run(args, **kw):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def check(cond, msg):
    if cond:
        print("PASS  %s" % msg)
    else:
        print("FAIL  %s" % msg)
        FAILURES.append(msg)


def main():
    root = tempfile.mkdtemp(prefix="curve-digitizer-selftest-")
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(inp)

    # 1) 空输入目录：scaffold 退出 0，写 insufficient 语义骨架
    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    check(r.returncode == 0, "空输入 scaffold 退出码 0")
    rj = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check(rj.get("status") in ("partial", "failed", "insufficient_evidence"),
          "空输入骨架 status 合法")
    check(any(u.get("item") == "case_id" for u in rj.get("uncertainty", [])),
          "空输入在 uncertainty 记录 case_id 缺失")

    # 2) 合成案例：case.json + figure_spec（像素采样）
    os.remove(os.path.join(out, "result.json"))
    case = {
        "case_id": "selftest-001",
        "task": "从合成曲线图恢复数据并重绘",
        "output_contract": {
            "recovered_data": None, "figure_svg": None, "figure_png": None,
            "calibration": None, "uncertainty": None,
        },
        "materials": ["figure.png"],
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    # 一个线性标定：x: px 100..500 -> 0..100；y: px 400..100 -> 0..10
    spec = {
        "case_id": "selftest-001",
        "image": {"path": "figure.png", "width_px": 600, "height_px": 500},
        "pixel_uncertainty_px": 0.5,
        "title": "Synthetic dose response",
        "x_label": "Dose (uM)", "y_label": "Response (%)",
        "calibration": {
            "x_axis": {"scale": "linear", "p0": 100, "p1": 500,
                       "v0": 0, "v1": 100, "label": "Dose", "unit": "uM"},
            "y_axis": {"scale": "linear", "p0": 400, "p1": 100,
                       "v0": 0, "v1": 10, "label": "Response", "unit": "%"},
        },
        "series": [
            {"id": "s1", "label": "Control", "color": "#1f77b4", "marker": "o",
             "linestyle": "solid",
             "points_px": [[100, 400], [200, 300], [300, 200], [400, 100]],
             "evidence": {"locator": "figure.png 左上蓝色曲线",
                          "quote": "Control", "basis": "pixel_reading",
                          "status": "confirmed"}},
            {"id": "s2", "label": "Treated", "color": "#d62728", "marker": "s",
             "linestyle": "dashed",
             "points_px": [[100, 380], [200, 340], [300, 240], [400, 180]],
             "evidence": {"locator": "figure.png 红色虚线曲线",
                          "quote": "Treated", "basis": "pixel_reading",
                          "status": "confirmed"}},
        ],
    }
    spec_path = os.path.join(work, "figure_spec.json")
    os.makedirs(work, exist_ok=True)
    with open(spec_path, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False)

    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    check(r.returncode == 0, "scaffold 正常案例退出码 0")
    rj = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check(rj.get("case_id") == "selftest-001", "case_id 正确")
    check(all(k in rj for k in case["output_contract"]), "output_contract 键已回填")

    r = run(["calibrate", "--spec", spec_path, "--work", work,
             "--out", os.path.join(work, "calibration.validated.json")])
    check(r.returncode == 0, "calibrate 通过")
    cj = json.load(open(os.path.join(work, "calibration.validated.json"), encoding="utf-8"))
    check(cj.get("ok") is True, "calibrate 报告 ok")

    data_path = os.path.join(work, "recovered_data.json")
    r = run(["transform", "--spec", spec_path, "--out", data_path, "--work", work])
    check(r.returncode == 0, "transform 通过")
    dj = json.load(open(data_path, encoding="utf-8"))
    check(len(dj.get("series", [])) == 2, "transform 恢复 2 条曲线")
    p0 = dj["series"][0]["points"][0]
    check(abs(p0["x"] - 0.0) < 1e-9 and abs(p0["y"] - 0.0) < 1e-9,
          "首点 (100,400)px 映射到 (0,0) 数据坐标")
    check(p0.get("u_x") is not None and p0.get("u_y") is not None,
          "误差传播字段存在")

    svg_path = os.path.join(out, "figure.svg")
    csv_path = os.path.join(out, "recovered_data.csv")
    r = run(["render", "--data", data_path, "--svg", svg_path, "--csv", csv_path,
             "--work", work])
    check(r.returncode == 0, "render 通过")
    check(os.path.isfile(svg_path) and os.path.getsize(svg_path) > 0, "SVG 已生成")
    check(os.path.isfile(csv_path) and os.path.getsize(csv_path) > 0, "CSV 已生成")
    import xml.etree.ElementTree as ET
    try:
        ET.parse(svg_path)
        check(True, "SVG 可被 XML 解析")
    except Exception as e:
        check(False, "SVG 可解析: %s" % e)

    r = run(["export", "--svg", svg_path, "--out", out, "--work", work])
    # 导出在无渲染器环境允许失败，但命令本身应退出 0（诚实降级记录）
    check(r.returncode == 0, "export 命令退出码 0（无渲染器时诚实降级）")

    r = run(["merge", "--result", os.path.join(out, "result.json"),
             "--data", data_path, "--work", work])
    check(r.returncode == 0, "merge 通过")
    rj = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    png_exists = os.path.isfile(os.path.join(out, "figure.png"))
    expected_status = "complete" if png_exists else "partial"
    check(rj.get("status") == expected_status,
          "merge 后 status 与环境一致（%s）" % expected_status)
    check(len(rj.get("evidence_map", [])) == 2, "evidence_map 2 条")
    check(all(e.get("locator") and e.get("quote") for e in rj["evidence_map"]),
          "evidence_map 每条有 locator+quote")

    r = run(["validate", "--result", os.path.join(out, "result.json"),
             "--output-dir", out])
    check(r.returncode == 0, "validate 通过（终版契约完整）")

    # 3) 坏 JSON 降级：case.json 写坏，scaffold 不崩、记录 degradation
    out2 = os.path.join(root, "output2")
    inp2 = os.path.join(root, "input2")
    os.makedirs(inp2)
    with open(os.path.join(inp2, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ this is not json")
    r = run(["scaffold", "--input", inp2, "--out", out2, "--work",
             os.path.join(root, "work2")])
    check(r.returncode == 0, "坏 JSON scaffold 退出码 0")
    rj2 = json.load(open(os.path.join(out2, "result.json"), encoding="utf-8"))
    check(any(d.get("detail") and "不可解析" in d.get("detail", "")
              for d in rj2.get("degradations", [])),
          "坏 JSON 记录到 degradations")

    shutil.rmtree(root, ignore_errors=True)
    if FAILURES:
        print("\n%d failure(s)" % len(FAILURES))
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
