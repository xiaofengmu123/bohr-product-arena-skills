#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-figure-reading：像素<->数据坐标标定与坐标轴类型判别（仅标准库）。

这是基础 Agent 通常不具备的确定性读图能力，供视觉读图后把"像素点"换算成
"带单位的数据坐标"：
  - convert      由轴锚点（像素+刻度值）标定线性/对数/双轴，逐点换算数据坐标；
  - detect-axis  依据刻度值（及可选像素位置）判别线性轴 / 对数轴，并给出置信度。

像素坐标约定：与视觉模型报告一致，x 向右、y 向下，原点在图像左上角；轴的
"像素"指该刻度在图中的 x（竖轴）或 y（横轴）像素位置。脚本只做数学换算，
锚点值由 Agent 从图面逐字读得，绝不自动猜测刻度。

输入：JSON（--input 文件，缺省从 stdin 读）；输出：JSON（--output 文件，缺省打 stdout）。
退出码 0=成功，1=参数/数据错误。
"""

import argparse
import json
import math
import sys

VERSION = "1.0.0"


def _num(v, field):
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise ValueError("%s must be a number, got %r" % (field, v))
    return float(v)


def fit_linear(xs, ys):
    """最小二乘线性拟合 y = a + b*x。返回 (a, b, residuals)。"""
    n = len(xs)
    sx = sum(xs)
    sy = sum(ys)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, ys))
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-12:
        raise ValueError("anchors are degenerate (identical pixel positions)")
    b = (n * sxy - sx * sy) / denom
    a = (sy - b * sx) / n
    resid = [y - (a + b * x) for x, y in zip(xs, ys)]
    return a, b, resid


def calibrate_axis(axis):
    """axis: {label?, scale, unit?, anchors:[{pixel,value},...]} -> {a,b,scale,n,max_resid,to_value}"""
    scale = axis.get("scale", "linear")
    if scale not in ("linear", "log"):
        raise ValueError("scale must be 'linear' or 'log', got %r" % scale)
    anchors = axis.get("anchors")
    if not isinstance(anchors, list) or len(anchors) < 2:
        raise ValueError("axis needs >=2 anchors, got %r" % (len(anchors) if isinstance(anchors, list) else None))
    pts = []
    seen = {}
    for a in anchors:
        if not isinstance(a, dict):
            raise ValueError("anchor must be an object")
        px = _num(a.get("pixel"), "anchor.pixel")
        val = _num(a.get("value"), "anchor.value")
        seen[px] = val
    for px in sorted(seen):
        val = seen[px]
        if scale == "log":
            if val <= 0:
                raise ValueError("log axis requires positive values, got %r" % val)
            pts.append((px, math.log10(val)))
        else:
            pts.append((px, val))
    if len(pts) < 2:
        raise ValueError("need >=2 distinct anchor pixel positions")
    xs = [p for p, _ in pts]
    ys = [v for _, v in pts]
    a, b, resid = fit_linear(xs, ys)

    def to_value(px):
        px = _num(px, "point pixel")
        raw = a + b * px
        return 10.0 ** raw if scale == "log" else raw

    return {
        "scale": scale,
        "unit": axis.get("unit"),
        "intercept": a,
        "slope": b,
        "n_anchors": len(pts),
        "max_resid": max(abs(r) for r in resid),
        "to_value": to_value,
    }


def cmd_convert(data):
    x_axis = data.get("x_axis")
    if not isinstance(x_axis, dict):
        raise ValueError("missing x_axis object")
    xcal = calibrate_axis(x_axis)

    # 单轴或双轴：left 为缺省；right 为副轴（双轴图按系列归属选择）。
    y_raw = data.get("y_axes")
    if y_raw is None:
        y_raw = data.get("y_axis")
    if isinstance(y_raw, dict) and ("anchors" in y_raw):
        y_axes = {"left": y_raw}
    elif isinstance(y_raw, dict):
        y_axes = y_raw
    else:
        raise ValueError("missing y_axis or y_axes object")
    ycal = {name: calibrate_axis(ax) for name, ax in y_axes.items()}
    if "left" not in ycal:
        first = next(iter(ycal))
        ycal["left"] = ycal[first]

    points = data.get("points")
    if not isinstance(points, list):
        raise ValueError("points must be a list")

    out = []
    for i, p in enumerate(points):
        if not isinstance(p, dict):
            raise ValueError("points[%d] must be an object" % i)
        px = _num(p.get("pixel_x", p.get("x")), "point.pixel_x")
        py = _num(p.get("pixel_y", p.get("y")), "point.pixel_y")
        axis_name = p.get("y_axis", "left")
        if axis_name not in ycal:
            raise ValueError("points[%d].y_axis %r not in %s" % (i, axis_name, sorted(ycal)))
        yc = ycal[axis_name]
        out.append({
            "index": i,
            "label": p.get("label"),
            "data_x": round(xcal["to_value"](px), 6),
            "data_y": round(yc["to_value"](py), 6),
            "x_unit": xcal["unit"],
            "y_unit": yc["unit"],
            "y_axis": axis_name,
        })

    return {
        "x_axis": {
            "scale": xcal["scale"],
            "unit": xcal["unit"],
            "n_anchors": xcal["n_anchors"],
            "max_resid": round(xcal["max_resid"], 6),
        },
        "y_axes": {
            name: {
                "scale": c["scale"],
                "unit": c["unit"],
                "n_anchors": c["n_anchors"],
                "max_resid": round(c["max_resid"], 6),
            }
            for name, c in ycal.items()
        },
        "points": out,
    }


def _cv(vals):
    """变异系数：标准差/均值；用于衡量"相邻刻度间距是否恒定"。"""
    if len(vals) < 2:
        return float("inf")
    mean = sum(vals) / len(vals)
    if mean == 0:
        return float("inf") if any(v != 0 for v in vals) else 0.0
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    return math.sqrt(var) / abs(mean)


def cmd_detect_axis(data):
    values = data.get("values")
    if not isinstance(values, list) or len(values) < 2:
        raise ValueError("values must be a list of >=2 numbers")
    values = [_num(v, "values[]") for v in values]
    pixels = data.get("pixels")
    pixels = [_num(v, "pixels[]") for v in pixels] if isinstance(pixels, list) and len(pixels) == len(values) else None

    # 若给了像素位置：直接比较"值~像素"线性拟合与"log10值~像素"线性拟合的残差。
    if pixels is not None:
        lin = fit_linear(pixels, values)[2]
        lin_resid = max(abs(r) for r in lin)
        can_log = all(v > 0 for v in values)
        if can_log:
            log_resid = max(abs(r) for r in fit_linear(pixels, [math.log10(v) for v in values])[2])
        else:
            log_resid = float("inf")
        # 残差以数值量纲差异大，改用相对优势比表示置信度，并给出双评分。
        total = lin_resid + log_resid
        if total == 0:
            conf = 1.0
            scale = "linear"
        else:
            conf = round(1.0 - min(lin_resid, log_resid) / total, 4)
            scale = "linear" if lin_resid <= log_resid else "log"
        return {
            "scale": scale,
            "confidence": conf,
            "linear_resid": round(lin_resid, 6),
            "log_resid": round(log_resid, 6),
            "basis": "pixel_fit",
            "note": "compare linear vs log10 fit against pixel positions",
        }

    # 无像素：用"值间距恒定(线性) vs 比值恒定(对数)"启发式。
    diffs = [values[i + 1] - values[i] for i in range(len(values) - 1)]
    lin_cv = _cv([abs(d) for d in diffs])
    can_log = all(v > 0 for v in values)
    log_cv = _cv([math.log10(values[i + 1] / values[i]) for i in range(len(values) - 1)]) if can_log else float("inf")
    if lin_cv <= log_cv:
        scale, conf = "linear", round(1.0 - lin_cv / (lin_cv + log_cv), 4) if (lin_cv + log_cv) > 0 else 1.0
    else:
        scale, conf = "log", round(1.0 - log_cv / (lin_cv + log_cv), 4)
    return {
        "scale": scale,
        "confidence": conf,
        "linear_cv": round(lin_cv, 6),
        "log_cv": round(log_cv, 6),
        "basis": "value_spacing",
        "note": "heuristic on tick value spacing; low confidence is honest about ambiguity",
    }


def load_input(args):
    if args.input:
        with open(args.input, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    return json.load(sys.stdin)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="axis_calibration.py",
        description="像素<->数据坐标标定与坐标轴类型判别（仅标准库）",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fn in (("convert", cmd_convert), ("detect-axis", cmd_detect_axis)):
        p = sub.add_parser(name)
        p.add_argument("--input", default=None)
        p.add_argument("--output", default=None)
        p.set_defaults(func=fn)
    args = parser.parse_args(argv)
    try:
        data = load_input(args)
        out = args.func(data)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    text = json.dumps({"ok": True, "result": out}, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
