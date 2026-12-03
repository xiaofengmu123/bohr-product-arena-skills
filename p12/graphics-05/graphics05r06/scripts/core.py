#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — XRD 图稿自查与修复 Skill 的实现层（标准库 only）。

对外提供的纯函数与小型工具，供 main.py 薄调度层调用。所有布局确定性、无随机数，
同一输入两次运行产出字节级一致（除时间戳字段）。
"""
import csv
import datetime
import io
import json
import math
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

SCHEMA_MODEL = "xrd-figure-model/1.0"
SCHEMA_PLAN = "xrd-audit-plan/1.0"

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录
XRD_RULES = [
    {
        "rule_id": "X-01", "severity": "error", "field": "axes.x.label",
        "desc": "横坐标应为衍射角 2θ，不得写作 θ；标准写法为 2θ (°) 或 2θ/°",
    },
    {
        "rule_id": "X-02", "severity": "error", "field": "axes.y.label",
        "desc": "纵坐标应为衍射强度，标准写法为 Intensity (a.u.) 或 I/s⁻¹",
    },
    {
        "rule_id": "X-03", "severity": "warning", "field": "peaks[].hkl",
        "desc": "主峰应标注晶面指数 (hkl)；未标或标「推测」须说明来源",
    },
    {
        "rule_id": "X-04", "severity": "warning", "field": "reference_ticks",
        "desc": "标准卡片应以竖线刻度置于实验谱下方并对应 2θ，不应画成连续曲线",
    },
    {
        "rule_id": "X-05", "severity": "warning", "field": "legend",
        "desc": "图例项应与 series/peaks 一一对应，无缺失、无多余、无错色",
    },
    {
        "rule_id": "X-06", "severity": "error", "field": "peaks[].two_theta",
        "desc": "峰位 2θ 必须在坐标轴范围内，且峰位在峰顶（apex）而非峰基",
    },
    {
        "rule_id": "X-07", "severity": "info", "field": "axes.x.range",
        "desc": "2θ 范围应覆盖全部主峰且尽量整 5°/10° 取整",
    },
]

# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, max_bytes=MAX_FILE_BYTES):
    """按 utf-8-sig / utf-8 / gbk / latin-1 顺序容错读取文本。"""
    if not os.path.exists(path):
        return None
    if os.path.getsize(path) > max_bytes:
        return None
    data = None
    try:
        with open(path, "rb") as fh:
            data = fh.read(max_bytes + 1)
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path):
    txt = read_text(path)
    if txt is None:
        return None
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    return path


# --------------------------------------------------------------------------- #
# 输入发现与扫描
# --------------------------------------------------------------------------- #

def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(case_path):
        case_path = None
    if not os.path.exists(task_path):
        task_path = None
    materials = []
    if os.path.isdir(input_dir):
        for name in sorted(os.listdir(input_dir)):
            if name in ("case.json", "task.md"):
                continue
            p = os.path.join(input_dir, name)
            if os.path.isfile(p):
                if os.path.getsize(p) > MAX_FILE_BYTES:
                    warnings.append({"path": p, "reason": "超过 2MB 上限，跳过"})
                    continue
                materials.append(p)
    return case_path, task_path, materials, warnings


def _first_nonempty(items, default=""):
    for it in items:
        if it:
            return it
    return default


def scan_cases_and_tasks(case_path, task_path):
    """读取 case.json / task.md，抽出 case_id、output_contract 与摘要。"""
    case = load_json(case_path) if case_path else None
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "output_contract": {},
        "task_title": "",
        "task_digest": "",
        "input_notes": [],
    }
    if isinstance(case, dict):
        keys = sorted(str(k) for k in case.keys())
        summary["case_keys"] = keys
        cid = case.get("case_id") or case.get("id") or case.get("challenge_id")
        if cid is not None:
            summary["case_id"] = str(cid)
        oc = case.get("output_contract")
        if isinstance(oc, dict):
            summary["output_contract"] = oc
        # 常见材料路径键，尽量发现
        for key in ("materials", "files", "inputs", "data_files", "figure"):
            v = case.get(key)
            if isinstance(v, (str, list, dict)):
                summary["input_notes"].append({"key": key, "value": v})
    task_txt = read_text(task_path) if task_path else None
    if task_txt:
        summary["task_digest"] = task_txt[:800]
        m = re.search(r"^#\s+(.+)$", task_txt, flags=re.M)
        if m:
            summary["task_title"] = m.group(1).strip()
    return summary


def make_skeleton(summary, started_at):
    """构造合法 partial result.json。"""
    return {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [
            {"time": started_at, "action": "scaffold",
             "detail": "落盘 partial 结果骨架；后续阶段增量改进"}
        ],
        "plan": {"path": "plan.json", "schema": SCHEMA_PLAN, "steps": []},
        "figure_model": {"path": "figure_model.json", "schema": SCHEMA_MODEL},
        "provenance": [],
        "evidence_map": [],
        "findings": [],
        "fixes": [],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", [])},
        # 原样回填 output_contract：键名保留、缺值填 null/[]（不删除未知键）
        "output_contract_filled": _fill_contract(summary.get("output_contract", {})),
    }


def _fill_contract(contract):
    """把 output_contract 的每个键回填（不改名、不删键）。缺值给 null 或 []。"""
    out = {}
    for k, v in (contract or {}).items():
        if isinstance(v, dict):
            out[k] = _fill_contract(v)
        elif isinstance(v, list):
            out[k] = list(v)
        elif v is None:
            out[k] = None
        else:
            out[k] = v
    return out


def make_plan(summary, started_at):
    """由任务摘要生成检查/修复计划骨架。"""
    steps = [
        {"step_id": "P-01", "action": "discover", "target": "materials",
         "rule": "case.json + task.md -> 材料清单", "status": "todo"},
        {"step_id": "P-02", "action": "extract", "target": "figure_model",
         "rule": "材料 -> 轴/系列/峰/卡片刻度/图例", "status": "todo"},
        {"step_id": "P-03", "action": "check", "target": "findings",
         "rule": "X-01..X-07 规则核验", "status": "todo"},
        {"step_id": "P-04", "action": "repair", "target": "fixes",
         "rule": "修复动作写回 figure_model", "status": "todo"},
        {"step_id": "P-05", "action": "render", "target": "figure.svg",
         "rule": "figure_model -> 分层 SVG", "status": "todo"},
        {"step_id": "P-06", "action": "export", "target": "figure.png",
         "rule": "SVG -> PNG(>=300dpi)/PDF", "status": "todo"},
        {"step_id": "P-07", "action": "validate", "target": "result.json",
         "rule": "契约与产物可打开性", "status": "todo"},
        {"step_id": "P-08", "action": "merge", "target": "status",
         "rule": "evidence/findings 并入终版", "status": "todo"},
    ]
    return {"schema": SCHEMA_PLAN, "case_id": summary.get("case_id", "unknown"),
            "generated_at": started_at, "steps": steps}


# --------------------------------------------------------------------------- #
# 数据表解析（XRD 两列数据：2θ, intensity）
# --------------------------------------------------------------------------- #

def parse_xy_table(path):
    """把数据表解析为 (points, meta)。points 为 [[x, y], ...]；无法解析返回 ([], meta)。"""
    meta = {"format": "unknown", "n_rows": 0, "notes": []}
    txt = read_text(path)
    if txt is None:
        meta["notes"].append("文件不可读或超过大小上限")
        return [], meta
    rows = []
    for raw in txt.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";", "%")):
            continue
        # 逗号 / 空白 / tab 分隔
        parts = re.split(r"[\s,;]+", line)
        nums = []
        for p in parts:
            p = p.strip()
            if not p:
                continue
            try:
                nums.append(float(p))
            except ValueError:
                nums = []
                break
        if len(nums) >= 2:
            rows.append((nums[0], nums[1]))
    if not rows:
        meta["notes"].append("未找到至少两列数值数据")
        return [], meta
    xs = [r[0] for r in rows]
    # 若 x 单调递增则按原序，否则按 x 排序
    if xs != sorted(xs):
        rows = sorted(rows, key=lambda r: r[0])
    meta["format"] = "xy_table"
    meta["n_rows"] = len(rows)
    meta["x_min"] = min(xs)
    meta["x_max"] = max(xs)
    return rows, meta


# --------------------------------------------------------------------------- #
# 图元模型构造
# --------------------------------------------------------------------------- #

def build_figure_model(case_id, materials, extraction_report, started_at):
    """从材料构建 figure_model 骨架；能解析的数据表直接填充 series[].points。"""
    model = {
        "schema": SCHEMA_MODEL,
        "case_id": case_id,
        "generated_at": started_at,
        "source_files": [os.path.basename(m) for m in materials],
        "canvas": {"width_px": 1600, "height_px": 1000, "dpi": 300},
        "axes": {
            "x": {"label": "2θ (°)", "unit": "degree", "min": None, "max": None, "tick_step": None},
            "y": {"label": "Intensity (a.u.)", "unit": "a.u.", "max": None},
        },
        "series": [],
        "reference_ticks": [],
        "peaks": [],
        "annotations": [],
        "legend": {"show": True, "items": []},
        "title": "",
        "caption": "",
        "notes": [],
    }
    palette = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b"]
    idx = 0
    for m in materials:
        low = m.lower()
        if low.endswith((".csv", ".xy", ".txt", ".dat", ".ras", ".asc")):
            points, meta = parse_xy_table(m)
            if points:
                name = os.path.splitext(os.path.basename(m))[0]
                model["series"].append({
                    "id": "s%d" % (idx + 1), "label": name,
                    "color": palette[idx % len(palette)], "line_width": 1.2,
                    "data_ref": os.path.basename(m), "points": points,
                    "point_count": len(points),
                })
                if model["axes"]["x"]["min"] is None or meta.get("x_min") < model["axes"]["x"]["min"]:
                    model["axes"]["x"]["min"] = meta.get("x_min")
                if model["axes"]["x"]["max"] is None or meta.get("x_max") > model["axes"]["x"]["max"]:
                    model["axes"]["x"]["max"] = meta.get("x_max")
                idx += 1
        elif low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")):
            name = os.path.splitext(os.path.basename(m))[0]
            model["series"].append({
                "id": "s%d" % (idx + 1), "label": name,
                "color": palette[idx % len(palette)], "line_width": 1.2,
                "data_ref": os.path.basename(m), "data_source": "image_only",
                "points": [], "point_count": 0,
            })
            idx += 1
    # 数据曲线已有范围时，将轴范围取整为 5 的倍数
    xmin, xmax = model["axes"]["x"]["min"], model["axes"]["x"]["max"]
    if xmin is not None and xmax is not None and xmax > xmin:
        model["axes"]["x"]["min"] = int(xmin // 5 * 5)
        model["axes"]["x"]["max"] = int((xmax + 4) // 5 * 5)
        model["axes"]["x"]["tick_step"] = 10 if (model["axes"]["x"]["max"] - model["axes"]["x"]["min"]) >= 50 else 5
    return model


# --------------------------------------------------------------------------- #
# 规则核验（确定性部分）
# --------------------------------------------------------------------------- #

def check_model(model):
    """对 figure_model 运行确定性规则，返回 findings 列表。"""
    findings = []
    counter = [0]

    def finding(rule_id, field, desc, severity=None):
        counter[0] += 1
        rule = next((r for r in XRD_RULES if r["rule_id"] == rule_id), {})
        return {"finding_id": "F-%03d" % counter[0],
                "rule_id": rule_id,
                "field": field,
                "severity": severity or rule.get("severity", "warning"),
                "desc": desc,
                "status": "open"}

    ax = model.get("axes", {})
    x = ax.get("x", {}) or {}
    y = ax.get("y", {}) or {}
    xlab = (x.get("label") or "").replace(" ", "")
    ylab = (y.get("label") or "").replace(" ", "")
    if xlab and ("2θ" not in xlab and "2theta" not in xlab.lower() and "2-theta" not in xlab.lower()):
        findings.append(finding("X-01", "axes.x.label", "横坐标缺少 2θ 标识：%s" % x.get("label")))
    if ylab and ("Intensity" not in ylab and "强度" not in ylab and "a.u." not in ylab and "s-1" not in ylab and "s⁻¹" not in ylab and "counts" not in ylab.lower()):
        findings.append(finding("X-02", "axes.y.label", "纵坐标缺少强度单位：%s" % y.get("label")))
    peaks = model.get("peaks", []) or []
    for i, p in enumerate(peaks):
        t = p.get("two_theta")
        if t is None:
            continue
        lo, hi = x.get("min"), x.get("max")
        if (lo is not None and t < lo) or (hi is not None and t > hi):
            findings.append(finding("X-06", "peaks[%d].two_theta" % i,
                                    "峰位 2θ=%s 超出坐标范围 [%s, %s]" % (t, lo, hi)))
        if not p.get("hkl"):
            findings.append(finding("X-03", "peaks[%d].hkl" % i,
                                    "峰 2θ=%s 未标注 (hkl)" % t, severity="warning"))
    refs = model.get("reference_ticks", []) or []
    for r in refs:
        if r.get("style") == "curve":
            findings.append(finding("X-04", "reference_ticks",
                                    "标准卡片 %s 以连续曲线绘制，应为竖线刻度" % r.get("phase", ""),
                                    severity="warning"))
    legend = model.get("legend", {}) or {}
    series = model.get("series", []) or []
    legend_items = legend.get("items", []) or []
    if legend.get("show") and series and not legend_items:
        findings.append(finding("X-05", "legend", "有 %d 条曲线但图例为空" % len(series),
                                severity="warning"))
    if legend_items and series and len(legend_items) != len(series):
        findings.append(finding("X-05", "legend",
                                "图例项 %d 条与曲线 %d 条不一致" % (len(legend_items), len(series)),
                                severity="warning"))
    for s in series:
        if not s.get("points") and s.get("data_source") == "image_only":
            findings.append(finding("X-07", "series[%s]" % s.get("id"),
                                    "曲线 %s 仅图片、无数值数据，无法重算" % s.get("label"),
                                    severity="info"))
    return findings


# --------------------------------------------------------------------------- #
# SVG 渲染（确定性）
# --------------------------------------------------------------------------- #

def _nice_ticks(lo, hi, target=6):
    if lo is None or hi is None or hi <= lo:
        return [lo] if lo is not None else []
    span = hi - lo
    raw = span / max(target, 1)
    mag = 10 ** (int(math.floor(math.log10(raw))) if raw > 0 else 0)
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * mag
        if span / step <= target + 2:
            break
    out, v = [], math.ceil(lo / step) * step
    while v <= hi + 1e-9:
        out.append(round(v, 6))
        v += step
    return out


def _fmt(v):
    if v is None:
        return ""
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%.4g" % v).rstrip("0").rstrip(".")


def render_svg(model, out_path):
    """把 figure_model 渲染为分层可编辑 SVG（文本层可编辑，非栅格化）。"""
    canvas = model.get("canvas", {}) or {}
    W = int(canvas.get("width_px", 1600))
    H = int(canvas.get("height_px", 1000))
    ml, mr, mt, mb = 96, 36, 64, 104
    px, py = ml, mt
    pw, ph = W - ml - mr, H - mt - mb

    axes = model.get("axes", {}) or {}
    ax = axes.get("x", {}) or {}
    ay = axes.get("y", {}) or {}
    series = model.get("series", []) or []
    # x 范围
    xmin = ax.get("min")
    xmax = ax.get("max")
    all_x, all_y = [], []
    for s in series:
        for p in (s.get("points") or []):
            all_x.append(p[0])
            all_y.append(p[1])
    if xmin is None and all_x:
        xmin = min(all_x)
    if xmax is None and all_x:
        xmax = max(all_x)
    if xmin is None:
        xmin = 10
    if xmax is None:
        xmax = 80
    if xmax <= xmin:
        xmax = xmin + 10
    # y 范围
    ymax = ay.get("max")
    if ymax is None and all_y:
        ymax = max(all_y) * 1.08
    if ymax is None:
        ymax = 100
    if ymax <= 0:
        ymax = 1
    ymin = 0

    def sx(v):
        return px + (v - xmin) / (xmax - xmin) * pw

    def sy(v):
        return py + ph - (v - ymin) / (ymax - ymin) * ph

    xticks = ax.get("ticks") or _nice_ticks(xmin, xmax)
    if ax.get("tick_step"):
        xticks = _nice_ticks(xmin, xmax, max(int((xmax - xmin) / ax["tick_step"]), 1))
    yticks = _nice_ticks(0, ymax, 5)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="DejaVu Sans, Arial, sans-serif">' % (W, H, W, H))
    parts.append('<!-- xrd-figure-audit layered SVG; editable text, deterministic layout -->')
    # 背景
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    # 网格
    parts.append('<g id="layer-grid" stroke="#e3e3e3" stroke-width="1">')
    for t in xticks:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (sx(t), py, sx(t), py + ph))
    for t in yticks:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (px, sy(t), px + pw, sy(t)))
    parts.append('</g>')
    # 轴框
    parts.append('<g id="layer-axes" stroke="#000000" stroke-width="1.4" fill="none">')
    parts.append('<polyline points="%.2f,%.2f %.2f,%.2f %.2f,%.2f"/>' % (px, py, px, py + ph, px + pw, py + ph))
    parts.append('</g>')
    # 刻度与数值
    parts.append('<g id="layer-ticks" stroke="#000000" stroke-width="1" font-size="15" fill="#000000">')
    for t in xticks:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (sx(t), py + ph, sx(t), py + ph + 6))
        parts.append('<text x="%.2f" y="%.2f" text-anchor="middle">%s</text>' % (sx(t), py + ph + 26, _fmt(t)))
    for t in yticks:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (px - 6, sy(t), px, sy(t)))
        parts.append('<text x="%.2f" y="%.2f" text-anchor="end">%s</text>' % (px - 10, sy(t) + 5, _fmt(t)))
    parts.append('</g>')
    # 轴标目
    parts.append('<g id="layer-axis-labels" font-size="19" font-weight="bold" fill="#000000">')
    parts.append('<text x="%.2f" y="%.2f" text-anchor="middle">%s</text>'
                 % (px + pw / 2, H - 26, (ax.get("label") or "2θ (°)")))
    ylabel = (ay.get("label") or "Intensity (a.u.)")
    parts.append('<text x="%.2f" y="%.2f" text-anchor="middle" transform="rotate(-90 %.2f %.2f)">%s</text>'
                 % (24, py + ph / 2, 24, py + ph / 2, ylabel))
    parts.append('</g>')
    # 标准卡片刻度（位于实验谱下方，竖线）
    refs = model.get("reference_ticks", []) or []
    if refs:
        parts.append('<g id="layer-reference-ticks" stroke-width="1.2" font-size="13">')
        band_y = py + ph + 38
        for ri, r in enumerate(refs):
            color = r.get("color") or ("#555555" if len(refs) == 1 else "#666666")
            positions = r.get("positions", []) or []
            for pos in positions:
                if xmin <= pos <= xmax:
                    parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s"/>'
                                 % (sx(pos), band_y - 8 + (ri % 3) * 4, sx(pos), band_y + 4 + (ri % 3) * 4, color))
            if r.get("phase"):
                parts.append('<text x="%.2f" y="%.2f" fill="%s">%s</text>'
                             % (px + 4, band_y + 4 + (ri % 3) * 4, color,
                                "%s (%s)" % (r.get("phase"), r.get("pdf", "PDF#?"))))
        parts.append('</g>')
    # 系列曲线
    parts.append('<g id="layer-series">')
    for s in series:
        pts = s.get("points") or []
        if len(pts) < 2:
            continue
        color = s.get("color") or "#1f77b4"
        lw = s.get("line_width") or 1.2
        coords = " ".join("%.2f,%.2f" % (sx(p[0]), sy(p[1])) for p in pts)
        parts.append('<polyline id="%s" data-evidence-id="%s" data-source-ref="%s" '
                     'points="%s" fill="none" stroke="%s" stroke-width="%.2f" stroke-linejoin="round"/>'
                     % (s.get("id", "s"), s.get("evidence_id", ""), s.get("data_ref", ""),
                        coords, color, lw))
    parts.append('</g>')
    # 峰标注
    peaks = model.get("peaks", []) or []
    if peaks:
        parts.append('<g id="layer-peak-labels" font-size="14" fill="#000000">')
        for i, p in enumerate(peaks):
            t = p.get("two_theta")
            if t is None or not (xmin <= t <= xmax):
                continue
            label = p.get("hkl") or ""
            if p.get("phase"):
                label = ("%s %s" % (p.get("phase"), label)).strip()
            yv = p.get("intensity")
            if yv is None and all_y:
                # 就近取数据点高度
                best = min(range(len(all_x)), key=lambda k: abs(all_x[k] - t))
                yv = all_y[best]
            yy = sy(yv) - 10 - (i % 4) * 16 if yv is not None else py + 20
            parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="0.8"/>'
                         % (sx(t), sy(yv) if yv is not None else py + 14, sx(t), yy))
            parts.append('<text x="%.2f" y="%.2f" text-anchor="middle">%s</text>' % (sx(t), yy - 4, label))
        parts.append('</g>')
    # 图例
    legend = model.get("legend", {}) or {}
    if legend.get("show") and (legend.get("items") or series):
        parts.append('<g id="layer-legend" font-size="15" fill="#000000">')
        items = legend.get("items") or [{"label": s.get("label"), "color": s.get("color")} for s in series]
        lx, ly = px + pw - 230, py + 14
        parts.append('<rect x="%.2f" y="%.2f" width="216" height="%d" fill="#ffffff" '
                     'fill-opacity="0.9" stroke="#cccccc"/>' % (lx, ly, 20 + 24 * max(len(items), 1)))
        for i, it in enumerate(items):
            color = it.get("color") or "#1f77b4"
            parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" stroke-width="2"/>'
                         % (lx + 10, ly + 16 + 24 * i, lx + 40, ly + 16 + 24 * i, color))
            parts.append('<text x="%.2f" y="%.2f">%s</text>' % (lx + 48, ly + 21 + 24 * i, it.get("label", "")))
        parts.append('</g>')
    # 标题/图注
    if model.get("title"):
        parts.append('<text id="title" x="%.2f" y="28" text-anchor="middle" font-size="20" '
                     'font-weight="bold">%s</text>' % (px + pw / 2, _esc(model["title"])))
    if model.get("caption"):
        parts.append('<text id="caption" x="%.2f" y="%d" font-size="14" fill="#333333">%s</text>'
                     % (px, H - 6, _esc(model["caption"])))
    parts.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(parts) + "\n")
    return out_path


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def svg_inventory(svg_path):
    try:
        root = ET.parse(svg_path).getroot()
        layers = [g.get("id") for g in root.iter()
                  if g.tag.endswith("}g") or g.tag == "g"]
        texts = len(list(root.iter())) and sum(
            1 for e in root.iter() if e.tag.endswith("}text") or e.tag == "text")
        return {"layers": len(layers), "text_nodes": texts,
                "width": root.get("width"), "height": root.get("height")}
    except ET.ParseError as exc:
        return {"error": "SVG 解析失败: %s" % exc}


# --------------------------------------------------------------------------- #
# 导出（PNG/PDF），诚实降级
# --------------------------------------------------------------------------- #

def export_svg(svg_path, out_dir, work_dir=None):
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0] or "figure"
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    width, height = 1600, 1000
    try:
        root = ET.parse(svg_path).getroot()
        w = root.get("width")
        h = root.get("height")
        width = int(float(re.sub(r"[^0-9.]", "", str(w)))) if w else width
        height = int(float(re.sub(r"[^0-9.]", "", str(h)))) if h else height
    except (ET.ParseError, ValueError, TypeError):
        pass
    png_rec = _try_png(svg_path, png_path, width, height)
    records.append(png_rec)
    pdf_rec = _try_pdf(svg_path, pdf_path)
    records.append(pdf_rec)
    return records


def _which(tool):
    try:
        out = subprocess.run(["where" if os.name == "nt" else "which", tool],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _try_png(svg_path, png_path, width, height):
    rec = {"path": os.path.basename(png_path), "format": "png",
           "width_px": width, "height_px": height, "dpi": 300,
           "color_space": "RGB", "font_check": "vector", "tool": None,
           "status": "failed", "note": ""}
    if _which("rsvg-convert"):
        tool = "rsvg-convert"
        dpi_w = 300.0 * width / 1600.0
        cmd = [tool, "-w", str(width), "-h", str(height), "--dpi-x", "%.1f" % dpi_w,
               "--dpi-y", "%.1f" % dpi_w, "-o", png_path, svg_path]
    elif _which("inkscape"):
        tool = "inkscape"
        cmd = [tool, "--export-type=png", "--export-filename", png_path,
               "--export-width", str(width), svg_path]
    else:
        tool = None
        cmd = None
    if cmd:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if r.returncode == 0 and os.path.exists(png_path):
                rec.update(status="ok", tool=tool, font_check="rasterized")
            else:
                rec["note"] = "导出器返回非零：%s" % (r.stderr or "")[:200]
        except (OSError, subprocess.SubprocessError) as exc:
            rec["note"] = "导出失败：%s" % exc
    else:
        rec["note"] = "无可用渲染器（rsvg-convert/inkscape），保留 SVG；PNG 未生成"
    return rec


def _try_pdf(svg_path, pdf_path):
    rec = {"path": os.path.basename(pdf_path), "format": "pdf", "status": "failed",
           "tool": None, "note": ""}
    if _which("rsvg-convert"):
        tool = "rsvg-convert"
        cmd = [tool, "-f", "pdf", "-o", pdf_path, svg_path]
    elif _which("inkscape"):
        tool = "inkscape"
        cmd = [tool, "--export-type=pdf", "--export-filename", pdf_path, svg_path]
    else:
        tool = None
        cmd = None
    if cmd:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if r.returncode == 0 and os.path.exists(pdf_path):
                rec.update(status="ok", tool=tool)
            else:
                rec["note"] = "导出器返回非零：%s" % (r.stderr or "")[:200]
        except (OSError, subprocess.SubprocessError) as exc:
            rec["note"] = "导出失败：%s" % exc
    else:
        rec["note"] = "无可用渲染器，PDF 未生成"
    return rec


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 缺失或不可解析"], []
    if not isinstance(res, dict):
        return ["result.json 顶层应为对象"], []
    for key in ("case_id", "status", "sources", "uncertainty", "pending_human", "change_log"):
        if key not in res:
            issues.append("缺少必需字段: %s" % key)
    if res.get("case_id") in (None, ""):
        issues.append("case_id 为空，应填 unknown")
    if res.get("status") not in ("complete", "partial", "failed"):
        issues.append("status 非法: %r" % res.get("status"))
    # 中间产物引用存在性
    for field in ("plan", "figure_model"):
        v = res.get(field)
        if isinstance(v, dict) and v.get("path"):
            fp = os.path.join(output_dir, v["path"]) if not os.path.isabs(v["path"]) else v["path"]
            if not os.path.exists(fp):
                warnings.append("中间产物 %s 未在产物目录找到: %s" % (field, v["path"]))
    # 主产物存在性
    for po in res.get("primary_outputs", []) or []:
        p = po.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            issues.append("主产物缺失: %s" % p)
    # SVG 可解析
    for esf in res.get("editable_source_files", []) or []:
        p = esf.get("path")
        if p and p.endswith(".svg"):
            fp = os.path.join(output_dir, p)
            if os.path.exists(fp):
                try:
                    ET.parse(fp)
                except ET.ParseError as exc:
                    issues.append("SVG 不可解析 %s: %s" % (p, exc))
    return issues, warnings


# --------------------------------------------------------------------------- #
# 合并
# --------------------------------------------------------------------------- #

def merge_result(result_path, work_dir, output_dir="/app/output"):
    res = load_json(result_path)
    if res is None:
        return {"status": "failed", "errors": ["result.json 缺失"]}
    changed = False
    model_path = os.path.join(work_dir, "figure_model.json")
    model = load_json(model_path)
    if model:
        res["figure_model"] = {"path": "figure_model.json", "schema": model.get("schema", SCHEMA_MODEL)}
        changed = True
    evidence_path = os.path.join(work_dir, "evidence_map.json")
    ev = load_json(evidence_path)
    if ev:
        res.setdefault("evidence_map", [])
        if isinstance(ev, list):
            res["evidence_map"] = ev
        elif isinstance(ev, dict) and isinstance(ev.get("items"), list):
            res["evidence_map"] = ev["items"]
        changed = True
    findings_path = os.path.join(work_dir, "findings.json")
    fnd = load_json(findings_path)
    if isinstance(fnd, list):
        res["findings"] = fnd
        changed = True
    if model:
        fixes = []
        for f in (res.get("findings") or []):
            fix_id = f.get("fix_id")
            if fix_id:
                fixes.append({"fix_id": fix_id, "finding_id": f.get("finding_id"),
                              "action": f.get("resolved_by", "not_repaired"),
                              "detail": f.get("resolution", "")})
        if fixes:
            res["fixes"] = fixes
            changed = True
    # 由 export 记录回填 export_files
    rec_path = os.path.join(work_dir, "export_records.json")
    rec = load_json(rec_path)
    if isinstance(rec, dict) and isinstance(rec.get("records"), list):
        res["export_files"] = rec["records"]
        changed = True
    # 判断终态
    if changed and not (res.get("findings")):
        res["status"] = "complete"
    else:
        has_open = any((f.get("status") == "open") for f in (res.get("findings") or []))
        res["status"] = "partial" if has_open else "complete"
    res["change_log"] = (res.get("change_log") or []) + [
        {"time": now_iso(), "action": "merge", "detail": "合并中间产物并判定终态"}
    ]
    save_json(result_path, res)
    return res
