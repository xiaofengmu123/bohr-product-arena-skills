#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — battery-cycle-plotter 的实现层（仅 Python 标准库）。

职责：
  1) 输入发现与容错读取（case.json / task.md / 数据表）
  2) 表格解析：CSV / TSV / JSON / xlsx（zipfile+xml 实现，无需第三方库）
  3) 电池列语义识别（圈次/电压/容量/比容量/库仑效率/倍率/时间）
  4) 纯标准库 SVG 折线图渲染（单/双 Y 轴、图例、刻度、溯源属性）
  5) result.json 契约构造、增量合并与自检
  6) 时间预算与早落盘的 checkpoint 状态机

所有函数不抛出致命异常：失败一律返回 (None, 错误说明) 或写入 errors/degradations。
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
import zipfile
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------------------
# 0. 通用工具
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def now_ts():
    return time.time()


def load_json_safe(path):
    """读取 JSON，容错 BOM / 坏编码 / 坏 JSON。返回 (obj, err)。"""
    try:
        raw = open(path, "rb").read()
    except Exception as e:  # noqa: BLE001
        return None, "无法读取 %s: %s" % (path, e)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return json.loads(raw.decode(enc)), None
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            last = str(e)
    return None, "JSON 解析失败 %s: %s" % (path, last)


def read_text_safe(path):
    """读取文本，容错 BOM / 坏编码。返回 (text, note)。note 非空表示降级。"""
    try:
        raw = open(path, "rb").read()
    except Exception as e:  # noqa: BLE001
        return None, "无法读取 %s: %s" % (path, e)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), ("" if enc == "utf-8" else "编码降级: %s" % enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "编码不可识别，按 latin-1 容错"


def save_json(path, obj):
    """原子写 JSON（先写临时文件再替换）。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def load_state(work_dir):
    path = os.path.join(work_dir, "state.json")
    if not os.path.exists(path):
        return {"started_at": now_iso(), "checkpoints": [], "stages": {},
                "budget": {"seconds": 900, "requests": 64},
                "requests_used": 0, "elapsed_seconds": 0}
    obj, _ = load_json_safe(path)
    return obj if isinstance(obj, dict) else {}


def touch_state(work_dir, stage, detail="", requests_used=None, elapsed_seconds=None):
    """在 /app/work/state.json 记录阶段 checkpoint，供断点续跑与预算看护。"""
    os.makedirs(work_dir, exist_ok=True)
    st = load_state(work_dir)
    st.setdefault("started_at", now_iso())
    st.setdefault("stages", {})
    st.setdefault("checkpoints", [])
    st["stages"][stage] = {"status": "done", "at": now_iso(), "detail": detail}
    st["checkpoints"].append({"at": now_iso(), "stage": stage, "detail": detail})
    if requests_used is not None:
        st["requests_used"] = int(requests_used)
    if elapsed_seconds is not None:
        st["elapsed_seconds"] = float(elapsed_seconds)
    st["updated_at"] = now_iso()
    save_json(os.path.join(work_dir, "state.json"), st)
    return st


def budget_summary(work_dir, started_ts=None):
    """根据 state.json 的 started_at 计算真实已用时间与剩余预算。"""
    st = load_state(work_dir)
    if started_ts is None:
        try:
            started_ts = datetime.fromisoformat(st.get("started_at", "")).timestamp()
        except (ValueError, TypeError):
            started_ts = time.time()
    elapsed = max(0.0, time.time() - started_ts)
    req_used = int(st.get("requests_used", 0))
    sec_budget = int(st.get("budget", {}).get("seconds", 900))
    req_budget = int(st.get("budget", {}).get("requests", 64))
    return {
        "elapsed_seconds": round(elapsed, 1),
        "requests_used": req_used,
        "budget_seconds": sec_budget,
        "budget_requests": req_budget,
        "stages_done": sorted(st.get("stages", {}).keys()),
        "remaining_seconds": max(0, sec_budget - int(elapsed)),
        "remaining_requests": max(0, req_budget - req_used),
    }


# --------------------------------------------------------------------------
# 1. 输入发现
# --------------------------------------------------------------------------

DATA_EXTS = {".csv", ".tsv", ".txt", ".dat", ".json", ".xlsx", ".xlsm", ".xls"}
MAX_FILE_BYTES = 8 * 1024 * 1024  # 单文件 8MB 上限，超限跳过并记录


def discover_inputs(input_dir):
    """扫描输入目录。返回 (case_path, task_path, materials, warnings)。"""
    case_path, task_path, materials, warnings = None, None, [], []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                case_path = full
            elif low == "task.md":
                task_path = full
            elif os.path.splitext(low)[1] in DATA_EXTS:
                try:
                    if os.path.getsize(full) > MAX_FILE_BYTES:
                        warnings.append("文件超限跳过(%dMB): %s" % (MAX_FILE_BYTES // (1024 * 1024), full))
                        continue
                except OSError as e:
                    warnings.append("无法读文件大小 %s: %s" % (full, e))
                    continue
                materials.append(full)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """读取 case.json 与 task.md，返回摘要（含 case_id 与 output_contract）。"""
    summary = {"case_id": "unknown", "case_keys": [], "task_keys": [],
               "output_contract": {}, "warnings": []}
    if case_path and os.path.exists(case_path):
        obj, err = load_json_safe(case_path)
        if err:
            summary["warnings"].append("case.json 不可解析: %s" % err)
        elif isinstance(obj, dict):
            summary["case_id"] = obj.get("case_id") or obj.get("id") or obj.get("caseId") or "unknown"
            summary["case_keys"] = sorted(obj.keys())
            summary["output_contract"] = discover_contract(obj)
        else:
            summary["warnings"].append("case.json 不是对象，无法读取契约")
    if task_path and os.path.exists(task_path):
        text, note = read_text_safe(task_path)
        if text is not None:
            summary["task_keys"] = _task_keywords(text)
            if note:
                summary["warnings"].append("task.md %s" % note)
    return summary


def _task_keywords(text):
    """从 task.md 提取与绘图类型相关的关键词，供 plot_type 推断。"""
    keys = []
    low = text.lower()
    for kw in ("charge", "discharge", "充放电", "cycle", "循环", "coulombic",
               "efficiency", "库仑效率", "rate", "倍率", "capacity", "容量", "voltage", "电压"):
        if kw.lower() in low:
            keys.append(kw)
    return keys


def discover_contract(case):
    """从 case.json 提取 output_contract：保留题目要求的所有键，不改名不删除。"""
    contract = {}
    if not isinstance(case, dict):
        return contract
    oc = case.get("output_contract")
    if isinstance(oc, dict):
        contract.update(oc)
    elif isinstance(oc, list):
        for k in oc:
            if isinstance(k, str):
                contract.setdefault(k, None)
    # 兼容把契约字段平铺在顶层的情况
    for k in ("editable_source_files", "export_files", "provenance",
              "primary_outputs", "output_files", "required_files", "sources",
              "uncertainty", "change_log", "pending_human"):
        if k in case and k not in contract:
            contract[k] = case[k]
    return contract


# --------------------------------------------------------------------------
# 2. 结果骨架（前 3 分钟必须落盘一版）
# --------------------------------------------------------------------------

def empty_series():
    return []


def make_skeleton(summary, started_at):
    """构造合法 partial 结果：包含题目契约全字段 + 溯源/预算增补字段。"""
    contract = summary.get("output_contract") or {}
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
             "detail": "先落盘 partial 骨架；后续阶段仅增量改进"}
        ],
        "runtime": {"started_at": started_at, "finished_at": None,
                    "case_keys": summary.get("case_keys", []),
                    "task_keys": summary.get("task_keys", []),
                    "budget": {"seconds": 900, "requests": 64}},
    }
    # 回填 case.json 声明的输出契约键（缺省给 [] 或 null，不静默删除未知键）
    for k, default in contract.items():
        if k not in res:
            if isinstance(default, list):
                res[k] = []
            elif isinstance(default, dict):
                res[k] = {}
            else:
                res[k] = None
    return res


# --------------------------------------------------------------------------
# 3. 表格解析（CSV / TSV / JSON / xlsx）
# --------------------------------------------------------------------------

XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _q(tag):
    return "{%s}%s" % (XLSX_NS, tag)


def _col_index(ref):
    letters = "".join(ch for ch in (ref or "") if ch.isalpha())
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n - 1


def read_xlsx(path):
    """用 zipfile + ElementTree 读 xlsx 首个工作表，返回 (headers, rows, note)。"""
    try:
        z = zipfile.ZipFile(path)
    except Exception as e:  # noqa: BLE001
        return [], [], "xlsx 打开失败: %s" % e
    try:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter(_q("si")):
                shared.append("".join(t.text or "" for t in si.iter(_q("t"))))
        sheets = sorted(n for n in z.namelist()
                        if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not sheets:
            return [], [], "xlsx 中未找到工作表"
        root = ET.fromstring(z.read(sheets[0]))
        rows = []
        for row in root.iter(_q("row")):
            cells = {}
            for c in row.iter(_q("c")):
                ref = c.get("r", "")
                t = c.get("t", "")
                v = c.find(_q("v"))
                val = ""
                if t == "s":
                    if v is not None and v.text is not None:
                        i = int(float(v.text))
                        val = shared[i] if 0 <= i < len(shared) else ""
                elif t == "inlineStr":
                    is_t = c.find(_q("is") + "/" + _q("t"))
                    val = is_t.text if is_t is not None and is_t.text else ""
                elif t == "b":
                    val = ("TRUE" if (v is not None and v.text == "1") else "FALSE")
                elif v is not None and v.text is not None:
                    val = v.text
                else:
                    val = ""
                cells[_col_index(ref)] = val
            if cells:
                ncol = max(cells) + 1
                rows.append([cells.get(i, "") for i in range(ncol)])
        if not rows:
            return [], [], "xlsx 工作表为空"
        headers = [str(x).strip() for x in rows[0]]
        return headers, rows[1:], ""
    except Exception as e:  # noqa: BLE001
        return [], [], "xlsx 解析失败: %s" % e
    finally:
        z.close()


def read_delimited(path):
    """读 CSV/TSV/分隔文本。自动嗅探分隔符，返回 (headers, rows, note)。"""
    text, note = read_text_safe(path)
    if text is None:
        return [], [], note
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t| ")
        delim = dialect.delimiter
    except Exception:  # noqa: BLE001
        delim = "\t" if "\t" in sample else ("," if "," in sample else None)
    if not delim:
        return [], [], "无法识别分隔符"
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [r for r in reader if any(str(x).strip() for x in r)]
    except Exception as e:  # noqa: BLE001
        return [], [], "CSV 解析失败: %s" % e
    if not rows:
        return [], [], "文件无有效行"
    headers = [str(x).strip() for x in rows[0]]
    note = (note + ";" if note else "") + "delimiter=%r" % delim
    return headers, rows[1:], note


def read_json_table(path):
    """读 JSON 表格（列表/列式/嵌套 data）。返回 (headers, rows, note)。"""
    obj, err = load_json_safe(path)
    if err:
        return [], [], err
    records = None
    note = ""
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        records = obj
    elif isinstance(obj, dict):
        for k in ("data", "rows", "records", "samples", "points"):
            v = obj.get(k)
            if isinstance(v, list) and v and isinstance(v[0], dict):
                records = v
                note = "嵌套键: %s" % k
                break
        if records is None and isinstance(obj.get("columns"), list):
            cols = obj["columns"]
            data = obj.get("data")
            if isinstance(data, list) and isinstance(data[0], list):
                records = [dict(zip(cols, row)) for row in data]
                note = "列式转置"
    if not records:
        return [], [], "JSON 中未找到可识别的记录表"
    # 稳定列顺序：首个记录键序 + 后续新键
    headers = []
    for r in records:
        for k in r.keys():
            if k not in headers:
                headers.append(k)
    rows = [[r.get(h, "") for h in headers] for r in records]
    return [str(h) for h in headers], rows, note


def load_table(path):
    low = path.lower()
    if low.endswith(".xlsx") or low.endswith(".xlsm"):
        return read_xlsx(path)
    if low.endswith(".json"):
        return read_json_table(path)
    return read_delimited(path)


# --------------------------------------------------------------------------
# 4. 电池列语义识别
# --------------------------------------------------------------------------

# 顺序即优先级：specific_capacity 在 capacity 之前，ce 独立，voltage/current 精确
ROLE_PATTERNS = [
    ("specific_capacity", [r"specific.{0,6}cap", r"比容量", r"specific.?capacity",
                            r"mah.{0,3}g", r"m?ah\.?g"]),
    ("capacity", [r"capacit", r"容量", r"\bcap\b", r"\bmah\b", r"\bah\b", r"dis.?cap", r"chg.?cap"]),
    ("ce", [r"coulomb", r"efficienc", r"\bce\b", r"库仑效率", r"效率"]),
    ("voltage", [r"voltage", r"\bvolt", r"电压", r"电势", r"\bv\b"]),
    ("current", [r"current", r"电流", r"\bcur\b", r"\ba\b"]),
    ("rate", [r"\brate\b", r"倍率", r"c[-_ ]?rate", r"c\.rate", r"电流密度"]),
    ("cycle", [r"cycle", r"圈数", r"圈次", r"循环", r"\bcyc\b"]),
    ("time", [r"time", r"时间", r"test.?time", r"step.?time"]),
    ("energy", [r"energy", r"能量", r"\bwh\b"]),
]

# 常见单位后缀，用于从表头推断单位（mAh/g 需在 mAh 之前匹配）
UNIT_HINTS = [
    (r"mah/g|m?ah\.?g|mah.?g", "mAh g⁻¹"), (r"mah", "mAh"), (r"\bah\b", "Ah"),
    (r"\bwh\b", "Wh"), (r"\bvolt|\bv\b", "V"), (r"\bcurrent|\ba\b", "A"),
    (r"percent|%|pct", "%"),
]


def _norm_header(h):
    return re.sub(r"[\s_\-\(\)\[\]（）/]+", " ", str(h)).strip().lower()


def detect_column_roles(headers, sample_rows=None):
    """返回 {role: [列索引...]} 与 {role: 置信度说明}。逐列扫描，最多匹配一次。"""
    roles, notes = {}, {}
    used = set()
    for idx, h in enumerate(headers):
        nh = _norm_header(h)
        if not nh:
            continue
        for role, pats in ROLE_PATTERNS:
            if role in roles:  # 每类只取首个命中，避免歧义
                continue
            if any(re.search(p, nh) for p in pats):
                roles.setdefault(role, []).append(idx)
                notes[role] = "表头 %r → %s（自动识别，需确认）" % (h, role)
                used.add(idx)
                break
    return roles, notes


def infer_units(headers, roles):
    units = {}
    for role, idxs in roles.items():
        if not idxs:
            continue
        h = headers[idxs[0]]
        nh = " ".join(re.findall(r"[A-Za-z0-9.%\-/]+|[\u4e00-\u9fff]", h))
        for pat, unit in UNIT_HINTS:
            if re.search(pat, nh, re.IGNORECASE):
                units[role] = unit
                break
    return units


def infer_plot_type(roles, task_keys):
    """按列语义 + 任务关键词推断 plot_type；只作草案，agent 必须确认。

    关键判别依据：CE 是圈级汇总指标（cycle_performance 强信号）；电压 vs 容量
    且无 CE 是充放电曲线形态。倍率列优先判 rate_capability。
    """
    keys = set(task_keys or [])

    def has(*kws):
        return any(k in keys for k in kws)

    has_rate = "rate" in roles
    has_cap = "capacity" in roles or "specific_capacity" in roles
    has_ce = "ce" in roles
    has_voltage = "voltage" in roles
    has_cycle = "cycle" in roles
    if has_rate and has_cap:
        return "rate_capability"
    if has_ce:
        return "cycle_performance"
    if has_voltage and has_cap:
        if has("charge", "discharge", "充放电", "电压"):
            return "charge_discharge"
        if has("循环", "cycle", "库仑", "ce", "efficiency"):
            return "cycle_performance"
        return "charge_discharge"
    if has_cycle and has_cap:
        return "cycle_performance"
    if has("rate", "倍率"):
        return "rate_capability"
    if has("charge", "discharge", "充放电"):
        return "charge_discharge"
    return "cycle_performance"


def _to_number(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "").replace("，", "")
    if s == "" or s.lower() in ("nan", "null", "none", "n/a", "na", "-", "—"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def numeric_column(rows, idx):
    vals = []
    for r in rows:
        if idx < len(r):
            n = _to_number(r[idx])
            if n is not None:
                vals.append(n)
    return vals


# --------------------------------------------------------------------------
# 5. plot_spec 草案与数据预览
# --------------------------------------------------------------------------

ROLE_LABELS = {
    "specific_capacity": "Specific capacity", "capacity": "Capacity",
    "ce": "Coulombic efficiency", "voltage": "Voltage", "current": "Current",
    "rate": "C-rate", "cycle": "Cycle number", "time": "Time",
}


def build_draft_spec(case_id, headers, rows, roles, units, plot_type, source_file):
    """extract 阶段生成可编辑的 plot_spec 草案（按 plot_type 给初始 series，供确认）。"""
    series, notes = [], []

    def col_series(role, axis, xcol_idx=None):
        idx = roles[role][0]
        vals = numeric_column(rows, idx)
        s = {"id": "auto_%s" % role, "label": ROLE_LABELS.get(role, role),
             "axis": axis, "x": list(range(1, len(vals) + 1)), "y": vals,
             "marker": "o", "line": "solid", "color": None,
             "source": {"file": os.path.basename(source_file),
                        "columns": {"x": "row_index", "y": headers[idx]},
                        "role": role},
             "auto": True}
        if xcol_idx is not None:
            xv = numeric_column(rows, xcol_idx)
            if len(xv) == len(vals):
                s["x"] = xv
                s["source"]["columns"]["x"] = headers[xcol_idx]
        return s

    xcycle = roles.get("cycle", [None])[0]
    if plot_type == "cycle_performance":
        for role, axis in (("specific_capacity", "left"), ("capacity", "left"), ("ce", "right")):
            if role in roles:
                series.append(col_series(role, axis, xcycle))
    elif plot_type == "rate_capability":
        for role in ("specific_capacity", "capacity"):
            if role in roles:
                series.append(col_series(role, "left", xcycle))
        if "rate" in roles:
            notes.append("存在倍率列，建议按 Rate 分组并在图例标注各 C-rate")
    elif plot_type == "charge_discharge":
        if "voltage" in roles and ("capacity" in roles or "specific_capacity" in roles):
            cap_role = "specific_capacity" if "specific_capacity" in roles else "capacity"
            cap_idx, v_idx = roles[cap_role][0], roles["voltage"][0]
            caps, volts = numeric_column(rows, cap_idx), numeric_column(rows, v_idx)
            series.append({"id": "auto_cd", "label": "Voltage vs capacity",
                           "axis": "left", "x": caps, "y": volts,
                           "marker": "o", "line": "solid", "color": None,
                           "source": {"file": os.path.basename(source_file),
                                      "columns": {"x": headers[cap_idx], "y": headers[v_idx]},
                                      "role": "charge_discharge"},
                           "auto": True})
            notes.append("充放电曲线如需按圈次分组，请在 series 中逐圈拆分并标注 charge/discharge")
    else:
        for role, axis in (("specific_capacity", "left"), ("capacity", "left"), ("ce", "right")):
            if role in roles:
                series.append(col_series(role, axis, xcycle))

    # 轴标签与单位按 plot_type 初始化
    cap_unit = units.get("specific_capacity", units.get("capacity", ""))
    if plot_type == "charge_discharge":
        axes = {"x": {"label": "Specific capacity", "unit": cap_unit, "scale": "linear"},
                "y_left": {"label": "Voltage", "unit": units.get("voltage", "V"), "scale": "linear"},
                "y_right": {"label": "", "unit": "", "scale": "linear"}}
    elif plot_type == "rate_capability":
        axes = {"x": {"label": "Cycle number", "unit": "", "scale": "linear"},
                "y_left": {"label": "Specific capacity", "unit": cap_unit, "scale": "linear"},
                "y_right": {"label": "", "unit": "", "scale": "linear"}}
    else:
        axes = {"x": {"label": "Cycle number", "unit": "", "scale": "linear"},
                "y_left": {"label": "Specific capacity", "unit": cap_unit, "scale": "linear"},
                "y_right": {"label": "Coulombic efficiency", "unit": units.get("ce", "%"), "scale": "linear"}}

    return {
        "case_id": case_id,
        "plot_type": plot_type,
        "title": "",
        "fig_size": {"width": 900, "height": 560},
        "axes": axes,
        "series": series,
        "legend": {"show": True, "position": "upper-right"},
        "source_file": os.path.basename(source_file),
        "data_preview": {"headers": headers, "rows": rows[:40]},
        "notes": notes,
    }


def extraction_report(input_dir, materials, summary):
    report = {"case": summary, "materials": [], "warnings": []}
    for m in materials:
        item = {"path": m, "rel": os.path.relpath(m, input_dir),
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0,
                "ext": os.path.splitext(m)[1].lower()}
        headers, rows, note = load_table(m)
        item["headers"] = headers
        item["n_rows"] = len(rows)
        item["note"] = note
        roles, rnotes = detect_column_roles(headers, rows)
        item["detected_roles"] = {k: [headers[i] for i in v] for k, v in roles.items()}
        item["role_notes"] = rnotes
        item["units"] = infer_units(headers, roles)
        item["plot_type_guess"] = infer_plot_type(roles, summary.get("task_keys", []))
        item["preview_rows"] = rows[:10]
        if note:
            report["warnings"].append("%s: %s" % (os.path.basename(m), note))
        report["materials"].append(item)
    return report


# --------------------------------------------------------------------------
# 6. 纯标准库 SVG 折线图渲染
# --------------------------------------------------------------------------

DEFAULT_COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
                  "#8c564b", "#e377c2", "#17becf", "#7f7f7f", "#bcbd22"]
MARKER_SHAPES = {
    "o": "circle", "s": "square", "^": "triangle", "v": "triangle-down",
    "d": "diamond", "x": "cross", "+": "plus", "none": None,
}


def _xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _nice_ticks(lo, hi, target=6):
    if lo == hi:
        lo, hi = lo - 1.0, hi + 1.0
    if lo > hi:
        lo, hi = hi, lo
    span = hi - lo
    if span == 0 or not math.isfinite(span):
        return [lo]
    step = 10 ** math.floor(math.log10(span / max(target, 1)))
    err = span / max(target, 1) / step
    if err >= 7.5:
        step *= 10
    elif err >= 3.5:
        step *= 5
    elif err >= 1.5:
        step *= 2
    ticks, v = [], math.ceil(lo / step) * step
    while v <= hi + step * 1e-9:
        if abs(v) < step * 1e-9:
            v = 0.0
        ticks.append(v)
        v += step
    return ticks


def _fmt_tick(v, step):
    if step >= 1:
        return "%d" % int(round(v))
    nd = max(0, int(math.ceil(-math.log10(step))))
    return ("%%.%df" % nd % v).rstrip("0").rstrip(".") or "0"


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _data_limits(spec):
    xs, yl, yr = [], [], []
    for s in spec.get("series", []):
        for x in s.get("x", []):
            n = _num(x)
            if n is not None:
                xs.append(n)
        for y in s.get("y", []):
            n = _num(y)
            if n is not None:
                (yr if s.get("axis") == "right" else yl).append(n)
    def lim(vals, key, default):
        if vals:
            lo, hi = min(vals), max(vals)
            pad = (hi - lo) * 0.05 if hi != lo else (abs(hi) * 0.05 or 1.0)
            return lo - pad, hi + pad
        return key.get("min"), key.get("max")
    ax = spec.get("axes", {})
    xlo, xhi = lim(xs, ax.get("x", {}), (0.0, 1.0))
    ylo_l, yhi_l = lim(yl, ax.get("y_left", {}), (0.0, 1.0))
    ylo_r, yhi_r = lim(yr, ax.get("y_right", {}), (0.0, 1.0))
    for key, lo, hi in (("x", xlo, xhi), ("y_left", ylo_l, yhi_l), ("y_right", ylo_r, yhi_r)):
        a = ax.get(key, {})
        if a.get("min") is not None:
            lo = float(a["min"])
        if a.get("max") is not None:
            hi = float(a["max"])
        if key == "x":
            xlo, xhi = lo, hi
        elif key == "y_left":
            ylo_l, yhi_l = lo, hi
        else:
            ylo_r, yhi_r = lo, hi
    if xlo is None or xhi is None or xlo == xhi:
        xlo, xhi = 0.0, 1.0
    if ylo_l is None or yhi_l is None or ylo_l == yhi_l:
        ylo_l, yhi_l = 0.0, 1.0
    if ylo_r is None or yhi_r is None or ylo_r == yhi_r:
        ylo_r, yhi_r = 0.0, 1.0
    return (xlo, xhi), (ylo_l, yhi_l), (ylo_r, yhi_r)


def render_line_plot(spec):
    """把 plot_spec.json 渲染为分层可编辑 SVG（文本用 <text>，图元带溯源属性）。"""
    W = int(spec.get("fig_size", {}).get("width", 900) or 900)
    H = int(spec.get("fig_size", {}).get("height", 560) or 560)
    ax = spec.get("axes", {})
    series = spec.get("series", [])
    dual = bool((ax.get("y_right") or {}).get("label")) or any(
        s.get("axis") == "right" for s in series)
    ml, mr, mt, mb = 82, (82 if dual else 56), 66, 66
    pw, ph = W - ml - mr, H - mt - mb
    (xlo, xhi), (ylo_l, yhi_l), (ylo_r, yhi_r) = _data_limits(spec)

    def xmap(v):
        return ml + (v - xlo) / (xhi - xlo) * pw

    def ymap(v, side):
        lo, hi = (ylo_l, yhi_l) if side != "right" else (ylo_r, yhi_r)
        return mt + ph - (v - lo) / (hi - lo) * ph

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="DejaVu Sans, Arial, sans-serif">' % (W, H, W, H))
    parts.append('<g id="plot-background"><rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/></g>' % (W, H))

    # 网格
    g = ['<g id="grid" stroke="#e6e6e6" stroke-width="1">']
    for t in _nice_ticks(xlo, xhi):
        g.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (xmap(t), mt, xmap(t), mt + ph))
    for t in _nice_ticks(ylo_l, yhi_l):
        g.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (ml, ymap(t, "left"), ml + pw, ymap(t, "left")))
    g.append('</g>')
    parts.append("".join(g))

    # 轴框
    parts.append('<g id="axes" stroke="#000000" stroke-width="1.2" fill="none">'
                 '<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                 '<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (ml, mt + ph, ml + pw, mt + ph, ml, mt, ml, mt + ph))
    if dual:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (ml + pw, mt, ml + pw, mt + ph))
    parts.append('</g>')

    # 刻度与刻度标签
    parts.append('<g id="ticks" stroke="#000000" stroke-width="1">')
    xts = _nice_ticks(xlo, xhi)
    xstep = xts[1] - xts[0] if len(xts) > 1 else 1.0
    for t in xts:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (xmap(t), mt + ph, xmap(t), mt + ph + 5))
        parts.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-size="11" fill="#000000">%s</text>'
                     % (xmap(t), mt + ph + 20, _xml_escape(_fmt_tick(t, xstep))))
    yts = _nice_ticks(ylo_l, yhi_l)
    ystep = yts[1] - yts[0] if len(yts) > 1 else 1.0
    for t in yts:
        parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (ml - 5, ymap(t, "left"), ml, ymap(t, "left")))
        parts.append('<text x="%.2f" y="%.2f" text-anchor="end" font-size="11" fill="#000000">%s</text>'
                     % (ml - 8, ymap(t, "left") + 4, _xml_escape(_fmt_tick(t, ystep))))
    if dual:
        yts_r = _nice_ticks(ylo_r, yhi_r)
        ystep_r = yts_r[1] - yts_r[0] if len(yts_r) > 1 else 1.0
        for t in yts_r:
            parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>' % (ml + pw, ymap(t, "right"), ml + pw + 5, ymap(t, "right")))
            parts.append('<text x="%.2f" y="%.2f" text-anchor="start" font-size="11" fill="#000000">%s</text>'
                         % (ml + pw + 8, ymap(t, "right") + 4, _xml_escape(_fmt_tick(t, ystep_r))))
    parts.append('</g>')

    # 数据序列（每个序列一个 <g>，带溯源属性）
    colors = list(spec.get("colors", [])) + DEFAULT_COLORS
    for i, s in enumerate(series):
        xs = [_num(x) for x in s.get("x", [])]
        ys = [_num(y) for y in s.get("y", [])]
        pts = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
        if not pts:
            continue
        side = s.get("axis", "left")
        color = s.get("color") or colors[i % len(colors)]
        marker = s.get("marker", "o")
        line_style = s.get("line", "solid")
        dash = {"dashed": "6,4", "dotted": "2,3", "dashdot": "6,3,2,3"}.get(line_style, None)
        ev = s.get("evidence_id", "") or ("ev_%03d" % (i + 1))
        src = s.get("source", {}).get("file", "")
        g = ['<g id="series-%s" data-evidence-id="%s" data-source-ref="%s" stroke="%s" fill="%s">'
             % (_xml_escape(s.get("id", i)), _xml_escape(ev), _xml_escape(src), color, color)]
        pts = sorted(pts)
        px = [xmap(x) for x, _ in pts]
        py = [ymap(y, side) for _, y in pts]
        if len(pts) > 1 and s.get("line") != "none":
            path = "M" + " L".join("%.2f,%.2f" % (px[j], py[j]) for j in range(len(px)))
            dattr = ' stroke-dasharray="%s"' % dash if dash else ""
            g.append('<path d="%s" fill="none" stroke-width="1.6"%s/>' % (path, dattr))
        shape = MARKER_SHAPES.get(marker, "circle")
        if shape is not None and s.get("marker") != "none":
            for j in range(len(px)):
                g.append('<%s cx="%.2f" cy="%.2f" r="3" stroke="%s" stroke-width="1" fill="%s"/>'
                         % (shape, px[j], py[j], color, color if shape == "circle" else "#ffffff"))
        g.append('</g>')
        parts.append("".join(g))

    # 图例（由 series 列表驱动，与数据同源）
    if spec.get("legend", {}).get("show", bool(series)):
        pos = spec.get("legend", {}).get("position", "upper-right")
        lx = ml + pw - 10 if "right" in pos else ml + 10
        ly = mt + 10 if "upper" in pos else mt + ph - 10 - 18 * len(series)
        leg = ['<g id="legend" font-size="11" fill="#000000">']
        for i, s in enumerate(series):
            color = s.get("color") or colors[i % len(colors)]
            marker = s.get("marker", "o")
            shape = MARKER_SHAPES.get(marker, "circle")
            yy = ly + i * 18
            leg.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" stroke-width="1.6"/>'
                       % (lx, yy, lx + 18, yy, color))
            if shape is not None and marker != "none":
                leg.append('<%s cx="%.2f" cy="%.2f" r="3" stroke="%s" stroke-width="1" fill="%s"/>'
                           % (shape, lx + 9, yy, color, color if shape == "circle" else "#ffffff"))
            leg.append('<text x="%.2f" y="%.2f" font-size="11">%s</text>'
                       % (lx + 24, yy + 4, _xml_escape(s.get("label", s.get("id", "s%d" % i)))))
        leg.append('</g>')
        parts.append("".join(leg))

    # 轴标签与标题
    xa = ax.get("x", {})
    xlabel = xa.get("label", "")
    xunit = xa.get("unit", "")
    xlab = xlabel + ((" (%s)" % xunit) if xunit else "")
    parts.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-size="13" font-weight="bold">%s</text>'
                 % (ml + pw / 2, H - 16, _xml_escape(xlab)))
    yla = ax.get("y_left", {})
    ylab = yla.get("label", "")
    yunit = yla.get("unit", "")
    ylab_full = ylab + ((" (%s)" % yunit) if yunit else "")
    parts.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-size="13" font-weight="bold" '
                 'transform="rotate(-90,%.2f,%.2f)">%s</text>'
                 % (18, mt + ph / 2, 18, mt + ph / 2, _xml_escape(ylab_full)))
    if dual:
        yra = ax.get("y_right", {})
        yrlab = yra.get("label", "") + ((" (%s)" % yra.get("unit", "")) if yra.get("unit") else "")
        parts.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-size="13" font-weight="bold" '
                     'transform="rotate(90,%.2f,%.2f)">%s</text>'
                     % (W - 18, mt + ph / 2, W - 18, mt + ph / 2, _xml_escape(yrlab)))
    title = spec.get("title", "")
    if title:
        parts.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-size="15" font-weight="bold">%s</text>'
                     % (W / 2, 26, _xml_escape(title)))
    parts.append("</svg>")
    return "\n".join(parts)


def svg_inventory(path):
    """统计 SVG 中可编辑文本与图元，供 result.json 元数据。"""
    try:
        root = ET.parse(path).getroot()
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}
    ns = {"s": "http://www.w3.org/2000/svg"}
    texts = len(root.findall(".//s:text", ns))
    groups = len(root.findall(".//s:g", ns))
    traced = len(root.findall(".//*[@data-evidence-id]", ns))
    return {"texts": texts, "groups": groups, "traced_elements": traced}


# --------------------------------------------------------------------------
# 7. 导出 SVG -> PNG / PDF
# --------------------------------------------------------------------------

def _png_size(path):
    try:
        with open(path, "rb") as f:
            data = f.read(33)
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        import struct
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    except Exception:  # noqa: BLE001
        return None


def export_svg(svg_path, out_dir, work_dir):
    """尝试多种工具把 SVG 导出为 PNG/PDF；记录实际工具与尺寸。"""
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    target_w = 1600
    # 解析 SVG 尺寸以保持比例
    try:
        root = ET.parse(svg_path).getroot()
        vb = root.get("viewBox")
        if vb:
            _, _, vw, vh = [float(x) for x in vb.split()]
        else:
            vw = float(root.get("width", 900))
            vh = float(root.get("height", 560))
    except Exception:  # noqa: BLE001
        vw, vh = 900.0, 560.0
    target_h = int(round(target_w * vh / vw)) if vw else target_w

    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")

    tools = [
        ("rsvg-convert", ["rsvg-convert", "-w", str(target_w), "-h", str(target_h),
                          "-b", "#ffffff", svg_path, "-o", png_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=png",
                      "--export-filename=" + png_path, "--export-width=" + str(target_w)]),
        ("magick", ["magick", "-density", "300", svg_path, "-resize", "%dx%d" % (target_w, target_h), png_path]),
        ("convert", ["convert", "-density", "300", svg_path, "-resize", "%dx%d" % (target_w, target_h), png_path]),
    ]
    png_done = False
    for name, cmd in tools:
        if shutil.which(name) is None:
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if r.returncode == 0 and os.path.exists(png_path):
                sz = _png_size(png_path)
                records.append({"path": os.path.basename(png_path), "format": "png",
                                "width_px": sz[0] if sz else target_w,
                                "height_px": sz[1] if sz else target_h,
                                "dpi": 300, "color_space": "RGB",
                                "font_check": "rasterized", "tool": name,
                                "status": "ok"})
                png_done = True
                break
        except Exception as e:  # noqa: BLE001
            records.append({"path": os.path.basename(png_path), "format": "png",
                            "tool": name, "status": "failed", "reason": str(e)})
    if not png_done:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "tool": "none", "status": "failed",
                        "reason": "无可用 SVG 光栅化工具(rsvg-convert/inkscape/magick)"})

    # PDF
    pdf_tools = [
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", svg_path, "-o", pdf_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=pdf", "--export-filename=" + pdf_path]),
    ]
    pdf_done = False
    for name, cmd in pdf_tools:
        if shutil.which(name) is None:
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if r.returncode == 0 and os.path.exists(pdf_path):
                records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                                "tool": name, "status": "ok"})
                pdf_done = True
                break
        except Exception as e:  # noqa: BLE001
            records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                            "tool": name, "status": "failed", "reason": str(e)})
    if not pdf_done:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "tool": "none", "status": "failed",
                        "reason": "无可用 PDF 导出工具"})
    return records


# --------------------------------------------------------------------------
# 8. 证据 / provenance / 合并
# --------------------------------------------------------------------------

def build_evidence_map(spec, extraction):
    """由 spec.series 与抽取报告生成 evidence_map（locator + 逐字 quote）。

    证据编号按 series 顺序 ev_001.. 依次分配，与 render 写入 SVG 的
    data-evidence-id 一一对应，保证图元与证据可机器互指。
    """
    ev = []
    eid = 1
    for s in spec.get("series", []):
        src = s.get("source", {})
        fname = src.get("file", spec.get("source_file", ""))
        cols = src.get("columns", {})
        x, y = cols.get("x", ""), cols.get("y", "")
        xs, ys = s.get("x", []), s.get("y", [])
        n = max(len(xs), len(ys))
        quote_rows = []
        for i in range(min(3, n)):
            xi = xs[i] if i < len(xs) else ""
            yi = ys[i] if i < len(ys) else ""
            quote_rows.append("%s,%s" % (xi, yi))
        quote = ("%s,%s\n" % (x, y)) + "\n".join(quote_rows)
        locator = "%s#%s vs %s (n=%d)" % (fname, y, x, n)
        ev.append({
            "id": "ev_%03d" % eid,
            "claim_kind": "series",
            "claim": "曲线「%s」将 %s 对 %s 作图" % (s.get("label", ""), y, x),
            "source_ref": fname,
            "locator": locator,
            "quote": quote,
            "status": "confirmed",
            "basis": "table",
            "maps_to": ["series-%s" % s.get("id", "")],
            "notes": "数据来自表格列；单位按表头推断，需复核" if "auto" in s else "",
        })
        eid += 1
    # 表头/列语义作为额外证据
    for m in extraction.get("materials", []):
        for role, cols in m.get("detected_roles", {}).items():
            for c in cols:
                ev.append({
                    "id": "ev_%03d" % eid,
                    "claim_kind": "column",
                    "claim": "列「%s」识别为 %s" % (c, role),
                    "source_ref": os.path.basename(m["path"]),
                    "locator": "%s#column:%s" % (os.path.basename(m["path"]), c),
                    "quote": c,
                    "status": "inferred",
                    "basis": "header",
                    "maps_to": [],
                    "notes": "自动识别，需人工确认",
                })
                eid += 1
    return ev


def build_provenance(spec, evmap):
    prov = []
    ev_by_series = {}
    for e in evmap:
        for t in e.get("maps_to", []):
            ev_by_series[t] = e["id"]
    for s in spec.get("series", []):
        sid = "series-%s" % s.get("id", "")
        prov.append({
            "element": sid,
            "kind": "series",
            "evidence_id": ev_by_series.get(sid, ""),
            "source_ref": s.get("source", {}).get("file", ""),
            "mapping": "y=%s -> x=%s, axis=%s, label=%s" % (
                s.get("source", {}).get("columns", {}).get("y", ""),
                s.get("source", {}).get("columns", {}).get("x", ""),
                s.get("axis", "left"),
                s.get("label", "")),
            "version": "v1",
            "confirmed": "auto" not in s,
        })
    return prov


def build_sources(spec, extraction):
    seen, out = set(), []
    for m in extraction.get("materials", []):
        ref = os.path.basename(m["path"])
        if ref in seen:
            continue
        seen.add(ref)
        out.append({"ref": ref, "path": m["path"], "locator": "columns:%s" % ",".join(m["headers"][:12]),
                    "used_for": m.get("plot_type_guess", "plot")})
    return out


def merge_result(result_path, spec_path, work_dir):
    """把 spec + 抽取报告增量合并进 result.json，保留已有字段。"""
    res, err = load_json_safe(result_path)
    if err or not isinstance(res, dict):
        res = make_skeleton({"case_id": "unknown"}, now_iso())
    spec = {}
    if spec_path and os.path.exists(spec_path):
        spec, _ = load_json_safe(spec_path)
        if not isinstance(spec, dict):
            spec = {}
    report_path = os.path.join(work_dir, "extraction_report.json")
    extraction = {}
    if os.path.exists(report_path):
        extraction, _ = load_json_safe(report_path)
        if not isinstance(extraction, dict):
            extraction = {}
    ev = build_evidence_map(spec, extraction)
    prov = build_provenance(spec, ev)
    sources = build_sources(spec, extraction)

    res["case_id"] = spec.get("case_id") or res.get("case_id", "unknown")
    res["evidence_map"] = ev
    res["provenance"] = prov
    res["sources"] = sources
    # 回填导出记录（export 写 /app/work/export_records.json）
    export_path = os.path.join(work_dir, "export_records.json")
    if os.path.exists(export_path):
        er, _ = load_json_safe(export_path)
        if isinstance(er, dict) and isinstance(er.get("records"), list):
            res["export_files"] = er["records"]
    res.setdefault("primary_outputs", [])
    res.setdefault("editable_source_files", [])
    # 主产物 = 渲染出的 SVG
    svg_files = [f for f in (os.listdir(os.path.dirname(os.path.abspath(result_path))) if os.path.isdir(os.path.dirname(os.path.abspath(result_path))) else [])
                 if f.endswith(".svg")]
    if svg_files:
        res["primary_outputs"] = [{"path": svg_files[0], "kind": "svg"}]
        res["editable_source_files"] = [{"path": svg_files[0], "kind": "svg",
                                          "layers": True, "editable_text": True,
                                          "note": "文本为 <text> 元素，改标签无需整张重画"}]
    res.setdefault("change_log", []).append({"time": now_iso(), "action": "merge",
                                              "detail": "合并 evidence_map(%d)/provenance(%d)/sources(%d)"
                                              % (len(ev), len(prov), len(sources))})
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------
# 9. 契约校验
# --------------------------------------------------------------------------

def _file_exists(output_dir, rel):
    if not rel:
        return False
    return os.path.exists(os.path.join(output_dir, os.path.basename(rel)))


def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物可打开性。返回 (errors, warnings)。"""
    errors, warnings = [], []
    res, err = load_json_safe(result_path)
    if err:
        return ["result.json 不可解析: %s" % err], []
    if not isinstance(res, dict):
        return ["result.json 不是对象"], []
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in res:
            errors.append("缺少必需字段: %s" % k)
    if res.get("status") not in ("complete", "partial", "failed", "insufficient_evidence", "input_error"):
        errors.append("status 取值非法: %r" % res.get("status"))
    # 产物存在性
    for f in res.get("primary_outputs", []):
        if not _file_exists(output_dir, f.get("path")):
            errors.append("primary_outputs 文件缺失: %s" % f.get("path"))
    for f in res.get("editable_source_files", []):
        p = f.get("path", "")
        if not _file_exists(output_dir, p):
            errors.append("editable_source_files 缺失: %s" % p)
        elif p.endswith(".svg"):
            try:
                ET.parse(os.path.join(output_dir, os.path.basename(p)))
            except Exception as e:  # noqa: BLE001
                errors.append("SVG 不可解析 %s: %s" % (p, e))
    for f in res.get("export_files", []):
        p = f.get("path", "")
        if f.get("status") == "failed":
            warnings.append("export 失败(如实记录): %s — %s" % (p, f.get("reason", "")))
            continue
        full = os.path.join(output_dir, os.path.basename(p))
        if not os.path.exists(full):
            errors.append("export_files 缺失: %s" % p)
            continue
        if p.endswith(".png") and _png_size(full) is None:
            errors.append("PNG 损坏: %s" % p)
        if p.endswith(".pdf"):
            with open(full, "rb") as fh:
                if not fh.read(5).startswith(b"%PDF-"):
                    errors.append("PDF 损坏: %s" % p)
    # 证据溯源
    for e in res.get("evidence_map", []):
        if not e.get("locator") or not e.get("quote"):
            errors.append("evidence_map 条目缺 locator/quote: %s" % e.get("id"))
    # 诚实性：status=complete 但存在 failed export 时警告
    if res.get("status") == "complete":
        if any(f.get("status") == "failed" for f in res.get("export_files", [])):
            warnings.append("status=complete 但存在 failed export，建议改为 partial")
        if not res.get("primary_outputs"):
            errors.append("status=complete 但无主产物")
    if res.get("status") in ("partial", "failed") and not res.get("uncertainty"):
        warnings.append("partial/failed 但 uncertainty 为空，应说明局限")
    return errors, warnings


# --------------------------------------------------------------------------
# 10. 自检（selftest.py 调用）
# --------------------------------------------------------------------------

SAMPLE_CYCLE_CSV = """Cycle,Voltage(V),Current(A),Charge_Capacity(mAh),Discharge_Capacity(mAh),Coulombic_Efficiency(%)
1,3.65,0.5,158.1,150.2,95.0
2,3.65,0.5,152.0,148.9,98.0
3,3.65,0.5,150.5,147.6,98.1
4,3.65,0.5,149.1,146.3,98.1
5,3.65,0.5,148.0,145.1,98.0
"""


def self_test():
    """端到端合成案例自检，返回 (ok, messages)。"""
    import tempfile
    msgs = []
    with tempfile.TemporaryDirectory() as td:
        inp = os.path.join(td, "input")
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")
        os.makedirs(inp)
        case = {"case_id": "case-test-001",
                "output_contract": {"editable_source_files": [], "export_files": [],
                                    "provenance": [], "status": "", "sources": [],
                                    "uncertainty": [], "change_log": []}}
        save_json(os.path.join(inp, "case.json"), case)
        with open(os.path.join(inp, "cycle.csv"), "w", encoding="utf-8") as f:
            f.write(SAMPLE_CYCLE_CSV)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 循环性能作图\n")

        # scaffold
        summary = scan_cases_and_tasks(os.path.join(inp, "case.json"), os.path.join(inp, "task.md"))
        res = make_skeleton(summary, now_iso())
        save_json(os.path.join(out, "result.json"), res)
        if res.get("case_id") != "case-test-001":
            msgs.append("scaffold case_id 错误")

        # extract
        _cp, _tp, mats, warns = discover_inputs(inp)
        report = extraction_report(inp, mats, summary)
        save_json(os.path.join(work, "extraction_report.json"), report)
        if not report["materials"]:
            msgs.append("extract 未发现材料")
            return False, msgs
        m = report["materials"][0]
        roles = m.get("detected_roles", {})
        if "cycle" not in roles or ("capacity" not in roles and "ce" not in roles):
            msgs.append("列识别失败: %s" % roles)

        # render
        spec = build_draft_spec("case-test-001", m["headers"], m["preview_rows"], roles,
                                m["units"], m["plot_type_guess"], m["path"])
        # 用真实数据填充 series
        headers, rows, _note = load_table(m["path"])
        spec["series"] = []
        for role, label, axis in (("capacity", "Discharge capacity", "left"), ("ce", "CE", "right")):
            if role in roles:
                idx = roles[role][0]
                vals = numeric_column(rows, idx)
                spec["series"].append({"id": role, "label": label, "axis": axis,
                                       "x": list(range(1, len(vals) + 1)), "y": vals,
                                       "marker": "o", "line": "solid", "color": None,
                                       "source": {"file": "cycle.csv",
                                                  "columns": {"x": "Cycle", "y": headers[idx]}}})
        svg = os.path.join(out, "figure.svg")
        with open(svg, "w", encoding="utf-8") as f:
            f.write(render_line_plot(spec))
        try:
            ET.parse(svg)
        except Exception as e:  # noqa: BLE001
            msgs.append("SVG 不可解析: %s" % e)

        # merge + validate
        save_json(os.path.join(work, "plot_spec.json"), spec)
        merged = merge_result(os.path.join(out, "result.json"),
                              os.path.join(work, "plot_spec.json"), work)
        errs, warns = validate_result(os.path.join(out, "result.json"), out)
        if errs:
            msgs.append("validate 报错: %s" % errs)
        if not merged.get("evidence_map"):
            msgs.append("evidence_map 为空")

    return (not msgs), msgs
