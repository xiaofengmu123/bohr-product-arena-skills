#!/usr/bin/env python3
"""calibrate.py -- 像素坐标到数据坐标的标定与转换（线性/对数轴）。

纯标准库、确定性。输入：轴刻度像素锚点与刻度数值；输出：标定参数
(slope/intercept)、拟合残差，以及数据点像素坐标映射出的数值坐标。
用于把"图上读到的像素位置"转成带校验、可复现的数据值。

输入 JSON 结构：
{
  "x_axis": {"scale": "linear", "ticks": [{"value": 0, "pixel": 100}, {"value": 10, "pixel": 500}]},
  "y_axis": {"scale": "log",    "ticks": [{"value": 0.1, "pixel": 600}, {"value": 10, "pixel": 200}]},
  "points": [{"id": "p1", "px": 250, "py": 400}]
}

用法：
    python3 -B scripts/calibrate.py --file calib.json --csv points.csv
    echo '<json>' | python3 -B scripts/calibrate.py --json '<json>'
"""
import argparse
import json
import math
import sys


def fit_axis(axis, name):
    scale = axis.get("scale", "linear")
    if scale not in ("linear", "log"):
        raise ValueError("%s: scale must be 'linear' or 'log', got %r" % (name, scale))
    ticks = axis.get("ticks") or []
    if len(ticks) < 2:
        raise ValueError("%s: need >=2 ticks, got %d" % (name, len(ticks)))
    px, targets = [], []
    for t in ticks:
        try:
            p = float(t["pixel"])
            v = float(t["value"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("%s: tick needs numeric value+pixel: %r" % (name, t)) from exc
        if scale == "log" and v <= 0:
            raise ValueError("%s: log value must be >0, got %r" % (name, v))
        px.append(p)
        targets.append(math.log10(v) if scale == "log" else v)
    n = len(px)
    sx = sum(px)
    sy = sum(targets)
    sxx = sum(p * p for p in px)
    sxy = sum(p * v for p, v in zip(px, targets))
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-12:
        raise ValueError("%s: degenerate tick pixels (all equal)" % name)
    slope = (n * sxy - sx * sy) / denom
    intercept = (sy - slope * sx) / n

    residuals = []
    max_rel = 0.0
    for t in ticks:
        p = float(t["pixel"])
        v = float(t["value"])
        target = math.log10(v) if scale == "log" else v
        pred_target = slope * p + intercept
        pred_v = 10 ** pred_target if scale == "log" else pred_target
        rel = None
        if v != 0:
            rel = (pred_v - v) / abs(v)
            max_rel = max(max_rel, abs(rel))
        residuals.append({
            "value": v,
            "pixel": p,
            "predicted": round(pred_v, 10),
            "rel_err": None if rel is None else round(rel, 8),
        })
    return {
        "scale": scale,
        "n_ticks": n,
        "slope": round(slope, 12),
        "intercept": round(intercept, 12),
        "max_abs_rel_err": round(max_rel, 8),
        "residuals": residuals,
    }


def map_points(fits, points):
    out = []
    for pt in points:
        px = pt.get("px")
        py = pt.get("py")
        xv = yv = None
        if px is not None and "x" in fits:
            xv = to_value(fits["x"], float(px))
        if py is not None and "y" in fits:
            yv = to_value(fits["y"], float(py))
        out.append({
            "id": pt.get("id"),
            "px": px,
            "py": py,
            "x": None if xv is None else round(xv, 8),
            "y": None if yv is None else round(yv, 8),
        })
    return out


def to_value(fit, pixel):
    target = fit["slope"] * float(pixel) + fit["intercept"]
    return 10 ** target if fit["scale"] == "log" else target


def load_input(args):
    if args.json is not None:
        return json.loads(args.json)
    if args.file is not None:
        with open(args.file, "rb") as fh:
            return json.loads(fh.read().decode("utf-8-sig"))
    return json.loads(sys.stdin.read())


def write_csv(points, path):
    header = "id,px,py,x,y"
    rows = [header]
    for p in points:
        rows.append(",".join(
            "" if p[k] is None else str(p[k]) for k in ("id", "px", "py", "x", "y")
        ))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("\n".join(rows) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="像素坐标到数据坐标标定")
    ap.add_argument("--file", help="输入 JSON 文件路径")
    ap.add_argument("--json", help="内联 JSON 字符串")
    ap.add_argument("--csv", help="数据点 CSV 输出路径（可选）")
    ap.add_argument("--output", help="结果 JSON 输出路径（默认 stdout）")
    args = ap.parse_args(argv)

    data = load_input(args)
    if not isinstance(data, dict):
        raise ValueError("input must be a JSON object")

    fits = {}
    for axis_name in ("x", "y"):
        key = axis_name + "_axis"
        if key in data:
            fits[axis_name] = fit_axis(data[key], key)

    points = map_points(fits, data.get("points") or [])
    result = {
        "axes": {
            "x": fits.get("x"),
            "y": fits.get("y"),
        },
        "points": points,
        "n_points": len(points),
    }

    if args.csv:
        write_csv(points, args.csv)

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
