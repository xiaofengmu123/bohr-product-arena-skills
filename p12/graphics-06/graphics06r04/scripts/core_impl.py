#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 电池充放电与循环性能作图 Skill 的核心实现。

设计原则
--------
1. 只用 Python 标准库（csv / json / zipfile / xml.etree / subprocess / math）。
2. 先发现输入、再假设结构：不假设固定文件名、键名或表头拼写。
3. 数据驱动：图例、坐标轴、曲线全部由解析出的同一份 figure_spec 生成，
   改 spec 重跑 render 即可重绘；曲线点数与源数据行一一对应。
4. 确定性：不引入随机数；布局、配色、刻度全部由数据与固定模板决定。
5. 诚实降级：缺数据 / 缺导出工具 / 编码损坏都写进 uncertainty 与
   degradations，绝不编造容量、效率、循环数或单位。

支持的三个图族（与科研电池作图约定一致）：
  - gcd               点级长表：Cycle + Branch + Voltage + (充/放) 比容量
  - cycle_performance 圈级汇总：Cycle + Discharge Specific Capacity
                      + Coulombic Efficiency（双 Y）
  - rate_capability   圈级汇总：Cycle + Rate + Discharge Specific Capacity
"""

import csv
import datetime
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

# ---------------------------------------------------------------------------
# 常量与工具
# ---------------------------------------------------------------------------

DATA_EXTENSIONS = (".csv", ".tsv", ".txt", ".dat", ".xlsx", ".xls", ".json")
MAX_FILE_BYTES = 4 * 1024 * 1024  # 单数据文件上限 4MB，超限跳过并记录

CANONICAL_ALIASES = {
    "sample": ["sample", "sample name", "sample id", "cell", "cell id", "样品", "样品名"],
    "cycle": ["cycle", "cycle number", "循环圈数", "循环次数", "圈数", "圈次", "cycle index"],
    "rate": ["rate", "c-rate", "c rate", "current rate", "倍率", "c rate (c)"],
    "branch": ["branch", "充放电分支", "分支", "charge/discharge", "charge-discharge",
               "charge discharge", "step", "step type"],
    "voltage": ["voltage", "potential", "电压", "电位"],
    "charge_specific_capacity": ["charge specific capacity", "specific charge capacity",
                                 "充电比容量"],
    "discharge_specific_capacity": ["discharge specific capacity", "specific discharge capacity",
                                    "放电比容量"],
    "charge_capacity": ["charge capacity", "充电容量"],
    "discharge_capacity": ["discharge capacity", "放电容量"],
    "coulombic_efficiency": ["coulombic efficiency", "coulomb efficiency",
                             "库仑效率", "库伦效率", "ce"],
    "charge_na_content": ["charge na content", "charge sodium content", "充电钠含量"],
    "discharge_na_content": ["discharge na content", "discharge sodium content", "放电钠含量"],
    "time": ["time", "时间", "elapsed time"],
    "current": ["current", "电流"],
}

# 图元与证据互指所用的 SVG data 属性
EVID_ATTR = "data-evidence-id"
SRC_ATTR = "data-source-ref"

CHARGE_RAMP = ["#f4a6a0", "#e37a6f", "#d04a3d", "#b03a2e", "#8f2e24", "#6f221b"]
DISCHARGE_RAMP = ["#a6cbe8", "#7fb3d8", "#5a9ac9", "#3a7cb8", "#24609c", "#124a78"]
CAPACITY_COLOR = "#2c7fb8"
CE_COLOR = "#2ca02c"
RATE_RAMP = ["#1b9e77", "#d95f02", "#7570b3", "#e7298a", "#66a61e", "#a6761d"]

FONT_FAMILY = "DejaVu Sans, Arial, sans-serif"


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def esc_xml(text):
    """转义 XML 特殊字符，保证 SVG 可解析。"""
    if text is None:
        return ""
    s = str(text)
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;").replace("'", "&apos;"))


def fmt_float(v, decimals=4):
    if not isinstance(v, float):
        v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    s = ("%.*f" % (decimals, v)).rstrip("0").rstrip(".")
    if s in ("-0", ""):
        s = "0"
    return s


# ---------------------------------------------------------------------------
# 输入发现与读取
# ---------------------------------------------------------------------------

def read_text(path):
    """容错读文本：优先 utf-8-sig，坏编码退回 latin-1，绝不崩溃。"""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    return ""


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def discover_inputs(input_dir):
    """扫描 /input：定位 case.json、task.md 与数据文件。"""
    materials = []
    case_path = None
    task_path = None
    warnings = []
    input_dir = os.path.abspath(input_dir)
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]
    for name in os.listdir(input_dir):
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = full
        elif low in ("task.md", "task.txt"):
            task_path = full
        elif low.endswith(DATA_EXTENSIONS) and low not in ("case.json",):
            if os.path.getsize(full) > MAX_FILE_BYTES:
                warnings.append("跳过超限数据文件: %s" % name)
            else:
                materials.append(full)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """从 case.json / task.md 汇总案例标识、契约与绘图意图。"""
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "plot_type": None,
        "output_contract": None,
        "task_text": "",
        "case_raw": None,
    }
    case_raw = None
    if case_path and os.path.exists(case_path):
        case_raw = load_json(case_path)
        summary["case_raw"] = case_raw
        if isinstance(case_raw, dict):
            summary["case_keys"] = sorted(case_raw.keys())
            for k in ("case_id", "id", "challenge_id"):
                if case_raw.get(k):
                    summary["case_id"] = str(case_raw[k])
                    break
            summary["output_contract"] = case_raw.get("output_contract")
            summary["plot_type"] = _find_plot_type(case_raw)
    if task_path and os.path.exists(task_path):
        summary["task_text"] = read_text(task_path)
        if summary["plot_type"] is None:
            summary["plot_type"] = _guess_plot_type_from_text(summary["task_text"])
    return summary


def _find_plot_type(obj):
    """从 case.json 任意层级找 plot_type 声明。"""
    if isinstance(obj, dict):
        for k in ("plot_type", "plotType", "figure_type"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip().lower()
        for v in obj.values():
            found = _find_plot_type(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_plot_type(v)
            if found:
                return found
    return None


def _guess_plot_type_from_text(text):
    low = text.lower()
    if "cycle_performance" in low or "循环性能" in text or "库仑效率" in text or "库伦效率" in text:
        if "倍率" in text or "rate" in low:
            return "rate_capability"
        return "cycle_performance"
    if "倍率" in text or "rate_capability" in low:
        return "rate_capability"
    if "充放电" in text or "charge" in low or "discharge" in low or "gcd" in low or "电压" in text:
        return "gcd"
    return None


# ---------------------------------------------------------------------------
# 表格数据解析（CSV / TSV / TXT / XLSX / JSON）
# ---------------------------------------------------------------------------

def normalize_header(h):
    s = str(h).strip().lower()
    s = s.replace("\u00b5", "u").replace("\u03bc", "u")
    s = re.sub(r"\s+", " ", s)
    return s


def canonical_field(h):
    s = normalize_header(h)
    if not s:
        return None
    for canon, aliases in CANONICAL_ALIASES.items():
        for a in aliases:
            a2 = normalize_header(a)
            if s == a2:
                return canon
            # 允许别名后跟单位后缀，如 "discharge specific capacity(mAh/g)"
            if s.startswith(a2):
                rest = s[len(a2):].strip()
                if not rest or rest[0] in "(（[/：:":
                    return canon
    return None


def _to_float(v):
    """严格转浮点：文本如 '--'、'N/A'、'2.5 V' 一律返回 None，不抽取数字。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
        return float(v)
    s = str(v).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def read_csv_table(path):
    """用 csv.Sniffer 识别分隔符与表头，返回 (headers, rows, note)。"""
    text = read_text(path)
    if not text.strip():
        return [], [], "空文件"
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;| ")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return [], [], "无有效数据行"
    headers = [c.strip() for c in rows[0]]
    body = rows[1:]
    return headers, body, "csv"


def read_xlsx_table(path):
    """最小 XLSX 读取：只读第一个有内容的工作表（zipfile + ElementTree）。"""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        return [], [], "损坏的 xlsx"
    shared = []
    if "xl/sharedStrings.xml" in zf.namelist():
        try:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(
                    "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
        except ET.ParseError:
            shared = []
    # 工作表名 -> 路径
    sheet_files = []
    try:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        for sh in wb.findall(".//m:sheet", ns):
            rid = sh.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            name = sh.get("name", "")
            sheet_files.append((name, rid))
    except Exception:
        sheet_files = []
    rels = {}
    try:
        rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        for rel in rroot:
            rels[rel.get("Id")] = rel.get("Target")
    except Exception:
        rels = {}
    # 优先 Sheet1，否则第一个
    target = None
    for name, rid in sheet_files:
        t = rels.get(rid, "")
        if name.lower() == "sheet1":
            target = t
            break
        if target is None:
            target = t
    if not target:
        # 常见固定名
        for cand in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet.xml"):
            if cand in zf.namelist():
                target = cand
                break
    if not target:
        return [], [], "找不到工作表"
    if not target.startswith("xl/"):
        target = "xl/" + target.lstrip("/")
    if target not in zf.namelist():
        return [], [], "工作表缺失: %s" % target
    try:
        root = ET.fromstring(zf.read(target))
    except ET.ParseError:
        return [], [], "工作表 XML 损坏"
    # 单元格 -> 值
    def cell_value(c):
        t = c.get("t")
        v = c.find("m:v", ns)
        raw = v.text if v is not None else None
        if t == "s" and raw is not None:
            idx = int(raw)
            return shared[idx] if 0 <= idx < len(shared) else raw
        if t == "inlineStr":
            is_ = c.find("m:is", ns)
            return "".join(x.text or "" for x in is_.iter(
                "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")) if is_ is not None else ""
        return raw
    grid = {}
    max_col = 0
    max_row = 0
    for row in root.findall(".//m:row", ns):
        r = int(row.get("r", "0"))
        for c in row.findall("m:c", ns):
            ref = c.get("r", "")
            m = re.match(r"([A-Z]+)(\d+)", ref)
            if not m:
                continue
            col_letters, row_idx = m.group(1), int(m.group(2))
            col = 0
            for ch in col_letters:
                col = col * 26 + (ord(ch.upper()) - ord("A") + 1)
            grid[(row_idx, col)] = cell_value(c)
            max_col = max(max_col, col)
            max_row = max(max_row, row_idx)
    if max_row == 0:
        return [], [], "工作表为空"
    headers = []
    body = []
    for r in range(1, max_row + 1):
        line = []
        for c in range(1, max_col + 1):
            v = grid.get((r, c))
            line.append("" if v is None else str(v))
        if r == 1:
            headers = [x.strip() for x in line]
        else:
            body.append(line)
    # 去掉全空行
    body = [r for r in body if any(cell.strip() for cell in r)]
    return headers, body, "xlsx"


def read_json_table(path):
    """JSON 表格：支持 {"columns": [...], "data": [[...], ...]} 或对象列表。"""
    obj = load_json(path)
    if obj is None:
        return [], [], "JSON 不可解析"
    if isinstance(obj, dict):
        cols = obj.get("columns") or obj.get("headers") or obj.get("fields")
        data = obj.get("data") or obj.get("rows") or obj.get("records")
        if isinstance(cols, list) and isinstance(data, list):
            headers = [str(c) for c in cols]
            body = [[str(v) for v in row] for row in data]
            return headers, body, "json"
        if isinstance(data, list):
            return read_json_table(data)
        return [], [], "无法识别的 JSON 结构"
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        headers = []
        for x in obj:
            for k in x:
                if k not in headers:
                    headers.append(k)
        body = [[str(x.get(h, "")) for h in headers] for x in obj]
        return headers, body, "json"
    return [], [], "无法识别的 JSON 结构"


def read_tabular(path):
    low = path.lower()
    if low.endswith((".csv", ".tsv", ".txt", ".dat")):
        headers, body, note = read_csv_table(path)
    elif low.endswith((".xlsx", ".xls")):
        headers, body, note = read_xlsx_table(path)
    elif low.endswith(".json"):
        headers, body, note = read_json_table(path)
    else:
        return [], [], "不支持的文件类型"
    # 归一化表头，同时保留原始表头
    return headers, body, note


# ---------------------------------------------------------------------------
# 数据分类与 figure_spec 构建
# ---------------------------------------------------------------------------

def classify_headers(headers):
    """根据归一化后的表头判定图族。返回 (plot_type, field_map)。"""
    fm = {}
    for i, h in enumerate(headers):
        cf = canonical_field(h)
        if cf:
            # 重复语义：记录第一个，第二个及以后标冲突
            if cf in fm:
                fm["__dup__"] = fm.get("__dup__", [])
                fm["__dup__"].append({"field": cf, "col": i, "header": h})
            else:
                fm[cf] = i
    has_branch = "branch" in fm
    has_voltage = "voltage" in fm
    has_cycle = "cycle" in fm
    has_rate = "rate" in fm
    has_ce = "coulombic_efficiency" in fm
    has_dsc = "discharge_specific_capacity" in fm
    has_csc = "charge_specific_capacity" in fm
    has_dc = "discharge_capacity" in fm
    has_cc = "charge_capacity" in fm
    gcd_capacity = (has_dsc or has_csc or has_dc or has_cc
                    or "charge_na_content" in fm or "discharge_na_content" in fm)
    if has_branch and has_voltage and has_cycle and gcd_capacity:
        return "gcd", fm
    if has_rate and has_cycle and has_dsc:
        return "rate_capability", fm
    if has_cycle and has_dsc and has_ce:
        return "cycle_performance", fm
    if has_cycle and has_dsc:
        return "cycle_performance", fm
    if has_voltage and (has_csc or has_dsc or has_cc or has_dc):
        return "gcd", fm
    return None, fm


def _build_gcd_spec(source, headers, body, fm, meta):
    """点级长表 → GCD 图（X=比容量，Y=电压，按 Sample+Cycle+Branch 分组）。"""
    branch_col = fm.get("branch")
    cycle_col = fm.get("cycle")
    voltage_col = fm["voltage"]
    sample_col = fm.get("sample")
    series = []
    groups = {}
    for r, row in enumerate(body, start=2):
        if branch_col is None or branch_col >= len(row):
            continue
        branch_raw = str(row[branch_col]).strip().lower()
        branch = None
        if branch_raw in ("charge", "chg", "充电"):
            branch = "charge"
        elif branch_raw in ("discharge", "discharge", "dchg", "放电"):
            branch = "discharge"
        if branch is None:
            continue
        cycle = _to_float(row[cycle_col]) if cycle_col is not None and cycle_col < len(row) else None
        sample = str(row[sample_col]).strip() if sample_col is not None and sample_col < len(row) else ""
        key = (sample, cycle, branch)
        groups.setdefault(key, []).append(r - 2)
    # 按组构建系列
    cycle_values = sorted({c for (_, c, _) in groups if c is not None})
    # 解析 X 列：优先比容量，其次 Na 含量，最后绝对容量
    charge_x = (fm.get("charge_specific_capacity")
                or fm.get("charge_na_content") or fm.get("charge_capacity"))
    discharge_x = (fm.get("discharge_specific_capacity")
                   or fm.get("discharge_na_content") or fm.get("discharge_capacity"))
    capacity_kind = "specific_capacity"
    if charge_x is None and discharge_x is None:
        capacity_kind = "none"
    elif (charge_x is not None and fm.get("charge_na_content") == charge_x) or \
         (discharge_x is not None and fm.get("discharge_na_content") == discharge_x):
        capacity_kind = "na_content"
    elif (charge_x is not None and fm.get("charge_capacity") == charge_x) or \
         (discharge_x is not None and fm.get("discharge_capacity") == discharge_x):
        capacity_kind = "capacity"
    for key in sorted(groups.keys(), key=lambda k: (k[0], k[1] if k[1] is not None else 0, k[2])):
        sample, cycle, branch = key
        if branch == "charge":
            x_col = charge_x
        else:
            x_col = discharge_x
        if x_col is None:
            continue
        # 直接按组行号重建点，保留原始行序，不排序、不补值
        pts = []
        sk = []
        for ridx in groups[key]:
            row = body[ridx]
            x = _to_float(row[x_col])
            y = _to_float(row[voltage_col])
            if x is None or y is None:
                sk.append({"row": ridx + 2, "reason": "非数值",
                           "raw": [row[x_col], row[voltage_col]]})
                continue
            pts.append([x, y])
        if not pts:
            continue
        n_cycles = len(cycle_values) if cycle_values else 1
        try:
            cpos = cycle_values.index(cycle)
        except ValueError:
            cpos = 0
        ramp = CHARGE_RAMP if branch == "charge" else DISCHARGE_RAMP
        color = ramp[min(cpos, len(ramp) - 1)] if n_cycles > 1 else ramp[len(ramp) // 2]
        label = "%s cycle %s %s" % ((sample + " ") if sample else "", fmt_float(cycle), branch)
        ev = "ev_%s_%s" % (branch, re.sub(r"\W+", "_", str(cycle or "x")))
        series.append({
            "id": "s_%d" % len(series),
            "label": label,
            "color": color,
            "style": "line",
            "axis": "y1",
            "points": pts,
            "source_ref": source,
            "evidence_id": ev,
            "branch": branch,
            "cycle": cycle,
        })
    axes = [
        {"id": "x", "label": _capacity_axis_label(capacity_kind), "include_zero": True},
        {"id": "y1", "label": "Voltage (V)", "include_zero": False},
    ]
    spec = _make_spec("gcd", source, meta, axes, series)
    spec["legend"]["title"] = "Sample / cycle / branch"
    return spec


def _capacity_axis_label(capacity_kind):
    if capacity_kind == "na_content":
        return "Na content"
    if capacity_kind == "capacity":
        return "Capacity (mAh)"
    return "Specific capacity (mAh g\u207b\u00b9)"


def _build_cycle_spec(source, headers, body, fm, meta, ce_unit):
    """圈级汇总 → 循环性能双 Y 图。"""
    cycle_col = fm["cycle"]
    dsc_col = fm["discharge_specific_capacity"]
    ce_col = fm.get("coulombic_efficiency")
    sample_col = fm.get("sample")
    samples = []
    for r, row in enumerate(body, start=2):
        if sample_col is not None and sample_col < len(row):
            s = str(row[sample_col]).strip()
        else:
            s = ""
        if s not in samples:
            samples.append(s)
    if not samples:
        samples = [""]
    series = []
    # 每个样品两族点：容量(左Y) 与 CE(右Y)
    for si, s in enumerate(samples):
        cap_pts = []
        ce_pts = []
        sk = []
        for r, row in enumerate(body, start=2):
            if sample_col is not None and sample_col < len(row):
                if str(row[sample_col]).strip() != s:
                    continue
            cycle = _to_float(row[cycle_col]) if cycle_col < len(row) else None
            cap = _to_float(row[dsc_col]) if dsc_col < len(row) else None
            ce = _to_float(row[ce_col]) if ce_col is not None and ce_col < len(row) else None
            if cycle is None or cap is None:
                sk.append({"row": r, "reason": "容量/圈次缺失或非数值"})
                continue
            cap_pts.append([cycle, cap])
            if ce_col is not None:
                if ce is None:
                    sk.append({"row": r, "reason": "CE 缺失或非数值"})
                else:
                    ce_pts.append([cycle, ce])
        label_pref = (s + " ") if s else ""
        series.append({
            "id": "s_%d" % len(series), "label": label_pref + "discharge capacity",
            "color": CAPACITY_COLOR, "style": "symbol_line", "axis": "y1",
            "points": cap_pts, "source_ref": source,
            "evidence_id": "ev_cap_%d" % si,
        })
        if ce_col is not None and ce_pts:
            series.append({
                "id": "s_%d" % len(series), "label": label_pref + "coulombic efficiency",
                "color": CE_COLOR, "style": "symbol_line", "axis": "y2",
                "points": ce_pts, "source_ref": source,
                "evidence_id": "ev_ce_%d" % si,
            })
    ce_label = "Coulombic efficiency (%)"
    if ce_unit == "fraction":
        ce_label = "Coulombic efficiency"
    axes = [
        {"id": "x", "label": "Cycle number", "include_zero": False},
        {"id": "y1", "label": "Specific capacity (mAh g\u207b\u00b9)", "include_zero": False},
        {"id": "y2", "label": ce_label, "include_zero": False},
    ]
    spec = _make_spec("cycle_performance", source, meta, axes, series)
    spec["legend"]["title"] = "Sample / metric"
    spec["semantics"] = {"ce_unit": ce_unit}
    return spec


def _build_rate_spec(source, headers, body, fm, meta):
    """圈级汇总 → 倍率容量图。"""
    cycle_col = fm["cycle"]
    rate_col = fm["rate"]
    dsc_col = fm["discharge_specific_capacity"]
    sample_col = fm.get("sample")
    samples = []
    for row in body:
        s = str(row[sample_col]).strip() if sample_col is not None and sample_col < len(row) else ""
        if s not in samples:
            samples.append(s)
    if not samples:
        samples = [""]
    series = []
    stage_map = []
    for si, s in enumerate(samples):
        pts = []
        stages = []
        prev_rate = None
        stage_start = None
        last_cycle = None
        for r, row in enumerate(body, start=2):
            if sample_col is not None and sample_col < len(row):
                if str(row[sample_col]).strip() != s:
                    continue
            cycle = _to_float(row[cycle_col]) if cycle_col < len(row) else None
            rate = str(row[rate_col]).strip() if rate_col < len(row) else ""
            cap = _to_float(row[dsc_col]) if dsc_col < len(row) else None
            if cycle is None or cap is None:
                continue
            pts.append([cycle, cap])
            if rate and rate != prev_rate:
                if prev_rate is not None and stage_start is not None:
                    # 阶段终点 = 上一圈的圈号（含）
                    stages.append({"rate": prev_rate, "start": stage_start, "end": last_cycle})
                prev_rate = rate
                stage_start = cycle
            last_cycle = cycle
        if prev_rate is not None and stage_start is not None:
            stages.append({"rate": prev_rate, "start": stage_start, "end": last_cycle})
        color = RATE_RAMP[si % len(RATE_RAMP)]
        series.append({
            "id": "s_%d" % len(series), "label": (s + " ") if s else "",
            "color": color, "style": "symbol_line", "axis": "y1",
            "points": pts, "source_ref": source, "evidence_id": "ev_rate_%d" % si,
            "stages": stages,
        })
        stage_map.append({"sample": s, "stages": stages})
    axes = [
        {"id": "x", "label": "Cycle number", "include_zero": False},
        {"id": "y1", "label": "Specific capacity (mAh g\u207b\u00b9)", "include_zero": True},
    ]
    spec = _make_spec("rate_capability", source, meta, axes, series)
    spec["legend"]["title"] = "Sample"
    spec["stages"] = stage_map
    return spec


def _make_spec(plot_type, source, meta, axes, series):
    return {
        "plot_type": plot_type,
        "source_ref": source,
        "title": meta.get("title") or _default_title(plot_type),
        "figure": {"width_px": 1600, "height_px": 1000,
                   "margin": {"left": 150, "right": 150, "top": 120, "bottom": 130}},
        "axes": axes,
        "series": series,
        "legend": {"show": True, "position": "right", "title": ""},
        "notes": [],
        "case_id": meta.get("case_id", "unknown"),
    }


def _default_title(plot_type):
    return {
        "gcd": "Galvanostatic charge-discharge profiles",
        "cycle_performance": "Cycle performance",
        "rate_capability": "Rate capability",
    }.get(plot_type, "Battery plot")


def build_specs(case_path, task_path, materials, plot_type_hint=None):
    """读取材料并构建一个或多个 figure_spec。返回 (specs, evidence_map, sources, warnings)。"""
    summary = scan_cases_and_tasks(case_path, task_path)
    meta = {
        "case_id": summary["case_id"],
        "title": _find_title(summary),
    }
    evidence_map = []
    sources = []
    warnings = []
    specs = []
    ce_unit = _detect_ce_unit(summary)
    requested = plot_type_hint or summary["plot_type"]

    # 若 case.json 里点名了数据文件路径，优先使用
    named = _extract_named_files(summary.get("case_raw") or {})
    files = []
    for p in named:
        if os.path.isabs(p) and os.path.exists(p):
            files.append(p)
        else:
            cand = os.path.join(os.path.dirname(case_path) if case_path else "/input",
                                p.lstrip("/\\"))
            if os.path.exists(cand):
                files.append(cand)
    for m in materials:
        if m not in files:
            files.append(m)
    if not files and case_path:
        d = os.path.dirname(case_path)
        for name in os.listdir(d):
            low = name.lower()
            if low in ("case.json", "task.md", "task.txt"):
                continue
            full = os.path.join(d, name)
            if full.endswith(DATA_EXTENSIONS) and full not in files:
                files.append(full)

    for fi, fpath in enumerate(files):
        rel = os.path.basename(fpath)
        headers, body, note = read_tabular(fpath)
        if not headers:
            warnings.append("无法解析 %s: %s" % (rel, note))
            continue
        detected, fm = classify_headers(headers)
        # 数据表结构是权威：先按检测结果，检测不到再回退到任务声明
        plot_type = detected or requested
        if plot_type not in ("gcd", "cycle_performance", "rate_capability"):
            plot_type = detected
        if plot_type is None:
            warnings.append("%s 无法判定图族（表头: %s）" % (rel, ", ".join(headers)))
            continue
        # 冲突语义
        for dup in fm.get("__dup__", []):
            warnings.append("%s 表头重复语义: %s (列 %d)" % (rel, dup["header"], dup["col"] + 1))
        src_ref = rel
        src_path = fpath
        if plot_type == "gcd":
            spec = _build_gcd_spec(src_ref, headers, body, fm, meta)
        elif plot_type == "rate_capability":
            spec = _build_rate_spec(src_ref, headers, body, fm, meta)
        else:
            spec = _build_cycle_spec(src_ref, headers, body, fm, meta, ce_unit)
        if not spec["series"]:
            warnings.append("%s 未生成任何可绘系列" % rel)
            continue
        specs.append(spec)
        # 证据与来源
        quote = _make_quote(headers, body)
        evidence_map.append({
            "id": "ev_%s" % (fi + 1),
            "claim_kind": "data_series",
            "claim": "%s: %s 图族，%d 个系列，%d 个数据点" % (
                rel, spec["plot_type"], len(spec["series"]),
                sum(len(s["points"]) for s in spec["series"])),
            "source_ref": src_ref,
            "locator": {"file": src_ref, "sheet": "Sheet1" if note == "xlsx" else None,
                        "rows": "header + %d data rows" % len(body)},
            "quote": quote,
            "status": "confirmed",
            "basis": "text",
            "maps_to": [s["id"] for s in spec["series"]],
            "notes": note,
        })
        sources.append({"ref": src_ref, "path": src_path, "locator": "auto",
                        "used_for": spec["plot_type"], "rows": len(body)})
    return specs, evidence_map, sources, warnings


def _find_title(summary):
    case = summary.get("case_raw") or {}
    if isinstance(case, dict):
        for k in ("title", "figure_title", "plot_title"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    text = summary.get("task_text") or ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#"):
            return line.lstrip("# ").strip()[:80]
    return None


def _detect_ce_unit(summary):
    case = summary.get("case_raw") or {}
    if isinstance(case, dict):
        for k in ("semantics", "data"):
            v = case.get(k)
            if isinstance(v, dict) and isinstance(v.get("ce_unit"), str):
                return v["ce_unit"].strip().lower()
    text = summary.get("task_text") or ""
    if "fraction" in text.lower():
        return "fraction"
    return "percent"  # 旧契约默认百分数


def _extract_named_files(case):
    out = []
    for k in ("materials", "data_files", "files", "inputs", "data", "sources", "resources"):
        v = case.get(k)
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict) and item.get("path"):
                    out.append(item["path"])
    return out


def _make_quote(headers, body):
    lines = ["\t".join(headers)]
    for row in body[:3]:
        lines.append("\t".join(str(c) for c in row))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# SVG 渲染（纯标准库，确定性，分层可编辑）
# ---------------------------------------------------------------------------

def _nice_ticks(lo, hi, n=5):
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return []
    if lo == hi:
        pad = abs(lo) * 0.5 if lo != 0 else 0.5
        lo -= pad
        hi += pad
    if lo > hi:
        lo, hi = hi, lo
    span = hi - lo
    if span <= 0:
        return [lo]
    step0 = span / max(n, 1)
    mag = 10 ** math.floor(math.log10(step0))
    norm = step0 / mag
    if norm < 1.5:
        step = 1 * mag
    elif norm < 3.0:
        step = 2 * mag
    elif norm < 7.0:
        step = 5 * mag
    else:
        step = 10 * mag
    start = math.ceil(lo / step - 1e-9) * step
    ticks = []
    v = start
    guard = 0
    while v <= hi + step * 1e-9 and guard < 200:
        ticks.append(round(v, 12))
        v += step
        guard += 1
    return ticks, step


def _fmt_tick(v, step):
    if v == 0:
        return "0"
    av = abs(v)
    if av >= 100000 or (av < 0.0001):
        s = "%.2e" % v
        s = s.replace("e+0", "e").replace("e-0", "e-").replace("e+", "e")
        return s
    decimals = 0 if step >= 1 else max(0, -math.floor(math.log10(step)))
    if decimals == 0:
        return str(int(round(v)))
    s = ("%.*f" % (decimals, v))
    # 仅去掉小数点后多余的 0，绝不去掉整数部分的末尾 0
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in ("-0", "", "-"):
        s = "0"
    return s


def _auto_range(vals, include_zero=True):
    vals = [v for v in vals if math.isfinite(v)]
    if not vals:
        return 0.0, 1.0
    lo, hi = min(vals), max(vals)
    if include_zero:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    span = hi - lo
    if span == 0:
        pad = max(abs(hi), abs(lo)) * 0.05 or 1.0
    else:
        pad = span * 0.05
    return lo - pad, hi + pad


def render_svg(spec, out_path):
    """把 figure_spec 渲染为分层可编辑 SVG。"""
    fig = spec.get("figure", {})
    W = int(fig.get("width_px", 1600))
    H = int(fig.get("height_px", 1000))
    m = fig.get("margin", {})
    ml, mr, mt, mb = m.get("left", 150), m.get("right", 150), m.get("top", 120), m.get("bottom", 130)

    axes = spec["axes"]
    series = spec["series"]

    # 图例占位：根据最长标签动态加宽右边距，保证文本不被裁切
    legend = spec.get("legend", {})
    if legend.get("show", True) and series:
        longest = max(len(str(s.get("label", ""))) for s in series)
        legend_w = 44 + 14 + int(longest * 13.0) + 26
        mr = max(mr, legend_w)
    # 保证绘图区不小于最小宽度，必要时加宽画布
    min_plot_w = 720
    if W - ml - mr < min_plot_w:
        W = ml + mr + min_plot_w
    px0, px1 = ml, W - mr
    py0, py1 = mt, H - mb
    pw, ph = px1 - px0, py1 - py0
    # 每个轴收集数值范围
    axis_ranges = {}
    for ax in axes:
        vals = []
        for s in series:
            if s.get("axis", "y1") == ax["id"] or ax["id"] == "x":
                if ax["id"] == "x":
                    vals += [p[0] for p in s["points"]]
                else:
                    vals += [p[1] for p in s["points"]]
        lo, hi = _auto_range(vals, ax.get("include_zero", True))
        # x 轴通常按数据范围，但允许 include_zero
        axis_ranges[ax["id"]] = (lo, hi)

    def xmap(v):
        lo, hi = axis_ranges["x"]
        return px0 + (v - lo) / (hi - lo) * pw

    def ymap(v, axis_id):
        lo, hi = axis_ranges[axis_id]
        return py1 - (v - lo) / (hi - lo) * ph

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="%s">' % (W, H, W, H, FONT_FAMILY))
    parts.append('  <g id="background"><rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/></g>' % (W, H))

    # 标题
    title = spec.get("title") or ""
    if title:
        parts.append('  <g id="title" class="title"><text x="%d" y="%d" text-anchor="middle" '
                     'font-size="34" font-weight="bold" fill="#1a1a1a">%s</text></g>'
                     % (W // 2, int(mt * 0.55), esc_xml(title)))

    # 网格与坐标轴
    parts.append('  <g id="plot-frame"><rect x="%d" y="%d" width="%d" height="%d" '
                 'fill="none" stroke="#333333" stroke-width="1.5"/></g>' % (px0, py0, pw, ph))
    for ax in axes:
        lo, hi = axis_ranges[ax["id"]]
        ticks, step = _nice_ticks(lo, hi, 5)
        gid = "axis-%s" % ax["id"]
        parts.append('  <g id="%s" class="axis" data-axis="%s">' % (gid, ax["id"]))
        for t in ticks:
            if ax["id"] == "x":
                x = xmap(t)
                parts.append('    <line x1="%.2f" y1="%d" x2="%.2f" y2="%d" '
                             'stroke="#dddddd" stroke-width="1"/>' % (x, py0, x, py1))
                parts.append('    <line x1="%.2f" y1="%d" x2="%.2f" y2="%d" '
                             'stroke="#333333" stroke-width="1.2"/>' % (x, py1, x, py1 + 8))
                parts.append('    <text x="%.2f" y="%d" text-anchor="middle" font-size="22" '
                             'fill="#1a1a1a">%s</text>' % (x, py1 + 34, _fmt_tick(t, step)))
            else:
                y = ymap(t, ax["id"])
                if ax["id"] == "y1":
                    x0, x1, anchor, tx = px0, px1, "end", px0 - 14
                    tline = 'x1="%d" x2="%d"' % (x0, x0 - 8)
                else:
                    x0, x1, anchor, tx = px0, px1, "start", px1 + 14
                    tline = 'x1="%d" x2="%d"' % (x1, x1 + 8)
                parts.append('    <line x1="%d" y1="%.2f" x2="%d" y2="%.2f" '
                             'stroke="#dddddd" stroke-width="1"/>' % (x0, y, x1, y))
                parts.append('    <line %s y1="%.2f" y2="%.2f" stroke="#333333" stroke-width="1.2"/>'
                             % (tline, y, y))
                parts.append('    <text x="%d" y="%.2f" text-anchor="%s" dominant-baseline="middle" '
                             'font-size="22" fill="#1a1a1a">%s</text>'
                             % (tx, y, anchor, _fmt_tick(t, step)))
        # 轴标题
        if ax["id"] == "x":
            parts.append('    <text x="%d" y="%d" text-anchor="middle" font-size="28" '
                         'fill="#1a1a1a">%s</text>' % (px0 + pw / 2, H - int(mb * 0.28), esc_xml(ax["label"])))
        elif ax["id"] == "y1":
            parts.append('    <text x="%d" y="%d" text-anchor="middle" font-size="28" '
                         'transform="rotate(-90 %d %d)" fill="#1a1a1a">%s</text>'
                         % (int(ml * 0.22), py0 + ph / 2, int(ml * 0.22), py0 + ph / 2, esc_xml(ax["label"])))
        else:
            parts.append('    <text x="%d" y="%d" text-anchor="middle" font-size="28" '
                         'transform="rotate(90 %d %d)" fill="#1a1a1a">%s</text>'
                         % (W - int(mr * 0.20), py0 + ph / 2, W - int(mr * 0.20), py0 + ph / 2,
                            esc_xml(ax["label"])))
        parts.append('  </g>')

    # 曲线 / 系列
    for s in series:
        ax = s.get("axis", "y1")
        color = s.get("color", "#333333")
        style = s.get("style", "line")
        pts = s["points"]
        if not pts:
            continue
        parts.append('  <g id="series-%s" class="series" %s="%s" %s="%s" data-label="%s">'
                     % (s["id"], EVID_ATTR, esc_xml(s.get("evidence_id", "")),
                        SRC_ATTR, esc_xml(s.get("source_ref", "")), esc_xml(s.get("label", ""))))
        if style == "line" or style == "symbol_line":
            poly = " ".join("%.2f,%.2f" % (xmap(p[0]), ymap(p[1], ax)) for p in pts)
            parts.append('    <polyline points="%s" fill="none" stroke="%s" stroke-width="2" '
                         'stroke-linejoin="round" stroke-linecap="round"/>' % (poly, color))
        if style in ("symbol_line", "symbol"):
            for p in pts:
                x, y = xmap(p[0]), ymap(p[1], ax)
                if s.get("axis", "y1") == "y2":
                    parts.append('    <circle cx="%.2f" cy="%.2f" r="5" fill="none" stroke="%s" '
                                 'stroke-width="2"/>' % (x, y, color))
                else:
                    parts.append('    <circle cx="%.2f" cy="%.2f" r="5" fill="%s" stroke="%s" '
                                 'stroke-width="1"/>' % (x, y, color, color))
        parts.append('  </g>')

    # 倍率阶段标签（rate_capability）
    for s in series:
        stages = s.get("stages") or []
        for st in stages:
            if st.get("start") is None:
                continue
            x = xmap(st["start"])
            parts.append('    <text x="%.2f" y="%d" text-anchor="middle" font-size="20" '
                         'fill="%s">%s</text>' % (x, py0 - 12, s.get("color", "#333333"),
                                                 esc_xml(str(st.get("rate", "")))))

    # 图例（右侧，随最长标签动态加宽右边距）
    if legend.get("show", True):
        parts.append('  <g id="legend" class="legend">')
        lx = px1 + 26
        ly = py0 + 10
        parts.append('    <text x="%d" y="%d" font-size="24" font-weight="bold" fill="#1a1a1a">%s</text>'
                     % (lx, ly, esc_xml(legend.get("title", "") or "Legend")))
        ly += 34
        max_entries = 16
        shown = series[:max_entries]
        for s in shown:
            color = s.get("color", "#333333")
            style = s.get("style", "line")
            label = s.get("label") or s["id"]
            parts.append('    <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="3"/>'
                         % (lx, ly + 2, lx + 34, ly + 2, color))
            if style in ("symbol_line", "symbol"):
                parts.append('    <circle cx="%d" cy="%d" r="6" fill="%s" stroke="%s" stroke-width="1.5"/>'
                             % (lx + 17, ly + 2, color, color))
            parts.append('    <text x="%d" y="%d" font-size="22" fill="#1a1a1a">%s</text>'
                         % (lx + 44, ly + 8, esc_xml(label)))
            ly += 38
        if len(series) > max_entries:
            parts.append('    <text x="%d" y="%d" font-size="20" fill="#888888">(+%d more, see provenance)</text>'
                         % (lx, ly + 8, len(series) - max_entries))
        parts.append('  </g>')

    # 溯源脚注
    parts.append('  <g id="provenance-note" class="provenance">')
    parts.append('    <text x="%d" y="%d" font-size="16" fill="#888888">source: %s | plot: %s | '
                 'data rows traceable via %s / %s attributes</text>'
                 % (px0, H - int(mb * 0.12), esc_xml(spec.get("source_ref", "")),
                    esc_xml(spec.get("plot_type", "")), EVID_ATTR, SRC_ATTR))
    parts.append('  </g>')
    parts.append('</svg>')

    content = "\n".join(parts) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return out_path


def svg_inventory(path):
    """统计 SVG 中的系列数、点数与可编辑文本节点数，供校验使用。"""
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        ns = "{http://www.w3.org/2000/svg}"
        series = root.findall(".//%sg" % ns)
        series_count = sum(1 for g in series if (g.get("class") or "").split() and "series" in g.get("class").split())
        texts = root.findall(".//%stext" % ns)
        polylines = root.findall(".//%spolyline" % ns)
        return {"series": series_count, "text_nodes": len(texts),
                "polylines": len(polylines), "ok": True}
    except Exception as exc:
        return {"series": 0, "text_nodes": 0, "polylines": 0, "ok": False,
                "error": str(exc)}


# ---------------------------------------------------------------------------
# 导出（SVG -> PNG / PDF），缺工具时如实降级
# ---------------------------------------------------------------------------

def png_size(path):
    """从 PNG IHDR 读取宽高（纯标准库）。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(26)
        if head[:8] != b"\x89PNG\r\n\x1a\n":
            return None, None
        w = int.from_bytes(head[16:20], "big")
        h = int.from_bytes(head[20:24], "big")
        return w, h
    except Exception:
        return None, None


def export_svg(svg_path, out_dir, work_dir, dpi=300):
    """把 SVG 导出为 PNG 与 PDF。返回记录列表。"""
    records = []
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    # 依次尝试可用导出器
    tools = [
        ("rsvg-convert", ["rsvg-convert", "-d", str(dpi), "-p", str(dpi), "-o", png_path, svg_path],
         ["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=png", "--export-filename=" + png_path,
                      "--export-dpi=%d" % dpi],
         ["inkscape", svg_path, "--export-type=pdf", "--export-filename=" + pdf_path]),
        ("magick", ["magick", "-density", str(dpi), svg_path, png_path],
         ["magick", "-density", str(dpi), svg_path, pdf_path]),
        ("convert", ["convert", "-density", str(dpi), svg_path, png_path],
         ["convert", "-density", str(dpi), svg_path, pdf_path]),
    ]
    png_done = False
    pdf_done = False
    used_tool = None
    for tool, png_cmd, pdf_cmd in tools:
        if shutil.which(tool) is None:
            continue
        try:
            subprocess.run(png_cmd, check=True, capture_output=True, timeout=180)
            if os.path.exists(png_path):
                png_done = True
                used_tool = tool
        except Exception:
            pass
        if png_done:
            try:
                subprocess.run(pdf_cmd, check=True, capture_output=True, timeout=180)
                if os.path.exists(pdf_path):
                    pdf_done = True
            except Exception:
                pass
            break
    # 兜底：python -m cairosvg（若环境装了）
    if not png_done:
        try:
            subprocess.run([sys.executable, "-m", "cairosvg", svg_path, "-o", png_path],
                           check=True, capture_output=True, timeout=180)
            if os.path.exists(png_path):
                png_done = True
                used_tool = "cairosvg"
        except Exception:
            pass
    if png_done:
        w, h = png_size(png_path)
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": w, "height_px": h, "dpi": dpi,
            "color_space": "RGB", "font_check": "rasterized",
            "tool": used_tool, "status": "ok",
        })
    else:
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": None, "height_px": None, "dpi": dpi,
            "status": "failed",
            "reason": "无可用导出器（rsvg-convert/inkscape/magick/convert/cairosvg 均不可用）",
        })
    if pdf_done:
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf",
            "width_px": None, "height_px": None, "dpi": dpi,
            "color_space": "RGB", "font_check": "rasterized",
            "tool": used_tool, "status": "ok",
        })
    else:
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf",
            "width_px": None, "height_px": None, "dpi": dpi,
            "status": "failed",
            "reason": "PDF 导出失败或导出器不支持 PDF",
        })
    return records


# ---------------------------------------------------------------------------
# 结果骨架 / 校验 / 合并
# ---------------------------------------------------------------------------

_SCHEMA_TYPES = {
    "string": "", "str": "", "text": "",
    "array": [], "list": [],
    "object": {}, "dict": {}, "map": {},
    "number": None, "float": None, "integer": None, "int": None,
    "boolean": None, "bool": None,
}


def _coerce_contract_value(v):
    """把 output_contract 中的类型占位符（'string'/'array'…）转成真实空值，
    真实内容（list/dict）原样保留，避免把 schema 描述当结果值回填。"""
    if isinstance(v, str):
        return _SCHEMA_TYPES.get(v.lower(), v)
    if isinstance(v, list):
        return [_coerce_contract_value(x) for x in v]
    if isinstance(v, dict):
        return {k: _coerce_contract_value(x) for k, x in v.items()}
    return v


def make_skeleton(summary, started_at):
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "plot_type": summary.get("plot_type"),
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
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "先落盘 partial 骨架，后续只做增量改进"}],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", [])},
    }
    # 回填 output_contract 的全部字段（类型占位符转为真实空值）
    contract = summary.get("output_contract")
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in res:
                res[k] = _coerce_contract_value(v)
    return res


def merge_output_contract(res, contract):
    """确保 result.json 含 output_contract 全部键，未知键保留真实值/缺省。"""
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in res:
                res[k] = _coerce_contract_value(v)
    return res


def validate_result(result_path, output_dir):
    issues = []
    warnings = []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不可解析"], warnings
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in res:
            issues.append("result.json 缺少必填字段: %s" % k)
    if res.get("status") == "complete":
        primaries = res.get("primary_outputs") or []
        if not primaries:
            issues.append("status=complete 但 primary_outputs 为空")
        for p in primaries:
            fp = os.path.join(output_dir, p.get("path", ""))
            if not os.path.exists(fp):
                issues.append("主产物不存在: %s" % p.get("path"))
                continue
            if p.get("path", "").lower().endswith(".svg"):
                inv = svg_inventory(fp)
                if not inv.get("ok"):
                    issues.append("SVG 无法解析: %s (%s)" % (p["path"], inv.get("error")))
            elif p.get("path", "").lower().endswith(".png"):
                w, h = png_size(fp)
                if w is None:
                    issues.append("PNG 头部非法: %s" % p["path"])
    # 证据溯源
    for ev in res.get("evidence_map", []):
        if not ev.get("locator"):
            issues.append("evidence_map 缺 locator: %s" % ev.get("id"))
        if not ev.get("quote"):
            issues.append("evidence_map 缺 quote: %s" % ev.get("id"))
    # 导出件状态
    for rec in res.get("export_files", []):
        if rec.get("status") == "failed" and rec.get("path"):
            warnings.append("导出件未生成（已如实标注）: %s" % rec.get("path"))
    return issues, warnings


def register_artifacts(res, output_dir, work_dir):
    """把输出目录中真实生成的 SVG/PNG/PDF 登记进 result.json 各产物字段。"""
    output_dir = os.path.abspath(output_dir)
    artifacts = []
    for ext in (".svg", ".png", ".pdf"):
        if not os.path.isdir(output_dir):
            break
        for name in sorted(os.listdir(output_dir)):
            if name.lower().endswith(ext):
                artifacts.append((ext, name))
    if not artifacts:
        return res
    res["primary_outputs"] = []
    res["editable_source_files"] = []
    for ext, name in artifacts:
        kind = ext.lstrip(".")
        res["primary_outputs"].append({"path": name, "kind": kind})
        if kind == "svg":
            res["editable_source_files"].append({
                "path": name, "kind": "svg", "layers": True, "editable_text": True,
                "note": "分层可编辑；图元经 data-evidence-id / data-source-ref 溯源",
            })
    # 导出件来自 export_records.json（含真实宽高/工具/状态）
    rec_path = os.path.join(work_dir, "export_records.json")
    rec = load_json(rec_path) if os.path.exists(rec_path) else None
    if isinstance(rec, dict) and isinstance(rec.get("records"), list):
        res["export_files"] = rec["records"]
    else:
        res["export_files"] = []
    return res


def merge_result(result_path, evidence_path, spec_path, work_dir):
    """把 evidence_map / spec 的溯源信息与产物清单合并进 result.json，并计算 status。"""
    res = load_json(result_path)
    if res is None:
        res = {}
    evidence = load_json(evidence_path) if evidence_path and os.path.exists(evidence_path) else None
    specs = load_json(spec_path) if spec_path and os.path.exists(spec_path) else None
    if isinstance(evidence, dict):
        emap = evidence.get("evidence_map", [])
        if emap:
            res["evidence_map"] = emap
        if evidence.get("sources"):
            res["sources"] = evidence["sources"]
    if isinstance(specs, dict):
        specs_list = specs.get("specs", [])
    else:
        specs_list = specs if isinstance(specs, list) else []
    provenance = []
    for spec in specs_list:
        for s in spec.get("series", []):
            provenance.append({
                "element": "series-%s" % s["id"], "kind": "data_series",
                "evidence_id": s.get("evidence_id", ""),
                "source_ref": s.get("source_ref", ""),
                "mapping": "label=%s, axis=%s, %d points" % (
                    s.get("label", ""), s.get("axis", "y1"), len(s.get("points", []))),
                "version": "v1", "confirmed": True,
            })
    if provenance:
        res["provenance"] = provenance
    # 登记真实产物（SVG/PNG/PDF）并计算 status
    out_dir = os.path.dirname(os.path.abspath(result_path))
    res = register_artifacts(res, out_dir, work_dir)
    primaries = res.get("primary_outputs", [])
    exist = [p for p in primaries if os.path.exists(os.path.join(out_dir, p.get("path", "")))]
    exports = res.get("export_files", [])
    all_export_ok = all(r.get("status") == "ok" for r in exports) if exports else False
    if exist and all_export_ok:
        res["status"] = "complete"
    elif exist:
        res["status"] = "partial"
    else:
        res["status"] = "failed"
    res["change_log"] = res.get("change_log", []) + [{
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map=%d, provenance=%d" % (
            len(res.get("evidence_map", [])), len(res.get("provenance", [])))}]
    save_json(result_path, res)
    return res
