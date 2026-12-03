# -*- coding: utf-8 -*-
"""core_impl.py — 电池充放电与循环性能作图 Skill 核心实现。

设计约束：仅依赖 Python 标准库。SVG 由内置渲染器直接生成；
SVG -> PNG/PDF 导出经 subprocess 调用外部工具（rsvg-convert /
inkscape / cairosvg），找不到工具时如实降级，不伪造产物。

本实现的关键设计取舍（与"几何 spec"型中间产物不同）：
  1. plan.json      —— 面向人/Agent 的执行计划与决策记录（可复核）。
  2. figure_model.json —— 面向机器的声明式图形模型（可校验、可 diff、
     可重绘）。series 只声明"画什么 + 从哪列来 + 证据 id"，渲染器
     是 figure_model -> SVG 的纯函数，改数据改模型即可重绘。
  3. evidence_map   —— 每个关键结论/数值/图元带 locator + 逐字 quote。
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SCHEMA_VERSION = "1.0.0"
MAX_FILE_BYTES = 5_000_000          # 单材料文件读取上限
MAX_SERIES_POINTS = 2500            # 单系列内嵌点数上限（超限降采样）

MATERIAL_EXTS = {
    ".csv", ".tsv", ".txt", ".dat", ".data", ".xlsx", ".xls", ".ods",
    ".pdf", ".json", ".md", ".png", ".jpg", ".jpeg", ".svg",
}
SKIP_BASENAMES = {
    "case.json", "task.md", "task.txt", "result.json", "resources.yaml",
    "figure_model.json", "plan.json", "evidence_map.json",
}

DEFAULT_COLORS = [
    "#1f77b4", "#d62728", "#2ca02c", "#ff7f0e",
    "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
]

VOLTAGE_PAT = re.compile(
    r"voltage|volt|potential|\bv\b", re.I)
CAPACITY_PAT = re.compile(
    r"capacity|capacit|specific|mah|\bah\b|mwh|mwh", re.I)
CYCLE_PAT = re.compile(
    r"cycle|循环|周次|圈数", re.I)
CURRENT_PAT = re.compile(
    r"current|电流|rate|density|\bma\b|\ba\b", re.I)
EFF_PAT = re.compile(
    r"efficiency|efficien|coulombic|\bce\b|库仑", re.I)
TIME_PAT = re.compile(
    r"time|时间|\bt\b|hour|\bh\b", re.I)


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, limit=MAX_FILE_BYTES):
    """容错读取文本：BOM / 坏编码 / 超限都降级，不抛异常。"""
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
    except OSError as e:
        return "", "error: %s" % e
    truncated = len(raw) > limit
    raw = raw[:limit]
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            if truncated:
                text += "\n[truncated]"
            return text, enc
        except UnicodeDecodeError:
            continue
    text = raw.decode("utf-8", errors="replace")
    if truncated:
        text += "\n[truncated]"
    return text, "utf-8(replace)"


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    text, _enc = read_text(path, MAX_FILE_BYTES)
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except Exception:
        return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def esc(s):
    return (str(s).replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def looks_numeric(s):
    if s is None:
        return False
    t = str(s).strip().replace(",", "")
    if not t:
        return False
    try:
        float(t)
        return True
    except ValueError:
        return False


def to_float(s):
    if s is None:
        return None
    t = str(s).strip().replace(",", "")
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------

def is_material(fn):
    low = fn.lower()
    base = os.path.basename(fn).lower()
    if base in SKIP_BASENAMES:
        return False
    ext = os.path.splitext(low)[1]
    return ext in MATERIAL_EXTS


def discover_inputs(input_dir):
    input_dir = os.path.abspath(input_dir or "/input")
    case_path = None
    task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return None, None, [], warnings
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json" and case_path is None:
                case_path = p
            elif low in ("task.md", "task.txt") and task_path is None:
                task_path = p
            elif is_material(fn):
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "output_contract": None,
        "case_data": None,
        "task_text": "",
        "case_path": case_path,
        "task_path": task_path,
    }
    if case_path and os.path.exists(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            summary["case_data"] = data
            for k in ("case_id", "id", "challenge_id", "challengeId"):
                if data.get(k):
                    summary["case_id"] = str(data[k])
                    break
            summary["case_keys"] = sorted(data.keys())
            summary["output_contract"] = data.get("output_contract")
    if task_path and os.path.exists(task_path):
        summary["task_text"], _enc = read_text(task_path, 200_000)
    return summary


# --------------------------------------------------------------------------
# 输出契约与骨架
# --------------------------------------------------------------------------

def _contract_fields(contract):
    """output_contract 可能是 dict（含 required/fields）或字段名列表。"""
    if isinstance(contract, dict):
        return contract.get("required") or contract.get("fields") or \
            list(contract.keys())
    if isinstance(contract, list):
        return contract
    return []


def make_skeleton(summary, started_at=None):
    started_at = started_at or now_iso()
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [
            {"time": started_at, "action": "scaffold",
             "detail": "写入 partial 结果骨架，后续只做增量改进"}
        ],
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
        },
    }
    for f in _contract_fields(summary.get("output_contract")):
        if f not in res:
            res[f] = None
    return res


# --------------------------------------------------------------------------
# 表格解析与列识别
# --------------------------------------------------------------------------

def sniff_delimiter(first_lines):
    best, best_score = ",", -1
    for d in (",", "\t", ";", " ", "|"):
        counts = [ln.count(d) for ln in first_lines]
        nonz = [c for c in counts if c > 0]
        if nonz and len(nonz) == len(counts):
            score = min(nonz)
            if score > best_score:
                best, best_score = d, score
    return best


def parse_tabular(path):
    text, _enc = read_text(path, MAX_FILE_BYTES)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], "empty"
    delim = sniff_delimiter(lines[:10])
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [r for r in reader if any((c or "").strip() for c in r)]
    except Exception:
        rows = [[c.strip() for c in ln.split(delim)] for ln in lines]
    return rows, delim


def _numeric_ratio(col_vals):
    vals = [v for v in col_vals if v is not None]
    if not vals:
        return 0.0
    return sum(1 for v in vals if looks_numeric(v)) / len(vals)


def detect_columns(header, rows):
    """按表头名称 + 数值比例识别电池数据列。返回 {类别: 列索引}。"""
    n = len(header)
    numeric = []
    for i in range(n):
        vals = [r[i] if i < len(r) else None for r in rows]
        numeric.append(_numeric_ratio(vals) > 0.7)
    cols = {}
    for i in range(n):
        name = str(header[i]).strip()
        low = name.lower()
        if not numeric[i]:
            continue
        if VOLTAGE_PAT.search(low) and "voltage" not in cols:
            cols["voltage"] = i
        elif CAPACITY_PAT.search(low) and "capacity" not in cols:
            cols["capacity"] = i
        elif CYCLE_PAT.search(low) and "cycle" not in cols:
            cols["cycle"] = i
        elif EFF_PAT.search(low) and "efficiency" not in cols:
            cols["efficiency"] = i
        elif CURRENT_PAT.search(low) and "current" not in cols:
            cols["current"] = i
        elif TIME_PAT.search(low) and "time" not in cols:
            cols["time"] = i
    return cols, numeric


def _guess_unit(name):
    low = str(name).lower()
    if "mah" in low:
        return "mAh/g"
    if "ah" in low:
        return "Ah"
    if "voltage" in low or "volt" in low or "potential" in low:
        return "V"
    if "efficien" in low or "coulombic" in low or "ce" in low:
        return "%"
    if "current" in low:
        return "mA"
    return None


# --------------------------------------------------------------------------
# 数据模型（figure_model.json）构建
# --------------------------------------------------------------------------

def _downsample(xs, ys, limit=MAX_SERIES_POINTS):
    if len(xs) <= limit:
        return xs, ys
    stride = math.ceil(len(xs) / limit)
    return xs[::stride], ys[::stride]


def _nice_ticks(lo, hi, n=6):
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return [lo] if math.isfinite(lo) else [0.0]
    rng = hi - lo
    raw_step = rng / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw_step))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        step = m * mag
        if raw_step / step <= 1.2:
            break
    start = math.ceil(lo / step) * step
    ticks = []
    v = start
    while v <= hi + 1e-9:
        ticks.append(round(v, 10))
        v += step
    return ticks


def _fmt_tick(v):
    if v == 0:
        return "0"
    a = abs(v)
    if a >= 1000 or a < 0.001:
        return "%.2g" % v
    if a >= 100:
        return "%g" % round(v, 1)
    if a >= 1:
        return "%g" % round(v, 2)
    return "%g" % round(v, 3)


def _pad_bounds(lo, hi, frac=0.05):
    if lo is None or hi is None:
        return lo, hi
    if lo == hi:
        d = abs(lo) * 0.05 or 1.0
        return lo - d, hi + d
    d = (hi - lo) * frac
    return lo - d, hi + d


def _collect_bounds(panels):
    """为每个 panel 的每个轴从 series 计算数据范围（尊重显式 limits）。"""
    for p in panels:
        ax_ids = [a["id"] for a in p.get("axes", [])]
        bounds = {aid: [None, None] for aid in ax_ids}
        for s in p.get("series", []):
            xa = s.get("x_axis", "x")
            ya = s.get("y_axis", "y")
            xs = s.get("x") or []
            ys = s.get("y") or []
            if xs and xa in bounds:
                lo, hi = bounds[xa]
                bounds[xa] = [min(xs) if lo is None else min(lo, min(xs)),
                              max(xs) if hi is None else max(hi, max(xs))]
            if ys and ya in bounds:
                lo, hi = bounds[ya]
                bounds[ya] = [min(ys) if lo is None else min(lo, min(ys)),
                              max(ys) if hi is None else max(hi, max(ys))]
        for a in p.get("axes", []):
            aid = a["id"]
            lim = a.get("limits")
            if isinstance(lim, (list, tuple)) and len(lim) == 2 and \
                    all(v is not None for v in lim):
                a["_bounds"] = [float(lim[0]), float(lim[1])]
            else:
                lo, hi = bounds.get(aid, [None, None])
                a["_bounds"] = list(_pad_bounds(lo, hi))
    return panels


# --------------------------------------------------------------------------
# 从材料文件构建模型（extract 阶段的启发式默认值）
# --------------------------------------------------------------------------

def _header_of(rows):
    if not rows:
        return None, []
    header = rows[0]
    if any(looks_numeric(c) for c in header) and len(rows) > 1:
        # 第一行是数据（无表头），生成列名
        n = max(len(r) for r in rows[:20])
        header = ["col%d" % (i + 1) for i in range(n)]
        body = rows
    else:
        body = rows[1:]
    return header, body


def build_figure_model(summary, materials, work_dir):
    """解析表格材料，构建声明式 figure_model。返回 (model, evidence, warnings)。"""
    case_id = summary.get("case_id", "unknown")
    panels = []
    evidence = []
    sources = []
    warnings = []
    ev_counter = [0]

    def _evid(kind, claim, source_ref, locator, quote, maps_to, basis="data"):
        ev_counter[0] += 1
        eid = "ev_%03d" % ev_counter[0]
        evidence.append({
            "id": eid, "claim_kind": kind, "claim": claim,
            "source_ref": source_ref, "locator": locator, "quote": quote,
            "status": "confirmed", "basis": basis, "maps_to": maps_to,
            "notes": "",
        })
        return eid

    for mp in materials:
        low = mp.lower()
        if not low.endswith((".csv", ".tsv", ".txt", ".dat", ".data", ".json")):
            continue
        rel = os.path.basename(mp)
        rows, delim = parse_tabular(mp)
        if not rows:
            warnings.append("表格无有效行: %s" % rel)
            continue
        header, body = _header_of(rows)
        cols, numeric = detect_columns(header, body)
        if not cols:
            warnings.append("未识别出电池数据列: %s" % rel)
            continue

        # 逐字 quote：表头 + 前 3 行数据
        quote_lines = [delim.join(str(c) for c in header)]
        for r in body[:3]:
            quote_lines.append(delim.join(str(c) for c in r))
        quote = "\n".join(quote_lines)[:2000]

        source_ref = rel
        sources.append({
            "ref": rel, "path": mp,
            "locator": "%s:header+rows1-3" % rel,
            "used_for": "电池充放电/循环数据",
            "delimiter": delim, "columns": header,
            "detected": {k: header[v] for k, v in cols.items()},
        })

        # 判断可画内容
        has_cd = ("voltage" in cols and "capacity" in cols)
        has_cyc = ("cycle" in cols and ("capacity" in cols or "efficiency" in cols))

        if has_cd:
            # 充放电曲线：按 cycle 分组（若存在），否则单条
            groups = {}
            if "cycle" in cols:
                for r in body:
                    cyc = to_float(r[cols["cycle"]]) if cols["cycle"] < len(r) else None
                    cap = to_float(r[cols["capacity"]]) if cols["capacity"] < len(r) else None
                    vol = to_float(r[cols["voltage"]]) if cols["voltage"] < len(r) else None
                    if cap is None or vol is None:
                        continue
                    key = int(cyc) if cyc is not None and float(cyc).is_integer() else cyc
                    groups.setdefault(key, ([], []))
                    groups[key][0].append(cap)
                    groups[key][1].append(vol)
            else:
                caps, vols = [], []
                for r in body:
                    cap = to_float(r[cols["capacity"]]) if cols["capacity"] < len(r) else None
                    vol = to_float(r[cols["voltage"]]) if cols["voltage"] < len(r) else None
                    if cap is None or vol is None:
                        continue
                    caps.append(cap)
                    vols.append(vol)
                groups[None] = (caps, vols)

            series = []
            # 按 cycle 升序取前 8 个代表性循环
            keys = sorted([k for k in groups if k is not None])[:8]
            if None in groups and not keys:
                keys = [None]
            for k in keys:
                xs, ys = _downsample(*groups[k])
                if not xs:
                    continue
                label = "cycle %s" % k if k is not None else "charge/discharge"
                eid = _evid(
                    "series",
                    "充放电曲线 %s（x=%s, y=%s）" % (
                        label, header[cols["capacity"]], header[cols["voltage"]]),
                    rel, "%s:%s-vs-%s" % (rel, header[cols["capacity"]],
                                          header[cols["voltage"]]),
                    quote, ["series_cd_%s" % str(k).replace(" ", "_")], basis="data")
                series.append({
                    "id": "series_cd_%s" % str(k).replace(" ", "_"),
                    "label": label, "kind": "line",
                    "x_axis": "x", "y_axis": "y",
                    "x": xs, "y": ys,
                    "evidence_id": eid, "source_ref": rel,
                })
            if series:
                panels.append({
                    "id": "panel_charge_discharge", "kind": "charge_discharge",
                    "title": "充放电曲线",
                    "axes": [
                        {"id": "x", "label": header[cols["capacity"]],
                         "unit": _guess_unit(header[cols["capacity"]]),
                         "scale": "linear", "limits": None},
                        {"id": "y", "label": header[cols["voltage"]],
                         "unit": _guess_unit(header[cols["voltage"]]),
                         "scale": "linear", "limits": None},
                    ],
                    "series": series,
                    "legend": {"loc": "best",
                               "items": [{"label": s["label"],
                                          "series_id": s["id"]} for s in series]},
                    "annotations": [],
                })

        if has_cyc:
            caps_y, effs_y, cyc_x = [], [], []
            for r in body:
                cyc = to_float(r[cols["cycle"]]) if cols["cycle"] < len(r) else None
                if cyc is None:
                    continue
                cyc_x.append(cyc)
                if "capacity" in cols and cols["capacity"] < len(r):
                    caps_y.append(to_float(r[cols["capacity"]]))
                if "efficiency" in cols and cols["efficiency"] < len(r):
                    effs_y.append(to_float(r[cols["efficiency"]]))
            series = []
            if any(v is not None for v in caps_y):
                xs, ys = _downsample(cyc_x, caps_y)
                eid = _evid("series", "循环容量（x=%s, y=%s）" % (
                    header[cols["cycle"]], header[cols["capacity"]]),
                    rel, "%s:%s-vs-%s" % (rel, header[cols["cycle"]],
                                          header[cols["capacity"]]),
                    quote, ["series_cyc_cap"])
                series.append({
                    "id": "series_cyc_cap", "label": "Specific capacity",
                    "kind": "line", "x_axis": "x", "y_axis": "y",
                    "x": xs, "y": ys, "evidence_id": eid, "source_ref": rel,
                })
            if "efficiency" in cols and any(v is not None for v in effs_y):
                xs, ys = _downsample(cyc_x, effs_y)
                eid = _evid("series", "库仑效率（x=%s, y=%s）" % (
                    header[cols["cycle"]], header[cols["efficiency"]]),
                    rel, "%s:%s-vs-%s" % (rel, header[cols["cycle"]],
                                          header[cols["efficiency"]]),
                    quote, ["series_cyc_eff"])
                series.append({
                    "id": "series_cyc_eff", "label": "Coulombic efficiency",
                    "kind": "line", "x_axis": "x", "y_axis": "y2",
                    "x": xs, "y": ys, "evidence_id": eid, "source_ref": rel,
                })
            if series:
                y_label = header[cols["capacity"]] if "capacity" in cols \
                    else header[cols["efficiency"]]
                y_unit = _guess_unit(header[cols["capacity"]]) \
                    if "capacity" in cols else "%"
                axes = [
                    {"id": "x", "label": header[cols["cycle"]],
                     "unit": _guess_unit(header[cols["cycle"]]),
                     "scale": "linear", "limits": None},
                    {"id": "y", "label": y_label, "unit": y_unit,
                     "scale": "linear", "limits": None},
                ]
                if "efficiency" in cols:
                    axes.append({"id": "y2", "label": header[cols["efficiency"]],
                                 "unit": "%", "scale": "linear", "limits": None})
                panels.append({
                    "id": "panel_cycling", "kind": "cycling",
                    "title": "循环性能",
                    "axes": axes, "series": series,
                    "legend": {"loc": "best",
                               "items": [{"label": s["label"],
                                          "series_id": s["id"]} for s in series]},
                    "annotations": [],
                })

    if not panels:
        warnings.append("未能从材料构建任何图面；请人工核对数据列名")

    model = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "task_hint": "电池充放电与循环性能作图",
        "figure": {
            "title": None,
            "size_cm": [17, 6],
            "ncols": len(panels) if panels else 1,
            "nrows": 1,
            "style": {
                "font_family": "Arial, Helvetica, sans-serif",
                "font_size": 10,
                "tick_font_size": 9,
                "colors": DEFAULT_COLORS,
                "grid": True,
                "linewidth": 1.3,
            },
            "panels": panels,
        },
        "provenance": [
            {"series_id": s["id"], "evidence_id": s["evidence_id"],
             "source_ref": s.get("source_ref", "")}
            for p in panels for s in p.get("series", [])
        ],
        "evidence_map": evidence,
        "sources": sources,
    }
    return model, evidence, warnings


# --------------------------------------------------------------------------
# SVG 渲染器
# --------------------------------------------------------------------------

class _Scale:
    def __init__(self, lo, hi, pix_lo, pix_hi, invert=False):
        self.lo = float(lo)
        self.hi = float(hi)
        self.pix_lo = float(pix_lo)
        self.pix_hi = float(pix_hi)
        self.invert = bool(invert)

    def map(self, v):
        if self.hi == self.lo:
            return (self.pix_lo + self.pix_hi) / 2.0
        t = (float(v) - self.lo) / (self.hi - self.lo)
        if self.invert:
            t = 1.0 - t
        return self.pix_lo + t * (self.pix_hi - self.pix_lo)


def _render_panel(panel, x, y, w, h, style):
    """在 (x,y,w,h) 区域绘制单个 panel，返回 SVG 元素字符串列表。"""
    out = []
    fs = style.get("font_size", 10)
    tfs = style.get("tick_font_size", 9)
    colors = style.get("colors", DEFAULT_COLORS)
    grid = style.get("grid", True)
    lw = style.get("linewidth", 1.3)

    axes = panel.get("axes", [])
    dual = any(a.get("id") == "y2" for a in axes)
    ml = 62.0
    mr = 62.0 if dual else 20.0
    mt = 36.0
    mb = 48.0
    plot_x = x + ml
    plot_y = y + mt
    plot_w = w - ml - mr
    plot_h = h - mt - mb

    scales = {}
    for a in axes:
        aid = a["id"]
        b = a.get("_bounds") or [0, 1]
        lo, hi = b[0], b[1]
        if lo is None or hi is None or hi <= lo:
            lo, hi = 0.0, 1.0
        if aid == "x":
            scales[aid] = _Scale(lo, hi, plot_x, plot_x + plot_w)
        elif aid == "y":
            scales[aid] = _Scale(lo, hi, plot_y + plot_h, plot_y, invert=True)
        elif aid == "y2":
            scales[aid] = _Scale(lo, hi, plot_y + plot_h, plot_y, invert=True)

    # 背景
    out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
               'fill="#ffffff" stroke="none"/>' % (x, y, w, h))

    # 网格
    if grid and "x" in scales and "y" in scales:
        xt = _nice_ticks(scales["x"].lo, scales["x"].hi)
        yt = _nice_ticks(scales["y"].lo, scales["y"].hi)
        for v in xt:
            px = scales["x"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#e3e3e3" stroke-width="0.6"/>'
                       % (px, plot_y, px, plot_y + plot_h))
        for v in yt:
            py = scales["y"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#e3e3e3" stroke-width="0.6"/>'
                       % (plot_x, py, plot_x + plot_w, py))

    # 轴框
    out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
               'fill="none" stroke="#000000" stroke-width="0.8"/>'
               % (plot_x, plot_y, plot_w, plot_h))

    # 刻度与刻度标签
    if "x" in scales:
        xt = _nice_ticks(scales["x"].lo, scales["x"].hi)
        for v in xt:
            px = scales["x"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#000000" stroke-width="0.7"/>'
                       % (px, plot_y + plot_h, px, plot_y + plot_h + 4))
            out.append('<text x="%.2f" y="%.2f" text-anchor="middle" '
                       'font-family="%s" font-size="%d" fill="#000000">%s</text>'
                       % (px, plot_y + plot_h + 16, esc(style["font_family"]),
                          tfs, esc(_fmt_tick(v))))
    for aid in ("y", "y2"):
        if aid not in scales:
            continue
        yt = _nice_ticks(scales[aid].lo, scales[aid].hi)
        anchor_x = plot_x - 6 if aid == "y" else plot_x + plot_w + 6
        anchor = "end" if aid == "y" else "start"
        for v in yt:
            py = scales[aid].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#000000" stroke-width="0.7"/>'
                       % (plot_x - 4 if aid == "y" else plot_x + plot_w,
                          py, plot_x if aid == "y" else plot_x + plot_w + 4, py))
            out.append('<text x="%.2f" y="%.2f" text-anchor="%s" '
                       'font-family="%s" font-size="%d" fill="#000000">%s</text>'
                       % (anchor_x, py + tfs * 0.35, anchor,
                          esc(style["font_family"]), tfs, esc(_fmt_tick(v))))

    # 轴标签
    def _axis_label(aid):
        a = next((aa for aa in axes if aa["id"] == aid), None)
        if not a:
            return None
        lbl = a.get("label") or ""
        if a.get("unit"):
            lbl = "%s (%s)" % (lbl, a["unit"])
        return lbl

    xlbl = _axis_label("x")
    if xlbl:
        out.append('<text x="%.2f" y="%.2f" text-anchor="middle" '
                   'font-family="%s" font-size="%d" fill="#000000">%s</text>'
                   % (plot_x + plot_w / 2, y + h - 8, esc(style["font_family"]),
                      fs, esc(xlbl)))
    ylbl = _axis_label("y")
    if ylbl:
        out.append('<text transform="rotate(-90 %.2f %.2f)" x="%.2f" y="%.2f" '
                   'text-anchor="middle" font-family="%s" font-size="%d" '
                   'fill="#000000">%s</text>'
                   % (x + 14, plot_y + plot_h / 2, x + 14, plot_y + plot_h / 2,
                      esc(style["font_family"]), fs, esc(ylbl)))
    y2lbl = _axis_label("y2")
    if y2lbl:
        out.append('<text transform="rotate(-90 %.2f %.2f)" x="%.2f" y="%.2f" '
                   'text-anchor="middle" font-family="%s" font-size="%d" '
                   'fill="#000000">%s</text>'
                   % (x + w - 14, plot_y + plot_h / 2, x + w - 14,
                      plot_y + plot_h / 2, esc(style["font_family"]), fs,
                      esc(y2lbl)))

    # 序列
    for idx, s in enumerate(panel.get("series", [])):
        xs = s.get("x") or []
        ys = s.get("y") or []
        xa = s.get("x_axis", "x")
        ya = s.get("y_axis", "y")
        if xa not in scales or ya not in scales:
            continue
        sx, sy = scales[xa], scales[ya]
        color = s.get("color") or colors[idx % len(colors)]
        kind = s.get("kind", "line")
        pts = []
        for vx, vy in zip(xs, ys):
            if vx is None or vy is None:
                continue
            pts.append((sx.map(vx), sy.map(vy)))
        if not pts:
            continue
        eid = s.get("evidence_id", "")
        sref = s.get("source_ref", "")
        attrs = 'data-evidence-id="%s" data-source-ref="%s"' % (esc(eid), esc(sref))
        if kind == "scatter":
            mrk = s.get("marker", "circle")
            msize = s.get("markersize", 3.0)
            for (px, py) in pts:
                out.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s" '
                           'stroke="none" %s/>'
                           % (px, py, msize, color, attrs))
        else:
            d = "M %.2f %.2f " % pts[0] + " ".join("L %.2f %.2f" % (px, py)
                                                   for (px, py) in pts[1:])
            out.append('<path d="%s" fill="none" stroke="%s" stroke-width="%.2f" '
                       '%s/>' % (d, color, s.get("linewidth", lw), attrs))

    # 图例
    legend = panel.get("legend")
    if legend and legend.get("items"):
        items = legend["items"]
        lx = plot_x + 8
        ly = plot_y + 8
        line_h = 16
        out.append('<g data-legend="true">')
        for i, it in enumerate(items):
            color = colors[i % len(colors)]
            cy = ly + i * line_h
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="%s" stroke-width="2.0"/>' % (lx, cy, lx + 16, cy, color))
            out.append('<text x="%.2f" y="%.2f" font-family="%s" font-size="%d" '
                       'fill="#000000">%s</text>'
                       % (lx + 20, cy + 3.5, esc(style["font_family"]), tfs,
                          esc(it.get("label", ""))))
        out.append('</g>')

    # 标题
    if panel.get("title"):
        out.append('<text x="%.2f" y="%.2f" text-anchor="middle" '
                   'font-family="%s" font-size="%d" font-weight="bold" '
                   'fill="#000000">%s</text>'
                   % (plot_x + plot_w / 2, y + 16, esc(style["font_family"]),
                      fs, esc(panel["title"])))

    # 注释
    for ann in panel.get("annotations", []):
        px = scales.get("x").map(ann["x"]) if ann.get("x") is not None else plot_x + 8
        py = scales.get("y").map(ann["y"]) if ann.get("y") is not None else plot_y + 20
        out.append('<text x="%.2f" y="%.2f" text-anchor="%s" font-family="%s" '
                   'font-size="%d" fill="#000000">%s</text>'
                   % (px, py, ann.get("align", "start"),
                      esc(style["font_family"]), tfs, esc(ann.get("text", ""))))
    return out


def render_svg(model, out_path):
    fig = model.get("figure", {})
    panels = fig.get("panels", [])
    size_cm = fig.get("size_cm", [17, 6])
    ncols = int(fig.get("ncols") or max(1, len(panels)))
    nrows = int(fig.get("nrows") or 1)
    style = fig.get("style", {})

    w_cm = float(size_cm[0]) if len(size_cm) > 0 else 17
    h_cm = float(size_cm[1]) if len(size_cm) > 1 else 6
    w_px = int(round(w_cm / 2.54 * 96))
    h_px = int(round(h_cm / 2.54 * 96))

    if not panels:
        w_px, h_px = 800, 400
    else:
        panels = _collect_bounds(panels)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'width="%d" height="%d" viewBox="0 0 %d %d" '
                 'data-schema="figure-model-v1">' % (w_px, h_px, w_px, h_px))
    parts.append('<defs><style>text{font-family:%s;}</style></defs>'
                 % esc(style.get("font_family", "Arial, sans-serif")))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>'
                 % (w_px, h_px))

    if not panels:
        parts.append('<text x="40" y="60" font-size="14" fill="#333333">'
                     '无可用图面（材料缺失或列未识别）</text>')
    else:
        n = len(panels)
        rows = nrows
        cols = ncols
        pw = w_px / cols
        ph = h_px / rows
        for i, panel in enumerate(panels):
            r = i // cols
            c = i % cols
            parts.extend(_render_panel(panel, c * pw, r * ph, pw, ph, style))

    if fig.get("title"):
        parts.append('<text x="%.2f" y="22" text-anchor="middle" '
                     'font-family="%s" font-size="13" font-weight="bold" '
                     'fill="#000000">%s</text>'
                     % (w_px / 2, esc(style.get("font_family", "Arial")),
                        esc(fig["title"])))

    parts.append('</svg>')

    d = os.path.dirname(os.path.abspath(out_path)) or "."
    os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return out_path


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        elements = list(root.iter())
        tags = {}
        for e in elements:
            tag = e.tag.split("}")[-1]
            tags[tag] = tags.get(tag, 0) + 1
        return {
            "root": root.tag.split("}")[-1],
            "elements": len(elements),
            "viewBox": root.get("viewBox", ""),
            "tags": tags,
            "parsed": True,
        }
    except Exception as e:
        return {"parsed": False, "error": str(e)}


# --------------------------------------------------------------------------
# 导出（外部渲染器经 subprocess）
# --------------------------------------------------------------------------

def _run(cmd, timeout=180):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return None, b"", b"tool not found"
    except Exception as e:
        return -999, b"", str(e).encode("utf-8", "replace")


def _try_png(svg, png):
    attempts = [
        ["rsvg-convert", "-w", "1600", "-o", png, svg],
        ["inkscape", svg, "--export-type=png", "--export-filename=" + png,
         "--export-width=1600"],
    ]
    for cmd in attempts:
        rc, _o, _e = _run(cmd)
        if rc == 0 and os.path.exists(png) and os.path.getsize(png) > 0:
            return " ".join(cmd)
    # cairosvg via python
    code = ("import cairosvg,sys;"
            "cairosvg.svg2png(url=sys.argv[1],write_to=sys.argv[2],"
            "output_width=1600)")
    rc, _o, _e = _run([sys.executable, "-c", code, svg, png])
    if rc == 0 and os.path.exists(png) and os.path.getsize(png) > 0:
        return "cairosvg"
    return None


def _try_pdf(svg, pdf):
    attempts = [
        ["rsvg-convert", "-f", "pdf", "-o", pdf, svg],
        ["inkscape", svg, "--export-type=pdf", "--export-filename=" + pdf],
    ]
    for cmd in attempts:
        rc, _o, _e = _run(cmd)
        if rc == 0 and os.path.exists(pdf) and os.path.getsize(pdf) > 0:
            return " ".join(cmd)
    code = ("import cairosvg,sys;"
            "cairosvg.svg2pdf(url=sys.argv[1],write_to=sys.argv[2])")
    rc, _o, _e = _run([sys.executable, "-c", code, svg, pdf])
    if rc == 0 and os.path.exists(pdf) and os.path.getsize(pdf) > 0:
        return "cairosvg"
    return None


def export_svg(svg_path, out_dir, work_dir):
    base = os.path.splitext(os.path.basename(svg_path))[0]
    records = []
    inv = svg_inventory(svg_path)
    try:
        vb = inv.get("viewBox", "")
        parts = vb.split()
        w_px = int(float(parts[2])) if len(parts) >= 4 else 1600
        h_px = int(float(parts[3])) if len(parts) >= 4 else 1000
    except Exception:
        w_px, h_px = 1600, 1000

    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")
    tool_png = _try_png(svg_path, png)
    if tool_png:
        records.append({
            "path": base + ".png", "format": "png",
            "width_px": w_px, "height_px": h_px, "dpi": None,
            "color_space": "RGB", "font_check": "rasterized",
            "tool": tool_png, "status": "ok", "note": "",
        })
    else:
        records.append({
            "path": base + ".png", "format": "png", "status": "failed",
            "reason": "未找到可用渲染器（rsvg-convert/inkscape/cairosvg）",
            "note": "保留 SVG 源文件，不伪造 PNG",
        })
    tool_pdf = _try_pdf(svg_path, pdf)
    if tool_pdf:
        records.append({
            "path": base + ".pdf", "format": "pdf", "tool": tool_pdf,
            "status": "ok", "font_check": "embedded-or-subset", "note": "",
        })
    else:
        records.append({
            "path": base + ".pdf", "format": "pdf", "status": "failed",
            "reason": "未找到可用渲染器", "note": "保留 SVG 源文件",
        })
    return records


# --------------------------------------------------------------------------
# 校验与合并
# --------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not res:
        issues.append("result.json 缺失或不可解析")
        return issues, warnings
    for k in ("case_id", "status"):
        if not res.get(k):
            issues.append("缺少必填字段 %s" % k)
    if res.get("status") not in (
            "complete", "partial", "failed", "insufficient_evidence",
            "input_error"):
        warnings.append("status 非标准值: %r" % res.get("status"))
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 locator/quote" % i)
    for i, pv in enumerate(res.get("provenance", [])):
        if not pv.get("source_ref"):
            issues.append("provenance[%d] 缺 source_ref" % i)
    for po in res.get("primary_outputs", []):
        p = po.get("path", "")
        full = os.path.join(output_dir, os.path.basename(p))
        if not os.path.exists(full):
            issues.append("主产物缺失: %s" % p)
    for ef in res.get("export_files", []):
        if ef.get("status") == "ok":
            full = os.path.join(output_dir, os.path.basename(ef.get("path", "")))
            if not os.path.exists(full):
                issues.append("导出文件缺失: %s" % ef.get("path"))
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path)
    if res is None:
        res = make_skeleton({"case_id": "unknown", "case_keys": [],
                             "output_contract": None})
    ev_obj = load_json(evidence_path) if evidence_path else None
    spec_obj = load_json(spec_path) if spec_path else None

    if isinstance(ev_obj, dict):
        res["evidence_map"] = ev_obj.get("evidence_map", [])
        res["provenance"] = ev_obj.get("provenance", [])
        res["sources"] = ev_obj.get("sources", [])
    if isinstance(spec_obj, dict):
        res["figure_model_path"] = spec_path
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map/provenance/figure_model 到 result.json",
    })
    # 状态判定
    if res.get("errors"):
        res["status"] = "failed"
    elif not res.get("primary_outputs") and not res.get("editable_source_files"):
        res["status"] = "failed"
    elif res.get("uncertainty"):
        res["status"] = "partial"
    elif res.get("export_files") and any(e.get("status") == "failed"
                                         for e in res["export_files"]):
        res["status"] = "partial"
    else:
        res["status"] = "complete"
    res.setdefault("runtime", {})["finished_at"] = now_iso()
    save_json(result_path, res)
    return res


def build_plan(summary, materials, model):
    """生成可复核的执行计划 plan.json。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": summary.get("case_id", "unknown"),
        "created_at": now_iso(),
        "goal": "电池充放电与循环性能作图",
        "plot_types": [p.get("kind") for p in model.get("figure", {}).get("panels", [])],
        "steps": [
            {"no": 1, "action": "scaffold",
             "input": "/input/case.json + /input/task.md",
             "output": "/app/output/result.json", "note": "先落盘 partial 骨架"},
            {"no": 2, "action": "extract",
             "input": "材料数据文件", "output": "figure_model.json + evidence_map.json"},
            {"no": 3, "action": "render",
             "input": "figure_model.json", "output": "figure.svg"},
            {"no": 4, "action": "export", "input": "figure.svg",
             "output": "figure.png/pdf"},
            {"no": 5, "action": "validate+merge",
             "input": "result.json + 产物", "output": "终版 result.json"},
        ],
        "data_sources": model.get("sources", []),
        "assumptions": [],
        "decisions": [
            {"decision": "以 figure_model.json 作为机器可校验中间表示",
             "reason": "模型与渲染解耦，改数据/改模型可重绘，可独立 diff/审计"},
        ],
    }
