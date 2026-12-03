#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 科研绘图 Skill 的实现库（仅 Python 标准库）。

职责：
  1. 容错读取 /input 下的 case.json / task.md 与材料文件（数据表、JSON、文本）；
  2. 抽取分组样本与误差信息，计算 mean / SD / SEM / 95% CI（t 分布）；
  3. 生成确定性的分层可编辑 SVG（柱状图 + 误差线 + 散点 + n 标注）；
  4. 导出 PNG / PDF：优先外部渲染器，缺软件时用纯标准库光栅化降级；
  5. 校验 result.json 契约与产物完整性，合并证据与溯源信息。

本文件只被 scripts/main.py 导入，不直接执行。
"""
import csv
import datetime
import io
import json
import math
import os
import random
import re
import struct
import subprocess
import sys
import zlib
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))

MAX_FILE_BYTES = 2_000_000
CANONICAL_CONTRACT = [
    "case_id", "editable_source_files", "export_files", "provenance",
    "status", "sources", "uncertainty", "change_log",
]

# 95% 双侧 t 临界值表（df = n-1）；其余置信水平用正态近似并在 notes 标注。
T95 = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
    7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
    13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101,
    19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064,
    25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042,
    40: 2.021, 50: 2.009, 60: 2.000, 80: 1.990, 100: 1.984, 120: 1.980,
    200: 1.972, 500: 1.965, 1000: 1.962,
}
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7",
           "#56B4E9", "#F0E442", "#000000", "#661100", "#882255"]


# ------------------------------------------------------------------ 通用工具
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, OSError):
            continue
    return None


def read_json(path):
    txt = read_text(path)
    if txt is None:
        return None, "无法读取文件 %s" % path
    txt = txt.lstrip("\ufeff")
    try:
        return json.loads(txt), None
    except Exception as e:  # noqa: BLE001
        # 尝试去掉 BOM / 尾部逗号等常见脏数据后再失败
        try:
            cleaned = re.sub(r",\s*([\]}])", r"\1", txt)
            return json.loads(cleaned), None
        except Exception:
            return None, "JSON 解析失败: %s" % e


def save_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def load_json(path):
    obj, err = read_json(path)
    return obj


def fmt_num(x, sig=3):
    if x is None:
        return ""
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    if f != f:  # NaN
        return ""
    return ("%%.%dg" % sig) % f


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        s = x.strip().replace(",", "").replace("%", "").strip()
        if s == "":
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _first(d, keys, default=None):
    if not isinstance(d, dict):
        return default
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def t_critical(df, level=0.95):
    if level == 0.95 and df is not None and df > 0:
        if df in T95:
            return T95[df]
        keys = sorted(T95)
        if df > keys[-1]:
            return T95[keys[-1]]
        return T95[min(keys, key=lambda k: abs(k - df))]
    z = {0.90: 1.645, 0.95: 1.960, 0.99: 2.576}.get(round(level, 2), 1.960)
    return z


# ------------------------------------------------------------------ 输入发现
def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    warnings = []
    materials = []
    if not os.path.isfile(case_path):
        warnings.append("缺少 /input/case.json")
        case_path = None
    if not os.path.isfile(task_path):
        warnings.append("缺少 /input/task.md")
        task_path = None
    if os.path.isdir(input_dir):
        for root, dirs, files in os.walk(input_dir):
            dirs[:] = [d for d in dirs if d not in ("output", "work")]
            for fn in sorted(files):
                if fn in ("case.json", "task.md") and os.path.abspath(root) == os.path.abspath(input_dir):
                    continue
                p = os.path.join(root, fn)
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                if size > MAX_FILE_BYTES:
                    warnings.append("跳过超大文件 %s（>2MB）" % fn)
                    continue
                if fn.lower().endswith((".csv", ".tsv", ".txt", ".md", ".json",
                                        ".xlsx", ".xls", ".pdf", ".png", ".jpg", ".jpeg")):
                    materials.append(p)
    return case_path, task_path, materials, warnings


def load_case(case_path, task_path):
    summary = {
        "case_id": "unknown", "case_keys": [], "output_contract": {},
        "task": "", "task_text": "", "inline_data": None, "case_errors": [],
    }
    if case_path:
        data, err = read_json(case_path)
        if data is None:
            summary["case_errors"].append(err)
        elif isinstance(data, dict):
            summary["case_id"] = str(_first(data, ("case_id", "id", "challenge_id")) or "unknown")
            summary["case_keys"] = sorted(str(k) for k in data.keys())
            summary["output_contract"] = data.get("output_contract") or {}
            summary["task"] = str(_first(data, ("task", "instruction", "prompt", "description")) or "")
            summary["inline_data"] = _first(data, ("data", "samples", "series", "groups", "values"))
            files = _first(data, ("materials", "files", "inputs"))
            if isinstance(files, list):
                summary["materials"] = [str(f) for f in files]
            elif isinstance(files, str):
                summary["materials"] = [files]
            else:
                summary["materials"] = []
        else:
            summary["case_errors"].append("case.json 顶层不是对象")
    if task_path:
        t = read_text(task_path)
        if t:
            summary["task_text"] = t
    return summary


# ------------------------------------------------------------------ 结果骨架
def make_skeleton(summary, now):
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
        "change_log": [{"time": now, "action": "scaffold", "detail": "落盘初始 partial 骨架"}],
        "runtime": {"started_at": now, "case_keys": summary.get("case_keys", [])},
    }
    # 回填契约中出现的其它键（不改名、不删键）
    for k in contract.keys():
        if k not in res:
            res[k] = None
    return res


# ------------------------------------------------------------------ 数据抽取
def _col_numeric(col):
    nonempty = [v for v in col if isinstance(v, str) and v.strip() != ""] + \
               [v for v in col if not isinstance(v, str)]
    if not nonempty:
        return False
    n = sum(1 for v in nonempty if _num(v) is not None)
    return n / len(nonempty) >= 0.8


def compute_stats(values):
    vals = [float(v) for v in values if _num(v) is not None]
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "sem": None, "ci95": None}
    mean = sum(vals) / n
    if n > 1:
        var = sum((v - mean) ** 2 for v in vals) / (n - 1)
        sd = math.sqrt(var)
        sem = sd / math.sqrt(n)
        ci95 = sem * t_critical(n - 1, 0.95)
    else:
        sd = 0.0
        sem = None
        ci95 = None
    return {"n": n, "mean": mean, "sd": sd, "sem": sem, "ci95": ci95}


def dict_to_series(d, idx):
    lab = _first(d, ("label", "name", "group", "condition", "treatment", "sample", "category"),
                 "g%d" % (idx + 1))
    lab = str(lab)
    vals = _first(d, ("values", "data", "samples", "replicates", "reps", "observations"))
    if vals is None:
        vals = [d[k] for k in sorted(d) if re.match(r"(rep|value|obs|sample|replicate)\d*$", k, re.I)]
        vals = vals or None
    entry = {"label": lab}
    if vals is not None:
        if isinstance(vals, (list, tuple)):
            entry["values"] = [_num(v) for v in vals]
        else:
            entry["values"] = [_num(vals)]
    mean = _first(d, ("mean", "average", "avg", "value"))
    if mean is not None:
        entry["mean"] = _num(mean)
    for key, keys in (("n", ("n", "count", "sample_size", "sample_count")),
                      ("sd", ("sd", "std", "stddev", "standard_deviation")),
                      ("sem", ("sem", "se", "standard_error")),
                      ("ci", ("ci", "ci95", "confidence_interval"))):
        v = _first(d, keys)
        if v is not None:
            entry[key] = _num(v)
    return entry


def parse_json_object(obj, source_ref):
    series = []
    note = "JSON 结构化数据"
    if isinstance(obj, dict):
        # label -> 值列表 的隐式映射
        if (any(isinstance(v, list) for v in obj.values())
                and not any(k in obj for k in ("labels", "series", "groups", "values", "means", "data"))):
            for k, v in obj.items():
                if isinstance(v, list):
                    series.append({"label": str(k), "values": [_num(x) for x in v]})
                elif isinstance(v, dict):
                    series.append(dict_to_series(v, len(series)))
            if series:
                return series, "label->values 映射"
        labels = _first(obj, ("labels", "groups", "names", "group_labels"))
        if isinstance(labels, list):
            vals = _first(obj, ("values", "data", "samples"))
            means = _first(obj, ("means", "mean"))
            sds = _first(obj, ("sds", "sd"))
            sems = _first(obj, ("sems", "sem"))
            cis = _first(obj, ("cis", "ci"))
            ns = _first(obj, ("ns", "n", "sample_sizes"))
            for i, lab in enumerate(labels):
                e = {"label": str(lab)}
                if isinstance(vals, list) and i < len(vals):
                    v = vals[i]
                    e["values"] = [_num(x) for x in v] if isinstance(v, list) else [_num(v)]
                for key, arr in (("mean", means), ("sd", sds), ("sem", sems), ("ci", cis), ("n", ns)):
                    if isinstance(arr, list) and i < len(arr) and _num(arr[i]) is not None:
                        e[key] = _num(arr[i])
                series.append(e)
            return series, "labels/values 结构"
        if isinstance(obj.get("series"), list):
            for d in obj["series"]:
                if isinstance(d, dict):
                    series.append(dict_to_series(d, len(series)))
            return series, "series 列表"
    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                series.append(dict_to_series(item, len(series)))
            elif isinstance(item, list):
                series.append({"label": "g%d" % (len(series) + 1), "values": [_num(x) for x in item]})
            elif _num(item) is not None:
                series.append({"label": "sample", "values": [float(_num(item))]})
        return series, "列表"
    return series, note


def parse_delimited(text):
    sample = text[:8000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except Exception:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    return [r for r in rows if any((c or "").strip() for c in r)]


def rows_to_series(rows, source_ref):
    if len(rows) < 2:
        return None, "数据行不足（需要表头 + 至少一行）"
    header = [(h or "").strip() for h in rows[0]]
    data = rows[1:]
    ncol = len(header)
    cols = []
    for j in range(ncol):
        cols.append([r[j] if j < len(r) else "" for r in data])
    numeric = [_col_numeric(c) for c in cols]
    label_idx = next((j for j in range(ncol) if not numeric[j]), 0)
    num_idx = [j for j in range(ncol) if numeric[j] and j != label_idx]
    hl = [h.lower() for h in header]

    def has(*keys):
        return any(any(k in h for k in keys) for h in hl)

    mean_idx = next((j for j, h in enumerate(hl) if any(k in h for k in ("mean", "average", "avg", "均值", "平均"))), None)
    n_idx = next((j for j, h in enumerate(hl) if any(k in h for k in ("n", "count", "sample", "样本", "计数", "例数"))), None)
    sd_idx = next((j for j, h in enumerate(hl) if any(k in h for k in ("sd", "std", "标准差"))), None)
    sem_idx = next((j for j, h in enumerate(hl) if any(k in h for k in ("sem", "se", "标准误"))), None)
    ci_idx = next((j for j, h in enumerate(hl) if any(k in h for k in ("ci", "置信"))), None)

    series = []
    if mean_idx is not None and (sd_idx is not None or sem_idx is not None or ci_idx is not None):
        for r in data:
            lab = (r[label_idx] if label_idx < len(r) else "").strip() or "?"
            e = {"label": lab}
            if mean_idx is not None and mean_idx < len(r):
                e["mean"] = _num(r[mean_idx])
            if n_idx is not None and n_idx < len(r):
                e["n"] = _num(r[n_idx])
            if sd_idx is not None and sd_idx < len(r):
                e["sd"] = _num(r[sd_idx])
            if sem_idx is not None and sem_idx < len(r):
                e["sem"] = _num(r[sem_idx])
            if ci_idx is not None and ci_idx < len(r):
                e["ci"] = _num(r[ci_idx])
            series.append(e)
        note = "汇总统计表（mean ± SD/SEM/CI）"
    elif len(num_idx) == 1:
        groups = {}
        for r in data:
            lab = (r[label_idx] if label_idx < len(r) else "").strip() or "?"
            v = _num(r[num_idx[0]]) if num_idx[0] < len(r) else None
            groups.setdefault(lab, []).append(v)
        for lab, vals in groups.items():
            series.append({"label": lab, "values": [v for v in vals if v is not None]})
        note = "长表（分组 + 单列观测值）"
    elif num_idx:
        for r in data:
            lab = (r[label_idx] if label_idx < len(r) else "").strip() or "?"
            vals = [_num(r[j]) for j in num_idx]
            series.append({"label": lab, "values": [v for v in vals if v is not None]})
        note = "宽表（分组 + 多列重复观测）"
    else:
        return None, "未识别到可用的数值列"
    return series, note


def finalize_series(series, error_type):
    et = (error_type or "sd").lower()
    if et not in ("sd", "sem", "ci", "none"):
        et = "sd"
    for s in series:
        vals = [v for v in (s.get("values") or []) if v is not None]
        if s.get("mean") is None:
            if vals:
                st = compute_stats(vals)
                s.update(st)
            else:
                s["mean"] = None
        else:
            if vals:
                if s.get("n") is None:
                    s["n"] = len(vals)
                if s.get("sd") is None and len(vals) > 1:
                    s["sd"] = math.sqrt(sum((v - s["mean"]) ** 2 for v in vals) / (len(vals) - 1))
            if s.get("sd") is not None and s.get("sem") is None and s.get("n"):
                s["sem"] = s["sd"] / math.sqrt(s["n"])
            if s.get("sem") is not None and s.get("ci95") is None and s.get("n") and s["n"] > 1:
                s["ci95"] = s["sem"] * t_critical(int(round(s["n"])) - 1)
        if s.get("n") is not None:
            try:
                s["n"] = int(round(float(s["n"])))
            except (TypeError, ValueError):
                s["n"] = None
        if et == "sem":
            s["err"] = s.get("sem")
        elif et == "ci":
            s["err"] = s.get("ci95")
        elif et == "sd":
            s["err"] = s.get("sd")
        else:
            s["err"] = None
        if s.get("err") is None:
            s["err"] = s.get("sd") if s.get("sd") is not None else (s.get("sem") or s.get("ci95"))
    return series, et


def extract_plot_hints(summary):
    hints = {"title": "", "x_label": "", "y_label": "", "error_bars": "sd"}
    src = (summary.get("task") or "") + "\n" + (summary.get("task_text") or "")
    m = re.search(r"误差(?:线|棒)[^\n]{0,30}(SD|SEM|SE|CI|标准差|标准误|置信区间)", src, re.I)
    if m:
        t = m.group(1).upper()
        hints["error_bars"] = {"SD": "sd", "SEM": "sem", "SE": "sem", "CI": "ci",
                               "标准差": "sd", "标准误": "sem", "置信区间": "ci"}.get(t, "sd")
    stop = r"(?=\s*(?:纵轴|y[_ ]?label|横轴|x[_ ]?label|误差|error|标题|title|$))"
    for key, pat in (("title", r"(?:标题|title)\s*[:=]\s*([^\n]+?)" + stop),
                     ("x_label", r"(?:横轴|x[_ ]?label)\s*[:=]\s*([^\n]+?)" + stop),
                     ("y_label", r"(?:纵轴|y[_ ]?label)\s*[:=]\s*([^\n]+?)" + stop)):
        m = re.search(pat, src, re.I)
        if m:
            hints[key] = m.group(1).strip()
    return hints


# ------------------------------------------------------------------ 布局计算
def leaf_bar(entry, gi, bi):
    label = str(entry.get("label") or entry.get("group") or "g%d" % (gi + 1))
    return {
        "label": label,
        "mean": entry.get("mean"),
        "err": entry.get("err"),
        "sd": entry.get("sd"),
        "sem": entry.get("sem"),
        "ci95": entry.get("ci95"),
        "n": entry.get("n"),
        "values": [v for v in (entry.get("values") or []) if v is not None],
        "color": entry.get("color"),
        "evidence_id": entry.get("evidence_id"),
        "source_ref": entry.get("source_ref"),
    }


def normalize_groups(series):
    groups = []
    for gi, s in enumerate(series or []):
        subs = s.get("subgroups") if isinstance(s, dict) else None
        if isinstance(subs, list) and subs:
            bars = [leaf_bar(sub, gi, bi) for bi, sub in enumerate(subs)]
            groups.append({"label": str(s.get("label") or s.get("group") or "g%d" % (gi + 1)), "bars": bars})
        elif isinstance(s, dict):
            groups.append({"label": "", "bars": [leaf_bar(s, gi, 0)]})
    return groups


def compute_layout(spec):
    series = spec.get("series") or []
    groups = normalize_groups(series)
    n_groups = len(groups)
    n_sub_max = max((len(g["bars"]) for g in groups), default=1)
    show_points = bool(spec.get("show_points", True))
    show_n = bool(spec.get("show_n", True))
    title = spec.get("title") or ""
    x_label = spec.get("x_label") or ""
    y_label = spec.get("y_label") or ""

    if n_sub_max > 1:
        W = max(680, 90 + n_groups * 130)
    else:
        W = max(520, 90 + n_groups * 96)
    W = int(min(W, 1600))
    H = int(spec.get("height") or 620)
    left, right = 86, 26
    top = 74 if title else 40
    bottom = 58 + (20 if show_n else 0) + (30 if x_label else 0)
    x0, y0 = left, H - bottom
    plot_w, plot_h = W - left - right, H - top - bottom

    vals = []
    for g in groups:
        for b in g["bars"]:
            if b.get("mean") is not None:
                m = b["mean"]
                e = b.get("err") or 0
                vals.append(m)
                vals.append(m + e)
                vals.append(m - e)
                if show_points:
                    vals.extend(b["values"])
    if not vals:
        vals = [0.0, 1.0]
    ymax = max(vals)
    ymin = min(vals)
    ymin = min(ymin, 0.0)
    if ymax - ymin < 1e-9:
        ymax = ymin + 1.0
    pad = (ymax - ymin) * 0.08 or (abs(ymax) * 0.08 or 1.0)
    ymax += pad

    def ypx(v):
        return y0 - (v - ymin) / (ymax - ymin) * plot_h

    slot = plot_w / max(1, n_groups)
    rng = random.Random(42)
    for gi, g in enumerate(groups):
        cx = x0 + slot * (gi + 0.5)
        nb = len(g["bars"])
        inner = min(slot * 0.72, 96)
        bar_w = inner / max(1, nb)
        for bi, b in enumerate(g["bars"]):
            bx = cx - inner / 2 + bar_w * bi
            b["x"] = bx
            b["w"] = bar_w * 0.86
            b["center_x"] = cx
            b["y_top"] = ypx(b["mean"]) if b.get("mean") is not None else ypx(0)
            b["y_base"] = ypx(0.0) if ymin <= 0 <= ymax else ypx(ymin)
            if b.get("err") is not None and b.get("mean") is not None:
                b["y_err_hi"] = ypx(b["mean"] + b["err"])
                b["y_err_lo"] = ypx(b["mean"] - b["err"])
            else:
                b["y_err_hi"] = b["y_err_lo"] = None
            pts = []
            n = len(b["values"])
            if show_points and n:
                for vi, v in enumerate(b["values"]):
                    if v is None:
                        continue
                    jx = rng.uniform(-0.5, 0.5) * b["w"] * 0.62
                    pts.append((b["center_x"] + jx, ypx(v)))
            b["points"] = pts

    ticks = nice_ticks(ymin, ymax)
    return {
        "W": W, "H": H, "x0": x0, "y0": y0, "plot_w": plot_w, "plot_h": plot_h,
        "ymin": ymin, "ymax": ymax, "groups": groups, "ticks": ticks,
        "title": title, "x_label": x_label, "y_label": y_label,
        "show_points": show_points, "show_n": show_n, "error_bars": spec.get("error_bars", "sd"),
        "has_data": bool(vals) and any(b.get("mean") is not None for g in groups for b in g["bars"]),
    }


def nice_ticks(vmin, vmax, n=6):
    span = vmax - vmin
    if span <= 0:
        return [0.0]
    step = span / n
    mag = 10 ** math.floor(math.log10(step))
    for m in (1, 2, 2.5, 5, 10):
        if step <= m * mag:
            step = m * mag
            break
    lo = math.floor(vmin / step) * step
    ticks = []
    v = lo
    while v <= vmax + step * 0.5:
        if v >= vmin - step * 0.5:
            ticks.append(v)
        v += step
    return ticks


# ------------------------------------------------------------------ SVG 渲染
def svg_esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def render_svg(spec, out_path):
    L = compute_layout(spec)
    W, H = L["W"], L["H"]
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>\n')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="DejaVu Sans, Arial, sans-serif">\n' % (W, H, W, H))
    parts.append('<!-- 本图为可编辑 SVG：文字为真实文本层，图元带 data-evidence-id 溯源 -->\n')
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>\n' % (W, H))

    # 标题
    if L["title"]:
        parts.append('<text x="%d" y="34" font-size="20" font-weight="bold" text-anchor="middle" fill="#111111">%s</text>\n'
                     % (W // 2, svg_esc(L["title"])))

    # 坐标轴
    x0, y0, pw, ph = L["x0"], L["y0"], L["plot_w"], L["plot_h"]
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#222222" stroke-width="1.2"/>\n'
                 % (x0, y0, x0 + pw, y0))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#222222" stroke-width="1.2"/>\n'
                 % (x0, y0, x0, y0 - ph))
    # 网格与 y 刻度
    for t in L["ticks"]:
        yy = L["y0"] - (t - L["ymin"]) / (L["ymax"] - L["ymin"]) * ph
        parts.append('<line x1="%d" y1="%.2f" x2="%d" y2="%.2f" stroke="#dddddd" stroke-width="0.8"/>\n'
                     % (x0, yy, x0 + pw, yy))
        parts.append('<line x1="%d" y1="%.2f" x2="%d" y2="%.2f" stroke="#222222" stroke-width="1"/>\n'
                     % (x0 - 4, yy, x0, yy))
        parts.append('<text x="%d" y="%.2f" font-size="13" text-anchor="end" fill="#222222">%s</text>\n'
                     % (x0 - 8, yy + 4, svg_esc(fmt_num(t))))

    # 柱 + 误差线 + 散点
    for gi, g in enumerate(L["groups"]):
        for bi, b in enumerate(g["bars"]):
            color = b["color"] or PALETTE[bi % len(PALETTE)]
            if len(g["bars"]) > 1 and b["color"] is None:
                color = PALETTE[bi % len(PALETTE)]
            attrs = ''
            if b.get("evidence_id"):
                attrs += ' data-evidence-id="%s"' % svg_esc(b["evidence_id"])
            if b.get("source_ref"):
                attrs += ' data-source-ref="%s"' % svg_esc(b["source_ref"])
            x, w = b["x"], b["w"]
            yt, yb = b["y_top"], b["y_base"]
            top = min(yt, yb)
            hh = abs(yt - yb)
            parts.append('<g%s>\n' % attrs)
            parts.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s" '
                         'fill-opacity="0.85" stroke="%s" stroke-width="1.2"/>\n'
                         % (x, top, w, hh, color, color))
            if b.get("y_err_hi") is not None:
                parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#111111" stroke-width="1.6"/>\n'
                             % (b["center_x"], b["y_err_hi"], b["center_x"], b["y_err_lo"]))
                cap = w * 0.3
                parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#111111" stroke-width="1.6"/>\n'
                             % (b["center_x"] - cap, b["y_err_hi"], b["center_x"] + cap, b["y_err_hi"]))
                parts.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#111111" stroke-width="1.6"/>\n'
                             % (b["center_x"] - cap, b["y_err_lo"], b["center_x"] + cap, b["y_err_lo"]))
            for px, py in b["points"]:
                parts.append('<circle cx="%.2f" cy="%.2f" r="3.2" fill="#111111" fill-opacity="0.8"/>\n'
                             % (px, py))
            parts.append('</g>\n')

    # x 轴分组标签
    for gi, g in enumerate(L["groups"]):
        cx = g["bars"][0]["center_x"]
        label = g["label"] or g["bars"][0]["label"]
        parts.append('<text x="%.2f" y="%d" font-size="14" text-anchor="middle" fill="#111111">%s</text>\n'
                     % (cx, y0 + 22, svg_esc(label)))

    # n 标注
    if L["show_n"]:
        for gi, g in enumerate(L["groups"]):
            for bi, b in enumerate(g["bars"]):
                if b.get("n") is None:
                    continue
                cx = b["center_x"] if len(g["bars"]) == 1 else b["x"] + b["w"] / 2
                ty = (b["y_err_hi"] if b.get("y_err_hi") is not None else b["y_top"]) - 8
                label = "n = %d" % b["n"]
                parts.append('<text x="%.2f" y="%.2f" font-size="12" text-anchor="middle" fill="#333333">%s</text>\n'
                             % (cx, ty, label))

    # 轴标题
    if L["y_label"]:
        parts.append('<text transform="translate(24,%d) rotate(-90)" font-size="15" '
                     'text-anchor="middle" fill="#111111">%s</text>\n'
                     % ((y0 - ph / 2), svg_esc(L["y_label"])))
    if L["x_label"]:
        parts.append('<text x="%d" y="%d" font-size="15" text-anchor="middle" fill="#111111">%s</text>\n'
                     % (x0 + pw / 2, H - 12, svg_esc(L["x_label"])))

    # 图例（多序列时）
    legend_labels = []
    for g in L["groups"]:
        for bi, b in enumerate(g["bars"]):
            if len(g["bars"]) > 1:
                key = b["label"]
                if key not in legend_labels:
                    legend_labels.append(key)
    if len(legend_labels) > 1:
        lx = x0 + pw - 10
        ly = L["y0"] - ph + 14
        for i, lab in enumerate(legend_labels):
            color = PALETTE[i % len(PALETTE)]
            parts.append('<rect x="%d" y="%d" width="14" height="14" fill="%s"/>\n' % (lx - 120, ly + i * 22 - 12, color))
            parts.append('<text x="%d" y="%d" font-size="12" fill="#111111">%s</text>\n'
                         % (lx - 100, ly + i * 22, svg_esc(lab)))
    # 误差线说明（置于绘图区左上，避免与右上图例冲突）
    et = L.get("error_bars", "sd")
    et_text = {"sd": "误差线表示 SD", "sem": "误差线表示 SEM", "ci": "误差线表示 95% CI",
               "none": "未绘制误差线"}.get(et, "误差线表示 %s" % et)
    parts.append('<text x="%d" y="%d" font-size="11" text-anchor="start" fill="#666666">%s</text>\n'
                 % (x0 + 4, y0 - ph + 16, svg_esc(et_text)))

    if not L["has_data"]:
        parts.append('<text x="%d" y="%d" font-size="18" text-anchor="middle" fill="#c00000">'
                     '未提取到可绘图数据，请检查输入材料</text>\n'
                     % (W // 2, H // 2))
    parts.append('</svg>\n')
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return out_path


def svg_inventory(svg_path):
    try:
        ET.parse(svg_path)
        txt = read_text(svg_path) or ""
    except Exception:
        return {"parseable": False, "texts": 0, "rects": 0, "lines": 0, "circles": 0}
    return {
        "parseable": True,
        "texts": txt.count("<text"),
        "rects": txt.count("<rect"),
        "lines": txt.count("<line"),
        "circles": txt.count("<circle"),
    }


# ------------------------------------------------------------------ 纯标准库光栅化（PNG/PDF 降级）
FONT5X7 = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11111", "00010", "00100", "00010", "00001", "10001", "01110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11100", "10010", "10001", "10001", "10001", "10010", "11100"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "J": ["00111", "00010", "00010", "00010", "00010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "10001", "11001", "10101", "10011", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "a": ["00000", "00000", "01110", "00001", "01111", "10001", "01111"],
    "b": ["10000", "10000", "10110", "11001", "10001", "10001", "11110"],
    "c": ["00000", "00000", "01110", "10000", "10000", "10001", "01110"],
    "d": ["00001", "00001", "01101", "10011", "10001", "10001", "01111"],
    "e": ["00000", "00000", "01110", "10001", "11111", "10000", "01110"],
    "f": ["00110", "01001", "01000", "11100", "01000", "01000", "01000"],
    "g": ["00000", "01111", "10001", "10001", "01111", "00001", "01110"],
    "h": ["10000", "10000", "10110", "11001", "10001", "10001", "10001"],
    "i": ["00100", "00000", "01100", "00100", "00100", "00100", "01110"],
    "j": ["00010", "00000", "00110", "00010", "00010", "10010", "01100"],
    "k": ["10000", "10000", "10010", "10100", "11000", "10100", "10010"],
    "l": ["01100", "00100", "00100", "00100", "00100", "00100", "01110"],
    "m": ["00000", "00000", "11010", "10101", "10101", "10101", "10101"],
    "n": ["00000", "00000", "10110", "11001", "10001", "10001", "10001"],
    "o": ["00000", "00000", "01110", "10001", "10001", "10001", "01110"],
    "p": ["00000", "00000", "11110", "10001", "11110", "10000", "10000"],
    "q": ["00000", "00000", "01101", "10011", "01111", "00001", "00001"],
    "r": ["00000", "00000", "10110", "11001", "10000", "10000", "10000"],
    "s": ["00000", "00000", "01111", "10000", "01110", "00001", "11110"],
    "t": ["01000", "01000", "11100", "01000", "01000", "01001", "00110"],
    "u": ["00000", "00000", "10001", "10001", "10001", "10011", "01101"],
    "v": ["00000", "00000", "10001", "10001", "10001", "01010", "00100"],
    "w": ["00000", "00000", "10001", "10101", "10101", "10101", "01010"],
    "x": ["00000", "00000", "10001", "01010", "00100", "01010", "10001"],
    "y": ["00000", "00000", "10001", "10001", "01111", "00001", "01110"],
    "z": ["00000", "00000", "11111", "00010", "00100", "01000", "11111"],
    " ": ["00000"] * 7,
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    ",": ["00000", "00000", "00000", "00000", "00000", "01100", "00100"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    "_": ["00000", "00000", "00000", "00000", "00000", "00000", "11111"],
    "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
    "(": ["00010", "00100", "01000", "01000", "01000", "00100", "00010"],
    ")": ["01000", "00100", "00010", "00010", "00010", "00100", "01000"],
    "%": ["11001", "11010", "00010", "00100", "01000", "01011", "10011"],
    "+": ["00000", "00100", "00100", "11111", "00100", "00100", "00000"],
    "=": ["00000", "00000", "11111", "00000", "11111", "00000", "00000"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    ";": ["00000", "01100", "01100", "00000", "01100", "00100", "01000"],
    "'": ["00100", "00100", "01000", "00000", "00000", "00000", "00000"],
    "\"": ["01010", "01010", "00000", "00000", "00000", "00000", "00000"],
    "!": ["00100", "00100", "00100", "00100", "00100", "00000", "00100"],
    "?": ["01110", "10001", "00001", "00010", "00100", "00000", "00100"],
    "*": ["00000", "00000", "10101", "01110", "01110", "10101", "00000"],
    "#": ["01010", "11111", "01010", "01010", "11111", "01010", "00000"],
    "$": ["00100", "01111", "10100", "01110", "00101", "11110", "00100"],
    "&": ["01100", "10010", "10100", "01000", "10101", "10010", "01101"],
    "@": ["01110", "10001", "10111", "10101", "10111", "10000", "01110"],
    "[": ["01110", "01000", "01000", "01000", "01000", "01000", "01110"],
    "]": ["01110", "00010", "00010", "00010", "00010", "00010", "01110"],
    "<": ["00010", "00100", "01000", "10000", "01000", "00100", "00010"],
    ">": ["01000", "00100", "00010", "00001", "00010", "00100", "01000"],
    "|": ["00100", "00100", "00100", "00100", "00100", "00100", "00100"],
    "\\": ["10000", "01000", "01000", "00100", "00010", "00010", "00001"],
    "^": ["00100", "01010", "10001", "00000", "00000", "00000", "00000"],
    "~": ["00000", "00000", "01010", "10101", "00000", "00000", "00000"],
    "`": ["01000", "00100", "00000", "00000", "00000", "00000", "00000"],
}
TRANS = {"μ": "u", "µ": "u", "±": "+/-", "×": "x", "Δ": "D", "α": "a",
         "β": "b", "γ": "g", "δ": "d", "ε": "e", "λ": "l", "σ": "s",
         "χ": "x", "η": "n", "ω": "w", "τ": "t", "θ": "theta", "π": "pi"}


def hex_rgb(h):
    h = (h or "#000000").lstrip("#")
    if len(h) != 6:
        return (0, 0, 0)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (0, 0, 0)


class Canvas:
    def __init__(self, w, h):
        self.w = int(w)
        self.h = int(h)
        self.buf = bytearray(self.w * self.h * 3)

    def set(self, x, y, rgb):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i] = rgb[0]
            self.buf[i + 1] = rgb[1]
            self.buf[i + 2] = rgb[2]

    def rect(self, x0, y0, x1, y1, rgb):
        for y in range(int(min(y0, y1)), int(max(y0, y1)) + 1):
            for x in range(int(min(x0, x1)), int(max(x0, x1)) + 1):
                self.set(x, y, rgb)

    def line(self, x0, y0, x1, y1, rgb, width=1):
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            for w in range(width):
                self.set(x0, y0 - w, rgb)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx, cy, r, rgb):
        r = int(r)
        for y in range(int(cy) - r, int(cy) + r + 1):
            for x in range(int(cx) - r, int(cx) + r + 1):
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    self.set(x, y, rgb)

    def _char(self, x, y, glyph, scale, rgb):
        for row in range(7):
            bits = int(glyph[row], 2)
            for col in range(5):
                if bits & (1 << (4 - col)):
                    self.rect(x + col * scale, y + row * scale,
                              x + col * scale + scale - 1, y + row * scale + scale - 1, rgb)

    def text(self, x, y, s, scale, rgb):
        cx = x
        for ch in str(s):
            g = FONT5X7.get(ch)
            if g is None:
                tr = TRANS.get(ch)
                if tr:
                    for c in tr:
                        if c in FONT5X7:
                            self._char(cx, y, FONT5X7[c], scale, rgb)
                            cx += 6 * scale
                else:
                    cx += 4 * scale
                continue
            self._char(cx, y, g, scale, rgb)
            cx += 6 * scale
        return cx


def rasterize(L, scale=2):
    W, H = L["W"] * scale, L["H"] * scale
    c = Canvas(W, H)
    c.rect(0, 0, W - 1, H - 1, (255, 255, 255))
    x0, y0 = L["x0"] * scale, L["y0"] * scale
    pw, ph = L["plot_w"] * scale, L["plot_h"] * scale
    black = (17, 17, 17)
    gray = (221, 221, 221)

    def ypx(v):
        return y0 - (v - L["ymin"]) / (L["ymax"] - L["ymin"]) * ph

    # 网格与刻度
    for t in L["ticks"]:
        yy = ypx(t)
        c.line(x0, yy, x0 + pw, yy, gray, 1)
        c.line(x0 - 4 * scale, yy, x0, yy, black, 2)
        c.text(x0 - 8 * scale - len(fmt_num(t)) * 6 * scale, yy - 3 * scale, fmt_num(t), scale, black)
    c.line(x0, y0, x0 + pw, y0, black, 2)
    c.line(x0, y0, x0, y0 - ph, black, 2)

    # 柱 / 误差线 / 散点
    for g in L["groups"]:
        for bi, b in enumerate(g["bars"]):
            color = hex_rgb(b["color"] or PALETTE[bi % len(PALETTE)])
            x, w = b["x"] * scale, b["w"] * scale
            yt, yb = b["y_top"] * scale, b["y_base"] * scale
            c.rect(x, min(yt, yb), x + w, max(yt, yb), color)
            if b.get("y_err_hi") is not None:
                cx = b["center_x"] * scale
                c.line(cx, b["y_err_hi"] * scale, cx, b["y_err_lo"] * scale, black, 2)
                cap = w * 0.3
                c.line(cx - cap, b["y_err_hi"] * scale, cx + cap, b["y_err_hi"] * scale, black, 2)
                c.line(cx - cap, b["y_err_lo"] * scale, cx + cap, b["y_err_lo"] * scale, black, 2)
            for px, py in b["points"]:
                c.circle(px * scale, py * scale, 3 * scale, black)

    # x 标签
    for g in L["groups"]:
        cx = g["bars"][0]["center_x"] * scale
        label = g["label"] or g["bars"][0]["label"]
        tw = len(label) * 6 * scale
        c.text(cx - tw / 2, y0 + 6 * scale, label, scale, black)

    # n 标注
    if L["show_n"]:
        for g in L["groups"]:
            for b in g["bars"]:
                if b.get("n") is None:
                    continue
                cx = (b["center_x"] if len(g["bars"]) == 1 else b["x"] + b["w"] / 2) * scale
                ty = ((b["y_err_hi"] if b.get("y_err_hi") is not None else b["y_top"]) - 8) * scale
                label = "n = %d" % b["n"]
                c.text(cx - len(label) * 3 * scale, ty - 2 * scale, label, scale, (51, 51, 51))

    # 轴标题 / 标题
    if L["title"]:
        tw = len(L["title"]) * 6 * scale
        c.text(W / 2 - tw / 2, 12 * scale, L["title"], scale, black)
    if L["y_label"]:
        # 竖向绘制（逐字符换行）
        yy = y0 - ph / 2 - len(L["y_label"]) * 3 * scale
        for i, ch in enumerate(L["y_label"]):
            c.text(12 * scale, yy + i * 8 * scale, ch, scale, black)
    if L["x_label"]:
        tw = len(L["x_label"]) * 6 * scale
        c.text(x0 + pw / 2 - tw / 2, H - 16 * scale, L["x_label"], scale, black)
    et = L.get("error_bars", "sd")
    et_text = {"sd": "error bars = SD", "sem": "error bars = SEM",
               "ci": "error bars = 95% CI", "none": "no error bars"}.get(et, "error bars = " + et)
    c.text(x0 + 4 * scale, y0 - ph + 8 * scale, et_text, scale, (102, 102, 102))
    return c, W, H


def png_raw(c):
    raw = bytearray()
    for y in range(c.h):
        raw.append(0)  # filter: None
        start = y * c.w * 3
        raw.extend(c.buf[start:start + c.w * 3])
    return bytes(raw)


def write_png(path, c):
    w, h = c.w, c.h

    def chunk(typ, data):
        return struct.pack(">I", len(data)) + typ + data + \
            struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    idat = zlib.compress(png_raw(c), 6)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", ihdr))
        f.write(chunk(b"IDAT", idat))
        f.write(chunk(b"IEND", b""))
    return w, h


def write_pdf_from_raster(path, c):
    w, h = c.w, c.h
    raw = png_raw(c)
    img = zlib.compress(raw, 6)
    # 96 dpi -> 72 dpi 换算（1 px = 0.75 pt）
    w_pt = w * 0.75
    h_pt = h * 0.75
    content = ("q\n%f 0 0 %f 0 0 cm\n/Im0 Do\nQ\n" % (w_pt, h_pt)).encode("latin-1")
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %f %f] /Resources "
            "<< /XObject << /Im0 4 0 R >> /ProcSet [/PDF /ImageC] >> /Contents 5 0 R >>"
            % (w_pt, h_pt)).encode("latin-1"),
        4: ("<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
            "/BitsPerComponent 8 /Filter /FlateDecode "
            "/DecodeParms << /Predictor 15 /Colors 3 /BitsPerComponent 8 /Columns %d >> "
            "/Length %d >>\nstream\n" % (w, h, w, len(img))).encode("latin-1") +
            img + b"\nendstream",
        5: ("<< /Length %d >>\nstream\n" % len(content)).encode("latin-1") +
            content + b"\nendstream",
    }
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += ("%d 0 obj\n" % num).encode("latin-1")
        out += objs[num] + b"\nendobj\n"
    xref = len(out)
    out += ("xref\n0 %d\n" % (len(objs) + 1)).encode("latin-1")
    out += b"0000000000 65535 f \n"
    for num in sorted(objs):
        out += ("%010d 00000 n \n" % offsets[num]).encode("latin-1")
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref)).encode("latin-1")
    with open(path, "wb") as f:
        f.write(bytes(out))


def png_dimensions(path):
    try:
        with open(path, "rb") as f:
            head = f.read(26)
        if head[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        w, h = struct.unpack(">II", head[16:24])
        return w, h
    except OSError:
        return None


# ------------------------------------------------------------------ 导出编排
def run_capture(cmd, timeout=90):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return None, b"", b""
    except Exception as e:  # noqa: BLE001
        return -2, b"", str(e).encode("utf-8", "replace")


def _ok_file(p):
    return os.path.isfile(p) and os.path.getsize(p) > 0


def _try_png_external(svg, png):
    cmds = [
        (["rsvg-convert", "-o", png, svg], "rsvg-convert"),
        ([sys.executable, "-c",
          "import cairosvg,sys;cairosvg.svg2png(url=sys.argv[1],write_to=sys.argv[2])", svg, png],
         "cairosvg"),
        (["inkscape", svg, "--export-type=png", "--export-filename=%s" % png], "inkscape"),
        (["inkscape", "--export-png=%s" % png, svg], "inkscape"),
        (["chromium", "--headless", "--disable-gpu", "--screenshot=%s" % png, svg], "chromium"),
        (["chromium-browser", "--headless", "--disable-gpu", "--screenshot=%s" % png, svg], "chromium"),
        (["magick", "-density", "150", svg, png], "magick"),
        (["convert", "-density", "150", svg, png], "convert"),
    ]
    for cmd, tool in cmds:
        rc, _o, _e = run_capture(cmd)
        if rc == 0 and _ok_file(png):
            return tool
    return None


def _try_pdf_external(svg, pdf):
    cmds = [
        (["rsvg-convert", "-f", "pdf", "-o", pdf, svg], "rsvg-convert"),
        ([sys.executable, "-c",
          "import cairosvg,sys;cairosvg.svg2pdf(url=sys.argv[1],write_to=sys.argv[2])", svg, pdf],
         "cairosvg"),
        (["inkscape", svg, "--export-type=pdf", "--export-filename=%s" % pdf], "inkscape"),
        (["inkscape", "--export-pdf=%s" % pdf, svg], "inkscape"),
        (["chromium", "--headless", "--disable-gpu", "--print-to-pdf=%s" % pdf, svg], "chromium"),
        (["chromium-browser", "--headless", "--disable-gpu", "--print-to-pdf=%s" % pdf, svg], "chromium"),
    ]
    for cmd, tool in cmds:
        rc, _o, _e = run_capture(cmd)
        if rc == 0 and _ok_file(pdf):
            return tool
    return None


def export_svg(svg_path, out_dir, work_dir, spec=None):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    records = []
    notes = []

    if spec is None:
        spec = load_json(os.path.join(work_dir, "figure_spec.json")) or {}

    # PNG
    tool = _try_png_external(svg_path, png_path)
    font_check = "rasterized"
    if tool:
        dims = png_dimensions(png_path)
        if dims is None:
            tool = None
    if not tool:
        L = compute_layout(spec)
        c, w, h = rasterize(L)
        write_png(png_path, c)
        tool = "pure-python"
        dims = (w, h)
        notes.append("PNG 由纯标准库光栅化生成，非 ASCII 文本已转写或省略，需人工复核")
    if _ok_file(png_path):
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": dims[0], "height_px": dims[1],
            "dpi": 96, "color_space": "RGB", "font_check": font_check,
            "tool": tool, "note": "; ".join(notes),
        })
    else:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "status": "failed", "reason": "无可用渲染器且降级失败"})

    # PDF
    tool2 = _try_pdf_external(svg_path, pdf_path)
    if not tool2 and _ok_file(png_path):
        try:
            L = compute_layout(spec)
            c, w, h = rasterize(L)
            write_pdf_from_raster(pdf_path, c)
            tool2 = "pure-python(raster)"
            notes.append("PDF 由栅格 PNG 嵌入生成，非矢量文本")
        except Exception:
            tool2 = None
    if _ok_file(pdf_path):
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf",
            "width_px": None, "height_px": None,
            "dpi": None, "color_space": "RGB", "font_check": "vector" if "raster" not in (tool2 or "") else "rasterized",
            "tool": tool2, "note": "; ".join(notes),
        })
    else:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "failed", "reason": "无可用渲染器"})
    return records


# ------------------------------------------------------------------ 校验
def validate_result(result_path, output_dir):
    issues = []
    warnings = []
    res = load_json(result_path)
    if res is None:
        return ["result.json 缺失或不可解析"], []
    if not isinstance(res, dict):
        return ["result.json 顶层不是对象"], []
    for k in CANONICAL_CONTRACT:
        if k not in res:
            issues.append("缺少契约字段: %s" % k)
    if "case_id" not in res or not res.get("case_id"):
        issues.append("case_id 缺失或为空")
    if res.get("status") not in ("complete", "partial", "failed"):
        issues.append("status 取值非法: %r" % res.get("status"))
    for ev in res.get("evidence_map") or []:
        if not isinstance(ev, dict):
            issues.append("evidence_map 含非对象项")
            continue
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("证据 %s 缺 locator 或 quote" % ev.get("id", "?"))
    for src in res.get("editable_source_files") or []:
        p = os.path.join(output_dir, src.get("path", ""))
        if not os.path.isfile(p):
            issues.append("可编辑源文件缺失: %s" % src.get("path"))
    for ex in res.get("export_files") or []:
        if ex.get("status") == "failed":
            warnings.append("导出件标记失败: %s" % ex.get("path"))
            continue
        p = os.path.join(output_dir, ex.get("path", ""))
        if not os.path.isfile(p):
            issues.append("导出件缺失: %s" % ex.get("path"))
            continue
        if ex.get("format") == "png" and png_dimensions(p) is None:
            issues.append("PNG 文件损坏: %s" % ex.get("path"))
        if ex.get("format") == "pdf":
            with open(p, "rb") as f:
                if f.read(5) != b"%PDF-":
                    issues.append("PDF 文件头错误: %s" % ex.get("path"))
    return issues, warnings


# ------------------------------------------------------------------ 合并
def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path) or {}
    evidence = load_json(evidence_path) if evidence_path else None
    spec = load_json(spec_path) if spec_path else None
    if spec is None and work_dir:
        spec = load_json(os.path.join(work_dir, "figure_spec.json"))
    if isinstance(evidence, dict):
        evidence = evidence.get("evidence_map", evidence)
    res["evidence_map"] = evidence if isinstance(evidence, list) else (res.get("evidence_map") or [])

    # 由 evidence_map 的 maps_to 生成 provenance
    prov = []
    for ev in res["evidence_map"]:
        for el in (ev.get("maps_to") or []):
            prov.append({
                "element": el, "kind": ev.get("claim_kind", "entity"),
                "evidence_id": ev.get("id"), "source_ref": ev.get("source_ref"),
                "mapping": ev.get("claim", ""), "version": "v1", "confirmed": ev.get("status") == "confirmed",
            })
    res["provenance"] = prov or res.get("provenance", [])

    # 来源（优先保留 extract 阶段的丰富描述，缺失时从证据反推）
    if not res.get("sources"):
        srcs = []
        seen = set()
        for ev in res["evidence_map"]:
            sr = ev.get("source_ref")
            if sr and sr not in seen:
                seen.add(sr)
                srcs.append({"ref": sr, "path": ev.get("source_path", "/input/" + sr),
                             "locator": ev.get("locator"), "used_for": ev.get("claim_kind", "")})
        res["sources"] = srcs

    # 主产物与可编辑源
    out_dir = os.path.dirname(os.path.abspath(result_path))
    svg = os.path.join(out_dir, "figure.svg")
    if os.path.isfile(svg):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True, "note": "文字为真实文本层，图元带 data-evidence-id",
        }]
    else:
        res["primary_outputs"] = []
        res["editable_source_files"] = []

    # 导出记录
    rec_path = os.path.join(work_dir, "export_records.json")
    if os.path.isfile(rec_path):
        rec = load_json(rec_path) or {}
        res["export_files"] = rec.get("records") or res.get("export_files", [])

    # 状态
    has_svg = os.path.isfile(svg)
    has_data = bool((spec or {}).get("has_data")) if isinstance(spec, dict) else True
    if has_svg and res.get("export_files") and has_data and not res.get("errors"):
        res["status"] = "complete"
    elif has_svg:
        res["status"] = "partial"
    else:
        res["status"] = "failed"
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map(%d) / provenance(%d) / export_files(%d)"
                  % (len(res["evidence_map"]), len(res["provenance"]), len(res["export_files"])),
    }]
    save_json(result_path, res)
    return res
