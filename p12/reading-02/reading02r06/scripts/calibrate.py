#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calibrate.py — 像素↔数据坐标标定（线性/对数/双轴）与曲线数字化校验。

坐标约定（像素 y 轴向下，数据 y 轴通常向上）：
  - x 轴坐标 coord = pixel_x（左→右增大）。
  - y 轴坐标 coord = image.height - pixel_y。
  - 线性轴：data = m*coord + c。
  - 对数轴（log10）：data = 10**(m*coord + c)，锚点 data 必须 >0。

输入（JSON，stdin 或 --file）：
{
  "image": {"width": 1200, "height": 900},
  "axes": {
    "x":  {"type": "linear", "unit": "mV",
           "anchors": [{"pixel": 100, "data": 0}, {"pixel": 1100, "data": 10}]},
    "y1": {"type": "linear", "unit": "a.u.",
           "anchors": [{"pixel": 800, "data": 0}, {"pixel": 100, "data": 1}]},
    "y2": {"type": "log", "unit": "count",
           "anchors": [{"pixel": 800, "data": 1}, {"pixel": 100, "data": 1000}]}
  },
  "points": [{"pixel": [420, 512], "label": "p1"}]
}

输出：每个轴的标定参数与残差、每个点的数据坐标与回读像素误差；stderr 打印一行摘要。
仅标准库；确定性（无随机成分，浮点四舍五入到 9 位小数）。
"""

import argparse
import json
import math
import sys

AXIS_NAMES = ("x", "y1", "y2")


def _reconfigure_stdio():
    """尽量把 stdout/stderr 切到 UTF-8，避免非 ASCII 在 GBK 控制台崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def roundf(x):
    if x is None:
        return None
    try:
        return round(float(x), 9)
    except (TypeError, ValueError):
        return None


def _fit_linear(pairs):
    """pairs: [(coord, data), ...] 线性最小二乘拟合 data = m*coord + c。
    返回 (m, c, residual)。residual 为数据域 max/rms。"""
    n = len(pairs)
    if n < 2:
        raise ValueError("至少需要 2 个锚点")
    sx = sy = sxy = sxx = 0.0
    for coord, data in pairs:
        sx += coord
        sy += data
        sxy += coord * data
        sxx += coord * coord
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-15:
        raise ValueError("锚点坐标重合，无法拟合（denominator≈0）")
    m = (n * sxy - sx * sy) / denom
    c = (sy - m * sx) / n
    resid = []
    for coord, data in pairs:
        pred = m * coord + c
        resid.append(pred - data)
    absres = [abs(r) for r in resid]
    rms = math.sqrt(sum(r * r for r in resid) / n)
    return m, c, {"max": roundf(max(absres)), "rms": roundf(rms), "n_anchors": n}


def fit_axis(axis_type, coord_pairs):
    """按轴类型拟合。coord_pairs: [(coord, data), ...]。返回 (params, residual)。"""
    if axis_type == "log":
        for coord, data in coord_pairs:
            if data <= 0:
                raise ValueError("对数轴锚点 data 必须 >0，得到 %r" % data)
        lpairs = [(coord, math.log10(data)) for coord, data in coord_pairs]
        m, c, resid = _fit_linear(lpairs)
        return {"type": "log", "m": m, "c": c}, resid
    if axis_type == "linear":
        m, c, resid = _fit_linear(coord_pairs)
        return {"type": "linear", "m": m, "c": c}, resid
    raise ValueError("未知轴类型 %r（只支持 linear/log）" % axis_type)


def eval_axis(params, coord):
    m, c = params["m"], params["c"]
    if params["type"] == "log":
        return 10.0 ** (m * coord + c)
    return m * coord + c


def invert_axis(params, data):
    """数据 -> 坐标（用于回读像素）。"""
    m, c = params["m"], params["c"]
    if params["type"] == "log":
        if data <= 0:
            return None
        return (math.log10(data) - c) / m
    return (data - c) / m


def coord_for(axis_name, px, py, image):
    """像素 -> 该轴的坐标。x 用 px；y 用 height-py。"""
    if axis_name == "x":
        return float(px)
    return float(image["height"]) - float(py)


def process(req):
    if not isinstance(req, dict):
        raise ValueError("请求必须是 JSON 对象")
    image = req.get("image")
    if not isinstance(image, dict) or "width" not in image or "height" not in image:
        raise ValueError("缺少 image.width/height")
    axes_in = req.get("axes")
    if not isinstance(axes_in, dict) or not axes_in:
        raise ValueError("缺少 axes（至少一个轴）")
    points_in = req.get("points") or []

    axes_out = {}
    warnings = []
    params_by_axis = {}
    for name in AXIS_NAMES:
        if name not in axes_in:
            continue
        spec = axes_in[name]
        if not isinstance(spec, dict):
            raise ValueError("axes.%s 必须是对象" % name)
        axis_type = spec.get("type", "linear")
        anchors = spec.get("anchors")
        if not isinstance(anchors, list) or len(anchors) < 2:
            raise ValueError("axes.%s.anchors 至少 2 个锚点" % name)
        coord_pairs = []
        for a in anchors:
            if name == "x":
                px = a.get("pixel")
                py = 0
            else:
                px = 0
                py = a.get("pixel")
            data = a.get("data")
            if px is None and py is None:
                raise ValueError("axes.%s 锚点缺 pixel" % name)
            if data is None:
                raise ValueError("axes.%s 锚点缺 data" % name)
            coord = coord_for(name, px, py, image)
            coord_pairs.append((float(coord), float(data)))
        params, resid = fit_axis(axis_type, coord_pairs)
        params_by_axis[name] = params
        axes_out[name] = {
            "type": params["type"],
            "unit": spec.get("unit"),
            "coord": "pixel_x" if name == "x" else "height - pixel_y",
            "m": params["m"],
            "c": params["c"],
            "residual": resid,
        }

    points_out = []
    for i, p in enumerate(points_in):
        if not isinstance(p, dict) or "pixel" not in p:
            warnings.append("points[%d] 缺 pixel，跳过" % i)
            continue
        px, py = p["pixel"]
        item = {"index": p.get("index", i), "pixel": [px, py]}
        if "label" in p:
            item["label"] = p["label"]
        data = {}
        roundtrip = {}
        for name in AXIS_NAMES:
            if name not in params_by_axis:
                continue
            coord = coord_for(name, px, py, image)
            val = eval_axis(params_by_axis[name], coord)
            data[name] = roundf(val)
            back = invert_axis(params_by_axis[name], val)
            if back is None:
                roundtrip[name] = None
            elif name == "x":
                roundtrip[name] = roundf(back)
            else:
                roundtrip[name] = roundf(image["height"] - back)
        item["data"] = data
        if roundtrip:
            item["roundtrip_px"] = roundtrip
            rts = [roundtrip[k] for k in roundtrip if roundtrip[k] is not None]
            if rts:
                errs = []
                if "x" in roundtrip and roundtrip["x"] is not None:
                    errs.append(abs(roundtrip["x"] - px))
                if "y1" in roundtrip and roundtrip["y1"] is not None:
                    errs.append(abs(roundtrip["y1"] - py))
                if errs:
                    item["residual_px"] = roundf(max(errs))
        points_out.append(item)

    out = {"axes": axes_out}
    if points_out:
        out["points"] = points_out
    if warnings:
        out["warnings"] = warnings
    return out


def main(argv=None):
    _reconfigure_stdio()
    parser = argparse.ArgumentParser(description="像素到数据坐标标定（线性/对数/双轴）")
    parser.add_argument("--file", default=None, help="输入 JSON 文件（缺省读 stdin）")
    parser.add_argument("--out", default=None, help="输出 JSON 文件（缺省写 stdout）")
    args = parser.parse_args(argv)

    if args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            text = f.read()
    else:
        text = sys.stdin.read()
    try:
        req = json.loads(text)
        out = process(req)
    except (ValueError, OSError) as exc:
        print("calibrate error: %s" % exc, file=sys.stderr)
        return 1

    dumped = json.dumps(out, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(dumped + "\n")
    else:
        print(dumped)

    npts = len(out.get("points", []))
    print("calibrate ok: axes=%s points=%d" % (",".join(out["axes"].keys()), npts),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
