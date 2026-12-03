#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 电池充放电与循环性能绘图 Skill 的实现层（仅 Python 标准库）。

职责链路：发现输入 → 解析数据表(CSV/TSV/TXT/XLSX/JSON) → 按表推断绘图语义
（充放电曲线 / 循环性能）→ 生成多图 figure_spec → 渲染可编辑 SVG →
导出 PNG/PDF → 校验 result.json 契约。

设计取舍（相对通用绘图包）：
1. 一切路径用 os.path，不假设固定文件名；坏编码/坏 JSON 降级不崩溃。
2. 数据列按语义角色（voltage/capacity/current/cycle/time/efficiency…）自动识别，
   单位优先取表头括号原文，否则按量级推断并写入 uncertainty。
3. 每个数据表出独立 figure；仅存充放电原始数据时派生循环容量图（标 derived）。
4. 图形数据只保存在 work/figure_spec.json，result.json 只留溯源与元信息。
5. SVG 为原生可编辑分层文本；PNG/PDF 经 subprocess 调用可选外部渲染器，
   全部缺失时回退标准库光栅器（曲线可见、文字省略，并如实标注）。
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import struct
import subprocess
import time
import zlib
import zipfile
import xml.etree.ElementTree as ET

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
           "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]

DATA_EXTS = (".csv", ".tsv", ".txt", ".dat", ".xy", ".xlsx", ".xls", ".json")


# --------------------------------------------------------------------------
# 基础 IO：容忍 BOM / 坏编码 / 坏 JSON，不崩溃
# --------------------------------------------------------------------------

def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def read_text(path: str) -> str:
    data = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path: str):
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (ValueError, OSError, UnicodeDecodeError):
        try:
            with open(path, "r", encoding="gb18030") as f:
                return json.load(f)
        except Exception:
            return {}


def save_json(path: str, obj) -> None:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def append_log(res: dict, action: str, detail: str) -> None:
    res.setdefault("change_log", []).append(
        {"time": now_iso(), "action": action, "detail": detail})


def load_figure_specs(path: str):
    """figure_spec.json 兼容单对象 / 列表 / {'figures': [...]} 三种形态，返回列表。"""
    obj = load_json(path)
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict) and isinstance(obj.get("figures"), list):
        return obj["figures"]
    if isinstance(obj, dict) and obj.get("series") is not None:
        return [obj]
    return []


# --------------------------------------------------------------------------
# 输入发现与解析
# --------------------------------------------------------------------------

def discover_inputs(input_dir: str):
    """返回 (case_path, task_path, materials, warnings)。不假设固定文件名。"""
    warnings = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]

    case_path = os.path.join(input_dir, "case.json")
    if not os.path.exists(case_path):
        alt = [os.path.join(input_dir, n) for n in os.listdir(input_dir)
               if n.lower() in ("case.json", "input.json", "task.json")]
        case_path = alt[0] if alt else None
        if not case_path:
            warnings.append("未找到 case.json，case_id 将填 unknown")

    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(task_path):
        task_path = None
        warnings.append("未找到 task.md")

    materials = []
    for root, _dirs, files in os.walk(input_dir):
        for fn in files:
            low = fn.lower()
            if low in ("case.json", "task.md", "input.json"):
                continue
            if low.endswith(DATA_EXTS):
                materials.append(os.path.join(root, fn))
    materials.sort()
    return case_path, task_path, materials, warnings


def scan_task(task_path):
    if not task_path:
        return {}
    text = read_text(task_path)
    title = ""
    m = re.search(r"^#\s*(.+)$", text, re.M)
    if m:
        title = m.group(1).strip()
    return {"title": title, "has_text": bool(text.strip()), "chars": len(text)}


# --------------------------------------------------------------------------
# 数据表解析（CSV/TSV/TXT/XLSX/JSON）
# --------------------------------------------------------------------------

def to_number(s):
    if s is None:
        return None
    if not isinstance(s, str):
        return s
    s = s.strip()
    if not s:
        return None
    try:
        return float(s.replace(",", "").replace(" ", ""))
    except ValueError:
        return s


def sniff_delimiter(line: str) -> str:
    for d in ("\t", ";", ",", " "):
        if d in line:
            return d
    return ","


def parse_table(path: str):
    low = path.lower()
    rec = {"path": path, "name": os.path.basename(path),
           "header": [], "rows": [], "delimiter": None,
           "num_rows": 0, "note": ""}
    try:
        if low.endswith(".xlsx") or low.endswith(".xls"):
            header, rows = _parse_xlsx(path)
            rec["delimiter"] = "xlsx"
        elif low.endswith(".json"):
            header, rows = _parse_json(path)
            rec["delimiter"] = "json"
        else:
            text = read_text(path)
            sample = text[:20000]
            lines = [ln for ln in sample.splitlines() if ln.strip()]
            delim = sniff_delimiter(lines[0]) if lines else ","
            reader = csv.reader(io.StringIO(text), delimiter=delim)
            raw = [r for r in reader if any(c.strip() for c in r)]
            if not raw:
                rec["note"] = "空表"
                return rec
            header = [h.strip() for h in raw[0]]
            rows = [[to_number(c) for c in r] for r in raw[1:]]
            rec["delimiter"] = delim
        rec["header"] = header
        rec["rows"] = rows
        rec["num_rows"] = len(rows)
    except Exception as e:  # 任何解析异常都降级为可读说明
        rec["note"] = "解析失败: %s" % e
    return rec


def _parse_xlsx(path: str):
    NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall(NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
        names = z.namelist()
        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in names:
            sheet_name = next((n for n in names
                               if re.match(r"xl/worksheets/sheet\d+\.xml$", n)), None)
        if not sheet_name:
            return [], []
        root = ET.fromstring(z.read(sheet_name))
        raw = []
        for row in root.iter(NS + "row"):
            cells = []
            for c in row.findall(NS + "c"):
                t = c.get("t")
                v = c.find(NS + "v")
                inline = c.find(NS + "is")
                val = None
                if t == "s" and v is not None:
                    val = shared[int(v.text)]
                elif t == "inlineStr" and inline is not None:
                    val = "".join(x.text or "" for x in inline.iter(NS + "t"))
                elif v is not None:
                    val = v.text
                cells.append(val)
            if any(x not in (None, "") for x in cells):
                raw.append(cells)
    if not raw:
        return [], []
    header = [str(x).strip() if x is not None else "" for x in raw[0]]
    rows = [[to_number(c) for c in r] for r in raw[1:]]
    return header, rows


def _parse_json(path: str):
    obj = load_json(path)
    if isinstance(obj, dict):
        data = obj.get("data") or obj.get("rows") or obj.get("records") or []
        cols = obj.get("columns") or obj.get("header") or []
        if cols:
            return [str(c) for c in cols], [list(r) if isinstance(r, (list, tuple))
                                            else [r.get(c) for c in cols] for r in data]
        if isinstance(data, list) and data and isinstance(data[0], dict):
            cols = list(data[0].keys())
            return cols, [[to_number(r.get(c)) for c in cols] for r in data]
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        cols = list(obj[0].keys())
        return cols, [[to_number(r.get(c)) for c in cols] for r in obj]
    return [], []


# --------------------------------------------------------------------------
# 列角色识别与单位推断
# --------------------------------------------------------------------------

ROLE_RULES = [
    ("voltage",    re.compile(r"voltage|potential|electric|\bv\b|电压|电位|电势", re.I)),
    ("efficiency", re.compile(r"efficiency|coulombic|\bce\b|效率|库仑", re.I)),
    ("capacity",   re.compile(r"capacity|\bcap\b|specific|容量|比容量", re.I)),
    ("current",    re.compile(r"current|\bamp\b|\bi\b|电流", re.I)),
    ("cycle",      re.compile(r"cycle|\bcyc\b|循环|圈数|周数", re.I)),
    ("time",       re.compile(r"time|\bt\b|时长|时间", re.I)),
    ("step",       re.compile(r"step|工步|步骤", re.I)),
    ("energy",     re.compile(r"energy|能量", re.I)),
]


def classify_header(h: str):
    h = (h or "").strip()
    for role, pat in ROLE_RULES:
        if pat.search(h):
            return role
    return None


def extract_unit(h: str):
    m = re.search(r"[\[(（]\s*([^)）\]]+?)\s*[)）\]]", h or "")
    return m.group(1).strip() if m else None


def capacity_is_specific(h: str, vals):
    h = (h or "").lower()
    if "specific" in h or "mah/g" in h or "g-1" in h or "g⁻¹" in h or "比容量" in h:
        return True
    nums = [v for v in vals if isinstance(v, (int, float))]
    return bool(nums and 20 <= max(abs(n) for n in nums) <= 1000)


def infer_unit(role, header, vals):
    unit = extract_unit(header)
    if unit:
        return unit
    nums = [v for v in vals if isinstance(v, (int, float))]
    if not nums:
        return None
    hi = max(abs(n) for n in nums)
    if role == "voltage":
        return "mV" if hi < 1 else "V"
    if role == "capacity":
        return "mAh/g" if capacity_is_specific(header, nums) else ("Ah" if hi < 10 else "mAh")
    if role == "current":
        return "mA" if hi < 1 else "A"
    if role == "time":
        return "s" if hi > 1000 else "h"
    if role == "efficiency":
        return "%"
    return None


def axis_label(role, unit):
    u = unit or ""
    if role == "voltage":
        return "Voltage (V)" if u in ("V", "", "mV") else "Voltage (%s)" % u
    if role == "capacity":
        return "Specific capacity (mAh g⁻¹)" if u in ("mAh/g", "mAh g-1", "mAh g⁻¹") \
            else "Capacity (%s)" % u
    if role == "current":
        return "Current (%s)" % u
    if role == "time":
        return "Time (%s)" % u
    if role == "efficiency":
        return "Coulombic efficiency (%)"
    if role == "cycle":
        return "Cycle number"
    return u or role


def is_discharge_col(h: str):
    return bool(re.search(r"discharge|\bdis\b|\bdch\b|放电", h or "", re.I))


def is_charge_col(h: str):
    if is_discharge_col(h):
        return False
    return bool(re.search(r"charge|\bchg\b|充电", h or "", re.I))


# --------------------------------------------------------------------------
# 绘图语义构建：数据表 → figure_spec
# --------------------------------------------------------------------------

def _col_values(table, col):
    return [row[col] if col < len(row) else None for row in table["rows"]]


def _num_list(vals):
    return [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return "%dth" % n
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n % 10, "%dth" % n)


def _column_index(header):
    idx = {}
    for i, h in enumerate(header):
        r = classify_header(h)
        if r:
            idx.setdefault(r, []).append(i)
    return idx


def _new_spec(case, task):
    return {
        "plot_type": None, "title": "", "subtitle": "",
        "size": {"width_px": 1600, "height_px": 1000},
        "x_axis": {}, "y_axes": [], "series": [], "sources": [],
        "provenance": [], "uncertainty": [], "notes": [], "error": None,
    }


def _add_series(spec, label, xs, ys, color, marker, y_axis, source):
    series = {"label": label, "x": xs, "y": ys, "color": color,
              "marker": marker, "y_axis": y_axis, "source": source}
    spec["series"].append(series)
    return series


def build_spec(case, task, table):
    spec = _new_spec(case, task)
    title = case.get("title") or task.get("title") or \
        "Battery charge–discharge and cycling performance"
    spec["title"] = title
    if table is None or not table.get("header") or not table.get("rows"):
        spec["error"] = "未发现可解析的数据表"
        spec["uncertainty"].append(
            {"item": "数据源", "reason": "无有效表头/数据行",
             "impact": "无法绘图", "mitigation": "补充数据文件后重跑 extract"})
        return spec

    header = table["header"]
    idx = _column_index(header)
    has_voltage = "voltage" in idx
    has_capacity = "capacity" in idx
    has_cycle = "cycle" in idx
    has_time = "time" in idx
    has_eff = "efficiency" in idx
    spec["sources"].append({"ref": table["name"], "path": table["path"],
                            "used_for": "全部数据系列"})

    if has_voltage and (has_capacity or has_time):
        _build_charge_discharge(spec, table, idx, header)
    elif has_cycle and (has_capacity or has_eff):
        _build_cycling(spec, table, idx, header)
    else:
        spec["error"] = "无法推断绘图语义（需 voltage+capacity/time 或 cycle+capacity/efficiency）"
        spec["uncertainty"].append(
            {"item": "绘图语义", "reason": "表头未识别到可绘图的列组合: %s" % header,
             "impact": "未生成图形", "mitigation": "检查表头命名或补充表头说明"})
    return spec


def _build_charge_discharge(spec, table, idx, header):
    x_role = "capacity" if "capacity" in idx else "time"
    xcol = idx[x_role][0]
    ycol = idx["voltage"][0]
    xs_all = _col_values(table, xcol)
    ys_all = _col_values(table, ycol)
    xunit = infer_unit(x_role, header[xcol], xs_all)
    yunit = infer_unit("voltage", header[ycol], ys_all)

    spec["plot_type"] = "charge_discharge"
    spec["subtitle"] = "Charge–discharge curves"
    spec["x_axis"] = {"label": axis_label(x_role, xunit), "unit": xunit,
                      "role": x_role, "col": header[xcol]}
    spec["y_axes"].append({"label": axis_label("voltage", yunit), "unit": yunit,
                           "side": "left", "role": "voltage",
                           "col": header[ycol], "color": "#000000"})
    src = {"file": table["name"], "x_col": header[xcol], "y_col": header[ycol]}

    cycles = None
    if "cycle" in idx:
        cycles = _col_values(table, idx["cycle"][0])

    if cycles is None:
        xs = _num_list(xs_all); ys = _num_list(ys_all)
        n = min(len(xs), len(ys))
        _add_series(spec, "Cell", xs[:n], ys[:n], PALETTE[0], None, 0,
                    dict(src, rows=n, cycle=None))
    else:
        groups = {}
        for x, y, c in zip(xs_all, ys_all, cycles):
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                continue
            k = int(round(c)) if isinstance(c, (int, float)) else None
            groups.setdefault(k, ([], []))
            groups[k][0].append(x); groups[k][1].append(y)
        keys = sorted(k for k in groups if k is not None)
        if not keys:
            keys = [None]
        pick = keys if len(keys) <= 8 else keys[:4] + keys[-3:]
        for j, k in enumerate(pick):
            xs, ys = groups.get(k, groups.get(None, ([], [])))
            if not xs:
                continue
            _add_series(spec, ordinal(k) if k is not None else "Cell", xs, ys,
                        PALETTE[j % len(PALETTE)], None, 0,
                        dict(src, rows=len(xs), cycle=k))


def _build_cycling(spec, table, idx, header):
    ccol = idx["cycle"][0]
    xs = _col_values(table, ccol)
    spec["plot_type"] = "cycling"
    spec["subtitle"] = "Cycling performance"
    spec["x_axis"] = {"label": "Cycle number", "unit": "cycle", "role": "cycle",
                      "col": header[ccol]}

    cap_cols = idx.get("capacity", [])
    eff_cols = idx.get("efficiency", [])

    y_left_label = None
    y_left_unit = None
    used_caps = []
    for i in cap_cols:
        h = header[i]
        vals = _col_values(table, i)
        if is_discharge_col(h):
            lab = "Discharge capacity"
        elif is_charge_col(h):
            lab = "Charge capacity"
        else:
            lab = "Specific capacity" if capacity_is_specific(h, vals) else "Capacity"
        unit = infer_unit("capacity", h, vals)
        used_caps.append((i, lab, unit))
        if y_left_label is None:
            y_left_label = axis_label("capacity", unit)
            y_left_unit = unit
        color = "#1f77b4" if is_discharge_col(h) or not is_charge_col(h) else "#d62728"
        xs_n = _num_list(xs); ys_n = _num_list(vals)
        n = min(len(xs_n), len(ys_n))
        _add_series(spec, lab, xs_n[:n], ys_n[:n], color, "circle", 0,
                    {"file": table["name"], "x_col": header[ccol], "y_col": h,
                     "rows": n, "cycle": None})

    if used_caps:
        spec["y_axes"].append({"label": y_left_label, "unit": y_left_unit,
                               "side": "left", "role": "capacity",
                               "col": header[used_caps[0][0]], "color": "#000000"})
    else:
        spec["y_axes"].append({"label": "Capacity", "unit": None, "side": "left",
                               "role": "capacity", "col": "", "color": "#000000"})

    for i in eff_cols:
        h = header[i]
        vals = _col_values(table, i)
        unit = infer_unit("efficiency", h, vals)
        xs_n = _num_list(xs); ys_n = _num_list(vals)
        n = min(len(xs_n), len(ys_n))
        _add_series(spec, "Coulombic efficiency", xs_n[:n], ys_n[:n],
                    "#d62728", "circle", 1,
                    {"file": table["name"], "x_col": header[ccol], "y_col": h,
                     "rows": n, "cycle": None})
        spec["y_axes"].append({"label": axis_label("efficiency", unit), "unit": unit,
                               "side": "right", "role": "efficiency",
                               "col": h, "color": "#d62728"})


def _derive_cycling(spec_cd, table, idx, header):
    """仅存充放电原始数据时，按各循环最大比容量派生容量-循环曲线（CE 不派生）。"""
    if "cycle" not in idx or "capacity" not in idx:
        return None
    ccol = idx["cycle"][0]
    qcol = idx["capacity"][0]
    cycles = _col_values(table, ccol)
    caps = _col_values(table, qcol)
    per = {}
    for c, q in zip(cycles, caps):
        if isinstance(c, (int, float)) and isinstance(q, (int, float)):
            k = int(round(c))
            per[k] = max(per.get(k, -1e18), q)
    keys = sorted(per)
    if len(keys) < 2:
        return None
    unit = infer_unit("capacity", header[qcol], caps)
    spec = _new_spec({"title": spec_cd.get("title")}, {})
    spec["plot_type"] = "cycling"
    spec["title"] = spec_cd.get("title", "")
    spec["subtitle"] = "Cycling performance (derived from charge–discharge data)"
    spec["x_axis"] = {"label": "Cycle number", "unit": "cycle", "role": "cycle",
                      "col": header[ccol]}
    spec["y_axes"].append({"label": axis_label("capacity", unit), "unit": unit,
                           "side": "left", "role": "capacity",
                           "col": header[qcol], "color": "#000000"})
    spec["sources"].append({"ref": table["name"], "path": table["path"],
                            "used_for": "派生循环性能（各循环最大比容量）"})
    spec["uncertainty"].append(
        {"item": "派生循环容量", "reason": "放电容量按各循环最大比容量派生，CE 未派生",
         "impact": "为近似值，非原始放电容量列", "mitigation": "人工核对原始步长/电流方向数据"})
    spec["notes"].append("derived")
    _add_series(spec, "Discharge capacity (derived)",
                [float(k) for k in keys], [float(per[k]) for k in keys],
                "#1f77b4", "circle", 0,
                {"file": table["name"], "x_col": header[ccol], "y_col": header[qcol],
                 "rows": len(keys), "cycle": None, "derived": True})
    return spec


def build_specs(case, task, tables):
    """每个可绘图的表出独立 figure；纯充放电数据补一个派生循环图。"""
    specs = []
    for t in tables:
        if not t.get("header") or not t.get("rows"):
            continue
        spec = build_spec(case, task, t)
        if spec.get("series"):
            specs.append(spec)
    if not specs:
        spec = build_spec(case, task, tables[0] if tables else None)
        return [spec]

    # 只有充放电原始数据且无现成循环图 → 派生容量-循环图
    types = {s.get("plot_type") for s in specs}
    if "charge_discharge" in types and "cycling" not in types:
        for t in tables:
            idx = _column_index(t.get("header", []))
            derived = _derive_cycling(specs[0], t, idx, t.get("header", []))
            if derived and derived.get("series"):
                specs.append(derived)
                break

    # 全局唯一证据号 + 溯源
    n = 0
    for spec in specs:
        spec["provenance"] = []
        for k, s in enumerate(spec["series"], 1):
            n += 1
            eid = "ev_%03d" % n
            s["evidence_id"] = eid
            src = s["source"]
            derived = bool(src.get("derived"))
            spec["provenance"].append({
                "element": "series:%d" % k, "kind": "data_series",
                "evidence_id": eid, "source_ref": src["file"],
                "mapping": "y=%s, x=%s, source=%s" % (src["y_col"], src["x_col"], src["file"]),
                "version": "v1", "confirmed": not derived})
    return specs


def build_evidence(specs):
    out = []
    for spec in specs:
        for s in spec.get("series", []):
            src = s.get("source", {})
            derived = bool(src.get("derived"))
            quote = "columns=[%s, %s]; rows=%s" % (
                src.get("x_col", "?"), src.get("y_col", "?"), src.get("rows", "?"))
            out.append({
                "id": s.get("evidence_id"),
                "claim_kind": "data_mapping",
                "claim": "series '%s': %s vs %s, source=%s" % (
                    s.get("label"), src.get("y_col"), src.get("x_col"), src.get("file")),
                "source_ref": src.get("file"),
                "locator": {"file": src.get("file"), "x_col": src.get("x_col"),
                            "y_col": src.get("y_col"), "num_points": src.get("rows"),
                            "cycle": src.get("cycle")},
                "quote": quote,
                "status": "inferred" if derived else "confirmed",
                "basis": "table",
                "maps_to": [s.get("evidence_id")],
                "notes": "派生近似值" if derived else "",
            })
        for u in spec.get("uncertainty", []):
            out.append({"id": "ev_u_%02d" % (len(out) + 1), "claim_kind": "inference",
                        "claim": u.get("item"), "source_ref": None,
                        "locator": {"item": u.get("item")},
                        "quote": u.get("reason", ""), "status": "inferred",
                        "basis": "table", "maps_to": [],
                        "notes": u.get("mitigation", "")})
    return out


# --------------------------------------------------------------------------
# 结果骨架与输出契约回填
# --------------------------------------------------------------------------

def _default_for(v):
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {}
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return None
    return ""


def make_skeleton(case, task, warnings=None):
    case = case or {}
    contract = case.get("output_contract") or {}
    res = {}
    for k, v in contract.items():
        res[k] = _default_for(v)
    res["case_id"] = case.get("case_id") or case.get("id") or \
        case.get("challenge_id") or "unknown"
    res.setdefault("status", "partial")
    res.setdefault("primary_outputs", [])
    res.setdefault("figures", [])
    res.setdefault("editable_source_files", [])
    res.setdefault("export_files", [])
    res.setdefault("provenance", [])
    res.setdefault("evidence_map", [])
    res.setdefault("sources", [])
    res.setdefault("uncertainty", [])
    res.setdefault("pending_human", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res.setdefault("change_log", [])
    res["runtime"] = {"started_at": now_iso(), "case_keys": sorted(case.keys())}
    for w in (warnings or []):
        res["uncertainty"].append({"item": "输入", "reason": w,
                                   "impact": "可能影响结果完整性", "mitigation": "补足输入后重跑"})
    append_log(res, "scaffold", "写入 partial 结果骨架")
    return res


# --------------------------------------------------------------------------
# 图形布局与 SVG 渲染（纯标准库）
# --------------------------------------------------------------------------

def nice_step(span, target=6):
    if span <= 0:
        return 1.0
    raw = span / max(1, target)
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * mag * (1 + 1e-9):
            return m * mag
    return 10 * mag


def axis_ticks(lo, hi, target=6):
    if lo is None or hi is None or hi <= lo:
        return [lo or 0.0]
    step = nice_step(hi - lo, target)
    start = math.floor(lo / step) * step
    out = []
    v = start
    while v <= hi + step * 1e-6:
        out.append(round(v, 12))
        v += step
    return out


def fmt_tick(v):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    for d in range(1, 5):
        s = "%.*f" % (d, v)
        if abs(float(s) - v) < 1e-9:
            return s
    return "%.4g" % v


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def compute_layout(spec):
    W = int(spec.get("size", {}).get("width_px", 1600))
    H = int(spec.get("size", {}).get("height_px", 1000))
    dual = len(spec.get("y_axes", [])) > 1
    mL, mR, mT, mB = 130, (130 if dual else 80), 100, 120
    x0, x1 = mL, W - mR
    y0, y1 = H - mB, mT
    axes = []
    for k, ax in enumerate(spec.get("y_axes", [])):
        vals = [s["y"][j] for s in spec.get("series", [])
                if s.get("y_axis") == k for j in range(len(s["y"]))
                if isinstance(s["y"][j], (int, float))]
        if vals:
            lo = min(vals); hi = max(vals)
            if ax.get("role") in ("capacity", "efficiency"):
                lo = 0.0
            step = nice_step(hi - lo if hi > lo else 1.0, 6)
            lo = math.floor(lo / step) * step
            hi = math.ceil(hi / step) * step
        else:
            lo, hi = 0.0, 1.0
        axes.append({"label": ax.get("label", ""), "side": ax.get("side", "left"),
                     "lo": lo, "hi": hi, "ticks": axis_ticks(lo, hi),
                     "color": ax.get("color", "#000000")})
    xvals = [x for s in spec.get("series", []) for x in s.get("x", [])
             if isinstance(x, (int, float))]
    if xvals:
        lo = min(xvals); hi = max(xvals)
        if spec.get("x_axis", {}).get("role") in ("capacity", "cycle"):
            lo = 0.0
        step = nice_step(hi - lo if hi > lo else 1.0, 7)
        lo = math.floor(lo / step) * step
        hi = math.ceil(hi / step) * step
    else:
        lo, hi = 0.0, 1.0
    xax = {"label": spec.get("x_axis", {}).get("label", ""), "lo": lo, "hi": hi,
           "ticks": axis_ticks(lo, hi, 7)}
    return {"W": W, "H": H, "x0": x0, "x1": x1, "y0": y0, "y1": y1,
            "xax": xax, "axes": axes}


def _map_x(x, lay):
    w = lay["x1"] - lay["x0"]
    r = lay["xax"]["hi"] - lay["xax"]["lo"] or 1.0
    return lay["x0"] + (x - lay["xax"]["lo"]) / r * w


def _map_y(y, ax, lay):
    h = lay["y0"] - lay["y1"]
    r = ax["hi"] - ax["lo"] or 1.0
    return lay["y1"] + (ax["hi"] - y) / r * h


def render_svg(spec, out_path):
    lay = compute_layout(spec)
    W, H = lay["W"], lay["H"]
    x0, x1, y0, y1 = lay["x0"], lay["x1"], lay["y0"], lay["y1"]
    lines = []
    lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    lines.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="DejaVu Sans, Arial, Helvetica, sans-serif">'
                 % (W, H, W, H))
    lines.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    lines.append('<title>%s</title>' % _esc(spec.get("title", "")))
    lines.append('<text x="%d" y="44" text-anchor="middle" font-size="30" '
                 'font-weight="bold" fill="#111">%s</text>'
                 % (W // 2, _esc(spec.get("title", ""))))
    if spec.get("subtitle"):
        lines.append('<text x="%d" y="76" text-anchor="middle" font-size="21" '
                     'fill="#555">%s</text>' % (W // 2, _esc(spec.get("subtitle", ""))))

    for t in lay["xax"]["ticks"]:
        px = _map_x(t, lay)
        lines.append('<line x1="%.2f" y1="%d" x2="%.2f" y2="%d" '
                     'stroke="#e3e3e3" stroke-width="1"/>' % (px, y1, px, y0))
    for ax in lay["axes"]:
        if ax["side"] != "left":
            continue
        for t in ax["ticks"]:
            py = _map_y(t, ax, lay)
            lines.append('<line x1="%d" y1="%.2f" x2="%d" y2="%.2f" '
                         'stroke="#e3e3e3" stroke-width="1"/>' % (x0, py, x1, py))

    for sx, sy, ex, ey in ((x0, y0, x1, y0), (x0, y0, x0, y1),
                           (x1, y0, x1, y1), (x0, y1, x1, y1)):
        lines.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333" '
                     'stroke-width="1.5"/>' % (sx, sy, ex, ey))

    for t in lay["xax"]["ticks"]:
        px = _map_x(t, lay)
        lines.append('<line x1="%.2f" y1="%d" x2="%.2f" y2="%d" stroke="#333" '
                     'stroke-width="1.5"/>' % (px, y0, px, y0 + 7))
        lines.append('<text x="%.2f" y="%d" text-anchor="middle" font-size="20" '
                     'fill="#111">%s</text>' % (px, y0 + 32, _esc(fmt_tick(t))))
    for ax in lay["axes"]:
        if ax["side"] == "left":
            for t in ax["ticks"]:
                py = _map_y(t, ax, lay)
                lines.append('<line x1="%d" y1="%.2f" x2="%d" y2="%.2f" stroke="#333" '
                             'stroke-width="1.5"/>' % (x0, py, x0 - 7, py))
                lines.append('<text x="%d" y="%.2f" text-anchor="end" font-size="20" '
                             'fill="#111">%s</text>' % (x0 - 14, py + 7, _esc(fmt_tick(t))))
        else:
            for t in ax["ticks"]:
                py = _map_y(t, ax, lay)
                lines.append('<line x1="%d" y1="%.2f" x2="%d" y2="%.2f" stroke="%s" '
                             'stroke-width="1.5"/>' % (x1, py, x1 + 7, py, ax["color"]))
                lines.append('<text x="%d" y="%.2f" text-anchor="start" font-size="20" '
                             'fill="%s">%s</text>' % (x1 + 14, py + 7, ax["color"],
                                                       _esc(fmt_tick(t))))

    lines.append('<text x="%d" y="%d" text-anchor="middle" font-size="26" fill="#111">%s</text>'
                 % ((x0 + x1) // 2, H - 24, _esc(lay["xax"]["label"])))
    if lay["axes"]:
        ax = lay["axes"][0]
        lines.append('<text transform="translate(%d %d) rotate(-90)" text-anchor="middle" '
                     'font-size="26" fill="#111">%s</text>'
                     % (28, (y0 + y1) // 2, _esc(ax["label"])))
    if len(lay["axes"]) > 1:
        ax = lay["axes"][1]
        lines.append('<text transform="translate(%d %d) rotate(90)" text-anchor="middle" '
                     'font-size="26" fill="%s">%s</text>'
                     % (W - 24, (y0 + y1) // 2, ax["color"], _esc(ax["label"])))

    for i, s in enumerate(spec.get("series", [])):
        ax = lay["axes"][s.get("y_axis", 0)]
        color = s.get("color", PALETTE[i % len(PALETTE)])
        xs, ys = s.get("x", []), s.get("y", [])
        pts = []
        stride = max(1, math.ceil(len(xs) / 6000))
        for j in range(0, len(xs), stride):
            x, y = xs[j], ys[j]
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                continue
            pts.append("%.2f,%.2f" % (_map_x(x, lay), _map_y(y, ax, lay)))
        src = s.get("source", {})
        eid = s.get("evidence_id", "")
        if pts:
            lines.append('<polyline points="%s" fill="none" stroke="%s" '
                         'stroke-width="2.2" stroke-linejoin="round" '
                         'data-evidence-id="%s" data-source-ref="%s"/>'
                         % (" ".join(pts), color, _esc(eid), _esc(src.get("file", ""))))
        if s.get("marker") == "circle":
            for j in range(0, len(xs), max(1, math.ceil(len(xs) / 200))):
                x, y = xs[j], ys[j]
                if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                    continue
                px, py = _map_x(x, lay), _map_y(y, ax, lay)
                lines.append('<circle cx="%.2f" cy="%.2f" r="4.5" fill="%s" '
                             'stroke="#ffffff" stroke-width="1"/>' % (px, py, color))

    series = spec.get("series", [])
    if series:
        labels = [(s["label"], s.get("color", PALETTE[k % len(PALETTE)]))
                  for k, s in enumerate(series)]
        lw = max(len(l) for l, _ in labels) * 13 + 120
        lh = 26 * len(labels) + 30
        lx, ly = x1 - lw - 16, y1 + 16
        lines.append('<rect x="%d" y="%d" width="%d" height="%d" fill="#ffffff" '
                     'fill-opacity="0.92" stroke="#ccc" stroke-width="1"/>' % (lx, ly, lw, lh))
        for k, (lab, c) in enumerate(labels):
            yy = ly + 30 + k * 26
            lines.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="3.5"/>' % (lx + 14, yy, lx + 44, yy, c))
            lines.append('<text x="%d" y="%d" font-size="20" fill="#111">%s</text>'
                         % (lx + 52, yy + 6, _esc(lab)))

    lines.append('<metadata><provenance>%s</provenance></metadata>'
                 % _esc(json.dumps(spec.get("provenance", []), ensure_ascii=False)))
    lines.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return out_path


def svg_inventory(path):
    try:
        root = ET.parse(path).getroot()
        def count(tag):
            return sum(1 for e in root.iter() if e.tag.rsplit("}", 1)[-1] == tag)
        return {"polylines": count("polyline"), "circles": count("circle"),
                "texts": count("text"), "lines": count("line")}
    except Exception as e:
        return {"error": str(e)}


# --------------------------------------------------------------------------
# PNG / PDF 导出（外部渲染器经 subprocess；缺失时标准库回退）
# --------------------------------------------------------------------------

def _run(cmd):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        return p.returncode == 0, (p.stderr.decode("utf-8", "replace")[:200] or "ok")
    except FileNotFoundError:
        return False, "renderer not found"
    except Exception as e:
        return False, str(e)


def _svg_size(svg):
    text = read_text(svg)[:2000]
    w = re.search(r'width="(\d+)"', text)
    h = re.search(r'height="(\d+)"', text)
    return int(w.group(1)) if w else 1600, int(h.group(1)) if h else 1000


def export_svg(svg, out_dir, spec=None):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg))[0]
    w, h = _svg_size(svg)
    spec = spec or {}
    records = []

    png = os.path.join(out_dir, base + ".png")
    png_cmds = [
        ["rsvg-convert", "-w", str(w), "-h", str(h), svg, "-o", png],
        ["inkscape", svg, "--export-filename=" + png, "--export-width=" + str(w)],
        ["magick", svg, "-density", "150", png],
        ["convert", svg, "-density", "150", png],
    ]
    ok, note = False, "no renderer"
    for c in png_cmds:
        ok, note = _run(c)
        if ok and os.path.exists(png) and os.path.getsize(png) > 100:
            break
    if not ok:
        ok = _png_cairosvg(svg, png)
        note = "cairosvg" if ok else note
    if not ok:
        ok = _png_fallback(spec, png, w, h)
        note = "stdlib raster fallback (text omitted)" if ok else note
    records.append({"path": base + ".png", "format": "png",
                    "width_px": w, "height_px": h, "dpi": None,
                    "color_space": "RGB", "status": "ok" if ok else "failed",
                    "note": note})

    pdf = os.path.join(out_dir, base + ".pdf")
    pdf_cmds = [
        ["rsvg-convert", "-f", "pdf", svg, "-o", pdf],
        ["inkscape", svg, "--export-filename=" + pdf],
        ["cairosvg", svg, "-o", pdf],
    ]
    ok2, note2 = False, "no renderer"
    for c in pdf_cmds:
        ok2, note2 = _run(c)
        if ok2 and os.path.exists(pdf) and os.path.getsize(pdf) > 4:
            break
    records.append({"path": base + ".pdf", "format": "pdf",
                    "status": "ok" if ok2 else "failed", "note": note2})
    return records


def _png_cairosvg(svg, png):
    try:
        p = subprocess.run([sys.executable, "-c",
            "import cairosvg,sys; cairosvg.svg2png(url=sys.argv[1], write_to=sys.argv[2])",
            svg, png], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        return p.returncode == 0 and os.path.exists(png) and os.path.getsize(png) > 100
    except Exception:
        return False


def _png_fallback(spec, png, w, h):
    """标准库光栅回退：绘制轴框、网格与曲线/散点（文字省略）。"""
    if not spec or not spec.get("series"):
        return False
    try:
        lay = compute_layout(spec)
        img = [[(255, 255, 255) for _ in range(w)] for _ in range(h)]

        def put(px, py, c):
            if 0 <= px < w and 0 <= py < h:
                img[py][px] = c

        def line(x1, y1, x2, y2, c):
            x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
            dx, dy = abs(x2 - x1), -abs(y2 - y1)
            sx, sy = 1 if x1 < x2 else -1, 1 if y1 < y2 else -1
            err = dx + dy
            while True:
                put(x1, y1, c)
                if x1 == x2 and y1 == y2:
                    break
                e2 = 2 * err
                if e2 >= dy:
                    err += dy; x1 += sx
                if e2 <= dx:
                    err += dx; y1 += sy

        x0, x1, y0, y1 = lay["x0"], lay["x1"], lay["y0"], lay["y1"]
        box, grid = (60, 60, 60), (228, 228, 228)
        for t in lay["xax"]["ticks"]:
            line(_map_x(t, lay), y1, _map_x(t, lay), y0, grid)
        for t in lay["axes"][0]["ticks"]:
            line(x0, _map_y(t, lay["axes"][0], lay), x1, _map_y(t, lay["axes"][0], lay), grid)
        line(x0, y0, x1, y0, box); line(x0, y0, x0, y1, box)
        line(x1, y0, x1, y1, box); line(x0, y1, x1, y1, box)
        for i, s in enumerate(spec.get("series", [])):
            ax = lay["axes"][s.get("y_axis", 0)]
            c = _hex2rgb(s.get("color", PALETTE[i % len(PALETTE)]))
            xs, ys = s.get("x", []), s.get("y", [])
            prev = None
            for x, y in zip(xs, ys):
                if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                    prev = None
                    continue
                px, py = int(_map_x(x, lay)), int(_map_y(y, ax, lay))
                if prev:
                    line(prev[0], prev[1], px, py, c)
                if s.get("marker") == "circle":
                    for dx in (-2, -1, 0, 1, 2):
                        for dy in (-2, -1, 0, 1, 2):
                            put(px + dx, py + dy, c)
                prev = (px, py)
        _write_png(png, w, h, img)
        return True
    except Exception:
        return False


def _hex2rgb(hexstr):
    h = hexstr.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _write_png(path, w, h, img):
    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)
    raw = b"".join(b"\x00" + bytes(v for px in row for v in px) for row in img)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


# --------------------------------------------------------------------------
# 校验与合并
# --------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], warnings
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 非对象"], warnings
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in res:
            issues.append("缺少必需字段 %s" % key)
    if res.get("status") == "complete":
        for p in res.get("primary_outputs", []):
            fp = os.path.join(output_dir, os.path.basename(p.get("path", "")))
            if not os.path.exists(fp):
                issues.append("主产物缺失: %s" % p.get("path"))
    for ef in res.get("export_files", []):
        if ef.get("status") == "ok":
            fp = os.path.join(output_dir, os.path.basename(ef.get("path", "")))
            if not os.path.exists(fp):
                issues.append("导出产物缺失: %s" % ef.get("path"))
    for ed in res.get("editable_source_files", []):
        fp = os.path.join(output_dir, os.path.basename(ed.get("path", "")))
        if os.path.exists(fp):
            try:
                ET.parse(fp)
            except Exception as e:
                issues.append("SVG 不可解析: %s (%s)" % (ed.get("path"), e))
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path)
    specs = load_figure_specs(spec_path) if spec_path and os.path.exists(spec_path) else []
    evidence = load_json(evidence_path) if evidence_path and os.path.exists(evidence_path) else []
    export_records = load_json(os.path.join(work, "export_records.json")).get("records", []) \
        if os.path.exists(os.path.join(work, "export_records.json")) else []

    if not specs:
        res["status"] = "failed"
        res.setdefault("errors", []).append("figure_spec 缺失或为空")
        append_log(res, "merge", "spec 缺失，置 status=failed")
        save_json(result_path, res)
        return res

    svg_names = []
    for i in range(len(specs)):
        svg_names.append("figure.svg" if i == 0 else "figure_%d.svg" % (i + 1))

    res["figures"] = [{"path": svg_names[i], "kind": "svg",
                       "plot_type": specs[i].get("plot_type"),
                       "title": specs[i].get("title", ""),
                       "subtitle": specs[i].get("subtitle", "")} for i in range(len(specs))]
    res["editable_source_files"] = [{"path": n, "kind": "svg", "layers": True,
                                     "editable_text": True,
                                     "note": "文本为原生 SVG 文本，改标签无需整图重画"}
                                    for n in svg_names]
    res["export_files"] = export_records
    res["provenance"] = [p for s in specs for p in s.get("provenance", [])]
    res["evidence_map"] = evidence
    seen = set(); srcs = []
    for s in specs:
        for sr in s.get("sources", []):
            if sr.get("ref") not in seen:
                seen.add(sr.get("ref")); srcs.append(sr)
    res["sources"] = srcs
    for s in specs:
        for u in s.get("uncertainty", []):
            if u not in res.get("uncertainty", []):
                res.setdefault("uncertainty", []).append(u)
    for s in specs:
        if s.get("notes") and "derived" in s.get("notes"):
            res.setdefault("degradations", []).append(
                {"item": "派生数据", "reason": "含派生的循环容量曲线（近似值）",
                 "impact": "非原始放电容量列", "mitigation": "核对原始步长数据"})

    res["primary_outputs"] = [{"path": n, "kind": "svg"} for n in svg_names]
    for r in export_records:
        if r.get("format") == "png" and r.get("status") == "ok":
            res["primary_outputs"].append({"path": r.get("path"), "kind": "png"})

    png_ok = any(r.get("format") == "png" and r.get("status") == "ok"
                 for r in export_records)
    pdf_failed = [r for r in export_records
                  if r.get("format") == "pdf" and r.get("status") != "ok"]
    res["status"] = "complete" if (svg_names and png_ok) else "partial"
    if pdf_failed:
        res.setdefault("degradations", []).append(
            {"item": "PDF 导出", "reason": "PDF 渲染器不可用（rsvg-convert/inkscape/cairosvg）",
             "impact": "已保留 SVG+PNG", "mitigation": "安装渲染器后重跑 export"})
    append_log(res, "merge", "合并 provenance/evidence/export，status=%s，图=%d 张"
               % (res["status"], len(svg_names)))
    save_json(result_path, res)
    return res
