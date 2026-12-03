#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 = 通过）。

覆盖：
  1. PNG 编码→解码往返一致性（验证手写解码器）
  2. 合成图端到端：发现 → 标定 → 追踪 → 渲染 → 合并 → 校验，且恢复误差可控
  3. 空输入目录 / 坏 JSON 的降级（不崩溃，写合法结果）
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (tag, name, detail))
    if not cond:
        FAILS.append(name)


def run_cli(args, cwd=HERE):
    r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "main.py")] + args,
                       capture_output=True, text=True, cwd=cwd)
    return r


# --------------------------------------------------------------------------- #
# 1. PNG 往返
# --------------------------------------------------------------------------- #

def test_png_roundtrip(tmp):
    W, H = 4, 3
    rgb = bytearray()
    for y in range(H):
        for x in range(W):
            rgb += bytes((x * 50, y * 70, (x + y) * 30))
    p = os.path.join(tmp, "roundtrip.png")
    C.save_png(p, W, H, rgb)
    W2, H2, R, G, B = C.decode_png(open(p, "rb").read())
    ok = (W2 == W and H2 == H)
    for i in range(W * H):
        if (R[i], G[i], B[i]) != (rgb[i * 3], rgb[i * 3 + 1], rgb[i * 3 + 2]):
            ok = False
    check("PNG 往返一致", ok)


# --------------------------------------------------------------------------- #
# 2. 端到端合成图
# --------------------------------------------------------------------------- #

def make_synthetic_plot(path):
    W, H = 800, 600
    buf = bytearray(b"\xff" * (W * H * 3))

    def put(x, y, c):
        if 0 <= x < W and 0 <= y < H:
            i = (y * W + x) * 3
            buf[i], buf[i + 1], buf[i + 2] = c[0], c[1], c[2]

    left, right, top, bottom = 100, 700, 60, 540
    # 黑坐标轴（盒形）+ 刻度
    for (x1, y1, x2, y2) in [(left, top, right, top), (left, bottom, right, bottom),
                             (left, top, left, bottom), (right, top, right, bottom)]:
        C._raster_line(put, x1, y1, x2, y2, (0, 0, 0), 2)
    for k in range(11):
        px = left + int(round(k / 10 * (right - left)))
        C._raster_line(put, px, bottom, px, bottom + 6, (0, 0, 0), 1)
        py = bottom - int(round(k / 10 * (bottom - top)))
        C._raster_line(put, left, py, left - 6, py, (0, 0, 0), 1)

    # 数据映射：x∈[0,10], y∈[0,100]
    def P(x, y):
        return (left + int(round(x / 10 * (right - left))),
                bottom - int(round(y / 100 * (bottom - top))))

    truth = {}
    # 曲线 1：y=10x（红）
    red = [P(x, 10 * x) for x in [i / 200 for i in range(2001)]]
    for k in range(len(red) - 1):
        C._raster_line(put, *red[k], *red[k + 1], (220, 40, 40), 2)
    # 曲线 2：y=100-4(x-5)^2（蓝）
    blue = [P(x, 100 - 4 * (x - 5) ** 2) for x in [i / 200 for i in range(2001)]]
    for k in range(len(blue) - 1):
        C._raster_line(put, *blue[k], *blue[k + 1], (40, 90, 220), 2)
    truth["red"] = [P(x, 10 * x) for x in [i / 100 for i in range(1001)]]
    truth["blue"] = [P(x, 100 - 4 * (x - 5) ** 2) for x in [i / 100 for i in range(1001)]]
    C.save_png(path, W, H, buf)
    return truth, (left, right, top, bottom)


def test_end_to_end(tmp):
    plot = os.path.join(tmp, "case", "plot.png")
    os.makedirs(os.path.dirname(plot), exist_ok=True)
    truth, _frame = make_synthetic_plot(plot)
    case = {
        "id": "challenge-selftest",
        "title": "合成曲线测试",
        "output_contract": {
            "svg": "path to editable svg",
            "png": "path to png",
            "recovered_csv": "path to csv",
            "curve_count": "number of curves",
        },
    }
    with open(os.path.join(tmp, "case", "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(tmp, "case", "task.md"), "w", encoding="utf-8") as f:
        f.write("# 合成测试\n曲线 x∈[0,10] y∈[0,100]\n")

    inp = os.path.join(tmp, "case")
    out = os.path.join(tmp, "out")
    work = os.path.join(tmp, "work")
    common = ["--input", inp, "--out", out, "--work", work]

    r = run_cli(["scaffold"] + common)
    check("scaffold 退出码", r.returncode == 0, r.stdout.strip()[:80])
    r = run_cli(["discover"] + common)
    check("discover 退出码", r.returncode == 0, r.stdout.strip()[:120])
    r = run_cli(["calibrate", "--image", plot, "--xmin", "0", "--xmax", "10",
                 "--ymin", "0", "--ymax", "100", "--xlabel", "x", "--ylabel", "y",
                 "--title", "synthetic"] + common)
    check("calibrate 退出码", r.returncode == 0, r.stdout.strip()[:120])
    calib = os.path.join(work, "calibration.json")
    r = run_cli(["digitize", "--calib", calib] + common)
    check("digitize 退出码", r.returncode == 0, r.stdout.strip()[:160])
    curves = os.path.join(work, "curves.json")
    r = run_cli(["render", "--calib", calib, "--curves", curves,
                 "--svg", os.path.join(out, "figure.svg")] + common)
    check("render 退出码", r.returncode == 0, r.stdout.strip()[:120])
    r = run_cli(["merge", "--result", os.path.join(out, "result.json"),
                 "--calib", calib, "--curves", curves] + common)
    check("merge 退出码", r.returncode == 0, r.stdout.strip()[:160])
    r = run_cli(["validate", "--result", os.path.join(out, "result.json"),
                 "--output-dir", out] + common)
    check("validate 退出码 0", r.returncode == 0, (r.stdout + r.stderr).strip()[:200])

    # 产物存在性与契约回填
    res = C.load_json(os.path.join(out, "result.json"))
    check("result.json 存在", res is not None)
    check("case_id 对齐", res and res.get("case_id") == "challenge-selftest")
    check("契约字段回填 svg", res and res.get("svg") == "figure.svg", str(res.get("svg")))
    check("SVG 存在", os.path.exists(os.path.join(out, "figure.svg")))
    check("PNG 存在", os.path.exists(os.path.join(out, "figure.png")))
    check("PDF 存在", os.path.exists(os.path.join(out, "figure.pdf")))
    check("CSV 存在", os.path.exists(os.path.join(out, "recovered_data.csv")))

    # 恢复精度：两条曲线、点数、误差（按颜色匹配真值，不假设顺序）
    data = C.load_json(os.path.join(out, "recovered_data.json"))
    n_curves = len(data.get("curves", [])) if data else 0
    check("曲线数量==2", n_curves == 2, "实际 %d" % n_curves)

    def pick(pred):
        r, g, b = int(pred[1:3], 16), int(pred[3:5], 16), int(pred[5:7], 16)
        return "red" if (r - b) > 80 else ("blue" if (b - r) > 80 else None)

    if n_curves >= 2:
        check("点数>=20", all(len(c["points"]) >= 20 for c in data["curves"]),
              str([len(c["points"]) for c in data["curves"]]))
        for c in data["curves"]:
            kind = pick(c.get("color_hex", ""))
            if kind is None:
                continue
            errs = []
            for (xd, yd) in c["points"]:
                yt = 10 * xd if kind == "red" else 100 - 4 * (xd - 5) ** 2
                errs.append(abs(yd - yt))
            mae = sum(errs) / len(errs)
            check("%s 曲线 MAE < 0.5" % kind, mae < 0.5, "MAE=%.3f" % mae)


# --------------------------------------------------------------------------- #
# 3. 降级场景
# --------------------------------------------------------------------------- #

def test_degradation(tmp):
    empty = os.path.join(tmp, "empty")
    os.makedirs(empty, exist_ok=True)
    out = os.path.join(tmp, "empty_out")
    work = os.path.join(tmp, "empty_work")
    r = run_cli(["scaffold", "--input", empty, "--out", out, "--work", work])
    res = C.load_json(os.path.join(out, "result.json"))
    check("空目录不崩溃且写骨架", r.returncode == 0 and res is not None)
    check("空目录 uncertainty 说明", bool(res and res.get("uncertainty")))

    bad = os.path.join(tmp, "bad")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    r = run_cli(["scaffold", "--input", bad, "--out", os.path.join(tmp, "bad_out"),
                 "--work", os.path.join(tmp, "bad_work")])
    check("坏 JSON 不崩溃", r.returncode == 0)


def main():
    tmp = tempfile.mkdtemp(prefix="curvedigi_selftest_")
    test_png_roundtrip(tmp)
    test_end_to_end(tmp)
    test_degradation(tmp)
    print("----")
    if FAILS:
        print("FAILED: %s" % ", ".join(FAILS))
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
