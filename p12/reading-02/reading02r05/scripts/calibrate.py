#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calibrate.py —— 像素↔数据坐标标定与曲线数字化（纯标准库）。

线性轴：value = a*px + b；对数轴：log10(value) = a*px + b。
y 像素按图像坐标系（自上而下递增）输入，负斜率由最小二乘自动处理。
双轴图：左右轴/上下轴分别标定，各自系列各自数字化。
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import sys


def parse_pairs(text: str):
    """'100=0,500=10' -> [(100.0, 0.0), (500.0, 10.0)]。"""
    if not text:
        raise ValueError("empty point list")
    out = []
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if "=" not in token:
            raise ValueError("bad pair (need pixel=value): %r" % token)
        px, val = token.split("=", 1)
        out.append((float(px), float(val)))
    return out


def fit(points, axis_type: str):
    """最小二乘拟合。返回 dict(axis, a, b, points, residuals)。"""
    if len(points) < 2:
        raise ValueError("calibration needs >= 2 points, got %d" % len(points))
    n = len(points)
    sx = sy = sxx = sxy = 0.0
    for px, v in points:
        if axis_type == "log" and v <= 0:
            raise ValueError("log axis value must be > 0, got %r" % v)
        u = math.log10(v) if axis_type == "log" else v
        sx += px
        sy += u
        sxx += px * px
        sxy += px * u
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-12:
        raise ValueError("degenerate calibration points (identical or collinear pixels)")
    a = (n * sxy - sx * sy) / denom
    b = (sy - a * sx) / n
    residuals = []
    for px, v in points:
        u = math.log10(v) if axis_type == "log" else v
        residuals.append(round(u - (a * px + b), 9))
    return {"axis": axis_type, "a": a, "b": b, "points": points, "residuals": residuals}


def to_data(cal, px: float) -> float:
    u = cal["a"] * px + cal["b"]
    return math.pow(10.0, u) if cal["axis"] == "log" else u


def to_pixel(cal, value: float) -> float:
    u = math.log10(value) if cal["axis"] == "log" else value
    return (u - cal["b"]) / cal["a"]


def _rmse(cal) -> float:
    if not cal["residuals"]:
        return 0.0
    ss = sum(r * r for r in cal["residuals"])
    return math.sqrt(ss / len(cal["residuals"]))


def _fmt(x: float) -> str:
    s = "%.10g" % x
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def cmd_calibrate(args) -> int:
    cal = fit(parse_pairs(args.points), args.axis)
    if cal["axis"] == "log":
        print("fit: log10(value) = %.10g * px + %.10g" % (cal["a"], cal["b"]))
    else:
        print("fit: value = %.10g * px + %.10g" % (cal["a"], cal["b"]))
    for (px, v), r in zip(cal["points"], cal["residuals"]):
        print("  point px=%s value=%s residual=%s" % (_fmt(px), _fmt(v), _fmt(r)))
    print("rmse(transformed)=%s  slope=%s  intercept=%s" % (_fmt(_rmse(cal)), _fmt(cal["a"]), _fmt(cal["b"])))
    return 0


def cmd_digitize(args) -> int:
    xc = fit(parse_pairs(args.x_points), args.x_axis)
    yc = fit(parse_pairs(args.y_points), args.y_axis)
    rows = []
    for token in args.points.split(";"):
        token = token.strip()
        if not token:
            continue
        if "," not in token:
            raise ValueError("bad pixel point (need px,py): %r" % token)
        px_s, py_s = token.split(",", 1)
        px, py = float(px_s), float(py_s)
        rows.append((px, py, to_data(xc, px), to_data(yc, py)))
    if not rows:
        raise ValueError("no pixel points given")
    print("px\tpy\tdata_x\tdata_y")
    for px, py, dx, dy in rows:
        print("%s\t%s\t%s\t%s" % (_fmt(px), _fmt(py), _fmt(dx), _fmt(dy)))
    if args.out:
        outdir = os.path.dirname(args.out)
        if outdir:
            os.makedirs(outdir, exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["px", "py", "data_x", "data_y"])
            for px, py, dx, dy in rows:
                w.writerow([px, py, dx, dy])
        print("wrote %s" % args.out)
    return 0


def cmd_selfcheck() -> int:
    checks = []
    cal = fit([(0.0, 0.0), (100.0, 10.0)], "linear")
    checks.append(("linear_midpoint", abs(to_data(cal, 50.0) - 5.0) < 1e-9))
    cal = fit([(0.0, 1.0), (100.0, 10.0)], "log")
    checks.append(("log_midpoint", abs(to_data(cal, 50.0) - math.sqrt(10.0)) < 1e-9))
    checks.append(("log_inverse", abs(to_pixel(cal, to_data(cal, 37.0)) - 37.0) < 1e-9))
    cal = fit([(0.0, 2.0), (50.0, 4.0), (100.0, 6.0)], "linear")
    checks.append(("linear_3pt_residual", all(abs(r) < 1e-9 for r in cal["residuals"])))
    ok = all(passed for _, passed in checks)
    for name, passed in checks:
        print("[%s] %s" % ("PASS" if passed else "FAIL", name))
    return 0 if ok else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="像素↔数据坐标标定与曲线数字化（纯标准库）")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calibrate", help="拟合单条轴")
    c.add_argument("--axis", choices=["linear", "log"], required=True, help="轴类型")
    c.add_argument("--points", required=True, help='标定点 "像素=数值,像素=数值"，如 "100=0,500=10"')
    c.set_defaults(func=cmd_calibrate)

    d = sub.add_parser("digitize", help="像素点转数据坐标")
    d.add_argument("--x-axis", choices=["linear", "log"], required=True)
    d.add_argument("--x-points", required=True, help='x 轴标定点 "像素=数值,像素=数值"')
    d.add_argument("--y-axis", choices=["linear", "log"], required=True)
    d.add_argument("--y-points", required=True, help='y 轴标定点 "像素=数值,像素=数值"')
    d.add_argument("--points", required=True, help='像素点 "px,py;px,py"')
    d.add_argument("--out", default=None, help="可选 CSV 输出路径")
    d.set_defaults(func=cmd_digitize)

    s = sub.add_parser("selfcheck", help="数值自检")
    s.set_defaults(func=lambda _a: cmd_selfcheck())

    args = p.parse_args(argv)
    try:
        if args.cmd == "selfcheck":
            return cmd_selfcheck()
        return args.func(args)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
