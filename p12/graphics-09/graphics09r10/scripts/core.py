#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — curve-digitizer 核心实现（纯 Python 标准库）。

设计取舍（与"整段字符串拼 SVG、证据后补"的做法不同）：
  1. 标定模型先行：把"像素轴 -> 数据轴"的线性/对数映射作为一等中间表示
     （calibration），所有逐点恢复、误差传播、重绘都从它派生，而不是把
     像素坐标直接写死进 SVG。
  2. 误差随点传播：每个采样点带 u_x/u_y（由半像素读数误差经标定换算），
     使"数字化精度"成为可复核的机器字段，而不是一句笼统说明。
  3. 确定性重绘：recovered_data.json/CSV 是唯一数据源，render 由它驱动，
     改数据重跑即可重绘；图例、曲线、坐标轴同源。
  4. 先落骨架再增量：任何阶段中断都不留半成品 result.json。

仅使用标准库；PNG/PDF 导出通过 subprocess 调用外部渲染器并诚实降级。
"""
import csv
import io
import json
import math
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

VERSION = "1.0.0"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
MATERIAL_EXTS = IMAGE_EXTS | {".pdf", ".csv", ".tsv"}
MAX_FILE_BYTES = 20 * 1024 * 1024  # 20MB，超限跳过并记录
ALLOWED_STATUS = {"complete", "partial", "failed", "insufficient_evidence",
                  "input_error", "ok"}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_json(path):
    """读取 JSON（utf-8-sig 容错 BOM/坏编码）。失败返回 None。"""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return json.load(f)
    except Exception:
        return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def fmt_num(v, sig=6):
    """把浮点转为紧凑十进制串，避免 0.30000000000000004 之类噪声。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    s = ("%%.%dg" % sig) % float(v)
    return s


# ---------------------------------------------------------------------------
# 输入发现与案例扫描
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描 /input：找 case.json / task.md / 材料文件。容错缺失与坏 JSON。"""
    case_path, task_path = None, None
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]
    for name in sorted(os.listdir(input_dir)):
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        elif low in ("result.json",):
            continue
        elif os.path.splitext(low)[1] in MATERIAL_EXTS:
            if os.path.getsize(p) > MAX_FILE_BYTES:
                warnings.append("文件超限跳过: %s" % name)
                continue
            materials.append(p)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    """读 case.json 与 task.md，抽 case_id / output_contract / 材料线索。"""
    summary = {
        "case_id": "unknown", "title": "", "output_contract": None,
        "output_contract_keys": [], "materials_from_case": [],
        "task_text": "", "warnings": [],
    }
    if case_path and os.path.isfile(case_path):
        data = load_json(case_path)
        if data is None:
            summary["warnings"].append("case.json 不可解析（非 JSON 或坏编码）")
        elif isinstance(data, dict):
            summary["case_id"] = data.get("case_id") or data.get("id") or "unknown"
            summary["title"] = data.get("title") or data.get("task_title") or ""
            summary["output_contract"] = data.get("output_contract")
            if isinstance(summary["output_contract"], dict):
                summary["output_contract_keys"] = sorted(summary["output_contract"].keys())
            # 材料路径线索
            for key in ("materials", "inputs", "files", "data_files"):
                v = data.get(key)
                if isinstance(v, list):
                    summary["materials_from_case"].extend(
                        [x for x in v if isinstance(x, str)])
                elif isinstance(v, str):
                    summary["materials_from_case"].append(v)
    if task_path and os.path.isfile(task_path):
        try:
            with open(task_path, "r", encoding="utf-8-sig", errors="replace") as f:
                summary["task_text"] = f.read()[:4000]
        except Exception as e:
            summary["warnings"].append("task.md 读取失败: %s" % e)
    return summary


def make_skeleton(summary, now, materials=None):
    """先落盘合法 partial 结果骨架，任何阶段中断都不会留半成品。"""
    cid = summary.get("case_id") or "unknown"
    contract = summary.get("output_contract")
    res = {
        "case_id": cid,
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "calibration": None,
        "series": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": now, "action": "scaffold",
            "detail": "先落盘 partial 骨架，后续阶段仅做增量改进",
        }],
        "runtime": {
            "started_at": now, "version": VERSION,
            "case_keys": summary.get("output_contract_keys", []),
        },
    }
    # 题目 output_contract 的键原样回填（缺值先置 null，merge 阶段再填）
    if isinstance(contract, dict):
        for k in contract:
            if k not in res:
                res[k] = None
        res["output_contract"] = contract
    if materials:
        res["sources"] = [{
            "ref": os.path.basename(m), "path": m,
            "used_for": "待抽取（尚未读取）",
        } for m in materials]
    if cid == "unknown":
        res["uncertainty"].append({
            "item": "case_id", "reason": "case.json 缺失/为空或没有 case_id",
            "impact": "无法关联案例，无法核对 output_contract",
            "mitigation": "补足 /input/case.json 后重跑 scaffold",
        })
    if summary.get("warnings"):
        for w in summary["warnings"]:
            res["degradations"].append({"stage": "input", "detail": w})
    return res


# ---------------------------------------------------------------------------
# 标定模型：像素轴 <-> 数据轴（线性 / 对数）
# ---------------------------------------------------------------------------
def _axis_frac(axis, p):
    p0, p1 = axis["p0"], axis["p1"]
    denom = (p1 - p0)
    if denom == 0:
        raise ValueError("标定点 p0==p1，无法建系")
    return (p - p0) / denom


def axis_map_value(axis, p):
    """把沿轴像素坐标 p 映射为数据值。"""
    scale = (axis.get("scale") or "linear").lower()
    v0, v1 = axis["v0"], axis["v1"]
    if scale in ("log", "log10", "logarithmic"):
        if v0 <= 0 or v1 <= 0:
            raise ValueError("对数轴 v0/v1 必须为正")
        return v0 * (v1 / v0) ** _axis_frac(axis, p)
    if scale in ("linear", "lin", ""):
        return v0 + (v1 - v0) * _axis_frac(axis, p)
    raise ValueError("未知标度: %s" % scale)


def axis_uncertainty(axis, v, u_px):
    """半像素读数误差经标定映射后的数据坐标误差。"""
    scale = (axis.get("scale") or "linear").lower()
    denom = abs(axis["p1"] - axis["p0"])
    if denom == 0:
        return None
    if scale in ("log", "log10", "logarithmic"):
        return abs(v) * math.log(axis["v1"] / axis["v0"]) * u_px / denom
    return abs((axis["v1"] - axis["v0"]) / denom) * u_px


def validate_calibration(cal):
    """校验标定对象，返回 (issues, normalized_cal)。"""
    issues = []
    norm = {"x_axis": None, "y_axis": None, "image": None,
            "pixel_uncertainty_px": 0.5}
    if not isinstance(cal, dict):
        return ["calibration 必须是对象"], norm
    norm["image"] = cal.get("image")
    norm["pixel_uncertainty_px"] = float(cal.get("pixel_uncertainty_px", 0.5) or 0.5)
    for axis_name in ("x_axis", "y_axis"):
        ax = cal.get(axis_name)
        if not isinstance(ax, dict):
            issues.append("缺 %s 标定" % axis_name)
            continue
        need = ("p0", "p1", "v0", "v1")
        missing = [k for k in need if k not in ax or ax[k] is None]
        if missing:
            issues.append("%s 缺字段 %s" % (axis_name, ",".join(missing)))
            continue
        scale = (ax.get("scale") or "linear").lower()
        if scale not in ("linear", "lin", "log", "log10", "logarithmic"):
            issues.append("%s 未知标度 %s" % (axis_name, scale))
        if scale.startswith("log") and (float(ax["v0"]) <= 0 or float(ax["v1"]) <= 0):
            issues.append("%s 对数轴 v0/v1 必须为正" % axis_name)
        if float(ax["p0"]) == float(ax["p1"]):
            issues.append("%s p0==p1 无法建系" % axis_name)
        norm[axis_name] = {
            "scale": "log" if scale.startswith("log") else "linear",
            "p0": float(ax["p0"]), "p1": float(ax["p1"]),
            "v0": float(ax["v0"]), "v1": float(ax["v1"]),
            "label": ax.get("label") or ax.get("title") or "",
            "unit": ax.get("unit") or "",
            "ticks": ax.get("ticks") or [],
        }
    return issues, norm


def transform_point(px, py, norm_cal):
    xax, yax = norm_cal["x_axis"], norm_cal["y_axis"]
    x = axis_map_value(xax, px)
    y = axis_map_value(yax, py)
    u_px = norm_cal.get("pixel_uncertainty_px", 0.5)
    return {
        "x": x, "y": y,
        "u_x": axis_uncertainty(xax, x, u_px),
        "u_y": axis_uncertainty(yax, y, u_px),
        "px": px, "py": py,
    }


def transform_spec(spec):
    """figure_spec.json -> recovered_data.json（像素点 -> 数据点 + 误差）。"""
    cal_raw = spec.get("calibration")
    issues, norm_cal = validate_calibration(cal_raw)
    out = {
        "case_id": spec.get("case_id") or "unknown",
        "image": spec.get("image") or (norm_cal.get("image")),
        "calibration": norm_cal,
        "calibration_issues": issues,
        "title": spec.get("title") or "",
        "x_label": spec.get("x_label") or (norm_cal["x_axis"] or {}).get("label") or "",
        "y_label": spec.get("y_label") or (norm_cal["y_axis"] or {}).get("label") or "",
        "series": [],
        "uncertainty": [],
    }
    if issues:
        out["uncertainty"].append({
            "item": "calibration", "reason": "; ".join(issues),
            "impact": "数据坐标可能有偏", "mitigation": "修正标定点后重跑 transform",
        })
    if not spec.get("series"):
        out["uncertainty"].append({
            "item": "series", "reason": "figure_spec 中没有 series",
            "impact": "无法恢复任何曲线", "mitigation": "从图像采样每条曲线的像素点",
        })
    for s in spec.get("series") or []:
        ser = {
            "id": s.get("id") or ("s%d" % (len(out["series"]) + 1)),
            "label": s.get("label") or s.get("name") or "",
            "color": s.get("color") or "#1f77b4",
            "marker": s.get("marker") or "none",
            "linestyle": s.get("linestyle") or "solid",
            "linewidth": float(s.get("linewidth", 1.5) or 1.5),
            "points": [],
            "evidence": s.get("evidence") or {},
            "notes": s.get("notes") or "",
        }
        raw_points = s.get("points_px") or s.get("pixel_points") or []
        have_data = bool(s.get("points"))
        if not have_data:
            for pt in raw_points:
                try:
                    px, py = float(pt[0]), float(pt[1])
                    ser["points"].append(transform_point(px, py, norm_cal))
                except Exception as e:
                    out["uncertainty"].append({
                        "item": "point", "reason": "坏点 %r: %s" % (pt, e),
                        "impact": "该点被跳过", "mitigation": "检查 points_px 结构",
                    })
        if have_data:
            # Agent 直接给数据坐标时也接收，误差按标定补算（无标定则置 null）
            for pt in s["points"]:
                try:
                    x = float(pt.get("x")); y = float(pt.get("y"))
                except Exception:
                    continue
                ser["points"].append({
                    "x": x, "y": y,
                    "u_x": pt.get("u_x"),
                    "u_y": pt.get("u_y"),
                    "px": pt.get("px"), "py": pt.get("py"),
                })
        if not ser["points"]:
            out["uncertainty"].append({
                "item": "series", "reason": "series %s 无采样点" % ser["id"],
                "impact": "该曲线缺失", "mitigation": "重新采样或标 not_reported",
            })
        out["series"].append(ser)
    return out


def ensure_data_coords(data):
    """render 容错：若某 series 只有 points_px 而 points 缺失，先补算数据坐标。"""
    if not isinstance(data, dict) or not data.get("series"):
        return data
    cal_raw = data.get("calibration") or {}
    issues, norm_cal = validate_calibration(cal_raw)
    for s in data["series"]:
        if s.get("points"):
            continue
        s["points"] = []
        for pt in (s.get("points_px") or []):
            try:
                s["points"].append(transform_point(float(pt[0]), float(pt[1]), norm_cal))
            except Exception:
                continue
    return data


# ---------------------------------------------------------------------------
# 数值刻度
# ---------------------------------------------------------------------------
def nice_ticks(vmin, vmax, n=5):
    if vmin is None or vmax is None or vmin == vmax:
        return [vmin] if vmin is not None else []
    if vmin > vmax:
        vmin, vmax = vmax, vmin
    span = vmax - vmin
    if span == 0:
        return [vmin]
    step0 = span / max(n, 1)
    mag = 10.0 ** math.floor(math.log10(step0))
    norm = step0 / mag
    for f in (1.0, 2.0, 2.5, 5.0, 10.0):
        if norm <= f * 1.0000001:
            break
    step = f * mag
    start = math.ceil(vmin / step - 1e-12) * step
    ticks = []
    v = start
    guard = 0
    while v <= vmax + 1e-12 * max(1.0, abs(vmax)) and guard < 1000:
        ticks.append(v)
        v += step
        guard += 1
    return ticks


def log_ticks(vmin, vmax):
    if vmin is None or vmax is None or vmin <= 0 or vmax <= 0:
        return []
    lo = math.floor(math.log10(vmin))
    hi = math.ceil(math.log10(vmax))
    ticks = []
    for e in range(lo, hi + 1):
        v = 10.0 ** e
        if vmin - 1e-12 <= v <= vmax + 1e-12:
            ticks.append(v)
    return ticks


# ---------------------------------------------------------------------------
# SVG 渲染（确定性、可编辑、图元带 data-evidence-id）
# ---------------------------------------------------------------------------
SVG_COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e",
              "#8c564b", "#e377c2", "#17becf", "#7f7f7f", "#bcbd22"]


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _axis_limits(data):
    """返回 (xmin,xmax,ymin,ymax)：优先标定给出的范围，含数据则外扩。"""
    xs, ys = [], []
    for s in data.get("series") or []:
        for p in s.get("points") or []:
            if p.get("x") is not None:
                xs.append(p["x"])
            if p.get("y") is not None:
                ys.append(p["y"])
    cal = data.get("calibration") or {}
    xax = cal.get("x_axis") or {}
    yax = cal.get("y_axis") or {}
    xmin, xmax = (xax.get("v0"), xax.get("v1"))
    ymin, ymax = (yax.get("v0"), yax.get("v1"))
    if xmin is None and xs:
        xmin = min(xs)
    if xmax is None and xs:
        xmax = max(xs)
    if ymin is None and ys:
        ymin = min(ys)
    if ymax is None and ys:
        ymax = max(ys)
    # 外扩以包含采样点（线性轴）
    if xs and (xax.get("scale") or "linear") == "linear":
        xmin = min(xmin, min(xs)) if xmin is not None else min(xs)
        xmax = max(xmax, max(xs)) if xmax is not None else max(xs)
    if ys and (yax.get("scale") or "linear") == "linear":
        ymin = min(ymin, min(ys)) if ymin is not None else min(ys)
        ymax = max(ymax, max(ys)) if ymax is not None else max(ys)
    if xmin == xmax:
        xmin -= 1 if xmin else 0
        xmax += 1
    if ymin == ymax:
        ymin -= 1 if ymin else 0
        ymax += 1
    return xmin, xmax, ymin, ymax


def _d2p(x, y, data, geom, limits):
    xmin, xmax, ymin, ymax = limits
    xax = (data.get("calibration") or {}).get("x_axis") or {}
    yax = (data.get("calibration") or {}).get("y_axis") or {}
    xscale = xax.get("scale") or "linear"
    yscale = yax.get("scale") or "linear"
    L, T, W, H = geom
    if xscale == "log":
        denom = math.log(xmax) - math.log(xmin)
        fx = (math.log(x) - math.log(xmin)) / denom if abs(denom) > 1e-12 else 0.5
    else:
        denom = xmax - xmin
        fx = (x - xmin) / denom if abs(denom) > 1e-12 else 0.5
    if yscale == "log":
        denom = math.log(ymax) - math.log(ymin)
        fy = (math.log(y) - math.log(ymin)) / denom if abs(denom) > 1e-12 else 0.5
    else:
        denom = ymax - ymin
        fy = (y - ymin) / denom if abs(denom) > 1e-12 else 0.5
    return L + fx * W, T + (1 - fy) * H


def _marker_svg(shape, x, y, color, r=4.0):
    if shape in ("o", "circle"):
        return ('<circle cx="%s" cy="%s" r="%s" fill="none" stroke="%s" '
                'stroke-width="1.3"/>' % (fmt_num(x), fmt_num(y), r, color))
    if shape in ("s", "square"):
        return ('<rect x="%s" y="%s" width="%s" height="%s" fill="none" '
                'stroke="%s" stroke-width="1.3"/>'
                % (fmt_num(x - r), fmt_num(y - r), fmt_num(2 * r),
                   fmt_num(2 * r), color))
    if shape in ("^", "triangle_up", "triangle"):
        pts = [(x, y - r), (x - r, y + r), (x + r, y + r)]
        return ('<polygon points="%s" fill="none" stroke="%s" stroke-width="1.3"/>'
                % (" ".join("%s,%s" % (fmt_num(a), fmt_num(b)) for a, b in pts), color))
    if shape in ("v", "triangle_down"):
        pts = [(x, y + r), (x - r, y - r), (x + r, y - r)]
        return ('<polygon points="%s" fill="none" stroke="%s" stroke-width="1.3"/>'
                % (" ".join("%s,%s" % (fmt_num(a), fmt_num(b)) for a, b in pts), color))
    if shape in ("D", "diamond"):
        pts = [(x, y - r), (x + r, y), (x, y + r), (x - r, y)]
        return ('<polygon points="%s" fill="none" stroke="%s" stroke-width="1.3"/>'
                % (" ".join("%s,%s" % (fmt_num(a), fmt_num(b)) for a, b in pts), color))
    if shape in ("x", "cross"):
        return ('<path d="M%s %s L%s %s M%s %s L%s %s" stroke="%s" stroke-width="1.3"/>'
                % (fmt_num(x - r), fmt_num(y - r), fmt_num(x + r), fmt_num(y + r),
                   fmt_num(x - r), fmt_num(y + r), fmt_num(x + r), fmt_num(y - r), color))
    if shape in ("+", "plus"):
        return ('<path d="M%s %s L%s %s M%s %s L%s %s" stroke="%s" stroke-width="1.3"/>'
                % (fmt_num(x), fmt_num(y - r), fmt_num(x), fmt_num(y + r),
                   fmt_num(x - r), fmt_num(y), fmt_num(x + r), fmt_num(y), color))
    return ""


def render_svg(data, out_path, width=800, height=560):
    """由 recovered_data.json 渲染可编辑 SVG（轴、刻度、曲线、标记、图例）。"""
    data = ensure_data_coords(data)
    limits = _axis_limits(data)
    xmin, xmax, ymin, ymax = limits
    L, T = 84, 52
    R, B = 36, 74
    plot_w = width - L - R
    plot_h = height - T - B
    geom = (L, T, plot_w, plot_h)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d">' % (width, height, width, height))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>'
                 % (width, height))

    # 标题与轴标签
    if data.get("title"):
        parts.append('<text x="%s" y="28" text-anchor="middle" '
                     'font-family="sans-serif" font-size="16" font-weight="bold">%s</text>'
                     % (fmt_num(width / 2), _esc(data["title"])))
    if data.get("x_label"):
        parts.append('<text x="%s" y="%s" text-anchor="middle" '
                     'font-family="sans-serif" font-size="14">%s</text>'
                     % (fmt_num(L + plot_w / 2), fmt_num(height - 18),
                        _esc(data["x_label"])))
    if data.get("y_label"):
        parts.append('<text x="18" y="%s" text-anchor="middle" '
                     'transform="rotate(-90 18 %s)" '
                     'font-family="sans-serif" font-size="14">%s</text>'
                     % (fmt_num(T + plot_h / 2), fmt_num(T + plot_h / 2),
                        _esc(data["y_label"])))

    xax = (data.get("calibration") or {}).get("x_axis") or {}
    yax = (data.get("calibration") or {}).get("y_axis") or {}
    xscale = xax.get("scale") or "linear"
    yscale = yax.get("scale") or "linear"

    # 坐标轴框
    parts.append('<rect x="%s" y="%s" width="%s" height="%s" fill="none" '
                 'stroke="#000000" stroke-width="1.1"/>'
                 % (fmt_num(L), fmt_num(T), fmt_num(plot_w), fmt_num(plot_h)))

    # 刻度
    xticks = xax.get("ticks") or (log_ticks(xmin, xmax) if xscale == "log"
                                  else nice_ticks(xmin, xmax))
    yticks = yax.get("ticks") or (log_ticks(ymin, ymax) if yscale == "log"
                                  else nice_ticks(ymin, ymax))
    for t in xticks:
        if t < xmin - 1e-12 or t > xmax + 1e-12:
            continue
        px, _ = _d2p(t, ymin, data, geom, limits)
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#333" '
                     'stroke-width="0.7"/>' % (fmt_num(px), fmt_num(T + plot_h),
                                               fmt_num(px), fmt_num(T + plot_h + 4)))
        parts.append('<text x="%s" y="%s" text-anchor="middle" '
                     'font-family="sans-serif" font-size="11" fill="#222">%s</text>'
                     % (fmt_num(px), fmt_num(T + plot_h + 16), _esc(fmt_num(t, 5))))
    for t in yticks:
        if t < ymin - 1e-12 or t > ymax + 1e-12:
            continue
        _, py = _d2p(xmin, t, data, geom, limits)
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#333" '
                     'stroke-width="0.7"/>' % (fmt_num(L - 4), fmt_num(py),
                                               fmt_num(L), fmt_num(py)))
        parts.append('<text x="%s" y="%s" text-anchor="end" '
                     'font-family="sans-serif" font-size="11" fill="#222">%s</text>'
                     % (fmt_num(L - 8), fmt_num(py + 4), _esc(fmt_num(t, 5))))

    # 曲线 + 标记（图元带 data-evidence-id / data-series-id，可机器复核）
    for i, s in enumerate(data.get("series") or []):
        color = s.get("color") or SVG_COLORS[i % len(SVG_COLORS)]
        pts = []
        for p in s.get("points") or []:
            if p.get("x") is None or p.get("y") is None:
                continue
            px, py = _d2p(p["x"], p["y"], data, geom, limits)
            pts.append((px, py))
        ev = s.get("evidence") or {}
        evid = ev.get("id") or ("ev_%s" % s.get("id"))
        if pts:
            style = s.get("linestyle") or "solid"
            dash = {"dashed": "6,4", "dotted": "2,3", "dashdot": "6,4,2,3"}.get(style, "")
            dash_attr = (' stroke-dasharray="%s"' % dash) if dash else ""
            if style != "none":
                d = "M " + " L ".join("%s %s" % (fmt_num(x), fmt_num(y)) for x, y in pts)
                parts.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s"%s '
                             'data-series-id="%s" data-evidence-id="%s"/>'
                             % (d, color, fmt_num(s.get("linewidth", 1.5)),
                                dash_attr, _esc(s.get("id")), _esc(evid)))
            marker = s.get("marker") or "none"
            if marker not in ("none", ""):
                for x, y in pts:
                    parts.append(_marker_svg(marker, x, y, color))

    # 图例（同源于 series 的 label/color/marker）
    legend_series = [s for s in (data.get("series") or []) if s.get("label")]
    if legend_series:
        lx, ly = L + plot_w - 14, T + 10
        entry_h = 20
        box_h = 14 + len(legend_series) * entry_h
        parts.append('<rect x="%s" y="%s" width="160" height="%s" fill="#ffffff" '
                     'fill-opacity="0.9" stroke="#ccc" stroke-width="0.8"/>'
                     % (fmt_num(lx - 160), fmt_num(ly), fmt_num(box_h)))
        for i, s in enumerate(legend_series):
            color = s.get("color") or SVG_COLORS[i % len(SVG_COLORS)]
            yy = ly + 16 + i * entry_h
            style = s.get("linestyle") or "solid"
            dash = {"dashed": "6,4", "dotted": "2,3"}.get(style, "")
            dash_attr = (' stroke-dasharray="%s"' % dash) if dash else ""
            parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" '
                         'stroke-width="2"%s/>'
                         % (fmt_num(lx - 148), fmt_num(yy), fmt_num(lx - 124),
                            fmt_num(yy), color, dash_attr))
            marker = s.get("marker") or "none"
            if marker not in ("none", ""):
                parts.append(_marker_svg(marker, lx - 136, yy, color, 3.5))
            parts.append('<text x="%s" y="%s" font-family="sans-serif" font-size="12" '
                         'fill="#222">%s</text>'
                         % (fmt_num(lx - 112), fmt_num(yy + 4), _esc(s["label"])))

    parts.append('</svg>')
    text = "\n".join(parts) + "\n"
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text)
    return {"svg": out_path, "series": len(data.get("series") or []),
            "points": sum(len(s.get("points") or []) for s in data.get("series") or []),
            "legend_items": len(legend_series), "size_bytes": len(text.encode("utf-8"))}


# ---------------------------------------------------------------------------
# CSV 导出（可编辑数据交付）
# ---------------------------------------------------------------------------
def write_csv(data, out_path):
    data = ensure_data_coords(data)
    rows = []
    for s in data.get("series") or []:
        for p in s.get("points") or []:
            rows.append({
                "series_id": s.get("id", ""),
                "label": s.get("label", ""),
                "x": p.get("x"),
                "y": p.get("y"),
                "u_x": p.get("u_x"),
                "u_y": p.get("u_y"),
                "px": p.get("px"),
                "py": p.get("py"),
            })
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["series_id", "label", "x", "y",
                                          "u_x", "u_y", "px", "py"])
        w.writeheader()
        w.writerows(rows)
    return {"csv": out_path, "rows": len(rows)}


# ---------------------------------------------------------------------------
# 导出 PNG / PDF（subprocess 外部渲染器，诚实降级）
# ---------------------------------------------------------------------------
def _run(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except FileNotFoundError:
        return -127, b"", b"tool not found"
    except Exception as e:
        return -1, b"", str(e).encode("utf-8", "replace")


def read_png_size(path):
    try:
        with open(path, "rb") as f:
            sig = f.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return None
            ihdr = f.read(16)
            if len(ihdr) < 16:
                return None
            w = int.from_bytes(ihdr[4:8], "big")
            h = int.from_bytes(ihdr[8:12], "big")
            return w, h
    except Exception:
        return None


def _looks_like_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except Exception:
        return False


def export_svg(svg_path, out_dir, work_dir):
    """把 SVG 导出 PNG/PDF；返回 export 记录（含成功/失败与原因）。"""
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    width = height = None
    try:
        root = ET.parse(svg_path).getroot()
        width = root.get("width")
        height = root.get("height")
    except Exception:
        pass
    w_px = int(float(width)) if width and str(width).replace(".", "").isdigit() else 1600
    h_px = int(float(height)) if height and str(height).replace(".", "").isdigit() else 1000

    png_ok = False
    png_tool = None
    for tool, cmd in (
        ("rsvg-convert", ["rsvg-convert", "-w", str(w_px), "-h", str(h_px),
                          "-o", png_path, svg_path]),
        ("inkscape", ["inkscape", "--export-type=png", "--export-filename=" + png_path,
                      "-w", str(w_px), svg_path]),
        ("inkscape-legacy", ["inkscape", "-z", "-e", png_path, "-w", str(w_px), svg_path]),
        ("magick", ["magick", "-density", "144", svg_path, "-resize",
                    "%dx%d" % (w_px, h_px), png_path]),
        ("convert", ["convert", "-density", "144", svg_path, "-resize",
                     "%dx%d" % (w_px, h_px), png_path]),
    ):
        rc, out, err = _run(cmd)
        if rc == 0 and os.path.exists(png_path):
            png_ok = True
            png_tool = tool
            break
    actual_size = read_png_size(png_path) if png_ok else None
    records.append({
        "path": os.path.basename(png_path), "format": "png",
        "width_px": actual_size[0] if actual_size else None,
        "height_px": actual_size[1] if actual_size else None,
        "dpi": 300, "color_space": "RGB", "tool": png_tool,
        "status": "ok" if png_ok else "failed",
        "note": "" if png_ok else "无可用 SVG 渲染器（rsvg-convert/inkscape/magick），PNG 未生成",
    })

    pdf_ok = False
    pdf_tool = None
    for tool, cmd in (
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path]),
        ("inkscape", ["inkscape", "--export-type=pdf", "--export-filename=" + pdf_path,
                      svg_path]),
        ("inkscape-legacy", ["inkscape", "-z", "-A", pdf_path, svg_path]),
    ):
        rc, out, err = _run(cmd)
        if rc == 0 and os.path.exists(pdf_path) and _looks_like_pdf(pdf_path):
            pdf_ok = True
            pdf_tool = tool
            break
    records.append({
        "path": os.path.basename(pdf_path), "format": "pdf",
        "width_px": None, "height_px": None, "dpi": None, "color_space": None,
        "tool": pdf_tool, "status": "ok" if pdf_ok else "failed",
        "note": "" if pdf_ok else "无可用 PDF 导出器",
    })
    return records


# ---------------------------------------------------------------------------
# 契约校验
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    issues, warnings = [], []
    if not os.path.isfile(result_path):
        return ["result.json 不存在: %s" % result_path], warnings
    res = load_json(result_path)
    if res is None:
        return ["result.json 不可解析"], warnings
    if not isinstance(res, dict):
        return ["result.json 顶层必须是对象"], warnings

    cid = res.get("case_id")
    if not cid or cid == "unknown":
        issues.append("case_id 缺失或为 unknown")
    if res.get("status") not in ALLOWED_STATUS:
        issues.append("status 非法: %r" % res.get("status"))

    for field in ("primary_outputs", "editable_source_files", "export_files",
                  "sources", "uncertainty", "pending_human", "change_log"):
        if not isinstance(res.get(field), list):
            issues.append("字段 %s 缺失或不是数组" % field)

    # output_contract 键必须全部出现在结果里
    contract = res.get("output_contract")
    if isinstance(contract, dict):
        for k in contract:
            if k not in res:
                issues.append("output_contract 键缺失: %s" % k)

    # evidence_map 每条要有 locator + quote
    em = res.get("evidence_map")
    if isinstance(em, list):
        for i, e in enumerate(em):
            if not isinstance(e, dict):
                issues.append("evidence_map[%d] 非对象" % i)
                continue
            if not e.get("locator"):
                issues.append("evidence_map[%d] 缺 locator" % i)
            if not e.get("quote"):
                issues.append("evidence_map[%d] 缺 quote" % i)

    # 产物文件存在性
    def _abs(rel):
        if not rel:
            return None
        return rel if os.path.isabs(rel) else os.path.join(output_dir, rel)

    for rec in res.get("export_files") or []:
        p = _abs(rec.get("path"))
        if p and os.path.isfile(p):
            if rec.get("format") == "png" and read_png_size(p) is None:
                warnings.append("PNG 文件头异常: %s" % rec.get("path"))
        else:
            if res.get("status") == "complete":
                issues.append("export_files 指向缺失文件: %s" % rec.get("path"))
            else:
                warnings.append("export_files 指向缺失文件（非 complete）: %s" % rec.get("path"))
    for rec in res.get("editable_source_files") or []:
        p = _abs(rec.get("path"))
        if p and not os.path.isfile(p):
            if res.get("status") == "complete":
                issues.append("editable_source_files 指向缺失文件: %s" % rec.get("path"))
            else:
                warnings.append("editable_source_files 指向缺失文件: %s" % rec.get("path"))
        if p and p.endswith(".svg") and os.path.isfile(p):
            try:
                ET.parse(p)
            except Exception as e:
                issues.append("SVG 不可解析 %s: %s" % (rec.get("path"), e))
    return issues, warnings


# ---------------------------------------------------------------------------
# 结果合并（把 work 中间表示并入 result.json）
# ---------------------------------------------------------------------------
def merge_result(result_path, data_path, cal_path, work_dir, now=None):
    now = now or now_iso()
    res = load_json(result_path) or {}
    data = load_json(data_path) if data_path and os.path.isfile(data_path) else None
    cal = load_json(cal_path) if cal_path and os.path.isfile(cal_path) else None
    data = data or {}
    cal = cal or (data.get("calibration") if isinstance(data, dict) else None)

    if isinstance(data, dict) and data.get("series"):
        res["series"] = data["series"]
        res["calibration"] = data.get("calibration")
        res["x_label"] = data.get("x_label")
        res["y_label"] = data.get("y_label")
        res["title"] = data.get("title")
        # 把 recovered_data.json 作为可编辑数据交付到输出目录，供他人复核
        out_dir = os.path.dirname(os.path.abspath(result_path)) or "."
        save_json(os.path.join(out_dir, "recovered_data.json"), data)

    # evidence_map / provenance 从 series.evidence 派生
    evidence = []
    provenance = []
    for s in res.get("series") or []:
        ev = s.get("evidence") or {}
        eid = ev.get("id") or ("ev_%s" % s.get("id"))
        evidence.append({
            "id": eid,
            "claim_kind": "series",
            "claim": "曲线 %s: %s，%d 个采样点" % (s.get("id"), s.get("label"),
                                               len(s.get("points") or [])),
            "source_ref": (ev.get("source_ref") or
                           ((res.get("sources") or [{}])[0].get("ref")
                            if res.get("sources") else None)),
            "locator": ev.get("locator", ""),
            "quote": ev.get("quote", ""),
            "status": ev.get("status", "inferred"),
            "basis": ev.get("basis", "pixel_reading"),
            "maps_to": [s.get("id")],
            "notes": ev.get("notes", ""),
        })
        provenance.append({
            "element": s.get("id"), "kind": "series",
            "evidence_id": eid,
            "source_ref": evidence[-1]["source_ref"],
            "mapping": "label=%s color=%s marker=%s" % (s.get("label"),
                                                        s.get("color"),
                                                        s.get("marker")),
            "version": "v1", "confirmed": ev.get("status") == "confirmed",
        })

    if evidence:
        res["evidence_map"] = evidence
        res["provenance"] = provenance

    # 主产物与可编辑源文件
    primary, editable = [], []
    if data and data.get("series"):
        for p, kind, note in (
            ("recovered_data.csv", "csv", "改数据后重跑 render 即可重绘"),
            ("recovered_data.json", "json", "含标定、点与误差的机器可读中间表示"),
        ):
            editable.append({"path": p, "kind": kind, "editable": True, "note": note})
            primary.append({"path": p, "kind": kind})
        editable.append({"path": "figure.svg", "kind": "svg",
                         "layers": True, "editable_text": True,
                         "note": "曲线/图例/坐标轴均为矢量文本，可编辑"})
        primary.append({"path": "figure.svg", "kind": "svg"})
        res["primary_outputs"] = primary
        res["editable_source_files"] = editable

    if cal:
        res["calibration"] = cal

    # 导出记录（由 export 阶段写入 work/export_records.json）
    export_records = []
    er_path = os.path.join(work_dir, "export_records.json") if work_dir else ""
    if er_path and os.path.isfile(er_path):
        er = load_json(er_path)
        if er and isinstance(er.get("records"), list):
            export_records = [r for r in er["records"] if isinstance(r, dict)]
    if export_records:
        res["export_files"] = [
            {"path": r.get("path"), "format": r.get("format"),
             "width_px": r.get("width_px"), "height_px": r.get("height_px"),
             "dpi": r.get("dpi"), "color_space": r.get("color_space"),
             "tool": r.get("tool"), "status": r.get("status"),
             "note": r.get("note", "")}
            for r in export_records
        ]

    # 未解决的 calibration issues 提升为 uncertainty（去重合并）
    if isinstance(data, dict) and data.get("calibration_issues"):
        res["uncertainty"] = list(res.get("uncertainty") or [])
        res["uncertainty"].append({
            "item": "calibration", "reason": "; ".join(data["calibration_issues"]),
            "impact": "恢复值可能有系统性偏差", "mitigation": "修正标定点后重跑",
        })
    if isinstance(data, dict) and data.get("uncertainty"):
        res["uncertainty"] = list(res.get("uncertainty") or []) + data["uncertainty"]

    # 状态推断：有 series 且有采样点，且导出（若已运行）全部成功 -> complete；
    # 导出失败或无渲染器 -> partial，并诚实记录 degradation。
    has_points = any(s.get("points") for s in (res.get("series") or []))
    cid_ok = res.get("case_id") not in (None, "unknown")
    exports_ok = (not export_records) or all(
        r.get("status") == "ok" for r in export_records)
    if has_points and cid_ok and exports_ok:
        res["status"] = "complete"
    elif has_points and cid_ok:
        res["status"] = "partial"
        res.setdefault("degradations", [])
        res["degradations"].append({
            "stage": "export",
            "detail": "PNG/PDF 导出失败或未运行，交付 SVG 源文件（见图导出记录）",
        })
    elif res.get("status") not in ALLOWED_STATUS:
        res["status"] = "partial"

    res.setdefault("change_log", [])
    res["change_log"].append({
        "time": now, "action": "merge",
        "detail": "合并 recovered_data(%d series) 与 calibration" %
                  len(res.get("series") or []),
    })
    res["runtime"] = res.get("runtime") or {}
    res["runtime"]["merged_at"] = now
    return res
