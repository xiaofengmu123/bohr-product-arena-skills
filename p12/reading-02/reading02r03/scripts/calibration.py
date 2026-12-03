#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calibration.py -- pixel-to-data coordinate calibration for scientific charts.

Deterministic, pure Python standard library. Input: a JSON spec with axis ticks
(value + pixel position along the axis) and curve/scatter pixel points. Output:
calibration coefficients, residuals, and data points converted to data
coordinates (JSON report + optional CSV).

Pixel convention
----------------
- x-axis: pixel increases left -> right.
- y-axis: pixel increases top -> bottom (image origin is top-left), so a normal
  upward-running y-axis gets a NEGATIVE slope under value = slope*pixel + intercept.
- Axis type: "linear" fits value = slope*pixel + intercept;
             "log"    fits log10(value) = slope*pixel + intercept (value > 0).

The fit is ordinary least squares (no numpy). A mapping is marked invalid when
there are fewer than two ticks, a non-positive value appears on a log axis, or
the fit residual exceeds --threshold (default 5% max relative error). Invalid
mappings still carry coefficients but must not be used to report final numbers.

CLI
---
python3 -B scripts/calibration.py --spec /app/work/calib.json \
    --out /app/work/calib_report.json [--csv /app/output/series.csv]

Exit code 0 on success (even when a mapping is flagged invalid, the report is
still written and the diagnostic is carried in the report, not by crashing).
"""
import argparse
import csv
import json
import math
import os
import sys
from pathlib import Path

DEFAULT_THRESHOLD = 0.05


def _read_text(path):
    data = Path(path).read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path):
    """Tolerant JSON read; returns (obj_or_None, error_or_None)."""
    try:
        return json.loads(_read_text(path)), None
    except Exception as exc:  # noqa: BLE001 - report any parse failure
        return None, "%s: %s" % (path, exc)


def dump_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(dump_json(obj), encoding="utf-8")
    os.replace(str(tmp), str(p))


def _mean(xs):
    return sum(xs) / len(xs)


def fit_line(xs, ys):
    """Least-squares fit ys = slope*xs + intercept. Returns dict or None."""
    n = len(xs)
    if n < 2:
        return None
    mx = _mean(xs)
    my = _mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0.0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    pred = [slope * x + intercept for x in xs]
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, pred))
    ss_tot = sum((y - my) ** 2 for y in ys)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0.0 else 1.0
    rel_errs = [abs(p - y) / abs(y) for y, p in zip(ys, pred) if y != 0.0]
    max_rel_err = max(rel_errs) if rel_errs else 0.0
    return {"slope": slope, "intercept": intercept, "r2": r2,
            "max_rel_err": max_rel_err, "n": n}


def build_axis(ticks, axis_type, threshold=DEFAULT_THRESHOLD):
    """Fit one axis mapping value = f(pixel)."""
    base = {"type": axis_type, "n_ticks": len(ticks), "threshold": threshold}
    if len(ticks) < 2:
        base.update({"valid": False, "error": "fewer than 2 ticks"})
        return base
    values, pixels = [], []
    for t in ticks:
        try:
            v = float(t["value"])
            p = float(t["pixel"])
        except (KeyError, TypeError, ValueError) as exc:
            base.update({"valid": False, "error": "bad tick: %r" % (t,)})
            return base
        if axis_type == "log":
            if v <= 0:
                base.update({"valid": False,
                             "error": "non-positive value on log axis: %r" % v})
                return base
            values.append(math.log10(v))
        else:
            values.append(v)
        pixels.append(p)
    fit = fit_line(pixels, values)
    if fit is None:
        base.update({"valid": False, "error": "degenerate tick spacing"})
        return base
    valid = fit["r2"] >= 0.999 and fit["max_rel_err"] <= threshold
    base.update(fit)
    base["valid"] = valid
    if not valid:
        base["error"] = ("calibration outside tolerance: r2=%.6f "
                         "max_rel_err=%.6f" % (fit["r2"], fit["max_rel_err"]))
    return base


def apply_axis(axis, pixel):
    p = float(pixel)
    if axis.get("type") == "log":
        return 10.0 ** (axis["slope"] * p + axis["intercept"])
    return axis["slope"] * p + axis["intercept"]


def calibrate(spec):
    """Calibrate a full spec and convert series pixel points to data points."""
    report = {"axes": {}, "series": [], "warnings": []}
    axes = spec.get("axes", {}) if isinstance(spec, dict) else {}
    if not isinstance(axes, dict):
        report["warnings"].append("spec.axes missing or not an object")
        return report
    for name in ("x", "y", "y2"):
        if name in axes and axes[name] is not None:
            a = axes[name]
            axis_type = a.get("type", "linear") if isinstance(a, dict) else "linear"
            ticks = a.get("ticks", []) if isinstance(a, dict) else []
            report["axes"][name] = build_axis(ticks, axis_type)
    for s in spec.get("series", []) or []:
        sid = s.get("id", "series")
        pts_px = s.get("points_px", []) or []
        pts_data = []
        for pt in pts_px:
            try:
                px, py = float(pt[0]), float(pt[1])
            except (IndexError, TypeError, ValueError):
                pts_data.append([None, None])
                continue
            x = None
            y = None
            if "x" in report["axes"] and report["axes"]["x"].get("valid"):
                x = round(apply_axis(report["axes"]["x"], px), 6)
            if "y" in report["axes"] and report["axes"]["y"].get("valid"):
                y = round(apply_axis(report["axes"]["y"], py), 6)
            pts_data.append([x, y])
        report["series"].append({"id": sid, "n_points": len(pts_px),
                                 "points_px": pts_px, "points_data": pts_data})
    return report


def write_csv(path, report):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(str(p), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["series_id", "point_index", "x_pixel", "y_pixel", "x_data", "y_data"])
        for s in report["series"]:
            for i, (pt, dt) in enumerate(zip(s["points_px"], s["points_data"])):
                w.writerow([s["id"], i, pt[0], pt[1], dt[0], dt[1]])


def main(argv):
    ap = argparse.ArgumentParser(prog="calibration.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True, help="input JSON spec path")
    ap.add_argument("--out", required=True, help="output JSON report path")
    ap.add_argument("--csv", default=None, help="optional output CSV path")
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                    help="max relative error tolerance (default 0.05)")
    args = ap.parse_args(argv)

    spec, err = load_json(args.spec)
    if err:
        print("ERROR: cannot read spec:", err, file=sys.stderr)
        return 1
    report = calibrate(spec)
    write_json(args.out, report)
    if args.csv:
        write_csv(args.csv, report)
    for name, axis in sorted(report["axes"].items()):
        tag = "OK  " if axis.get("valid") else "FLAG"
        print("%s axis=%s type=%s n=%d" % (tag, name, axis.get("type"),
                                           axis.get("n_ticks", 0)))
        if not axis.get("valid"):
            print("     ", axis.get("error", "invalid"))
    print("series:", ", ".join("%s(n=%d)" % (s["id"], s["n_points"])
                               for s in report["series"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
