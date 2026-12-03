# -*- coding: utf-8 -*-
"""core.py — 电池充放电与循环性能作图 Skill 的核心实现。

只依赖 Python 标准库。外部光栅化/矢量转换器一律经 subprocess 调用，缺失时
如实降级，绝不伪造 PNG/PDF。所有函数保持确定性：无随机、固定配色与固定
布局参数，重复运行结果一致。
"""
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
MAX_FILE_BYTES = 2 * 1024 * 1024          # 单文件大小上限，超限跳过并记录
STATUSES = ("complete", "partial", "failed", "insufficient_evidence",
            "input_error")
DEFAULT_WIDTH = 800
DEFAULT_HEIGHT = 520
DEFAULT_HEIGHT_DUAL = 620

PALETTE = [
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
    "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
]
LINESTYLES = {
    "solid": "",
    "dashed": "6,4",
    "dotted": "1.5,3",
    "dashdot": "8,3,2,3",
}

ROLE_PATTERNS = [
    ("cycle", re.compile(r"(?i)\b(cycle|cyc\s*\.?|cycle\s*number|圈数|循环次数|循环序号)\b")),
    ("voltage", re.compile(r"(?i)\b(voltage|potential|\be\s*\/?\s*v\b|电压|电位)\b")),
    ("capacity_charge", re.compile(r"(?i)\b(charge\s*capacity|充电容量|充电比容量)\b")),
    ("capacity_discharge", re.compile(r"(?i)\b(discharge\s*capacity|放电容量|放电比容量)\b")),
    ("efficiency", re.compile(r"(?i)\b(coulombic\s*efficiency|\bce\b|efficiency|库仑效率|库伦效率|效率)\b")),
    ("retention", re.compile(r"(?i)\b(retention|容量保持率|保持率)\b")),
    ("current", re.compile(r"(?i)\b(current|current\s*density|c\s*-?\s*rate|电流|倍率)\b")),
    ("time", re.compile(r"(?i)\b(time|\bt\b\s*\(|时间)\b")),
    ("half_cycle", re.compile(r"(?i)\b(charge|discharge|chg|dchg|充电|放电|过程|状态|half\s*cycle)\b")),
    ("capacity", re.compile(r"(?i)\b(capacity|specific\s*capacity|capacitance|容量|比容量)\b")),
]


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_safe(o):
    if isinstance(o, float):
        if not math.isfinite(o):
            return None
        return o
    if isinstance(o, dict):
        return {k: _json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_safe(v) for v in o]
    return o


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(_json_safe(obj), f, ensure_ascii=False, indent=2)
    return path


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None


def read_text(path, limit=None):
    """utf-8-sig 优先，坏编码降级 latin-1；超限截断并返回截断标记。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return "", 0, True
    if size > MAX_FILE_BYTES:
        return "", size, True
    raw = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                raw = f.read()
            break
        except (UnicodeDecodeError, OSError):
            continue
    if raw is None:
        return "", size, True
    if limit is not None and len(raw) > limit:
        return raw[:limit], size, True
    return raw, size, False


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
DATA_EXTS = {".csv", ".tsv", ".txt", ".dat", ".json", ".xlsx", ".xls", ".prn"}
TEXT_EXTS = {".md", ".txt", ".pdf"}


def list_files(root, depth=3):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        if rel != "." and rel.count(os.sep) >= depth:
            dirnames[:] = []
            continue
        for fn in filenames:
            out.append(os.path.join(dirpath, fn))
    return out


def discover_inputs(input_dir):
    """返回 (case_path, task_path, materials, warnings)。不假设固定文件名。"""
    files = list_files(input_dir)
    case_path, task_path = None, None
    for f in files:
        base = os.path.basename(f).lower()
        if base == "case.json" and case_path is None:
            case_path = f
        elif base == "task.md" and task_path is None:
            task_path = f
    warnings = []
    materials = []
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        if f == case_path or f == task_path:
            continue
        if ext in DATA_EXTS or ext in TEXT_EXTS:
            materials.append(f)
        else:
            warnings.append("跳过不支持的文件: %s" % os.path.basename(f))
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    """读取 case.json，抽取 case_id、output_contract、任务文本与材料线索。"""
    summary = {
        "case_id": "unknown", "case_path": None, "contract": None,
        "task_text": "", "case_keys": [],
    }
    if not case_path or not os.path.exists(case_path):
        return summary
    summary["case_path"] = case_path
    data = load_json(case_path)
    if not isinstance(data, dict):
        data = {}
    summary["case_keys"] = sorted(data.keys())
    for key in ("case_id", "id", "challenge_id"):
        if isinstance(data.get(key), str) and data[key].strip():
            summary["case_id"] = data[key].strip()
            break
    # 递归查找 output_contract / contract
    contract = None
    stack = [data]
    while stack and contract is None:
        cur = stack.pop()
        if isinstance(cur, dict):
            if isinstance(cur.get("output_contract"), dict):
                contract = cur["output_contract"]
                break
            for k, v in cur.items():
                if k.lower().endswith("contract") and isinstance(v, dict):
                    contract = v
                    break
            stack.extend(v for v in cur.values() if isinstance(v, (dict, list)))
        elif isinstance(cur, list):
            stack.extend(v for v in cur if isinstance(v, (dict, list)))
    summary["contract"] = contract
    for key in ("task", "content", "task_text", "instructions", "description"):
        if isinstance(data.get(key), str) and data[key].strip():
            summary["task_text"] += data[key].strip() + "\n"
    return summary


def scan_task(task_path):
    text = ""
    if task_path and os.path.exists(task_path):
        text, _, _ = read_text(task_path, limit=200000)
    return text


# ---------------------------------------------------------------------------
# 表格数据解析
# ---------------------------------------------------------------------------
def sniff_delimiter(line):
    if "\t" in line:
        return "\t"
    if ";" in line and line.count(";") >= line.count(","):
        return ";"
    if "," in line:
        return ","
    return None


def parse_table(text, source_name):
    """把文本解析成 {header, columns, rows, delimiter, head_lines}。"""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    delim = None
    for ln in lines[:20]:
        delim = sniff_delimiter(ln)
        if delim:
            break
    use_csv = delim is not None
    # 寻找表头：第一行含足够非数字单元的行
    header_idx = -1
    for i, ln in enumerate(lines[:30]):
        parts = _split_line(ln, delim) if use_csv else ln.split()
        if not parts:
            continue
        nonnum = sum(1 for p in parts if not _is_number(p))
        if nonnum >= max(1, len(parts) // 2) or nonnum == len(parts):
            header_idx = i
            break
    if header_idx < 0:
        header_idx = 0
    header = _split_line(lines[header_idx], delim) if use_csv else lines[header_idx].split()
    if not header:
        return None
    columns = [_clean_cell(h) for h in header]
    rows = []
    for ln in lines[header_idx + 1:]:
        parts = _split_line(ln, delim) if use_csv else ln.split()
        if not parts:
            continue
        row = []
        ok = False
        for p in parts:
            v = _clean_cell(p)
            num = _to_float(v)
            row.append(num if num is not None else v)
            if num is not None:
                ok = True
        if ok:
            while len(row) < len(columns):
                row.append(None)
            rows.append(row[:len(columns)])
    head_lines = lines[: max(header_idx + 1, 5)]
    return {
        "header": columns, "rows": rows, "delimiter": delim,
        "head_lines": head_lines, "source": source_name,
    }


def _split_line(line, delim):
    if delim is None:
        return line.split()
    reader = csv.reader(io.StringIO(line), delimiter=delim)
    for row in reader:
        return [c for c in row]
    return []


def _clean_cell(s):
    s = s.strip().strip('"').strip("'")
    s = re.sub(r"[\u00a0\u3000]", " ", s)
    return s.strip()


def _is_number(s):
    return _to_float(s) is not None


def _to_float(s):
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not s:
        return None
    s = re.sub(r"[,\s]", "", s)
    # 单位前缀如 3.2V、10mA/g 提取纯数值
    m = re.match(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def detect_role(colname):
    """返回列角色（一个或多个，取第一个命中），无法判定返回 None。"""
    if not isinstance(colname, str):
        return None
    c = colname.strip().lower()
    for role, pat in ROLE_PATTERNS:
        if pat.search(c):
            return role
    return None


def load_data_files(materials):
    """解析每个数据文件，返回 {path: table} 与错误记录。"""
    tables, errors = {}, []
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        if ext in (".xlsx", ".xls"):
            errors.append({"path": m, "reason": "Excel 需外部转换，本次仅记文本层"})
            continue
        text, size, truncated = read_text(m)
        if truncated and not text:
            errors.append({"path": m, "reason": "文件过大(>%d B)或不可读" % MAX_FILE_BYTES})
            continue
        if ext == ".json":
            obj = load_json(m)
            if isinstance(obj, dict) and isinstance(obj.get("rows"), list) and \
               isinstance(obj.get("header"), list):
                table = {"header": obj["header"], "rows": obj["rows"],
                         "delimiter": None, "head_lines": [],
                         "source": os.path.basename(m)}
                tables[m] = table
                continue
        table = parse_table(text, os.path.basename(m))
        if table is None or not table.get("rows"):
            errors.append({"path": m, "reason": "未识别出表格数据"})
            continue
        tables[m] = table
    return tables, errors


# ---------------------------------------------------------------------------
# 图形规格（figure_spec.json）
# ---------------------------------------------------------------------------
def _column_index(table, role_hint=None, preferred=None):
    header = table["header"]
    idx = {}
    for i, h in enumerate(header):
        r = detect_role(h)
        idx.setdefault(r, i)
    if preferred and preferred in idx:
        return idx[preferred]
    if role_hint and role_hint in idx:
        return idx[role_hint]
    # 回退：第一列数字列做 x，第二列做 y
    numeric = []
    if table["rows"]:
        for i in range(len(header)):
            if all(isinstance(r[i], (int, float)) if i < len(r) else False
                   for r in table["rows"][:20]):
                numeric.append(i)
    return numeric


def _numeric_col(table, idx):
    out = []
    for r in table["rows"]:
        if idx < len(r) and isinstance(r[idx], (int, float)):
            out.append(r[idx])
    return out


def _unique_values(table, idx):
    seen, out = set(), []
    for r in table["rows"]:
        if idx < len(r):
            v = r[idx]
            key = repr(v)
            if key not in seen:
                seen.add(key)
                out.append(v)
    return out


def _filter_rows(table, col_idx, value):
    rows = []
    for r in table["rows"]:
        if col_idx < len(r):
            v = r[col_idx]
            try:
                same = (float(v) == float(value))
            except (TypeError, ValueError):
                same = (str(v) == str(value))
            if same:
                rows.append(r)
    return rows


def _col_values(rows, idx):
    out = []
    for r in rows:
        if idx < len(r) and isinstance(r[idx], (int, float)):
            out.append(r[idx])
    return out


def _build_xy(xs, ys):
    pts = []
    for x, y in zip(xs, ys):
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            if math.isfinite(x) and math.isfinite(y):
                pts.append([x, y])
    return pts


def _series_kind(table, header, role):
    for i, h in enumerate(header):
        r = detect_role(h)
        if r == role:
            return i
    return None


def _infer_figure(table, source_ref):
    """根据表列角色判定图型：charge_discharge / cycle_performance / xy。"""
    header = table["header"]
    roles = [detect_role(h) for h in header]
    has_voltage = "voltage" in roles
    has_capacity = any(r in ("capacity", "capacity_charge", "capacity_discharge") for r in roles)
    has_cycle = "cycle" in roles
    has_eff = "efficiency" in roles
    if has_voltage and has_capacity:
        return "charge_discharge"
    if has_cycle and (has_capacity or has_eff):
        return "cycle_performance"
    return "xy"


def build_specs(case_summary, tables, task_text):
    """为每个数据表生成一个 figure_spec，返回 (specs, warnings, evidence)。"""
    specs, warnings, evidence = [], [], []
    ev_counter = [0]
    for path, table in tables.items():
        source_ref = table["source"] or os.path.basename(path)
        kind = _infer_figure(table, source_ref)
        spec = _build_one_spec(kind, table, source_ref, ev_counter, evidence)
        if spec is None:
            warnings.append("%s: 无法构建图型" % source_ref)
            continue
        spec["_source_path"] = path
        specs.append(spec)
    if not specs:
        # 无数据时也产出一个空白占位 spec，确保 pipeline 可走通并如实标 partial
        specs.append({
            "figure_id": "fig1", "kind": "placeholder", "title": "",
            "size": {"width_px": DEFAULT_WIDTH, "height_px": DEFAULT_HEIGHT},
            "x_axis": {"label": "x", "min": None, "max": None},
            "y_axes": [{"side": "left", "label": "y", "min": None, "max": None}],
            "series": [], "legend": {"loc": "best"},
            "annotations": [], "notes": ["未识别到可绘图数据"],
        })
    return specs, warnings, evidence


def _evidence(ev_counter, evidence, source_ref, claim, locator, quote, basis="text",
              maps_to=None, status="confirmed"):
    ev_counter[0] += 1
    ev = {
        "id": "ev_%03d" % ev_counter[0], "claim_kind": "data_mapping",
        "claim": claim, "source_ref": source_ref, "locator": locator,
        "quote": quote, "status": status, "basis": basis,
        "maps_to": maps_to or [], "notes": "",
    }
    evidence.append(ev)
    return ev["id"]


def _build_one_spec(kind, table, source_ref, ev_counter, evidence):
    header = table["header"]
    quote = "\n".join(table["head_lines"][:4])[:800]
    loc = "%s | header: %s" % (source_ref, ",".join(header)[:200])

    if kind == "charge_discharge":
        vi = _series_kind(table, header, "voltage")
        ci = _series_kind(table, header, "capacity") or \
            _series_kind(table, header, "capacity_discharge") or \
            _series_kind(table, header, "capacity_charge")
        if ci is None:
            ci = _series_kind(table, header, "time")
        cyc_i = _series_kind(table, header, "cycle")
        if vi is None or ci is None:
            return None
        ev_id = _evidence(ev_counter, evidence, source_ref,
                          "充放电曲线：%s 对 %s" % (header[vi], header[ci]),
                          loc, quote, maps_to=["%s:series" % source_ref])
        series = []
        if cyc_i is not None:
            cycles = [v for v in _unique_values(table, cyc_i) if isinstance(v, (int, float))]
            cycles = cycles[:6] if len(cycles) > 6 else cycles
            for n, cyc in enumerate(cycles):
                rows = _filter_rows(table, cyc_i, cyc)
                xs = _col_values(rows, ci)
                ys = _col_values(rows, vi)
                pts = _build_xy(xs, ys)
                if not pts:
                    continue
                series.append({
                    "name": "cycle %s" % _fmt_cycle(cyc), "role": "gcd",
                    "x": pts, "y_side": "left",
                    "color": PALETTE[n % len(PALETTE)],
                    "linestyle": "solid", "linewidth": 1.6, "marker": "",
                    "evidence_id": ev_id, "source_ref": source_ref,
                })
        else:
            xs = _numeric_col(table, ci)
            ys = _numeric_col(table, vi)
            pts = _build_xy(xs, ys)
            series.append({
                "name": "GCD", "role": "gcd", "x": pts, "y_side": "left",
                "color": PALETTE[0], "linestyle": "solid",
                "linewidth": 1.6, "marker": "", "evidence_id": ev_id,
                "source_ref": source_ref,
            })
        if not series:
            return None
        return {
            "figure_id": "fig1", "kind": "charge_discharge", "title": "",
            "size": {"width_px": DEFAULT_WIDTH, "height_px": DEFAULT_HEIGHT},
            "x_axis": {"label": _axis_label(header[ci]), "min": None, "max": None},
            "y_axes": [{"side": "left", "label": _axis_label(header[vi]),
                        "min": None, "max": None}],
            "series": series, "legend": {"loc": "best", "title": "Cycle"},
            "annotations": [], "source_ref": source_ref, "revision": 1,
        }

    if kind == "cycle_performance":
        cyc_i = _series_kind(table, header, "cycle")
        dc_i = _series_kind(table, header, "capacity_discharge")
        cc_i = _series_kind(table, header, "capacity_charge")
        anyc_i = _series_kind(table, header, "capacity")
        eff_i = _series_kind(table, header, "efficiency")
        if cyc_i is None:
            return None
        series = []
        ev_id = _evidence(ev_counter, evidence, source_ref,
                          "循环性能：容量/效率对循环圈数",
                          loc, quote, maps_to=["%s:series" % source_ref])
        cyc = _numeric_col(table, cyc_i)
        pal = 0
        for idx, role, name, side in (
                (dc_i, "discharge", "Discharge capacity", "left"),
                (cc_i, "charge", "Charge capacity", "left"),
                (anyc_i if dc_i is None and cc_i is None else None,
                 "capacity", "Capacity", "left")):
            if idx is None:
                continue
            vals = _numeric_col(table, idx)
            pts = _build_xy(cyc, vals)
            if not pts:
                continue
            series.append({
                "name": name, "role": role, "x": pts, "y_side": "left",
                "color": PALETTE[pal % len(PALETTE)],
                "linestyle": "solid", "linewidth": 1.6, "marker": "o",
                "evidence_id": ev_id, "source_ref": source_ref,
            })
            pal += 1
        if eff_i is not None:
            vals = _numeric_col(table, eff_i)
            pts = _build_xy(cyc, vals)
            if pts:
                series.append({
                    "name": "Coulombic efficiency", "role": "efficiency",
                    "x": pts, "y_side": "right",
                    "color": PALETTE[pal % len(PALETTE)],
                    "linestyle": "dashdot", "linewidth": 1.6, "marker": "s",
                    "evidence_id": ev_id, "source_ref": source_ref,
                })
        if not series:
            return None
        left_series = [s for s in series if s["y_side"] == "left"]
        right_series = [s for s in series if s["y_side"] == "right"]
        left_label_idx = dc_i if dc_i is not None else (cc_i if cc_i is not None else anyc_i)
        y_axes = [{"side": "left",
                   "label": _axis_label(header[left_label_idx] if left_label_idx is not None else "Capacity"),
                   "min": None, "max": None}]
        if right_series:
            y_axes.append({"side": "right", "label": "Coulombic efficiency (%)",
                           "min": 0.0, "max": 100.0})
        return {
            "figure_id": "fig1", "kind": "cycle_performance", "title": "",
            "size": {"width_px": DEFAULT_WIDTH,
                     "height_px": DEFAULT_HEIGHT_DUAL if right_series else DEFAULT_HEIGHT},
            "x_axis": {"label": _axis_label(header[cyc_i]), "min": None, "max": None},
            "y_axes": y_axes,
            "series": series, "legend": {"loc": "best"},
            "annotations": [], "source_ref": source_ref, "revision": 1,
        }

    # 通用 xy：首两列
    idxs = _column_index(table)
    if not idxs or len(idxs) < 2:
        return None
    xi, yi = idxs[0], idxs[1]
    ev_id = _evidence(ev_counter, evidence, source_ref,
                      "通用散点/线图：%s 对 %s" % (header[yi], header[xi]),
                      loc, quote, maps_to=["%s:series" % source_ref])
    pts = _build_xy(_numeric_col(table, xi), _numeric_col(table, yi))
    return {
        "figure_id": "fig1", "kind": "xy", "title": "",
        "size": {"width_px": DEFAULT_WIDTH, "height_px": DEFAULT_HEIGHT},
        "x_axis": {"label": _axis_label(header[xi]), "min": None, "max": None},
        "y_axes": [{"side": "left", "label": _axis_label(header[yi]),
                    "min": None, "max": None}],
        "series": [{
            "name": header[yi], "role": "data", "x": pts, "y_side": "left",
            "color": PALETTE[0], "linestyle": "solid", "linewidth": 1.6,
            "marker": "o", "evidence_id": ev_id, "source_ref": source_ref,
        }],
        "legend": {"loc": "best"}, "annotations": [],
        "source_ref": source_ref, "revision": 1,
    }


def _fmt_cycle(v):
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return ("%g" % v)


def _axis_label(colname):
    if not isinstance(colname, str):
        return "value"
    c = colname.strip()
    # 若表头自带单位括号，保留；否则原样
    return c if c else "value"


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def nice_ticks(vmin, vmax, n=6):
    if not math.isfinite(vmin) or not math.isfinite(vmax):
        return [0.0]
    if vmin == vmax:
        if vmin == 0:
            return [0.0]
        vmax = vmin * 1.1 if vmin > 0 else vmin * 0.9
    if vmin > vmax:
        vmin, vmax = vmax, vmin
    span = vmax - vmin
    step0 = span / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(abs(step0) + 1e-300))
    step = mag
    for m in (1.0, 2.0, 5.0, 10.0):
        step = m * mag
        if span / step <= n + 0.5:
            break
    start = math.ceil(vmin / step - 1e-9) * step
    ticks = []
    v = start
    while v <= vmax + step * 1e-6:
        ticks.append(v)
        v += step
        if len(ticks) > 12:
            break
    return ticks


def _fmt_tick(x, step):
    if step == 0:
        return "%g" % x
    if abs(x) < step * 1e-6:
        x = 0.0
    dec = max(0, -int(math.floor(math.log10(abs(step) + 1e-300))))
    if dec > 6:
        return ("%.3g" % x)
    return ("%." + str(min(dec, 6)) + "f") % x


def _data_range(series_list, coord):
    vals = []
    for s in series_list:
        for p in (s.get("x") or []):
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                vals.append(p[0] if coord == "x" else p[1])
    if not vals:
        return 0.0, 1.0
    return min(vals), max(vals)


def _fmt_axis_minmax(lo, hi):
    """把范围略微外扩到 nice 刻度上。"""
    if lo == hi:
        lo, hi = lo - 0.5, hi + 0.5
    ticks = nice_ticks(lo, hi, 6)
    if len(ticks) >= 2:
        step = ticks[1] - ticks[0]
        lo = math.floor(lo / step + 1e-9) * step
        hi = math.ceil(hi / step - 1e-9) * step
    else:
        lo = math.floor(lo)
        hi = math.ceil(hi)
    return lo, hi


def render_svg(spec, out_path):
    kind = spec.get("kind", "xy")
    if kind in ("charge_discharge", "xy", "cycle_performance"):
        svg = _render_xy(spec)
    else:
        svg = _render_placeholder(spec)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)
    return out_path


def _render_xy(spec):
    W = int(spec.get("size", {}).get("width_px", DEFAULT_WIDTH))
    H = int(spec.get("size", {}).get("height_px", DEFAULT_HEIGHT))
    series = spec.get("series", [])
    left_series = [s for s in series if s.get("y_side", "left") != "right"]
    right_series = [s for s in series if s.get("y_side", "left") == "right"]
    dual = bool(right_series)

    # 边距（考虑刻度标签长度）
    ml = 72
    mr = 72 if dual else 34
    mt = 46
    mb = 58
    pw = W - ml - mr
    ph = H - mt - mb

    def axis_range(axis, series_list, coord, fallback):
        if isinstance(axis, dict) and axis.get("min") is not None and \
                axis.get("max") is not None:
            lo, hi = float(axis["min"]), float(axis["max"])
            if lo < hi:
                return lo, hi
        if series_list:
            return _fmt_axis_minmax(*_data_range(series_list, coord))
        return fallback

    xmin, xmax = axis_range(spec.get("x_axis"), series, "x", (0.0, 1.0))
    y_axes = spec.get("y_axes") or []
    y1min, y1max = axis_range(y_axes[0] if y_axes else {}, left_series, "y",
                              (0.0, 1.0))
    y2min, y2max = (0.0, 100.0)
    if right_series:
        y2min, y2max = axis_range(y_axes[1] if len(y_axes) > 1 else {},
                                  right_series, "y", (0.0, 100.0))

    def X(v):
        return ml + pw * (v - xmin) / (xmax - xmin)

    def Y1(v):
        return mt + ph * (1.0 - (v - y1min) / (y1max - y1min))

    def Y2(v):
        return mt + ph * (1.0 - (v - y2min) / (y2max - y2min))

    xticks = nice_ticks(xmin, xmax, 6)
    y1ticks = nice_ticks(y1min, y1max, 6)
    y2ticks = nice_ticks(y2min, y2max, 6) if dual else []
    xstep = xticks[1] - xticks[0] if len(xticks) >= 2 else 1
    y1step = y1ticks[1] - y1ticks[0] if len(y1ticks) >= 2 else 1
    y2step = y2ticks[1] - y2ticks[0] if len(y2ticks) >= 2 else 1

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="Arial, Helvetica, sans-serif">'
                 % (W, H, W, H))
    parts.append('<desc>%s</desc>' % _esc(spec.get("kind", "figure")))

    # 背景与边框
    parts.append('<g class="frame">')
    parts.append('<rect x="%s" y="%s" width="%s" height="%s" fill="white" '
                 'stroke="black" stroke-width="1.2"/>' % (ml, mt, pw, ph))
    parts.append('</g>')

    # 网格
    parts.append('<g class="grid" stroke="#d9d9d9" stroke-width="0.6">')
    for t in xticks[1:-1]:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                     % (X(t), mt, X(t), mt + ph))
    for t in y1ticks[1:-1]:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                     % (ml, Y1(t), ml + pw, Y1(t)))
    parts.append('</g>')

    # 曲线
    parts.append('<g class="series">')
    for s in series:
        pts = s.get("x", []) or []
        if not pts:
            continue
        color = s.get("color", "#1f77b4")
        lw = s.get("linewidth", 1.6)
        ls = LINESTYLES.get(s.get("linestyle", "solid"), "")
        dash = (' stroke-dasharray="%s"' % ls) if ls else ""
        yside = s.get("y_side", "left")
        coords = []
        for p in pts:
            x = p[0] if isinstance(p, (list, tuple)) else None
            y = p[1] if isinstance(p, (list, tuple)) else None
            if x is None or y is None:
                continue
            yy = Y1(y) if yside != "right" else Y2(y)
            coords.append("%.2f,%.2f" % (X(x), yy))
        if len(coords) >= 2:
            parts.append('<polyline class="series" data-source-ref="%s" '
                         'data-evidence-id="%s" data-role="%s" points="%s" '
                         'fill="none" stroke="%s" stroke-width="%.2f"%s/>'
                         % (_esc(s.get("source_ref", "")),
                            _esc(s.get("evidence_id", "")),
                            _esc(s.get("role", "data")),
                            " ".join(coords), color, lw, dash))
        marker = s.get("marker")
        if marker:
            parts.append('<g fill="%s">' % color)
            for p in pts[:: max(1, len(pts) // 40)]:
                if not isinstance(p, (list, tuple)):
                    continue
                yy = Y1(p[1]) if yside != "right" else Y2(p[1])
                parts.append('<circle cx="%.2f" cy="%.2f" r="2.4"/>'
                             % (X(p[0]), yy))
            parts.append('</g>')
    parts.append('</g>')

    # 轴与刻度
    parts.append('<g class="axes" stroke="black" stroke-width="1.0">')
    parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                 % (ml, mt + ph, ml + pw, mt + ph))
    parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                 % (ml, mt, ml, mt + ph))
    if dual:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                     % (ml + pw, mt, ml + pw, mt + ph))
    for t in xticks:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                     % (X(t), mt + ph, X(t), mt + ph + 5))
    for t in y1ticks:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                     % (ml - 5, Y1(t), ml, Y1(t)))
    for t in y2ticks:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                     % (ml + pw, Y2(t), ml + pw + 5, Y2(t)))
    parts.append('</g>')

    # 刻度标签
    parts.append('<g class="tick-labels" font-size="11" fill="black">')
    for t in xticks:
        parts.append('<text x="%.2f" y="%.2f" text-anchor="middle">%s</text>'
                     % (X(t), mt + ph + 18, _fmt_tick(t, xstep)))
    for t in y1ticks:
        parts.append('<text x="%.2f" y="%.2f" text-anchor="end" dy="4">%s</text>'
                     % (ml - 8, Y1(t), _fmt_tick(t, y1step)))
    for t in y2ticks:
        parts.append('<text x="%.2f" y="%.2f" text-anchor="start" dy="4">%s</text>'
                     % (ml + pw + 8, Y2(t), _fmt_tick(t, y2step)))
    parts.append('</g>')

    # 轴标题
    xlabel = spec.get("x_axis", {}).get("label", "x")
    y1label = (spec.get("y_axes") or [{}])[0].get("label", "y")
    y2label = "value"
    if dual and len(spec.get("y_axes", [])) > 1:
        y2label = spec["y_axes"][1].get("label", "value")
    parts.append('<g class="axis-labels" font-size="13" fill="black">')
    parts.append('<text x="%.2f" y="%.2f" text-anchor="middle">%s</text>'
                 % (ml + pw / 2, H - 14, _esc(xlabel)))
    parts.append('<text x="14" y="%.2f" text-anchor="middle" '
                 'transform="rotate(-90 14 %.2f)">%s</text>'
                 % (mt + ph / 2, mt + ph / 2, _esc(y1label)))
    if dual:
        parts.append('<text x="%d" y="%.2f" text-anchor="middle" '
                     'transform="rotate(90 %d %.2f)">%s</text>'
                     % (W - 14, mt + ph / 2, W - 14, mt + ph / 2, _esc(y2label)))
    parts.append('</g>')

    # 标题
    if spec.get("title"):
        parts.append('<text x="%.2f" y="20" text-anchor="middle" '
                     'font-size="15" font-weight="bold">%s</text>'
                     % (W / 2, _esc(spec["title"])))

    # 图例
    leg = spec.get("legend", {}).get("loc", "best")
    if series:
        parts.append(_legend_svg(series, ml, mt, pw, ph, leg))
    parts.append('</svg>')
    return "\n".join(parts)


def _legend_svg(series, ml, mt, pw, ph, loc):
    entries = []
    for s in series:
        if s.get("name") and s.get("x"):
            entries.append(s)
    if not entries:
        return '<g class="legend"/>'
    w = 0
    label_fs = 11
    for s in entries:
        w = max(w, len(str(s.get("name", ""))) * label_fs * 0.62 + 28)
    h = 16 * len(entries) + 10
    if loc == "best":
        # 图内右上，避开曲线主体左上角
        lx = ml + pw - w - 12
        ly = mt + 12
    else:
        lx, ly = ml + 12, mt + 12
    parts = ['<g class="legend">']
    parts.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
                 'fill="white" fill-opacity="0.85" stroke="#888888" '
                 'stroke-width="0.8"/>' % (lx, ly, w, h))
    yy = ly + 14
    for s in entries:
        color = s.get("color", "#1f77b4")
        ls = LINESTYLES.get(s.get("linestyle", "solid"), "")
        dash = (' stroke-dasharray="%s"' % ls) if ls else ""
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                     'stroke="%s" stroke-width="1.6"%s/>'
                     % (lx + 6, yy, lx + 24, yy, color, dash))
        parts.append('<text x="%.2f" y="%.2f" dy="4" font-size="%d">%s</text>'
                     % (lx + 30, yy, label_fs, _esc(s.get("name", ""))))
        yy += 16
    parts.append('</g>')
    return "\n".join(parts)


def _render_placeholder(spec):
    W = int(spec.get("size", {}).get("width_px", DEFAULT_WIDTH))
    H = int(spec.get("size", {}).get("height_px", DEFAULT_HEIGHT))
    note = " / ".join(spec.get("notes", ["未识别到可绘图数据"]))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d">\n'
            '<rect width="100%%" height="100%%" fill="white"/>\n'
            '<text x="%d" y="%d" text-anchor="middle" font-size="14" '
            'fill="#555555">%s</text>\n</svg>\n'
            % (W, H, W // 2, H // 2, _esc(note)))


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        series = text = 0
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if el.get("class") == "series":
                series += 1
            if tag == "text":
                text += 1
        return {"ok": True, "series_elements": series,
                "text_elements": text}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# 导出 PNG / PDF
# ---------------------------------------------------------------------------
def find_converters():
    cands = []
    for tool in ("rsvg-convert", "inkscape", "magick", "convert", "resvg"):
        p = shutil.which(tool)
        if p:
            cands.append(tool)
    return cands


def export_svg(svg_path, out_dir, work_dir):
    """SVG → PNG/PDF。按可用工具降级，失败如实记录。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    records = []
    tools = find_converters()

    png_path = os.path.join(out_dir, base + ".png")
    png_rec = {"path": os.path.basename(png_path), "format": "png",
               "target": png_path, "font_check": "rasterized", "ok": False}
    if "rsvg-convert" in tools:
        rc = subprocess.run(
            ["rsvg-convert", "-w", "1600", "--dpi-x", "300", "--dpi-y", "300",
             "-o", png_path, svg_path],
            capture_output=True, text=True)
        if rc.returncode == 0 and os.path.exists(png_path):
            png_rec.update(_measure(png_path))
            png_rec.update({"tool": "rsvg-convert", "ok": True})
    if not png_rec["ok"] and ("inkscape" in tools or "magick" in tools or
                              "convert" in tools):
        tool = "inkscape" if "inkscape" in tools else \
               ("magick" if "magick" in tools else "convert")
        args = ([tool, svg_path, "-o", png_path, "-w", "1600"] if tool == "inkscape"
                else [tool, svg_path, "-density", "300", png_path])
        rc = subprocess.run(args, capture_output=True, text=True)
        if rc.returncode == 0 and os.path.exists(png_path):
            png_rec.update(_measure(png_path))
            png_rec.update({"tool": tool, "ok": True})
    if png_rec.get("ok"):
        records.append(png_rec)
    else:
        png_rec["reason"] = "无可用 SVG→PNG 转换器（rsvg-convert/inkscape/ImageMagick）"
        records.append(png_rec)

    pdf_path = os.path.join(out_dir, base + ".pdf")
    pdf_rec = {"path": os.path.basename(pdf_path), "format": "pdf",
               "target": pdf_path, "font_check": "vector", "ok": False}
    if "rsvg-convert" in tools:
        rc = subprocess.run(["rsvg-convert", "-f", "pdf", "-o", pdf_path,
                             svg_path], capture_output=True, text=True)
        if rc.returncode == 0 and os.path.exists(pdf_path):
            pdf_rec.update({"tool": "rsvg-convert", "ok": True})
    if not pdf_rec.get("ok") and "inkscape" in tools:
        rc = subprocess.run(["inkscape", svg_path, "--export-type=pdf",
                             "--export-filename", pdf_path],
                            capture_output=True, text=True)
        if rc.returncode == 0 and os.path.exists(pdf_path):
            pdf_rec.update({"tool": "inkscape", "ok": True})
    if not pdf_rec.get("ok"):
        pdf_rec["reason"] = "无可用 SVG→PDF 转换器"
    records.append(pdf_rec)
    return records


def _measure(png_path):
    """用 PNG 头解析宽高（标准库无 PIL 时的手工实现）。"""
    try:
        with open(png_path, "rb") as f:
            head = f.read(33)
        if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
            import struct
            w, h = struct.unpack(">II", head[16:24])
            return {"width_px": w, "height_px": h, "dpi": 300,
                    "color_space": "RGB"}
    except Exception:
        pass
    return {"width_px": None, "height_px": None, "dpi": 300,
            "color_space": "RGB"}


# ---------------------------------------------------------------------------
# result.json 契约
# ---------------------------------------------------------------------------
def make_skeleton(summary, ts):
    return {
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
            "time": ts, "action": "scaffold",
            "detail": "写入 partial 结果骨架；尚未读取材料与绘图",
        }],
        "runtime": {"started_at": ts, "case_keys": summary.get("case_keys", [])},
    }


def contract_field_names(contract):
    """从 output_contract 提取必需字段名（list 或 dict 键），保守返回集合。"""
    names = set()
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k in ("required", "required_fields", "fields", "result_fields",
                     "required_keys") and isinstance(v, list):
                for item in v:
                    if isinstance(item, str):
                        names.add(item)
                    elif isinstance(item, dict) and item.get("name"):
                        names.add(item["name"])
            else:
                names.add(k)
    return names


def merge_contract(contract, result):
    """把 output_contract 要求的所有顶层键回填进 result.json，缺值不删键。"""
    if not isinstance(contract, dict):
        return result
    for name in contract_field_names(contract):
        if name not in result:
            result[name] = None
        elif result[name] is None and isinstance(contract.get(name), (dict, list)):
            result[name] = _json_safe(contract[name]) if isinstance(contract[name], list) else None
    return result


def _rebuild_inventory(out_dir, work_dir):
    """从磁盘实际产物重建 editable/primary/export 清单，不信任内存中间态。"""
    editable, primary, exports = [], [], []
    svg_files, png_files, pdf_files = [], [], []
    if os.path.isdir(out_dir):
        for f in sorted(os.listdir(out_dir)):
            low = f.lower()
            if low.endswith(".svg"):
                svg_files.append(f)
            elif low.endswith(".png"):
                png_files.append(f)
            elif low.endswith(".pdf"):
                pdf_files.append(f)
    for s in svg_files:
        editable.append({"path": s, "kind": "svg", "layers": True,
                         "editable_text": True, "font_check": "vector-text",
                         "note": "分层可编辑矢量源文件"})
        primary.append({"path": s, "kind": "svg"})
    for p in png_files:
        rec = _measure(os.path.join(out_dir, p))
        rec.update({"path": p, "format": "png", "ok": True,
                    "font_check": "rasterized"})
        exports.append(rec)
        primary.append({"path": p, "kind": "png"})
    for p in pdf_files:
        exports.append({"path": p, "format": "pdf", "ok": True,
                        "font_check": "vector"})
        primary.append({"path": p, "kind": "pdf"})
    # 无产物的失败导出记录从 export_records.json 补，保证 degradation 可追溯
    er = load_json(os.path.join(work_dir, "export_records.json"))
    if isinstance(er, dict):
        for rec in er.get("records", []):
            if rec.get("ok") is False:
                exports.append(rec)
    return editable, primary, exports


def merge_result(result_path, evidence_path, spec_path, work_dir, case_path,
                 contract, ts):
    res = load_json(result_path) or make_skeleton({"case_id": "unknown"}, ts)
    out_dir = os.path.dirname(os.path.abspath(result_path))
    evidence = load_json(evidence_path) or []
    res["evidence_map"] = evidence
    # provenance 与 evidence 一一对应
    prov = []
    for ev in evidence:
        prov.append({
            "element": ev.get("id", ""), "kind": "data_mapping",
            "evidence_id": ev.get("id", ""),
            "source_ref": ev.get("source_ref", ""),
            "mapping": ev.get("claim", ""), "version": "v1",
            "confirmed": ev.get("status") == "confirmed",
        })
    res["provenance"] = prov
    merge_contract(contract, res)
    # 从磁盘重建交付物清单（对分阶段 scaffold→…→merge 与 run 两条路径一致）
    res["editable_source_files"], res["primary_outputs"], res["export_files"] = \
        _rebuild_inventory(out_dir, work_dir)
    for rec in res["export_files"]:
        if rec.get("ok") is False and not any(
                d.get("item") == rec.get("path") for d in res["degradations"]):
            res["degradations"].append({"item": rec.get("path"),
                                        "reason": rec.get("reason", "导出失败")})
    if res["editable_source_files"] and \
            not os.path.exists(os.path.join(work_dir, "export_records.json")) and \
            not any(r.get("ok") for r in res["export_files"]):
        res["degradations"].append({"item": "export",
                                    "reason": "未发现导出记录，PNG/PDF 未确认生成"})
    res["change_log"] = (res.get("change_log") or [])
    res["change_log"].append({
        "time": ts, "action": "merge",
        "detail": "合并 evidence_map(%d)/provenance(%d)，回填契约字段，重建产物清单"
                  % (len(evidence), len(prov)),
    })
    # 状态判定：证据 + 可编辑源文件齐全为 complete；导出失败则如实 partial；
    # 无证据也无源文件则 failed；保留更早的 insufficient_evidence/input_error。
    if res.get("status") not in ("failed", "insufficient_evidence", "input_error"):
        exports = res.get("export_files", [])
        editable = res.get("editable_source_files", [])
        has_conflict = any(e.get("status") in ("conflict",) for e in evidence)
        has_ok_export = any(r.get("ok") for r in exports)
        if editable and evidence and not has_conflict and has_ok_export:
            res["status"] = "complete"
        elif editable:
            res["status"] = "partial"
        else:
            res["status"] = "failed"
    save_json(result_path, res)
    return res


def validate_result(result_path, output_dir, case_path=None):
    issues, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不可解析"], warnings
    if not isinstance(res, dict):
        return ["result.json 必须是 JSON 对象"], warnings
    if not res.get("case_id"):
        issues.append("缺少 case_id")
    if res.get("status") not in STATUSES:
        issues.append("status 不在允许集合: %s" % ",".join(STATUSES))
    for field in ("change_log", "sources", "uncertainty", "pending_human",
                  "errors", "degradations"):
        if not isinstance(res.get(field), list):
            issues.append("字段 %s 缺失或非列表" % field)
    # 契约字段（直接从 case.json 读取，不依赖 result 内嵌副本）
    contract = None
    if case_path and os.path.exists(case_path):
        contract = scan_case(case_path).get("contract")
    for name in contract_field_names(contract):
        if name not in res:
            issues.append("output_contract 要求字段 %s 缺失" % name)
    # 证据溯源
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            issues.append("evidence_map[%d] 缺逐字 quote" % i)
    # 产物存在性与可打开性
    for out in res.get("primary_outputs", []):
        p = out.get("path")
        if not p:
            issues.append("primary_outputs 含无 path 项")
            continue
        full = os.path.join(output_dir, os.path.basename(p))
        if not os.path.exists(full):
            warnings.append("主产物不存在: %s" % p)
        elif p.lower().endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("ok"):
                issues.append("SVG 无法解析: %s (%s)" % (p, inv.get("error")))
    for rec in res.get("export_files", []):
        if rec.get("ok") is False:
            warnings.append("导出失败已如实记录: %s" % rec.get("path"))
    return issues, warnings


# ---------------------------------------------------------------------------
# 全流程便捷入口（供 selftest 与 Agent 兜底）
# ---------------------------------------------------------------------------
def run_pipeline(input_dir, out_dir, work_dir):
    log = []
    ts = now_iso()
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_case(case_path)
    task_text = scan_task(task_path)
    res = make_skeleton(summary, ts)
    merge_contract(summary.get("contract"), res)
    if summary["case_id"] == "unknown" and not case_path:
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json",
            "impact": "无案例标识", "mitigation": "补足输入后重跑",
        })
    save_json(os.path.join(out_dir, "result.json"), res)
    log.append("scaffold")

    tables, errors = load_data_files(materials)
    for e in errors:
        res["errors"].append(e)
    if warnings:
        res["degradations"].extend([{"item": w, "reason": "输入发现"} for w in warnings])

    specs, spec_warnings, evidence = build_specs(summary, tables, task_text)
    save_json(os.path.join(work_dir, "figure_spec.json"), {"specs": specs})
    save_json(os.path.join(work_dir, "evidence_map.json"), evidence)
    save_json(os.path.join(work_dir, "extraction_report.json"), {
        "case": summary, "materials": [{"path": m, "source": os.path.basename(m)}
                                       for m in materials],
        "tables": {os.path.basename(m): t for m, t in tables.items()},
        "errors": errors, "warnings": spec_warnings + warnings,
        "time": ts,
    })
    log.append("extract+spec")

    n_fig = 0
    for i, spec in enumerate(specs, 1):
        kind = spec.get("kind", "xy")
        fn = "fig%d_%s.svg" % (i, kind)
        svg_path = os.path.join(out_dir, fn)
        try:
            render_svg(spec, svg_path)
            n_fig += 1
        except Exception as e:
            res["errors"].append({"file": fn, "reason": "渲染失败: %s" % e})
    log.append("render(%d)" % n_fig)

    all_records = []
    for idx, spec in enumerate(specs, 1):
        kind = spec.get("kind", "xy")
        svg_path = os.path.join(out_dir, "fig%d_%s.svg" % (idx, kind))
        if not os.path.exists(svg_path):
            continue
        all_records.extend(export_svg(svg_path, out_dir, work_dir))
    save_json(os.path.join(work_dir, "export_records.json"),
              {"records": all_records, "time": now_iso()})
    log.append("export")

    for t in tables:
        res["sources"].append({
            "ref": os.path.basename(t),
            "path": t if os.path.isabs(t) else os.path.join(input_dir, t),
            "locator": "数据表",
            "used_for": "曲线数据",
        })
    for w in spec_warnings:
        res["uncertainty"].append({"item": w, "reason": "图型推断",
                                   "impact": "可能需人工调整",
                                   "mitigation": "编辑 figure_spec.json 后重跑 render"})

    # 先落盘当前内存状态，再让 merge 从磁盘回填，避免丢弃 render/export 增量
    save_json(os.path.join(out_dir, "result.json"), res)

    res = merge_result(os.path.join(out_dir, "result.json"),
                       os.path.join(work_dir, "evidence_map.json"),
                       os.path.join(work_dir, "figure_spec.json"),
                       work_dir, case_path, summary.get("contract"), now_iso())
    log.append("merge")
    save_json(os.path.join(work_dir, "pipeline_log.json"),
              {"log": log, "time": now_iso()})
    return res
