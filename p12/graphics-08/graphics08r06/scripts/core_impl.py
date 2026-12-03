#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 生物实验样本计数与误差线绘图 Skill 的实现层。

只依赖 Python 标准库。外部渲染器（rsvg-convert / inkscape / chromium 等）
通过 subprocess 探测调用，缺失时如实降级，不伪造产物。

设计核心：先产出可复核的中间表示（plan.json / figure_model.json），
再据中间表示确定性渲染。每条数据结论都带 locator（文件:行号）与
逐字 quote，图元通过 data-evidence-id 与 evidence_map 互指。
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

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)

DEFAULT_PALETTE = [
    "#1f77b4", "#d62728", "#2ca02c", "#9467bd",
    "#ff7f0e", "#17becf", "#8c564b", "#e377c2",
]
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB，超限跳过并记录


# --------------------------------------------------------------------------
# 基础 I/O（容错：BOM、坏编码、坏 JSON 均不崩溃）
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path):
    """读取 JSON，任何错误返回 None 并附带错误字符串。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception as exc:  # noqa: BLE001
        return None


def save_json(path, obj):
    """原子写盘：先写临时文件再替换，避免留下半成品。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def read_text(path):
    """按多种编码容错读取文本，返回 (text, encoding)。"""
    try:
        raw = open(path, "rb").read()
    except Exception:  # noqa: BLE001
        return "", "read_error"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin-1"):
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", "replace"), "utf-8-replace"


def discover_inputs(input_dir):
    """发现 /input 下的 case.json、task.md 与材料文件，返回
    (case_path, task_path, materials, warnings)。不假设固定文件名。"""
    warnings = []
    case_path = None
    task_path = None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    try:
        names = sorted(os.listdir(input_dir))
    except Exception as exc:  # noqa: BLE001
        return None, None, [], ["无法列出输入目录: %s" % exc]

    for name in names:
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            for sub in sorted(os.listdir(full)):
                sp = os.path.join(full, sub)
                if os.path.isfile(sp):
                    materials.append(sp)
            continue
        low = name.lower()
        if low == "case.json":
            case_path = full
        elif low == "task.md":
            task_path = full
        elif name.endswith(".json") and case_path is None and "case" in low:
            case_path = full
        else:
            materials.append(full)

    # case.json 内也可能显式给出材料路径
    if case_path:
        case = load_json(case_path)
        if isinstance(case, dict):
            for key in ("materials", "files", "inputs", "data_files"):
                val = case.get(key)
                if isinstance(val, list):
                    for it in val:
                        if isinstance(it, str):
                            p = it if os.path.isabs(it) else os.path.join(input_dir, it)
                            if os.path.isfile(p) and p not in materials:
                                materials.append(p)
                        elif isinstance(it, dict) and isinstance(it.get("path"), str):
                            p = it["path"] if os.path.isabs(it["path"]) else os.path.join(input_dir, it["path"])
                            if os.path.isfile(p) and p not in materials:
                                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    """读取 case.json / task.md，抽取案例标识与 output_contract。"""
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "output_contract": None,
        "task_title": "",
        "warnings": [],
    }
    if case_path and os.path.isfile(case_path):
        case = load_json(case_path)
        if isinstance(case, dict):
            summary["case_keys"] = sorted(k for k in case.keys() if not k.startswith("_"))
            for k in ("case_id", "id", "challenge_id"):
                v = case.get(k)
                if isinstance(v, str) and v:
                    summary["case_id"] = v
                    break
            oc = case.get("output_contract")
            if oc is not None:
                summary["output_contract"] = oc
            for k in ("task", "description", "instructions", "prompt"):
                v = case.get(k)
                if isinstance(v, str) and v:
                    summary["task_title"] = v[:200]
                    break
    if task_path and os.path.isfile(task_path):
        text, _ = read_text(task_path)
        if text:
            m = re.search(r"#\s*(.+)", text)
            if m and not summary["task_title"]:
                summary["task_title"] = m.group(1).strip()
            # 兜底：从任务文本中识别 case_id / output_contract 字段名
            if summary["case_id"] == "unknown":
                m2 = re.search(r"challenge[-_ ]id[：:\s]*([A-Za-z0-9\-_]+)", text, re.I)
                if m2:
                    summary["case_id"] = m2.group(1)
    return summary


# --------------------------------------------------------------------------
# 数据表解析（CSV / TSV / JSON / 文本表格）
# --------------------------------------------------------------------------

def _looks_like_header(cells):
    if not cells:
        return False
    numeric = 0
    for c in cells:
        if c == "" or c is None:
            continue
        try:
            float(str(c).strip())
            numeric += 1
        except ValueError:
            pass
    return numeric <= max(1, len(cells) // 2)


def parse_delimited(text, path):
    """用 csv 模块解析，自动探测分隔符，返回 (header, rows, delimiter)。"""
    sample = text[:20000]
    best = None
    for delim in (",", "\t", ";"):
        try:
            sniffer = csv.Sniffer()
            dialect = sniffer.sniff(sample, delimiters=delim)
            rows = list(csv.reader(io.StringIO(text), dialect))
            # 检查列数一致性
            widths = {len(r) for r in rows if r}
            if not widths:
                continue
            score = len(rows) * (1.0 / len(widths))
            if best is None or score > best[0]:
                best = (score, rows, delim)
        except Exception:  # noqa: BLE001
            try:
                rows = list(csv.reader(io.StringIO(text), delimiter=delim))
                widths = {len(r) for r in rows if r}
                if widths:
                    score = len(rows) * (1.0 / len(widths))
                    if best is None or score > best[0]:
                        best = (score, rows, delim)
            except Exception:  # noqa: BLE001
                continue
    if not best:
        return None, None, None
    _, rows, delim = best
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return None, None, delim
    if _looks_like_header(rows[0]):
        header = [str(c).strip() for c in rows[0]]
        data = rows[1:]
    else:
        header = ["col%d" % i for i in range(len(rows[0]))]
        data = rows
    return header, data, delim


def parse_text_table(text):
    """解析竖线或空白分隔的文本表格。"""
    lines = [ln.rstrip("\r\n") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return None, None, "text"
    if all("|" in ln for ln in lines[:3]) or "|" in lines[0]:
        rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines]
        delim = "|"
    else:
        rows = [re.split(r"\s{2,}|\t+", ln.strip()) for ln in lines]
        delim = "ws"
        # 若只有单空格分隔且列数稳定，退化为单空格
        if any(len(r) < 2 for r in rows):
            rows = [ln.split() for ln in lines]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return None, None, delim
    if _looks_like_header(rows[0]):
        header = [str(c).strip() for c in rows[0]]
        data = rows[1:]
    else:
        header = ["col%d" % i for i in range(len(rows[0]))]
        data = rows
    return header, data, delim


def normalize_json_rows(obj):
    """把常见 JSON 结构归一化为 (header, rows)。rows 为 list[dict]。"""
    if isinstance(obj, list):
        items = obj
        header = sorted({k for it in items if isinstance(it, dict) for k in it.keys()})
        return header, [it if isinstance(it, dict) else {} for it in items]
    if isinstance(obj, dict):
        # 列式结构：{"columns": [...], "data": [[...], ...]}
        if isinstance(obj.get("columns"), list) and isinstance(obj.get("data"), list):
            cols = [str(c) for c in obj["columns"]]
            rows = []
            for rec in obj["data"]:
                if isinstance(rec, list):
                    rows.append({cols[i]: rec[i] for i in range(min(len(cols), len(rec)))})
                elif isinstance(rec, dict):
                    rows.append(rec)
            return cols, rows
        for key in ("data", "rows", "values", "records", "items"):
            if isinstance(obj.get(key), list):
                return normalize_json_rows(obj[key])
        if isinstance(obj.get("table"), dict):
            return normalize_json_rows(obj["table"])
        # 单行对象
        return sorted(obj.keys()), [obj]
    return None, []


def parse_table(path):
    """把单个材料文件解析为表格，返回 dict 或 None。"""
    text, enc = read_text(path)
    if not text:
        return {"path": path, "kind": "empty", "rows": [], "warning": "文件为空或不可读"}
    stripped = text.lstrip("\ufeff").strip()
    if stripped.startswith("{") or stripped.startswith("["):
        obj = load_json(path)
        if obj is None:
            return {"path": path, "kind": "json_error", "rows": [],
                    "warning": "JSON 解析失败"}
        header, rows = normalize_json_rows(obj)
        return {"path": path, "kind": "json", "header": header,
                "rows": rows, "encoding": enc}
    if "\t" in text or "," in text or ";" in text:
        header, rows, delim = parse_delimited(text, path)
        if rows is not None:
            kind = "csv" if delim == "," else ("tsv" if delim == "\t" else "csv")
            return {"path": path, "kind": kind, "header": header,
                    "rows": rows, "delimiter": delim, "encoding": enc}
    header, rows, delim = parse_text_table(text)
    if rows is not None:
        return {"path": path, "kind": "text", "header": header,
                "rows": rows, "delimiter": delim, "encoding": enc}
    return {"path": path, "kind": "unparsed", "rows": [],
            "warning": "无法解析为表格，前 120 字已保存供人工阅读",
            "preview": text[:120]}


def parse_embedded_table(case):
    """从 case.json 内嵌 data/table 字段提取表格。"""
    if not isinstance(case, dict):
        return None
    for key in ("data", "table", "rows", "values"):
        val = case.get(key)
        if val is not None:
            if isinstance(val, (list, dict)):
                header, rows = normalize_json_rows(val)
                return {"path": "case.json", "kind": "embedded_json",
                        "header": header, "rows": rows}
            if isinstance(val, str):
                header, rows, delim = parse_delimited(val, "case.json")
                if rows is not None:
                    return {"path": "case.json", "kind": "embedded_csv",
                            "header": header, "rows": rows, "delimiter": delim}
    return None


# --------------------------------------------------------------------------
# 模式识别：把列映射到 group/value/error/n
# --------------------------------------------------------------------------

GROUP_KEYS = {"group", "groups", "treatment", "condition", "category", "categories",
              "组", "组别", "处理", "条件", "分组", "样本", "sample", "label", "name",
              "x", "xlabel", "time", "day", "days", "时间", "天数"}
VALUE_KEYS = {"mean", "value", "values", "average", "avg", "count", "counts",
              "计数", "均值", "平均值", "数值", "表达", "y", "cells", "cfu",
              "colony", "colonies", "细胞", "菌落"}
ERROR_KEYS = {"sd", "std", "stddev", "sem", "se", "ste", "error", "errors", "err",
              "ci", "标准差", "标准误", "误差"}
ERRLO_KEYS = {"lower", "low", "ci_low", "ci_lo", "下限", "ci下限", "ll", "lcl"}
ERRHI_KEYS = {"upper", "high", "ci_high", "ci_hi", "上限", "ci上限", "ul", "ucl"}
N_KEYS = {"n", "sample_n", "n_value", "samples", "replicates", "reps",
          "样本数", "样本量", "例数", "重复", "n值", "replicates_n"}


def _norm_header(h):
    if h is None:
        return ""
    return re.sub(r"[\s\(\)（）\[\]\[\]\.\-_/\\]+", "", str(h)).lower()


def detect_schema(header, rows):
    """把表头映射到结构化字段。返回 dict，含 confidence。"""
    mapping = {"group_col": None, "value_col": None, "error_col": None,
               "error_lo_col": None, "error_hi_col": None, "n_col": None,
               "unit_col": None, "color_col": None, "series_col": None,
               "confidence": {}}
    if not header:
        return mapping
    norm = [_norm_header(h) for h in header]
    for i, n in enumerate(norm):
        if mapping["group_col"] is None and any(k in n for k in GROUP_KEYS):
            mapping["group_col"] = i
        elif mapping["value_col"] is None and any(k in n for k in VALUE_KEYS):
            mapping["value_col"] = i
        elif mapping["error_hi_col"] is None and any(k in n for k in ERRHI_KEYS):
            mapping["error_hi_col"] = i
        elif mapping["error_lo_col"] is None and any(k in n for k in ERRLO_KEYS):
            mapping["error_lo_col"] = i
        elif mapping["error_col"] is None and any(k in n for k in ERROR_KEYS):
            mapping["error_col"] = i
        elif mapping["n_col"] is None and n in N_KEYS:
            mapping["n_col"] = i
        elif mapping["unit_col"] is None and n in ("unit", "单位"):
            mapping["unit_col"] = i
        elif mapping["color_col"] is None and n in ("color", "colour", "颜色"):
            mapping["color_col"] = i
        elif mapping["series_col"] is None and n in ("series", "group2", "subgroup", "亚组"):
            mapping["series_col"] = i
    # 置信度标注
    for f in ("group_col", "value_col", "error_col", "n_col"):
        mapping["confidence"][f] = "confirmed" if mapping[f] is not None else "unknown"
    # 若 group_col 缺失：取第一个非数值列
    if mapping["group_col"] is None and rows:
        for i in range(len(header)):
            try:
                float(str(rows[0][i]).strip())
            except (ValueError, IndexError, TypeError):
                mapping["group_col"] = i
                mapping["confidence"]["group_col"] = "inferred"
                break
    # 若 value_col 缺失：取第一个数值列
    if mapping["value_col"] is None and rows:
        for i in range(len(header)):
            if i == mapping["group_col"]:
                continue
            try:
                float(str(rows[0][i]).strip())
                mapping["value_col"] = i
                mapping["confidence"]["value_col"] = "inferred"
                break
            except (ValueError, IndexError, TypeError):
                continue
    return mapping


def coerce_number(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "").replace("%", "")
    if s in ("", "-", "NA", "N/A", "nan", "NaN", "null", "None", "—", "－"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def error_type_from_header(header, error_col):
    if header is None or error_col is None:
        return "not_reported"
    n = _norm_header(header[error_col])
    if any(k in n for k in ("sem", "se", "ste", "标准误")):
        return "sem"
    if any(k in n for k in ("sd", "std", "stddev", "标准差")):
        return "sd"
    if any(k in n for k in ("ci", "置信")):
        return "ci"
    return "unspecified"


# --------------------------------------------------------------------------
# 中间表示一：plan.json（抽取计划与决策，可独立复核）
# --------------------------------------------------------------------------

def build_plan(case_id, inputs, tables, mapping, decisions, open_questions):
    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "generated_at": now_iso(),
        "inputs": inputs,
        "data_sources": [
            {
                "path": t["path"], "kind": t["kind"],
                "n_rows": len(t.get("rows", [])),
                "header": t.get("header"),
                "warning": t.get("warning"),
            } for t in tables
        ],
        "schema": {
            "group_col": mapping["group_col"],
            "value_col": mapping["value_col"],
            "error_col": mapping["error_col"],
            "error_lo_col": mapping["error_lo_col"],
            "error_hi_col": mapping["error_hi_col"],
            "n_col": mapping["n_col"],
            "unit_col": mapping["unit_col"],
            "series_col": mapping["series_col"],
            "confidence": mapping["confidence"],
        },
        "decisions": decisions,
        "open_questions": open_questions,
    }


# --------------------------------------------------------------------------
# 中间表示二：figure_model.json（已解析值，渲染的唯一事实来源）
# --------------------------------------------------------------------------

def _cell(row, idx):
    if idx is None:
        return None
    if isinstance(row, dict):
        keys = list(row.keys())
        if idx < len(keys):
            return row[keys[idx]]
        return None
    if idx < len(row):
        return row[idx]
    return None


def build_model(case_id, title, table, mapping, evidence, flags):
    """把一张已解析表格渲染为 figure_model。evidence 为证据映射回填。"""
    header = table.get("header") or []
    rows = table.get("rows") or []
    source_ref = os.path.basename(table["path"])

    # 单位从列名或 unit_col 取
    unit = None
    if mapping.get("unit_col") is not None:
        unit = _cell(rows[0], mapping["unit_col"]) if rows else None
    y_label = header[mapping["value_col"]] if mapping["value_col"] is not None else "值"

    categories = []
    seen = set()
    bars = []
    for r_i, row in enumerate(rows):
        g = _cell(row, mapping["group_col"])
        g = str(g).strip() if g is not None else ("#%d" % (r_i + 1))
        if g not in seen:
            seen.add(g)
            categories.append(g)
        value = coerce_number(_cell(row, mapping["value_col"]))
        if value is None:
            continue
        err = coerce_number(_cell(row, mapping["error_col"]))
        err_lo = coerce_number(_cell(row, mapping["error_lo_col"]))
        err_hi = coerce_number(_cell(row, mapping["error_hi_col"]))
        n = None
        nv = _cell(row, mapping["n_col"])
        if nv is not None:
            nn = coerce_number(nv)
            n = int(nn) if nn is not None and float(nn).is_integer() else nn
        et = error_type_from_header(header, mapping["error_col"])
        if err_lo is not None or err_hi is not None:
            if et == "unspecified":
                et = "ci"
        series = _cell(row, mapping["series_col"])
        color = _cell(row, mapping["color_col"])
        ev_id = None
        if evidence and isinstance(evidence, list) and r_i < len(evidence):
            ev_id = evidence[r_i].get("id")
        bar = {
            "category": g,
            "value": value,
            "error": err,
            "error_lo": err_lo if err_lo is not None else err,
            "error_hi": err_hi if err_hi is not None else err,
            "error_type": et,
            "n": n,
            "series": str(series).strip() if series is not None else None,
            "color": str(color).strip() if color is not None else None,
            "evidence_id": ev_id,
        }
        bars.append(bar)

    # 归一化为 series 结构（单序列最常见；多序列用于分组柱）
    series_map = {}
    for i, b in enumerate(bars):
        key = b["series"] or "__single__"
        series_map.setdefault(key, []).append(b)
    series_list = []
    for s_i, (skey, sdata) in enumerate(series_map.items()):
        color = next((b["color"] for b in sdata if b["color"]), None)
        if not color:
            color = DEFAULT_PALETTE[s_i % len(DEFAULT_PALETTE)]
        series_list.append({
            "id": "s%d" % (s_i + 1),
            "label": None if skey == "__single__" else skey,
            "color": color,
            "data": sdata,
        })

    n_series = len(series_list)
    show_n = any(b["n"] is not None for b in bars)
    show_values = flags.get("show_values", len(bars) <= 24)
    show_error = any((b["error"] is not None) or (b["error_lo"] is not None) or (b["error_hi"] is not None) for b in bars)

    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "figure_type": "bar_with_error",
        "title": title or "生物实验样本计数与误差线",
        "caption": None,
        "axes": {
            "x": {"label": header[mapping["group_col"]] if mapping["group_col"] is not None else "组别",
                  "categories": categories},
            "y": {"label": y_label, "unit": unit, "min": 0, "max": None, "log_scale": False},
        },
        "series": series_list,
        "legend": [{"id": s["id"], "label": s["label"], "color": s["color"]}
                   for s in series_list if s["label"]],
        "flags": {"show_n": show_n, "show_values": show_values,
                  "show_error": show_error, "n_series": n_series},
        "source_ref": source_ref,
        "source_path": table["path"],
    }


# --------------------------------------------------------------------------
# 证据与溯源
# --------------------------------------------------------------------------

def build_evidence_map(table, mapping):
    """每行数据生成一条证据（locator=文件:行号，quote=逐字原文行）。"""
    path = table["path"]
    rows = table.get("rows") or []
    header = table.get("header") or []
    raw_lines = None
    if table.get("kind") not in ("json", "embedded_json"):
        text, _ = read_text(path)
        if text:
            raw_lines = text.splitlines()
    evs = []
    for r_i, row in enumerate(rows):
        # 定位原始行号：CSV/TSV/文本表时 header 占第 1 行，数据从第 2 行起
        line_no = r_i + 2 if raw_lines is not None and header else (r_i + 1)
        if raw_lines is not None and 0 <= line_no - 1 < len(raw_lines):
            quote = raw_lines[line_no - 1].strip()
        elif isinstance(row, dict):
            quote = json.dumps(row, ensure_ascii=False)
        else:
            quote = " | ".join(str(c) for c in row)
        claim_bits = []
        for f, idx in (("group", mapping["group_col"]), ("value", mapping["value_col"]),
                       ("error", mapping["error_col"]), ("error_lo", mapping["error_lo_col"]),
                       ("error_hi", mapping["error_hi_col"]), ("n", mapping["n_col"])):
            v = _cell(row, idx)
            if v is not None and str(v).strip() != "":
                claim_bits.append("%s=%s" % (f, str(v).strip()))
        ev = {
            "id": "ev_%03d" % (r_i + 1),
            "claim_kind": "data_row",
            "claim": "; ".join(claim_bits),
            "source_ref": os.path.basename(path),
            "locator": {"file": os.path.basename(path), "line": line_no},
            "quote": quote,
            "status": "confirmed" if quote else "inferred",
            "basis": "text",
            "maps_to": [],
            "notes": "",
        }
        evs.append(ev)
    return evs


def slugify(s):
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "_", str(s), flags=re.UNICODE)
    return s.strip("_") or "x"


# --------------------------------------------------------------------------
# SVG 渲染（纯标准库，确定性）
# --------------------------------------------------------------------------

SVG_NS = "http://www.w3.org/2000/svg"


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def fmt_num(v, sig=4):
    if v is None:
        return ""
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    s = ("%%.%dg" % sig) % v
    if "e" in s or "E" in s:
        return s
    return s.rstrip("0").rstrip(".") if "." in s else s


def nice_ticks(lo, hi, n=6):
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo
    step_raw = span / max(n - 1, 1)
    if step_raw <= 0:
        step_raw = 1.0
    mag = 10 ** math.floor(math.log10(step_raw))
    norm = step_raw / mag
    if norm < 1.5:
        step = mag
    elif norm < 3.0:
        step = 2 * mag
    elif norm < 7.0:
        step = 5 * mag
    else:
        step = 10 * mag
    start = math.ceil(lo / step - 1e-9) * step
    ticks = []
    t = start
    while t <= hi + step * 1e-6:
        ticks.append(t)
        t += step
    return ticks, step


def _data_range(model):
    vals = []
    for s in model["series"]:
        for b in s["data"]:
            vals.append(b["value"])
            for k in ("error", "error_lo", "error_hi"):
                if b.get(k) is not None:
                    vals.append(b["value"] + b[k])
                    vals.append(b["value"] - b[k])
    if not vals:
        return 0.0, 1.0
    lo = min(vals)
    hi = max(vals)
    if lo > 0:
        lo = 0.0
    if hi <= 0:
        hi = 1.0
    return lo, hi


def render_svg(model):
    W = 1600
    H = 1000
    ML, MR, MT, MB = 150, 70, 150, 190
    ax = model["axes"]
    flags = model["flags"]
    categories = ax["x"]["categories"]
    series = model["series"]
    if not categories or not series or not any(s["data"] for s in series):
        # 空模型：仍产出合法 SVG，标注空数据
        return (_empty_svg(W, H, model.get("title", "")))

    lo, hi = _data_range(model)
    if ax["y"].get("min") is not None:
        lo = float(ax["y"]["min"]) if ax["y"]["min"] is not None else lo
    if ax["y"].get("max") is not None:
        hi = float(ax["y"]["max"])
    else:
        hi = hi * 1.20 if hi > 0 else 1.0
    if hi <= lo:
        hi = lo + 1.0

    px0, px1 = ML, W - MR
    py0, py1 = MT, H - MB
    plot_w = px1 - px0
    plot_h = py1 - py0

    def x_of(i):
        return px0 + plot_w * (i + 0.5) / len(categories)

    def y_of(v):
        return py1 - (v - lo) / (hi - lo) * plot_h

    n_cat = len(categories)
    n_ser = max(1, flags.get("n_series", len(series)))
    group_w = plot_w / n_cat
    bar_w = min(group_w * 0.72 / n_ser, 90.0)
    if bar_w < 4:
        bar_w = 4.0

    title = (model.get("title") or "").strip()
    if len(title) > 80:
        title = title[:77].rstrip() + "..."
    head = []
    head.append('<?xml version="1.0" encoding="UTF-8"?>\n')
    head.append('<svg xmlns="%s" width="%d" height="%d" viewBox="0 0 %d %d">\n'
                % (SVG_NS, W, H, W, H))
    head.append('  <title>%s</title>\n' % _esc(title))
    head.append('  <desc>生物实验样本计数与误差线柱状图；由 figure_model.json 确定性渲染，分图层可编辑。</desc>\n')
    head.append('  <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>\n' % (W, H))
    head.append('  <text x="%d" y="70" text-anchor="middle" font-family="DejaVu Sans,Arial,Helvetica,sans-serif" '
                'font-size="40" font-weight="bold" fill="#111111">%s</text>\n'
                % ((W // 2), _esc(title)))

    grid_parts = []
    ticks, _ = nice_ticks(lo, hi)
    for t in ticks:
        yy = y_of(t)
        grid_parts.append('    <line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e5e5e5" stroke-width="1"/>\n'
                          % (px0, yy, px1, yy))
        grid_parts.append('    <text x="%d" y="%.1f" text-anchor="end" font-family="DejaVu Sans,Arial,Helvetica,sans-serif" '
                          'font-size="26" fill="#333333">%s</text>\n'
                          % (px0 - 14, yy + 9, fmt_num(t)))

    axes_parts = []
    axes_parts.append('    <line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#333333" stroke-width="2"/>\n'
                      % (px0, y_of(lo), px1, y_of(lo)))
    axes_parts.append('    <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="2"/>\n'
                      % (px0, py0, px0, py1))
    y_label = ax["y"]["label"] or "值"
    if ax["y"].get("unit"):
        y_label = "%s (%s)" % (y_label, ax["y"]["unit"])
    axes_parts.append('    <text transform="translate(48,%d) rotate(-90)" text-anchor="middle" '
                      'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="30" fill="#111111">%s</text>\n'
                      % ((py0 + py1) // 2, _esc(y_label)))
    x_label = ax["x"]["label"] or "组别"
    axes_parts.append('    <text x="%d" y="%d" text-anchor="middle" font-family="DejaVu Sans,Arial,Helvetica,sans-serif" '
                      'font-size="30" fill="#111111">%s</text>\n'
                      % ((px0 + px1) // 2, H - 24, _esc(x_label)))

    bar_parts = []
    err_parts = []
    anno_parts = []
    long_labels = any(len(str(c)) > 8 for c in categories)
    for s_i, s in enumerate(series):
        color = s["color"]
        for b in s["data"]:
            cat = b["category"]
            if cat not in categories:
                continue
            ci = categories.index(cat)
            center = x_of(ci)
            offset = (s_i - (n_ser - 1) / 2.0) * bar_w
            bx = center + offset - bar_w / 2.0
            by = y_of(b["value"])
            base = y_of(lo)
            h = base - by
            eid = b.get("evidence_id") or ""
            bar_parts.append('    <rect class="bar" data-evidence-id="%s" data-source-ref="%s" x="%.1f" y="%.1f" '
                             'width="%.1f" height="%.1f" fill="%s" stroke="none"/>\n'
                             % (_esc(eid), _esc(model["source_ref"]), bx, by, bar_w, h, color))
            has_err = (b.get("error") is not None or b.get("error_lo") is not None
                       or b.get("error_hi") is not None)
            if flags.get("show_error") and has_err:
                lo_v = b["value"] - (b.get("error_lo") if b.get("error_lo") is not None else b.get("error") or 0)
                hi_v = b["value"] + (b.get("error_hi") if b.get("error_hi") is not None else b.get("error") or 0)
                ey0 = y_of(hi_v)
                ey1 = y_of(lo_v)
                cap = bar_w * 0.28
                cx = center + offset
                err_parts.append('    <line class="errorbar" data-evidence-id="%s" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                                 'stroke="#111111" stroke-width="2"/>\n'
                                 % (_esc(eid), cx, ey0, cx, ey1))
                err_parts.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#111111" stroke-width="2"/>\n'
                                 % (cx - cap, ey0, cx + cap, ey0))
                err_parts.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#111111" stroke-width="2"/>\n'
                                 % (cx - cap, ey1, cx + cap, ey1))
            top_y = by
            if flags.get("show_error") and b.get("error_hi") is not None:
                top_y = y_of(b["value"] + b["error_hi"])
            if flags.get("show_values"):
                anno_parts.append('    <text x="%.1f" y="%.1f" text-anchor="middle" '
                                  'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="22" fill="#111111">%s</text>\n'
                                  % (center + offset, by - 8, fmt_num(b["value"])))
            if flags.get("show_n") and b.get("n") is not None:
                anno_parts.append('    <text class="sample-n" data-evidence-id="%s" x="%.1f" y="%.1f" text-anchor="middle" '
                                  'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="22" font-style="italic" '
                                  'fill="#555555">n=%s</text>\n'
                                  % (_esc(eid), center + offset, top_y - 12 - (26 if flags.get("show_values") else 0),
                                     fmt_num(b["n"])))

    xlabel_parts = []
    for i, cat in enumerate(categories):
        cx = x_of(i)
        if long_labels:
            xlabel_parts.append('    <text x="%.1f" y="%d" text-anchor="end" transform="rotate(-32 %.1f %d)" '
                                'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="24" fill="#111111">%s</text>\n'
                                % (cx, H - MB + 62, cx, H - MB + 62, _esc(cat)))
        else:
            xlabel_parts.append('    <text x="%.1f" y="%d" text-anchor="middle" '
                                'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="24" fill="#111111">%s</text>\n'
                                % (cx, H - MB + 56, _esc(cat)))

    legend_parts = []
    if model.get("legend"):
        lx, ly = px1 - 20, MT + 40
        for lg in model["legend"]:
            legend_parts.append('    <rect x="%.1f" y="%.1f" width="28" height="28" fill="%s"/>\n'
                                % (lx - 260, ly - 22, lg["color"]))
            legend_parts.append('    <text x="%.1f" y="%.1f" text-anchor="start" '
                                'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="24" fill="#111111">%s</text>\n'
                                % (lx - 220, ly, _esc(lg["label"])))
            ly += 40

    out = []
    out.extend(head)
    out.append('  <g id="grid" class="layer">\n')
    out.extend(grid_parts)
    out.append('  </g>\n')
    out.append('  <g id="axes" class="layer">\n')
    out.extend(axes_parts)
    out.append('  </g>\n')
    out.append('  <g id="bars" class="layer">\n')
    out.extend(bar_parts)
    out.append('  </g>\n')
    out.append('  <g id="errorbars" class="layer">\n')
    out.extend(err_parts)
    out.append('  </g>\n')
    out.append('  <g id="annotations" class="layer">\n')
    out.extend(anno_parts)
    out.append('  </g>\n')
    out.append('  <g id="x-category-labels" class="layer">\n')
    out.extend(xlabel_parts)
    out.append('  </g>\n')
    if legend_parts:
        out.append('  <g id="legend" class="layer">\n')
        out.extend(legend_parts)
        out.append('  </g>\n')
    out.append('</svg>\n')
    return "".join(out)


def _empty_svg(W, H, title):
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             '<svg xmlns="%s" width="%d" height="%d" viewBox="0 0 %d %d">\n' % (SVG_NS, W, H, W, H),
             '  <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>\n' % (W, H),
             '  <text x="%d" y="%d" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="40" fill="#111111">%s</text>\n'
             % (W // 2, H // 2, _esc("无可渲染数据（%s）" % title)),
             '  <text x="%d" y="%d" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="24" fill="#666666">%s</text>\n'
             % (W // 2, H // 2 + 50, _esc("材料中未解析到可用的样本计数与误差数据")),
             '</svg>\n']
    return "".join(parts)


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        w = root.get("width")
        h = root.get("height")
        n_bars = len(root.findall(".//{%s}rect[@class='bar']" % SVG_NS))
        n_err = len(root.findall(".//{%s}line[@class='errorbar']" % SVG_NS))
        n_n = len(root.findall(".//{%s}text[@class='sample-n']" % SVG_NS))
        return {"parsed": True, "width": w, "height": h, "bars": n_bars,
                "errorbars": n_err, "n_labels": n_n}
    except Exception as exc:  # noqa: BLE001
        return {"parsed": False, "error": str(exc)}


# --------------------------------------------------------------------------
# 导出（探测外部工具，缺失时如实降级）
# --------------------------------------------------------------------------

def find_tool(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def _run(cmd, timeout=120):
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return exc


def export_svg(svg_path, out_dir, work_dir):
    """把 SVG 导出为 PNG/PDF。返回记录列表。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    inv = svg_inventory(svg_path)

    # PNG
    png_path = os.path.join(out_dir, base + ".png")
    png_rec = {"path": os.path.basename(png_path), "format": "png", "status": "failed",
               "width_px": None, "height_px": None, "dpi": None,
               "color_space": "RGB", "font_check": "unknown", "tool": None, "note": ""}
    rsvg = find_tool(["rsvg-convert"])
    if rsvg:
        res = _run([rsvg, "-w", "1600", "-h", "1000", "-o", png_path, svg_path])
        if isinstance(res, subprocess.CompletedProcess) and res.returncode == 0 and os.path.exists(png_path):
            png_rec.update({"status": "ok", "tool": "rsvg-convert", "width_px": 1600,
                            "height_px": 1000, "dpi": 300, "font_check": "rasterized"})
        else:
            png_rec["note"] = "rsvg-convert 导出失败"
    if png_rec["status"] != "ok":
        inkscape = find_tool(["inkscape"])
        if inkscape:
            res = _run([inkscape, svg_path, "--export-type=png", "--export-width=1600",
                        "--export-filename=%s" % png_path], timeout=180)
            if isinstance(res, subprocess.CompletedProcess) and res.returncode == 0 and os.path.exists(png_path):
                png_rec.update({"status": "ok", "tool": "inkscape", "width_px": 1600,
                                "height_px": 1000, "dpi": 300, "font_check": "rasterized"})
            else:
                png_rec["note"] = "inkscape 导出失败"
    if png_rec["status"] != "ok":
        chrom = find_tool(["chromium", "chromium-browser", "google-chrome", "chrome"])
        if chrom:
            res = _run([chrom, "--headless", "--disable-gpu", "--no-sandbox",
                        "--screenshot=%s" % png_path, "--window-size=1600,1000", svg_path],
                       timeout=180)
            if isinstance(res, subprocess.CompletedProcess) and os.path.exists(png_path):
                png_rec.update({"status": "ok", "tool": "chromium", "width_px": 1600,
                                "height_px": 1000, "dpi": 300, "font_check": "rasterized"})
            else:
                png_rec["note"] = "chromium 导出失败"
    if png_rec["status"] != "ok":
        png_rec["note"] = "未找到可用渲染器（rsvg-convert/inkscape/chromium），PNG 未生成"
    records.append(png_rec)

    # PDF
    pdf_path = os.path.join(out_dir, base + ".pdf")
    pdf_rec = {"path": os.path.basename(pdf_path), "format": "pdf", "status": "failed",
               "width_px": None, "height_px": None, "dpi": None,
               "color_space": "RGB", "font_check": "unknown", "tool": None, "note": ""}
    if rsvg:
        res = _run([rsvg, "-f", "pdf", "-o", pdf_path, svg_path])
        if isinstance(res, subprocess.CompletedProcess) and res.returncode == 0 and os.path.exists(pdf_path):
            pdf_rec.update({"status": "ok", "tool": "rsvg-convert", "font_check": "embedded",
                            "width_px": inv.get("width"), "height_px": inv.get("height")})
        else:
            pdf_rec["note"] = "rsvg-convert PDF 导出失败"
    if pdf_rec["status"] != "ok":
        inkscape = find_tool(["inkscape"])
        if inkscape:
            res = _run([inkscape, svg_path, "--export-type=pdf",
                        "--export-filename=%s" % pdf_path], timeout=180)
            if isinstance(res, subprocess.CompletedProcess) and res.returncode == 0 and os.path.exists(pdf_path):
                pdf_rec.update({"status": "ok", "tool": "inkscape", "font_check": "embedded",
                                "width_px": inv.get("width"), "height_px": inv.get("height")})
            else:
                pdf_rec["note"] = "inkscape PDF 导出失败"
    if pdf_rec["status"] != "ok":
        pdf_rec["note"] = "未找到可用渲染器，PDF 未生成"
    records.append(pdf_rec)

    # 校验 PDF 魔数
    for r in records:
        if r["status"] == "ok":
            p = os.path.join(out_dir, r["path"])
            try:
                with open(p, "rb") as fh:
                    head = fh.read(8)
                if r["format"] == "pdf" and not head.startswith(b"%PDF-"):
                    r["status"] = "failed"
                    r["note"] = "PDF 魔数校验失败"
            except Exception:  # noqa: BLE001
                r["status"] = "failed"
                r["note"] = "产物读取失败"
    return records


# --------------------------------------------------------------------------
# 契约、合并与校验
# --------------------------------------------------------------------------

def make_skeleton(summary, started_at):
    status = "partial"
    if not summary.get("case_id") or summary["case_id"] == "unknown":
        status = "partial"
    return {
        "case_id": summary.get("case_id", "unknown"),
        "status": status,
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
        "change_log": [{"time": now_iso(), "action": "scaffold",
                        "detail": "落盘 partial 结果骨架（前 3 分钟内必须完成）"}],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", []),
                    "case_id": summary.get("case_id", "unknown")},
    }


def apply_output_contract(result, contract):
    """把题目 output_contract 要求的字段原样补进 result（缺值 null/[]）。"""
    result.setdefault("output_contract", contract)
    if isinstance(contract, list):
        for f in contract:
            if isinstance(f, str) and f not in result:
                result[f] = None
    elif isinstance(contract, dict):
        fields = contract.get("fields") or contract.get("required") or contract.get("mandatory") or []
        if isinstance(fields, list):
            for f in fields:
                if isinstance(f, str) and f not in result:
                    result[f] = None
        for k, v in contract.items():
            if k in ("fields", "required", "mandatory"):
                continue
            if k not in result:
                result[k] = v if v is not None else []
    return result


def merge_result(result_path, evidence_path, model_path, work_dir):
    """把 evidence_map / figure_model 合并进 result.json。"""
    result = load_json(result_path) or {}
    evidence = load_json(evidence_path) if evidence_path and os.path.exists(evidence_path) else None
    model = load_json(model_path) if model_path and os.path.exists(model_path) else None
    if evidence:
        result["evidence_map"] = evidence
    if model:
        result["figure_model_ref"] = os.path.basename(model_path)
        prov = []
        for s in model.get("series", []):
            for b in s.get("data", []):
                if not b.get("evidence_id"):
                    continue
                eid = "bar_%s" % slugify(b.get("category"))
                prov.append({
                    "element": eid, "kind": "bar",
                    "evidence_id": b["evidence_id"],
                    "source_ref": model.get("source_ref"),
                    "mapping": "category=%s value=%s n=%s error_type=%s"
                               % (b.get("category"), b.get("value"), b.get("n"), b.get("error_type")),
                    "version": "v1", "confirmed": True,
                })
        result["provenance"] = prov
    return result


def validate_result(result_path, output_dir):
    """校验 result.json 与产物可打开性，返回 (issues, warnings)。"""
    issues, warnings = [], []
    result = load_json(result_path)
    if result is None:
        return ["result.json 不存在或不可解析"], []
    for f in ("case_id", "status", "sources", "uncertainty", "pending_human", "change_log"):
        if f not in result:
            issues.append("缺少字段 %s" % f)
    if not result.get("case_id"):
        issues.append("case_id 为空")
    if result.get("status") not in ("complete", "partial", "failed", "insufficient_evidence", "input_error"):
        warnings.append("status 使用了非标准值: %s" % result.get("status"))
    # 产物校验
    for item in result.get("primary_outputs", []):
        p = item.get("path")
        if p:
            full = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.exists(full):
                issues.append("主产物缺失: %s" % p)
            elif p.lower().endswith(".svg"):
                inv = svg_inventory(full)
                if not inv.get("parsed"):
                    issues.append("SVG 无法解析: %s" % p)
    for r in result.get("export_files", []):
        if r.get("status") == "ok":
            p = r.get("path")
            full = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.exists(full):
                issues.append("导出件缺失: %s" % p)
        elif r.get("status") == "failed":
            warnings.append("导出失败已如实记录: %s (%s)" % (r.get("path"), r.get("note", "")))
    # 证据溯源校验
    for ev in result.get("evidence_map", []):
        if not ev.get("locator"):
            issues.append("证据 %s 缺 locator" % ev.get("id"))
        if not ev.get("quote"):
            issues.append("证据 %s 缺逐字 quote" % ev.get("id"))
    return issues, warnings


# --------------------------------------------------------------------------
# 端到端流水线（供 harness 一键调用）
# --------------------------------------------------------------------------

def run_pipeline(input_dir, out_dir, work_dir):
    """完整流水线：发现 → 解析 → plan → model → render → export → merge。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    started = now_iso()
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_case(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)

    result = make_skeleton(summary, started)
    result_path = os.path.join(out_dir, "result.json")
    save_json(result_path, result)  # 第一版 partial 先落盘

    changes = [result["change_log"][0]]

    # 材料发现
    tables = []
    degradations = []
    for m in materials:
        if os.path.getsize(m) > MAX_FILE_BYTES:
            degradations.append("文件超 2MB 跳过: %s" % os.path.basename(m))
            continue
        low = m.lower()
        if low.endswith(".json") and os.path.basename(m) != "case.json":
            t = parse_table(m)
            tables.append(t)
        elif low.endswith((".csv", ".tsv", ".txt", ".dat", ".data", ".tab")):
            tables.append(parse_table(m))
        else:
            # 其他类型（xlsx/pdf/png）暂不支持，如实记录
            degradations.append("材料类型暂不支持自动解析: %s" % os.path.basename(m))
    # 内嵌数据
    if case_path:
        case = load_json(case_path)
        if isinstance(case, dict):
            emb = parse_embedded_table(case)
            if emb and emb.get("rows"):
                tables.insert(0, emb)

    if not tables or not any(t.get("rows") for t in tables):
        result["status"] = "insufficient_evidence" if not materials else "partial"
        result["uncertainty"].append({
            "item": "数据表", "reason": "未在材料中解析到可用的样本计数/误差数据表",
            "impact": "无法渲染柱状图", "mitigation": "补充 CSV/TSV/JSON/文本表格后重跑",
        })
        result["degradations"] = degradations
        changes.append({"time": now_iso(), "action": "extract",
                        "detail": "未解析到数据表，保持骨架并如实标注"})
        result["change_log"] = changes
        save_json(result_path, result)
        return result

    # 选主表（优先非空、列数多的表）
    usable = [t for t in tables if t.get("rows")]
    usable.sort(key=lambda t: (len(t.get("header") or []), len(t.get("rows") or [])), reverse=True)
    table = usable[0]
    mapping = detect_schema(table.get("header"), table.get("rows"))

    decisions = [
        {"subject": "figure_type", "decision": "bar_with_error",
         "basis": "任务主题为「生物实验样本计数与误差线」", "confidence": "confirmed"},
        {"subject": "error_type", "decision": error_type_from_header(table.get("header"), mapping["error_col"]),
         "basis": "由误差列名判定", "confidence": "confirmed" if mapping["error_col"] is not None else "unknown"},
        {"subject": "column_mapping", "decision": json.dumps({k: v for k, v in mapping.items() if k != "confidence"}, ensure_ascii=False),
         "basis": "表头关键词匹配", "confidence": "mixed"},
    ]
    open_questions = []
    if mapping["value_col"] is None:
        open_questions.append("未能确定数值列")
    if mapping["error_col"] is None and mapping["error_lo_col"] is None and mapping["error_hi_col"] is None:
        open_questions.append("未发现误差列，图中将不画误差线（不臆造）")
    if mapping["n_col"] is None:
        open_questions.append("未发现样本量 n 列，图中将不标注 n")

    inputs = {"case": os.path.basename(case_path) if case_path else None,
              "task": os.path.basename(task_path) if task_path else None,
              "materials": [os.path.basename(m) for m in materials]}
    plan = build_plan(summary["case_id"], inputs, tables, mapping, decisions, open_questions)
    plan_path = os.path.join(work_dir, "plan.json")
    save_json(plan_path, plan)

    evidence = build_evidence_map(table, mapping)
    evidence_path = os.path.join(work_dir, "evidence_map.json")
    save_json(evidence_path, evidence)

    # 从 case.json / task.md 抽取标题与输出要求
    title = summary.get("task_title") or "生物实验样本计数与误差线"
    flags = {"show_values": True}
    model = build_model(summary["case_id"], title, table, mapping, evidence, flags)
    # 回填 evidence 的 maps_to
    for ev in evidence:
        for b in [bb for s in model["series"] for bb in s["data"]]:
            if b.get("evidence_id") == ev["id"]:
                ev["maps_to"].append("bar_%s" % slugify(b["category"]))
    save_json(evidence_path, evidence)
    model_path = os.path.join(work_dir, "figure_model.json")
    save_json(model_path, model)

    svg_text = render_svg(model)
    svg_path = os.path.join(out_dir, "figure.svg")
    with open(svg_path, "w", encoding="utf-8") as fh:
        fh.write(svg_text)

    records = export_svg(svg_path, out_dir, work_dir)
    export_records_path = os.path.join(work_dir, "export_records.json")
    save_json(export_records_path, {"svg": "figure.svg", "records": records, "time": now_iso()})

    # 回填 result.json
    inv = svg_inventory(svg_path)
    result["primary_outputs"] = [{"path": "figure.svg", "kind": "svg", **inv}]
    result["editable_source_files"] = [
        {"path": "figure.svg", "kind": "svg", "layers": True, "editable_text": True,
         "note": "分图层 <g id=grid/axes/bars/errorbars/annotations/x-category-labels/legend>；"
                 "文本为可编辑 <text> 元素，图元带 data-evidence-id 可机器复核"}
    ]
    result["export_files"] = records
    result["evidence_map"] = evidence
    result["provenance"] = [
        {"element": "bar_%s" % slugify(b["category"]), "kind": "bar",
         "evidence_id": b["evidence_id"], "source_ref": model["source_ref"],
         "mapping": "category=%s value=%s n=%s error_type=%s"
                    % (b["category"], b["value"], b["n"], b["error_type"]),
         "version": "v1", "confirmed": True}
        for s in model["series"] for b in s["data"] if b.get("evidence_id")
    ]
    result["sources"] = [
        {"ref": os.path.basename(table["path"]), "path": table["path"],
         "locator": "全表逐行（见 evidence_map）", "used_for": "样本计数与误差线数据"}
    ]
    if case_path:
        result["sources"].append({"ref": "case.json", "path": case_path,
                                  "locator": "output_contract", "used_for": "输出契约"})
    result["intermediate_artifacts"] = [
        {"path": os.path.basename(plan_path), "kind": "plan",
         "work_path": plan_path},
        {"path": os.path.basename(model_path), "kind": "figure_model",
         "work_path": model_path},
        {"path": os.path.basename(evidence_path), "kind": "evidence_map",
         "work_path": evidence_path},
    ]
    result["uncertainty"] = result.get("uncertainty", [])
    for oq in open_questions:
        result["uncertainty"].append({"item": oq, "reason": "输入材料未提供",
                                       "impact": "对应图面元素缺省", "mitigation": "人工补充后重跑 model"})
    if mapping["error_col"] is not None and error_type_from_header(table.get("header"), mapping["error_col"]) == "unspecified":
        result["uncertainty"].append({
            "item": "误差类型", "reason": "误差列未标明 SD/SEM/CI",
            "impact": "误差线语义可能被误读", "mitigation": "在图注或 uncertainty 中注明，交由人工确认"})
    result["degradations"] = degradations
    result["runtime"]["finished_at"] = now_iso()
    result["runtime"]["materials"] = len(materials)
    result["runtime"]["n_rows"] = len(table.get("rows") or [])

    # 应用 output_contract
    result = apply_output_contract(result, summary.get("output_contract"))

    changes.append({"time": now_iso(), "action": "render",
                    "detail": "渲染 figure.svg（bars=%d, errorbars=%d, n_labels=%d）"
                              % (inv.get("bars", 0), inv.get("errorbars", 0), inv.get("n_labels", 0))})
    changes.append({"time": now_iso(), "action": "export",
                    "detail": "导出 %d 个文件（成功 %d）" % (len(records),
                                                             sum(1 for r in records if r.get("status") == "ok"))})
    # 终版状态
    has_svg = os.path.exists(svg_path)
    any_export = any(r.get("status") == "ok" for r in records)
    if has_svg and any_export:
        result["status"] = "complete"
    elif has_svg:
        result["status"] = "partial"
    else:
        result["status"] = "failed"
    result["change_log"] = changes
    save_json(result_path, result)
    return result
