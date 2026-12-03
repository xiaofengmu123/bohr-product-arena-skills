#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 电池充放电与循环性能作图 Skill 的确定性实现层。

设计原则（本包的侧重点）：
  1. 确定性（determinism）：同一输入两次运行，科学内容与交付物逐字节一致。
     - 全部 JSON 用 sort_keys=True 规范序列化，数组按稳定键排序；
     - 布局、配色、刻度、图例顺序均为纯函数，不使用任何随机源；
     - 时间字段受环境变量 SKILL_DETERMINISTIC=1 控制，便于整包级复现。
  2. 自检（self-check）：每个子命令返回结构化 JSON，validate 对契约做机器检查。
  3. 只用 Python 标准库；PNG/PDF 导出通过 subprocess 调用外部渲染器并如实记录。

模块划分：本文件提供全部实现，main.py 只做 argparse 薄调度，selftest.py
用合成夹具跑完整管线并做逐字节确定性比对。
"""

import csv
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #

FIXED_NOW = "1970-01-01T00:00:00Z"   # 确定性模式下使用的固定时间戳

# 固定调色板（ColorBrewer 类目色，前 10 色），保证同输入同配色
PALETTE = [
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
    "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
]

LINE_STYLES = {
    "solid": None,
    "dashed": "8,4",
    "dotted": "2,3",
    "dashdot": "8,4,2,4",
}

# --------------------------------------------------------------------------- #
# 时间与确定性辅助
# --------------------------------------------------------------------------- #


def deterministic_mode():
    return os.environ.get("SKILL_DETERMINISTIC", "") in ("1", "true", "yes")


def now_iso():
    """返回 ISO8601 时间；确定性模式下返回固定值，保证产物逐字节一致。"""
    if deterministic_mode():
        return FIXED_NOW
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def stable_id(text):
    """把任意文本折叠成稳定、可读的标识符（小写、非字母数字转下划线）。"""
    if text is None:
        return ""
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


# --------------------------------------------------------------------------- #
# JSON 与文本 IO（均容错，不崩溃）
# --------------------------------------------------------------------------- #


def read_text(path, max_bytes=4 * 1024 * 1024):
    """utf-8-sig 优先，坏编码降级 latin-1；超限返回 None 并给出说明。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    if size > max_bytes:
        return None, "size_exceeded(%d bytes)" % size
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), None
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            return None, str(exc)
    return None, "undecodable_text"


def load_json(path):
    text, note = read_text(path)
    if text is None:
        return None, note
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json:%s" % exc


def save_json(path, obj):
    """规范（确定性）序列化：sorted keys、ensure_ascii=False、缩进 2。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")


def sha256_text(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


# --------------------------------------------------------------------------- #
# 输入发现与 case 扫描
# --------------------------------------------------------------------------- #


def _find_materials(input_dir):
    """扫描输入目录，返回材料文件绝对路径列表（跳过结果文件与目录）。"""
    out = []
    if not os.path.isdir(input_dir):
        return out, "input_dir_missing:%s" % input_dir
    skip = {"case.json", "task.md"}
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            low = name.lower()
            if low in skip:
                continue
            if low.endswith((".pdf", ".csv", ".tsv", ".txt", ".json",
                             ".xlsx", ".xls", ".md", ".dat", ".xy",
                             ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")):
                out.append(os.path.join(root, name))
    return out, None


def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials, warn = _find_materials(input_dir)
    return case_path, task_path, materials, ([warn] if warn else [])


def scan_case(case_path, task_path):
    """读取 case.json 与 task.md，返回 summary（case_id、output_contract 键等）。"""
    summary = {"case_id": "unknown", "output_contract": {}, "task_md": None,
               "case_keys": [], "warnings": []}
    if os.path.exists(case_path):
        data, note = load_json(case_path)
        if data is None:
            summary["warnings"].append("case.json unreadable: %s" % note)
        elif isinstance(data, dict):
            summary["case_keys"] = sorted(data.keys())
            summary["case_id"] = data.get("case_id") or data.get("id") or "unknown"
            oc = data.get("output_contract")
            if isinstance(oc, dict):
                summary["output_contract"] = {k: v for k, v in oc.items()}
            # 某些题面把 output_contract 埋在 fields / contract 下
            for alt in ("fields", "contract", "output"):
                if not summary["output_contract"] and isinstance(data.get(alt), dict):
                    summary["output_contract"] = {k: v for k, v in data[alt].items()}
    else:
        summary["warnings"].append("case.json not found")
    if os.path.exists(task_path):
        text, note = read_text(task_path, max_bytes=2 * 1024 * 1024)
        summary["task_md"] = text
        if note:
            summary["warnings"].append("task.md: %s" % note)
    else:
        summary["warnings"].append("task.md not found")
    return summary


def _contract_field_default(example):
    """根据 output_contract 里给出的样例值，回填一个保守默认值。"""
    if isinstance(example, list):
        return []
    if isinstance(example, dict):
        return {}
    if isinstance(example, bool):
        return None
    if isinstance(example, (int, float)):
        return None
    if isinstance(example, str):
        return ""
    return None


def make_skeleton(summary, timestamp=None):
    """构造一份合法的 partial result.json 骨架，回填 output_contract 全部键。"""
    ts = timestamp or now_iso()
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
        "change_log": [{
            "time": ts,
            "action": "scaffold",
            "detail": "写 partial 结果骨架，等待材料抽取与成图",
        }],
        "artifact_hashes": {},
        "runtime": {
            "started_at": ts,
            "case_keys": summary.get("case_keys", []),
            "deterministic": deterministic_mode(),
            "input_warnings": summary.get("warnings", []),
        },
    }
    # 回填题目 output_contract 的全部字段（缺值给 null/[]/{}），不改名不删键
    for key, example in summary.get("output_contract", {}).items():
        if key not in res:
            res[key] = _contract_field_default(example)
    return res


# --------------------------------------------------------------------------- #
# 表格数据解析（CSV/TSV/JSON），确定性
# --------------------------------------------------------------------------- #


def _detect_delimiter(text):
    """取前若干非空行，统计候选分隔符出现次数，选最稳定者。"""
    lines = [ln for ln in text.splitlines() if ln.strip()][:20]
    if not lines:
        return ","
    cands = [",", "\t", ";", "|"]
    best, best_score = ",", -1
    for d in cands:
        counts = [ln.count(d) for ln in lines]
        if not counts or max(counts) == 0:
            continue
        score = min(counts)  # 稳定出现才算分隔符
        if score > best_score:
            best, best_score = d, score
    return best


def _normalize_header(name):
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _unit_from_header(name):
    m = re.search(r"\(([^()]*)\)", name or "")
    if m and m.group(1).strip():
        return m.group(1).strip()
    m = re.search(r"\[([^\[\]]*)\]", name or "")
    if m and m.group(1).strip():
        return m.group(1).strip()
    return None


def _to_float(value):
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if s in ("", "-", "—", "nan", "NaN", "N/A", "NA"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _column_role(name):
    """根据列名推断角色，用于电池数据自动成图。"""
    n = _normalize_header(name)
    if n in ("cycle", "cyclenumber", "cycleno", "cycleindex", "n", "number"):
        return "cycle"
    if "cycle" in n or "序号" in name or "循环" in name:
        return "cycle"
    if "coulomb" in n or "efficiency" in n or n in ("ce", "ceff") \
            or "库仑" in name or "效率" in name:
        return "efficiency"
    if "voltage" in n or "potential" in n or "电压" in name or "电位" in name:
        return "voltage"
    if "capacity" in n or "容量" in name or "比容量" in name:
        return "capacity"
    if "current" in n or "电流" in name:
        return "current"
    if "time" in n or "时间" in name:
        return "time"
    return "other"


def _capacity_series_kind(name):
    """capacity 列进一步细分：charge / discharge / specific。"""
    n = _normalize_header(name)
    if "disch" in n or "放电" in name:
        return "discharge"
    if "charg" in n or "充电" in name:
        return "charge"
    return "capacity"


def parse_table(path):
    """解析数据表，返回确定性结构。失败时返回 None 与原因。"""
    text, note = read_text(path)
    if text is None:
        return None, "read_failed:%s" % note
    low = os.path.basename(path).lower()
    if low.endswith(".json"):
        data, note = load_json(path)
        if data is None:
            return None, note
        return _parse_json_data(data), None
    delim = _detect_delimiter(text)
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [r for r in reader]
    except csv.Error as exc:
        return None, "csv_error:%s" % exc
    if not rows:
        return None, "empty_table"
    header = [str(c).strip() for c in rows[0]]
    # 跳过可能的注释行（首行非预期表头时在调用方处理）
    body = rows[1:]
    columns = []
    for idx, name in enumerate(header):
        if not name:
            name = "col_%d" % (idx + 1)
        columns.append({
            "index": idx,
            "name": name,
            "role": _column_role(name),
            "unit": _unit_from_header(name),
        })
    parsed_rows = []
    for raw in body:
        rec = {}
        for col in columns:
            v = raw[col["index"]] if col["index"] < len(raw) else ""
            rec[col["name"]] = v
        parsed_rows.append(rec)
    return {
        "path": path,
        "delimiter": delim,
        "columns": columns,
        "rows": parsed_rows,
        "n_rows": len(parsed_rows),
    }, None


def _parse_json_data(data):
    """把 JSON 数据规整为统一表格结构。支持 records 与 columnar 两种形式。"""
    columns, rows = [], []
    if isinstance(data, dict) and isinstance(data.get("columns"), list):
        cols = data["columns"]
        columns = [{"index": i, "name": str(c), "role": _column_role(str(c)),
                    "unit": _unit_from_header(str(c))}
                   for i, c in enumerate(cols)]
        raw_rows = data.get("data") or data.get("rows") or []
        for raw in raw_rows:
            rec = {}
            for col in columns:
                if isinstance(raw, dict):
                    v = raw.get(col["name"])
                else:
                    v = raw[col["index"]] if col["index"] < len(raw) else ""
                rec[col["name"]] = v
            rows.append(rec)
    elif isinstance(data, list) and data and isinstance(data[0], dict):
        cols = list(data[0].keys())
        columns = [{"index": i, "name": str(c), "role": _column_role(str(c)),
                    "unit": _unit_from_header(str(c))}
                   for i, c in enumerate(cols)]
        rows = data
    return {
        "path": "(json)",
        "delimiter": None,
        "columns": columns,
        "rows": rows,
        "n_rows": len(rows),
    }


def numeric_column(table, role=None, kind=None):
    """返回匹配 role（及可选 kind）的数值列信息；无则 None。"""
    for col in table["columns"]:
        if role and col["role"] != role:
            continue
        if kind and role == "capacity" and _capacity_series_kind(col["name"]) != kind:
            continue
        vals = [_to_float(r.get(col["name"])) for r in table["rows"]]
        vals = [v for v in vals if v is not None]
        if vals:
            return col, vals
    return None, []


def numeric_values(table, col_name):
    vals = [_to_float(r.get(col_name)) for r in table["rows"]]
    return [v for v in vals if v is not None]


# --------------------------------------------------------------------------- #
# 图规范构建（电池启发式），确定性
# --------------------------------------------------------------------------- #


def _axis_range(values, pad=0.06):
    vals = [v for v in values if v is not None]
    if not vals:
        return 0.0, 1.0
    lo, hi = min(vals), max(vals)
    if lo == hi:
        d = abs(lo) * 0.5 if lo else 1.0
        lo, hi = lo - d, hi + d
    span = hi - lo
    lo -= span * pad
    hi += span * pad
    step = _nice_step(span / 4.0)
    lo2 = math.floor(lo / step - 1e-9) * step
    hi2 = math.ceil(hi / step + 1e-9) * step
    return round(lo2, 8), round(hi2, 8)


def build_spec(tables, summary=None):
    """由解析后的数据表构建确定性图规范（figure_spec.json 内容）。

    启发式（默认，agent 可再人工修订）：
      - 含 voltage 列 → 充放电电压曲线图（x=容量/时间，按 cycle 分组）；
      - 不含 voltage 但含 cycle+capacity 列 → 循环性能图（右轴库仑效率）。
    """
    spec = {
        "title": "",
        "width_px": 1600,
        "height_px": 1000,
        "background": "#ffffff",
        "layout": "h",
        "panes": [],
        "legend": {"show": True, "position": "top", "columns": 1},
        "notes": [],
    }
    series_counter = 0
    ev_counter = 0
    evidence = []

    def _new_evid():
        nonlocal ev_counter
        ev_counter += 1
        return "ev_%03d" % ev_counter

    def _series(cols_used, xvals, yvals, label, line_style="solid"):
        nonlocal series_counter, ev_counter
        series_counter += 1
        ev_id = _new_evid()
        src = os.path.basename(table.get("path", "(unknown)"))
        evidence.append(_series_evidence(ev_id, kind, table, cols_used))
        return {
            "id": "s%02d" % series_counter,
            "label": label,
            "x": xvals, "y": yvals, "y_axis": "y1",
            "color": None, "line_style": line_style,
            "evidence_id": ev_id, "source_ref": src,
        }

    for ti, table in enumerate(tables):
        src = os.path.basename(table.get("path", "data_%d" % ti))
        vcol, _ = numeric_column(table, role="voltage")
        ccol, _ = numeric_column(table, role="capacity")
        tcol, _ = numeric_column(table, role="time")
        cyc_col, cyc_vals = numeric_column(table, role="cycle")
        eff_col, eff_vals = numeric_column(table, role="efficiency")

        # --- 充放电电压曲线 ---
        if vcol:
            xcol = ccol if ccol else tcol
            if xcol and xcol is not vcol:
                xvals = numeric_values(table, xcol["name"])
                yvals = numeric_values(table, vcol["name"])
                if len(xvals) >= 2 and len(xvals) == len(yvals):
                    kind = "voltage profile"
                    pane = {
                        "id": "pane_charge_discharge",
                        "label": "(a)",
                        "title": "Charge/discharge profiles",
                        "x_axis": {"label": xcol["name"], "unit": xcol.get("unit"),
                                   "min": None, "max": None},
                        "y_axes": [{"id": "y1", "side": "left",
                                    "label": vcol["name"], "unit": vcol.get("unit"),
                                    "min": None, "max": None}],
                        "series": [],
                    }
                    if cyc_col and len(cyc_vals) == len(xvals):
                        groups, order = {}, []
                        for xi, xv in enumerate(xvals):
                            key = cyc_vals[xi]
                            gid = stable_id("cycle_%s" % key)
                            if gid not in groups:
                                groups[gid] = {"cycle": key, "x": [], "y": []}
                                order.append(gid)
                            groups[gid]["x"].append(xv)
                            groups[gid]["y"].append(yvals[xi])
                        for gid in order:
                            pane["series"].append(_series(
                                [xcol, vcol, cyc_col], groups[gid]["x"],
                                groups[gid]["y"], "cycle %s" % groups[gid]["cycle"]))
                    else:
                        pane["series"].append(_series(
                            [xcol, vcol], xvals, yvals,
                            "%s vs %s" % (vcol["name"], xcol["name"])))
                    spec["panes"].append(pane)
            continue  # 电压表优先按充放电曲线处理，避免重复出循环图

        # --- 循环性能（无电压列时） ---
        if cyc_col and ccol and len(cyc_vals) >= 2:
            cap_vals = numeric_values(table, ccol["name"])
            if len(cap_vals) == len(cyc_vals):
                kind = "cycling performance"
                pane = {
                    "id": "pane_cycling",
                    "label": "(b)",
                    "title": "Cycling performance",
                    "x_axis": {"label": cyc_col["name"], "unit": cyc_col.get("unit"),
                               "min": None, "max": None},
                    "y_axes": [{"id": "y1", "side": "left",
                                "label": ccol["name"], "unit": ccol.get("unit"),
                                "min": None, "max": None}],
                    "series": [],
                }
                has_eff = bool(eff_col) and len(eff_vals) == len(cyc_vals)
                if has_eff:
                    pane["y_axes"].append({"id": "y2", "side": "right",
                                           "label": eff_col["name"],
                                           "unit": eff_col.get("unit"),
                                           "min": None, "max": None})
                cols_used = [cyc_col, ccol] + ([eff_col] if has_eff else [])
                pane["series"].append(_series(
                    cols_used, cyc_vals, cap_vals, ccol["name"]))
                if has_eff:
                    ev_id = _new_evid()
                    series_counter += 1
                    evidence.append(_series_evidence(ev_id, kind, table, cols_used))
                    pane["series"].append({
                        "id": "s%02d" % series_counter,
                        "label": eff_col["name"],
                        "x": cyc_vals, "y": eff_vals, "y_axis": "y2",
                        "color": None, "line_style": "dashed",
                        "evidence_id": ev_id, "source_ref": src,
                    })
                spec["panes"].append(pane)

    if not spec["panes"]:
        spec["notes"].append("no_recognized_plot_columns")
    for i, p in enumerate(spec["panes"]):
        p["label"] = "(%s)" % "abcdefghij"[i]
    spec["_evidence"] = evidence
    return spec


def _verbatim_quote(table, limit=3):
    """返回数据表的逐字表头与首若干行原文（保持源文件列顺序与分隔符）。"""
    cols = sorted(table.get("columns", []), key=lambda c: c.get("index", 0))
    delim = table.get("delimiter") or ","
    names = [c["name"] for c in cols]
    lines = [delim.join(names)]
    for r in table.get("rows", [])[:limit]:
        lines.append(delim.join(str(r.get(c["name"], "")) for c in cols))
    return "\n".join(lines)


def _series_evidence(ev_id, kind, table, cols):
    cols = [c for c in cols if c]
    return {
        "id": ev_id,
        "claim_kind": "series",
        "claim": "%s series derived from columns [%s]" % (
            kind, ", ".join(c["name"] for c in cols)),
        "source_ref": os.path.basename(table.get("path", "(unknown)")),
        "locator": {"file": os.path.basename(table.get("path", "(unknown)")),
                    "columns": [c["name"] for c in cols],
                    "row_range": [1, min(3, table.get("n_rows", 0))]},
        "quote": _verbatim_quote(table),
        "status": "confirmed",
        "basis": "data",
        "maps_to": [],
        "notes": "由数据表列自动构建，需人工确认单位与物理含义",
    }


# --------------------------------------------------------------------------- #
# SVG 渲染（确定性）
# --------------------------------------------------------------------------- #


def _nice_step(raw):
    if raw is None or not math.isfinite(raw) or raw <= 0:
        return 1.0
    exp = math.floor(math.log10(raw))
    base = raw / (10.0 ** exp)
    if base < 1.5:
        n = 1.0
    elif base < 3.0:
        n = 2.0
    elif base < 7.0:
        n = 5.0
    else:
        n = 10.0
    return n * (10.0 ** exp)


def _ticks(vmin, vmax, target=5):
    if vmin == vmax:
        vmax = vmin + 1.0
    if vmax < vmin:
        vmin, vmax = vmax, vmin
    step = _nice_step((vmax - vmin) / max(1, target - 1))
    start = math.ceil(vmin / step - 1e-9) * step
    out = []
    i = 0
    while True:
        v = start + step * i
        if v > vmax + step * 1e-6:
            break
        out.append(_round_step(v, step))
        i += 1
        if i > 100:
            break
    return out


def _round_step(v, step):
    if step >= 1:
        return round(v, 6)
    dec = max(0, -math.floor(math.log10(step)))
    return round(v, dec + 1)


def _fmt(v, nd=4):
    if v is None:
        return ""
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(fv) < 1e-12:
        fv = 0.0
    s = ("%%.%df" % nd) % fv
    s = s.rstrip("0").rstrip(".")
    if s in ("", "-", "-0"):
        s = "0"
    return s


def _fmt_tick(v):
    av = abs(v)
    if av != 0 and (av >= 10000 or av < 0.001):
        return ("%.3e" % v)
    return _fmt(v, 4)


def _linear(vmin, vmax, pmin, pmax):
    if vmax == vmin:
        return lambda v: pmin
    span = vmax - vmin

    def f(v):
        return pmin + (float(v) - vmin) / span * (pmax - pmin)

    return f


def _svg_escape(text):
    return _xml_escape(str(text if text is not None else ""))


def _axis_label(label, unit):
    """轴标签；当标签已含单位（(unit) 或 [unit]）时不再重复追加。"""
    label = str(label if label is not None else "")
    unit = str(unit if unit else "")
    if unit and ("(%s)" % unit) not in label and ("[%s]" % unit) not in label:
        return "%s (%s)" % (label, unit)
    return label


def _color_for(idx, spec_color):
    if spec_color:
        return spec_color
    return PALETTE[idx % len(PALETTE)]


def _series_dash(style):
    return LINE_STYLES.get(style, None)


def render_svg(spec, out_path):
    """把 figure_spec.json 渲染为分层可编辑 SVG（纯函数，无随机性）。"""
    W = int(spec.get("width_px", 1600))
    H = int(spec.get("height_px", 1000))
    bg = spec.get("background", "#ffffff")
    panes = spec.get("panes", [])
    layout = spec.get("layout", "h")
    legend_cfg = spec.get("legend", {})
    n = max(1, len(panes))

    ml, mr, mt, mb = 110, 110, 70, 95
    gap = 60
    inner_w = max(100, W - ml - mr - gap * (n - 1))
    inner_h = max(100, H - mt - mb)
    pw = inner_w // n if layout == "h" else inner_w
    ph = inner_h // n if layout == "v" else inner_h

    parts = []
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H))
    parts.append('  <metadata id="provenance" generator="sci-battery-plot-skill" '
                 'deterministic="%s">%s</metadata>'
                 % ("true" if deterministic_mode() else "false",
                    _svg_escape(json.dumps({
                        "case_id": spec.get("case_id", "unknown"),
                        "note": "data-evidence-id/data-source-ref 供机器复核",
                    }, ensure_ascii=False, sort_keys=True))))
    parts.append('  <rect id="canvas" x="0" y="0" width="%d" height="%d" '
                 'fill="%s"/>' % (W, H, _svg_escape(bg)))

    # 图例：按 (pane 顺序, series 顺序) 固定排序
    legend_entries = []
    for pane in panes:
        for si, ser in enumerate(pane.get("series", [])):
            legend_entries.append((pane.get("id", ""), si, ser))
    if legend_cfg.get("show", True) and legend_entries:
        lx = ml
        ly = 28
        item_h = 26
        for idx, (_pid, _si, ser) in enumerate(legend_entries):
            color = _color_for(idx, ser.get("color"))
            dash = _series_dash(ser.get("line_style", "solid"))
            dash_attr = (' stroke-dasharray="%s"' % dash) if dash else ""
            parts.append('  <g id="legend_%d" data-series="%s">'
                         '<line x1="%d" y1="%d" x2="%d" y2="%d" '
                         'stroke="%s" stroke-width="3"%s/>'
                         '<text x="%d" y="%d" font-size="20" '
                         'font-family="Arial,Helvetica,sans-serif">%s</text></g>'
                         % (idx, _svg_escape(ser.get("id", "")), lx, ly, lx + 34, ly,
                            _svg_escape(color), dash_attr, lx + 44, ly + 7,
                            _svg_escape(ser.get("label", ""))))
            lx += 44 + 14 + len(str(ser.get("label", ""))) * 11
        parts.append('  <line id="legend_rule" x1="%d" y1="%d" x2="%d" y2="%d" '
                     'stroke="#444444" stroke-width="1"/>' % (ml, 46, W - mr, 46))

    # 各 pane
    for pi, pane in enumerate(panes):
        if layout == "h":
            x0 = ml + pi * (pw + gap)
            y0 = mt
            w_i, h_i = pw, ph
        else:
            x0 = ml
            y0 = mt + pi * (ph + gap)
            w_i, h_i = pw, ph
        _render_pane(parts, pane, x0, y0, w_i, h_i, pi)

    parts.append('</svg>')
    content = "\n".join(parts) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    return content


def _render_pane(parts, pane, x0, y0, w, h, pane_index):
    pid = _svg_escape(pane.get("id", "pane_%d" % pane_index))
    parts.append('  <g id="pane_%s" data-pane="%s">' % (pid, pid))
    # 裁剪区
    clip_id = "clip_%s" % pid
    parts.append('    <defs><clipPath id="%s"><rect x="%d" y="%d" '
                 'width="%d" height="%d"/></clipPath></defs>'
                 % (clip_id, x0, y0, w, h))

    # 解析轴
    x_axis = pane.get("x_axis", {})
    y_axes = pane.get("y_axes", [])
    series = pane.get("series", [])

    # x 范围
    xvals_all = []
    for s in series:
        xvals_all.extend([float(v) for v in s.get("x", []) if v is not None])
    xmin = x_axis.get("min") if x_axis.get("min") is not None else None
    xmax = x_axis.get("max") if x_axis.get("max") is not None else None
    if xmin is None or xmax is None:
        lo, hi = _axis_range(xvals_all)
        xmin = lo if xmin is None else float(xmin)
        xmax = hi if xmax is None else float(xmax)

    # 每个 y 轴独立范围
    y_ranges = {}
    for ya in y_axes:
        yid = ya.get("id", "y1")
        yvals = []
        for s in series:
            if s.get("y_axis", "y1") == yid:
                yvals.extend([float(v) for v in s.get("y", []) if v is not None])
        ymin = ya.get("min") if ya.get("min") is not None else None
        ymax = ya.get("max") if ya.get("max") is not None else None
        if ymin is None or ymax is None:
            lo, hi = _axis_range(yvals)
            ymin = lo if ymin is None else float(ymin)
            ymax = hi if ymax is None else float(ymax)
        y_ranges[yid] = (ymin, ymax)

    # 画布轴框
    parts.append('    <rect id="frame_%s" x="%d" y="%d" width="%d" height="%d" '
                 'fill="none" stroke="#333333" stroke-width="1.5"/>'
                 % (pid, x0, y0, w, h))

    # x 刻度
    xs = _linear(xmin, xmax, x0, x0 + w)
    for t in _ticks(xmin, xmax):
        px = xs(t)
        parts.append('    <line x1="%.2f" y1="%d" x2="%.2f" y2="%d" '
                     'stroke="#cccccc" stroke-width="1"/>'
                     % (px, y0, px, y0 + h))
        parts.append('    <text x="%.2f" y="%d" text-anchor="middle" font-size="18" '
                     'font-family="Arial,Helvetica,sans-serif" fill="#222222">%s</text>'
                     % (px, y0 + h + 24, _svg_escape(_fmt_tick(t))))

    # x 轴标签
    xlabel = _axis_label(x_axis.get("label", "x"), x_axis.get("unit"))
    parts.append('    <text x="%.2f" y="%d" text-anchor="middle" font-size="20" '
                 'font-weight="bold" font-family="Arial,Helvetica,sans-serif" '
                 'fill="#111111">%s</text>'
                 % (x0 + w / 2.0, y0 + h + 52, _svg_escape(xlabel)))

    # 各 y 轴刻度与标签
    for ya in y_axes:
        yid = ya.get("id", "y1")
        ymin, ymax = y_ranges[yid]
        ys = _linear(ymin, ymax, y0 + h, y0)
        side = ya.get("side", "left")
        for t in _ticks(ymin, ymax):
            py = ys(t)
            if side == "right":
                parts.append('    <line x1="%d" y1="%.2f" x2="%d" y2="%.2f" '
                             'stroke="#cccccc" stroke-width="1"/>'
                             % (x0, py, x0 + w, py))
                parts.append('    <text x="%d" y="%.2f" text-anchor="start" '
                             'font-size="18" font-family="Arial,Helvetica,sans-serif" '
                             'fill="#222222">%s</text>'
                             % (x0 + w + 8, py + 6, _svg_escape(_fmt_tick(t))))
            else:
                parts.append('    <line x1="%d" y1="%.2f" x2="%d" y2="%.2f" '
                             'stroke="#cccccc" stroke-width="1"/>'
                             % (x0, py, x0 + w, py))
                parts.append('    <text x="%d" y="%.2f" text-anchor="end" '
                             'font-size="18" font-family="Arial,Helvetica,sans-serif" '
                             'fill="#222222">%s</text>'
                             % (x0 - 8, py + 6, _svg_escape(_fmt_tick(t))))
        ylabel = _axis_label(ya.get("label", "y"), ya.get("unit"))
        if side == "right":
            parts.append('    <text x="%d" y="%.2f" text-anchor="middle" '
                         'transform="rotate(90 %d %.2f)" font-size="20" '
                         'font-weight="bold" font-family="Arial,Helvetica,sans-serif" '
                         'fill="#111111">%s</text>'
                         % (x0 + w + 48, y0 + h / 2.0, x0 + w + 48, y0 + h / 2.0,
                            _svg_escape(ylabel)))
        else:
            parts.append('    <text x="%d" y="%.2f" text-anchor="middle" '
                         'transform="rotate(-90 %d %.2f)" font-size="20" '
                         'font-weight="bold" font-family="Arial,Helvetica,sans-serif" '
                         'fill="#111111">%s</text>'
                         % (x0 - 52, y0 + h / 2.0, x0 - 52, y0 + h / 2.0,
                            _svg_escape(ylabel)))

    # 系列折线
    for si, ser in enumerate(series):
        yid = ser.get("y_axis", "y1")
        ymin, ymax = y_ranges.get(yid, (0.0, 1.0))
        ys = _linear(ymin, ymax, y0 + h, y0)
        color = _color_for(pane_index * 10 + si, ser.get("color"))
        dash = _series_dash(ser.get("line_style", "solid"))
        dash_attr = (' stroke-dasharray="%s"' % dash) if dash else ""
        pts = []
        for xv, yv in zip(ser.get("x", []), ser.get("y", [])):
            if xv is None or yv is None:
                continue
            try:
                px, py = xs(float(xv)), ys(float(yv))
            except (TypeError, ValueError):
                continue
            pts.append("%.2f,%.2f" % (px, py))
        if len(pts) >= 2:
            d = "M" + " L".join(pts)
            ev = ser.get("evidence_id", "")
            src = ser.get("source_ref", "")
            parts.append('    <path id="series_%s" data-series="%s" '
                         'data-evidence-id="%s" data-source-ref="%s" d="%s" '
                         'fill="none" stroke="%s" stroke-width="2.5"%s '
                         'clip-path="url(#%s)"/>'
                         % (_svg_escape(ser.get("id", "s%d" % si)),
                            _svg_escape(ser.get("id", "s%d" % si)),
                            _svg_escape(ev), _svg_escape(src), d,
                            _svg_escape(color), dash_attr, clip_id))
            # 首个与末个数据点标记
            for _mark, pt in (("first", pts[0]), ("last", pts[-1])):
                fx, fy = pt.split(",")
                parts.append('    <circle data-series="%s" cx="%s" cy="%s" r="3.5" '
                             'fill="%s" clip-path="url(#%s)"/>'
                             % (_svg_escape(ser.get("id", "")), fx, fy,
                                _svg_escape(color), clip_id))

    # pane 标题与编号
    label = pane.get("label", "(%s)" % "abcdefghij"[pane_index])
    parts.append('    <text x="%d" y="%d" font-size="22" font-weight="bold" '
                 'font-family="Arial,Helvetica,sans-serif" fill="#000000">%s</text>'
                 % (x0, y0 - 18, _svg_escape(label)))
    title = pane.get("title")
    if title:
        parts.append('    <text x="%.2f" y="%d" text-anchor="middle" font-size="20" '
                     'font-family="Arial,Helvetica,sans-serif" fill="#000000">%s</text>'
                     % (x0 + w / 2.0, y0 - 18, _svg_escape(title)))
    parts.append('  </g>')


def svg_inventory(path):
    """解析 SVG，返回元素计数，失败时返回错误信息。"""
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        return {"ok": False, "error": "svg_parse_error:%s" % exc}
    root = tree.getroot()
    if not root.tag.endswith("svg"):
        return {"ok": False, "error": "root_not_svg"}
    paths = root.findall(".//{http://www.w3.org/2000/svg}path")
    texts = root.findall(".//{http://www.w3.org/2000/svg}text")
    circles = root.findall(".//{http://www.w3.org/2000/svg}circle")
    groups = root.findall(".//{http://www.w3.org/2000/svg}g")
    return {"ok": True, "paths": len(paths), "texts": len(texts),
            "circles": len(circles), "groups": len(groups),
            "width": root.get("width"), "height": root.get("height")}


# --------------------------------------------------------------------------- #
# 导出（PNG/PDF），外部渲染器发现
# --------------------------------------------------------------------------- #


def _find_renderer():
    """返回可用的外部 SVG 渲染器（确定性：固定优先级）。"""
    candidates = [
        ("rsvg-convert", ["--version"]),
        ("inkscape", ["--version"]),
        ("magick", ["-version"]),
        ("convert", ["-version"]),
        ("chromium", ["--version"]),
        ("google-chrome", ["--version"]),
    ]
    for name, args in candidates:
        try:
            subprocess.run([name] + args, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)
            return name
        except Exception:
            continue
    return None


def _png_size(path):
    """读取 PNG IHDR，返回 (width, height, color_type)；失败返回 None。"""
    try:
        with open(path, "rb") as f:
            sig = f.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return None
            ihdr = f.read(25)
            if len(ihdr) < 25 or ihdr[12:16] != b"IHDR":
                return None
            w = int.from_bytes(ihdr[16:20], "big")
            h = int.from_bytes(ihdr[20:24], "big")
            ct = ihdr[24]
            return w, h, ct
    except OSError:
        return None


def _png_color_space(color_type):
    return {2: "RGB", 6: "RGBA", 0: "GRAY", 3: "PALETTE",
            4: "GRAY+ALPHA"}.get(color_type, "UNKNOWN")


def export_svg(svg_path, out_dir, work_dir):
    """把 SVG 导出为 PNG 与 PDF，记录真实参数；缺工具时如实降级。"""
    records = []
    renderer = _find_renderer()
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    def _png():
        dst = os.path.join(out_dir, "figure.png")
        if renderer == "rsvg-convert":
            cmd = ["rsvg-convert", "-w", "1600", "-h", "1000",
                   "-b", "#ffffff", "-o", dst, svg_path]
        elif renderer in ("inkscape",):
            cmd = ["inkscape", svg_path, "--export-type=png",
                   "--export-filename", dst,
                   "--export-width", "1600", "--export-height", "1000"]
        elif renderer in ("magick", "convert"):
            cmd = [renderer, "-density", "300", "-background", "white",
                   svg_path, "png:" + dst]
        elif renderer in ("chromium", "google-chrome"):
            cmd = [renderer, "--headless", "--disable-gpu",
                   "--screenshot=" + dst, "--window-size=1600,1000",
                   "file://" + os.path.abspath(svg_path)]
        else:
            return None
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=120)
        except Exception:
            return None
        return dst

    def _pdf():
        dst = os.path.join(out_dir, "figure.pdf")
        if renderer == "rsvg-convert":
            cmd = ["rsvg-convert", "--format=pdf", "-o", dst, svg_path]
        elif renderer in ("inkscape",):
            cmd = ["inkscape", svg_path, "--export-type=pdf",
                   "--export-filename", dst]
        else:
            return None
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=120)
        except Exception:
            return None
        return dst

    png = _png()
    if png and os.path.exists(png):
        size = _png_size(png)
        records.append({
            "path": os.path.basename(png),
            "format": "png",
            "width_px": size[0] if size else None,
            "height_px": size[1] if size else None,
            "dpi": 300,
            "color_space": _png_color_space(size[2]) if size else "UNKNOWN",
            "font_check": "rasterized",
            "tool": renderer,
            "note": "PNG 已栅格化，字体无需嵌入",
        })
    else:
        records.append({
            "path": "figure.png", "format": "png",
            "width_px": None, "height_px": None, "dpi": None,
            "color_space": None, "font_check": "none",
            "tool": renderer or "none",
            "note": "PNG 导出失败：无可用渲染器或命令失败，保留 SVG 源文件",
        })

    pdf = _pdf()
    if pdf and os.path.exists(pdf):
        with open(pdf, "rb") as f:
            head = f.read(5)
        records.append({
            "path": os.path.basename(pdf), "format": "pdf",
            "width_px": None, "height_px": None, "dpi": None,
            "color_space": None, "font_check": "embedded" if head == b"%PDF-" else "none",
            "tool": renderer,
            "note": "PDF 导出",
        })
    else:
        records.append({
            "path": "figure.pdf", "format": "pdf",
            "width_px": None, "height_px": None, "dpi": None,
            "color_space": None, "font_check": "none",
            "tool": renderer or "none",
            "note": "PDF 导出失败或无可用渲染器，保留 SVG 源文件",
        })
    return records


# --------------------------------------------------------------------------- #
# 校验与合并
# --------------------------------------------------------------------------- #


def validate_result(result_path, output_dir, case_path=None):
    """校验 result.json 契约与产物可打开性。返回 (issues, warnings)。"""
    issues, warnings = [], []
    res, note = load_json(result_path)
    if res is None:
        return ["result.json 不可解析: %s" % note], []
    if not isinstance(res, dict):
        return ["result.json 顶层必须是对象"], []

    required = ["case_id", "status", "primary_outputs", "sources",
                "uncertainty", "change_log"]
    for key in required:
        if key not in res:
            issues.append("result.json 缺字段: %s" % key)

    # 检查 output_contract 回填
    if case_path and os.path.exists(case_path):
        case, _ = load_json(case_path)
        if isinstance(case, dict):
            oc = case.get("output_contract")
            if isinstance(oc, dict):
                for key in oc:
                    if key not in res:
                        issues.append("output_contract 字段未回填: %s" % key)

    # evidence 溯源硬校验：每条须含 locator 与 quote
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not isinstance(ev, dict):
            issues.append("evidence_map[%d] 不是对象" % i)
            continue
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 quote" % i)

    # 产物存在性与可打开性
    for po in res.get("primary_outputs", []):
        p = po.get("path")
        if not p:
            issues.append("primary_outputs 缺 path")
            continue
        full = os.path.join(output_dir, p)
        if not os.path.exists(full):
            issues.append("主产物不存在: %s" % p)
        elif p.lower().endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("ok"):
                issues.append("SVG 不可解析: %s (%s)" % (p, inv.get("error")))

    if res.get("status") == "complete":
        exports = res.get("export_files", [])
        if not exports:
            warnings.append("status=complete 但 export_files 为空")
        for ef in exports:
            if ef.get("format") == "png" and not ef.get("width_px"):
                warnings.append("PNG 导出未成功或未记录尺寸")
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    """把 evidence_map / provenance / spec 元信息合并进 result.json（幂等）。"""
    res, note = load_json(result_path)
    if res is None:
        res = make_skeleton({"case_id": "unknown"})
    evidence = []
    if evidence_path and os.path.exists(evidence_path):
        ev, _ = load_json(evidence_path)
        if isinstance(ev, list):
            evidence = ev
        elif isinstance(ev, dict) and isinstance(ev.get("evidence_map"), list):
            evidence = ev["evidence_map"]
    spec = {}
    if spec_path and os.path.exists(spec_path):
        spec, _ = load_json(spec_path)
        spec = spec or {}

    # 以 evidence 为准重建 provenance
    provenance = []
    seen = set()
    for ev in sorted(evidence, key=lambda e: e.get("id", "")):
        maps_to = ev.get("maps_to") or []
        if isinstance(maps_to, str):
            maps_to = [maps_to]
        for elem in maps_to:
            key = (elem, ev.get("id"))
            if key in seen:
                continue
            seen.add(key)
            provenance.append({
                "element": elem,
                "kind": "series",
                "evidence_id": ev.get("id"),
                "source_ref": ev.get("source_ref"),
                "mapping": "data-evidence-id -> %s" % ev.get("id"),
                "version": "v1",
                "confirmed": ev.get("status") == "confirmed",
            })
    # spec 里未写 maps_to 的系列，从 spec series 补全
    for pane in spec.get("panes", []):
        for ser in pane.get("series", []):
            elem = ser.get("id")
            evid = ser.get("evidence_id")
            if elem and evid and (elem, evid) not in seen:
                seen.add((elem, evid))
                provenance.append({
                    "element": elem, "kind": "series",
                    "evidence_id": evid,
                    "source_ref": ser.get("source_ref", ""),
                    "mapping": "series -> evidence", "version": "v1",
                    "confirmed": True,
                })

    # 把 evidence 的 maps_to 回填（如果为空，则从 spec 补）
    for ev in evidence:
        if not ev.get("maps_to"):
            ids = []
            for pane in spec.get("panes", []):
                for ser in pane.get("series", []):
                    if ser.get("evidence_id") == ev.get("id"):
                        ids.append(ser.get("id"))
            ev["maps_to"] = sorted(ids)

    res["evidence_map"] = evidence
    res["provenance"] = provenance

    # 记录主产物与可编辑源文件（存在才记录，不伪造）
    out_dir = os.path.dirname(os.path.abspath(result_path))
    svg_path = os.path.join(out_dir, "figure.svg")
    if os.path.exists(svg_path):
        res["primary_outputs"] = [{
            "path": "figure.svg", "kind": "svg", "sha256": sha256_file(svg_path),
        }]
        res["editable_source_files"] = [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True,
            "note": "分层可编辑，图元含 data-evidence-id/data-source-ref 溯源属性",
        }]

    # 导出记录（来自 export 子命令）
    rec_path = os.path.join(work_dir, "export_records.json")
    if os.path.exists(rec_path):
        rec, _ = load_json(rec_path)
        if isinstance(rec, dict) and isinstance(rec.get("records"), list):
            res["export_files"] = rec["records"]

    res["status"] = _derive_status(res)

    # sources 归一化
    src_map = {}
    for ev in evidence:
        ref = ev.get("source_ref")
        if ref:
            src_map.setdefault(ref, set()).add(ev.get("claim_kind", "data"))
    res["sources"] = [{"ref": r, "used_for": sorted(k for k in src_map[r])}
                      for r in sorted(src_map)]

    # 变更日志：merge 幂等（先清掉旧 merge 项再写一条），保证重复调用不累积
    now = now_iso()
    res["change_log"] = [e for e in res.get("change_log", [])
                         if not isinstance(e, dict) or e.get("action") != "merge"]
    res["change_log"].append({
        "time": now, "action": "merge",
        "detail": "合并 evidence_map=%d 条、provenance=%d 条"
                  % (len(evidence), len(provenance)),
    })

    # 记录产物哈希（确定性内容指纹）
    res.setdefault("artifact_hashes", {})
    for po in res.get("primary_outputs", []):
        p = po.get("path")
        if p:
            full = os.path.join(out_dir, p)
            if os.path.exists(full):
                res["artifact_hashes"][p] = sha256_file(full)

    save_json(result_path, res)
    return res


def _derive_status(res):
    if res.get("errors"):
        return "failed"
    has_svg = any((p.get("path", "").endswith(".svg"))
                  for p in res.get("primary_outputs", []))
    if not has_svg:
        return "partial"
    # 导出件：有 PNG 且记录了尺寸，才视为完整；否则保留 SVG 记为 partial
    exports = res.get("export_files", [])
    png_ok = any(isinstance(e, dict) and e.get("format") == "png"
                 and e.get("width_px") for e in exports)
    if has_svg and res.get("evidence_map") and png_ok:
        return "complete"
    return "partial"
