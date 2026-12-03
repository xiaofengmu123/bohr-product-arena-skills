# -*- coding: utf-8 -*-
"""pipeline.py — battery-plot-spec 的核心引擎。

设计约束：仅依赖 Python 标准库。SVG 由内置渲染器直接生成；
SVG -> PNG/PDF 先尝试外部工具（rsvg-convert / inkscape / cairosvg），
找不到工具时用内置纯标准库光栅化兜底（几何 + 数字刻度，无文本层），不伪造产物。

关键设计取舍（与「图元内嵌坐标」型中间产物不同）：
  1. dataset.json —— 数据层：忠实保留列名/角色/单位与列式数值，不混入绘图样式。
  2. plot_spec.json —— 视图层：只按「列名 + 过滤器」引用数据，不内嵌坐标。
     渲染器在运行时把列引用解析为坐标，同 schema 数据可复用同一 spec。
  3. check —— 渲染前校验列绑定/轴量纲/图例同源，快速失败，避免产出错误图面。
  4. evidence_map —— 每个序列/数值带 locator + 逐字 quote。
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
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime, timezone

SCHEMA_VERSION = "1.0.0"
MAX_FILE_BYTES = 5_000_000          # 单材料文件读取上限
MAX_TABLE_ROWS = 60_000             # 单表存入 dataset 的行数上限（超限截断）
MAX_SERIES_POINTS = 3000            # 单系列渲染点数上限（超限均匀降采样）

MATERIAL_EXTS = {
    ".csv", ".tsv", ".txt", ".dat", ".data", ".xlsx", ".xls", ".ods",
    ".pdf", ".json", ".md", ".png", ".jpg", ".jpeg", ".svg",
}
SKIP_BASENAMES = {
    "case.json", "task.md", "task.txt", "result.json", "resources.yaml",
    "dataset.json", "plot_spec.json", "plan.json", "evidence_map.json",
}

DEFAULT_COLORS = [
    "#1f77b4", "#d62728", "#2ca02c", "#ff7f0e",
    "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
]
DASH_PATTERNS = {
    "-": None, "solid": None, "--": "6,4", "dashed": "6,4",
    ":": "2,3", "dotted": "2,3", "-.": "6,3,2,3", "dashdot": "6,3,2,3",
}

# 列角色识别（顺序敏感：先长后短、先具体后宽泛）
VOLTAGE_PAT = re.compile(r"voltage|volt|potential|电压|电位|电势", re.I)
EFF_PAT = re.compile(r"efficien|coulombic|\bce\b|库仑|效率|首效", re.I)
CURRENT_PAT = re.compile(r"current|电流|电流密度|\brate\b|倍率", re.I)
TIME_PAT = re.compile(r"time|时间|\bt\b|hour|小时", re.I)
CYCLE_PAT = re.compile(r"cycle|循环|周次|圈数|圈号|cycl", re.I)
BRANCH_PAT = re.compile(r"branch|step|status|charge.?discharge|充放电|充/放|过程|工步|类型", re.I)
SAMPLE_PAT = re.compile(r"sample|cell|battery|样品|电池|编号|材料|电芯|\bid\b", re.I)
CAP_DIS_PAT = re.compile(r"discharge|dis\.?cap|放电|脱锂|dchg|放电容量", re.I)
CAP_CHG_PAT = re.compile(r"charge|chg|充电|嵌锂|锂化|充电容量|cha\.?cap", re.I)
CAP_GEN_PAT = re.compile(r"capacity|capacit|specific|比容量|克容量|容量|mah|\bah\b|mwh", re.I)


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
    t = str(s).strip()
    if not t:
        return False
    if t.endswith("%"):
        t = t[:-1].strip()
    t = t.replace(",", "")
    try:
        float(t)
        return True
    except ValueError:
        return False


def to_float(s):
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    if t.endswith("%"):
        t = t[:-1].strip()
    t = t.replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# 输入发现与契约解析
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
            summary["output_contract"] = data.get("output_contract") or \
                data.get("output_schema") or data.get("result_contract")
    if task_path and os.path.exists(task_path):
        summary["task_text"], _enc = read_text(task_path, 200_000)
    return summary


def resolve_contract_fields(contract):
    """output_contract 可为 dict（required/fields/properties）或字段名列表。

    返回 top-level 字段名列表（去重、保序）。不深入嵌套结构，只保证顶层键齐全。
    """
    names = []
    if isinstance(contract, dict):
        for key in ("required", "required_fields", "fields", "result_fields"):
            v = contract.get(key)
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, str) and item not in names:
                        names.append(item)
                    elif isinstance(item, dict) and item.get("name"):
                        n = item["name"]
                        if n not in names:
                            names.append(n)
        props = contract.get("properties") or contract.get("schema")
        if isinstance(props, dict):
            for k in props:
                if k not in names:
                    names.append(k)
        if not names:
            for k in contract:
                if k not in ("required", "required_fields", "fields",
                             "result_fields", "properties", "schema", "type"):
                    if k not in names:
                        names.append(k)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str) and item not in names:
                names.append(item)
            elif isinstance(item, dict) and item.get("name"):
                n = item["name"]
                if n not in names:
                    names.append(n)
    return names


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
    for f in resolve_contract_fields(summary.get("output_contract")):
        if f not in res:
            res[f] = None
    return res


# --------------------------------------------------------------------------
# 表格解析（CSV/TSV/TXT/DAT + 纯标准库 XLSX）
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
    text, enc = read_text(path, MAX_FILE_BYTES)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], ",", "empty"
    delim = sniff_delimiter(lines[:10])
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [r for r in reader if any((c or "").strip() for c in r)]
    except Exception:
        rows = [[c.strip() for c in ln.split(delim)] for ln in lines]
    return rows, delim, enc


def _col_letter_to_index(ref):
    letters = re.sub(r"[^A-Za-z]", "", ref or "").upper()
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n - 1


def read_xlsx(path):
    """纯标准库读取 xlsx 第一个工作表，返回 (rows, note) 或 (None, error)。"""
    try:
        z = zipfile.ZipFile(path)
    except Exception as e:
        return None, "xlsx 无法作为 zip 打开: %s" % e
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    shared = []
    try:
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter(ns + "si"):
                shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
    except Exception:
        shared = []
    sheet_name = None
    for n in z.namelist():
        if re.match(r"xl/worksheets/sheet\d+\.xml$", n):
            sheet_name = n
            break
    if not sheet_name:
        z.close()
        return None, "xlsx 无工作表"
    try:
        root = ET.fromstring(z.read(sheet_name))
    except Exception as e:
        z.close()
        return None, "xlsx 工作表解析失败: %s" % e
    rows_out = []
    for row in root.iter(ns + "row"):
        cells = {}
        max_col = -1
        for c in row.findall(ns + "c"):
            idx = _col_letter_to_index(c.get("r"))
            if idx < 0:
                continue
            t = c.get("t")
            v_el = c.find(ns + "v")
            is_el = c.find(ns + "is")
            val = None
            if t == "s" and v_el is not None:
                try:
                    val = shared[int(v_el.text or "0")]
                except Exception:
                    val = ""
            elif t == "inlineStr" and is_el is not None:
                val = "".join(x.text or "" for x in is_el.iter(ns + "t"))
            elif v_el is not None:
                val = v_el.text
            cells[idx] = "" if val is None else str(val)
            max_col = max(max_col, idx)
        if max_col < 0:
            continue
        rows_out.append([cells.get(i, "") for i in range(max_col + 1)])
    z.close()
    return rows_out, "xlsx:" + sheet_name


def parse_json_table(path):
    data = load_json(path)
    if data is None:
        return None, "json 不可解析"
    rows = None
    if isinstance(data, list):
        if all(isinstance(x, dict) for x in data):
            cols = []
            for x in data:
                for k in x:
                    if k not in cols:
                        cols.append(k)
            rows = [cols] + [[r.get(k, "") for k in cols] for r in data]
        elif all(isinstance(x, list) for x in data):
            rows = data
    elif isinstance(data, dict):
        if isinstance(data.get("data"), list):
            d = data["data"]
            if d and isinstance(d[0], list):
                rows = d
            elif d and isinstance(d[0], dict):
                cols = list(d[0].keys())
                rows = [cols] + [[r.get(k, "") for k in cols] for r in d]
        elif isinstance(data.get("columns"), list) and isinstance(data.get("data"), list):
            cols = data["columns"]
            rows = [cols] + [list(r) for r in data["data"]]
    if not rows:
        return None, "json 非表格结构"
    return [[str(c) for c in r] for r in rows], "json"


def ingest_material(path):
    """把单个材料解析成 rows(list of list[str]) + note；非表格返回 None。"""
    low = path.lower()
    try:
        if low.endswith(".xlsx") or low.endswith(".xls"):
            return read_xlsx(path)
        if low.endswith(".json"):
            return parse_json_table(path)
        if low.endswith((".csv", ".tsv", ".txt", ".dat", ".data")):
            rows, delim, enc = parse_tabular(path)
            return rows, "delimiter=%s encoding=%s" % (json.dumps(delim), enc)
    except Exception as e:
        return None, "parse error: %s" % e
    return None, "unsupported material type"


# --------------------------------------------------------------------------
# 列角色识别
# --------------------------------------------------------------------------

def classify_branch_value(v):
    s = str(v).strip().casefold()
    if not s:
        return None
    if re.search(r"dis|放|dchg|discharge|脱锂", s):
        return "discharge"
    if re.search(r"chg|充|charge|cha|嵌锂|锂化", s):
        return "charge"
    if s in ("0", "2", "d"):
        return "discharge"
    if s in ("1", "c"):
        return "charge"
    return None


def _numeric_ratio(col_vals):
    vals = [v for v in col_vals if v is not None and str(v).strip() != ""]
    if not vals:
        return 0.0
    return sum(1 for v in vals if looks_numeric(v)) / len(vals)


def _distinct_values(col_vals, cap=20):
    seen = []
    for v in col_vals:
        s = str(v).strip()
        if s not in seen:
            seen.append(s)
        if len(seen) >= cap:
            break
    return seen


def detect_roles(header, values):
    """返回 {role: column_name} 与 {column_name: role}。"""
    n = len(header)
    numeric = {}
    for name in header:
        vals = values.get(name, [])
        numeric[name] = _numeric_ratio(vals) > 0.7
    roles = {}
    col_role = {}

    def _set(role, name):
        if role not in roles:
            roles[role] = name
            col_role[name] = role

    # 数值列角色：先容量细分，再其他
    for name in header:
        low = str(name).lower()
        if not numeric.get(name):
            continue
        if CAP_GEN_PAT.search(low):
            if CAP_DIS_PAT.search(low):
                _set("discharge_capacity", name)
            elif CAP_CHG_PAT.search(low):
                _set("charge_capacity", name)
            else:
                _set("capacity", name)
        elif VOLTAGE_PAT.search(low):
            _set("voltage", name)
        elif EFF_PAT.search(low):
            _set("efficiency", name)
        elif CURRENT_PAT.search(low):
            _set("current", name)
        elif TIME_PAT.search(low):
            _set("time", name)
        elif CYCLE_PAT.search(low):
            _set("cycle", name)
    # 容量兜底：若只有通用 capacity，且能按充/放拆分，则保留 capacity 单一角色
    # 分类列角色（branch / sample，允许非数值）
    for name in header:
        low = str(name).lower()
        if name in col_role:
            continue
        if BRANCH_PAT.search(low):
            dv = _distinct_values(values.get(name, []))
            branchy = any(classify_branch_value(x) for x in dv)
            if branchy or len(dv) <= 4:
                _set("branch", name)
        elif SAMPLE_PAT.search(low):
            dv = _distinct_values(values.get(name, []))
            if len(dv) <= 100 and not numeric.get(name):
                _set("sample", name)
    return roles, col_role


def _guess_unit(name, role):
    low = str(name).lower()
    if role in ("voltage",):
        return "V"
    if role in ("efficiency",):
        return "%"
    if role in ("current",):
        return "mA"
    if role in ("time",):
        return "h"
    if role in ("cycle",):
        return None
    if role in ("capacity", "charge_capacity", "discharge_capacity"):
        if "mah" in low:
            return "mAh/g" if ("specific" in low or "比" in low or "/g" in low) else "mAh"
        if "ah" in low:
            return "Ah"
        if "mwh" in low or "wh" in low:
            return "Wh"
        return None
    return None


# --------------------------------------------------------------------------
# dataset.json（数据层）构建
# --------------------------------------------------------------------------

def _header_of(rows):
    if not rows:
        return None, []
    first = rows[0]
    nonempty = [c for c in first if str(c).strip() != ""]
    numeric_cells = sum(1 for c in first if looks_numeric(c))
    # 首行多数为非数值 → 视为表头
    if nonempty and numeric_cells <= len(nonempty) / 2:
        header = [str(c).strip() if str(c).strip() != "" else "col%d" % (i + 1)
                  for i, c in enumerate(first)]
        body = rows[1:]
    else:
        n = max(len(r) for r in rows[:20])
        header = ["col%d" % (i + 1) for i in range(n)]
        body = rows
    return header, body


def build_dataset(case_id, path, rows, note):
    header, body = _header_of(rows)
    if not header:
        return None, "no header"
    body = body[:MAX_TABLE_ROWS]
    n = len(header)
    # 列式数值
    values = {}
    numeric_flags = {}
    for i, name in enumerate(header):
        col = []
        num_count = 0
        nonempty = 0
        for r in body:
            cell = r[i] if i < len(r) else ""
            nonempty += 1 if str(cell).strip() != "" else 0
            if looks_numeric(cell):
                col.append(to_float(cell))
                num_count += 1
            else:
                s = str(cell).strip()
                col.append(None if s == "" else s)
        values[name] = col
        numeric_flags[name] = (nonempty > 0 and num_count / nonempty > 0.7)
    roles, col_role = detect_roles(header, values)
    columns = []
    for name in header:
        role = col_role.get(name, "other")
        vals = values.get(name, [])
        non_missing = sum(1 for v in vals if v is not None)
        sample = [v for v in vals if v is not None][:3]
        dtype = "float" if numeric_flags.get(name) else "string"
        columns.append({
            "name": name, "role": role, "unit": _guess_unit(name, role),
            "dtype": dtype, "non_missing": non_missing, "sample": sample,
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "source_ref": os.path.basename(path),
        "source_path": path,
        "kind": "tabular",
        "parse": {"note": note, "bytes": os.path.getsize(path) if os.path.exists(path) else 0},
        "table": {
            "columns": columns,
            "roles": roles,
            "n_rows": len(body),
            "values": values,
            "truncated": len(rows) - 1 - len(body) > 0,
        },
    }, None


# --------------------------------------------------------------------------
# plot_spec.json（视图层）构建
# --------------------------------------------------------------------------

def _evid_entry(ev_counter, kind, claim, source_ref, locator, quote, maps_to):
    ev_counter[0] += 1
    eid = "ev_%03d" % ev_counter[0]
    return eid, {
        "id": eid, "claim_kind": kind, "claim": claim,
        "source_ref": source_ref, "locator": locator, "quote": quote,
        "status": "confirmed", "basis": "data", "maps_to": maps_to, "notes": "",
    }


def _source_quote(path, rows, delim):
    if not rows:
        return ""
    lines = [delim.join(str(c) for c in rows[0])]
    for r in rows[1:4]:
        lines.append(delim.join(str(c) for c in r))
    return "\n".join(lines)[:2000]


def _downsample(xs, ys, limit=MAX_SERIES_POINTS):
    if len(xs) <= limit:
        return xs, ys
    stride = math.ceil(len(xs) / limit)
    return xs[::stride], ys[::stride]


def _sorted_cycle_keys(vals):
    """从 cycle 列取去重排序后的键（前若干代表性循环）。"""
    seen = set()
    keys = []
    for v in vals:
        if v is None:
            continue
        if isinstance(v, float) and v.is_integer():
            key = int(v)
        else:
            key = v
        if key not in seen:
            seen.add(key)
            keys.append(key)
    try:
        return sorted(keys, key=lambda x: (float(x) if isinstance(x, (int, float)) else math.inf, str(x)))
    except Exception:
        return keys


def _pick_representative(keys, max_n=8):
    if not keys:
        return []
    if len(keys) <= max_n:
        return keys
    return keys[:max_n - 1] + [keys[-1]]


def build_plot_spec(summary, datasets, materials, tabular_meta):
    """由数据层启发式构建视图层。tabular_meta: {source_ref: (rows, delim)}。"""
    case_id = summary.get("case_id", "unknown")
    panels = []
    evidence = []
    sources = []
    provenance = []
    warnings = []
    decisions = []
    ev_counter = [0]

    for ds in datasets:
        src = ds["source_ref"]
        table = ds["table"]
        roles = table.get("roles", {})
        values = table.get("values", {})
        columns = table.get("columns", [])
        col_names = [c["name"] for c in columns]
        rows, delim = tabular_meta.get(src, (None, ","))
        quote = _source_quote(src, rows, delim) if rows else ""
        sources.append({
            "ref": src, "path": ds["source_path"],
            "locator": "%s:header+rows1-3" % src, "used_for": "电池充放电/循环数据",
            "detected": roles, "columns": col_names,
        })
        if not roles:
            warnings.append("未识别出电池数据列: %s" % src)
            continue

        has_vol = "voltage" in roles
        has_cap = any(k in roles for k in ("capacity", "charge_capacity", "discharge_capacity"))
        has_cyc = "cycle" in roles
        has_eff = "efficiency" in roles

        # ---- 面板 1：充放电曲线（电压 vs 容量）----
        if has_vol and has_cap:
            vol_col = roles["voltage"]
            # x 优先取放电容量；无则通用容量/充电容量
            x_col = roles.get("discharge_capacity") or roles.get("capacity") or \
                roles.get("charge_capacity")
            rep_cycles = [None]
            cycle_vals = values.get(roles.get("cycle")) if has_cyc else None
            if cycle_vals:
                rep_cycles = _pick_representative(_sorted_cycle_keys(cycle_vals))
            branch_vals = values.get(roles.get("branch")) if "branch" in roles else None
            series = []
            for cyc in rep_cycles:
                if branch_vals is not None:
                    # 拆分充/放分支
                    seen_branches = []
                    for v in branch_vals:
                        b = classify_branch_value(v)
                        if b and b not in seen_branches:
                            seen_branches.append(b)
                    if not seen_branches:
                        seen_branches = [None]
                    for b in seen_branches:
                        filters = []
                        if cyc is not None:
                            filters.append({"column": roles["cycle"], "op": "==", "value": cyc})
                        if b:
                            filters.append({"column": roles["branch"], "op": "==", "value": b})
                        else:
                            filters.append({"column": roles["branch"], "op": "!=", "value": "__never__"})
                        label = ("Cycle %s" % cyc) if cyc is not None else "GCD"
                        if b:
                            label += " %s" % b
                        sid = "s_gcd_%s_%s" % (str(cyc), b or "all")
                        eid, ev = _evid_entry(
                            ev_counter, "series",
                            "充放电曲线 %s（x=%s, y=%s）" % (label, x_col, vol_col),
                            src, "%s:%s-vs-%s%s" % (src, x_col, vol_col,
                                                    ";cycle=%s" % cyc if cyc is not None else ""),
                            quote, [sid])
                        evidence.append(ev)
                        series.append({
                            "id": sid, "label": label, "kind": "line",
                            "column_x": x_col, "column_y": vol_col,
                            "x_axis": "x", "y_axis": "y",
                            "filters": filters,
                            "linestyle": "-" if b == "charge" else "--",
                            "evidence_id": eid, "source_ref": src,
                            "dataset_ref": src,
                        })
                else:
                    filters = [{"column": roles["cycle"], "op": "==", "value": cyc}] \
                        if cyc is not None else []
                    label = ("Cycle %s" % cyc) if cyc is not None else "charge/discharge"
                    sid = "s_gcd_%s" % str(cyc).replace(" ", "_")
                    eid, ev = _evid_entry(
                        ev_counter, "series",
                        "充放电曲线 %s（x=%s, y=%s）" % (label, x_col, vol_col),
                        src, "%s:%s-vs-%s" % (src, x_col, vol_col), quote, [sid])
                    evidence.append(ev)
                    series.append({
                        "id": sid, "label": label, "kind": "line",
                        "column_x": x_col, "column_y": vol_col,
                        "x_axis": "x", "y_axis": "y", "filters": filters,
                        "linestyle": "-", "evidence_id": eid, "source_ref": src,
                        "dataset_ref": src,
                    })
            if series:
                panels.append({
                    "id": "panel_gcd", "kind": "charge_discharge",
                    "title": "充放电曲线",
                    "axes": [
                        {"id": "x", "column": x_col, "label": x_col,
                         "unit": _guess_unit(x_col, "capacity"), "scale": "linear", "limits": None},
                        {"id": "y", "column": vol_col, "label": vol_col,
                         "unit": _guess_unit(vol_col, "voltage"), "scale": "linear", "limits": None},
                    ],
                    "series": series,
                    "legend": {"loc": "best",
                               "items": [{"label": s["label"], "series_id": s["id"]} for s in series]},
                    "annotations": [],
                })
                decisions.append({"decision": "以电压为 y、%s 为 x 绘制充放电曲线，按循环与充放分支分组" % x_col,
                                  "reason": "列角色识别命中 voltage + capacity"})

        # ---- 面板 2：循环性能（容量 + 库仑效率 vs 循环）----
        if has_cyc and (has_cap or has_eff):
            cyc_col = roles["cycle"]
            cap_col = roles.get("discharge_capacity") or roles.get("capacity") or \
                roles.get("charge_capacity")
            eff_col = roles.get("efficiency")
            sample_vals = values.get(roles.get("sample")) if "sample" in roles else None
            groups = [None]
            if sample_vals is not None:
                groups = _distinct_values(sample_vals, cap=12)
            series = []
            for g in groups:
                gf = [{"column": roles["sample"], "op": "==", "value": g}] if g is not None else []
                suffix = "_" + str(g).replace(" ", "_") if g is not None else ""
                g_label = " %s" % g if g is not None else ""
                if cap_col:
                    sid = "s_cyc_cap%s" % suffix
                    eid, ev = _evid_entry(
                        ev_counter, "series",
                        "循环容量%s（x=%s, y=%s）" % (g_label, cyc_col, cap_col),
                        src, "%s:%s-vs-%s" % (src, cyc_col, cap_col), quote, [sid])
                    evidence.append(ev)
                    series.append({
                        "id": sid, "label": "Capacity%s" % g_label, "kind": "line",
                        "column_x": cyc_col, "column_y": cap_col,
                        "x_axis": "x", "y_axis": "y", "filters": gf,
                        "marker": "circle", "markersize": 2.4,
                        "evidence_id": eid, "source_ref": src, "dataset_ref": src,
                    })
                if eff_col:
                    sid = "s_cyc_eff%s" % suffix
                    eid, ev = _evid_entry(
                        ev_counter, "series",
                        "库仑效率%s（x=%s, y=%s）" % (g_label, cyc_col, eff_col),
                        src, "%s:%s-vs-%s" % (src, cyc_col, eff_col), quote, [sid])
                    evidence.append(ev)
                    series.append({
                        "id": sid, "label": "Coulombic efficiency%s" % g_label, "kind": "line",
                        "column_x": cyc_col, "column_y": eff_col,
                        "x_axis": "x", "y_axis": "y2", "filters": gf,
                        "marker": "square", "markersize": 2.4,
                        "evidence_id": eid, "source_ref": src, "dataset_ref": src,
                    })
            if series:
                axes = [
                    {"id": "x", "column": cyc_col, "label": cyc_col,
                     "unit": _guess_unit(cyc_col, "cycle"), "scale": "linear", "limits": None},
                ]
                if cap_col:
                    axes.append({"id": "y", "column": cap_col, "label": cap_col,
                                 "unit": _guess_unit(cap_col, "capacity"), "scale": "linear", "limits": None})
                if eff_col:
                    axes.append({"id": "y2", "column": eff_col, "label": eff_col,
                                 "unit": _guess_unit(eff_col, "efficiency"), "scale": "linear", "limits": None})
                panels.append({
                    "id": "panel_cycling", "kind": "cycling", "title": "循环性能",
                    "axes": axes, "series": series,
                    "legend": {"loc": "best",
                               "items": [{"label": s["label"], "series_id": s["id"]} for s in series]},
                    "annotations": [],
                })
                decisions.append({"decision": "循环数作 x，容量挂左轴、库仑效率挂右轴", "reason": "列角色识别命中 cycle + capacity/efficiency"})

        # ---- 兜底：通用 xy 线图 ----
        if not panels:
            numeric_cols = [c["name"] for c in columns if c["role"] != "other" or
                            (c["dtype"] == "float")]
            if len(numeric_cols) >= 2:
                x_col = roles.get("time") or roles.get("cycle") or numeric_cols[0]
                y_col = next((c for c in numeric_cols if c != x_col), numeric_cols[1])
                sid = "s_xy"
                eid, ev = _evid_entry(ev_counter, "series", "XY 曲线（x=%s, y=%s）" % (x_col, y_col),
                                      src, "%s:%s-vs-%s" % (src, x_col, y_col), quote, [sid])
                evidence.append(ev)
                panels.append({
                    "id": "panel_xy", "kind": "xy_line", "title": "数据图",
                    "axes": [
                        {"id": "x", "column": x_col, "label": x_col, "unit": None, "scale": "linear", "limits": None},
                        {"id": "y", "column": y_col, "label": y_col, "unit": None, "scale": "linear", "limits": None},
                    ],
                    "series": [{
                        "id": sid, "label": y_col, "kind": "line",
                        "column_x": x_col, "column_y": y_col,
                        "x_axis": "x", "y_axis": "y", "filters": [],
                        "evidence_id": eid, "source_ref": src, "dataset_ref": src,
                    }],
                    "legend": {"loc": "best", "items": [{"label": y_col, "series_id": sid}]},
                    "annotations": [],
                })
                decisions.append({"decision": "未命中特定图型，回退通用 XY 线图", "reason": "至少两列数值列"})

    for p in panels:
        for s in p.get("series", []):
            provenance.append({
                "series_id": s["id"], "evidence_id": s["evidence_id"],
                "source_ref": s.get("source_ref", ""),
                "mapping": "column_x=%s, column_y=%s" % (s.get("column_x"), s.get("column_y")),
                "confirmed": True,
            })

    spec = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "task_hint": "电池充放电与循环性能作图",
        "datasets": [d["source_ref"] for d in datasets],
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
        "provenance": provenance,
        "evidence_map": evidence,
        "sources": sources,
        "decisions": decisions,
    }
    return spec, warnings


# --------------------------------------------------------------------------
# 渲染前 check
# --------------------------------------------------------------------------

def _load_dataset_map(spec, spec_dir, override_dataset):
    dmap = {}
    paths = []
    if override_dataset:
        paths = [override_dataset]
    else:
        for ref in spec.get("datasets", []):
            p = ref if os.path.isabs(ref) else os.path.join(spec_dir, ref)
            paths.append(p)
    for p in paths:
        d = load_json(p)
        if isinstance(d, dict) and d.get("table"):
            dmap[d.get("source_ref", os.path.basename(p))] = d
    return dmap


def _series_dataset(series, dmap):
    ref = series.get("dataset_ref")
    if ref and ref in dmap:
        return dmap[ref]
    # 回退：找第一个含 column_x/column_y 的 dataset
    cx, cy = series.get("column_x"), series.get("column_y")
    for d in dmap.values():
        cols = [c["name"] for c in d["table"].get("columns", [])]
        if cx in cols and cy in cols:
            return d
    return None


def check_spec(spec, dataset_map):
    issues, warnings = [], []
    fig = spec.get("figure", {})
    panels = fig.get("panels", [])
    if not panels:
        issues.append("figure.panels 为空")
    col_cache = {}
    for p in panels:
        for ax in p.get("axes", []):
            col = ax.get("column")
            if not col:
                issues.append("panel %s 轴 %s 缺 column" % (p.get("id"), ax.get("id")))
                continue
            found = any(col in [c["name"] for c in d["table"]["columns"]]
                        for d in dataset_map.values())
            if not found:
                issues.append("panel %s 轴列 %s 不存在于 dataset" % (p.get("id"), col))
        series = p.get("series", [])
        if not series:
            issues.append("panel %s 无 series" % p.get("id"))
        y_bindings = set()
        for s in series:
            d = _series_dataset(s, dataset_map)
            if d is None:
                issues.append("series %s 找不到对应 dataset" % s.get("id"))
                continue
            cols = [c["name"] for c in d["table"]["columns"]]
            for key in ("column_x", "column_y"):
                col = s.get(key)
                if not col:
                    issues.append("series %s 缺 %s" % (s.get("id"), key))
                elif col not in cols:
                    issues.append("series %s %s=%s 不存在于 %s" % (s.get("id"), key, col, d.get("source_ref")))
            for f in s.get("filters", []):
                if f.get("column") not in cols:
                    issues.append("series %s 过滤列 %s 不存在" % (s.get("id"), f.get("column")))
            if not s.get("evidence_id"):
                issues.append("series %s 缺 evidence_id" % s.get("id"))
            y_bindings.add(s.get("y_axis", "y"))
        # 双轴量纲冲突检查
        if "y" in y_bindings and "y2" in y_bindings:
            y_role = None
            y2_role = None
            for ax in p.get("axes", []):
                if ax.get("id") == "y":
                    y_role = ax.get("unit")
                if ax.get("id") == "y2":
                    y_role2 = ax.get("unit")
            if y_role and y_role2 and y_role == y_role2 and y_role not in (None, "%"):
                warnings.append("panel %s 左右轴单位相同（%s），请确认是否应单轴" % (p.get("id"), y_role))
        # 图例同源检查
        legend = p.get("legend") or {}
        ids = {s.get("id") for s in series}
        for it in legend.get("items", []):
            if it.get("series_id") not in ids:
                issues.append("panel %s 图例 series_id=%s 无效" % (p.get("id"), it.get("series_id")))
    ev_ids = {e.get("id") for e in spec.get("evidence_map", [])}
    for p in panels:
        for s in p.get("series", []):
            if s.get("evidence_id") and s["evidence_id"] not in ev_ids:
                issues.append("series %s evidence_id=%s 未定义" % (s.get("id"), s.get("evidence_id")))
    for i, ev in enumerate(spec.get("evidence_map", [])):
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 locator/quote" % i)
    return issues, warnings


# --------------------------------------------------------------------------
# 坐标解析（渲染时把列引用解析为数值）
# --------------------------------------------------------------------------

def _cell_eq(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-9
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        return str(a).strip().casefold() == str(b).strip().casefold()
    return str(a).strip().casefold() == str(b).strip().casefold()


def _apply_filter(vals, n_rows, f):
    col = f["column"]
    op = f.get("op", "==")
    val = f.get("value")
    col_vals = vals.get(col)
    if col_vals is None:
        return []
    out = []
    for i in range(n_rows):
        cell = col_vals[i] if i < len(col_vals) else None
        hit = False
        if op == "==":
            hit = _cell_eq(cell, val)
        elif op == "!=":
            hit = not _cell_eq(cell, val)
        elif op == "in":
            hit = any(_cell_eq(cell, v) for v in (val if isinstance(val, list) else [val]))
        elif op == "<":
            hit = (cell is not None and val is not None and float(cell) < float(val))
        elif op == "<=":
            hit = (cell is not None and val is not None and float(cell) <= float(val))
        elif op == ">":
            hit = (cell is not None and val is not None and float(cell) > float(val))
        elif op == ">=":
            hit = (cell is not None and val is not None and float(cell) >= float(val))
        if hit:
            out.append(i)
    return out


def resolve_series_coords(series, dataset):
    table = dataset["table"]
    vals = table.get("values", {})
    n_rows = table.get("n_rows", 0)
    idx = list(range(n_rows))
    for f in series.get("filters", []):
        if not idx:
            break
        keep = set(_apply_filter(vals, n_rows, f))
        idx = [i for i in idx if i in keep]
    xs, ys = [], []
    cx = vals.get(series.get("column_x"))
    cy = vals.get(series.get("column_y"))
    for i in idx:
        x = cx[i] if cx is not None and i < len(cx) else None
        y = cy[i] if cy is not None and i < len(cy) else None
        if isinstance(x, str) or isinstance(y, str):
            continue
        if x is None or y is None:
            continue
        xs.append(float(x))
        ys.append(float(y))
    return xs, ys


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


def _nice_ticks(lo, hi, n=6):
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return [lo] if math.isfinite(lo) else [0.0]
    rng = hi - lo
    raw_step = rng / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw_step))
    step = mag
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
    if a >= 10000 or a < 0.001:
        return "%.2e" % v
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


def _collect_panel_bounds(panel, coords_map):
    ax_ids = [a["id"] for a in panel.get("axes", [])]
    bounds = {aid: [None, None] for aid in ax_ids}
    for s in panel.get("series", []):
        xs, ys = coords_map.get(s["id"], ([], []))
        xa = s.get("x_axis", "x")
        ya = s.get("y_axis", "y")
        if xs and xa in bounds:
            lo, hi = bounds[xa]
            bounds[xa] = [min(xs) if lo is None else min(lo, min(xs)),
                          max(xs) if hi is None else max(hi, max(xs))]
        if ys and ya in bounds:
            lo, hi = bounds[ya]
            bounds[ya] = [min(ys) if lo is None else min(lo, min(ys)),
                          max(ys) if hi is None else max(hi, max(ys))]
    for a in panel.get("axes", []):
        aid = a["id"]
        lim = a.get("limits")
        if isinstance(lim, (list, tuple)) and len(lim) == 2 and all(v is not None for v in lim):
            a["_bounds"] = [float(lim[0]), float(lim[1])]
        else:
            lo, hi = bounds.get(aid, [None, None])
            a["_bounds"] = list(_pad_bounds(lo, hi))
    return panel


def _render_panel(panel, x, y, w, h, style, coords_map):
    out = []
    fs = style.get("font_size", 10)
    tfs = style.get("tick_font_size", 9)
    colors = style.get("colors", DEFAULT_COLORS)
    grid = style.get("grid", True)
    lw = style.get("linewidth", 1.3)

    axes = panel.get("axes", [])
    dual = any(a.get("id") == "y2" for a in axes)
    ml = 64.0
    mr = 64.0 if dual else 22.0
    mt = 38.0
    mb = 50.0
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
        else:
            scales[aid] = _Scale(lo, hi, plot_y + plot_h, plot_y, invert=True)

    out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="#ffffff" stroke="none"/>'
               % (x, y, w, h))
    if grid and "x" in scales and "y" in scales:
        for v in _nice_ticks(scales["x"].lo, scales["x"].hi):
            px = scales["x"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#e3e3e3" stroke-width="0.6"/>'
                       % (px, plot_y, px, plot_y + plot_h))
        for v in _nice_ticks(scales["y"].lo, scales["y"].hi):
            py = scales["y"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#e3e3e3" stroke-width="0.6"/>'
                       % (plot_x, py, plot_x + plot_w, py))
    out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="none" stroke="#000000" stroke-width="0.8"/>'
               % (plot_x, plot_y, plot_w, plot_h))

    if "x" in scales:
        for v in _nice_ticks(scales["x"].lo, scales["x"].hi):
            px = scales["x"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="0.7"/>'
                       % (px, plot_y + plot_h, px, plot_y + plot_h + 4))
            out.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                       % (px, plot_y + plot_h + 17, esc(style["font_family"]), tfs, esc(_fmt_tick(v))))
    for aid in ("y", "y2"):
        if aid not in scales:
            continue
        for v in _nice_ticks(scales[aid].lo, scales[aid].hi):
            py = scales[aid].map(v)
            if aid == "y":
                out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="0.7"/>'
                           % (plot_x - 4, py, plot_x, py))
                out.append('<text x="%.2f" y="%.2f" text-anchor="end" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                           % (plot_x - 7, py + tfs * 0.35, esc(style["font_family"]), tfs, esc(_fmt_tick(v))))
            else:
                out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#000000" stroke-width="0.7"/>'
                           % (plot_x + plot_w, py, plot_x + plot_w + 4, py))
                out.append('<text x="%.2f" y="%.2f" text-anchor="start" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                           % (plot_x + plot_w + 7, py + tfs * 0.35, esc(style["font_family"]), tfs, esc(_fmt_tick(v))))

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
        out.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                   % (plot_x + plot_w / 2, y + h - 8, esc(style["font_family"]), fs, esc(xlbl)))
    ylbl = _axis_label("y")
    if ylbl:
        out.append('<text transform="rotate(-90 %.2f %.2f)" x="%.2f" y="%.2f" text-anchor="middle" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                   % (x + 14, plot_y + plot_h / 2, x + 14, plot_y + plot_h / 2,
                      esc(style["font_family"]), fs, esc(ylbl)))
    y2lbl = _axis_label("y2")
    if y2lbl:
        out.append('<text transform="rotate(-90 %.2f %.2f)" x="%.2f" y="%.2f" text-anchor="middle" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                   % (x + w - 14, plot_y + plot_h / 2, x + w - 14, plot_y + plot_h / 2,
                      esc(style["font_family"]), fs, esc(y2lbl)))

    for idx, s in enumerate(panel.get("series", [])):
        xs, ys = coords_map.get(s["id"], ([], []))
        xa = s.get("x_axis", "x")
        ya = s.get("y_axis", "y")
        if xa not in scales or ya not in scales or not xs:
            continue
        sx, sy = scales[xa], scales[ya]
        color = s.get("color") or colors[idx % len(colors)]
        kind = s.get("kind", "line")
        eid = s.get("evidence_id", "")
        sref = s.get("source_ref", "")
        attrs = 'data-evidence-id="%s" data-source-ref="%s"' % (esc(eid), esc(sref))
        dash = DASH_PATTERNS.get(str(s.get("linestyle", "-")), None)
        pts = [(sx.map(vx), sy.map(vy)) for vx, vy in zip(xs, ys)]
        if kind == "scatter":
            mrk = s.get("marker", "circle")
            msize = float(s.get("markersize", 3.0))
            for (px, py) in pts:
                if mrk == "square":
                    out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s" stroke="none" %s/>'
                               % (px - msize, py - msize, msize * 2, msize * 2, color, attrs))
                elif mrk == "triangle":
                    out.append('<path d="M %.2f %.2f L %.2f %.2f L %.2f %.2f Z" fill="%s" stroke="none" %s/>'
                               % (px, py - msize, px - msize, py + msize, px + msize, py + msize, color, attrs))
                else:
                    out.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s" stroke="none" %s/>'
                               % (px, py, msize, color, attrs))
        else:
            d = "M %.2f %.2f " % pts[0] + " ".join("L %.2f %.2f" % (px, py) for (px, py) in pts[1:])
            dash_attr = ' stroke-dasharray="%s"' % dash if dash else ""
            out.append('<path d="%s" fill="none" stroke="%s" stroke-width="%.2f"%s %s/>'
                       % (d, color, s.get("linewidth", lw), dash_attr, attrs))

    legend = panel.get("legend")
    if legend and legend.get("items"):
        items = legend["items"]
        lx = plot_x + 8
        ly = plot_y + 8
        out.append('<g data-legend="true">')
        for i, it in enumerate(items):
            color = colors[i % len(colors)]
            cy = ly + i * 16
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" stroke-width="2.0"/>'
                       % (lx, cy, lx + 16, cy, color))
            out.append('<text x="%.2f" y="%.2f" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                       % (lx + 20, cy + 3.5, esc(style["font_family"]), tfs, esc(it.get("label", ""))))
        out.append('</g>')

    if panel.get("title"):
        out.append('<text x="%.2f" y="%.2f" text-anchor="middle" font-family="%s" font-size="%d" font-weight="bold" fill="#000000">%s</text>'
                   % (plot_x + plot_w / 2, y + 16, esc(style["font_family"]), fs, esc(panel["title"])))
    for ann in panel.get("annotations", []):
        px = scales.get("x").map(ann["x"]) if ann.get("x") is not None else plot_x + 8
        py = scales.get("y").map(ann["y"]) if ann.get("y") is not None else plot_y + 20
        out.append('<text x="%.2f" y="%.2f" text-anchor="%s" font-family="%s" font-size="%d" fill="#000000">%s</text>'
                   % (px, py, ann.get("align", "start"), esc(style["font_family"]), tfs, esc(ann.get("text", ""))))
    return out


def render_svg(spec, dataset_map, out_path):
    fig = spec.get("figure", {})
    panels = fig.get("panels", [])
    size_cm = fig.get("size_cm", [17, 6])
    ncols = int(fig.get("ncols") or max(1, len(panels)))
    nrows = int(fig.get("nrows") or 1)
    style = fig.get("style", {})

    w_cm = float(size_cm[0]) if len(size_cm) > 0 else 17
    h_cm = float(size_cm[1]) if len(size_cm) > 1 else 6
    w_px = int(round(w_cm / 2.54 * 96))
    h_px = int(round(h_cm / 2.54 * 96))

    # 先解析坐标
    coords_map = {}
    if panels:
        for p in panels:
            for s in p.get("series", []):
                d = _series_dataset(s, dataset_map)
                if d is None:
                    coords_map[s["id"]] = ([], [])
                else:
                    xs, ys = resolve_series_coords(s, d)
                    coords_map[s["id"]] = _downsample(xs, ys)
        panels = [_collect_panel_bounds(p, coords_map) for p in panels]
    if not panels:
        w_px, h_px = 800, 400

    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" data-schema="plot-spec-v1">'
                 % (w_px, h_px, w_px, h_px))
    parts.append('<defs><style>text{font-family:%s;}</style></defs>'
                 % esc(style.get("font_family", "Arial, sans-serif")))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (w_px, h_px))
    if not panels:
        parts.append('<text x="40" y="60" font-size="14" fill="#333333">无可用图面（材料缺失或列未识别）</text>')
    else:
        cols = ncols
        rows = nrows
        pw = w_px / cols
        ph = h_px / rows
        for i, panel in enumerate(panels):
            r = i // cols
            c = i % cols
            parts.extend(_render_panel(panel, c * pw, r * ph, pw, ph, style, coords_map))
    if fig.get("title"):
        parts.append('<text x="%.2f" y="22" text-anchor="middle" font-family="%s" font-size="13" font-weight="bold" fill="#000000">%s</text>'
                     % (w_px / 2, esc(style.get("font_family", "Arial")), esc(fig["title"])))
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
        return {"root": root.tag.split("}")[-1], "elements": len(elements),
                "viewBox": root.get("viewBox", ""), "tags": tags, "parsed": True}
    except Exception as e:
        return {"parsed": False, "error": str(e)}


# --------------------------------------------------------------------------
# 纯标准库 PNG 光栅化兜底（几何 + 数字刻度，无文本层）
# --------------------------------------------------------------------------

_FONT_GLYPHS = {
    "0": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": [".###.", "#...#", "....#", "..##.", "....#", "#...#", ".###."],
    "4": ["#...#", "#...#", "#...#", "#####", "....#", "....#", "....#"],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": [".###.", "#....", "####.", "#...#", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."],
    ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    "e": [".....", ".....", ".###.", "#...#", "####.", "#....", ".###."],
    "E": ["#####", "#....", "#....", "###..", "#....", "#....", "#####"],
    "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
    " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
}


def _hex_color(c):
    if not c:
        return None
    c = c.strip().lower()
    if c in ("none", "transparent"):
        return None
    if c == "white":
        return (255, 255, 255)
    if c == "black":
        return (0, 0, 0)
    m = re.match(r"^#([0-9a-f]{6})$", c)
    if m:
        h = m.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    m = re.match(r"^#([0-9a-f]{3})$", c)
    if m:
        h = m.group(1)
        return (int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16))
    return (0, 0, 0)


def _set_px(buf, w, h, x, y, color):
    x = int(round(x))
    y = int(round(y))
    if 0 <= x < w and 0 <= y < h:
        buf[y * w + x] = color


def _draw_line(buf, w, h, x0, y0, x1, y1, color, width=1):
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    r = max(1, int(width))
    while True:
        for ox in range(-r // 2, r - r // 2 + 1):
            for oy in range(-r // 2, r - r // 2 + 1):
                _set_px(buf, w, h, x0 + ox, y0 + oy, color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _fill_rect(buf, w, h, x, y, rw, rh, color):
    x, y = int(round(x)), int(round(y))
    rw, rh = int(round(rw)), int(round(rh))
    for yy in range(max(0, y), min(h, y + rh)):
        for xx in range(max(0, x), min(w, x + rw)):
            buf[yy * w + xx] = color


def _stroke_rect(buf, w, h, x, y, rw, rh, color, width=1):
    _draw_line(buf, w, h, x, y, x + rw, y, color, width)
    _draw_line(buf, w, h, x + rw, y, x + rw, y + rh, color, width)
    _draw_line(buf, w, h, x + rw, y + rh, x, y + rh, color, width)
    _draw_line(buf, w, h, x, y + rh, x, y, color, width)


def _fill_circle(buf, w, h, cx, cy, r, color):
    cx, cy, r = int(round(cx)), int(round(cy)), max(1, int(round(r)))
    for yy in range(max(0, cy - r), min(h, cy + r + 1)):
        for xx in range(max(0, cx - r), min(w, cx + r + 1)):
            if (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r:
                buf[yy * w + xx] = color


def _stroke_path(buf, w, h, d, color, width=1, scale=1.0):
    toks = re.findall(r"([MLZ]|-?[\d.]+)", d)
    pts = []
    i = 0
    current = None
    first = None
    while i < len(toks):
        t = toks[i]
        if t in ("M", "L"):
            if t == "M":
                current = None
            i += 1
            while i < len(toks) and toks[i] not in ("M", "L", "Z"):
                try:
                    x = float(toks[i]) * scale
                    y = float(toks[i + 1]) * scale
                except Exception:
                    break
                pts.append((x, y))
                if current is None and len(pts) >= 1:
                    current = pts[-1]
                i += 2
        elif t == "Z":
            if first is not None and current is not None:
                _draw_line(buf, w, h, current[0], current[1], first[0], first[1], color, width)
            current = None
            i += 1
        else:
            i += 1
    for j in range(len(pts) - 1):
        _draw_line(buf, w, h, pts[j][0], pts[j][1], pts[j + 1][0], pts[j + 1][1], color, width)


def _draw_text(buf, w, h, x, y, text, font_size, color):
    scale = max(1, font_size) / 7.0
    cx = x
    skipped = 0
    for ch in str(text):
        glyph = _FONT_GLYPHS.get(ch)
        if glyph is None:
            skipped += 1
            cx += 6 * scale
            continue
        for row in range(7):
            for col in range(5):
                if glyph[row][col] == "#":
                    _fill_rect(buf, w, h, cx + col * scale, y + row * scale, max(1, scale), max(1, scale), color)
        cx += 6 * scale
    return skipped


def svg_to_png_fallback(svg_path, png_path, scale=2):
    """解析自产 SVG 并光栅化几何（线/矩形/圆/路径/数字刻度），无文本层。"""
    try:
        root = ET.parse(svg_path).getroot()
    except Exception as e:
        return False, "SVG 解析失败: %s" % e
    vb = root.get("viewBox", "")
    parts = vb.split()
    try:
        w = int(float(parts[2])) if len(parts) >= 4 else 800
        h = int(float(parts[3])) if len(parts) >= 4 else 400
    except Exception:
        w, h = 800, 400
    W, H = w * scale, h * scale
    buf = [(255, 255, 255)] * (W * H)
    skipped_text = 0

    def _f(e):
        return e.get("fill")

    for e in root.iter():
        tag = e.tag.split("}")[-1]
        if tag in ("svg", "defs", "style", "g", "title"):
            continue
        if tag == "rect":
            x = float(e.get("x", 0)) * scale
            y = float(e.get("y", 0)) * scale
            rw = float(e.get("width", 0)) * scale
            rh = float(e.get("height", 0)) * scale
            f = _hex_color(e.get("fill"))
            s = _hex_color(e.get("stroke"))
            sw = float(e.get("stroke-width", 1)) * scale
            if f:
                _fill_rect(buf, W, H, x, y, rw, rh, f)
            if s:
                _stroke_rect(buf, W, H, x, y, rw, rh, s, sw)
        elif tag == "line":
            x1 = float(e.get("x1", 0)) * scale
            y1 = float(e.get("y1", 0)) * scale
            x2 = float(e.get("x2", 0)) * scale
            y2 = float(e.get("y2", 0)) * scale
            s = _hex_color(e.get("stroke"))
            if s:
                sw = float(e.get("stroke-width", 1)) * scale
                _draw_line(buf, W, H, x1, y1, x2, y2, s, sw)
        elif tag == "circle":
            cx = float(e.get("cx", 0)) * scale
            cy = float(e.get("cy", 0)) * scale
            r = float(e.get("r", 0)) * scale
            f = _hex_color(e.get("fill"))
            s = _hex_color(e.get("stroke"))
            if f:
                _fill_circle(buf, W, H, cx, cy, r, f)
            if s:
                pass
        elif tag == "path":
            d = e.get("d", "")
            s = _hex_color(e.get("stroke"))
            f = _hex_color(e.get("fill"))
            sw = float(e.get("stroke-width", 1)) * scale
            if s:
                _stroke_path(buf, W, H, d, s, sw, scale)
            if f and "Z" in d:
                # 三角形等闭合图形：近似填充（取路径点做凸包太复杂，此处仅描边）
                pass
        elif tag == "text":
            x = float(e.get("x", 0)) * scale
            y = float(e.get("y", 0)) * scale
            fs = float(e.get("font-size", 9)) * scale
            col = _hex_color(e.get("fill")) or (0, 0, 0)
            text = "".join(t.text or "" for t in e.iter())
            skipped_text += _draw_text(buf, W, H, x, y, text, fs, col)

    # 写 PNG（8-bit RGB，无 alpha）
    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)

    raw = bytearray()
    for y in range(H):
        raw.append(0)
        for x in range(W):
            r, g, b = buf[y * W + x]
            raw += bytes((r, g, b))
    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + \
        chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    d = os.path.dirname(os.path.abspath(png_path)) or "."
    os.makedirs(d, exist_ok=True)
    with open(png_path, "wb") as f:
        f.write(png)
    return True, "geometry-only (skipped_text=%d)" % skipped_text


# --------------------------------------------------------------------------
# 导出（外部渲染器优先，纯标准库兜底）
# --------------------------------------------------------------------------

def _run(cmd, timeout=180):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return None, b"", b"tool not found"
    except Exception as e:
        return -999, b"", str(e).encode("utf-8", "replace")


def _try_png_external(svg, png):
    attempts = [
        ["rsvg-convert", "-w", "1600", "-o", png, svg],
        ["inkscape", svg, "--export-type=png", "--export-filename=" + png, "--export-width=1600"],
    ]
    for cmd in attempts:
        rc, _o, _e = _run(cmd)
        if rc == 0 and os.path.exists(png) and os.path.getsize(png) > 0:
            return " ".join(cmd)
    code = ("import cairosvg,sys;"
            "cairosvg.svg2png(url=sys.argv[1],write_to=sys.argv[2],output_width=1600)")
    rc, _o, _e = _run([sys.executable, "-c", code, svg, png])
    if rc == 0 and os.path.exists(png) and os.path.getsize(png) > 0:
        return "cairosvg"
    return None


def _try_pdf_external(svg, pdf):
    attempts = [
        ["rsvg-convert", "-f", "pdf", "-o", pdf, svg],
        ["inkscape", svg, "--export-type=pdf", "--export-filename=" + pdf],
    ]
    for cmd in attempts:
        rc, _o, _e = _run(cmd)
        if rc == 0 and os.path.exists(pdf) and os.path.getsize(pdf) > 0:
            return " ".join(cmd)
    code = ("import cairosvg,sys;cairosvg.svg2pdf(url=sys.argv[1],write_to=sys.argv[2])")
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
    tool_png = _try_png_external(svg_path, png)
    if tool_png:
        records.append({"path": base + ".png", "format": "png", "width_px": w_px,
                        "height_px": h_px, "dpi": None, "color_space": "RGB",
                        "font_check": "rasterized", "tool": tool_png, "status": "ok", "note": ""})
    else:
        ok, note = svg_to_png_fallback(svg_path, png)
        if ok and os.path.exists(png) and os.path.getsize(png) > 0:
            records.append({"path": base + ".png", "format": "png", "width_px": w_px,
                            "height_px": h_px, "dpi": None, "color_space": "RGB",
                            "font_check": "none", "tool": "stdlib-rasterizer",
                            "status": "ok(fallback)", "note": note})
        else:
            records.append({"path": base + ".png", "format": "png", "status": "failed",
                            "reason": "无可用渲染器且内置光栅化失败", "note": note})
    tool_pdf = _try_pdf_external(svg_path, pdf)
    if tool_pdf:
        records.append({"path": base + ".pdf", "format": "pdf", "tool": tool_pdf,
                        "status": "ok", "font_check": "embedded-or-subset", "note": ""})
    else:
        records.append({"path": base + ".pdf", "format": "pdf", "status": "failed",
                        "reason": "未找到可用渲染器", "note": "保留 SVG 源文件，不伪造 PDF"})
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
    if res.get("status") not in ("complete", "partial", "failed", "insufficient_evidence", "input_error"):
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
        if str(ef.get("status", "")).startswith("ok"):
            full = os.path.join(output_dir, os.path.basename(ef.get("path", "")))
            if not os.path.exists(full):
                issues.append("导出文件缺失: %s" % ef.get("path"))
    return issues, warnings


def merge_result(result_path, spec_path, work_dir):
    res = load_json(result_path)
    if res is None:
        res = make_skeleton({"case_id": "unknown", "case_keys": [], "output_contract": None})
    spec = load_json(spec_path) if spec_path else None
    if isinstance(spec, dict):
        res["evidence_map"] = spec.get("evidence_map", [])
        res["provenance"] = spec.get("provenance", [])
        res["sources"] = spec.get("sources", [])
        res["plot_spec_path"] = spec_path
        panels = spec.get("figure", {}).get("panels", [])
        if panels:
            res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
            res["editable_source_files"] = [{
                "path": "figure.svg", "kind": "svg", "layers": True,
                "editable_text": True, "note": "plot_spec 按列名引用数据，改标签/范围只改 spec",
            }]
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 plot_spec 的 evidence_map/provenance/sources 到 result.json",
    })
    if res.get("errors"):
        res["status"] = "failed"
    elif not res.get("primary_outputs") and not res.get("editable_source_files"):
        res["status"] = "failed"
    elif res.get("uncertainty"):
        res["status"] = "partial"
    elif any(str(e.get("status", "")).startswith("failed") for e in res.get("export_files", [])):
        res["status"] = "partial"
    else:
        res["status"] = "complete"
    res.setdefault("runtime", {})["finished_at"] = now_iso()
    save_json(result_path, res)
    return res


def build_plan(summary, datasets, spec, warnings):
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": summary.get("case_id", "unknown"),
        "created_at": now_iso(),
        "goal": "电池充放电与循环性能作图",
        "plot_types": [p.get("kind") for p in spec.get("figure", {}).get("panels", [])],
        "steps": [
            {"no": 1, "action": "scaffold", "input": "/input/case.json + /input/task.md",
             "output": "/app/output/result.json", "note": "先落盘 partial 骨架"},
            {"no": 2, "action": "extract", "input": "材料数据文件",
             "output": "dataset.json + plot_spec.json", "note": "数据层与视图层分离"},
            {"no": 3, "action": "check", "input": "plot_spec + dataset",
             "output": "校验报告", "note": "渲染前校验列绑定/轴量纲/图例同源"},
            {"no": 4, "action": "render", "input": "plot_spec + dataset",
             "output": "figure.svg"},
            {"no": 5, "action": "export", "input": "figure.svg", "output": "figure.png/pdf"},
            {"no": 6, "action": "merge", "input": "result.json + 产物", "output": "终版 result.json"},
        ],
        "data_sources": spec.get("sources", []),
        "assumptions": [],
        "decisions": spec.get("decisions", []),
        "warnings": warnings,
    }


# --------------------------------------------------------------------------
# 阶段编排
# --------------------------------------------------------------------------

def stage_scaffold(input_dir, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, _materials, _warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    res = make_skeleton(summary, now_iso())
    if summary["case_id"] == "unknown" and not summary.get("case_keys"):
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
    save_json(os.path.join(out_dir, "result.json"), res)
    return {"ok": True, "case_id": res["case_id"], "summary": summary}


def stage_extract(input_dir, out_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    datasets = []
    tabular_meta = {}
    errors = []
    for m in materials:
        rows, note = ingest_material(m)
        if rows is None:
            if note and "unsupported" not in note:
                errors.append({"file": os.path.basename(m), "reason": note})
            continue
        ds, err = build_dataset(summary["case_id"], m, rows, note)
        if ds is None:
            errors.append({"file": os.path.basename(m), "reason": err or "无法构建 dataset"})
            continue
        datasets.append(ds)
        tabular_meta[ds["source_ref"]] = (rows, _delim_of(m, rows, note))
        save_json(os.path.join(work_dir, "dataset.json" if len(datasets) == 1
                               else "dataset_%d.json" % len(datasets)), ds)
    spec, spec_warnings = build_plot_spec(summary, datasets, materials, tabular_meta)
    save_json(os.path.join(work_dir, "plot_spec.json"), spec)
    plan = build_plan(summary, datasets, spec, spec_warnings + [w for w in warnings])
    save_json(os.path.join(work_dir, "plan.json"), plan)

    result_path = os.path.join(out_dir, "result.json")
    res = load_json(result_path) or make_skeleton(summary)
    res["sources"] = spec.get("sources", [])
    for e in errors:
        res.setdefault("errors", []).append({"stage": "extract", **e})
    for w in warnings + spec_warnings:
        res.setdefault("uncertainty", []).append({"item": "extract", "reason": w, "impact": "", "mitigation": ""})
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "extract",
        "detail": "写入 dataset.json + plot_spec.json + plan.json",
    })
    save_json(result_path, res)
    return {"ok": True, "datasets": len(datasets), "panels": len(spec["figure"]["panels"]),
            "errors": errors, "warnings": spec_warnings}


def _delim_of(path, rows, note):
    if note and note.startswith("delimiter="):
        m = re.search(r"delimiter=(.*?)(?:\s+encoding=|$)", note)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                return m.group(1)
    return ","


def stage_check(spec_path, dataset_path):
    spec = load_json(spec_path)
    if not spec:
        return {"ok": False, "issues": ["spec 缺失或不可解析"], "warnings": []}
    spec_dir = os.path.dirname(os.path.abspath(spec_path))
    dmap = _load_dataset_map(spec, spec_dir, dataset_path)
    issues, warnings = check_spec(spec, dmap)
    return {"ok": not issues, "issues": issues, "warnings": warnings}


def stage_render(spec_path, dataset_path, svg_path):
    spec = load_json(spec_path)
    if not spec:
        return {"ok": False, "error": "spec 缺失或不可解析"}
    spec_dir = os.path.dirname(os.path.abspath(spec_path))
    dmap = _load_dataset_map(spec, spec_dir, dataset_path)
    render_svg(spec, dmap, svg_path)
    inv = svg_inventory(svg_path)
    return {"ok": True, "out": svg_path, **inv}


def stage_run(input_dir, out_dir, work_dir):
    """编排全流程，任一步异常都保留已写产物并记录。"""
    log = []
    try:
        r = stage_scaffold(input_dir, out_dir, work_dir)
        log.append({"stage": "scaffold", "ok": r["ok"]})
    except Exception as e:
        return {"ok": False, "error": "scaffold: %s" % e, "log": log}
    try:
        r = stage_extract(input_dir, out_dir, work_dir)
        log.append({"stage": "extract", "ok": r["ok"], "detail": r})
    except Exception as e:
        log.append({"stage": "extract", "ok": False, "error": str(e)})
    spec_path = os.path.join(work_dir, "plot_spec.json")
    dataset_path = os.path.join(work_dir, "dataset.json")
    if os.path.exists(spec_path):
        try:
            c = stage_check(spec_path, dataset_path)
            log.append({"stage": "check", "ok": c["ok"], "detail": c})
        except Exception as e:
            log.append({"stage": "check", "ok": False, "error": str(e)})
        svg_path = os.path.join(out_dir, "figure.svg")
        try:
            r = stage_render(spec_path, dataset_path, svg_path)
            log.append({"stage": "render", "ok": r["ok"]})
        except Exception as e:
            log.append({"stage": "render", "ok": False, "error": str(e)})
        if os.path.exists(svg_path):
            try:
                records = export_svg(svg_path, out_dir, work_dir)
                res = load_json(os.path.join(out_dir, "result.json")) or {}
                res["export_files"] = records
                save_json(os.path.join(out_dir, "result.json"), res)
                log.append({"stage": "export", "ok": True, "detail": records})
            except Exception as e:
                log.append({"stage": "export", "ok": False, "error": str(e)})
    try:
        res = merge_result(os.path.join(out_dir, "result.json"), spec_path, work_dir)
        log.append({"stage": "merge", "ok": True, "status": res.get("status")})
    except Exception as e:
        log.append({"stage": "merge", "ok": False, "error": str(e)})
    return {"ok": True, "log": log}
