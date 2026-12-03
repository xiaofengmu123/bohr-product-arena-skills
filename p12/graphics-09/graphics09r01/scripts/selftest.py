#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 端到端自检：在临时目录里合成一张曲线图，跑完整管线。

不依赖 numpy/PIL；用 core_impl 自绘 PNG 作为合成输入，因此不预写任何正式测试产物。
退出码 0 表示「解码 -> 追踪 -> SVG/PNG/PDF 导出 -> 校验 -> 合并」全链路通过。
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

MAIN = os.path.join(HERE, "main.py")


def make_synthetic(tmp):
    """合成一张含坐标轴与一条红色正弦曲线的 PNG。"""
    W, H = 400, 300
    r = C.Raster(W, H, (255, 255, 255))
    x0, y0, x1, y1 = 60, 40, 360, 260
    # 轴框
    for (ax, ay, bx, by) in ((x0, y0, x1, y0), (x1, y0, x1, y1),
                             (x1, y1, x0, y1), (x0, y1, x0, y0)):
        C.draw_line(r, ax, ay, bx, by, (0, 0, 0), 1)
    # 刻度
    for i in range(6):
        tx = x0 + (x1 - x0) * i / 5
        C.draw_line(r, tx, y1, tx, y1 + 5, (0, 0, 0), 1)
        C.draw_text(r, tx - 4, y1 + 8, str(i * 2), 1, (0, 0, 0))
    for i in range(6):
        ty = y1 - (y1 - y0) * i / 5
        C.draw_line(r, x0 - 5, ty, x0, ty, (0, 0, 0), 1)
        C.draw_text(r, x0 - 20, ty - 3, "%.1f" % (i * 0.2), 1, (0, 0, 0))
    # 红色曲线 y = 0.5 + 0.3*sin(2*pi*x/10)，x∈[0,10]
    pts = []
    for i in range(0, 501):
        xd = i * 10 / 500
        yd = 0.5 + 0.3 * math.sin(2 * math.pi * xd / 10)
        px = x0 + (xd / 10) * (x1 - x0)
        py = y1 - (yd / 1.0) * (y1 - y0)
        pts.append((px, py))
    for a, b in zip(pts, pts[1:]):
        C.draw_line(r, a[0], a[1], b[0], b[1], (200, 40, 40), 1)
    path = os.path.join(tmp, "figure.png")
    C.write_png(path, W, H, r.rgb)
    return path


def run(args, cwd):
    cp = subprocess.run([sys.executable, "-B", MAIN] + args, cwd=cwd,
                        capture_output=True, text=True)
    return cp.returncode, (cp.stdout or "") + (cp.stderr or "")


def main():
    tmp = tempfile.mkdtemp(prefix="selftest_curve_")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    img = make_synthetic(inp)
    shutil.move(img, os.path.join(inp, "figure.png"))
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "selftest-001", "output_contract": {
            "editable_source_files": "array", "export_files": "array"}}, f)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 自检合成案例\n")

    spec = {
        "case_id": "selftest-001",
        "source": "figure.png",
        "plot_box": [60, 40, 360, 260],
        "axes": {
            "x": {"min": 0, "max": 10, "scale": "linear", "label": "Time", "unit": "s"},
            "y": {"min": 0, "max": 1, "scale": "linear", "label": "Value", "unit": ""}},
        "curves": [{"id": "c1", "color": [200, 40, 40], "label": "signal",
                    "evidence_id": "ev_001", "source_ref": "figure.png"}],
        "legend": {"position": "upper_right"},
        "title": "selftest",
    }
    spec_path = os.path.join(work, "figure_spec.json")
    os.makedirs(work, exist_ok=True)
    C.save_json(spec_path, spec)

    steps = [
        (["scaffold", "--input", inp, "--out", out, "--work", work], "scaffold"),
        (["ingest", "--input", inp, "--out", out, "--work", work], "ingest"),
        (["trace", "--input", inp, "--out", out, "--work", work, "--spec", spec_path], "trace"),
        (["render", "--spec", spec_path, "--data", os.path.join(out, "recovered_data.json"),
          "--svg", os.path.join(out, "figure.svg")], "render"),
        (["export", "--spec", spec_path, "--data", os.path.join(out, "recovered_data.json"),
          "--out", out, "--work", work], "export"),
        (["merge", "--result", os.path.join(out, "result.json"),
          "--evidence", os.path.join(work, "evidence_map.json"),
          "--spec", spec_path, "--data", os.path.join(out, "recovered_data.json"),
          "--out", out, "--work", work], "merge"),
        (["validate", "--result", os.path.join(out, "result.json"),
          "--output-dir", out], "validate"),
    ]
    for args, name in steps:
        rc, log = run(args, HERE)
        if rc != 0:
            print("FAIL at %s (rc=%d)\n%s" % (name, rc, log))
            shutil.rmtree(tmp, ignore_errors=True)
            return 1
        print("ok %s" % name)

    # 校验产物
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    assert res.get("case_id") == "selftest-001", res.get("case_id")
    assert res.get("status") == "complete", res.get("status")
    assert os.path.exists(os.path.join(out, "figure.svg"))
    assert os.path.exists(os.path.join(out, "figure.png"))
    assert os.path.exists(os.path.join(out, "figure.pdf"))
    assert os.path.exists(os.path.join(out, "recovered_data.json"))
    assert os.path.exists(os.path.join(out, "data_c1.csv"))
    assert len(res.get("evidence_map", [])) >= 3, len(res.get("evidence_map", []))
    for e in res["evidence_map"]:
        assert e.get("locator") and e.get("quote"), "evidence 缺 locator/quote"

    print("PASS: 全链路自检通过")
    print("tmp=%s" % tmp)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
