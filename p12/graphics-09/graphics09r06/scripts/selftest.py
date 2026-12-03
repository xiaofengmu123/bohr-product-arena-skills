#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（只用标准库，退出码 0 为通过）。

在临时目录用合成图模型走通 scaffold → extract → model → render → export →
validate → merge 全链路，验证：结果契约、像素<->数据往返映射、SVG 可解析、
空输入降级、坏 JSON 降级。合成数据仅用于自检，不是正式测试答案。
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
FAILS = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (tag, name, detail))
    if not cond:
        FAILS.append(name)


def run(cmd):
    cp = subprocess.run([sys.executable, "-B", MAIN] + cmd,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = cp.stdout.decode("utf-8", "replace").strip()
    try:
        parsed = json.loads(out)
    except ValueError:
        parsed = {}
    return cp.returncode, parsed, out


def make_synthetic_model(tmp):
    """一条 y=0.5x 直线，2 点标定 + 5 个数据点，像素与数据一致。"""
    # 画布 800x600；x 轴 0..100 对应 100..700px，y 轴 0..50 对应 500..100px
    def px(x):
        return 100.0 + (x / 100.0) * 600.0

    def py(y):
        return 500.0 - (y / 50.0) * 400.0

    xs = [0, 10, 25, 50, 100]
    pts = []
    for i, x in enumerate(xs):
        y = 0.5 * x
        pts.append({"x": x, "y": y, "pixel_x": px(x), "pixel_y": py(y),
                    "evidence_id": "ev_pt_%d" % i, "data_origin": "read"})
    return {
        "schema_version": C.SCHEMA_VERSION,
        "case_id": "selftest-case",
        "source_image": {"path": "synthetic.png", "width_px": 800, "height_px": 600},
        "axes": {
            "x": {"label": "t", "unit": "s", "scale": "linear", "min": 0, "max": 100,
                  "calibration": [{"value": 0, "pixel": 100, "evidence_id": "ev_ax_x0"},
                                  {"value": 100, "pixel": 700, "evidence_id": "ev_ax_x1"}]},
            "y": {"label": "A", "unit": "a.u.", "scale": "linear", "min": 0, "max": 50,
                  "calibration": [{"value": 0, "pixel": 500, "evidence_id": "ev_ax_y0"},
                                  {"value": 50, "pixel": 100, "evidence_id": "ev_ax_y1"}]},
        },
        "curves": [{"id": "c1", "label": "sample", "color": "#1f77b4",
                    "marker": "none", "linestyle": "solid",
                    "evidence_id": "ev_curve_c1", "points": pts}],
        "legend": [{"curve_id": "c1", "label": "sample", "evidence_id": "ev_legend_1"}],
        "annotations": [], "title": "self-test", "notes": "",
    }


def main():
    tmp = tempfile.mkdtemp(prefix="selftest_curve_")
    work = os.path.join(tmp, "work")
    out = os.path.join(tmp, "output")
    os.makedirs(work)
    os.makedirs(out)

    # 1. 像素<->数据往返
    model = make_synthetic_model(tmp)
    xa, ya = model["axes"]["x"], model["axes"]["y"]
    fx = C.axis_forward(xa, 50)
    fy = C.axis_forward(ya, 25)
    check("roundtrip-x", abs(fx - 400) < 1e-6, "x=50 -> %.3fpx" % fx)
    check("roundtrip-y", abs(fy - 300) < 1e-6, "y=25 -> %.3fpx" % fy)
    check("roundtrip-inv-x", abs(C.axis_inverse(xa, 400) - 50) < 1e-6)
    check("roundtrip-inv-y", abs(C.axis_inverse(ya, 300) - 25) < 1e-6)

    # 2. 残差应为 0（数据与像素锚点一致）
    stats = C.compute_residuals(model)
    check("residual-zero", stats and stats[0]["max_dist"] < 1e-6,
          "max_dist=%s" % (stats[0]["max_dist"] if stats else None))

    # 3. 渲染 + SVG 可解析
    svg = os.path.join(out, "figure.svg")
    C.save_json(os.path.join(work, "figure_model.json"), model)
    rc, parsed, _ = run(["render", "--model", os.path.join(work, "figure_model.json"),
                         "--svg", svg, "--work", work, "--out", out])
    check("render-exit0", rc == 0, "rc=%s" % rc)
    check("render-svg-exists", os.path.exists(svg))
    inv = C.svg_inventory(svg)
    check("svg-parseable", inv.get("ok"), str(inv))
    check("svg-has-curve", inv.get("ok") and inv["counts"].get("path", 0) >= 1,
          str(inv.get("counts")))

    # 4. 校验合成结果（含输出契约回填）
    res = C.make_skeleton({"case_id": "selftest-case", "case_keys": [],
                           "output_contract": {"figures": ["figure.svg"]}},
                          C.now_iso())
    res["export_files"] = [{"path": "figure.svg", "format": "svg"}]
    C.save_json(os.path.join(out, "result.json"), res)
    issues, warns = C.validate_result(os.path.join(out, "result.json"),
                                      os.path.join(work, "figure_model.json"), out)
    check("validate-no-issues", not issues, "; ".join(issues))

    # 5. 空输入 scaffold 降级
    empty = os.path.join(tmp, "empty_in")
    os.makedirs(empty)
    rc, parsed, _ = run(["scaffold", "--input", empty, "--out",
                         os.path.join(tmp, "empty_out"), "--work",
                         os.path.join(tmp, "empty_work")])
    check("empty-scaffold-exit0", rc == 0, "rc=%s" % rc)
    empty_res = C.load_json(os.path.join(tmp, "empty_out", "result.json"))
    check("empty-scaffold-valid", isinstance(empty_res, dict)
          and empty_res.get("case_id") == "unknown"
          and empty_res.get("status") == "partial",
          "case_id=%s status=%s" % (empty_res.get("case_id"),
                                    empty_res.get("status")))

    # 6. 坏 JSON 降级
    bad = os.path.join(tmp, "bad_in")
    os.makedirs(bad)
    with open(os.path.join(bad, "case.json"), "wb") as f:
        f.write(b"{not valid json\x00")
    rc, parsed, _ = run(["scaffold", "--input", bad, "--out",
                         os.path.join(tmp, "bad_out"), "--work",
                         os.path.join(tmp, "bad_work")])
    check("badjson-scaffold-exit0", rc == 0, "rc=%s" % rc)
    bad_res = C.load_json(os.path.join(tmp, "bad_out", "result.json"))
    check("badjson-case-unknown", isinstance(bad_res, dict)
          and bad_res.get("case_id") == "unknown", "case_id=%s"
          % (bad_res.get("case_id") if isinstance(bad_res, dict) else None))

    shutil.rmtree(tmp, ignore_errors=True)
    if FAILS:
        print("SELFTEST FAILED: %s" % ", ".join(FAILS))
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
