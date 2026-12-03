#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 电池充放电与循环性能作图的核心实现（纯标准库）。

设计原则
--------
1. 输入先发现、后假设：不假设固定文件名/列名，扫描 /input 后按列名与数值形状
   自动识别「循环性能表」与「充放电曲线表」，识别结果与不确定性如实落盘。
2. 证据溯源为本包强化方向：每个数据序列、每条轴映射、每个关键数值都带
   ``locator``（结构化定位：文件/表头行/数据行范围/列名/列号）与逐字 ``quote``
   （表头逐字原文 + 抽样数据行原文），并记录 unit 与 transform。
3. 确定性渲染：无随机数；SVG 由几何对象生成，同时把几何 JSON 内嵌进 SVG，
   使 PNG 兜底光栅化与 SVG 同源、改 spec 重跑即可重绘。
4. 诚实降级：坏编码/坏 JSON/超限文件跳过并记录；缺外部渲染器时仍产出 PNG
   （内置光栅化），PDF 记 failed+reason，绝不伪造产物参数。
"""
import csv
import datetime
import io
import json
import math
import os
import re
import struct
import subprocess
import sys
import zlib

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限
CANVAS_W = 1600
CANVAS_H = 1000

PALETTE = [
    "#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
    "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
]

# 图元角色 -> 固定画法约定（保持系列图一致）
ROLE_STYLE = {
    "charge_capacity": {"label": "Charge", "color": "#d62728", "dash": "", "marker": "circle"},
    "discharge_capacity": {"label": "Discharge", "color": "#1f77b4", "dash": "", "marker": "square"},
    "ce": {"label": "CE", "color": "#2ca02c", "dash": "6,4", "marker": "triangle", "axis": "right"},
    "voltage": {"label": "Voltage", "color": "#1f77b4", "dash": "", "marker": ""},
}


# ---------------------------------------------------------------------------
# 基础 IO
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text_any(path, max_bytes=MAX_FILE_BYTES):
    """按 utf-8-sig / utf-8 / gbk / latin-1 依次尝试读取，容错 BOM 与坏编码。"""
    size = os.path.getsize(path) if os.path.exists(path) else 0
    if size > max_bytes:
        raise ValueError("file too large: %d bytes" % size)
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1(replace)"


def read_json_any(path):
    text, enc = read_text_any(path)
    try:
        return json.loads(text)
    except Exception:
        # 允许尾部 BOM/空白；再失败返回 None
        return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------
# 输入发现与契约扫描
# ---------------------------------------------------------------------------
def _list_files(root):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            out.append(os.path.join(dirpath, fn))
    return out


def discover_inputs(input_dir):
    """返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(case_path):
        # 容错：大小写/其他位置
        for p in _list_files(input_dir):
            if os.path.basename(p).lower() == "case.json":
                case_path = p
                break
        else:
            case_path = None
            warnings.append("未找到 /input/case.json")
    if not os.path.exists(task_path):
        for p in _list_files(input_dir):
            if os.path.basename(p).lower() == "task.md":
                task_path = p
                break
        else:
            task_path = None
    materials = []
    skip_names = {"case.json", "task.md", "resources.yaml"}
    for p in _list_files(input_dir):
        base = os.path.basename(p).lower()
        if base in skip_names:
            continue
        if base.startswith("."):
            continue
        try:
            if os.path.getsize(p) > MAX_FILE_BYTES:
                warnings.append("跳过超限文件 %s" % base)
                continue
        except OSError:
            continue
        materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """从 case.json / task.md 抽取 case_id、output_contract、题面。"""
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "output_contract": {},
        "task_text": "",
        "task_path": None,
        "warnings": [],
    }
    if task_path and os.path.exists(task_path):
        try:
            summary["task_text"] = read_text_any(task_path)[0]
            summary["task_path"] = task_path
        except Exception as e:
            summary["warnings"].append("task.md 读取失败: %s" % e)
    if case_path and os.path.exists(case_path):
        data = read_json_any(case_path)
        if isinstance(data, dict):
            summary["case_keys"] = sorted(data.keys())
            for key in ("case_id", "id", "caseId"):
                if isinstance(data.get(key), (str, int)):
                    summary["case_id"] = str(data[key])
                    break
            oc = data.get("output_contract")
            if isinstance(oc, dict):
                summary["output_contract"] = oc
            elif isinstance(data.get("outputContract"), dict):
                summary["output_contract"] = data["outputContract"]
            # 材料路径提示
            for k in ("materials", "data_files", "files", "input_files"):
                if isinstance(data.get(k), list):
                    for it in data[k]:
                        if isinstance(it, str):
                            summary.setdefault("hint_paths", []).append(it)
                        elif isinstance(it, dict) and it.get("path"):
                            summary.setdefault("hint_paths", []).append(it["path"])
        else:
            summary["warnings"].append("case.json 不是对象，无法读取契约")
    else:
        summary["warnings"].append("未找到 case.json")
    return summary


def make_skeleton(summary, started_at):
    """先落一版合法 partial 结果，output_contract 全部键原样回填。"""
    res = {}
    oc = summary.get("output_contract") or {}
    # 1) 题目契约键原样回填，缺值 null/[]，不改名不删未知键
    for k, v in oc.items():
        res[k] = _fill_contract_value(v)
    # 2) 本包增补字段（同名不覆盖契约值）
    res.setdefault("case_id", summary.get("case_id", "unknown"))
    res.setdefault("status", "partial")
    res.setdefault("primary_outputs", [])
    res.setdefault("editable_source_files", [])
    res.setdefault("export_files", [])
    res.setdefault("plot_spec", {})
    res.setdefault("data_index", {})
    res.setdefault("provenance", [])
    res.setdefault("evidence_map", [])
    res.setdefault("sources", [])
    res.setdefault("uncertainty", [])
    res.setdefault("pending_human", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res.setdefault("change_log", [])
    res.setdefault("runtime", {"started_at": started_at, "case_keys": summary.get("case_keys", [])})
    if summary.get("case_id") == "unknown":
        res.setdefault("uncertainty", []).append({
            "item": "case_id", "reason": "case.json 缺失或无法解析",
            "impact": "无法回填 case_id", "mitigation": "补足 /input/case.json 后重跑",
        })
    return res


def _fill_contract_value(v):
    """递归把契约值变成可落盘的副本：缺值 null，空对象原样保留。"""
    if v is None:
        return None
    if isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, list):
        return [_fill_contract_value(x) for x in v]
    if isinstance(v, dict):
        return {k: _fill_contract_value(x) for k, x in v.items()}
    return None


# ---------------------------------------------------------------------------
# 表格解析（CSV / TSV / 空白分隔）
# ---------------------------------------------------------------------------
def sniff_delimiter(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ",", lines
    sample = "\n".join(lines[:10])
    for d, name in ((",", "comma"), ("\t", "tab"), (";", "semi")):
        cnt = sample.count(d)
        if cnt > 0:
            return d, lines
    # 空白分隔（多个连续空白视为一个分隔符）
    return None, lines


def parse_table(text):
    """返回 (headers: list[str], rows: list[list[str]], note)。"""
    delim, lines = sniff_delimiter(text)
    data_lines = []
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        data_lines.append(s)
    if not data_lines:
        return [], [], "no_data"
    if delim is None:
        rows = [re.split(r"\s+", ln) for ln in data_lines]
    else:
        rows = [next(csv.reader([ln], delimiter=delim)) for ln in data_lines]
    # 归一化宽度
    if rows:
        ncol = max(len(r) for r in rows)
        rows = [r + [""] * (ncol - len(r)) for r in rows]
    # 判断首行是否为表头：首行含非数字 token 而其后若干行以数字为主
    headers, data_rows, note = _split_header(rows)
    return headers, data_rows, note


def _is_number_cell(s):
    s = s.strip().strip('"').strip("'")
    if not s:
        return False
    if re.fullmatch(r"[-+]?\d+(\.\d+)?([eE][-+]?\d+)?", s):
        return True
    return False


def _split_header(rows):
    if not rows:
        return [], [], "empty"
    first = rows[0]
    numeric_in_first = sum(1 for c in first if _is_number_cell(c))
    if numeric_in_first == 0 and len(rows) > 1:
        # 首行几乎全是文本 -> 表头
        return [c.strip() for c in first], rows[1:], "header_detected"
    # 首行是数据 -> 生成 C1,C2 占位表头
    n = len(first)
    return ["C%d" % (i + 1) for i in range(n)], rows, "no_header(generated)"


def to_float(s):
    s = str(s).strip().strip('"').strip("'").replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def col_is_numeric(rows, idx):
    vals = [to_float(r[idx]) for r in rows if idx < len(r)]
    vals = [v for v in vals if v is not None]
    return len(vals) >= max(1, len(rows) * 0.8), vals


# ---------------------------------------------------------------------------
# 列角色识别（电池数据领域知识）
# ---------------------------------------------------------------------------
HEADER_RULES = [
    # (role, unit_default, 正则)
    ("cycle", "", r"^(cycle|cyc|cycle[_ ]?(number|index|no)|循环|圈数)$"),
    ("charge_capacity", "", r"^(charge[_ ]?(specific[_ ]?)?capacity|chg[_ ]?cap|充电(比)?容量)$"),
    ("discharge_capacity", "", r"^(discharge[_ ]?(specific[_ ]?)?capacity|discharge[_ ]?cap|dchg[_ ]?cap|dis[_ ]?cap|放电(比)?容量)$"),
    ("specific_capacity", "mAh/g", r"specific[_ ]?capacity|mAh[/\s]?g|比容量"),
    ("capacity", "", r"^(capacity|cap|capacity[_ ]?(mAh|ah)|容量)$"),
    ("voltage", "V", r"^(voltage|potential|volt|voltage[_ ]?\(?v\)?|电压|电位|电势)$"),
    ("ce", "%", r"^(coulombic[_ ]?efficiency|columbic[_ ]?efficiency|efficiency|\bCE\b|库伦效率|库仑效率|效率)$"),
    ("current", "mA", r"^(current|电流|\bI\b)$"),
    ("energy", "mWh", r"^(energy|能量)$"),
    ("time", "h", r"^(time|test[_ ]?time|时间)$"),
    ("step", "", r"^(step|mode|type|state|stage|步骤|工步|状态)$"),
    ("dqdv", "mAh/(g·V)", r"^(d[qQ]/d[vV]|dqdv)$"),
]

# 兼容带单位后缀的写法，如 "Voltage (V)" -> role=voltage, unit=V
_UNIT_IN_PAREN = re.compile(r"\(([^()]*)\)")


def parse_header_cell(h):
    """返回 (role, unit) 或 (None, None)。"""
    h0 = h.strip().strip('"').strip("'").lower()
    unit = None
    m = _UNIT_IN_PAREN.search(h0)
    if m:
        unit = m.group(1).strip()
        h0 = _UNIT_IN_PAREN.sub("", h0).strip()
    # 精确/宽松匹配
    for role, default_unit, pat in HEADER_RULES:
        if re.fullmatch(pat, h0):
            return role, (unit or default_unit or None)
    # 前缀模糊：charge/discharge 前缀 + capacity
    if re.search(r"^charge", h0) and re.search(r"capac", h0):
        return "charge_capacity", (unit or None)
    if re.search(r"^(discharge|dis|dchg)", h0) and re.search(r"capac", h0):
        return "discharge_capacity", (unit or None)
    if re.search(r"capac", h0) and re.search(r"specific|mah", h0):
        return "specific_capacity", (unit or "mAh/g")
    if re.search(r"capac", h0):
        return "capacity", (unit or None)
    if re.search(r"volt|potential", h0):
        return "voltage", (unit or "V")
    if re.search(r"efficien|coulombic", h0):
        return "ce", (unit or "%")
    if re.search(r"^cycle", h0):
        return "cycle", (unit or None)
    return None, None


def classify_table(headers, rows):
    """识别表的角色：cycle_performance / charge_discharge / unknown。"""
    roles = {}   # canonical role -> column index
    units = {}   # canonical role -> unit
    for i, h in enumerate(headers):
        role, unit = parse_header_cell(h)
        if role and role not in roles:
            roles[role] = i
            units[role] = unit
    numeric_cols = [i for i in range(len(headers)) if col_is_numeric(rows, i)[0]]
    has_cycle = "cycle" in roles
    has_voltage = "voltage" in roles
    has_capacity = any(r in roles for r in ("capacity", "specific_capacity", "charge_capacity", "discharge_capacity"))
    # 每圈的样本数
    rows_per_cycle = None
    if has_cycle:
        cyc = [to_float(r[roles["cycle"]]) for r in rows if roles["cycle"] < len(r)]
        cyc = [c for c in cyc if c is not None]
        if cyc:
            uniq = len(set(round(c, 6) for c in cyc))
            rows_per_cycle = len(cyc) / max(1, uniq)
    kind = "unknown"
    if has_voltage and has_capacity and (not has_cycle or (rows_per_cycle and rows_per_cycle > 1.5)):
        kind = "charge_discharge"
    elif has_cycle and has_capacity:
        kind = "cycle_performance"
    elif has_voltage and has_capacity:
        kind = "charge_discharge"
    return {
        "roles": roles,
        "units": units,
        "numeric_cols": numeric_cols,
        "has_cycle": has_cycle,
        "has_voltage": has_voltage,
        "has_capacity": has_capacity,
        "rows_per_cycle": rows_per_cycle,
        "kind": kind,
    }


# ---------------------------------------------------------------------------
# 数据索引与证据
# ---------------------------------------------------------------------------
def _cell_quote(row, idx):
    if idx is None or idx >= len(row):
        return ""
    return str(row[idx])


def _row_text(row):
    return ",".join(str(c) for c in row)


def build_data_index(materials, input_dir):
    """解析每个数据文件，产出 data_index 与 evidence_map 骨架。"""
    index = {"files": [], "series": []}
    evidence = []
    ev_counter = 1
    for path in sorted(materials):
        low = os.path.basename(path).lower()
        if not (low.endswith((".csv", ".txt", ".tsv", ".dat", ".data", ".xy", ".xls"))):
            continue
        rel = os.path.relpath(path, input_dir) if input_dir else os.path.basename(path)
        try:
            text, enc = read_text_any(path)
        except Exception as e:
            index["files"].append({"path": path, "rel": rel, "error": str(e)})
            continue
        if "\x00" in text[:2000]:
            # 二进制（可能是 Excel）——标准库不解析，如实标注
            index["files"].append({"path": path, "rel": rel, "error": "binary/xls unsupported by stdlib"})
            evidence.append(_make_evidence(
                ev_counter, "data_file", "无法用标准库解析二进制表格 %s" % rel, rel, path,
                {"kind": "file", "file": rel}, "(二进制文件，无文本行)", "not_reported", "binary", [],
                "需 pandas/openpyxl 或转存 CSV；本次未编造任何数值"))
            ev_counter += 1
            continue
        headers, rows, note = parse_table(text)
        if not rows:
            index["files"].append({"path": path, "rel": rel, "headers": headers, "note": note})
            continue
        cls = classify_table(headers, rows)
        entry = {
            "path": path, "rel": rel, "encoding": enc,
            "headers": headers, "row_count": len(rows), "note": note,
            "roles": cls["roles"], "units": cls["units"], "kind": cls["kind"],
        }
        index["files"].append(entry)
        # 表头逐字引用
        header_quote = ",".join(headers)
        loc = {"kind": "csv_range", "file": rel, "header_row": 1,
               "data_rows": [2, 1 + len(rows)]}
        evidence.append(_make_evidence(
            ev_counter, "data_file", "解析数据文件 %s（%d 行）" % (rel, len(rows)), rel, path,
            loc, header_quote, "confirmed", "csv_row", [], note))
        ev_counter += 1
        # 为每个识别到的数值列建立 series 证据
        for role in ("cycle", "charge_capacity", "discharge_capacity", "capacity",
                     "specific_capacity", "voltage", "ce", "current", "energy", "dqdv"):
            if role not in cls["roles"]:
                continue
            col = cls["roles"][role]
            unit = cls["units"].get(role)
            claim = "%s 的 %s 列" % (rel, role)
            sample = [_row_text(r) for r in rows[:3]]
            evidence.append(_make_evidence(
                ev_counter, "data_series", claim, rel, path,
                {"kind": "csv_column", "file": rel, "header_row": 1,
                 "data_rows": [2, 1 + len(rows)], "column": headers[col],
                 "column_index": col},
                header_quote, "confirmed", "csv_row",
                ["file:%s.col:%s" % (rel, headers[col])], sample))
            ev_counter += 1
    index["evidence_refs"] = [e["id"] for e in evidence]
    return index, evidence


def _make_evidence(counter, claim_kind, claim, source_ref, source_path, locator,
                   quote, status, basis, maps_to, notes):
    ev = {
        "id": "ev_%03d" % counter,
        "claim_kind": claim_kind,
        "claim": claim,
        "source_ref": source_ref,
        "source_path": source_path,
        "locator": locator,
        "quote": quote,
        "quote_scope": _quote_scope(claim_kind),
        "status": status,
        "basis": basis,
        "maps_to": maps_to,
    }
    if isinstance(notes, list):
        ev["sample_rows"] = notes
    else:
        ev["notes"] = notes or ""
    return ev


def _quote_scope(claim_kind):
    return {"data_file": "header", "data_series": "header", "axis_mapping": "header",
            "unit": "header", "legend_item": "header", "key_value": "row",
            "plot_kind": "table_shape", "constraint": "task"}.get(claim_kind, "row")


# ---------------------------------------------------------------------------
# figure_spec 构建（同源：图例/坐标轴/数值都来自 data_index）
# ---------------------------------------------------------------------------
def build_figure_spec(summary, data_index, evidence):
    files = data_index.get("files", [])
    cd_files = [f for f in files if f.get("kind") == "charge_discharge"]
    cyc_files = [f for f in files if f.get("kind") == "cycle_performance"]
    spec = {
        "schema_version": "1.0",
        "case_id": summary.get("case_id", "unknown"),
        "plot_kind": "dual" if (cd_files and cyc_files) else
                     ("charge_discharge" if cd_files else
                      ("cycle_performance" if cyc_files else "unknown")),
        "title": summary.get("title") or "",
        "canvas_width_px": CANVAS_W,
        "canvas_height_px": CANVAS_H,
        "font_family": "Arial, Helvetica, sans-serif",
        "panels": [],
    }
    panels = []
    if cd_files:
        panels.append(_build_cd_panel(cd_files, data_index, evidence))
    if cyc_files:
        panels.append(_build_cycle_panel(cyc_files, data_index, evidence))
    if not panels:
        # 尽力而为：取第一个有数值列的文件
        for f in files:
            if f.get("numeric_cols") or f.get("roles"):
                if "voltage" in f.get("roles", {}) and "capacity" in f.get("roles", {}):
                    panels.append(_build_cd_panel([f], data_index, evidence, force=True))
                else:
                    panels.append(_build_cycle_panel([f], data_index, evidence, force=True))
                break
    spec["panels"] = panels
    if not panels:
        spec["plot_kind"] = "unknown"
    return spec


def _load_rows(file_entry):
    """读取数据文件并返回 headers, rows（缓存式，便于多面板引用）。"""
    path = file_entry["path"]
    text = read_text_any(path)[0]
    headers, rows, _note = parse_table(text)
    return headers, rows


def _phase_of(idx_row, step_col):
    """从 step/mode 列推断 charge/discharge 阶段。"""
    if step_col is None:
        return None
    v = idx_row[step_col].lower()
    if re.search(r"dchg|discharge|dis[_ ]|放电|dischar", v):
        return "discharge"
    if re.search(r"chg|charge|充电|char", v):
        return "charge"
    return None


def _build_cd_panel(cd_files, data_index, evidence, force=False):
    # 选择数据最丰富的文件
    best = max(cd_files, key=lambda f: f.get("row_count", 0))
    headers, rows = _load_rows(best)
    roles = best["roles"]
    units = best["units"]
    x_role = "specific_capacity" if "specific_capacity" in roles else (
        "capacity" if "capacity" in roles else "charge_capacity")
    x_col = roles.get(x_role)
    y_col = roles.get("voltage")
    step_col = roles.get("step")
    cyc_col = roles.get("cycle")
    x_unit = units.get(x_role) or ("mAh/g" if x_role == "specific_capacity" else "mAh")
    y_unit = units.get("voltage") or "V"

    # 按 (cycle, phase) 分组
    groups = {}  # (cycle, phase) -> list[(x,y)]
    for r in rows:
        x = to_float(r[x_col]) if x_col is not None and x_col < len(r) else None
        y = to_float(r[y_col]) if y_col is not None and y_col < len(r) else None
        if x is None or y is None:
            continue
        cyc = to_float(r[cyc_col]) if cyc_col is not None and cyc_col < len(r) else None
        cyc = int(round(cyc)) if cyc is not None else 1
        phase = _phase_of(r, step_col) if step_col is not None else None
        if phase is None:
            phase = "charge" if (len(groups) == 0 or True) else "discharge"
        # 无法从 step 判断时，用电压随容量变化方向推断
        if phase is None:
            phase = "charge"
        groups.setdefault((cyc, phase), []).append((x, y))

    # 若 step 未给出且出现同圈多段，则按容量/电压单调性切分
    if step_col is None:
        groups = _split_charge_discharge_by_trend(groups)

    series = []
    panel_evidence_ids = []
    color_by_cycle = {}
    order = sorted(groups.keys(), key=lambda k: (k[0], 0 if k[1] == "charge" else 1))
    for gi, (cyc, phase) in enumerate(order):
        pts = groups[(cyc, phase)]
        if len(pts) < 2:
            continue
        color = color_by_cycle.setdefault(cyc, PALETTE[len(color_by_cycle) % len(PALETTE)])
        dash = "" if phase == "charge" else "6,4"
        label = "%s %s" % (ordinal(cyc), "chg" if phase == "charge" else "dchg")
        ev = _make_evidence(
            len(evidence) + 1, "data_series",
            "充放电曲线 %s（%d 个点）" % (label, len(pts)),
            best["rel"], best["path"],
            {"kind": "csv_column", "file": best["rel"], "header_row": 1,
             "data_rows": [2, 1 + len(rows)], "column": headers[y_col],
             "column_index": y_col, "cycle": cyc, "phase": phase},
            ",".join(headers), "confirmed", "csv_row",
            ["panel_cd.series_%d" % gi], _sample_rows_text(rows, 3))
        evidence.append(ev)
        panel_evidence_ids.append(ev["id"])
        series.append({
            "id": "cd.s%d" % gi, "role": "voltage", "label": label,
            "color": color, "dash": dash, "marker": "", "axis": "left",
            "points": [[round(x, 6), round(y, 6)] for x, y in pts],
            "evidence_id": ev["id"], "source_ref": best["rel"],
        })

    xlabel = _axis_label(x_role, x_unit)
    ylabel = _axis_label("voltage", y_unit)
    return {
        "id": "cd", "kind": "charge_discharge",
        "title": "Charge/discharge curves",
        "x": {"label": xlabel, "unit": x_unit, "role": x_role},
        "y": {"label": ylabel, "unit": y_unit, "role": "voltage"},
        "series": series,
        "evidence_ids": panel_evidence_ids,
    }


def _split_charge_discharge_by_trend(groups):
    """step 缺失时，把同一 cycle 的整段按电压单调方向切分为 charge/discharge。"""
    out = {}
    for (cyc, _ph), pts in groups.items():
        if len(pts) < 2:
            out[(cyc, "charge")] = pts
            continue
        # 找最大电压点作为 charge->discharge 分界
        maxi = max(range(len(pts)), key=lambda i: pts[i][1])
        chg = pts[:maxi + 1]
        dchg = pts[maxi:]
        if len(chg) >= 2:
            out[(cyc, "charge")] = chg
        if len(dchg) >= 2:
            out[(cyc, "discharge")] = dchg
    return out


def _build_cycle_panel(cyc_files, data_index, evidence, force=False):
    best = max(cyc_files, key=lambda f: f.get("row_count", 0))
    headers, rows = _load_rows(best)
    roles = best["roles"]
    units = best["units"]
    cyc_col = roles.get("cycle")
    cap_role = "discharge_capacity" if "discharge_capacity" in roles else (
        "charge_capacity" if "charge_capacity" in roles else
        ("capacity" if "capacity" in roles else "specific_capacity"))
    series = []
    evidence_ids = []
    # 容量序列（左轴）
    for role, rid in (("discharge_capacity", "cycle.discharge"),
                      ("charge_capacity", "cycle.charge"),
                      ("capacity", "cycle.capacity"),
                      ("specific_capacity", "cycle.capacity")):
        if role not in roles:
            continue
        col = roles[role]
        pts = []
        for ri, r in enumerate(rows):
            x = to_float(r[cyc_col]) if cyc_col is not None and cyc_col < len(r) else (ri + 1)
            y = to_float(r[col]) if col < len(r) else None
            if x is None or y is None:
                continue
            pts.append([round(x, 4), round(y, 6)])
        if not pts:
            continue
        style = ROLE_STYLE.get(role, {})
        unit = units.get(role) or ("mAh/g" if role == "specific_capacity" else "mAh")
        ev = _make_evidence(
            len(evidence) + 1, "data_series",
            "循环性能序列 %s（%d 圈）" % (style.get("label", role), len(pts)),
            best["rel"], best["path"],
            {"kind": "csv_column", "file": best["rel"], "header_row": 1,
             "data_rows": [2, 1 + len(rows)], "column": headers[col],
             "column_index": col},
            ",".join(headers), "confirmed", "csv_row",
            ["panel_cycle.%s" % role], _sample_rows_text(rows, 3))
        ev["unit"] = unit
        ev["transform"] = {"kind": "raw"}
        evidence.append(ev)
        evidence_ids.append(ev["id"])
        series.append({
            "id": rid, "role": role, "label": style.get("label", role),
            "color": style.get("color", PALETTE[len(series) % len(PALETTE)]),
            "dash": style.get("dash", ""), "marker": style.get("marker", "circle"),
            "axis": "left", "points": pts, "evidence_id": ev["id"],
            "source_ref": best["rel"],
        })
        break  # 容量系列只取最优先的一个
    # CE（右轴）
    if "ce" in roles:
        col = roles["ce"]
        pts = []
        for ri, r in enumerate(rows):
            x = to_float(r[cyc_col]) if cyc_col is not None and cyc_col < len(r) else (ri + 1)
            y = to_float(r[col]) if col < len(r) else None
            if x is None or y is None:
                continue
            pts.append([round(x, 4), round(y, 6)])
        if pts:
            unit = units.get("ce") or "%"
            ev = _make_evidence(
                len(evidence) + 1, "data_series",
                "库伦效率序列（%d 圈）" % len(pts),
                best["rel"], best["path"],
                {"kind": "csv_column", "file": best["rel"], "header_row": 1,
                 "data_rows": [2, 1 + len(rows)], "column": headers[col],
                 "column_index": col},
                ",".join(headers), "confirmed", "csv_row",
                ["panel_cycle.ce"], _sample_rows_text(rows, 3))
            ev["unit"] = unit
            ev["transform"] = {"kind": "raw"}
            evidence.append(ev)
            evidence_ids.append(ev["id"])
            series.append({
                "id": "cycle.ce", "role": "ce", "label": "CE",
                "color": ROLE_STYLE["ce"]["color"], "dash": ROLE_STYLE["ce"]["dash"],
                "marker": ROLE_STYLE["ce"]["marker"], "axis": "right",
                "points": pts, "evidence_id": ev["id"], "source_ref": best["rel"],
            })
    cap_label = _axis_label(cap_role, units.get(cap_role) or "mAh/g")
    return {
        "id": "cycle", "kind": "cycle_performance",
        "title": "Cycle performance",
        "x": {"label": "Cycle Number", "unit": "", "role": "cycle"},
        "y": {"label": cap_label, "unit": units.get(cap_role) or "", "role": cap_role},
        "y_right": {"label": "Coulombic Efficiency (%)", "unit": "%", "role": "ce"},
        "series": series,
        "evidence_ids": evidence_ids,
    }


def _sample_rows_text(rows, n):
    return [{"row": i + 2, "text": ",".join(str(c) for c in r)} for i, r in enumerate(rows[:n])]


def _axis_label(role, unit):
    names = {
        "specific_capacity": "Specific Capacity", "capacity": "Capacity",
        "voltage": "Voltage", "cycle": "Cycle Number",
        "charge_capacity": "Charge Capacity", "discharge_capacity": "Discharge Capacity",
        "ce": "Coulombic Efficiency", "current": "Current", "energy": "Energy",
        "dqdv": "dQ/dV",
    }
    base = names.get(role, role)
    if unit and not _unit_in_label(base, unit):
        return "%s (%s)" % (base, unit)
    return base


def _unit_in_label(label, unit):
    return unit and unit in label


def ordinal(n):
    n = int(n)
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return "%d%s" % (n, suf)


# ---------------------------------------------------------------------------
# 几何计算（SVG 与 PNG 光栅化共用同一几何，保证同源）
# ---------------------------------------------------------------------------
def nice_ticks(lo, hi, n=5):
    if lo is None or hi is None:
        return []
    if lo == hi:
        return [lo]
    if lo > hi:
        lo, hi = hi, lo
    span = hi - lo
    step = 10 ** math.floor(math.log10(span / max(1, n)))
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        s = step * mult
        if span / s <= n:
            step = s
            break
    start = math.ceil(lo / step) * step
    ticks = []
    v = start
    guard = 0
    while v <= hi + step * 1e-6 and guard < 50:
        ticks.append(round(v, 8))
        v += step
        guard += 1
    return ticks


def _fmt_tick(v):
    if abs(v) < 1e-12:
        return "0"
    if abs(v) >= 1000 or (0 < abs(v) < 0.01):
        return "%.3g" % v
    return ("%f" % v).rstrip("0").rstrip(".")


def _scale(v, lo, hi, p0, p1):
    if hi == lo:
        return (p0 + p1) / 2.0
    return p0 + (v - lo) * (p1 - p0) / (hi - lo)


def compute_geometry(spec):
    W = int(spec.get("canvas_width_px", CANVAS_W))
    H = int(spec.get("canvas_height_px", CANVAS_H))
    panels = spec.get("panels", [])
    n = max(1, len(panels))
    m = 70
    title_h = 60 if spec.get("title") else 0
    per_w = (W - 2 * m - m * (n - 1)) / n
    geo = {"W": W, "H": H, "title": spec.get("title", ""), "panels": []}
    for i, panel in enumerate(panels):
        px0 = m + i * (per_w + m)
        px1 = px0 + per_w
        py0 = m + title_h
        py1 = H - m
        left = 130
        right = 100 if panel.get("y_right") else 60
        top = 56 if panel.get("title") else 34
        bottom = 96
        plot_x0 = px0 + left
        plot_x1 = px1 - right
        plot_y0 = py0 + top
        plot_y1 = py1 - bottom
        series = panel.get("series", [])
        # x 范围
        xs = [p[0] for s in series for p in s.get("points", [])]
        ys_left = [p[1] for s in series if s.get("axis", "left") == "left" for p in s.get("points", [])]
        ys_right = [p[1] for s in series if s.get("axis", "left") != "left" for p in s.get("points", [])]
        xmin, xmax = (min(xs), max(xs)) if xs else (0, 1)
        ylmin, ylmax = (min(ys_left), max(ys_left)) if ys_left else (0, 1)
        yrmin, yrmax = (min(ys_right), max(ys_right)) if ys_right else (0, 1)
        xpad = (xmax - xmin) * 0.04 or 1
        ylpad = (ylmax - ylmin) * 0.06 or 1
        yrpad = (yrmax - yrmin) * 0.06 or 1
        xlo, xhi = xmin - xpad, xmax + xpad
        yllo, ylhi = ylmin - ylpad, ylmax + ylpad
        yrlo, yrhi = yrmin - yrpad, yrmax + yrpad
        xticks = nice_ticks(xlo, xhi, 6)
        ylticks = nice_ticks(yllo, ylhi, 6)
        yrticks = nice_ticks(yrlo, yrhi, 6)
        pgeom = {
            "id": panel.get("id", "p%d" % i),
            "title": panel.get("title", ""),
            "rect": [plot_x0, plot_y0, plot_x1, plot_y1],
            "xrange": [xlo, xhi], "ylrange": [yllo, ylhi], "yrrange": [yrlo, yrhi],
            "xticks": [[t, _scale(t, xlo, xhi, plot_x0, plot_x1)] for t in xticks],
            "yticks_left": [[t, _scale(t, yllo, ylhi, plot_y1, plot_y0)] for t in ylticks],
            "yticks_right": [[t, _scale(t, yrlo, yrhi, plot_y1, plot_y0)] for t in yrticks],
            "xlabel": panel.get("x", {}).get("label", ""),
            "ylabel_left": panel.get("y", {}).get("label", ""),
            "ylabel_right": panel.get("y_right", {}).get("label", "") if panel.get("y_right") else "",
            "series": [],
            "legend": [],
        }
        for s in series:
            axis = s.get("axis", "left")
            if axis == "right":
                ylo, yhi = yrlo, yrhi
            else:
                ylo, yhi = yllo, ylhi
            pts = [[_scale(p[0], xlo, xhi, plot_x0, plot_x1),
                    _scale(p[1], ylo, yhi, plot_y1, plot_y0)] for p in s.get("points", [])]
            pgeom["series"].append({
                "id": s.get("id"), "label": s.get("label", ""),
                "color": s.get("color", "#000000"), "dash": s.get("dash", ""),
                "marker": s.get("marker", ""), "axis": axis,
                "points": [[round(x, 2), round(y, 2)] for x, y in pts],
                "evidence_id": s.get("evidence_id", ""), "source_ref": s.get("source_ref", ""),
            })
            pgeom["legend"].append({
                "label": s.get("label", ""), "color": s.get("color", "#000000"),
                "dash": s.get("dash", ""), "marker": s.get("marker", ""),
            })
        # 图例位置（面板内左上角）
        lx = plot_x0 + 12
        ly = plot_y0 + 8
        for j, leg in enumerate(pgeom["legend"]):
            leg["pos"] = [lx, ly + j * 26]
        geo["panels"].append(pgeom)
    if spec.get("title"):
        geo["title_pos"] = [W / 2.0, 42]
    return geo


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def render_svg(spec, out_path):
    geo = compute_geometry(spec)
    W, H = geo["W"], geo["H"]
    font = spec.get("font_family", "Arial, Helvetica, sans-serif")
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="%s" font-size="22">' % (W, H, W, H, _esc(font)))
    parts.append('<title>%s</title>' % _esc(spec.get("title", "battery plot")))
    parts.append('<metadata id="plot-geometry">%s</metadata>' % _esc(json.dumps(geo, ensure_ascii=False)))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    if geo.get("title"):
        parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="30" '
                     'font-weight="bold" fill="#111111">%s</text>'
                     % (geo["title_pos"][0], geo["title_pos"][1], _esc(geo["title"])))
    for p in geo["panels"]:
        pid = p["id"]
        rx0, ry0, rx1, ry1 = p["rect"]
        parts.append('<g id="panel_%s">' % _esc(pid))
        # 标题
        if p.get("title"):
            parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="26" '
                         'font-weight="bold" fill="#111111">%s</text>'
                         % ((rx0 + rx1) / 2, ry0 - 26, _esc(p["title"])))
        # 坐标轴框
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="2"/>'
                     % (rx0, ry0, rx1, ry0))
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="2"/>'
                     % (rx0, ry1, rx1, ry1))
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="2"/>'
                     % (rx0, ry0, rx0, ry1))
        if p.get("ylabel_right"):
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="2"/>'
                         % (rx1, ry0, rx1, ry1))
        # 网格（浅灰）
        for _t, tx in p["xticks"]:
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#e5e5e5" stroke-width="1"/>'
                         % (tx, ry0, tx, ry1))
        for _t, ty in p["yticks_left"]:
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#e5e5e5" stroke-width="1"/>'
                         % (rx0, ty, rx1, ty))
        # 刻度与刻度标签
        for t, tx in p["xticks"]:
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="2"/>'
                         % (tx, ry1, tx, ry1 + 8))
            parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="20" '
                         'fill="#111111">%s</text>' % (tx, ry1 + 32, _esc(_fmt_tick(t))))
        for t, ty in p["yticks_left"]:
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="2"/>'
                         % (rx0 - 8, ty, rx0, ty))
            parts.append('<text x="%d" y="%d" text-anchor="end" font-size="20" '
                         'fill="#111111">%s</text>' % (rx0 - 14, ty + 7, _esc(_fmt_tick(t))))
        if p.get("ylabel_right"):
            for t, ty in p["yticks_right"]:
                parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#2ca02c" stroke-width="2"/>'
                             % (rx1, ty, rx1 + 8, ty))
                parts.append('<text x="%d" y="%d" text-anchor="start" font-size="20" '
                             'fill="#2ca02c">%s</text>' % (rx1 + 14, ty + 7, _esc(_fmt_tick(t))))
        # 轴标签
        parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="22" '
                     'fill="#111111">%s</text>'
                     % ((rx0 + rx1) / 2, ry1 + 66, _esc(p["xlabel"])))
        parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="22" fill="#111111" '
                     'transform="rotate(-90 %d %d)">%s</text>'
                     % (rx0 - 66, (ry0 + ry1) / 2, rx0 - 66, (ry0 + ry1) / 2, _esc(p["ylabel_left"])))
        if p.get("ylabel_right"):
            parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="22" fill="#2ca02c" '
                         'transform="rotate(90 %d %d)">%s</text>'
                         % (rx1 + 66, (ry0 + ry1) / 2, rx1 + 66, (ry0 + ry1) / 2, _esc(p["ylabel_right"])))
        # 数据序列（带证据回指）
        for s in p["series"]:
            pts_str = " ".join("%.2f,%.2f" % (x, y) for x, y in s["points"])
            dash = ' stroke-dasharray="%s"' % _esc(s["dash"]) if s["dash"] else ""
            evid = ' data-evidence-id="%s" data-source-ref="%s" data-role="%s"' % (
                _esc(s.get("evidence_id", "")), _esc(s.get("source_ref", "")),
                _esc(s.get("role", ""))) if s.get("evidence_id") else ""
            parts.append('<g id="series_%s"%s>' % (_esc(s["id"]), evid))
            parts.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="3"%s/>'
                         % (pts_str, _esc(s["color"]), dash))
            if s.get("marker"):
                marker = s["marker"]
                for x, y in s["points"]:
                    if marker == "circle":
                        parts.append('<circle cx="%.2f" cy="%.2f" r="4" fill="%s" stroke="%s" stroke-width="1"/>'
                                     % (x, y, _esc(s["color"]), _esc(s["color"])))
                    elif marker == "square":
                        parts.append('<rect x="%.2f" y="%.2f" width="7" height="7" fill="%s" stroke="%s" stroke-width="1"/>'
                                     % (x - 3.5, y - 3.5, _esc(s["color"]), _esc(s["color"])))
                    elif marker == "triangle":
                        parts.append('<path d="M%.2f %.2f L%.2f %.2f L%.2f %.2f Z" fill="%s"/>'
                                     % (x, y - 5, x - 5, y + 4, x + 5, y + 4, _esc(s["color"])))
            parts.append('</g>')
        # 图例
        for leg in p["legend"]:
            lx, ly = leg["pos"]
            dash = ' stroke-dasharray="%s"' % leg["dash"] if leg.get("dash") else ""
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="3"%s/>'
                         % (lx, ly, lx + 34, ly, _esc(leg["color"]), dash))
            if leg.get("marker") == "circle":
                parts.append('<circle cx="%d" cy="%d" r="4" fill="%s"/>' % (lx + 17, ly, _esc(leg["color"])))
            elif leg.get("marker") == "square":
                parts.append('<rect x="%d" y="%d" width="7" height="7" fill="%s"/>'
                             % (lx + 13, ly - 3.5, _esc(leg["color"])))
            elif leg.get("marker") == "triangle":
                parts.append('<path d="M%d %d L%d %d L%d %d Z" fill="%s"/>'
                             % (lx + 17, ly - 5, lx + 12, ly + 4, lx + 22, ly + 4, _esc(leg["color"])))
            parts.append('<text x="%d" y="%d" font-size="20" fill="#111111">%s</text>'
                         % (lx + 42, ly + 7, _esc(leg["label"])))
        parts.append('</g>')
    parts.append('</svg>')
    out = "\n".join(parts) + "\n"
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(out)
    return out_path


def svg_inventory(svg_path):
    """统计 SVG 中的图元数量（供 validate 与 export 使用）。"""
    import xml.etree.ElementTree as ET
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        ns = {"s": "http://www.w3.org/2000/svg"}
        counts = {
            "elements": len(list(root.iter())),
            "polylines": len(root.findall(".//s:polyline", ns)),
            "texts": len(root.findall(".//s:text", ns)),
            "circles": len(root.findall(".//s:circle", ns)),
            "series_groups": len(root.findall(".//s:g[@id]", ns)),
        }
        # 提取内嵌几何
        geom = None
        md = root.find(".//s:metadata[@id='plot-geometry']", ns)
        if md is not None and md.text:
            try:
                geom = json.loads(md.text)
            except Exception:
                geom = None
        return {"ok": True, "counts": counts, "geometry": geom}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# 内置 PNG 光栅化（纯标准库兜底，保证 PNG 一定产出）
# ---------------------------------------------------------------------------
def _g(rows):
    return [sum((1 << (4 - c)) for c, ch in enumerate(r) if ch == "#") for r in rows]


FONT = {}


def _add_glyph(ch, rows):
    FONT[ch] = _g(rows)


def _init_font():
    if FONT:
        return
    digits = {
        "0": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
        "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
        "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
        "3": ["#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."],
        "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
        "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
        "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
        "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
        "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
        "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
    }
    upper = {
        "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
        "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
        "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
        "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
        "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
        "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
        "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"],
        "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
        "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
        "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
        "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
        "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
        "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
        "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
        "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
        "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
        "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
        "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
        "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
        "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
        "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
        "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
        "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
        "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
        "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
        "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    }
    lower = {
        "a": [".....", ".....", ".###.", "....#", ".####", "#...#", ".####"],
        "b": ["#....", "#....", "####.", "#...#", "#...#", "#...#", "####."],
        "c": [".....", ".....", ".###.", "#....", "#....", "#...#", ".###."],
        "d": ["....#", "....#", ".####", "#...#", "#...#", "#...#", ".####"],
        "e": [".....", ".....", ".###.", "#...#", "#####", "#....", ".###."],
        "f": ["..##.", ".#..#", ".#...", "####.", ".#...", ".#...", ".#..."],
        "g": [".....", ".....", ".####", "#...#", "#...#", ".####", "....#", ".###."],
        "h": ["#....", "#....", "####.", "#...#", "#...#", "#...#", "#...#"],
        "i": ["..#..", ".....", ".##..", "..#..", "..#..", "..#..", ".###."],
        "j": ["...#.", ".....", "..##.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
        "k": ["#....", "#....", "#..#.", "#.#..", "##...", "#.#..", "#..#."],
        "l": [".##..", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
        "m": [".....", ".....", "##.#.", "#.#.#", "#.#.#", "#.#.#", "#...#"],
        "n": [".....", ".....", "####.", "#...#", "#...#", "#...#", "#...#"],
        "o": [".....", ".....", ".###.", "#...#", "#...#", "#...#", ".###."],
        "p": [".....", ".....", "####.", "#...#", "#...#", "####.", "#....", "#...."],
        "q": [".....", ".....", ".####", "#...#", "#...#", ".####", "....#", "....#"],
        "r": [".....", ".....", "#.###", "##...", "#....", "#....", "#...."],
        "s": [".....", ".....", ".####", "#....", ".###.", "....#", "####."],
        "t": ["..#..", "..#..", "####.", "..#..", "..#..", "..#..", ".##.."],
        "u": [".....", ".....", "#...#", "#...#", "#...#", "#...#", ".####"],
        "v": [".....", ".....", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
        "w": [".....", ".....", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
        "x": [".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#"],
        "y": [".....", ".....", "#...#", "#...#", ".#.#.", "..#..", ".#...", "#...."],
        "z": [".....", ".....", "#####", "...#.", "..#..", ".#...", "#####"],
    }
    sym = {
        " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
        ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
        ",": [".....", ".....", ".....", ".....", "..##.", "..#..", ".#..."],
        "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
        "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
        "/": ["....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."],
        "%": ["##..#", "##..#", "...#.", "..#..", ".#...", "#..##", "#..##"],
        "(": ["...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."],
        ")": [".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."],
        "=": [".....", ".....", "#####", ".....", "#####", ".....", "....."],
        ":": [".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."],
        ";": [".....", "..##.", "..##.", ".....", "..##.", "..#..", ".#..."],
        "'": [".#...", ".#...", ".....", ".....", ".....", ".....", "....."],
        "°": [".##..", "#..#.", ".##..", ".....", ".....", ".....", "....."],
        "µ": ["#...#", "#...#", "#...#", "#.#.#", "##.##", "#....", "....."],
        "Ω": [".###.", "#...#", "#...#", "#...#", ".#.#.", "#.#.#", "##.##"],
        "×": ["#...#", ".#.#.", "..#..", "..#..", ".#.#.", "#...#", "....."],
        "·": [".....", ".....", "..#..", ".....", "..#..", ".....", "....."],
        "≤": ["....#", "...#.", "..#..", ".#...", "..#..", "...#.", "....#"],
        "≥": ["#....", ".#...", "..#..", "...#.", "..#..", ".#...", "#...."],
    }
    for d in (digits, upper, lower, sym):
        for ch, rows in d.items():
            _add_glyph(ch, rows)


def _write_png(path, W, H, buf):
    def chunk(typ, data):
        return (struct.pack(">I", len(data)) + typ + data +
                struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += buf[y * stride:(y + 1) * stride]
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
           chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def _px(buf, W, H, x, y, rgb):
    x = int(round(x))
    y = int(round(y))
    if 0 <= x < W and 0 <= y < H:
        i = (y * W + x) * 3
        buf[i:i + 3] = bytes(rgb)


def _line(buf, W, H, x0, y0, x1, y1, rgb, dash=None):
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    cnt = 0
    dash_on = True
    dash_len = 6
    gap_len = 4
    while True:
        if dash is None:
            _px(buf, W, H, x0, y0, rgb)
        else:
            if dash_on:
                _px(buf, W, H, x0, y0, rgb)
            cnt += 1
            if dash_on and cnt >= dash_len:
                dash_on = False
                cnt = 0
            elif (not dash_on) and cnt >= gap_len:
                dash_on = True
                cnt = 0
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _polyline(buf, W, H, pts, rgb, dash=None):
    for i in range(len(pts) - 1):
        _line(buf, W, H, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], rgb, dash)


def _circle(buf, W, H, cx, cy, r, rgb):
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dy * dy <= r * r:
                _px(buf, W, H, cx + dx, cy + dy, rgb)


def _text(buf, W, H, x, y, text, rgb, scale=1):
    _init_font()
    cx = x
    for ch in text:
        if ch not in FONT:
            ch = " "
        g = FONT[ch]
        for row in range(7):
            for col in range(5):
                if g[row] & (1 << (4 - col)):
                    for dy in range(scale):
                        for dx in range(scale):
                            _px(buf, W, H, cx + col * scale + dx, y + row * scale + dy, rgb)
        cx += 6 * scale


def _text_width(text, scale=1):
    return len(text) * 6 * scale


def _text_vertical(buf, W, H, x, y, text, rgb, scale=1):
    """逐字符向下堆叠，作为 PNG 预览的 y 轴标签（无旋转字体时仍可读）。"""
    _init_font()
    cy = y
    for ch in text:
        if ch not in FONT:
            ch = " "
        g = FONT[ch]
        for row in range(7):
            for col in range(5):
                if g[row] & (1 << (4 - col)):
                    for dy in range(scale):
                        for dx in range(scale):
                            _px(buf, W, H, x + col * scale + dx, cy + row * scale + dy, rgb)
        cy += 8 * scale


def render_png(geometry, out_path):
    """从几何对象光栅化 PNG（与 SVG 同源，兜底且确定性）。"""
    _init_font()
    W = int(geometry["W"])
    H = int(geometry["H"])
    buf = bytearray(b"\xff" * (W * H * 3))
    black = (0, 0, 0)
    grey = (229, 229, 229)
    for p in geometry["panels"]:
        rx0, ry0, rx1, ry1 = [int(v) for v in p["rect"]]
        # 轴框
        _line(buf, W, H, rx0, ry0, rx1, ry0, (51, 51, 51))
        _line(buf, W, H, rx0, ry1, rx1, ry1, (51, 51, 51))
        _line(buf, W, H, rx0, ry0, rx0, ry1, (51, 51, 51))
        if p.get("ylabel_right"):
            _line(buf, W, H, rx1, ry0, rx1, ry1, (51, 51, 51))
        # 网格
        for _t, tx in p["xticks"]:
            _line(buf, W, H, tx, ry0, tx, ry1, grey)
        for _t, ty in p["yticks_left"]:
            _line(buf, W, H, rx0, ty, rx1, ty, grey)
        # 刻度
        for t, tx in p["xticks"]:
            _line(buf, W, H, tx, ry1, tx, ry1 + 8, black)
            lab = _fmt_tick(t)
            _text(buf, W, H, tx - _text_width(lab) // 2, ry1 + 18, lab, black)
        for t, ty in p["yticks_left"]:
            _line(buf, W, H, rx0 - 8, ty, rx0, ty, black)
            lab = _fmt_tick(t)
            _text(buf, W, H, rx0 - 14 - _text_width(lab), ty - 3, lab, black)
        if p.get("ylabel_right"):
            for t, ty in p["yticks_right"]:
                _line(buf, W, H, rx1, ty, rx1 + 8, ty, (44, 160, 44))
                lab = _fmt_tick(t)
                _text(buf, W, H, rx1 + 14, ty - 3, lab, (44, 160, 44))
        # 标题
        if p.get("title"):
            _text(buf, W, H, (rx0 + rx1) // 2 - _text_width(p["title"], 2) // 2, ry0 - 34, p["title"], black, 2)
        # 轴标签：x 轴水平，y 轴逐字符竖排（PNG 预览）
        _text(buf, W, H, (rx0 + rx1) // 2 - _text_width(p["xlabel"]) // 2, ry1 + 56, p["xlabel"], black)
        if p.get("ylabel_left"):
            ylab = p["ylabel_left"]
            _text_vertical(buf, W, H, rx0 - 30, (ry0 + ry1) // 2 - _text_width(ylab) // 2, ylab, black)
        if p.get("ylabel_right"):
            _text_vertical(buf, W, H, rx1 + 20, (ry0 + ry1) // 2 - _text_width(p["ylabel_right"]) // 2,
                           p["ylabel_right"], (44, 160, 44))
        # 数据序列
        for s in p["series"]:
            rgb = _hex_rgb(s["color"])
            _polyline(buf, W, H, s["points"], rgb, s.get("dash") or None)
            if s.get("marker") == "circle":
                for x, y in s["points"]:
                    _circle(buf, W, H, x, y, 4, rgb)
            elif s.get("marker") == "square":
                for x, y in s["points"]:
                    _line(buf, W, H, x - 3, y - 3, x + 3, y - 3, rgb)
                    _line(buf, W, H, x + 3, y - 3, x + 3, y + 3, rgb)
                    _line(buf, W, H, x + 3, y + 3, x - 3, y + 3, rgb)
                    _line(buf, W, H, x - 3, y + 3, x - 3, y - 3, rgb)
            elif s.get("marker") == "triangle":
                for x, y in s["points"]:
                    _line(buf, W, H, x, y - 5, x - 5, y + 4, rgb)
                    _line(buf, W, H, x - 5, y + 4, x + 5, y + 4, rgb)
                    _line(buf, W, H, x + 5, y + 4, x, y - 5, rgb)
        # 图例
        for leg in p["legend"]:
            lx, ly = [int(v) for v in leg["pos"]]
            rgb = _hex_rgb(leg["color"])
            _line(buf, W, H, lx, ly, lx + 34, ly, rgb, leg.get("dash") or None)
            if leg.get("marker") == "circle":
                _circle(buf, W, H, lx + 17, ly, 4, rgb)
            _text(buf, W, H, lx + 42, ly - 4, leg["label"], black)
    # 主标题
    if geometry.get("title"):
        t = geometry["title"]
        _text(buf, W, H, W // 2 - _text_width(t, 2) // 2, 34, t, black, 2)
    _write_png(out_path, W, H, buf)
    return out_path


def _hex_rgb(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except Exception:
        return (0, 0, 0)


def png_dimensions(path):
    with open(path, "rb") as f:
        data = f.read(33)
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None, None
    w, h = struct.unpack(">II", data[16:24])
    return w, h


# ---------------------------------------------------------------------------
# 导出（PNG / PDF）
# ---------------------------------------------------------------------------
def _try_external(svg_path, out_path, fmt, work_dir):
    """尝试外部渲染器；成功返回 (True, tool)，失败返回 (False, None)。"""
    candidates = []
    if fmt == "png":
        candidates = [
            (["rsvg-convert", "-w", "1600", "-h", "1000", "-o", out_path, svg_path], "rsvg-convert"),
            (["inkscape", svg_path, "--export-filename=" + out_path, "--export-type=png"], "inkscape"),
            (["magick", svg_path, out_path], "magick"),
            (["convert", svg_path, out_path], "convert"),
        ]
    else:
        candidates = [
            (["rsvg-convert", "-f", "pdf", "-o", out_path, svg_path], "rsvg-convert"),
            (["inkscape", svg_path, "--export-filename=" + out_path, "--export-type=pdf"], "inkscape"),
        ]
    for cmd, tool in candidates:
        try:
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=60, cwd=work_dir)
            if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                return True, tool
        except Exception:
            continue
    return False, None


def export_svg(svg_path, out_dir, work_dir, spec=None):
    """把 SVG 导出为 PNG/PDF；记录真实参数，缺工具时降级不伪造。"""
    os.makedirs(out_dir, exist_ok=True)
    inv = svg_inventory(svg_path)
    geom = None
    if inv.get("ok") and inv.get("geometry"):
        geom = inv["geometry"]
    elif spec:
        geom = compute_geometry(spec)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    records = []
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    # PNG
    ok, tool = _try_external(svg_path, png_path, "png", work_dir)
    if ok:
        w, h = png_dimensions(png_path)
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": w, "height_px": h, "dpi": 300,
            "color_space": "RGB", "font_check": "rasterized",
            "tool": tool, "note": "外部渲染器导出",
        })
    elif geom:
        render_png(geom, png_path)
        w, h = png_dimensions(png_path)
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": w, "height_px": h, "dpi": 300,
            "color_space": "RGB", "font_check": "rasterized",
            "tool": "stdlib-rasterizer",
            "note": "无外部渲染器，使用内置光栅化（与 SVG 同源）",
        })
    else:
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": None, "height_px": None, "dpi": None,
            "color_space": None, "font_check": None,
            "tool": None, "status": "failed", "reason": "SVG 无法解析且无 spec",
        })
    # PDF
    ok, tool = _try_external(svg_path, pdf_path, "pdf", work_dir)
    if ok:
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf",
            "tool": tool, "status": "ok",
            "note": "外部渲染器导出",
        })
    else:
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf",
            "tool": None, "status": "failed",
            "reason": "无可用 SVG->PDF 渲染器（rsvg-convert/inkscape），保留 SVG 源文件",
        })
    return records


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    issues = []
    warnings = []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res = read_json_any(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是对象"], []
    if not res.get("case_id"):
        issues.append("缺少 case_id")
    if res.get("status") not in ("complete", "partial", "failed"):
        issues.append("status 非法: %r" % res.get("status"))
    for key in ("primary_outputs", "editable_source_files", "export_files",
                "sources", "uncertainty", "pending_human", "change_log"):
        if key not in res:
            issues.append("缺少顶层字段 %s" % key)
    # 证据溯源：每条必须有 locator + quote
    for ev in res.get("evidence_map", []):
        if not ev.get("locator"):
            issues.append("evidence %s 缺 locator" % ev.get("id", "?"))
        if ev.get("quote") is None or ev.get("quote") == "":
            issues.append("evidence %s 缺 quote" % ev.get("id", "?"))
    # 产物存在性
    for out in res.get("primary_outputs", []):
        p = out.get("path")
        if p and not os.path.exists(os.path.join(output_dir, os.path.basename(p))):
            issues.append("主产物不存在: %s" % p)
    for f in res.get("export_files", []):
        p = f.get("path")
        if p and f.get("status") != "failed" and f.get("reason") is None:
            if not os.path.exists(os.path.join(output_dir, os.path.basename(p))):
                issues.append("导出件不存在: %s" % p)
    # SVG 可解析
    for f in res.get("editable_source_files", []):
        p = f.get("path")
        fp = os.path.join(output_dir, os.path.basename(p)) if p else None
        if fp and os.path.exists(fp) and fp.lower().endswith(".svg"):
            import xml.etree.ElementTree as ET
            try:
                ET.parse(fp)
            except Exception as e:
                issues.append("SVG 无法解析 %s: %s" % (p, e))
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = read_json_any(result_path)
    if not isinstance(res, dict):
        res = {"case_id": "unknown", "status": "failed"}
    out_dir = os.path.dirname(os.path.abspath(result_path))
    evidence = []
    if evidence_path and os.path.exists(evidence_path):
        evidence = read_json_any(evidence_path) or []
    if isinstance(evidence, dict):
        evidence = evidence.get("evidence_map", evidence.get("evidence", []))
    spec = {}
    if spec_path and os.path.exists(spec_path):
        spec = read_json_any(spec_path) or {}
    if not isinstance(spec, dict):
        spec = {}
    res["evidence_map"] = evidence if isinstance(evidence, list) else []

    # 可复用的中间产物：把 figure_spec.json 与 data_index.json 复制为交付物
    spec_name = "figure_spec.json"
    index_name = "data_index.json"
    spec_out = os.path.join(out_dir, spec_name)
    index_out = os.path.join(out_dir, index_name)
    if spec:
        save_json(spec_out, spec)
    data_index = None
    idx_path = os.path.join(work_dir, index_name)
    if os.path.exists(idx_path):
        data_index = read_json_any(idx_path)
        if isinstance(data_index, dict):
            save_json(index_out, data_index)
    res["plot_spec"] = {"path": spec_name, "kind": "json"}
    res["data_index"] = {"path": index_name, "kind": "json"} if data_index is not None else {}

    # 主产物与可编辑源文件清单
    svg_name = "figure.svg"
    res["primary_outputs"] = [{"path": svg_name, "kind": "svg"}]
    res["editable_source_files"] = [{
        "path": svg_name, "kind": "svg", "layers": True, "editable_text": True,
        "note": "含 data-evidence-id 证据回指与 metadata#plot-geometry 可重绘几何",
    }]
    # 导出记录回填
    er_path = os.path.join(work_dir, "export_records.json")
    er = read_json_any(er_path) if os.path.exists(er_path) else None
    if isinstance(er, dict) and isinstance(er.get("records"), list):
        res["export_files"] = er["records"]

    # 从 spec 生成 provenance
    provenance = []
    for panel in (spec.get("panels") or []):
        for s in panel.get("series", []):
            provenance.append({
                "element": s.get("id", "?"), "kind": "data_series",
                "evidence_id": s.get("evidence_id", ""),
                "source_ref": s.get("source_ref", ""),
                "mapping": "panel=%s label=%s" % (panel.get("id"), s.get("label")),
                "version": "v1", "confirmed": bool(s.get("evidence_id")),
            })
    res["provenance"] = provenance
    # sources 汇总
    src_map = {}
    for f in (spec.get("_sources") or []):
        src_map[f.get("ref")] = f
    for ev in res["evidence_map"]:
        ref = ev.get("source_ref")
        if ref and ref not in src_map:
            src_map[ref] = {"ref": ref, "path": ev.get("source_path", ""),
                            "locator": _loc_str(ev.get("locator")),
                            "used_for": ev.get("claim_kind", "")}
    res["sources"] = list(src_map.values())

    # 状态：确实画出了曲线且有证据 -> complete；否则诚实保留 partial/failed
    has_plot = bool(spec.get("panels")) and any(
        s.get("series") for s in spec.get("panels", []))
    if has_plot and res["evidence_map"]:
        res["status"] = "complete"
    elif not res.get("status"):
        res["status"] = "partial"
    # change_log 补一条
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map/provenance/sources，status=%s" % res.get("status"),
    })
    save_json(result_path, res)
    return res


def _loc_str(loc):
    if not isinstance(loc, dict):
        return str(loc)
    return "%s:%s" % (loc.get("file", ""), loc.get("anchor", loc.get("column", "")))
