#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 生物实验样本计数与误差线 Skill 的核心实现。

仅依赖 Python 标准库。功能分区：
  0) 时间与容错读写（BOM / 坏编码 / 坏 JSON 均不崩溃）
  1) 输入发现与 case / task 扫描（output_contract 原样回填）
  2) 表格解析（CSV / TSV / SSV / JSON / Markdown 表格 / 最小 xlsx）
  3) 样本计数与统计（n / mean / SD / SEM / 95%CI，双尾 t 表线性插值）
  4) figure_spec 与 evidence_map 构建（locator + 逐字 quote）
  5) 确定性 SVG 渲染（柱状 / 点图 + 误差线 + n 标注 + 图例，分层可编辑）
  6) SVG -> PNG/PDF 导出（cairosvg / rsvg-convert / inkscape / ImageMagick 依次尝试）
  7) 契约校验与证据合并
"""

import csv
import json
import math
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 0) 基础工具
# ---------------------------------------------------------------------------

PALETTE = ["#0072B2", "#D55E00", "#009E73", "#CC79A7",
           "#56B4E9", "#E69F00", "#000000", "#F0E442"]

# 双尾 95% t 临界值表（df -> t*）
T_CRITICAL_95 = {
    1: 12.7062, 2: 4.3027, 3: 3.1824, 4: 2.7764, 5: 2.5706,
    6: 2.4469, 7: 2.3646, 8: 2.3060, 9: 2.2622, 10: 2.2281,
    11: 2.2010, 12: 2.1788, 13: 2.1604, 14: 2.1448, 15: 2.1314,
    16: 2.1199, 17: 2.1098, 18: 2.1009, 19: 2.0930, 20: 2.0860,
    21: 2.0796, 22: 2.0739, 23: 2.0687, 24: 2.0639, 25: 2.0595,
    26: 2.0555, 27: 2.0518, 28: 2.0484, 29: 2.0452, 30: 2.0423,
    40: 2.0211, 50: 2.0086, 60: 2.0003, 80: 1.9901, 100: 1.9840,
    120: 1.9799, 200: 1.9719, 500: 1.9647,
}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    elif raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        enc = "utf-16"
        return raw.decode(enc, errors="replace")
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def load_json(path):
    try:
        return json.loads(load_text(path))
    except Exception:
        return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def save_text(path, text):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# ---------------------------------------------------------------------------
# 1) 输入发现与扫描
# ---------------------------------------------------------------------------

def discover_inputs(input_dir):
    case_path = None
    task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("input dir 不存在: %s" % input_dir)
        return None, None, [], warnings
    try:
        names = sorted(os.listdir(input_dir))
    except Exception as e:
        warnings.append("无法列举 input dir: %s" % e)
        return None, None, [], warnings
    for name in names:
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        elif low in ("resources.yaml", "resources.yml", "environment.json"):
            continue
        elif low.endswith((".csv", ".tsv", ".txt", ".tab", ".ssv", ".json", ".md",
                           ".xlsx", ".xls", ".ods", ".pdf", ".png", ".jpg",
                           ".jpeg", ".tif", ".tiff", ".svg")):
            materials.append(p)
    if not case_path:
        for name in names:
            p = os.path.join(input_dir, name)
            if name.lower().endswith(".json") and os.path.isfile(p):
                case_path = p
                break
    return case_path, task_path, materials, warnings


def _flatten_contract(c):
    keys = []
    if isinstance(c, dict):
        keys = list(c.keys())
    elif isinstance(c, list):
        for it in c:
            if isinstance(it, dict):
                keys.extend(list(it.keys()))
            elif isinstance(it, str):
                keys.append(it)
    elif isinstance(c, str):
        keys.append(c)
    return keys


def scan_cases_and_tasks(case_path, task_path):
    summary = {
        "case_id": "unknown",
        "case_path": case_path or "",
        "task_path": task_path or "",
        "output_contract": None,
        "contract_keys": [],
        "task_text": "",
        "hints": {},
    }
    if case_path and os.path.isfile(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            cid = (data.get("case_id") or data.get("caseId") or data.get("id")
                   or data.get("case") or None)
            summary["case_id"] = str(cid) if cid is not None else "unknown"
            summary["output_contract"] = data.get("output_contract")
            summary["contract_keys"] = _flatten_contract(data.get("output_contract"))
            hints = data.get("hints") or data.get("plot_hints") or data.get("plot_spec") or {}
            if isinstance(hints, dict):
                summary["hints"] = dict(hints)
            for k in ("group_col", "value_col", "error_type", "errorbar_type",
                      "chart_type", "x_label", "y_label", "y_unit", "title",
                      "show_points", "width", "height"):
                if k in data and k not in summary["hints"]:
                    summary["hints"][k] = data[k]
    if task_path and os.path.isfile(task_path):
        summary["task_text"] = load_text(task_path)
    return summary


# ---------------------------------------------------------------------------
# 2) 表格解析
# ---------------------------------------------------------------------------

def _sniff_delimiter(text):
    head = text[:8000]
    lines = [l for l in head.splitlines() if l.strip()]
    if not lines:
        return None
    counts = {}
    for ch in (",", "\t", ";", "|"):
        counts[ch] = sum(l.count(ch) for l in lines[:12])
    best = max(counts, key=counts.get)
    if counts[best] == 0:
        return None
    return best


def parse_delimited(text):
    delim = _sniff_delimiter(text)
    if delim is None:
        return None, []
    lines = [l for l in text.splitlines() if l.strip()]
    rows = []
    for l in lines:
        s = l.strip()
        if delim == "|":
            s = s.strip("|")
        try:
            rows.append(list(csv.reader([s], delimiter=delim))[0])
        except Exception:
            continue
    rows = [r for r in rows if not all(
        re.fullmatch(r"-{1,}|:?-+:?", (c or "").strip()) for c in r)]
    if not rows:
        return None, []
    header = [str(c).strip() for c in rows[0]]
    body = [[str(c).strip() for c in r] for r in rows[1:]]
    return header, body


def parse_json_table(obj):
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        keys = []
        for x in obj:
            for k in x:
                if k not in keys:
                    keys.append(k)
        rows = [[x.get(k, "") for k in keys] for x in obj]
        return keys, rows
    if isinstance(obj, dict):
        if all(isinstance(v, list) for v in obj.values()):
            keys = list(obj.keys())
            n = max((len(v) for v in obj.values()), default=0)
            rows = []
            for i in range(n):
                rows.append([obj[k][i] if i < len(obj[k]) else "" for k in keys])
            return keys, rows
        return list(obj.keys()), [[obj[k] for k in obj.keys()]]
    return None, []


def _col_to_idx(ref):
    n = 0
    for ch in ref.upper():
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n - 1


def read_xlsx_rows(path):
    """最小 xlsx 读取器：只读第一个 sheet，返回 [header, ...]。仅标准库。"""
    import zipfile
    try:
        z = zipfile.ZipFile(path)
    except Exception as e:
        return None, "not a zip/xlsx: %s" % e
    try:
        names = set(z.namelist())
        M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

        def root_of(name):
            if name not in names:
                return None
            try:
                return ET.fromstring(z.read(name))
            except Exception:
                return None

        wb = root_of("xl/workbook.xml")
        if wb is None:
            return None, "no workbook.xml"
        rid = None
        for sheet in wb.findall(".//{%s}sheets/{%s}sheet" % (M, M)):
            rid = sheet.get("{%s}id" % R)
            break
        target = "xl/worksheets/sheet1.xml"
        rels = root_of("xl/_rels/workbook.xml.rels")
        if rels is not None and rid:
            for rel in rels.findall(".//{%s}Relationship" % R):
                if rel.get("Id") == rid:
                    t = rel.get("Target") or ""
                    target = "xl/" + t.lstrip("/") if not t.startswith("xl/") else t
                    break
        sheet = root_of(target) or root_of("xl/worksheets/sheet1.xml")
        if sheet is None:
            return None, "no sheet xml"
        sst = []
        ss = root_of("xl/sharedStrings.xml")
        if ss is not None:
            for si in ss.findall(".//{%s}si" % M):
                txt = "".join(t.text or "" for t in si.iter("{%s}t" % M))
                sst.append(txt)
        rows_out = []
        for row in sheet.findall(".//{%s}sheetData/{%s}row" % (M, M)):
            cells = {}
            for c in row.findall("{%s}c" % M):
                ref = c.get("r") or ""
                t = c.get("t")
                v = c.find("{%s}v" % M)
                val = v.text if v is not None else ""
                if t == "s" and val:
                    try:
                        val = sst[int(val)]
                    except Exception:
                        pass
                m = re.match(r"([A-Za-z]+)", ref)
                if m:
                    cells[_col_to_idx(m.group(1))] = val
            if cells:
                rows_out.append([cells.get(i, "") for i in range(max(cells) + 1)])
        return rows_out, "xlsx"
    finally:
        z.close()


def load_table(path):
    """返回 (header, rows, note)。"""
    if not os.path.isfile(path):
        return None, [], "file missing"
    low = path.lower()
    try:
        if low.endswith(".json"):
            obj = load_json(path)
            if obj is None:
                return None, [], "bad json"
            header, rows = parse_json_table(obj)
            return header, rows, "json"
        if low.endswith((".xlsx", ".xls")):
            res, note = read_xlsx_rows(path)
            if res is None:
                return None, [], note
            if not res:
                return None, [], "empty xlsx"
            return [str(c).strip() for c in res[0]], \
                [[str(c).strip() for c in r] for r in res[1:]], note
        if low.endswith(".ods"):
            return None, [], "ods not supported by stdlib; convert to csv/xlsx"
        text = load_text(path)
        header, rows = parse_delimited(text)
        if header is None:
            return None, [], "no delimiter detected"
        return header, rows, "delimited"
    except Exception as e:
        return None, [], "parse error: %s" % e


def to_float(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    for cand in (s, s.replace(",", ""), s.replace(" ", "")):
        try:
            return float(cand)
        except Exception:
            continue
    return None


def _col_float_ratio(vals):
    tot = 0
    fl = 0
    for v in vals:
        if v is None or str(v).strip() == "":
            continue
        tot += 1
        if to_float(v) is not None:
            fl += 1
    return (fl / tot) if tot else 0.0


def detect_columns(header, rows, hints):
    ncol = len(header) if header else 0
    col_vals = [[r[i] if i < len(r) else "" for r in rows] for i in range(ncol)]
    numeric_idx = []
    text_idx = []
    for i, vals in enumerate(col_vals):
        r = _col_float_ratio(vals)
        if r >= 0.95:
            numeric_idx.append(i)
        elif r <= 0.2:
            text_idx.append(i)
    group_idx = None
    if hints.get("group_col") is not None:
        g = str(hints["group_col"])
        if g in header:
            group_idx = header.index(g)
        elif g.isdigit() and int(g) < ncol:
            group_idx = int(g)
    if group_idx is None:
        if text_idx and text_idx[0] == 0:
            group_idx = 0
        elif text_idx:
            group_idx = text_idx[0]
        elif ncol > 0:
            group_idx = 0
    value_cols = list(numeric_idx)
    if hints.get("value_col") is not None:
        v = str(hints["value_col"])
        if v in header:
            value_cols = [header.index(v)]
        elif v.isdigit() and int(v) < ncol:
            value_cols = [int(v)]
    return {"header": header, "group_idx": group_idx, "value_cols": value_cols,
            "numeric_idx": numeric_idx, "text_idx": text_idx, "n_rows": len(rows)}


def _first_index(hl, names):
    for i, h in enumerate(hl):
        if h in names:
            return i
    return None


SUMM_MEAN = ("mean", "avg", "average", "均值", "平均值")
SUMM_SD = ("sd", "std", "stddev", "标准差")
SUMM_SEM = ("sem", "se", "stderr", "standard error", "标准误", "标准误差")
SUMM_N = ("n", "count", "sample size", "样本数", "样本量", "重复数")
SUMM_CI_LO = ("ci_lo", "ci_low", "lower", "lower95", "下限")
SUMM_CI_HI = ("ci_hi", "ci_high", "upper", "upper95", "上限")


def _is_summarized(hl):
    return (any(h in hl for h in SUMM_MEAN) and
            any(h in hl for h in SUMM_SD + SUMM_SEM +
                SUMM_CI_LO + SUMM_CI_HI))


def build_groups(header, rows, det, hints):
    """把表转成 groups（含 src 溯源）。"""
    if not header or not rows:
        return [], []
    hl = [h.lower() for h in header]
    gi = det["group_idx"]
    if gi is None:
        return [], []
    groups = []
    warnings = []
    if _is_summarized(hl):
        groups, warnings = _build_summarized(header, rows, det, hints)
    elif len(det["value_cols"]) == 1:
        groups, warnings = _build_long(header, rows, det, hints)
    else:
        groups, warnings = _build_wide(header, rows, det, hints)
    return groups, warnings


def _src_for(src_ref, fmt, row_ids, quote):
    return {"file": src_ref, "format": fmt, "rows": row_ids, "quote": quote}


def _build_long(header, rows, det, hints, src_ref=""):
    gi = det["group_idx"]
    vi = det["value_cols"][0]
    acc = {}
    for r, row in enumerate(rows):
        if gi >= len(row) or vi >= len(row):
            continue
        label = row[gi] or ("row%d" % (r + 2))
        v = to_float(row[vi])
        if v is None:
            continue
        a = acc.setdefault(label, {"vals": [], "rows": [], "txt": []})
        a["vals"].append(v)
        a["rows"].append(r + 2)
        a["txt"].append(row[vi])
    groups = []
    for i, (label, a) in enumerate(acc.items()):
        rows_str = ",".join(str(x) for x in a["rows"])
        quote = "; ".join("%s=%s" % (label, t) for t in a["txt"])
        groups.append({
            "id": "g%d" % i, "label": label, "values": a["vals"],
            "src": _src_for(src_ref, "long-table", rows_str, quote),
        })
    return groups, []


def _build_wide(header, rows, det, hints, src_ref=""):
    gi = det["group_idx"]
    groups = []
    for r, row in enumerate(rows):
        if gi >= len(row):
            continue
        label = row[gi] or ("row%d" % (r + 2))
        vals = []
        txt = []
        for vi in det["value_cols"]:
            if vi < len(row):
                v = to_float(row[vi])
                if v is not None:
                    vals.append(v)
                    txt.append(row[vi])
        if not vals:
            continue
        quote = ", ".join(txt)
        groups.append({
            "id": "g%d" % len(groups), "label": label, "values": vals,
            "src": _src_for(src_ref, "wide-table", str(r + 2), quote),
        })
    return groups, []


def _build_summarized(header, rows, det, hints, src_ref=""):
    hl = [h.lower() for h in header]
    gi = det["group_idx"]
    mean_i = _first_index(hl, SUMM_MEAN)
    sd_i = _first_index(hl, SUMM_SD)
    sem_i = _first_index(hl, SUMM_SEM)
    n_i = _first_index(hl, SUMM_N)
    clo_i = _first_index(hl, SUMM_CI_LO)
    chi_i = _first_index(hl, SUMM_CI_HI)
    groups = []

    def g(row, i):
        return to_float(row[i]) if i is not None and i < len(row) else None

    for r, row in enumerate(rows):
        label = row[gi] if gi is not None and gi < len(row) else ("row%d" % (r + 2))
        given = {"n": g(row, n_i), "mean": g(row, mean_i), "sd": g(row, sd_i),
                 "sem": g(row, sem_i), "ci95_lo": g(row, clo_i),
                 "ci95_hi": g(row, chi_i)}
        parts = []
        for key, i in (("n", n_i), ("mean", mean_i), ("sd", sd_i),
                       ("sem", sem_i), ("ci_lo", clo_i), ("ci_hi", chi_i)):
            if i is not None and i < len(row):
                parts.append("%s=%s" % (key, row[i]))
        quote = "; ".join(parts)
        groups.append({
            "id": "g%d" % len(groups), "label": label, "values": [], "given": given,
            "src": _src_for(src_ref, "summarized-table", str(r + 2), quote),
        })
    return groups, []


# ---------------------------------------------------------------------------
# 3) 统计
# ---------------------------------------------------------------------------

def t_critical(df):
    if df < 1:
        return None
    keys = sorted(T_CRITICAL_95)
    if df <= keys[0]:
        return T_CRITICAL_95[keys[0]]
    if df >= keys[-1]:
        return T_CRITICAL_95[keys[-1]]
    hi = keys[0]
    for k in keys:
        if k > df:
            hi = k
            break
    lo = max(k for k in keys if k <= df)
    t_lo = T_CRITICAL_95[lo]
    t_hi = T_CRITICAL_95[hi]
    return t_lo + (t_hi - t_lo) * (df - lo) / (hi - lo)


def compute_stats(values, given=None):
    given = given or {}
    vals = [to_float(v) for v in values]
    vals = [v for v in vals if v is not None]
    n = given.get("n")
    if n is None:
        n = len(vals)
    else:
        n = int(round(float(n))) if n is not None else len(vals)
    mean = given.get("mean")
    if mean is None and vals:
        mean = sum(vals) / len(vals)
    sd = given.get("sd")
    if sd is None and len(vals) >= 2:
        sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (len(vals) - 1))
    sem = given.get("sem")
    if sem is None and sd is not None and n and n >= 2:
        sem = sd / math.sqrt(n)
    elif sem is None and len(vals) >= 2:
        sem = sd / math.sqrt(len(vals))
    if sd is None and sem is not None and n and n >= 2:
        sd = sem * math.sqrt(n)
    if n is None and sd is not None and sem is not None and sem > 0:
        n = int(round((sd / sem) ** 2))
    ci_lo = given.get("ci95_lo")
    ci_hi = given.get("ci95_hi")
    if (ci_lo is None or ci_hi is None) and sem is not None and n and n >= 2:
        t = t_critical(n - 1)
        if t is not None:
            ci_lo = mean - t * sem
            ci_hi = mean + t * sem
    return {
        "n": int(n) if n else 0,
        "mean": mean,
        "sd": sd,
        "sem": sem,
        "ci95_lo": ci_lo,
        "ci95_hi": ci_hi,
        "t_critical": t_critical(int(n) - 1) if n and n >= 2 else None,
    }


def finalize_groups(groups):
    out = []
    for g in groups:
        s = compute_stats(g.get("values", []), g.get("given"))
        item = {
            "id": g.get("id", "g%d" % len(out)),
            "label": g.get("label", ""),
            "values": g.get("values", []),
            "src": g.get("src", {}),
        }
        item.update(s)
        out.append(item)
    return out


def error_span(g, disp_err):
    if (g.get("n") or 0) < 2:
        return None
    m = g.get("mean")
    if m is None:
        return None
    if disp_err in ("SD", "std"):
        if g.get("sd") is None:
            return None
        return (m - g["sd"], m + g["sd"])
    if disp_err in ("SEM", "SE"):
        if g.get("sem") is None:
            return None
        return (m - g["sem"], m + g["sem"])
    if disp_err in ("CI95", "CI"):
        if g.get("ci95_lo") is None or g.get("ci95_hi") is None:
            return None
        return (g["ci95_lo"], g["ci95_hi"])
    return None


def resolve_error_type(hints):
    t = str(hints.get("error_type") or hints.get("errorbar_type") or "").strip().lower()
    mapping = {
        "sd": "SD", "std": "SD", "standard deviation": "SD", "标准差": "SD",
        "sem": "SEM", "se": "SEM", "standard error": "SEM", "标准误": "SEM",
        "ci": "CI95", "ci95": "CI95", "95%ci": "CI95", "95% ci": "CI95",
        "置信区间": "CI95",
    }
    if t in mapping:
        return mapping[t]
    return "SEM"  # 默认：常见于生物学柱状图；未指定时写入 uncertainty


# ---------------------------------------------------------------------------
# 4) figure_spec 与 evidence_map
# ---------------------------------------------------------------------------

def analyze_materials(materials, input_dir, hints):
    """扫描材料并返回 (spec_groups, evidence, sources, warnings)。"""
    groups = []
    evidence = []
    sources = []
    warnings = []
    used = False
    for m in materials:
        rel = os.path.relpath(m, input_dir)
        header, rows, note = load_table(m)
        if header is None or not rows:
            warnings.append({"item": rel, "reason": note,
                             "impact": "该材料未参与成图",
                             "mitigation": "换 csv/tsv/json/xlsx 或提供可解析文本"})
            sources.append({"ref": rel, "path": m, "used_for": "未能解析",
                            "note": note})
            continue
        det = detect_columns(header, rows, hints)
        gs, warn = build_groups(header, rows, det, hints)
        for g in gs:
            g["src"]["file"] = rel
        groups.extend(gs)
        for w in warn:
            warnings.append({"item": rel, "reason": w, "impact": "", "mitigation": ""})
        sources.append({"ref": rel, "path": m,
                        "used_for": "样本计数与误差线数据",
                        "format": note,
                        "columns": header,
                        "n_rows": len(rows)})
        # 证据：按组记录
        for g in gs:
            src = g.get("src", {})
            vals_txt = ", ".join(str(v) for v in g.get("values", []))
            quote = src.get("quote") or vals_txt
            evidence.append({
                "id": "ev_%s_values" % g.get("id", ""),
                "claim_kind": "values",
                "claim": "%s 组的原始样本值" % g.get("label", ""),
                "source_ref": rel,
                "locator": {"file": rel, "format": src.get("format"),
                            "rows": src.get("rows")},
                "quote": quote,
                "status": "confirmed",
                "basis": "text",
                "maps_to": [g.get("id", "")],
                "notes": "",
            })
        used = True
    if not used:
        warnings.append({"item": "materials", "reason": "未发现可解析的数据表",
                         "impact": "无法成图", "mitigation": "提供 csv/tsv/json/xlsx 数据"})
    groups = finalize_groups(groups)
    # 每个组的统计证据
    for g in groups:
        s = {k: g[k] for k in ("n", "mean", "sd", "sem", "ci95_lo", "ci95_hi")}
        evidence.append({
            "id": "ev_%s_stats" % g["id"],
            "claim_kind": "statistics",
            "claim": "%s: n=%s mean=%.6g SD=%.6g SEM=%.6g" % (
                g["label"], g.get("n"),
                g.get("mean") if g.get("mean") is not None else float("nan"),
                g.get("sd") if g.get("sd") is not None else float("nan"),
                g.get("sem") if g.get("sem") is not None else float("nan")),
            "source_ref": g.get("src", {}).get("file", ""),
            "locator": {"file": g.get("src", {}).get("file", ""),
                        "rows": g.get("src", {}).get("rows", "")},
            "quote": g.get("src", {}).get("quote", ""),
            "status": "confirmed",
            "basis": "computed",
            "maps_to": [g["id"]],
            "notes": "统计量由原始值计算（SD 为样本标准差，df=n-1）",
        })
    return groups, evidence, sources, warnings


def build_spec(summary, groups, hints):
    error = resolve_error_type(hints)
    layout = {"width": 1000, "height": 700,
              "margin": {"l": 90, "r": 50, "t": 70, "b": 90},
              "font": "Arial, Helvetica, sans-serif"}
    if hints.get("width"):
        try:
            layout["width"] = int(hints["width"])
        except Exception:
            pass
    if hints.get("height"):
        try:
            layout["height"] = int(hints["height"])
        except Exception:
            pass
    chart = str(hints.get("chart_type") or "").strip().lower()
    if chart not in ("bar", "barplot", "dot", "dotplot", "scatter", "point", "点图", "柱状图"):
        chart = "bar"
    if chart in ("点图", "dot", "dotplot", "scatter", "point"):
        chart = "dot"
    else:
        chart = "bar"
    title = hints.get("title") or ""
    x_label = hints.get("x_label") or ""
    y_label = hints.get("y_label") or ""
    y_unit = hints.get("y_unit") or ""
    if not title:
        title = "生物实验样本计数与误差线"
    if not y_label:
        y_label = "观测值"
    return {
        "title": title,
        "chart_type": chart,
        "x_label": x_label,
        "y_label": y_label,
        "y_unit": y_unit,
        "display_error": error,
        "show_points": bool(hints.get("show_points", chart == "dot")),
        "groups": groups,
        "layout": layout,
        "palette": list(PALETTE),
        "errorbar_rule": "仅对独立重复样本(n>=2)绘制误差线；图中注明误差类型",
    }


# ---------------------------------------------------------------------------
# 5) SVG 渲染
# ---------------------------------------------------------------------------

def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def sig_fmt(x, sig=3):
    if x is None:
        return ""
    if x == 0:
        return "0"
    return ("%%.%dg" % sig) % float(x)


def _nice_step(raw):
    if raw <= 0:
        return 1.0
    exp = math.floor(math.log10(raw))
    base = 10.0 ** exp
    for m in (1.0, 2.0, 5.0, 10.0):
        if raw <= m * base:
            return m * base
    return 10.0 * base


def nice_ticks(lo, hi, target=5):
    if hi <= lo:
        return [lo]
    step = _nice_step((hi - lo) / max(target, 1))
    start = math.ceil(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 1e-9:
        ticks.append(round(v, 12))
        v += step
    return ticks


def _tick_label(v):
    if abs(v) < 1e-12:
        return "0"
    if abs(v) >= 1e4 or abs(v) < 1e-3:
        s = "%.2e" % v
        return s.replace("e+0", "e").replace("e-0", "e-")
    return sig_fmt(v, 4)


def _data_range(groups, disp_err):
    ys = []
    for g in groups:
        m = g.get("mean")
        if m is not None:
            ys.append(m)
        e = error_span(g, disp_err)
        if e:
            ys.extend([e[0], e[1]])
    if not ys:
        return 0.0, 1.0
    return min(ys), max(ys)


def render_svg(spec, out_path):
    chart = spec.get("chart_type", "bar")
    if chart == "dot":
        svg = _render_plot(spec, dot_mode=True)
    else:
        svg = _render_plot(spec, dot_mode=False)
    save_text(out_path, svg)
    return svg


def _render_plot(spec, dot_mode=False):
    lay = spec.get("layout", {})
    W = int(lay.get("width", 1000))
    H = int(lay.get("height", 700))
    m = lay.get("margin", {"l": 90, "r": 50, "t": 70, "b": 90})
    font = lay.get("font", "Arial, Helvetica, sans-serif")
    groups = spec.get("groups", [])
    disp_err = spec.get("display_error", "SEM")
    palette = spec.get("palette") or PALETTE
    title = spec.get("title", "")
    x_label = spec.get("x_label", "")
    y_label = spec.get("y_label", "")
    y_unit = spec.get("y_unit", "")
    show_points = bool(spec.get("show_points", dot_mode))

    ml, mr, mt, mb = int(m["l"]), int(m["r"]), int(m["t"]), int(m["b"])
    pw = W - ml - mr
    ph = H - mt - mb
    n_groups = max(len(groups), 1)

    lo_d, hi_d = _data_range(groups, disp_err)
    ymin = 0.0 if lo_d >= 0 else lo_d - (hi_d - lo_d) * 0.1
    pad = (hi_d - ymin) * 0.12 if hi_d > ymin else 1.0
    ymax = hi_d + pad

    def ypos(v):
        if hi_d == ymin:
            return mt + ph / 2.0
        return mt + (ymax - v) / (ymax - ymin) * ph

    def xpos(i):
        return ml + (i + 0.5) * pw / n_groups

    slot = pw / n_groups
    bar_w = min(slot * 0.6, 70) if not dot_mode else slot * 0.5

    parts = []
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'width="%d" height="%d" viewBox="0 0 %d %d" '
                 'font-family="%s">' % (W, H, W, H, esc(font)))
    parts.append('  <desc>生物实验样本计数与误差线图；误差线=%s；'
                 'n>=2 才绘制误差线</desc>' % esc(disp_err))
    parts.append('  <!-- 层1：背景 -->')
    parts.append('  <g id="background">'
                 '<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>'
                 '</g>' % (W, H))

    parts.append('  <!-- 层2：坐标轴与网格 -->')
    ax = ['  <g id="axes">']
    ticks = nice_ticks(ymin, ymax)
    for t in ticks:
        yy = ypos(t)
        ax.append('<line x1="%g" y1="%g" x2="%g" y2="%g" '
                  'stroke="#d0d0d0" stroke-width="1"/>' % (ml, yy, ml + pw, yy))
        ax.append('<text x="%g" y="%g" font-size="13" fill="#333" '
                  'text-anchor="end" dominant-baseline="middle">%s</text>'
                  % (ml - 10, yy, esc(_tick_label(t))))
    ax.append('<line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#000" '
              'stroke-width="1.5"/>' % (ml, ypos(ymin), ml + pw, ypos(ymin)))
    ax.append('<line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#000" '
              'stroke-width="1.5"/>' % (ml, mt, ml, mt + ph))
    ax.append('</g>')
    parts.extend(ax)

    parts.append('  <!-- 层3：数据（柱/点 + 误差线） -->')
    data = ['  <g id="data">']
    for i, g in enumerate(groups):
        color = palette[i % len(palette)]
        cx = xpos(i)
        mean = g.get("mean")
        eid = "ev_%s_values" % g.get("id", "g%d" % i)
        sref = esc(g.get("src", {}).get("file", ""))
        gid = g.get("id", "g%d" % i)
        data.append('<g id="%s" data-evidence-id="%s" data-source-ref="%s">'
                    % (esc(gid), esc(eid), sref))
        if mean is not None:
            e = error_span(g, disp_err)
            # 误差线（画在柱/点之前，避免被覆盖）
            if e:
                y0 = ypos(e[1])
                y1 = ypos(e[0])
                data.append('<line class="errorbar" x1="%g" y1="%g" x2="%g" '
                            'y2="%g" stroke="#000" stroke-width="2"/>'
                            % (cx, y0, cx, y1))
                cap = min(bar_w * 0.35, 8)
                data.append('<line x1="%g" y1="%g" x2="%g" y2="%g" '
                            'stroke="#000" stroke-width="2"/>'
                            % (cx - cap, y0, cx + cap, y0))
                data.append('<line x1="%g" y1="%g" x2="%g" y2="%g" '
                            'stroke="#000" stroke-width="2"/>'
                            % (cx - cap, y1, cx + cap, y1))
            if dot_mode:
                r = 6.5
                data.append('<circle cx="%g" cy="%g" r="%g" fill="%s" '
                            'stroke="#000" stroke-width="1.2"/>'
                            % (cx, ypos(mean), r, color))
            else:
                y_base = ypos(0.0) if ymin <= 0.0 <= ymax else ypos(ymin)
                y_top = ypos(mean)
                x0 = cx - bar_w / 2.0
                data.append('<rect class="bar" x="%g" y="%g" width="%g" '
                            'height="%g" fill="%s" stroke="#000" '
                            'stroke-width="0.8" data-group="%s"/>'
                            % (x0, min(y_top, y_base), bar_w,
                               abs(y_base - y_top), color, esc(g["label"])))
        if show_points and g.get("values"):
            for j, v in enumerate(g["values"]):
                jx = _jitter(cx, i, j, slot)
                data.append('<circle class="datapoint" cx="%g" cy="%g" r="2.6" '
                            'fill="%s" fill-opacity="0.85" stroke="none"/>'
                            % (jx, ypos(v), color))
        # n 标注（画在组内下方）
        n = g.get("n")
        if n:
            data.append('<text class="n-label" x="%g" y="%g" font-size="13" '
                        'fill="#222" text-anchor="middle">n=%d</text>'
                        % (cx, mt + ph + 22, n))
        data.append('</g>')
    data.append('</g>')
    parts.extend(data)

    parts.append('  <!-- 层4：标题、轴标签、图例 -->')
    lab = ['  <g id="labels">']
    if title:
        lab.append('<text x="%g" y="%g" font-size="19" font-weight="bold" '
                   'text-anchor="middle" fill="#000">%s</text>'
                   % (ml + pw / 2.0, 34, esc(title)))
    ylab = y_label + (" (%s)" % y_unit if y_unit else "")
    if ylab:
        lab.append('<text x="%g" y="%g" font-size="15" text-anchor="middle" '
                   'transform="rotate(-90 %g %g)" fill="#000">%s</text>'
                   % (22, mt + ph / 2.0, 22, mt + ph / 2.0, esc(ylab)))
    xlabs = []
    for i, g in enumerate(groups):
        xlabs.append('%s' % esc(g["label"]))
    if x_label:
        lab.append('<text x="%g" y="%g" font-size="15" text-anchor="middle" '
                   'fill="#000">%s</text>'
                   % (ml + pw / 2.0, H - 12, esc(x_label)))
    for i, g in enumerate(groups):
        cx = xpos(i)
        lab.append('<text x="%g" y="%g" font-size="13" text-anchor="middle" '
                   'fill="#000">%s</text>' % (cx, mt + ph + 42, esc(g["label"])))
    # 图例
    leg_txt = "误差线：%s（%d 组）" % (disp_err, n_groups)
    if dot_mode:
        leg_txt += "；大点为均值，小点为各样本"
    else:
        leg_txt += "；柱高为均值，柱从 0 起"
    leg_w = _text_width(leg_txt, 13) + 24
    lab.append('<rect x="%g" y="%g" width="%g" height="26" fill="#f5f5f5" '
               'stroke="#999" stroke-width="0.6"/>'
               % (ml, mt - 44, leg_w))
    lab.append('<text x="%g" y="%g" font-size="13" fill="#333">%s</text>'
               % (ml + 12, mt - 27, esc(leg_txt)))
    lab.append('</g>')
    parts.extend(lab)
    parts.append('</svg>')
    return "\n".join(parts)


def _text_width(s, size):
    w = 0.0
    for ch in str(s):
        w += size * 0.6 if ord(ch) < 128 else size * 1.0
    return w


def _jitter(cx, i, j, slot):
    if slot <= 0:
        return cx
    x = math.sin((i + 1) * 12.9898 + (j + 1) * 78.233) * 43758.5453
    frac = x - math.floor(x)
    return cx + (frac - 0.5) * min(slot * 0.5, 30)


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        ns = {"s": "http://www.w3.org/2000/svg"}
        counts = {}
        for tag in ("rect", "circle", "line", "text"):
            counts[tag] = len(root.findall(".//s:%s" % tag, ns))
        groups = len(root.findall(".//s:g", ns))
        return {"ok": True, "elements": counts, "groups": groups,
                "width": root.get("width"), "height": root.get("height")}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# 6) 导出
# ---------------------------------------------------------------------------

def svg_size(path):
    try:
        root = ET.parse(path).getroot()
        w = root.get("width") or "0"
        h = root.get("height") or "0"
        return float(re.sub(r"[^0-9.]", "", w)), float(re.sub(r"[^0-9.]", "", h))
    except Exception:
        return 1000.0, 700.0


def png_size(path):
    try:
        with open(path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return None
            f.read(4)
            if f.read(4) != b"IHDR":
                return None
            w = struct.unpack(">I", f.read(4))[0]
            h = struct.unpack(">I", f.read(4))[0]
            return w, h
    except Exception:
        return None


def _run_convert(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0
    except Exception:
        return False


def rasterize_png(svg_path, png_path, scale=2.0):
    w, h = svg_size(svg_path)
    tw = int(round(w * scale))
    th = int(round(h * scale))
    # 1) cairosvg
    try:
        import cairosvg  # noqa
        cairosvg.svg2png(url=svg_path, write_to=png_path,
                         output_width=tw, output_height=th)
        if png_size(png_path):
            return True, "cairosvg", tw, th
    except Exception:
        pass
    # 2) rsvg-convert
    if _run_convert(["rsvg-convert", "-w", str(tw), "-h", str(th),
                     "-o", png_path, svg_path]):
        if png_size(png_path):
            return True, "rsvg-convert", tw, th
    # 3) inkscape
    if _run_convert(["inkscape", svg_path, "--export-type=png",
                     "--export-filename", png_path, "-w", str(tw), "-h", str(th)]):
        if png_size(png_path):
            return True, "inkscape", tw, th
    # 4) ImageMagick
    for mag in ("magick", "convert"):
        if _run_convert([mag, "-density", "192", "-background", "white",
                         svg_path, "-resize", "%dx%d" % (tw, th), png_path]):
            if png_size(png_path):
                return True, mag, tw, th
    return False, None, tw, th


def export_svg(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    records = []
    png_path = os.path.join(out_dir, "figure.png")
    ok, tool, tw, th = rasterize_png(svg_path, png_path)
    if ok:
        rec = {"path": "figure.png", "format": "png", "tool": tool,
               "width_px": tw, "height_px": th, "status": "ok", "note": ""}
    else:
        rec = {"path": "figure.png", "format": "png", "tool": None,
               "width_px": None, "height_px": None, "status": "failed",
               "note": "无可用栅格化工具（cairosvg/rsvg-convert/inkscape/"
                       "ImageMagick 均不可用）；仅交付可编辑 SVG 源文件"}
    records.append(rec)
    pdf_path = os.path.join(out_dir, "figure.pdf")
    pdf_ok = False
    try:
        import cairosvg
        cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
        pdf_ok = True
    except Exception:
        pass
    if not pdf_ok and _run_convert(["rsvg-convert", "-f", "pdf", "-o",
                                    pdf_path, svg_path]):
        pdf_ok = True
    if pdf_ok:
        records.append({"path": "figure.pdf", "format": "pdf", "tool": "vector",
                        "status": "ok", "note": ""})
    else:
        records.append({"path": "figure.pdf", "format": "pdf", "tool": None,
                        "status": "failed",
                        "note": "无可用 PDF 转换器；SVG 本身为矢量可编辑源文件"})
    return records


# ---------------------------------------------------------------------------
# 7) 结果骨架 / 校验 / 合并
# ---------------------------------------------------------------------------

STD_FIELDS = {
    "case_id": "unknown",
    "status": "partial",
    "primary_outputs": [],
    "editable_source_files": [],
    "export_files": [],
    "figure_spec": {},
    "statistics": [],
    "provenance": [],
    "evidence_map": [],
    "sources": [],
    "uncertainty": [],
    "pending_human": [],
    "errors": [],
    "degradations": [],
    "change_log": [],
    "runtime": {},
}


def make_skeleton(summary, t=None):
    t = t or now_iso()
    res = dict(STD_FIELDS)
    res["case_id"] = summary.get("case_id", "unknown")
    res["status"] = "partial"
    res["runtime"] = {"started_at": t, "case_keys": list(summary.get("contract_keys", [])),
                      "case_path": summary.get("case_path", ""),
                      "task_path": summary.get("task_path", "")}
    # 回填 output_contract 的字段（缺值给 null）
    for k in summary.get("contract_keys", []):
        if k not in res:
            res[k] = None
    res["change_log"] = [{"time": t, "action": "scaffold",
                          "detail": "写入 partial 骨架；回填 output_contract 字段"}]
    return res


def _record_change(res, action, detail):
    res.setdefault("change_log", []).append(
        {"time": now_iso(), "action": action, "detail": detail})


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = dict(STD_FIELDS)
    ev = []
    if evidence_path and os.path.isfile(evidence_path):
        ev = load_json(evidence_path) or []
    spec = {}
    if spec_path and os.path.isfile(spec_path):
        spec = load_json(spec_path) or {}
    if isinstance(ev, dict):
        ev = ev.get("evidence_map", [])
    res["evidence_map"] = ev
    res["figure_spec"] = spec
    groups = spec.get("groups", []) if isinstance(spec, dict) else []
    res["statistics"] = [{k: g.get(k) for k in
                          ("id", "label", "n", "mean", "sd", "sem", "ci95_lo", "ci95_hi")}
                         for g in groups]
    prov = []
    for g in groups:
        prov.append({"element": g.get("id", ""), "kind": "group",
                     "evidence_id": "ev_%s_values" % g.get("id", ""),
                     "source_ref": g.get("src", {}).get("file", ""),
                     "mapping": "group label=%s" % g.get("label", ""),
                     "version": "v1", "confirmed": True})
    res["provenance"] = prov
    _record_change(res, "merge", "合并 evidence_map/provenance，统计量 %d 组" % len(groups))
    # 状态判定
    if res.get("status") != "failed":
        svg = os.path.join(os.path.dirname(result_path), "figure.svg")
        if os.path.isfile(svg):
            ok_export = any(r.get("status") == "ok" for r in res.get("export_files", []))
            res["status"] = "complete" if ok_export else "partial"
        else:
            res["status"] = "partial"
    save_json(result_path, res)
    return res


def validate_result(result_path, output_dir):
    issues = []
    warnings = []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不可解析"], warnings
    if not res.get("case_id"):
        issues.append("case_id 缺失")
    if res.get("status") not in ("complete", "partial", "failed"):
        issues.append("status 取值非法: %s" % res.get("status"))
    for f in ("primary_outputs", "sources", "uncertainty", "change_log"):
        if f not in res:
            issues.append("缺少字段 %s" % f)
    ev = res.get("evidence_map", [])
    for e in ev:
        if not e.get("locator") or not e.get("quote"):
            issues.append("evidence %s 缺 locator 或 quote" % e.get("id", "?"))
            break
    # 产物检查
    for po in res.get("primary_outputs", []):
        p = os.path.join(output_dir, po.get("path", ""))
        if not os.path.isfile(p):
            issues.append("主产物缺失: %s" % po.get("path"))
            continue
        if po.get("path", "").endswith(".svg"):
            inv = svg_inventory(p)
            if not inv.get("ok"):
                issues.append("SVG 不可解析: %s" % inv.get("error"))
    for x in res.get("export_files", []):
        if x.get("status") == "ok":
            p = os.path.join(output_dir, x.get("path", ""))
            if not os.path.isfile(p):
                issues.append("导出产物缺失: %s" % x.get("path"))
            elif x.get("format") == "png":
                sz = png_size(p)
                if sz is None:
                    issues.append("PNG 无效: %s" % x.get("path"))
                elif x.get("width_px") and x.get("width_px") != sz[0]:
                    warnings.append("PNG 宽度记录与实际不符: %s" % x.get("path"))
    # 契约字段回填校验
    for k in res.get("runtime", {}).get("case_keys", []):
        if k not in res:
            issues.append("output_contract 字段未回填: %s" % k)
    return issues, warnings
