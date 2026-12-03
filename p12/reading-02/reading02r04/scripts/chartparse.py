#!/usr/bin/env python3
"""sci-chart-reading chart-parsing helpers (standard library only).

Provides deterministic pixel<->data calibration (linear / log10 / log2),
series digitization, unit/prefix parsing, tick-label parsing, table
block->grid structuring and subplot clustering. All functions are pure and
importable; the CLI exposes `parse`, `calibrate`, `digitize`, `table` and
`subplots` subcommands so the agent can call them without writing code.

Usage examples (see also --help):
    python3 -B scripts/chartparse.py parse "12.5 mV"
    python3 -B scripts/chartparse.py calibrate \
        --anchors '[[10,0],[110,1]]' --scale linear --samples 5
    python3 -B scripts/chartparse.py digitize \
        --points '[[20,30],[80,70]]' \
        --x-anchors '[[10,0],[110,1]]' --y-anchors '[[5,0],[95,1]]' \
        --scales 'linear,linear'
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys

# --- unit prefix table -----------------------------------------------------

PREFIXES = [
    ("Y", 1e24), ("Z", 1e21), ("E", 1e18), ("P", 1e15), ("T", 1e12),
    ("G", 1e9), ("M", 1e6), ("k", 1e3), ("h", 1e2), ("da", 1e1),
    ("d", 1e-1), ("c", 1e-2), ("m", 1e-3),
    ("u", 1e-6), ("\u00b5", 1e-6), ("\u03bc", 1e-6),
    ("n", 1e-9), ("p", 1e-12), ("f", 1e-15), ("a", 1e-18),
]

NUMBER_RE = re.compile(
    r"^\s*([+-]?(?:\d[\d,]*(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*?)\s*$"
)

# Base/derived units that must never be split into prefix + unit. Only an
# *exact* match suppresses prefix parsing, so "mM"/"nm"/"mmol" still split.
KNOWN_UNITS = {
    "mol", "m", "s", "g", "V", "A", "K", "Hz", "Pa", "J", "W", "N", "C", "F",
    "Ohm", "Ω", "L", "l", "M", "min", "h", "day", "yr", "a.u.", "au", "%",
    "dB", "bp", "Da", "ppm", "ppb", "rpm", "rad", "deg", "°", "°C",
}


def parse_number(text: str) -> dict:
    """Parse a tick/axis label into {value, unit, prefix, factor}.

    Returns value as float, `factor` as the resolved prefix multiplier
    (1.0 when no prefix), and `unit` as the residual unit string.
    Raises ValueError when no leading numeric token is present.
    """
    if not isinstance(text, str):
        raise ValueError("non-string input")
    m = NUMBER_RE.match(text)
    if not m:
        raise ValueError(f"no numeric token in {text!r}")
    raw = m.group(1).replace(",", "")
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"bad number {raw!r}") from exc
    residual = m.group(2).strip()
    prefix = ""
    factor = 1.0
    if residual and residual not in KNOWN_UNITS:
        best_sym = ""
        best_fac = 1.0
        for sym, fac in PREFIXES:
            if residual.startswith(sym) and len(sym) > len(best_sym):
                best_sym = sym
                best_fac = fac
        # A prefix requires a following unit character: "m" is meter, "mm" is
        # milli-meter, "mM" is milli-molar. Avoids stripping a bare base unit.
        if best_sym and len(residual) > len(best_sym):
            prefix = best_sym
            factor = best_fac
            residual = residual[len(best_sym):]
    return {
        "value": value,
        "unit": residual.strip(),
        "prefix": prefix,
        "factor": factor,
    }


# --- axis scale detection & calibration ------------------------------------

def detect_scale(values: list[float]) -> str:
    """Heuristic: constant step -> linear; constant ratio -> log10."""
    vals = sorted(v for v in values if v > 0)
    if len(vals) >= 3:
        diffs = [vals[i + 1] - vals[i] for i in range(len(vals) - 1)]
        ratios = [vals[i + 1] / vals[i] for i in range(len(vals) - 1)]
        diff_std = _std(diffs)
        diff_mean = sum(diffs) / len(diffs) if diffs else 0.0
        ratio_std = _std(ratios)
        if diff_mean > 0 and diff_std <= max(1e-9, 0.05 * diff_mean) and ratio_std > 0.05:
            return "linear"
        if ratio_std <= 0.05 and diff_std > 1e-9:
            return "log10"
    if len(vals) == 2:
        v0, v1 = vals
        return "log10" if (v1 / v0) > 3 else "linear"
    return "unknown"


def _std(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    mean = sum(xs) / len(xs)
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return math.sqrt(var)


def _linreg(xs: list[float], ys: list[float]):
    """Return (slope, intercept) of least-squares y = a*x + b."""
    n = len(xs)
    if n == 0:
        raise ValueError("empty regression input")
    if n == 1:
        return 0.0, ys[0]
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0:
        raise ValueError("degenerate x values (zero variance)")
    slope = sxy / sxx
    intercept = my - slope * mx
    return slope, intercept


def calibrate(anchors, scale: str = "linear") -> dict:
    """Fit pixel->value mapping from [(pixel, value), ...] anchors.

    Returns a calibration object:
      {scale, n_anchors, slope, intercept, transform, pixel_to_value, value_to_pixel}
    where transform is 'identity' (linear) or 'log10'/'log2' applied to value
    before the linear fit. At least one anchor is required.
    """
    anchors = [(float(px), float(v)) for px, v in anchors]
    if not anchors:
        raise ValueError("need at least one anchor")
    scale = (scale or "linear").lower()
    if scale in ("log10", "log"):
        transform = "log10"
    elif scale == "log2":
        transform = "log2"
    else:
        transform = "identity"
        scale = "linear"

    xs = [px for px, _ in anchors]
    ys = []
    for _px, v in anchors:
        if transform == "log10":
            if v <= 0:
                raise ValueError("log10 scale requires positive tick values")
            ys.append(math.log10(v))
        elif transform == "log2":
            if v <= 0:
                raise ValueError("log2 scale requires positive tick values")
            ys.append(math.log2(v))
        else:
            ys.append(v)

    slope, intercept = _linreg(xs, ys)

    def to_value(px: float) -> float:
        t = slope * float(px) + intercept
        if transform == "log10":
            return 10.0 ** t
        if transform == "log2":
            return 2.0 ** t
        return t

    def to_pixel(v: float) -> float:
        if transform == "log10":
            if v <= 0:
                raise ValueError("log10 scale requires positive value")
            t = math.log10(v)
        elif transform == "log2":
            if v <= 0:
                raise ValueError("log2 scale requires positive value")
            t = math.log2(v)
        else:
            t = v
        return (t - intercept) / slope

    return {
        "scale": scale,
        "transform": transform,
        "n_anchors": len(anchors),
        "anchors": anchors,
        "slope": slope,
        "intercept": intercept,
        "pixel_to_value": to_value,
        "value_to_pixel": to_pixel,
    }


def digitize(points, x_cal: dict, y_cal: dict, precision: int = 4) -> list[dict]:
    """Convert pixel points to data points using two calibrations."""
    out = []
    for px, py in points:
        x = round(x_cal["pixel_to_value"](float(px)), precision)
        y = round(y_cal["pixel_to_value"](float(py)), precision)
        out.append({"x": x, "y": y})
    return out


def tick_precision(cal: dict) -> int:
    """Suggest decimal places from the smallest positive anchor step (linear)."""
    if cal.get("scale") != "linear":
        return 3
    vals = sorted(v for _px, v in cal["anchors"] if v != 0)
    if len(vals) < 2:
        return 3
    step = min(abs(vals[i + 1] - vals[i]) for i in range(len(vals) - 1))
    if step == 0:
        return 3
    return max(0, min(8, int(math.ceil(-math.log10(step)))))


# --- tick-label parsing ----------------------------------------------------

def parse_ticks(items) -> list[dict]:
    """items = [[pixel, "label"], ...] -> [{pixel, value, label, unit, prefix, factor}]."""
    out = []
    for item in items:
        px, label = item
        parsed = parse_number(label)
        out.append({"pixel": float(px), "label": label, **parsed})
    return out


# --- table structuring -----------------------------------------------------

def blocks_to_grid(blocks, page: str | None = None, y_tol: float = 4.0,
                   x_tol: float = 6.0) -> dict:
    """Cluster text blocks (with page/x0/top/x1/bottom/text) into a row/col grid.

    Returns {page, rows: [[cell_text,...], ...], bbox_row_count, bbox_col_count}.
    Cells are ordered top->bottom, left->right. x0/top are top-left origins.
    """
    blks = []
    for b in blocks:
        if page is not None and str(b.get("page")) != str(page):
            continue
        text = (b.get("text") or "").strip()
        if not text:
            continue
        blks.append({
            "x0": float(b.get("x0", 0)),
            "top": float(b.get("top", 0)),
            "x1": float(b.get("x1", 0)),
            "bottom": float(b.get("bottom", 0)),
            "text": text,
        })
    if not blks:
        return {"page": page, "rows": [], "row_count": 0, "col_count": 0}

    # rows by top position
    blks.sort(key=lambda b: b["top"])
    rows = []
    cur = [blks[0]]
    cur_top = blks[0]["top"]
    for b in blks[1:]:
        if abs(b["top"] - cur_top) <= y_tol:
            cur.append(b)
        else:
            rows.append(cur)
            cur = [b]
            cur_top = b["top"]
    rows.append(cur)

    grid = []
    for row in rows:
        row.sort(key=lambda b: b["x0"])
        cells = []
        cur_cell = None
        for b in row:
            if cur_cell is None or (b["x0"] - cur_cell["x1"]) > x_tol:
                cur_cell = {"x0": b["x0"], "x1": b["x1"], "text": b["text"]}
                cells.append(cur_cell)
            else:
                cur_cell["text"] += " " + b["text"]
                cur_cell["x1"] = max(cur_cell["x1"], b["x1"])
        grid.append([c["text"] for c in cells])

    col_count = max((len(r) for r in grid), default=0)
    return {
        "page": page,
        "rows": grid,
        "row_count": len(grid),
        "col_count": col_count,
    }


def structure_table(blocks, page: str | None = None, y_tol: float = 4.0,
                    x_tol: float = 6.0) -> dict:
    """Convenience wrapper around blocks_to_grid returning a structured table."""
    grid = blocks_to_grid(blocks, page=page, y_tol=y_tol, x_tol=x_tol)
    rows = grid["rows"]
    header = rows[0] if rows else []
    body = rows[1:] if len(rows) > 1 else []
    return {
        "table_id": None,
        "page": page,
        "header": header,
        "rows": [{"cells": r} for r in body],
        "row_count": len(body),
        "col_count": grid["col_count"],
    }


# --- subplot clustering ----------------------------------------------------

def cluster_subplots(bboxes, page: str | None = None, gap: float = 12.0) -> list[dict]:
    """Group panel bboxes into subplot clusters by spatial adjacency.

    bboxes = [{page, x0, top, x1, bottom}, ...]. Returns list of clusters,
    each {page, panels: [...], panel_count}.
    """
    items = []
    for b in bboxes:
        if page is not None and str(b.get("page")) != str(page):
            continue
        items.append({
            "x0": float(b.get("x0", 0)), "top": float(b.get("top", 0)),
            "x1": float(b.get("x1", 0)), "bottom": float(b.get("bottom", 0)),
            "cx": (float(b.get("x0", 0)) + float(b.get("x1", 0))) / 2.0,
            "cy": (float(b.get("top", 0)) + float(b.get("bottom", 0))) / 2.0,
        })
    clusters = []
    for it in items:
        placed = False
        for cl in clusters:
            for p in cl["panels"]:
                dx = abs(it["cx"] - p["cx"])
                dy = abs(it["cy"] - p["cy"])
                w = max(it["x1"] - it["x0"], p["x1"] - p["x0"])
                h = max(it["bottom"] - it["top"], p["bottom"] - p["top"])
                if dx <= w + gap and dy <= h + gap:
                    cl["panels"].append(it)
                    placed = True
                    break
            if placed:
                break
        if not placed:
            clusters.append({"page": page, "panels": [it], "panel_count": 1})
    for cl in clusters:
        cl["panel_count"] = len(cl["panels"])
    return clusters


# --- CLI -------------------------------------------------------------------

def _load_json_arg(value: str):
    return json.loads(value)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _cli_parse(args) -> int:
    try:
        _print(parse_number(args.text))
        return 0
    except ValueError as exc:
        print("parse: FAIL - " + str(exc), file=sys.stderr)
        return 1


def _cli_calibrate(args) -> int:
    try:
        anchors = _load_json_arg(args.anchors)
        cal = calibrate(anchors, args.scale)
        samples = int(args.samples)
        lo = min(px for px, _ in anchors)
        hi = max(px for px, _ in anchors)
        span = hi - lo if hi > lo else 1.0
        grid = [lo + span * i / max(1, samples - 1) for i in range(samples)]
        out = {
            "scale": cal["scale"],
            "transform": cal["transform"],
            "n_anchors": cal["n_anchors"],
            "slope": cal["slope"],
            "intercept": cal["intercept"],
            "tick_precision": tick_precision(cal),
            "samples": [{"pixel": round(px, 4), "value": round(cal["pixel_to_value"](px), 6)}
                        for px in grid],
        }
        _print(out)
        return 0
    except (ValueError, json.JSONDecodeError) as exc:
        print("calibrate: FAIL - " + str(exc), file=sys.stderr)
        return 1


def _cli_digitize(args) -> int:
    try:
        points = _load_json_arg(args.points)
        x_anchors = _load_json_arg(args.x_anchors)
        y_anchors = _load_json_arg(args.y_anchors)
        scales = (args.scales or "linear,linear").split(",")
        x_scale = scales[0].strip() or "linear"
        y_scale = scales[1].strip() if len(scales) > 1 else "linear"
        x_cal = calibrate(x_anchors, x_scale)
        y_cal = calibrate(y_anchors, y_scale)
        prec = max(tick_precision(x_cal), tick_precision(y_cal))
        _print(digitize(points, x_cal, y_cal, precision=prec))
        return 0
    except (ValueError, json.JSONDecodeError) as exc:
        print("digitize: FAIL - " + str(exc), file=sys.stderr)
        return 1


def _cli_table(args) -> int:
    try:
        blocks = _load_json_arg(args.blocks)
        page = args.page
        out = structure_table(blocks, page=page, y_tol=float(args.y_tol), x_tol=float(args.x_tol))
        _print(out)
        return 0
    except (ValueError, json.JSONDecodeError) as exc:
        print("table: FAIL - " + str(exc), file=sys.stderr)
        return 1


def _cli_subplots(args) -> int:
    try:
        bboxes = _load_json_arg(args.bboxes)
        _print(cluster_subplots(bboxes, page=args.page, gap=float(args.gap)))
        return 0
    except (ValueError, json.JSONDecodeError) as exc:
        print("subplots: FAIL - " + str(exc), file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="chartparse.py",
        description="sci-chart-reading chart-parsing helpers (stdlib only).",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("parse", help="parse a numeric+unit label")
    sp.add_argument("text", help="e.g. '12.5 mV'")
    sp.set_defaults(fn=_cli_parse)

    cp = sub.add_parser("calibrate", help="fit pixel->value axis calibration")
    cp.add_argument("--anchors", required=True, help="JSON [[pixel,value],...]")
    cp.add_argument("--scale", default="linear", help="linear|log10|log2")
    cp.add_argument("--samples", default=5, help="number of sample conversions")
    cp.set_defaults(fn=_cli_calibrate)

    dp = sub.add_parser("digitize", help="convert pixel points to data points")
    dp.add_argument("--points", required=True, help="JSON [[px,py],...]")
    dp.add_argument("--x-anchors", required=True, help="JSON [[pixel,value],...]")
    dp.add_argument("--y-anchors", required=True, help="JSON [[pixel,value],...]")
    dp.add_argument("--scales", default="linear,linear", help="'xscale,yscale'")
    dp.set_defaults(fn=_cli_digitize)

    tp = sub.add_parser("table", help="structure text blocks into row/col grid")
    tp.add_argument("--blocks", required=True, help="JSON [{page,x0,top,x1,bottom,text},...]")
    tp.add_argument("--page", default=None, help="filter blocks by page")
    tp.add_argument("--y-tol", default=4.0, help="row-clustering tolerance in px")
    tp.add_argument("--x-tol", default=6.0, help="cell-merge tolerance in px")
    tp.set_defaults(fn=_cli_table)

    sp2 = sub.add_parser("subplots", help="cluster panel bboxes into subplot groups")
    sp2.add_argument("--bboxes", required=True, help="JSON [{page,x0,top,x1,bottom},...]")
    sp2.add_argument("--page", default=None, help="filter by page")
    sp2.add_argument("--gap", default=12.0, help="adjacency gap in px")
    sp2.set_defaults(fn=_cli_subplots)

    return p


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
