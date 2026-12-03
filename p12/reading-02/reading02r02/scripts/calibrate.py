#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calibrate.py — pixel-to-data calibration for scientific figures.

Pure standard library (math only), deterministic least-squares fitting.

Supported scale modes:
  linear   : value = a*px + b              (negative slope handles inverted axes)
  log10    : value = 10**(a*px + b)
  ln       : value = exp(a*px + b)
  auto     : log10 if positive ticks span >=100x, else linear (heuristic, flagged)
  scalebar : real = px * (real_length / pixel_length)   (microscopy / maps)

Input is a JSON spec. Ticks are [pixel, value] pairs read from on-image tick
labels; points are pixels to convert; error bars are pixel spans to convert to
data units. Uncertainty comes from the tick-fit residual, never invented.

Usage:
    python3 -B scripts/calibrate.py --spec /app/work/x_axis_spec.json --out /app/work/x_axis_calib.json
    python3 -B scripts/calibrate.py --help
"""

import argparse
import json
import math
import sys


def _fit(pxs, ys):
    """Least-squares y = a*x + b. Returns (a, b, rms) or (None, None, None)."""
    n = len(pxs)
    if n < 2:
        return None, None, None
    sx = sum(pxs)
    sy = sum(ys)
    sxx = sum(p * p for p in pxs)
    sxy = sum(p * y for p, y in zip(pxs, ys))
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-12:
        return None, None, None
    a = (n * sxy - sx * sy) / denom
    b = (sy - a * sx) / n
    resid = [y - (a * p + b) for p, y in zip(pxs, ys)]
    rms = math.sqrt(sum(r * r for r in resid) / n)
    return a, b, rms


def _choose_scale(mode, vals, out):
    if mode != "auto":
        return mode, out
    pos = [float(v) for v in vals if float(v) > 0]
    if len(pos) >= 2 and max(pos) / min(pos) >= 100.0:
        out["scale_inferred"] = True
        return "log10", out
    out["scale_inferred"] = True
    return "linear", out


def _linear_calib(pxs, vals, points, errors):
    out = {"scale": "linear"}
    a, b, rms = _fit(pxs, [float(v) for v in vals])
    if a is None:
        out["ok"] = False
        out["error"] = "degenerate_ticks"
        return out
    out["a"] = a
    out["b"] = b
    out["mapping"] = "value = %.8g*px + %.8g" % (a, b)
    out["tick_residual_rms"] = rms
    out["ticks_used"] = len(pxs)

    def f(p):
        return a * p + b

    out["points"] = [
        {"px": p, "value": f(p), "uncertainty": abs(a) * rms if rms is not None else None}
        for p in points
    ]
    out["error_bars"] = []
    for e in errors:
        if isinstance(e, (int, float)):
            span = float(abs(e))
            lo, hi = 0.0, float(e)
        else:
            lo, hi = float(e[0]), float(e[1])
            span = abs(hi - lo)
        out["error_bars"].append({"px": [lo, hi], "span_px": span, "span_value": abs(f(hi) - f(lo))})
    out["ok"] = True
    return out


def _log_calib(pxs, vals, points, errors, base):
    label = "ln" if base == math.e else "log10"
    out = {"scale": label}
    if any(float(v) <= 0 for v in vals):
        out["ok"] = False
        out["error"] = "log_scale_needs_positive_ticks"
        return out
    y = [math.log(float(v), base) for v in vals]
    a, b, rms = _fit(pxs, y)
    if a is None:
        out["ok"] = False
        out["error"] = "degenerate_ticks"
        return out
    out["a"] = a
    out["b"] = b
    out["base"] = base
    out["mapping"] = "value = %.8g**(%.8g*px + %.8g)" % (base, a, b)
    out["tick_residual_rms"] = rms
    out["ticks_used"] = len(pxs)

    def f(p):
        return base ** (a * p + b)

    pts = []
    for p in points:
        v = f(p)
        u = abs(v * math.log(base) * a * rms) if rms is not None else None
        pts.append({"px": p, "value": v, "uncertainty": u})
    out["points"] = pts
    out["error_bars"] = []
    for e in errors:
        if isinstance(e, (int, float)):
            lo, hi = 0.0, float(e)
        else:
            lo, hi = float(e[0]), float(e[1])
        out["error_bars"].append({"px": [lo, hi], "span_px": abs(hi - lo), "span_value": abs(f(hi) - f(lo))})
    out["ok"] = True
    return out


def _scalebar_calib(spec, points):
    out = {"scale": "scalebar"}
    px_len = spec.get("pixel_length")
    real = spec.get("real_length")
    if not px_len or not real:
        out["ok"] = False
        out["error"] = "scalebar_needs_pixel_length_and_real_length"
        return out
    factor = float(real) / float(px_len)
    unit = spec.get("unit", "")
    out["factor"] = factor
    out["mapping"] = "real(%s) = px * %.8g" % (unit, factor)
    out["points"] = [{"px": p, "value": p * factor, "unit": unit} for p in points]
    out["ok"] = True
    return out


def calibrate(spec):
    """Convert a calibration spec dict into a calibration result dict."""
    mode = str(spec.get("scale", "linear"))
    axis = spec.get("axis", "")
    ticks = spec.get("ticks", [])
    points = spec.get("points", [])
    errors = spec.get("errors", [])
    if not isinstance(ticks, list) or len(ticks) < 2:
        if mode == "scalebar":
            return _scalebar_calib(spec, points)
        return {"axis": axis, "scale": mode, "ok": False, "error": "need_at_least_2_ticks"}

    pxs = [float(t[0]) for t in ticks]
    vals = [t[1] for t in ticks]
    mode, _ = _choose_scale(mode, vals, {})
    if mode == "linear":
        out = _linear_calib(pxs, vals, points, errors)
    elif mode in ("log10", "log"):
        out = _log_calib(pxs, vals, points, errors, 10.0)
    elif mode == "ln":
        out = _log_calib(pxs, vals, points, errors, math.e)
    else:
        out = {"axis": axis, "scale": mode, "ok": False, "error": "unknown_scale"}
    out["axis"] = axis
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pixel-to-data calibration for scientific figures.")
    ap.add_argument("--spec", help="path to JSON spec file (default: read stdin)")
    ap.add_argument("--out", help="path to write result JSON (default: stdout)")
    args = ap.parse_args(argv)
    try:
        if args.spec:
            with open(args.spec, "r", encoding="utf-8-sig") as fh:
                spec = json.load(fh)
        else:
            spec = json.load(sys.stdin)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": "spec_read_failed:" + str(exc)}, ensure_ascii=False))
        return 2
    result = calibrate(spec)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        try:
            os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.write("\n")
        except OSError as exc:
            print(text)
            print("out_write_failed:" + str(exc), file=sys.stderr)
            return 2
    else:
        print(text)
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
