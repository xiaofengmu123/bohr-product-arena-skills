#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研绘图（生物实验样本计数与误差线）Skill 实现层。

设计原则：
1. 只用 Python 标准库。SVG / PDF 由本模块直接写出，PNG 用 zlib 编码的
   确定性栅格化器产出，不依赖 matplotlib / PIL / rsvg / inkscape。
2. 渲染确定性：同一 figure_spec.json 重复运行得到逐字节相同结果。
3. 证据溯源：每个数值 / 图元都能回到来源文件的 locator 与逐字 quote。
"""

import csv
import io
import json
import math
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import zlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

FONT = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11111", "00010", "00100", "00010", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "10001", "11001", "10101", "10011", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "a": ("00000", "00000", "01110", "00001", "01111", "10001", "01111"),
    "b": ("10000", "10000", "11110", "10001", "10001", "10001", "11110"),
    "c": ("00000", "00000", "01110", "10000", "10000", "10001", "01110"),
    "d": ("00001", "00001", "01111", "10001", "10001", "10001", "01111"),
    "e": ("00000", "00000", "01110", "10001", "11111", "10000", "01110"),
    "f": ("00110", "01001", "01000", "11100", "01000", "01000", "01000"),
    "g": ("00000", "01111", "10001", "10001", "01111", "00001", "01110"),
    "h": ("10000", "10000", "11110", "10001", "10001", "10001", "10001"),
    "i": ("00100", "00000", "01100", "00100", "00100", "00100", "01110"),
    "j": ("00010", "00000", "00110", "00010", "00010", "10010", "01100"),
    "k": ("10000", "10000", "10010", "10100", "11000", "10100", "10010"),
    "l": ("01100", "00100", "00100", "00100", "00100", "00100", "01110"),
    "m": ("00000", "00000", "11010", "10101", "10101", "10101", "10101"),
    "n": ("00000", "00000", "11110", "10001", "10001", "10001", "10001"),
    "o": ("00000", "00000", "01110", "10001", "10001", "10001", "01110"),
    "p": ("00000", "00000", "11110", "10001", "11110", "10000", "10000"),
    "q": ("00000", "00000", "01111", "10001", "01111", "00001", "00001"),
    "r": ("00000", "00000", "10110", "11001", "10000", "10000", "10000"),
    "s": ("00000", "00000", "01111", "10000", "01110", "00001", "11110"),
    "t": ("01000", "01000", "11100", "01000", "01000", "01001", "00110"),
    "u": ("00000", "00000", "10001", "10001", "10001", "10011", "01101"),
    "v": ("00000", "00000", "10001", "10001", "10001", "01010", "00100"),
    "w": ("00000", "00000", "10001", "10101", "10101", "10101", "01010"),
    "x": ("00000", "00000", "10001", "01010", "00100", "01010", "10001"),
    "y": ("00000", "00000", "10001", "10001", "01111", "00001", "01110"),
    "z": ("00000", "00000", "11111", "00010", "00100", "01000", "11111"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "00000", "01100", "01000"),
    ":": ("00000", "00000", "01100", "01100", "00000", "01100", "01100"),
    ";": ("00000", "01100", "01100", "00000", "01100", "01100", "01000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "[": ("01110", "01000", "01000", "01000", "01000", "01000", "01110"),
    "]": ("01110", "00010", "00010", "00010", "00010", "00010", "01110"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "*": ("00000", "00100", "10101", "01110", "10101", "00100", "00000"),
    "#": ("01010", "11111", "01010", "01010", "11111", "01010", "00000"),
    "<": ("00010", "00100", "01000", "10000", "01000", "00100", "00010"),
    ">": ("01000", "00100", "00010", "00001", "00010", "00100", "01000"),
    "?": ("01110", "10001", "00001", "00110", "00100", "00000", "00100"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    "^": ("00100", "01010", "10001", "00000", "00000", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "~": ("00000", "00000", "01000", "10101", "00010", "00000", "00000"),
    "±": ("00100", "00100", "00100", "11111", "00100", "00100", "00100"),
    "×": ("00000", "10001", "01010", "00100", "01010", "10001", "00000"),
    "°": ("01110", "01010", "01110", "00000", "00000", "00000", "00000"),
    "μ": ("00000", "00000", "10001", "10001", "10001", "10011", "01101"),
    "·": ("00000", "00000", "00000", "01100", "01100", "00000", "00000"),
    "→": ("00000", "00100", "00010", "11111", "00010", "00100", "00000"),
    "□": ("11111", "10001", "10001", "10001", "10001", "10001", "11111"),
}

PALETTE = [
    "#2C7BB6", "#D7191C", "#1A9641", "#FDAE61",
    "#4575B4", "#F46D43", "#74ADD1", "#A6D96A",
    "#FEE08B", "#542788", "#8073AC", "#B35806",
]

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f)
        except Exception:
            continue
    return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def read_text(path):
    if not path or not os.path.exists(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return None


def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def fmt_num(v, keep=3):
    if v is None:
        return ""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    if math.isnan(v) or math.isinf(v):
        return str(v)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    s = ("%." + str(keep) + "f") % v
    s = s.rstrip("0").rstrip(".")
    return s or "0"


def parse_number(s):
    """把字符串解析成 float；容忍千分位、百分号、空格。失败返回 None。"""
    if s is None:
        return None
    if isinstance(s, bool):
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace(",", "")
    t = t.replace("%", "").replace("％", "")
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", t)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def split_plusminus(s):
    """把 '12.3 ± 2.1' 或 '12.3±2.1' 拆成 (mean, err)。"""
    if s is None:
        return None, None
    t = str(s).strip()
    for sep in ("±", "+/-", "+-", "±"):
        if sep in t:
            left, right = t.split(sep, 1)
            lm, rm = parse_number(left), parse_number(right)
            if lm is not None and rm is not None:
                return lm, rm
    v = parse_number(t)
    return (v, None) if v is not None else (None, None)


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------

def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在：%s" % input_dir)
        return case_path, task_path, materials, warnings
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as e:
        warnings.append("无法列出输入目录 %s：%s" % (input_dir, e))
        return case_path, task_path, materials, warnings
    for name in names:
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        if name == "case.json":
            case_path = p
        elif name == "task.md":
            task_path = p
        elif low.endswith((".csv", ".tsv", ".txt", ".json", ".md", ".pdf",
                           ".xlsx", ".xls")):
            materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [], "output_contract": {},
               "task_title": "", "has_case": False, "has_task": False}
    if os.path.exists(case_path):
        summary["has_case"] = True
        data = load_json(case_path)
        if isinstance(data, dict):
            summary["case_keys"] = sorted(data.keys())
            for k in ("case_id", "id", "challenge_id", "armiId"):
                if data.get(k):
                    summary["case_id"] = str(data[k])
                    break
            oc = data.get("output_contract")
            if isinstance(oc, dict):
                summary["output_contract"] = oc
            elif isinstance(oc, str):
                try:
                    summary["output_contract"] = json.loads(oc)
                except Exception:
                    summary["output_contract"] = {}
        elif isinstance(data, str):
            summary["case_keys"] = ["<text>"]
    if os.path.exists(task_path):
        summary["has_task"] = True
        txt = read_text(task_path) or ""
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        summary["task_title"] = lines[0].lstrip("# ").strip() if lines else ""
    return summary


def empty_for_key(key):
    k = (key or "").lower()
    if k.endswith("s") or k in ("sources", "uncertainty", "errors", "degradations",
                                "pending_human", "change_log", "provenance",
                                "evidence_map", "primary_outputs",
                                "editable_source_files", "export_files"):
        return []
    return None


def make_skeleton(summary, started_at):
    oc = summary.get("output_contract") or {}
    res = {}
    for k in oc.keys():
        res[k] = empty_for_key(k)
    res["case_id"] = summary.get("case_id", "unknown")
    res["status"] = "partial"
    res["primary_outputs"] = []
    res["editable_source_files"] = []
    res["export_files"] = []
    res["provenance"] = []
    res["evidence_map"] = []
    res["sources"] = []
    res["uncertainty"] = []
    res["pending_human"] = []
    res["errors"] = []
    res["degradations"] = []
    res["change_log"] = [{"time": started_at, "action": "scaffold",
                          "detail": "先落盘 partial 骨架，随后增量改进"}]
    res["runtime"] = {"started_at": started_at,
                      "case_keys": summary.get("case_keys", [])}
    return res


# ---------------------------------------------------------------------------
# 表格解析（CSV / TSV / JSON / Markdown）
# ---------------------------------------------------------------------------

def detect_delimiter(text):
    line = ""
    for ln in text.splitlines():
        if ln.strip():
            line = ln
            break
    counts = {d: line.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=counts.get)
    return best if counts.get(best, 0) > 0 else ","


def rows_to_table(rows):
    rows = [r for r in rows if r and any(str(c).strip() for c in r)]
    if not rows:
        return None
    header = [str(c).strip() for c in rows[0]]
    # 若首行几乎全是数字，视为无表头，合成列名。
    numeric_in_head = sum(1 for c in header if parse_number(c) is not None)
    if len(header) > 0 and numeric_in_head >= len(header) * 0.8:
        data_rows = rows
        header = ["col%d" % (i + 1) for i in range(len(rows[0]))]
    else:
        data_rows = rows[1:]
    out = []
    for r in data_rows:
        rec = {}
        for i, c in enumerate(r):
            key = header[i] if i < len(header) else "col%d" % (i + 1)
            rec[key] = str(c).strip()
        out.append(rec)
    return {"header": header, "rows": out}


def parse_delimited(text):
    if not text:
        return None
    delim = detect_delimiter(text)
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    except Exception:
        return None
    return rows_to_table(rows)


def records_to_table(records):
    header = []
    for r in records:
        for k in r.keys():
            if k not in header and not isinstance(r.get(k), (list, dict)):
                header.append(k)
    rows = []
    for r in records:
        rec = {}
        for h in header:
            v = r.get(h)
            rec[h] = "" if isinstance(v, (list, dict)) else v
        rows.append(rec)
    return {"header": header, "rows": rows}


def columnar_to_table(cols):
    header = list(cols.keys())
    if not header:
        return None
    n = max((len(v) for v in cols.values() if isinstance(v, list)), default=0)
    rows = []
    for i in range(n):
        rec = {}
        for h in header:
            arr = cols.get(h)
            rec[h] = arr[i] if isinstance(arr, list) and i < len(arr) else ""
        rows.append(rec)
    return {"header": header, "rows": rows}


def find_tables(obj, depth=0, max_depth=5):
    """递归寻找可成表的结构，返回 list[table]。"""
    found = []
    if depth > max_depth or obj is None:
        return found
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            t = records_to_table(obj)
            if t and t["rows"]:
                found.append(t)
        for x in obj:
            found.extend(find_tables(x, depth + 1, max_depth))
    elif isinstance(obj, dict):
        lists = {}
        for k, v in obj.items():
            if (isinstance(v, list) and v
                    and all(not isinstance(z, (list, dict)) for z in v)):
                lists[k] = v
        if len(lists) >= 2 and len({len(v) for v in lists.values()}) == 1:
            t = columnar_to_table(lists)
            if t and t["rows"]:
                found.append(t)
        for v in obj.values():
            found.extend(find_tables(v, depth + 1, max_depth))
    return found


def parse_markdown_tables(text):
    tables = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if "|" in lines[i]:
            block = []
            while i < len(lines) and "|" in lines[i]:
                block.append(lines[i])
                i += 1
            t = md_block_to_table(block)
            if t:
                tables.append(t)
        else:
            i += 1
    return tables


def md_block_to_table(block):
    def cells(line):
        s = line.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        return [c.strip() for c in s.split("|")]

    if not block:
        return None
    header = cells(block[0])
    if not any(header):
        return None
    start = 1
    if len(block) > 1:
        sep = cells(block[1])
        if sep and all(re.match(r"^:?-+:?$", c) for c in sep if c):
            start = 2
    rows = []
    for line in block[start:]:
        cs = cells(line)
        rec = {}
        for j, c in enumerate(cs):
            rec[header[j] if j < len(header) else "col%d" % (j + 1)] = c
        rows.append(rec)
    return {"header": header, "rows": rows}


def extract_pdf_text(pdf_path, work):
    out_txt = os.path.join(work, "pdf_extracted.txt")
    tool = shutil.which("pdftotext")
    if not tool:
        return None, "pdftotext 不可用，未提取 PDF 文本层"
    try:
        proc = subprocess.run([tool, "-layout", pdf_path, out_txt],
                              capture_output=True, timeout=120)
        if proc.returncode != 0 or not os.path.exists(out_txt):
            return None, "pdftotext 返回非零或无输出"
        txt = read_text(out_txt)
        return txt, "pdftotext 提取"
    except Exception as e:
        return None, "pdftotext 失败：%s" % e


# ---------------------------------------------------------------------------
# 列识别与 series 构造（核心抽取）
# ---------------------------------------------------------------------------

GROUP_SET = {"group", "condition", "treatment", "sample", "label", "category",
             "name", "组", "分组", "处理", "样品", "样本", "组别", "菌株", "品系"}
MEAN_SET = {"mean", "average", "avg", "均值", "平均值", "meansd", "meansem",
            "meanvalue", "countmean"}
ERR_SET = {"sd", "std", "stdev", "sem", "se", "ci", "ci95", "error", "err",
           "误差", "标准差", "标准误", "sd值"}
N_SET = {"n", "count", "samplesize", "replicates", "rep", "重复", "样本数",
         "例数", "样本量", "biologicalreplicates"}


def norm_key(s):
    if s is None:
        return ""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", str(s).lower())


def col_hint(name):
    n = norm_key(name)
    if n in GROUP_SET:
        return "group"
    if n in MEAN_SET:
        return "mean"
    if n in ERR_SET:
        return "error"
    if n in N_SET:
        return "n"
    if re.match(r"^(rep|replicate|r|n|sample|count)_?\d+$", n):
        return "replicate"
    if re.match(r"^\d+$", n):
        return "replicate"
    return None


def infer_error_type(name):
    n = norm_key(name)
    if n in ("sd", "std", "stdev", "标准差"):
        return "sd"
    if n in ("sem", "se", "标准误"):
        return "sem"
    if n in ("ci", "ci95"):
        return "ci"
    if n in ("error", "err", "误差"):
        return "sd"
    return "sd"


def classify_columns(header, rows):
    info = []
    for i, name in enumerate(header):
        vals = [parse_number(r.get(name)) for r in rows]
        num = sum(1 for v in vals if v is not None)
        info.append({"i": i, "name": name, "hint": col_hint(name),
                     "vals": vals, "numeric": num >= max(1, len(rows) - 1)})
    return info


def pick_col(info, hint):
    for c in info:
        if c["hint"] == hint:
            return c
    return None


def pick_group_col(info, header, rows):
    g = pick_col(info, "group")
    if g is not None:
        return g["i"]
    # 第一个主要为字符串的列
    for c in info:
        if not c["numeric"] and c["hint"] is None:
            return c["i"]
    # 退化为第一列
    return 0 if info else None


def build_series_from_table(table, source_ref, relpath):
    header = table["header"]
    rows = table["rows"]
    if not header or not rows:
        return [], [], [], []
    info = classify_columns(header, rows)
    g_idx = pick_group_col(info, header, rows)
    mean_col = pick_col(info, "mean")
    err_col = pick_col(info, "error")
    n_col = pick_col(info, "n")
    excluded = {g_idx, mean_col["i"] if mean_col else None,
                err_col["i"] if err_col else None, n_col["i"] if n_col else None}
    rep_cols = [c for c in info if c["numeric"] and c["i"] not in excluded
                and c["hint"] in (None, "replicate")]
    series = []
    evidence = []
    provenance = []
    for ri, row in enumerate(rows):
        if g_idx is None:
            group = "Row%d" % (ri + 1)
        else:
            group = str(row.get(header[g_idx], "")).strip()
            group = group or "Row%d" % (ri + 1)
        mean = err = None
        err_type = "sd"
        raw_vals = []
        if mean_col is not None and err_col is not None:
            mean = parse_number(row.get(header[mean_col["i"]]))
            err = parse_number(row.get(header[err_col["i"]]))
            err_type = infer_error_type(header[err_col["i"]])
        elif mean_col is not None:
            mean, err = split_plusminus(row.get(header[mean_col["i"]]))
            err_type = infer_error_type(header[mean_col["i"]])
        elif len(rep_cols) >= 2:
            for c in rep_cols:
                v = parse_number(row.get(header[c["i"]]))
                if v is not None:
                    raw_vals.append(v)
            if len(raw_vals) >= 2:
                mean = statistics.fmean(raw_vals)
                err = statistics.stdev(raw_vals) if len(raw_vals) > 1 else 0.0
                err_type = "sd"
        if mean is None and rep_cols:
            vals = [parse_number(row.get(header[c["i"]])) for c in rep_cols]
            vals = [v for v in vals if v is not None]
            if vals:
                mean = vals[0]
        if mean is None:
            continue
        n_val = None
        if n_col is not None:
            n_val = parse_number(row.get(header[n_col["i"]]))
        if n_val is None and raw_vals:
            n_val = len(raw_vals)
        if n_val is not None and float(n_val).is_integer():
            n_val = int(n_val)
        else:
            n_val = None

        idx = len(series)
        ids = {"group": "ev_g%03d" % (idx + 1), "mean": "ev_m%03d" % (idx + 1),
               "error": "ev_e%03d" % (idx + 1), "n": "ev_n%03d" % (idx + 1)}
        series.append({"group": group, "mean": round(float(mean), 8),
                       "error": None if err is None else round(float(err), 8),
                       "n": n_val, "error_type": err_type,
                       "evidence_ids": ids})
        loc = {"file": relpath, "row": ri + 2,
               "column": header[g_idx] if g_idx is not None else None}
        evidence.append({
            "id": ids["group"], "claim_kind": "group_label",
            "claim": "第 %d 组（组别标签）为「%s」" % (idx + 1, group),
            "source_ref": source_ref, "locator": loc,
            "quote": group, "status": "confirmed", "basis": "table",
            "maps_to": ["bar_%d" % idx, "xlabel_%d" % idx], "notes": ""})
        evidence.append({
            "id": ids["mean"], "claim_kind": "mean_value",
            "claim": "「%s」组均值为 %s" % (group, fmt_num(mean)),
            "source_ref": source_ref,
            "locator": {"file": relpath, "row": ri + 2,
                        "column": header[mean_col["i"]] if mean_col else
                        ",".join(header[c["i"]] for c in rep_cols[:3])},
            "quote": _cell(row, header, mean_col) if mean_col else
            _cells(row, header, rep_cols),
            "status": "confirmed", "basis": "derived" if raw_vals else "table",
            "maps_to": ["bar_%d" % idx, "vallabel_%d" % idx],
            "notes": "" if not raw_vals else
            "由原始重复计数 [%s] 计算均值" % ", ".join(fmt_num(v) for v in raw_vals)})
        if err is not None:
            evidence.append({
                "id": ids["error"], "claim_kind": "error_value",
                "claim": "「%s」组误差为 %s（%s）" % (group, fmt_num(err),
                                                   err_type.upper()),
                "source_ref": source_ref,
                "locator": {"file": relpath, "row": ri + 2,
                            "column": header[err_col["i"]] if err_col else
                            ",".join(header[c["i"]] for c in rep_cols[:3])},
                "quote": _cell(row, header, err_col) if err_col else
                _cells(row, header, rep_cols),
                "status": "confirmed",
                "basis": "derived" if raw_vals else "table",
                "maps_to": ["errbar_%d" % idx], "notes": ""})
        if n_val is not None:
            evidence.append({
                "id": ids["n"], "claim_kind": "sample_size",
                "claim": "「%s」组样本量 n = %d" % (group, n_val),
                "source_ref": source_ref,
                "locator": {"file": relpath, "row": ri + 2,
                            "column": header[n_col["i"]] if n_col else
                            ",".join(header[c["i"]] for c in rep_cols[:3])},
                "quote": str(n_val), "status": "confirmed",
                "basis": "derived" if raw_vals else "table",
                "maps_to": ["legend"], "notes": ""})
        provenance.append({
            "element": "bar_%d" % idx, "kind": "bar",
            "evidence_id": ids["mean"], "source_ref": source_ref,
            "mapping": "bar(%s)=%s" % (group, fmt_num(mean)),
            "version": "v1", "confirmed": True})
        if err is not None:
            provenance.append({
                "element": "errbar_%d" % idx, "kind": "errorbar",
                "evidence_id": ids["error"], "source_ref": source_ref,
                "mapping": "err(%s)=±%s" % (group, fmt_num(err)),
                "version": "v1", "confirmed": True})
    return series, evidence, provenance, info


def _cell(row, header, col):
    if col is None:
        return ""
    return str(row.get(header[col["i"]], ""))


def _cells(row, header, cols):
    return " | ".join(str(row.get(header[c["i"]], "")) for c in cols)


# ---------------------------------------------------------------------------
# 文本模式抽取（兜底：mean ± sd）
# ---------------------------------------------------------------------------

TEXT_PATTERN = re.compile(
    r"([A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff .\-_+]{0,40}?)\s*"
    r"(?:\(\s*n\s*=\s*(\d+)\s*\))?\s*[:：]\s*"
    r"([-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*"
    r"(?:±\s*([-+]?\d[\d,]*(?:\.\d+)?))?")


def extract_text_series(text, source_ref, relpath):
    if not text:
        return [], []
    series, evidence = [], []
    for i, m in enumerate(TEXT_PATTERN.finditer(text)):
        group = m.group(1).strip()
        n_val = int(m.group(2)) if m.group(2) else None
        mean = parse_number(m.group(3))
        err = parse_number(m.group(4)) if m.group(4) else None
        if mean is None:
            continue
        idx = len(series)
        ids = {"group": "ev_g%03d" % (idx + 1), "mean": "ev_m%03d" % (idx + 1),
               "error": "ev_e%03d" % (idx + 1), "n": "ev_n%03d" % (idx + 1)}
        series.append({"group": group, "mean": round(mean, 8),
                       "error": None if err is None else round(err, 8),
                       "n": n_val, "error_type": "sd", "evidence_ids": ids})
        loc = {"file": relpath, "anchor": "文本第 %d 处匹配" % (i + 1)}
        evidence.append({
            "id": ids["mean"], "claim_kind": "mean_value",
            "claim": "「%s」组均值为 %s" % (group, fmt_num(mean)),
            "source_ref": source_ref, "locator": loc, "quote": m.group(0).strip(),
            "status": "confirmed", "basis": "text",
            "maps_to": ["bar_%d" % idx, "vallabel_%d" % idx], "notes": ""})
    return series, evidence


# ---------------------------------------------------------------------------
# 规格构建与整体抽取
# ---------------------------------------------------------------------------

def title_from_case(case_data, task_text):
    for key in ("title", "figure_title", "chart_title", "plot_title"):
        if isinstance(case_data, dict) and case_data.get(key):
            return str(case_data[key])
    if task_text:
        for ln in task_text.splitlines():
            ln = ln.strip().lstrip("#").strip()
            if ln:
                return ln
    return ""


def build_spec(series, evidence, case_data, task_text, sources, uncertainty):
    spec = {
        "schema": "sample-count-errorbar/1.0",
        "chart_type": "bar",
        "title": title_from_case(case_data, task_text),
        "x_label": "",
        "y_label": "",
        "unit": "",
        "force_zero": True,
        "show_values": True,
        "series": series,
        "significance": [],
        "error_caption": "",
    }
    if isinstance(case_data, dict):
        spec["x_label"] = str(case_data.get("x_label") or case_data.get("xlabel") or "")
        spec["y_label"] = str(case_data.get("y_label") or case_data.get("ylabel") or "")
        spec["unit"] = str(case_data.get("unit") or case_data.get("y_unit") or "")
        sig = case_data.get("significance") or case_data.get("comparisons")
        if isinstance(sig, list):
            spec["significance"] = [dict(p) for p in sig if isinstance(p, dict)]
    if not spec["y_label"]:
        spec["y_label"] = "样本计数"
    if not spec["x_label"]:
        spec["x_label"] = "组别"
    if series:
        n_vals = [s.get("n") for s in series if s.get("n")]
        err_types = {s.get("error_type") for s in series if s.get("error_type")}
        unit = (" %s" % spec["unit"].strip()) if spec["unit"] else ""
        yl = spec["y_label"]
        if unit and unit.strip() not in yl:
            yl = yl.rstrip() + " (" + unit.strip() + ")"
        spec["y_label_display"] = yl
        caption = "Mean ± " + (err_types.pop().upper() if len(err_types) == 1
                                else "SD")
        if n_vals and len(set(n_vals)) == 1:
            caption += " (n=%d)" % n_vals[0]
        spec["error_caption"] = caption
    else:
        spec["y_label_display"] = spec["y_label"]
    # 若显著性里有绝对 y 值但未提供，后续布局会兜底。
    return spec


def run_extract(input_dir, work):
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    case_data = load_json(case_path) if os.path.exists(case_path) else None
    task_text = read_text(task_path) if os.path.exists(task_path) else ""

    tables = []
    # 1) case.json 内嵌数据
    if isinstance(case_data, dict):
        for t in find_tables(case_data):
            tables.append((t, "case.json", "case.json"))
    # 2) 材料文件
    for m in materials:
        rel = os.path.relpath(m, input_dir) if os.path.isdir(input_dir) else os.path.basename(m)
        low = m.lower()
        if low.endswith((".csv", ".tsv", ".txt")):
            t = parse_delimited(read_text(m))
            if t:
                tables.append((t, os.path.basename(m), rel))
        elif low.endswith(".json"):
            jd = load_json(m)
            if jd is not None:
                for t in find_tables(jd):
                    tables.append((t, os.path.basename(m), rel))
        elif low.endswith(".md"):
            for t in parse_markdown_tables(read_text(m) or ""):
                tables.append((t, os.path.basename(m), rel))
        elif low.endswith(".pdf"):
            txt, note = extract_pdf_text(m, work)
            if txt:
                for t in parse_markdown_tables(txt):
                    tables.append((t, os.path.basename(m), rel))
            warnings.append("PDF %s：%s" % (os.path.basename(m), note))
    # 3) task.md 中的 Markdown 表格
    if task_text:
        for t in parse_markdown_tables(task_text):
            tables.append((t, "task.md", "task.md"))

    best = None
    for t, src, rel in tables:
        series, ev, prov, info = build_series_from_table(t, src, rel)
        if len(series) > (len(best[1]) if best else 0):
            best = (t, series, ev, prov, src, rel)
    series, evidence, provenance = [], [], []
    source_ref = None
    relpath = None
    if best:
        _, series, evidence, provenance, source_ref, relpath = best

    sources = []
    uncertainty = [dict(w) if isinstance(w, dict) else
                   {"item": w, "reason": "输入发现告警", "impact": "可能缺材料",
                    "mitigation": "检查 /input 目录"} for w in warnings]

    if not series:
        # 兜底：文本模式
        series, ev2 = extract_text_series(task_text or "", "task.md", "task.md")
        evidence.extend(ev2)
        if series:
            source_ref, relpath = "task.md", "task.md"
        else:
            uncertainty.append({
                "item": "data", "reason": "未从任何输入发现可成图的数值表或 mean±sd 文本",
                "impact": "无法在不编造数据的前提下成图",
                "mitigation": "补足 case.json 内嵌表或 CSV/JSON 材料后重跑"})

    if series:
        if relpath and os.path.isdir(input_dir):
            src_path = os.path.join(input_dir, relpath)
        elif relpath:
            src_path = relpath
        else:
            src_path = case_path
        sources.append({"ref": source_ref or "task.md", "path": src_path,
                        "locator": "auto", "used_for": "样本计数与误差线数据"})

    # 单位证据（若 case.json 声明了 unit）
    if isinstance(case_data, dict) and case_data.get("unit"):
        evidence.append({
            "id": "ev_unit", "claim_kind": "unit",
            "claim": "纵轴量纲为「%s」" % case_data.get("unit"),
            "source_ref": "case.json",
            "locator": {"file": "case.json", "anchor": "key 'unit'"},
            "quote": str(case_data.get("unit")), "status": "confirmed",
            "basis": "text", "maps_to": ["ylabel"], "notes": ""})

    spec = build_spec(series, evidence, case_data, task_text, sources, uncertainty)
    return summary, spec, evidence, provenance, sources, uncertainty, warnings


# ---------------------------------------------------------------------------
# 布局
# ---------------------------------------------------------------------------

def nice_ticks(vmin, vmax, target=6):
    if vmax <= vmin:
        vmax = vmin + 1.0
    span = vmax - vmin
    step = 10 ** math.floor(math.log10(span / target))
    for m in (1, 2, 2.5, 5, 10):
        if span / (step * m) <= target:
            step *= m
            break
    start = math.ceil(vmin / step - 1e-9) * step
    ticks = []
    v = start
    while v <= vmax + 1e-9:
        ticks.append(round(v, 10))
        v += step
    if not ticks:
        ticks = [vmin, vmax]
    return ticks


def layout_bar_chart(spec, W=1600, H=1000):
    series = spec.get("series") or []
    n = len(series)
    title = spec.get("title") or ""
    show_values = spec.get("show_values", True)
    ml, mr = 180, 90
    mt = 150 if title else 90
    mb = 175
    maxlen = max((len(str(s["group"])) for s in series), default=0)
    if maxlen > 6:
        mb = max(mb, 150 + 12 * maxlen)
    plot_x, plot_y = ml, mt
    plot_w, plot_h = W - ml - mr, H - mt - mb
    force_zero = spec.get("force_zero", True)
    ymin_data = 0.0 if force_zero else min(
        [s["mean"] - (s.get("error") or 0) for s in series] or [0])
    ymin_data = min(0.0, ymin_data)
    ymax_data = max([s["mean"] + (s.get("error") or 0) for s in series] or [1.0])
    ymax_raw = ymax_data * 1.18
    for p in (spec.get("significance") or []):
        y = p.get("y")
        if y is not None:
            ymax_raw = max(ymax_raw, float(y) * 1.06)
    ticks = nice_ticks(0.0, ymax_raw, 6)
    y_min = min(ymin_data, ticks[0])
    y_max = max(ticks[-1], ymax_raw)
    if y_max <= y_min:
        y_max = y_min + 1.0
    ticks = [t for t in nice_ticks(y_min, y_max, 6) if t >= y_min - 1e-9]

    def ypx(v):
        return plot_y + plot_h * (1.0 - (v - y_min) / (y_max - y_min))

    group_w = plot_w / max(n, 1)
    bar_w = min(group_w * 0.55, 150.0)
    xc = [plot_x + group_w * (i + 0.5) for i in range(n)]
    bars, errs, vallabels = [], [], []
    for i, s in enumerate(series):
        top = ypx(s["mean"])
        base = ypx(y_min)
        bars.append({"i": i, "x": xc[i] - bar_w / 2, "y": top, "w": bar_w,
                     "h": base - top, "mean": s["mean"], "group": s["group"],
                     "evidence_id": s["evidence_ids"]["mean"]})
        e = s.get("error")
        if e is not None and e >= 0:
            cap = min(bar_w * 0.28, 26.0)
            errs.append({"i": i, "x": xc[i], "ylo": ypx(s["mean"] - e),
                         "yhi": ypx(s["mean"] + e), "cap": cap, "group": s["group"],
                         "error": e, "evidence_id": s["evidence_ids"]["error"]})
        if show_values:
            label = fmt_num(s["mean"])
            if s.get("error") is not None:
                label = label + "±" + fmt_num(s["error"], 2)
            vallabels.append({"i": i, "x": xc[i], "y": top - 14,
                              "text": label, "evidence_id": s["evidence_ids"]["mean"]})
    sigs = []
    for p in (spec.get("significance") or []):
        pair = p.get("pair")
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
            continue
        i, j = int(pair[0]), int(pair[1])
        if 0 <= i < n and 0 <= j < n:
            yval = p.get("y")
            if yval is None:
                yval = max(s["mean"] + (s.get("error") or 0) for s in series) * 1.08
            sigs.append({"i": i, "j": j, "x0": xc[i], "x1": xc[j],
                         "y": ypx(float(yval)), "label": str(p.get("label", ""))})
    return {"W": W, "H": H, "ml": ml, "mr": mr, "mt": mt, "mb": mb,
            "plot_x": plot_x, "plot_y": plot_y, "plot_w": plot_w, "plot_h": plot_h,
            "y_min": y_min, "y_max": y_max, "ticks": ticks, "ypx": ypx,
            "bars": bars, "errs": errs, "vallabels": vallabels, "sigs": sigs,
            "x_centers": xc, "bar_width": bar_w, "series": series,
            "title": title, "x_label": spec.get("x_label", ""),
            "y_label": spec.get("y_label_display", spec.get("y_label", "")),
            "error_caption": spec.get("error_caption", ""),
            "n": n}


def hex_to_rgb01(hexstr):
    m = HEX_RE.match(hexstr or "")
    if not m:
        return (0.2, 0.2, 0.2)
    v = m.group(1)
    return (int(v[0:2], 16) / 255.0, int(v[2:4], 16) / 255.0,
            int(v[4:6], 16) / 255.0)


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def render_svg(spec, out_path, W=1600, H=1000):
    g = layout_bar_chart(spec, W, H)
    parts = []
    A = parts.append
    A('<?xml version="1.0" encoding="UTF-8"?>')
    A('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
      'viewBox="0 0 %d %d" font-family="DejaVu Sans, Arial, sans-serif">' % (W, H, W, H))
    A('  <metadata>sample-count-errorbar; deterministic; evidence-linked</metadata>')
    A('  <g id="background">')
    A('    <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    A('  </g>')
    A('  <g id="grid">')
    for t in g["ticks"]:
        y = g["ypx"](t)
        A('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#e6e6e6" '
          'stroke-width="1"/>' % (g["plot_x"], y, g["plot_x"] + g["plot_w"], y))
    A('  </g>')
    A('  <g id="axes" stroke="#333333" stroke-width="1.6" fill="none">')
    A('    <line x1="%g" y1="%g" x2="%g" y2="%g"/>' % (
        g["plot_x"], g["plot_y"], g["plot_x"], g["plot_y"] + g["plot_h"]))
    A('    <line x1="%g" y1="%g" x2="%g" y2="%g"/>' % (
        g["plot_x"], g["plot_y"] + g["plot_h"], g["plot_x"] + g["plot_w"],
        g["plot_y"] + g["plot_h"]))
    A('  </g>')
    A('  <g id="yticklabels" fill="#333333" font-size="22" text-anchor="end">')
    for t in g["ticks"]:
        A('    <text x="%g" y="%g">%s</text>' % (
            g["plot_x"] - 14, g["ypx"](t) + 7, xml_escape(fmt_num(t))))
    A('  </g>')
    A('  <g id="bars">')
    for i, b in enumerate(g["bars"]):
        c = PALETTE[i % len(PALETTE)]
        A('    <rect id="bar_%d" data-evidence-id="%s" x="%g" y="%g" '
          'width="%g" height="%g" fill="%s" stroke="#000000" '
          'stroke-width="0.8"/>' % (i, xml_escape(b["evidence_id"]), b["x"],
                                    b["y"], b["w"], b["h"], c))
    A('  </g>')
    A('  <g id="errorbars" stroke="#000000" stroke-width="2.2" fill="none">')
    for e in g["errs"]:
        eid = xml_escape(e["evidence_id"])
        i = e["i"]
        A('    <line id="errbar_%d_line" data-evidence-id="%s" x1="%g" y1="%g" x2="%g" y2="%g"/>'
          % (i, eid, e["x"], e["ylo"], e["x"], e["yhi"]))
        A('    <line id="errbar_%d_lo" data-evidence-id="%s" x1="%g" y1="%g" x2="%g" y2="%g"/>'
          % (i, eid, e["x"] - e["cap"] / 2, e["ylo"], e["x"] + e["cap"] / 2, e["ylo"]))
        A('    <line id="errbar_%d_hi" data-evidence-id="%s" x1="%g" y1="%g" x2="%g" y2="%g"/>'
          % (i, eid, e["x"] - e["cap"] / 2, e["yhi"], e["x"] + e["cap"] / 2, e["yhi"]))
    A('  </g>')
    A('  <g id="vallabels" fill="#111111" font-size="20" text-anchor="middle">')
    for v in g["vallabels"]:
        A('    <text id="vallabel_%d" data-evidence-id="%s" x="%g" y="%g">%s</text>'
          % (v["i"], xml_escape(v["evidence_id"]), v["x"], v["y"],
             xml_escape(v["text"])))
    A('  </g>')
    A('  <g id="significance" stroke="#000000" stroke-width="1.6" '
      'fill="#111111" font-size="22" text-anchor="middle">')
    for s in g["sigs"]:
        A('    <line x1="%g" y1="%g" x2="%g" y2="%g"/>' % (s["x0"], s["y"], s["x1"], s["y"]))
        A('    <line x1="%g" y1="%g" x2="%g" y2="%g"/>' % (s["x0"], s["y"], s["x0"], s["y"] - 8))
        A('    <line x1="%g" y1="%g" x2="%g" y2="%g"/>' % (s["x1"], s["y"], s["x1"], s["y"] - 8))
        A('    <text x="%g" y="%g">%s</text>' % (
            (s["x0"] + s["x1"]) / 2, s["y"] - 10, xml_escape(s["label"])))
    A('  </g>')
    A('  <g id="xlabels" fill="#111111" font-size="24" text-anchor="middle">')
    for i, s in enumerate(g["series"]):
        A('    <text id="xlabel_%d" data-evidence-id="%s" x="%g" y="%g">%s</text>'
          % (i, xml_escape(s["evidence_ids"]["group"]), g["x_centers"][i],
             g["plot_y"] + g["plot_h"] + 44, xml_escape(s["group"])))
    A('  </g>')
    A('  <g id="axislabels" fill="#111111">')
    A('    <text x="%g" y="%g" font-size="26" text-anchor="middle">%s</text>' % (
        g["plot_x"] + g["plot_w"] / 2, H - 40, xml_escape(g["x_label"])))
    A('    <text x="%g" y="%g" font-size="26" text-anchor="middle" '
      'transform="rotate(-90 %g %g)">%s</text>' % (
        36, g["plot_y"] + g["plot_h"] / 2, 36, g["plot_y"] + g["plot_h"] / 2,
        xml_escape(g["y_label"])))
    A('  </g>')
    if g["title"]:
        A('  <g id="title" fill="#111111">')
        A('    <text x="%g" y="%g" font-size="34" font-weight="bold" '
          'text-anchor="middle">%s</text>' % (W / 2, 64, xml_escape(g["title"])))
        A('  </g>')
    if g["error_caption"]:
        A('  <g id="legend" fill="#111111" font-size="22">')
        A('    <text x="%g" y="%g">%s</text>' % (
            g["plot_x"] + g["plot_w"] - 20, g["plot_y"] - 26,
            xml_escape(g["error_caption"])))
        A('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#000000" '
          'stroke-width="2.2"/>' % (g["plot_x"] + g["plot_w"] - 180,
                                    g["plot_y"] - 30,
                                    g["plot_x"] + g["plot_w"] - 120,
                                    g["plot_y"] - 30))
        A('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#000000" '
          'stroke-width="2.2"/>' % (g["plot_x"] + g["plot_w"] - 156,
                                    g["plot_y"] - 38,
                                    g["plot_x"] + g["plot_w"] - 144,
                                    g["plot_y"] - 22))
        A('  </g>')
    A('</svg>')
    text = "\n".join(parts) + "\n"
    if out_path:
        d = os.path.dirname(os.path.abspath(out_path))
        os.makedirs(d, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text)
    return text


def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        elems = {}
        for el in root.iter():
            eid = el.get("id")
            if eid:
                elems[eid] = el.tag
        return {"svg": os.path.basename(svg_path),
                "parseable": True, "elements": len(elems),
                "has_bar": any(k.startswith("bar_") for k in elems),
                "has_errorbar": any(k.startswith("errbar_") for k in elems)}
    except Exception as e:
        return {"svg": os.path.basename(svg_path), "parseable": False,
                "error": str(e)}


# ---------------------------------------------------------------------------
# PNG 栅格化（纯标准库，zlib 编码）
# ---------------------------------------------------------------------------

def _png_chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data +
            struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def encode_png(width, height, rgba):
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    idat = zlib.compress(bytes(raw), 9)
    return sig + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + \
        _png_chunk(b"IEND", b"")


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def fill_rect(buf, W, H, x0, y0, x1, y1, color):
    x0, x1 = _clamp(int(round(x0)), 0, W), _clamp(int(round(x1)), 0, W)
    y0, y1 = _clamp(int(round(y0)), 0, H), _clamp(int(round(y1)), 0, H)
    if x1 <= x0 or y1 <= y0:
        return
    r, g, b, a = color
    for y in range(y0, y1):
        off = y * W * 4
        for x in range(x0, x1):
            i = off + x * 4
            buf[i] = r
            buf[i + 1] = g
            buf[i + 2] = b
            buf[i + 3] = a


def _seg_dist(px, py, x0, y0, x1, y1):
    vx, vy = x1 - x0, y1 - y0
    wx, wy = px - x0, py - y0
    c1 = vx * wx + vy * wy
    if c1 <= 0:
        return math.hypot(px - x0, py - y0)
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        return math.hypot(px - x1, py - y1)
    t = c1 / c2
    return math.hypot(px - (x0 + vx * t), py - (y0 + vy * t))


def draw_line(buf, W, H, x0, y0, x1, y1, color, width=1.0):
    half = width / 2.0
    minx = _clamp(int(min(x0, x1) - half - 1), 0, W)
    maxx = _clamp(int(max(x0, x1) + half + 2), 0, W)
    miny = _clamp(int(min(y0, y1) - half - 1), 0, H)
    maxy = _clamp(int(max(y0, y1) + half + 2), 0, H)
    r, g, b, a = color
    for y in range(miny, maxy):
        off = y * W * 4
        for x in range(minx, maxx):
            if _seg_dist(x + 0.5, y + 0.5, x0, y0, x1, y1) <= half:
                i = off + x * 4
                buf[i] = r
                buf[i + 1] = g
                buf[i + 2] = b
                buf[i + 3] = a


def text_width(text, scale):
    return max(0, (6 * len(text) - 1)) * scale


def draw_text(buf, W, H, x, y, text, color, scale=2, align="left",
              valign="top"):
    if scale <= 0 or not text:
        return
    tw = text_width(text, scale)
    gh = 7 * scale
    if align == "center":
        x -= tw / 2
    elif align == "right":
        x -= tw
    if valign == "middle":
        y -= gh / 2
    elif valign == "bottom":
        y -= gh
    r, g, b, a = color
    cx = x
    for ch in str(text):
        glyph = FONT.get(ch, FONT["□"])
        for gy, row in enumerate(glyph):
            for gx in range(5):
                if row[gx] == "1":
                    fill_rect(buf, W, H, cx + gx * scale, y + gy * scale,
                              cx + (gx + 1) * scale, y + (gy + 1) * scale,
                              (r, g, b, a))
        cx += 6 * scale


def draw_text_vertical(buf, W, H, x, y, text, color, scale=2):
    """逐字纵向堆叠，用于 PNG 中的纵轴标签（位图字体不能旋转）。"""
    if scale <= 0 or not text:
        return
    r, g, b, a = color
    cy = y
    for ch in str(text):
        glyph = FONT.get(ch, FONT["□"])
        for gy, row in enumerate(glyph):
            for gx in range(5):
                if row[gx] == "1":
                    fill_rect(buf, W, H, x + gx * scale, cy + gy * scale,
                              x + (gx + 1) * scale, cy + (gy + 1) * scale,
                              (r, g, b, a))
        cy += 8 * scale


def render_png(spec, out_path, W=1600, H=1000):
    g = layout_bar_chart(spec, W, H)
    buf = bytearray(W * H * 4)
    fill_rect(buf, W, H, 0, 0, W, H, (255, 255, 255, 255))
    gridc = (230, 230, 230, 255)
    axisc = (60, 60, 60, 255)
    textc = (20, 20, 20, 255)
    for t in g["ticks"]:
        y = g["ypx"](t)
        draw_line(buf, W, H, g["plot_x"], y, g["plot_x"] + g["plot_w"], y,
                  gridc, 1.0)
    draw_line(buf, W, H, g["plot_x"], g["plot_y"], g["plot_x"],
              g["plot_y"] + g["plot_h"], axisc, 2.5)
    draw_line(buf, W, H, g["plot_x"], g["plot_y"] + g["plot_h"],
              g["plot_x"] + g["plot_w"], g["plot_y"] + g["plot_h"], axisc, 2.5)
    for t in g["ticks"]:
        draw_text(buf, W, H, g["plot_x"] - 18, g["ypx"](t), fmt_num(t),
                  textc, 2, "right", "middle")
    for i, b in enumerate(g["bars"]):
        c = hex_to_rgb01(PALETTE[i % len(PALETTE)])
        rgba = (int(c[0] * 255), int(c[1] * 255), int(c[2] * 255), 255)
        fill_rect(buf, W, H, b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"], rgba)
        draw_line(buf, W, H, b["x"], b["y"], b["x"] + b["w"], b["y"],
                  (0, 0, 0, 255), 1.6)
        draw_line(buf, W, H, b["x"] + b["w"], b["y"], b["x"] + b["w"],
                  b["y"] + b["h"], (0, 0, 0, 255), 1.6)
    for e in g["errs"]:
        draw_line(buf, W, H, e["x"], e["ylo"], e["x"], e["yhi"],
                  (0, 0, 0, 255), 2.2)
        draw_line(buf, W, H, e["x"] - e["cap"] / 2, e["ylo"],
                  e["x"] + e["cap"] / 2, e["ylo"], (0, 0, 0, 255), 2.2)
        draw_line(buf, W, H, e["x"] - e["cap"] / 2, e["yhi"],
                  e["x"] + e["cap"] / 2, e["yhi"], (0, 0, 0, 255), 2.2)
    for v in g["vallabels"]:
        draw_text(buf, W, H, v["x"], v["y"], v["text"], textc, 2, "center",
                  "bottom")
    for s in g["sigs"]:
        draw_line(buf, W, H, s["x0"], s["y"], s["x1"], s["y"], (0, 0, 0, 255), 2.0)
        draw_line(buf, W, H, s["x0"], s["y"], s["x0"], s["y"] - 10, (0, 0, 0, 255), 2.0)
        draw_line(buf, W, H, s["x1"], s["y"], s["x1"], s["y"] - 10, (0, 0, 0, 255), 2.0)
        draw_text(buf, W, H, (s["x0"] + s["x1"]) / 2, s["y"] - 12, s["label"],
                  textc, 2, "center", "bottom")
    for i, s in enumerate(g["series"]):
        draw_text(buf, W, H, g["x_centers"][i], g["plot_y"] + g["plot_h"] + 36,
                  str(s["group"]), textc, 2, "center", "top")
    draw_text(buf, W, H, g["plot_x"] + g["plot_w"] / 2, H - 52, g["x_label"],
              textc, 3, "center", "top")
    ylab = g["y_label"]
    ylab_h = 8 * 2 * max(1, len(ylab))
    draw_text_vertical(buf, W, H, 30, g["plot_y"] + (g["plot_h"] - ylab_h) / 2,
                       ylab, textc, 2)
    if g["title"]:
        draw_text(buf, W, H, W / 2, 56, g["title"], textc, 4, "center", "middle")
    if g["error_caption"]:
        draw_text(buf, W, H, g["plot_x"] + g["plot_w"] - 20,
                  g["plot_y"] - 34, g["error_caption"], textc, 2, "right", "top")
        draw_line(buf, W, H, g["plot_x"] + g["plot_w"] - 190, g["plot_y"] - 28,
                  g["plot_x"] + g["plot_w"] - 130, g["plot_y"] - 28,
                  (0, 0, 0, 255), 2.2)
        draw_line(buf, W, H, g["plot_x"] + g["plot_w"] - 168, g["plot_y"] - 36,
                  g["plot_x"] + g["plot_w"] - 168, g["plot_y"] - 20,
                  (0, 0, 0, 255), 2.2)
    png = encode_png(W, H, buf)
    if out_path:
        d = os.path.dirname(os.path.abspath(out_path))
        os.makedirs(d, exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(png)
    return png


# ---------------------------------------------------------------------------
# 最小 PDF（向量，Helvetica/WinAnsi；中文以 '?' 降级并标注）
# ---------------------------------------------------------------------------

def render_pdf(spec, out_path, W=1600, H=1000):
    g = layout_bar_chart(spec, W, H)
    W_pt, H_pt = W * 0.24, H * 0.24

    def PX(x):
        return x * W_pt / W

    def PY(y):
        return H_pt * (1.0 - y / H)

    cmds = []
    cmds.append(b"%f %f %f rg" % (1.0, 1.0, 1.0))
    cmds.append(b"%f %f %f %f re f" % (0, 0, W_pt, H_pt))
    for t in g["ticks"]:
        y = g["ypx"](t)
        cmds.append(b"%f %f %f RG" % (0.90, 0.90, 0.90))
        cmds.append(b"0.6 w")
        cmds.append(b"%f %f m %f %f l S" % (PX(g["plot_x"]), PY(y),
                                            PX(g["plot_x"] + g["plot_w"]), PY(y)))
    cmds.append(b"0 0 0 RG")
    cmds.append(b"1.0 w")
    cmds.append(b"%f %f m %f %f l S" % (PX(g["plot_x"]), PY(g["plot_y"]),
                                        PX(g["plot_x"]), PY(g["plot_y"] + g["plot_h"])))
    cmds.append(b"%f %f m %f %f l S" % (PX(g["plot_x"]), PY(g["plot_y"] + g["plot_h"]),
                                        PX(g["plot_x"] + g["plot_w"]),
                                        PY(g["plot_y"] + g["plot_h"])))
    for t in g["ticks"]:
        cmds.append(_pdf_text(PX(g["plot_x"] - 18), PY(g["ypx"](t)) - 4,
                              10.0, fmt_num(t)))
    for i, b in enumerate(g["bars"]):
        r, gg, bb = hex_to_rgb01(PALETTE[i % len(PALETTE)])
        cmds.append(b"%f %f %f rg" % (r, gg, bb))
        cmds.append(b"%f %f %f %f re f" % (PX(b["x"]), PY(b["y"] + b["h"]),
                                           b["w"] * W_pt / W, b["h"] * H_pt / H))
        cmds.append(b"0 0 0 RG 0.6 w")
        cmds.append(b"%f %f %f %f re S" % (PX(b["x"]), PY(b["y"] + b["h"]),
                                           b["w"] * W_pt / W, b["h"] * H_pt / H))
    for e in g["errs"]:
        cmds.append(b"0 0 0 RG 0.9 w")
        cmds.append(b"%f %f m %f %f l S" % (PX(e["x"]), PY(e["ylo"]),
                                            PX(e["x"]), PY(e["yhi"])))
        cmds.append(b"%f %f m %f %f l S" % (
            PX(e["x"] - e["cap"] / 2), PY(e["ylo"]), PX(e["x"] + e["cap"] / 2),
            PY(e["ylo"])))
        cmds.append(b"%f %f m %f %f l S" % (
            PX(e["x"] - e["cap"] / 2), PY(e["yhi"]), PX(e["x"] + e["cap"] / 2),
            PY(e["yhi"])))
    for v in g["vallabels"]:
        cmds.append(_pdf_text(PX(v["x"]) - 12, PY(v["y"]) - 4, 9.0, v["text"]))
    for s in g["sigs"]:
        cmds.append(b"0 0 0 RG 0.9 w")
        cmds.append(b"%f %f m %f %f l S" % (PX(s["x0"]), PY(s["y"]),
                                            PX(s["x1"]), PY(s["y"])))
        cmds.append(b"%f %f m %f %f l S" % (PX(s["x0"]), PY(s["y"]),
                                            PX(s["x0"]), PY(s["y"] - 8)))
        cmds.append(b"%f %f m %f %f l S" % (PX(s["x1"]), PY(s["y"]),
                                            PX(s["x1"]), PY(s["y"] - 8)))
        cmds.append(_pdf_text(PX((s["x0"] + s["x1"]) / 2) - 4, PY(s["y"] - 10) - 4,
                              9.0, s["label"]))
    for i, s in enumerate(g["series"]):
        cmds.append(_pdf_text(PX(g["x_centers"][i]) - 8,
                              PY(g["plot_y"] + g["plot_h"] + 44) - 4,
                              10.0, str(s["group"])))
    cmds.append(_pdf_text(PX(g["plot_x"] + g["plot_w"] / 2) - 20, 24.0, 12.0,
                          g["x_label"]))
    cmds.append(_pdf_text(12.0, PY(g["plot_y"] + g["plot_h"] / 2) - 20, 12.0,
                          g["y_label"]))
    if g["title"]:
        cmds.append(_pdf_text(PX(W / 2) - 30, PY(64) - 8, 16.0, g["title"]))
    if g["error_caption"]:
        cmds.append(_pdf_text(PX(g["plot_x"] + g["plot_w"] - 190),
                              PY(g["plot_y"] - 34) - 4, 10.0, g["error_caption"]))
    pdf = _build_pdf(W_pt, H_pt, cmds)
    if out_path:
        d = os.path.dirname(os.path.abspath(out_path))
        os.makedirs(d, exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(pdf)
    return pdf


def _pdf_text(x, y, size, s):
    b = s.encode("cp1252", errors="replace")
    b = b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    return b"BT /F1 %f Tf %f %f Td (%s) Tj ET" % (size, x, y, b)


def _build_pdf(W_pt, H_pt, cmds):
    content = b"\n".join(cmds)
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>" % (W_pt, H_pt),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1, xref)
    return bytes(out)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

def _try_run(cmd):
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
        return proc.returncode == 0
    except Exception:
        return False


def _has_non_ascii(spec):
    def scan(x):
        if isinstance(x, str):
            if any(ord(c) > 127 for c in x):
                return True
        elif isinstance(x, dict):
            return any(scan(v) for v in x.values())
        elif isinstance(x, list):
            return any(scan(v) for v in x)
        return False
    return scan(spec)


def export_figure(spec_path, svg_path, out_dir, work):
    spec = load_json(spec_path) or {}
    records = []
    os.makedirs(out_dir, exist_ok=True)
    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")

    # PNG：优先外部高质量渲染器，否则纯 Python 栅格化
    png_tool = None
    png_font = None
    png_note = ""
    png_ok = False
    rsvg = shutil.which("rsvg-convert")
    inkscape = shutil.which("inkscape")
    if rsvg:
        if _try_run([rsvg, "-w", "1600", "-h", "1000", "-o", png_path, svg_path]):
            png_tool, png_font, png_ok = "rsvg-convert", "rasterized", True
    if not png_ok and inkscape:
        if _try_run([inkscape, svg_path, "--export-type=png",
                     "--export-filename=%s" % png_path, "-w", "1600",
                     "-h", "1000"]):
            png_tool, png_font, png_ok = "inkscape", "rasterized", True
    if not png_ok:
        try:
            render_png(spec, png_path)
            png_tool, png_font, png_ok = "py-rasterizer", "bitmap", True
            if _has_non_ascii(spec):
                png_note = ("位图字体不含 CJK 字形，非 ASCII 文本以占位符显示；"
                            "SVG 保留完整文本")
        except Exception as e:
            png_note = "纯 Python 栅格化失败：%s" % e
    if png_ok and os.path.exists(png_path):
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "width_px": 1600, "height_px": 1000, "dpi": 300,
                        "color_space": "RGB", "font_check": png_font,
                        "tool": png_tool, "note": png_note})
    else:
        records.append({"path": "figure.png", "format": "png",
                        "status": "failed", "reason": png_note or "PNG 导出失败",
                        "tool": png_tool or "none", "note": ""})

    # PDF：纯 Python 向量输出
    try:
        render_pdf(spec, pdf_path)
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "page": "384x240pt", "vector": True,
                        "font_check": "system-helvetica",
                        "tool": "py-pdf", "note": "中文标签降级为 '?'，见 result.json degradations"})
    except Exception as e:
        records.append({"path": "figure.pdf", "format": "pdf", "status": "failed",
                        "reason": str(e), "note": ""})

    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是合法 JSON 对象"], []
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in res:
            issues.append("缺少字段 %s" % k)
    if res.get("status") not in ("complete", "partial", "failed",
                                 "insufficient_evidence", "input_error", "ok"):
        warnings.append("status 取值非规范：%s" % res.get("status"))
    # evidence_map 逐条溯源检查
    for ev in res.get("evidence_map", []):
        if not isinstance(ev, dict):
            issues.append("evidence_map 存在非对象条目")
            continue
        if not ev.get("id"):
            issues.append("evidence 条目缺 id")
        if not ev.get("locator"):
            issues.append("evidence %s 缺 locator" % ev.get("id", "?"))
        if "quote" not in ev or ev.get("quote") is None:
            issues.append("evidence %s 缺逐字 quote" % ev.get("id", "?"))
        if not ev.get("source_ref"):
            issues.append("evidence %s 缺 source_ref" % ev.get("id", "?"))
    # 产物检查
    for ef in res.get("export_files", []):
        p = ef.get("path")
        if not p or ef.get("status") == "failed":
            continue
        fp = os.path.join(output_dir, p)
        if not os.path.exists(fp):
            warnings.append("export 文件不存在：%s" % p)
        else:
            with open(fp, "rb") as f:
                head = f.read(8)
            if p.lower().endswith(".png") and not head.startswith(b"\x89PNG"):
                issues.append("PNG 魔数不正确：%s" % p)
            if p.lower().endswith(".pdf") and not head.startswith(b"%PDF"):
                issues.append("PDF 魔数不正确：%s" % p)
    for es in res.get("editable_source_files", []):
        p = es.get("path")
        if p:
            fp = os.path.join(output_dir, p)
            if not os.path.exists(fp):
                warnings.append("可编辑源文件不存在：%s" % p)
            elif p.lower().endswith(".svg"):
                inv = svg_inventory(fp)
                if not inv.get("parseable"):
                    issues.append("SVG 无法解析：%s" % p)
    return issues, warnings


# ---------------------------------------------------------------------------
# 合并
# ---------------------------------------------------------------------------

def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = {"case_id": "unknown"}
    ev = load_json(evidence_path) if evidence_path and os.path.exists(evidence_path) else {}
    spec = load_json(spec_path) if spec_path and os.path.exists(spec_path) else {}
    export_rec = {}
    if work:
        export_rec = load_json(os.path.join(work, "export_records.json")) or {}
    if isinstance(ev, dict):
        res["evidence_map"] = ev.get("evidence_map", [])
        res["provenance"] = ev.get("provenance", [])
        for src in ev.get("sources", []):
            if src not in res.get("sources", []):
                res.setdefault("sources", []).append(src)
        for u in ev.get("uncertainty", []):
            if u not in res.get("uncertainty", []):
                res.setdefault("uncertainty", []).append(u)
    if isinstance(export_rec, dict) and export_rec.get("records"):
        res["export_files"] = export_rec["records"]
    if isinstance(spec, dict) and spec.get("series"):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [
            {"path": "figure.svg", "kind": "svg", "layers": True,
             "editable_text": True, "note": "分层可编辑；data-evidence-id 可追溯"}]
        png = os.path.join(os.path.dirname(result_path), "figure.png")
        if os.path.exists(png):
            res["primary_outputs"].append({"path": "figure.png", "kind": "png"})
    # 位图降级标注
    degs = list(res.get("degradations") or [])
    for ef in res.get("export_files", []):
        if ef.get("font_check") == "bitmap":
            d = {"item": "PNG 字体", "reason": "未找到 rsvg-convert/inkscape，"
                 "PNG 用内置位图字体栅格化", "impact": "非 ASCII 文本显示为占位符",
                 "mitigation": "SVG 保留完整文本；或安装 librsvg 后重跑 export"}
            if d not in degs:
                degs.append(d)
        if ef.get("format") == "pdf" and _has_non_ascii(spec):
            d = {"item": "PDF 字体", "reason": "PDF 使用 Helvetica/WinAnsi 标准字体",
                 "impact": "CJK 文本以 '?' 降级", "mitigation": "SVG 保留完整文本"}
            if d not in degs:
                degs.append(d)
    res["degradations"] = degs
    if res.get("export_files"):
        all_ok = all(ef.get("status") != "failed" for ef in res["export_files"])
        has_svg = os.path.exists(os.path.join(os.path.dirname(result_path),
                                              "figure.svg"))
        if all_ok and has_svg:
            res["status"] = "complete"
        elif has_svg:
            res["status"] = "partial"
        else:
            res["status"] = "failed"
    else:
        res["status"] = "partial" if res.get("status") != "failed" else "failed"
    if not isinstance(res.get("change_log"), list):
        res["change_log"] = []
    res["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "合并 evidence_map / provenance / sources"})
    save_json(result_path, res)
    return res
