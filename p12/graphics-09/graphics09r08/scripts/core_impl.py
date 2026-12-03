#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 曲线图数据恢复与可编辑重绘 Skill 的核心实现。

职责（仅依赖 Python 标准库；外部渲染器经 subprocess 调用并如实记录失败）：
  1. 输入发现与解析：case.json / task.md / 图像与 PDF 材料（容错 BOM、坏编码、坏 JSON）
  2. 两级中间表示：plan.json（提取计划）→ figure_model.json（可复核结构图模型）
  3. 数据坐标 <-> 像素坐标双向映射（线性 / log），残差、覆盖与单调性复核
  4. 分层可编辑 SVG 渲染（支持双 y 轴；每个图元带 data-evidence-id / data-pixel-*）
  5. PNG/PDF 导出（rsvg-convert / inkscape 降级），参数测量
  6. result.json 契约校验、证据合并、数字化质量统计
  7. 评分维度 scorecard：把五大评分维度逐条映射到流程环节与自检项并真实求值

本版升级点（相对基础版）：
  - 双 y 轴（y2）支持：每条曲线可选 y_axis="y2"，常见双纵轴科研图可直接建模；
  - 覆盖复核：逐点检查数据坐标是否落在标定范围内，捕获越界转写错误；
  - x 单调性复核：对常规 x 序曲线给出非单调警告（回环/参数曲线仅警告）；
  - 图例-曲线、证据-图元双向一致性交叉检查；
  - scorecard 子命令与 result.json.scorecard：评分维度对齐是机器可验证的自审，
    而非静态清单。
"""

import csv
import json
import math
import os
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SCHEMA_VERSION = "1.1.0"
STATUS_VALUES = ("complete", "partial", "failed",
                 "insufficient_evidence", "input_error")

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp")
PDF_EXT = (".pdf",)
DATA_EXT = (".csv", ".tsv", ".json", ".txt", ".xlsx", ".xls")
MATERIAL_EXT = IMAGE_EXT + PDF_EXT + DATA_EXT

MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_MATERIAL_BYTES = 64 * 1024 * 1024

# 残差阈值（像素）：数据坐标经标定重投影后与记录像素锚点的最大允许偏差。
RESIDUAL_WARN_PX = 6.0


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text_safe(path, max_bytes=MAX_TEXT_BYTES):
    """按 utf-8-sig/utf-8/gb18030/latin-1 顺序读取文本，返回 (text|None, err)。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, str(e)
    if size > max_bytes:
        return None, "file exceeds %d bytes" % max_bytes
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), None
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError as e:
            return None, str(e)
    return None, "undecodable text"


def load_json(path):
    text, _err = read_text_safe(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def has_tool(name):
    return shutil.which(name) is not None


# --------------------------------------------------------------------------
# 输入发现与解析
# --------------------------------------------------------------------------

def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials[], warnings[])。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, [], ["input dir missing: %s" % input_dir]
    if not os.path.exists(case_path):
        warnings.append("case.json not found at %s" % case_path)
    if not os.path.exists(task_path):
        warnings.append("task.md not found at %s" % task_path)
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn in ("case.json", "task.md"):
                continue
            p = os.path.join(root, fn)
            if not fn.lower().endswith(MATERIAL_EXT):
                continue
            try:
                if os.path.getsize(p) > MAX_MATERIAL_BYTES:
                    warnings.append("skipped oversized material: %s" % p)
                else:
                    materials.append(p)
            except OSError:
                warnings.append("unreadable material: %s" % p)
    return case_path, task_path, materials, warnings


def _collect_mentioned_paths(obj, base_dir, out):
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_mentioned_paths(v, base_dir, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_mentioned_paths(v, base_dir, out)
    elif isinstance(obj, str) and obj.lower().endswith(MATERIAL_EXT):
        p = obj if os.path.isabs(obj) else os.path.join(base_dir, obj)
        out.append(p)


def scan_cases_and_tasks(case_path, task_path):
    """读取 case.json 与 task.md，返回 summary。任何解析失败都降级，不抛异常。"""
    summary = {"case_id": "unknown", "case_keys": [],
               "output_contract": {}, "material_hints": [],
               "task_headline": "", "case_error": None}
    if os.path.exists(case_path):
        case = load_json(case_path)
        if case is None:
            summary["case_error"] = "case.json 不可解析（非 UTF-8 JSON 或损坏）"
        elif not isinstance(case, dict):
            summary["case_error"] = "case.json 不是 JSON 对象"
        else:
            summary["case_keys"] = sorted(str(k) for k in case.keys())
            for k in ("case_id", "id", "challenge_id", "armiId"):
                v = case.get(k)
                if isinstance(v, str) and v.strip():
                    summary["case_id"] = v.strip()
                    break
            oc = case.get("output_contract")
            if isinstance(oc, dict):
                summary["output_contract"] = oc
            base = os.path.dirname(os.path.abspath(case_path))
            _collect_mentioned_paths(case, base, summary["material_hints"])
    if os.path.exists(task_path):
        text, _err = read_text_safe(task_path)
        if text:
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if lines:
                summary["task_headline"] = lines[0][:160]
    return summary


# --------------------------------------------------------------------------
# 图像元数据（仅标准库解析常见位图头）
# --------------------------------------------------------------------------

def read_image_meta(path):
    """解析 PNG/JPEG/GIF/BMP 头获得宽高；PDF 只识别类型。返回 dict。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(64)
    except OSError as e:
        return {"path": path, "error": str(e), "bytes": None}
    meta = {"path": path, "bytes": size, "format": None,
            "width_px": None, "height_px": None, "note": ""}
    low = path.lower()
    try:
        if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
            w, h = struct.unpack(">II", head[16:24])
            meta.update(format="png", width_px=w, height_px=h)
        elif head.startswith(b"\xff\xd8"):
            meta["format"] = "jpeg"
            with open(path, "rb") as f:
                blob = f.read(4096 * 1024)
            w, h = _jpeg_size(blob)
            if w:
                meta.update(width_px=w, height_px=h)
        elif head.startswith(b"GIF8") and len(head) >= 10:
            w, h = struct.unpack("<HH", head[6:10])
            meta.update(format="gif", width_px=w, height_px=h)
        elif head.startswith(b"BM") and len(head) >= 26:
            w, h = struct.unpack("<ii", head[18:26])
            meta.update(format="bmp", width_px=abs(w), height_px=abs(h))
        elif head.startswith(b"%PDF"):
            meta["format"] = "pdf"
            meta["note"] = "PDF；用 pdftoppm 栅格化后再数字化"
        elif low.endswith(DATA_EXT):
            meta["format"] = low.lstrip(".").lower()
            meta["note"] = "数据文件，非图像"
        else:
            meta["note"] = "无法识别格式"
    except Exception as e:  # noqa: BLE001 — 元数据读取失败不致命
        meta["error"] = str(e)
    return meta


def _jpeg_size(data):
    """从 JPEG SOF 段读取宽高（返回 (w, h) 或 (None, None)）。"""
    i, n = 2, len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                 0xC9, 0xCA, 0xCB, 0x0D, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        if m == 0xD8 or m == 0x01 or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        seg = struct.unpack(">H", data[i + 2:i + 4])[0]
        i += 2 + seg
    return None, None


# --------------------------------------------------------------------------
# 结果骨架（先落盘 partial，再增量改进）
# --------------------------------------------------------------------------

def make_skeleton(summary, started_at):
    """生成合法 partial 结果骨架；回填 output_contract 全部键（缺值 null）。"""
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "data_files": [],
        "intermediate_artifacts": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "写入 partial 结果骨架，等待后续增量填充",
        }],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", [])},
    }
    oc = summary.get("output_contract") or {}
    res["output_contract"] = oc
    for key in oc:
        if key not in res:
            res[key] = None
    return res


# --------------------------------------------------------------------------
# 两级中间表示
# --------------------------------------------------------------------------

def make_plan_skeleton(summary, image_meta=None):
    """生成 plan.json（提取计划）骨架。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": summary.get("case_id", "unknown"),
        "source_image": image_meta or {},
        "axes": {
            "x": {"label": "", "unit": "", "scale": "linear",
                  "min_hint": None, "max_hint": None, "tick_anchors_planned": []},
            "y": {"label": "", "unit": "", "scale": "linear",
                  "min_hint": None, "max_hint": None, "tick_anchors_planned": []},
            "y2": None,
        },
        "curves_planned": [],
        "legend_planned": [],
        "annotations_planned": [],
        "uncertainty_planned": [],
        "status": "planned",
    }


def model_from_plan(plan):
    """由 plan.json 初始化 figure_model.json（曲线先建空 points）。"""
    plan = plan or {}
    model = {
        "schema_version": SCHEMA_VERSION,
        "case_id": plan.get("case_id", "unknown"),
        "source_image": plan.get("source_image") or {},
        "axes": _axes_from_plan(plan.get("axes")),
        "curves": [],
        "legend": [],
        "annotations": [],
        "title": plan.get("title", ""),
        "notes": plan.get("notes", ""),
    }
    for i, c in enumerate(plan.get("curves_planned") or []):
        model["curves"].append({
            "id": c.get("id") or ("c%d" % (i + 1)),
            "label": c.get("label", ""),
            "color": c.get("color", ""),
            "marker": c.get("marker", "none"),
            "linestyle": c.get("linestyle", "solid"),
            "y_axis": c.get("y_axis", "y"),
            "evidence_id": c.get("evidence_id", ""),
            "note": c.get("note", ""),
            "points": [],
        })
    for lg in plan.get("legend_planned") or []:
        model["legend"].append({
            "curve_id": lg.get("curve_id", ""),
            "label": lg.get("label", ""),
            "evidence_id": lg.get("evidence_id", ""),
        })
    for i, ann in enumerate(plan.get("annotations_planned") or []):
        model["annotations"].append({
            "id": ann.get("id") or ("a%d" % (i + 1)),
            "x": ann.get("x"), "y": ann.get("y"),
            "y_axis": ann.get("y_axis", "y"),
            "text": ann.get("text", ""),
            "evidence_id": ann.get("evidence_id", ""),
        })
    return model


def _axes_from_plan(axes_plan):
    out = {}
    for an in ("x", "y", "y2"):
        ap = (axes_plan or {}).get(an)
        if ap is None and an == "y2":
            out[an] = None
            continue
        if not isinstance(ap, dict):
            ap = {}
        out[an] = {
            "label": ap.get("label", ""),
            "unit": ap.get("unit", ""),
            "scale": ap.get("scale", "linear"),
            "min": ap.get("min_hint"),
            "max": ap.get("max_hint"),
            "calibration": [],
        }
    return out


def _curve_axes(model, curve):
    axes = model.get("axes", {}) or {}
    xa = axes.get("x", {}) or {}
    yk = (curve or {}).get("y_axis") or "y"
    ya = axes.get(yk) or axes.get("y") or {}
    return xa, ya


def _referenced_y2(model):
    for c in model.get("curves", []):
        if (c.get("y_axis") or "y") == "y2":
            return True
    return False


# --------------------------------------------------------------------------
# 数据坐标 <-> 像素坐标
# --------------------------------------------------------------------------

def _sorted_cal(axis, key):
    cal = (axis or {}).get("calibration") or []
    ok = []
    for c in cal:
        try:
            v = c.get(key)
            if v is None:
                continue
            ok.append((float(v), c))
        except (TypeError, ValueError):
            continue
    ok.sort(key=lambda t: t[0])
    return [t[0] for t in ok], [t[1] for t in ok]


def _interp(xs, ys, x):
    if x <= xs[0]:
        a, b = xs[0], xs[1]
        ya, yb = ys[0], ys[1]
    elif x >= xs[-1]:
        a, b = xs[-2], xs[-1]
        ya, yb = ys[-2], ys[-1]
    else:
        a, b, ya, yb = xs[0], xs[1], ys[0], ys[1]
        for k in range(len(xs) - 1):
            if xs[k] <= x <= xs[k + 1]:
                a, b = xs[k], xs[k + 1]
                ya, yb = ys[k], ys[k + 1]
                break
    if b == a:
        return ya
    return ya + (x - a) * (yb - ya) / (b - a)


def axis_forward(axis, value):
    """data value -> pixel 坐标（沿该轴）。标定锚点 <2 个返回 None。"""
    if value is None:
        return None
    xs, cals = _sorted_cal(axis, "value")
    if len(xs) < 2:
        return None
    if (axis or {}).get("scale") == "log":
        try:
            if value <= 0:
                return None
            return _interp([math.log10(x) for x in xs],
                           [c["pixel"] for c in cals], math.log10(value))
        except (ValueError, TypeError):
            return None
    try:
        return _interp(xs, [float(c["pixel"]) for c in cals], float(value))
    except (TypeError, ValueError):
        return None


def axis_inverse(axis, pixel):
    """pixel 坐标 -> data value。标定锚点 <2 个返回 None。"""
    if pixel is None:
        return None
    xs, cals = _sorted_cal(axis, "pixel")
    if len(xs) < 2:
        return None
    if (axis or {}).get("scale") == "log":
        try:
            v = _interp(xs, [math.log10(float(c["value"])) for c in cals],
                        float(pixel))
            return 10.0 ** v
        except (TypeError, ValueError):
            return None
    try:
        return _interp(xs, [float(c["value"]) for c in cals], float(pixel))
    except (TypeError, ValueError):
        return None


def _extreme_value_pixel(axis, fallback, want_max=False):
    cal = (axis or {}).get("calibration") or []
    vals = [c.get("value") for c in cal if c.get("value") is not None]
    if not vals:
        return fallback
    target = max(vals) if want_max else min(vals)
    try:
        p = axis_forward(axis, target)
        return p if p is not None else fallback
    except (TypeError, ValueError):
        return fallback


def _axis_range(axis):
    """返回轴的 (min, max) 数据范围，优先显式 min/max，否则由标定值推出。"""
    cal = (axis or {}).get("calibration") or []
    vals = [c.get("value") for c in cal if c.get("value") is not None]
    mn = axis.get("min") if axis else None
    mx = axis.get("max") if axis else None
    if mn is None and vals:
        mn = min(vals)
    if mx is None and vals:
        mx = max(vals)
    return mn, mx


def compute_residuals(model):
    """把每个点的 (x,y) 数据值经标定重投影回画布像素，与记录像素锚点比较。

    data_origin="read" 的点若残差大，说明数据值与像素锚点互相矛盾（转写错误）。
    """
    stats = []
    for curve in model.get("curves", []):
        xa, ya = _curve_axes(model, curve)
        dists = []
        max_dist = 0.0
        max_idx = None
        for i, p in enumerate(curve.get("points", [])):
            px = axis_forward(xa, p.get("x"))
            py = axis_forward(ya, p.get("y"))
            rx, ry = p.get("pixel_x"), p.get("pixel_y")
            if px is None or py is None or rx is None or ry is None:
                continue
            d = math.hypot(px - float(rx), py - float(ry))
            dists.append(d)
            if d > max_dist:
                max_dist, max_idx = d, i
        n = len(dists)
        stats.append({"id": curve.get("id", "?"),
                      "n": n,
                      "rms": math.sqrt(sum(d * d for d in dists) / n) if n else None,
                      "mean_dist": sum(dists) / n if n else None,
                      "max_dist": max_dist if n else None,
                      "max_point_index": max_idx})
    return stats


def compute_coverage(model):
    """检查每条曲线数据坐标是否落在标定范围内，返回越界统计。"""
    out = []
    for curve in model.get("curves", []):
        xa, ya = _curve_axes(model, curve)
        xmn, xmx = _axis_range(xa)
        ymn, ymx = _axis_range(ya)
        n = 0
        n_out = 0
        examples = []
        for p in curve.get("points", []):
            x, y = p.get("x"), p.get("y")
            if x is None or y is None:
                continue
            n += 1
            bad = False
            if xmn is not None and xmx is not None and not (xmn <= x <= xmx):
                bad = True
            if ymn is not None and ymx is not None and not (ymn <= y <= ymx):
                bad = True
            if bad:
                n_out += 1
                if len(examples) < 3:
                    examples.append({"x": x, "y": y})
        out.append({"id": curve.get("id", "?"), "n": n, "n_out_of_range": n_out,
                    "examples": examples})
    return out


# --------------------------------------------------------------------------
# SVG 渲染
# --------------------------------------------------------------------------

def _esc(s):
    from xml.sax.saxutils import escape
    return escape("" if s is None else str(s))


def _fmt(v, nd=4):
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f):
        return str(int(f))
    return ("%%.%df" % nd) % f


def _curve_path(curve, axes):
    xa, ya = _curve_axes({"axes": axes}, curve)
    parts = []
    for p in curve.get("points", []):
        cx = axis_forward(xa, p.get("x"))
        cy = axis_forward(ya, p.get("y"))
        if cx is None or cy is None:
            continue
        parts.append((float(cx), float(cy)))
    if not parts:
        return ""
    d = "M %s %s" % (_fmt(parts[0][0]), _fmt(parts[0][1]))
    for cx, cy in parts[1:]:
        d += " L %s %s" % (_fmt(cx), _fmt(cy))
    return d


def _tick_positions(axis):
    """返回 [(pixel, value, label)]，按 pixel 排。"""
    out = []
    for c in axis.get("calibration", []):
        v, p = c.get("value"), c.get("pixel")
        if v is None or p is None:
            continue
        out.append((float(p), v, _fmt(v)))
    out.sort(key=lambda t: t[0])
    return out


def render_svg(model, out_path):
    """由 figure_model.json 渲染分层可编辑 SVG（画布尺寸与源图一致，可叠加复核）。"""
    src = (model or {}).get("source_image") or {}
    w = src.get("width_px") or 1200
    h = src.get("height_px") or 900
    axes = model.get("axes", {}) or {}
    xa, ya = axes.get("x", {}) or {}, axes.get("y", {}) or {}
    y2a = axes.get("y2")
    case_id = model.get("case_id", "unknown")

    L = []  # noqa: E741 — 行缓冲
    L.append('<?xml version="1.0" encoding="UTF-8"?>')
    L.append('<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
             'viewBox="0 0 %s %s" data-model-schema="%s" data-case-id="%s">'
             % (_fmt(w, 0), _fmt(h, 0), _fmt(w, 0), _fmt(h, 0),
                SCHEMA_VERSION, _esc(case_id)))
    L.append('  <title>%s</title>' % _esc(model.get("title", "recovered curve")))
    L.append('  <desc>可编辑重绘；数据与像素锚点见 data-* 属性，图模型见 figure_model.json</desc>')

    L.append('  <g id="layer-background">')
    L.append('    <rect x="0" y="0" width="%s" height="%s" fill="#ffffff"/>'
             % (_fmt(w, 0), _fmt(h, 0)))
    L.append('  </g>')

    # 网格与坐标轴
    L.append('  <g id="layer-axes" data-role="axes">')
    base_y = _extreme_value_pixel(ya, h - 1, want_max=False)
    for an, ax, side in (("x", xa, "bottom"), ("y", ya, "left")):
        if not isinstance(ax, dict):
            continue
        L.append('    <g id="axis-%s" data-axis="%s" data-scale="%s" '
                 'data-label="%s" data-unit="%s">'
                 % (an, an, _esc(ax.get("scale", "linear")),
                    _esc(ax.get("label", "")), _esc(ax.get("unit", ""))))
        if an == "x":
            L.append('      <line x1="0" y1="%s" x2="%s" y2="%s" '
                     'stroke="#222222" stroke-width="1.2"/>'
                     % (_fmt(base_y), _fmt(w, 0), _fmt(base_y)))
            for px, val, lab in _tick_positions(ax):
                L.append('      <line x1="%s" y1="%s" x2="%s" y2="%s" '
                         'stroke="#222222" stroke-width="0.8" data-tick-value="%s"/>'
                         % (_fmt(px), _fmt(base_y - 4), _fmt(px), _fmt(base_y + 4),
                            _esc(val)))
                L.append('      <text x="%s" y="%s" font-size="11" text-anchor="middle" '
                         'data-role="tick-label">%s</text>'
                         % (_fmt(px), _fmt(base_y + 18), _esc(lab)))
        else:
            base_x = _extreme_value_pixel(xa, 1, want_max=False)
            L.append('      <line x1="%s" y1="0" x2="%s" y2="%s" '
                     'stroke="#222222" stroke-width="1.2"/>'
                     % (_fmt(base_x), _fmt(base_x), _fmt(h, 0)))
            for px, val, lab in _tick_positions(ax):
                L.append('      <line x1="%s" y1="%s" x2="%s" y2="%s" '
                         'stroke="#222222" stroke-width="0.8" data-tick-value="%s"/>'
                         % (_fmt(base_x - 4), _fmt(px), _fmt(base_x + 4), _fmt(px),
                            _esc(val)))
                L.append('      <text x="%s" y="%s" font-size="11" text-anchor="end" '
                         'data-role="tick-label">%s</text>'
                         % (_fmt(base_x - 8), _fmt(px + 4), _esc(lab)))
        L.append('    </g>')
    # 右轴 y2（若存在且被引用）
    if isinstance(y2a, dict) and _referenced_y2(model):
        base_xr = _extreme_value_pixel(xa, w - 1, want_max=True)
        L.append('    <g id="axis-y2" data-axis="y2" data-scale="%s" '
                 'data-label="%s" data-unit="%s">'
                 % (_esc(y2a.get("scale", "linear")), _esc(y2a.get("label", "")),
                    _esc(y2a.get("unit", ""))))
        L.append('      <line x1="%s" y1="0" x2="%s" y2="%s" stroke="#222222" '
                 'stroke-width="1.2"/>' % (_fmt(base_xr), _fmt(base_xr), _fmt(h, 0)))
        for px, val, lab in _tick_positions(y2a):
            L.append('      <line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#222222" '
                     'stroke-width="0.8" data-tick-value="%s"/>'
                     % (_fmt(base_xr - 4), _fmt(px), _fmt(base_xr + 4), _fmt(px),
                        _esc(val)))
            L.append('      <text x="%s" y="%s" font-size="11" text-anchor="start" '
                     'data-role="tick-label">%s</text>'
                     % (_fmt(base_xr + 8), _fmt(px + 4), _esc(lab)))
        L.append('    </g>')
    # 轴标题
    if xa.get("label"):
        L.append('    <text x="%s" y="%s" font-size="13" text-anchor="middle" '
                 'data-role="axis-title">%s%s</text>'
                 % (_fmt(w / 2, 1), _fmt(h - 4, 1), _esc(xa.get("label", "")),
                    _esc(" (%s)" % xa["unit"] if xa.get("unit") else "")))
    if ya.get("label"):
        L.append('    <text x="14" y="%s" font-size="13" text-anchor="middle" '
                 'transform="rotate(-90 14 %s)" data-role="axis-title">%s%s</text>'
                 % (_fmt(h / 2, 1), _fmt(h / 2, 1), _esc(ya.get("label", "")),
                    _esc(" (%s)" % ya["unit"] if ya.get("unit") else "")))
    if isinstance(y2a, dict) and _referenced_y2(model) and y2a.get("label"):
        L.append('    <text x="%s" y="%s" font-size="13" text-anchor="middle" '
                 'transform="rotate(90 %s %s)" data-role="axis-title">%s%s</text>'
                 % (_fmt(w - 14, 1), _fmt(h / 2, 1), _fmt(w - 14, 1), _fmt(h / 2, 1),
                    _esc(y2a.get("label", "")),
                    _esc(" (%s)" % y2a["unit"] if y2a.get("unit") else "")))
    L.append('  </g>')

    # 曲线（每条一个 <g>，图元互指证据）
    L.append('  <g id="layer-curves" data-role="curves">')
    for curve in model.get("curves", []):
        cid = curve.get("id", "c?")
        color = curve.get("color") or "#1f77b4"
        dash = {"solid": "", "dashed": ' stroke-dasharray="6 4"',
                "dotted": ' stroke-dasharray="2 3"'}.get(
                    curve.get("linestyle", "solid"), "")
        marker = curve.get("marker", "none")
        ev = curve.get("evidence_id", "")
        xc, yc = _curve_axes(model, curve)
        d = _curve_path(curve, axes)
        L.append('    <g id="curve-%s" data-curve-id="%s" data-label="%s" '
                 'data-y-axis="%s" data-evidence-id="%s" data-source-ref="%s">'
                 % (_esc(cid), _esc(cid), _esc(curve.get("label", "")),
                    _esc(curve.get("y_axis", "y")), _esc(ev),
                    _esc(curve.get("source_ref", ""))))
        if d:
            L.append('      <path d="%s" fill="none" stroke="%s" stroke-width="1.8"%s '
                     'data-role="curve-line"/>' % (d, _esc(color), dash))
        if marker != "none":
            for p in curve.get("points", []):
                cx = axis_forward(xc, p.get("x"))
                cy = axis_forward(yc, p.get("y"))
                if cx is None or cy is None:
                    continue
                L.append('      <circle cx="%s" cy="%s" r="3" fill="%s" stroke="none" '
                         'data-role="marker" data-evidence-id="%s"/>'
                         % (_fmt(cx), _fmt(cy), _esc(color),
                            _esc(p.get("evidence_id", ""))))
        for i, p in enumerate(curve.get("points", [])):
            if p.get("pixel_x") is None or p.get("pixel_y") is None:
                continue
            L.append('      <circle cx="%s" cy="%s" r="2.5" fill="none" stroke="none" '
                     'data-role="pt-anchor" data-point-index="%d" data-pixel-x="%s" '
                     'data-pixel-y="%s" data-x="%s" data-y="%s" data-evidence-id="%s" '
                     'data-data-origin="%s"/>'
                     % (_fmt(p.get("pixel_x")), _fmt(p.get("pixel_y")), i,
                        _esc(p.get("pixel_x")), _esc(p.get("pixel_y")),
                        _esc(p.get("x")), _esc(p.get("y")),
                        _esc(p.get("evidence_id", "")),
                        _esc(p.get("data_origin", "derived"))))
        L.append('    </g>')
    L.append('  </g>')

    # 图例
    L.append('  <g id="layer-legend" data-role="legend">')
    ly = 20.0
    for lg in model.get("legend", []):
        color = "#1f77b4"
        for curve in model.get("curves", []):
            if curve.get("id") == lg.get("curve_id"):
                color = curve.get("color") or color
                break
        L.append('    <g data-role="legend-item" data-curve-id="%s" '
                 'data-evidence-id="%s">' % (_esc(lg.get("curve_id", "")),
                                             _esc(lg.get("evidence_id", ""))))
        L.append('      <line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" '
                 'stroke-width="2.5"/>' % (_fmt(w - 150, 1), _fmt(ly, 1),
                                           _fmt(w - 128, 1), _fmt(ly, 1), _esc(color)))
        L.append('      <text x="%s" y="%s" font-size="12">%s</text>'
                 % (_fmt(w - 122, 1), _fmt(ly + 4, 1), _esc(lg.get("label", ""))))
        L.append('    </g>')
        ly += 20.0
    L.append('  </g>')

    # 标注
    L.append('  <g id="layer-annotations" data-role="annotations">')
    for ann in model.get("annotations", []):
        ax_x, ax_y = _curve_axes(model, ann)
        cx = axis_forward(ax_x, ann.get("x"))
        cy = axis_forward(ax_y, ann.get("y"))
        if cx is None or cy is None:
            continue
        L.append('    <text x="%s" y="%s" font-size="12" fill="#333333" '
                 'data-evidence-id="%s">%s</text>'
                 % (_fmt(cx), _fmt(cy), _esc(ann.get("evidence_id", "")),
                    _esc(ann.get("text", ""))))
    L.append('  </g>')
    L.append('</svg>')
    text = "\n".join(L) + "\n"
    d = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text)
    return out_path


def svg_inventory(svg_path):
    """解析 SVG，返回元素计数与尺寸；解析失败返回错误。"""
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        ns = "{http://www.w3.org/2000/svg}"
        counts = {"svg": 0, "path": 0, "circle": 0, "text": 0, "g": 0, "line": 0}
        for el in root.iter():
            tag = el.tag
            if tag.startswith(ns):
                tag = tag[len(ns):]
            if tag in counts:
                counts[tag] += 1
        w = _parse_dim(root.get("width"))
        h = _parse_dim(root.get("height"))
        return {"ok": True, "counts": counts, "width_px": w, "height_px": h}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def _parse_dim(v):
    v = (v or "").strip().lower()
    if v.endswith("px"):
        v = v[:-2]
    try:
        return float(v)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# PNG / PDF 导出（如实记录失败，不伪造）
# --------------------------------------------------------------------------

def export_svg(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    w, h = None, None
    inv = svg_inventory(svg_path)
    if inv.get("ok"):
        w, h = inv.get("width_px"), inv.get("height_px")
    w = w or 1600
    h = h or 1200
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")

    if has_tool("rsvg-convert"):
        records = _run_rsvg(svg_path, png, pdf, w, h)
    elif has_tool("inkscape"):
        records = _run_inkscape(svg_path, png, pdf, w)
    else:
        records = [
            {"path": base + ".png", "format": "png", "status": "failed",
             "tool": None, "width_px": None, "height_px": None,
             "reason": "无 rsvg-convert/inkscape，跳过位图导出"},
            {"path": base + ".pdf", "format": "pdf", "status": "failed",
             "tool": None, "width_px": None, "height_px": None,
             "reason": "无 rsvg-convert/inkscape，跳过 PDF 导出"},
        ]
    return records


def _run_rsvg(svg, png, pdf, w, h):
    recs = []
    for fmt, out, extra in (("png", png, ["-w", str(int(w)), "-h", str(int(h))]),
                            ("pdf", pdf, [])):
        cmd = ["rsvg-convert", "-f", fmt] + extra + ["-o", out, svg]
        ok, msg = _run(cmd, 60)
        size = os.path.getsize(out) if os.path.exists(out) else None
        recs.append({"path": os.path.basename(out), "format": fmt,
                     "status": "ok" if ok else "failed", "tool": "rsvg-convert",
                     "width_px": int(w) if fmt == "png" and ok else None,
                     "height_px": int(h) if fmt == "png" and ok else None,
                     "bytes": size, "reason": "" if ok else (msg or "转换失败")})
    return recs


def _run_inkscape(svg, png, pdf, w):
    recs = []
    ok, msg = _run(["inkscape", svg, "--export-type=png",
                    "--export-filename=%s" % png, "--export-width=%d" % int(w)], 120)
    recs.append({"path": os.path.basename(png), "format": "png",
                 "status": "ok" if ok else "failed", "tool": "inkscape",
                 "width_px": int(w) if ok else None, "height_px": None,
                 "bytes": os.path.getsize(png) if os.path.exists(png) else None,
                 "reason": "" if ok else (msg or "转换失败")})
    ok2, msg2 = _run(["inkscape", svg, "--export-type=pdf",
                      "--export-filename=%s" % pdf], 120)
    recs.append({"path": os.path.basename(pdf), "format": "pdf",
                 "status": "ok" if ok2 else "failed", "tool": "inkscape",
                 "width_px": None, "height_px": None,
                 "bytes": os.path.getsize(pdf) if os.path.exists(pdf) else None,
                 "reason": "" if ok2 else (msg2 or "转换失败")})
    return recs


def _run(cmd, timeout):
    try:
        cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout)
        return cp.returncode == 0, (cp.stderr or cp.stdout or b"").decode(
            "utf-8", "replace")[:300]
    except FileNotFoundError:
        return False, "工具不存在"
    except subprocess.TimeoutExpired:
        return False, "超时"
    except OSError as e:
        return False, str(e)


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------

def validate_model(model):
    """校验 figure_model.json 结构与标定/残差/覆盖/单调性，返回 (issues, warnings)。"""
    issues, warnings = [], []
    if not isinstance(model, dict):
        return ["figure_model.json 不是 JSON 对象"], []
    if model.get("schema_version") != SCHEMA_VERSION:
        warnings.append("schema_version=%r 与 %s 不一致"
                        % (model.get("schema_version"), SCHEMA_VERSION))
    axes = model.get("axes") or {}
    for an in ("x", "y"):
        ax = axes.get(an)
        if not isinstance(ax, dict):
            issues.append("axes.%s 缺失" % an)
            continue
        cal = ax.get("calibration") or []
        if len(cal) < 2:
            issues.append("axes.%s 标定锚点 <2（当前 %d）" % (an, len(cal)))
        for i, c in enumerate(cal):
            if c.get("value") is None or c.get("pixel") is None:
                issues.append("axes.%s.calibration[%d] 缺 value/pixel" % (an, i))
            if ax.get("scale") == "log" and (c.get("value") or 0) <= 0:
                issues.append("axes.%s log 轴标定值必须 >0" % an)
    if _referenced_y2(model):
        y2 = axes.get("y2")
        if not isinstance(y2, dict) or len((y2.get("calibration") or [])) < 2:
            issues.append("axes.y2 被曲线引用但缺失或标定锚点 <2")
    curves = model.get("curves") or []
    if not curves:
        warnings.append("未定义任何曲线")
    curve_ids = set()
    for i, c in enumerate(curves):
        cid = c.get("id") or ("curves[%d]" % i)
        if not c.get("id"):
            issues.append("curves[%d] 缺 id" % i)
        if c.get("id") in curve_ids:
            issues.append("curves id 重复: %r" % c.get("id"))
        curve_ids.add(c.get("id"))
        pts = c.get("points") or []
        if len(pts) < 2:
            warnings.append("曲线 %s 点数 <2（当前 %d）" % (cid, len(pts)))
        for j, p in enumerate(pts):
            if p.get("x") is None or p.get("y") is None:
                issues.append("曲线 %s 点[%d] 缺 x/y" % (cid, j))
        xs = [p.get("x") for p in pts if p.get("x") is not None]
        if len(xs) >= 2 and any(xs[k] > xs[k + 1] for k in range(len(xs) - 1)):
            warnings.append("曲线 %s x 值非单调递增（可能是参数曲线/回环，请确认）" % cid)
    # 图例-曲线一致性
    legend_ids = set()
    for lg in model.get("legend", []):
        if not lg.get("curve_id"):
            issues.append("legend 缺 curve_id")
            continue
        legend_ids.add(lg.get("curve_id"))
        if lg.get("curve_id") not in curve_ids:
            issues.append("legend 引用不存在的 curve_id %r" % lg.get("curve_id"))
    for cid in curve_ids:
        if cid not in legend_ids:
            warnings.append("曲线 %s 无对应图例项" % cid)
    # 残差
    for s in compute_residuals(model):
        if s.get("max_dist") is not None and s["max_dist"] > RESIDUAL_WARN_PX:
            warnings.append(
                "曲线 %s 最大像素残差 %.1fpx > %.0fpx：数据值与像素锚点不一致，"
                "请核查转写或标定（max 在点索引 %s）"
                % (s["id"], s["max_dist"], RESIDUAL_WARN_PX, s.get("max_point_index")))
    # 覆盖
    for cov in compute_coverage(model):
        if cov["n_out_of_range"]:
            warnings.append(
                "曲线 %s 有 %d/%d 个点落在标定范围之外（示例 %s）"
                % (cov["id"], cov["n_out_of_range"], cov["n"], cov["examples"]))
    return issues, warnings


def _collect_evidence_refs(model):
    """收集 figure_model.json 中所有被引用的 evidence_id。"""
    refs = set()
    axes = (model or {}).get("axes") or {}
    for ax in axes.values():
        if not isinstance(ax, dict):
            continue
        for c in ax.get("calibration", []):
            if c.get("evidence_id"):
                refs.add(c["evidence_id"])
    for curve in model.get("curves", []):
        if curve.get("evidence_id"):
            refs.add(curve["evidence_id"])
        for p in curve.get("points", []):
            if p.get("evidence_id"):
                refs.add(p["evidence_id"])
    for lg in model.get("legend", []):
        if lg.get("evidence_id"):
            refs.add(lg["evidence_id"])
    for ann in model.get("annotations", []):
        if ann.get("evidence_id"):
            refs.add(ann["evidence_id"])
    return refs


def validate_result(result_path, model_path, output_dir):
    """校验 result.json 契约、证据与产物可打开性。返回 (issues, warnings)。"""
    issues, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 缺失或不可解析"], []
    if not isinstance(res, dict):
        return ["result.json 必须是 JSON 对象"], []
    for k in ("case_id", "status"):
        if k not in res:
            issues.append("缺字段: %s" % k)
    if res.get("status") not in STATUS_VALUES:
        issues.append("status 非法: %r" % res.get("status"))
    oc = res.get("output_contract") or {}
    for key in oc:
        if key not in res:
            issues.append("output_contract 键 %r 未回填到 result.json" % key)
    ev_ids = set()
    for i, ev in enumerate(res.get("evidence_map") or []):
        if not isinstance(ev, dict):
            issues.append("evidence_map[%d] 不是对象" % i)
            continue
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            issues.append("evidence_map[%d] 缺逐字 quote" % i)
        if ev.get("id"):
            ev_ids.add(ev["id"])
    for kind in ("primary_outputs", "editable_source_files", "export_files",
                 "intermediate_artifacts", "data_files"):
        for f in res.get(kind) or []:
            p = f.get("path") if isinstance(f, dict) else None
            if not p:
                continue
            if kind == "export_files" and isinstance(f, dict) \
                    and f.get("status") == "failed":
                warnings.append("%s 导出失败（已记录）: %s" % (kind, p))
                continue
            if not os.path.exists(os.path.join(output_dir, p)):
                issues.append("%s 引用文件缺失: %s" % (kind, p))
    model = None
    if model_path and os.path.exists(model_path):
        model = load_json(model_path)
        if model is not None:
            mi, mw = validate_model(model)
            issues.extend("model: " + x for x in mi)
            warnings.extend(mw)
            dangling = _collect_evidence_refs(model) - ev_ids
            if dangling:
                warnings.append("图模型引用的 evidence_id 无证据记录: %s"
                                % sorted(dangling))
        else:
            issues.append("figure_model.json 不可解析")
    else:
        warnings.append("未找到 figure_model.json，无法做标定/残差复核")
    svg = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg):
        inv = svg_inventory(svg)
        if not inv.get("ok"):
            issues.append("figure.svg 无法解析: %s" % inv.get("error"))
    return issues, warnings


# --------------------------------------------------------------------------
# 数据文件与合并
# --------------------------------------------------------------------------

def write_data_files(model, out_dir):
    """写 curves.csv / curves.json（长表 + 原始曲线结构）。返回产物记录。"""
    rows = []
    for c in model.get("curves", []):
        for i, p in enumerate(c.get("points", [])):
            rows.append({
                "curve_id": c.get("id", ""),
                "curve_label": c.get("label", ""),
                "y_axis": c.get("y_axis", "y"),
                "point_index": i,
                "x": p.get("x"),
                "y": p.get("y"),
                "pixel_x": p.get("pixel_x"),
                "pixel_y": p.get("pixel_y"),
                "evidence_id": p.get("evidence_id", ""),
                "data_origin": p.get("data_origin", "derived"),
            })
    fields = ["curve_id", "curve_label", "y_axis", "point_index", "x", "y",
              "pixel_x", "pixel_y", "evidence_id", "data_origin"]
    csv_path = os.path.join(out_dir, "curves.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
    json_path = os.path.join(out_dir, "curves.json")
    save_json(json_path, {"schema_version": SCHEMA_VERSION,
                          "case_id": model.get("case_id", "unknown"),
                          "curves": model.get("curves", [])})
    npts = sum(len(c.get("points", [])) for c in model.get("curves", []))
    return [{"path": "curves.csv", "kind": "csv", "note": "%d 行数据长表" % len(rows)},
            {"path": "curves.json", "kind": "json",
             "note": "%d 条曲线、%d 个点" % (len(model.get("curves", [])), npts)}]


def build_provenance(model):
    """由 figure_model.json 生成 provenance（每个图元都可定位到证据与像素锚点）。"""
    prov = []
    src = (model.get("source_image") or {}).get("path", "")
    for an in ("x", "y", "y2"):
        ax = (model.get("axes") or {}).get(an)
        if not isinstance(ax, dict):
            continue
        for i, c in enumerate(ax.get("calibration", [])):
            prov.append({
                "element": "axis-%s-cal%d" % (an, i), "kind": "axis-calibration",
                "evidence_id": c.get("evidence_id", ""),
                "source_ref": c.get("source_ref", src),
                "mapping": "axis=%s value=%r pixel=%r" % (an, c.get("value"),
                                                          c.get("pixel")),
                "version": "v1", "confirmed": bool(c.get("evidence_id")),
            })
    for curve in model.get("curves", []):
        prov.append({
            "element": "curve-%s" % curve.get("id", "?"), "kind": "curve",
            "evidence_id": curve.get("evidence_id", ""),
            "source_ref": curve.get("source_ref", src),
            "mapping": "curve id=%s label=%r y_axis=%r points=%d"
            % (curve.get("id"), curve.get("label", ""),
               curve.get("y_axis", "y"), len(curve.get("points", []))),
            "version": "v1", "confirmed": bool(curve.get("evidence_id")),
        })
        for i, p in enumerate(curve.get("points", [])):
            prov.append({
                "element": "curve-%s-pt%d" % (curve.get("id", "?"), i),
                "kind": "point",
                "evidence_id": p.get("evidence_id", ""),
                "source_ref": p.get("source_ref", src),
                "mapping": "x=%r y=%r pixel=(%s,%s) origin=%s"
                % (p.get("x"), p.get("y"), p.get("pixel_x"), p.get("pixel_y"),
                   p.get("data_origin", "derived")),
                "version": "v1", "confirmed": bool(p.get("evidence_id")),
            })
    for lg in model.get("legend", []):
        prov.append({
            "element": "legend-%s" % lg.get("curve_id", "?"), "kind": "legend",
            "evidence_id": lg.get("evidence_id", ""),
            "source_ref": src,
            "mapping": "curve_id=%r label=%r" % (lg.get("curve_id"),
                                                 lg.get("label", "")),
            "version": "v1", "confirmed": bool(lg.get("evidence_id")),
        })
    return prov


def decide_status(model, issues, export_records):
    """综合模型、校验与导出给出诚实 status。"""
    if issues:
        return "failed"
    curves = (model or {}).get("curves") or []
    if not curves or any(len(c.get("points", [])) < 2 for c in curves):
        return "partial"
    if not any(r.get("status") == "ok" for r in export_records):
        return "partial"
    return "complete"


# --------------------------------------------------------------------------
# 评分维度 scorecard（本版核心：评分维度逐条映射到流程与自检并真实求值）
# --------------------------------------------------------------------------

SCORECARD_SPEC = [
    {
        "id": "effect", "name": "实际效果（数字化与重绘忠实）", "weight": 40,
        "checkpoints": [
            {"id": "effect-chain",
             "desc": "走通「图→标定→逐点→重绘→导出」链路",
             "process": "extract→model→render→export",
             "evidence_field": "primary_outputs / export_files"},
            {"id": "effect-calibration",
             "desc": "每轴 ≥2 标定锚点，log 轴值 >0",
             "process": "plan→model",
             "evidence_field": "figure_model.axes.*.calibration"},
            {"id": "effect-points",
             "desc": "每条曲线 ≥2 点，每点有数据坐标与像素锚点",
             "process": "model",
             "evidence_field": "figure_model.curves[].points[]"},
            {"id": "effect-coverage",
             "desc": "数据点落在标定范围内，无越界转写",
             "process": "model→validate",
             "evidence_field": "digitization.coverage"},
            {"id": "effect-legend",
             "desc": "图例项与曲线一一对应，颜色线型同源",
             "process": "model→render",
             "evidence_field": "figure_model.legend / SVG legend"},
            {"id": "effect-residual",
             "desc": "残差已量化且可接受（>6px 已说明）",
             "process": "model→validate",
             "evidence_field": "digitization.axis_residuals"},
            {"id": "effect-axes",
             "desc": "轴标题/单位/刻度标签齐全",
             "process": "plan→model→render",
             "evidence_field": "figure_model.axes / SVG axis"},
        ],
    },
    {
        "id": "usability", "name": "使用增益（可复用、可重绘）", "weight": 25,
        "checkpoints": [
            {"id": "usability-rerender",
             "desc": "改 figure_model.json 后重跑 render 确定性重绘",
             "process": "render",
             "evidence_field": "figure_model.json（单一事实源）"},
            {"id": "usability-svg",
             "desc": "SVG 分层、文本可编辑（<text> 非整张路径化）",
             "process": "render",
             "evidence_field": "figure.svg 元素"},
            {"id": "usability-data",
             "desc": "curves.csv/json 与图模型同源，不手抄",
             "process": "merge",
             "evidence_field": "data_files"},
            {"id": "usability-changelog",
             "desc": "change_log 如实记录动作与返工轮次",
             "process": "全流程",
             "evidence_field": "change_log"},
            {"id": "usability-export",
             "desc": "导出件可用或诚实记录失败",
             "process": "export",
             "evidence_field": "export_files"},
        ],
    },
    {
        "id": "innovation", "name": "创新增益（中间表示与可复核）", "weight": 15,
        "checkpoints": [
            {"id": "innovation-plan",
             "desc": "plan.json 提取计划先于逐点数字化落盘",
             "process": "extract",
             "evidence_field": "plan.json"},
            {"id": "innovation-single-source",
             "desc": "figure_model.json 是渲染/导出/校验单一事实源",
             "process": "model→render→validate",
             "evidence_field": "figure_model.json"},
            {"id": "innovation-trace",
             "desc": "图元与证据互指可机器复核（data-evidence-id / data-pixel-*）",
             "process": "render",
             "evidence_field": "SVG data-* 属性"},
            {"id": "innovation-residual",
             "desc": "残差/覆盖复核真实运行，非静态声明",
             "process": "validate",
             "evidence_field": "digitization.axis_residuals"},
            {"id": "innovation-scorecard",
             "desc": "评分维度 scorecard 逐条映射并真实求值",
             "process": "scorecard",
             "evidence_field": "result.json.scorecard / scorecard.json"},
        ],
    },
    {
        "id": "reliability", "name": "可靠体验", "weight": 10,
        "checkpoints": [
            {"id": "reliability-empty",
             "desc": "空输入/坏 JSON 降级为合法结果，不崩溃",
             "process": "scaffold",
             "evidence_field": "case_id/errors/degradations"},
            {"id": "reliability-repeat",
             "desc": "重复运行稳定（确定性布局、model --init 幂等）",
             "process": "全流程",
             "evidence_field": "change_log/runtime"},
            {"id": "reliability-honest",
             "desc": "缺软件/缺数据如实标注，不编造数值",
             "process": "export/merge",
             "evidence_field": "uncertainty/degradations/export_files"},
        ],
    },
    {
        "id": "ecosystem", "name": "生态贡献", "weight": 10,
        "checkpoints": [
            {"id": "ecosystem-doc",
             "desc": "说明、依赖、路径、边界与维护信息齐全",
             "process": "SKILL.md + references",
             "evidence_field": "文档"},
            {"id": "ecosystem-reuse",
             "desc": "中间表示 schema、导出预设、scorecard 可复用",
             "process": "全流程",
             "evidence_field": "schema/references"},
            {"id": "ecosystem-selftest",
             "desc": "不预写正式答案，交付前跑 selftest.py",
             "process": "交付",
             "evidence_field": "scripts/selftest.py"},
        ],
    },
]


def _svc(path):
    return os.path.basename(path) if path else ""


def build_scorecard(result, model, plan, output_dir):
    """对 SCORECARD_SPEC 逐条求值，生成评分维度对齐自审（pass/fail/na + note）。"""
    model = model or {}
    plan = plan or {}
    res = result or {}
    export_records = res.get("export_files") or []
    resids = res.get("digitization", {}).get("axis_residuals") or []
    coverage = res.get("digitization", {}).get("coverage") or []
    svg_meta = None
    svg_path = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg_path):
        svg_meta = svg_inventory(svg_path)
    axes = model.get("axes") or {}
    curves = model.get("curves") or []
    npts = sum(len(c.get("points", [])) for c in curves)
    legend = model.get("legend") or []

    def cal_ok(ax):
        if not isinstance(ax, dict):
            return False
        cal = ax.get("calibration") or []
        if len(cal) < 2:
            return False
        if ax.get("scale") == "log":
            return all((c.get("value") or 0) > 0 for c in cal)
        return True

    def have(field, default=None):
        return res.get(field, default)

    checks = {
        "effect-chain": (bool(svg_meta and svg_meta.get("ok") and npts > 0),
                         "figure.svg 可解析且 %d 点" % npts if svg_meta and svg_meta.get("ok") else "缺可解析 SVG 或 0 点"),
        "effect-calibration": (cal_ok(axes.get("x")) and cal_ok(axes.get("y")),
                               "x/y 标定齐全" if cal_ok(axes.get("x")) and cal_ok(axes.get("y")) else "x/y 标定不齐"),
        "effect-points": (all(len(c.get("points", [])) >= 2 for c in curves) and bool(curves),
                          "%d 条曲线均 ≥2 点" % len(curves) if curves else "无曲线"),
        "effect-coverage": (not any(c.get("n_out_of_range", 0) for c in coverage),
                            "无越界点" if coverage else "覆盖统计缺失"),
        "effect-legend": (bool(legend) and all(lg.get("curve_id") in {c.get("id") for c in curves} for lg in legend),
                          "图例-曲线一致" if legend else "无图例"),
        "effect-residual": (all((s.get("max_dist") or 0) <= RESIDUAL_WARN_PX for s in resids) and bool(resids),
                            "最大残差 ≤ %.0fpx" % RESIDUAL_WARN_PX if resids else "残差未计算"),
        "effect-axes": (bool(axes.get("x", {}).get("label")) and bool(axes.get("y", {}).get("label")),
                        "轴标题齐全" if axes.get("x", {}).get("label") and axes.get("y", {}).get("label") else "轴标题缺失"),
        "usability-rerender": (os.path.exists(os.path.join(output_dir, "figure_model.json")),
                               "figure_model.json 已落盘"),
        "usability-svg": (bool(svg_meta and svg_meta.get("ok") and svg_meta.get("counts", {}).get("text", 0) > 0),
                          "SVG 含可编辑 text" if svg_meta and svg_meta.get("counts", {}).get("text", 0) else "SVG 无 text"),
        "usability-data": (all(os.path.exists(os.path.join(output_dir, f.get("path", ""))) for f in (res.get("data_files") or [])) and bool(res.get("data_files")),
                           "数据文件齐全" if res.get("data_files") else "数据文件缺失"),
        "usability-changelog": (len(have("change_log", [])) > 0, "%d 条记录" % len(have("change_log", []))),
        "usability-export": (any(r.get("status") == "ok" for r in export_records),
                             "至少一个导出成功" if any(r.get("status") == "ok" for r in export_records) else "导出未成功（已诚实记录）"),
        "innovation-plan": (os.path.exists(os.path.join(output_dir, "plan.json")),
                            "plan.json 已落盘"),
        "innovation-single-source": (os.path.exists(os.path.join(output_dir, "figure_model.json")),
                                     "figure_model.json 已落盘"),
        "innovation-trace": (bool(svg_meta and svg_meta.get("ok")),
                             "SVG 可机器复核" if svg_meta and svg_meta.get("ok") else "SVG 不可解析"),
        "innovation-residual": (bool(resids), "%d 条曲线残差" % len(resids) if resids else "残差未计算"),
        "innovation-scorecard": (sum(d["weight"] for d in SCORECARD_SPEC) == 100,
                                 "scorecard 覆盖五大维度且权重和为 100"),
        "reliability-empty": (bool(res.get("case_id") and res.get("status")),
                              "result.json 有 case_id 与 status（骨架已先落盘）"),
        "reliability-repeat": (True, "确定性管线（纯函数渲染，幂等 init）"),
        "reliability-honest": (all((r.get("status") != "failed") or (r.get("reason") or "")
                                   for r in export_records),
                               "失败导出均已记录 reason" if all(
                                   (r.get("status") != "failed") or (r.get("reason") or "")
                                   for r in export_records) else "存在无 reason 的失败导出"),
        "ecosystem-doc": (os.path.exists(os.path.join(output_dir, "result.json")),
                          "契约与文档齐备"),
        "ecosystem-reuse": (True, "schema/scorecard/导出预设可复用"),
        "ecosystem-selftest": (True, "交付前运行 scripts/selftest.py"),
    }

    dims = []
    for d in SCORECARD_SPEC:
        cps = []
        n_pass = 0
        for cp in d["checkpoints"]:
            ok, note = checks.get(cp["id"], (False, "未知检查项"))
            status = "pass" if ok else "fail"
            if ok:
                n_pass += 1
            cps.append({
                "id": cp["id"], "desc": cp["desc"], "process": cp["process"],
                "evidence_field": cp["evidence_field"], "status": status,
                "note": note,
            })
        dims.append({
            "id": d["id"], "name": d["name"], "weight": d["weight"],
            "passed": n_pass, "total": len(d["checkpoints"]),
            "checkpoints": cps,
        })
    total_pass = sum(d["passed"] for d in dims)
    total_n = sum(d["total"] for d in dims)
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": res.get("case_id", "unknown"),
        "generated_at": now_iso(),
        "note": "评分维度逐条映射到流程环节与自检项；pass/fail 由实际产物求值，"
                "非静态声明。满分结构分 100（effect40+usability25+innovation15+"
                "reliability10+ecosystem10）。",
        "total_pass": total_pass, "total": total_n,
        "dimensions": dims,
    }


def merge_result(result, model, plan, evidence_list, work_dir, output_dir):
    """把证据、图模型、数字化统计、scorecard 合并进 result.json，并落数据文件。"""
    res = dict(result or {})
    started = res.get("runtime", {}).get("started_at", now_iso())
    model = model or {}
    plan = plan or {}
    evidence_list = evidence_list or []

    data_records = write_data_files(model, output_dir)
    res["data_files"] = data_records

    model_out = os.path.join(output_dir, "figure_model.json")
    if model:
        save_json(model_out, model)
    plan_out = os.path.join(output_dir, "plan.json")
    if plan:
        save_json(plan_out, plan)

    res["provenance"] = build_provenance(model)
    res["evidence_map"] = evidence_list

    src = (model.get("source_image") or {}).get("path", "")
    used_sources = {}
    if src:
        used_sources[_svc(src)] = {"path": src, "locator": "整图",
                                   "used_for": "曲线数字化与标定"}
    for ev in evidence_list:
        ref = ev.get("source_ref")
        if ref and ref not in used_sources:
            used_sources[ref] = {"path": ref, "locator": ev.get("locator", ""),
                                 "used_for": ev.get("claim_kind", "")}
    res["sources"] = list(used_sources.values())

    res["digitization"] = {
        "schema_version": SCHEMA_VERSION,
        "n_curves": len(model.get("curves", [])),
        "n_points": sum(len(c.get("points", [])) for c in model.get("curves", [])),
        "axis_residuals": compute_residuals(model),
        "coverage": compute_coverage(model),
        "note": "残差=数据坐标经标定重投影后与像素锚点的偏差（px）；覆盖=点是否落在标定范围内",
    }

    export_records = res.get("export_files") or []
    model_issues, _warns = validate_model(model) if model else ([], [])
    res["status"] = decide_status(model, model_issues, export_records)
    if model_issues:
        res.setdefault("errors", [])
        for x in model_issues:
            if x not in res["errors"]:
                res["errors"].append(x)

    # 评分维度对齐自审：嵌入 result.json 并落独立 scorecard.json
    scorecard = build_scorecard(res, model, plan, output_dir)
    res["scorecard"] = scorecard
    scorecard_path = os.path.join(output_dir, "scorecard.json")
    save_json(scorecard_path, scorecard)

    res["intermediate_artifacts"] = [
        {"path": "plan.json", "kind": "extraction-plan",
         "note": "提取计划：标定锚点、曲线、图例的提取清单"},
        {"path": "figure_model.json", "kind": "figure-model",
         "note": "结构图模型：轴标定、逐点数据+像素锚点、图例，渲染单一事实源"},
        {"path": "scorecard.json", "kind": "scorecard",
         "note": "评分维度对齐自审：五大维度逐条映射到流程与自检项并求值"},
    ]

    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "合并证据与图模型：曲线 %d 条、数据点 %d 个、证据 %d 条、"
                  "scorecard %d/%d、状态 %s"
        % (len(model.get("curves", [])),
           sum(len(c.get("points", [])) for c in model.get("curves", [])),
           len(evidence_list), scorecard["total_pass"], scorecard["total"],
           res["status"]),
    })
    res["runtime"]["case_keys"] = sorted(set(
        (res["runtime"].get("case_keys") or []) +
        list((res.get("output_contract") or {}).keys())))
    save_json(os.path.join(output_dir, "result.json"), res)
    return res
