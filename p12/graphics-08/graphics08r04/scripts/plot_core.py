#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""plot_core.py — 生物实验样本计数与误差线绘图 Skill 的核心实现。

只依赖 Python 标准库。职责：
  * 输入发现：扫描 /input，容错读取 case.json / task.md 与材料文件
  * 表格解析：CSV/TSV 摘要表与原始重复测量两种形态
  * 样本计数与统计：n、mean、SD、SEM、双侧 95% CI（t 分布，纯标准库数值计算）
  * 渲染：确定性、分层、可编辑、带 data-evidence-id 溯源的 SVG 柱状图 + 误差线
  * 导出：探测系统可用渲染器（rsvg-convert / inkscape / magick / cairosvg）
  * 校验：result.json 契约、SVG 可解析、证据 locator+quote 完整性
  * 合并：evidence_map / provenance / sources / uncertainty / limitations 回填
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import math
import os
import re
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET

# ----------------------------------------------------------------------------
# 常量
# ----------------------------------------------------------------------------

SCHEMA = "sci-bio-bar-error/1"

# 状态机：confirmed=原文直接支持；computed=由原文原始值确定性计算；
# inferred=合理推断；not_reported=材料未记载（显式负向核验）；
# conflict=两来源不一致；pending_human=需人工裁决。
STATUSES = ("confirmed", "computed", "inferred", "not_reported",
            "conflict", "pending_human")

DEFAULT_CONTRACT_KEYS = [
    "case_id", "status", "primary_outputs", "editable_source_files",
    "export_files", "provenance", "evidence_map", "sources", "uncertainty",
    "limitations", "pending_human", "errors", "degradations", "change_log",
    "runtime",
]

# 色盲友好的分系列配色（顺序固定，保证重复运行确定）
PALETTE = [
    "#3B7DD8", "#E4572E", "#2E8B57", "#8E44AD", "#D4A017",
    "#C4451C", "#1F6F8B", "#6E5773", "#B5651D", "#3C6E71",
]

FONT_FAMILY = "Arial, Helvetica, 'DejaVu Sans', sans-serif"

MAX_TEXT_BYTES = 2 * 1024 * 1024  # 单材料文本读取上限

# 列语义识别（正则，匹配小写表头）
LABEL_RE = re.compile(
    r"(group|treatment|condition|sample|type|label|name|genotype|cell|"
    r"strain|dose|line|cohort|category|分组|组别|处理|条件|样本|名称|"
    r"类型|基因型|细胞|株|剂量|组|time|week|day)", re.I)
N_RE = re.compile(
    r"(^n$|^n\b|sample[\s_.-]?size|replicat|count|例数|样本数|重复|"
    r"数量|n_|^\s*n\s*$)", re.I)
ERROR_RE = re.compile(
    r"(sd\b|sem\b|se\b|ci\b|error|err\b|stdev|std\b|deviation|uncertainty|"
    r"误差|误|标准|lower|upper|lo\b|hi\b)", re.I)
MEAN_RE = re.compile(
    r"(mean|avg|average|value|fold|expression|intensity|abundance|viability|"
    r"measure|浓度|表达|均值|平均|值|measur|level)", re.I)

PLUS_MINUS_RE = re.compile(r"\s*[±±+/\-]{1,3}\s*")


# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------

def now_iso():
    return (datetime.datetime.now(datetime.timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ"
            % (datetime.datetime.now(datetime.timezone.utc).microsecond // 1000))


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return None


def read_text(path, max_bytes=MAX_TEXT_BYTES):
    """容错读文本；返回 (text, error)。编码依次尝试，坏编码降级不崩溃。"""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "无法读取文件: %s" % exc
    if size > max_bytes:
        return None, "文件超过 %d 字节上限，已跳过" % max_bytes
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError as exc:
            return None, "读取失败: %s" % exc
    return None, "所有候选编码均无法解码"


def to_number(s):
    """把单元格解析为 float；带千分位/单位/± 前缀也能取数值前缀。"""
    if s is None:
        return None
    s = str(s).strip()
    if s == "":
        return None
    s = s.replace(",", "")
    m = re.match(r"^[+\-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+\-]?\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def parse_value_error(cell):
    """解析 '12.3±1.2' / '12.3 ± 1.2' / '12.3 +/- 1.2' -> (value, error)。"""
    s = str(cell).strip()
    if s == "":
        return None, None
    parts = PLUS_MINUS_RE.split(s, maxsplit=1)
    if len(parts) == 2:
        return to_number(parts[0]), to_number(parts[1])
    return to_number(s), None


def fmt_num(x, sig=3):
    """按数量级输出简洁数值字符串（保留约 sig 位有效数字）。"""
    if x is None:
        return ""
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    if math.isnan(f) or math.isinf(f):
        return ""
    if f == 0:
        return "0"
    a = abs(f)
    if a >= 100000 or a < 0.001:
        return ("%%.%dg" % sig) % f
    # 目标小数位：使整数部分 + 小数部分共约 sig 位
    int_digits = max(1, int(math.floor(math.log10(a))) + 1)
    decimals = max(0, sig - int_digits)
    s = ("%%.%df" % decimals) % f
    # 去掉无意义尾零（9.40 -> 9.4），保持标注简洁
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;"))


def xml_decl():
    return '<?xml version="1.0" encoding="UTF-8"?>\n'


# ----------------------------------------------------------------------------
# 输入发现与骨架
# ----------------------------------------------------------------------------

MATERIAL_EXTS = (
    ".csv", ".tsv", ".txt", ".json", ".md", ".xlsx", ".xls",
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff",
)


def discover_inputs(input_dir):
    """返回 (case_path, task_path, materials, warnings)。不假设固定文件名。"""
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]
    try:
        for root, _dirs, files in os.walk(input_dir):
            for f in files:
                low = f.lower()
                if low in ("case.json", "task.md", "resources.yaml", "result.json"):
                    continue
                if low.endswith(MATERIAL_EXTS):
                    materials.append(os.path.join(root, f))
    except OSError as exc:
        warnings.append("扫描输入目录失败: %s" % exc)
    if not os.path.exists(case_path):
        warnings.append("未找到 %s" % case_path)
    if not os.path.exists(task_path):
        warnings.append("未找到 %s" % task_path)
    return case_path, task_path, materials, warnings


def _find_output_contract(data):
    """定位 case.json 中的 output_contract，返回字段名列表（尽力而为）。"""
    if not isinstance(data, dict):
        return []
    for key in ("output_contract", "outputContract", "contract"):
        if key in data:
            val = data[key]
            if isinstance(val, dict):
                for sub in ("fields", "required", "keys", "required_fields"):
                    if isinstance(val.get(sub), list):
                        names = [str(x) for x in val[sub]
                                 if isinstance(x, str)]
                        return names
                # 直接是 {字段名: 类型/说明}
                return [str(k) for k in val.keys()]
            if isinstance(val, list):
                return [str(x) for x in val if isinstance(x, str)]
    # 常见隐藏键：require / required
    for key in ("require", "required", "output", "outputs"):
        if isinstance(data.get(key), list):
            return [str(x) for x in data[key] if isinstance(x, str)]
    return []


def scan_case(case_path, task_path):
    """读取 case.json + task.md，返回 case 摘要（含 output_contract 字段）。"""
    summary = {
        "case_id": "unknown",
        "task_brief": "",
        "output_contract_fields": [],
        "materials_specified": [],
    }
    case_data = load_json(case_path)
    if isinstance(case_data, dict):
        for k in ("case_id", "id", "caseId", "challenge_id"):
            if case_data.get(k):
                summary["case_id"] = str(case_data[k])
                break
        summary["output_contract_fields"] = _find_output_contract(case_data)
        # 尝试从 case.json 提取材料路径
        for k in ("materials", "files", "inputs", "data"):
            v = case_data.get(k)
            if isinstance(v, list):
                summary["materials_specified"].extend(
                    [str(x) if isinstance(x, str) else str(x.get("path", x))
                     for x in v])
    task_text, _err = read_text(task_path) if os.path.exists(task_path) else ("", None)
    if task_text:
        # 标题行/首行作为任务简述
        lines = [ln.strip() for ln in task_text.splitlines() if ln.strip()]
        summary["task_brief"] = lines[0][:200] if lines else ""
    return summary


def make_skeleton(summary, started_at):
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
        "limitations": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at,
            "action": "scaffold",
            "detail": "写入 partial 结果骨架（前 3 分钟先落盘，之后增量改进）",
        }],
        "runtime": {
            "started_at": started_at,
            "case_keys": list(summary.get("output_contract_fields", [])),
            "schema": SCHEMA,
        },
    }
    # 回填 output_contract 全部键（缺失给空值，不改名、不删未知键）
    for name in summary.get("output_contract_fields", []):
        if name not in res:
            res[name] = [] if name.endswith("s") else None
    return res


# ----------------------------------------------------------------------------
# 表格解析与统计
# ----------------------------------------------------------------------------

def parse_delimited(text, path):
    """CSV/TSV 嗅探分隔符并解析为二维表。"""
    sample = text[:4000]
    delim = None
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delim = dialect.delimiter
    except csv.Error:
        pass
    if delim is None:
        low = path.lower()
        delim = "\t" if low.endswith((".tsv", ".txt")) else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    return rows, delim


def _classify_columns(headers, data):
    """粗判列角色。返回 label_idx/series_idx/value_idx/error_idx/n_idx/rep_idx。"""
    ncols = len(headers)
    col_info = []
    for i, h in enumerate(headers):
        hl = str(h).strip().lower()
        col = [data[r][i] if i < len(data[r]) else "" for r in range(len(data))]
        nonempty = [c for c in col if str(c).strip() != ""]
        nnum = sum(1 for c in nonempty if to_number(c) is not None)
        frac = nnum / max(1, len(nonempty))
        col_info.append({"i": i, "hl": hl, "frac": frac, "nn": len(nonempty)})

    def _pick(regex, exclude, require_low_frac=False, require_high_frac=False):
        for ci in col_info:
            if ci["i"] in exclude:
                continue
            if regex.search(ci["hl"]):
                if require_low_frac and ci["frac"] >= 0.5:
                    continue
                if require_high_frac and ci["frac"] < 0.4:
                    continue
                return ci["i"]
        return None

    label_idx = _pick(LABEL_RE, set(), require_low_frac=True)
    if label_idx is None:
        # 取第一个非数值占优的列作为标签
        for ci in col_info:
            if ci["frac"] < 0.3:
                label_idx = ci["i"]
                break
    used = {label_idx}
    # 第二个非数值列视为系列（分组柱）
    series_idx = None
    for ci in col_info:
        if ci["i"] in used:
            continue
        if ci["frac"] < 0.4 and ci["nn"] >= 1:
            series_idx = ci["i"]
            used.add(series_idx)
            break
    error_idx = _pick(ERROR_RE, used)
    if error_idx is not None:
        used.add(error_idx)
    n_idx = _pick(N_RE, used)
    if n_idx is not None:
        used.add(n_idx)
    value_idx = _pick(MEAN_RE, used, require_high_frac=True)
    if value_idx is None:
        for ci in col_info:
            if ci["i"] in used:
                continue
            if ci["frac"] > 0.4:
                value_idx = ci["i"]
                break
    # 'count' 列歧义：有独立 mean/value 列时它是 n；否则它就是被计数的值
    if value_idx is None and n_idx is not None:
        hl = col_info[n_idx]["hl"]
        if re.search(r"\bcount\b", hl) and not re.search(r"sample|size|replicat", hl):
            value_idx = n_idx
            n_idx = None
    used.add(value_idx)
    rep_idx = [ci["i"] for ci in col_info
               if ci["i"] not in used and ci["frac"] > 0.5]
    return label_idx, series_idx, value_idx, error_idx, n_idx, rep_idx


def _t_cdf(t, df):
    """学生 t 分布 CDF（正则化不完全 beta 实现，标准库数值计算）。"""
    if df <= 0:
        return math.nan
    x = df / (df + t * t)
    ib = _ibeta(df / 2.0, 0.5, x)
    if t >= 0:
        return 1.0 - 0.5 * ib
    return 0.5 * ib


def _betacf(a, b, x):
    MAXIT = 200
    EPS = 3e-14
    FPMIN = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < EPS:
            break
    return h


def _ibeta(a, b, x):
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbeta = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
             + a * math.log(x) + b * math.log(1.0 - x))
    front = math.exp(lbeta)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_crit_two_sided(df, level=0.95):
    """双侧置信水平 level 的 t 临界值；df 很大时用正态近似。"""
    if df <= 0:
        return None
    if df >= 1000:
        # 正态近似：z = sqrt(2)*erfinv(2*p-1)，p=0.975
        p = 1.0 - (1.0 - level) / 2.0
        return _norm_ppf(p)
    target = 1.0 - (1.0 - level) / 2.0
    lo, hi = 0.0, 20.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _t_cdf(mid, df) < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _norm_ppf(p):
    """正态分位数（对 erf 做二分，p 在 (0,1) 内）。"""
    lo, hi = -8.0, 8.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if 0.5 * (1.0 + math.erf(mid / math.sqrt(2.0))) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def summarize(values, ci_level=0.95):
    """由原始重复测量值确定性计算 n/mean/SD/SEM/CI。"""
    vals = [v for v in values if v is not None]
    n = len(vals)
    if n == 0:
        return None
    mean = statistics.fmean(vals)
    sd = statistics.stdev(vals) if n >= 2 else None
    sem = sd / math.sqrt(n) if sd is not None else None
    ci = None
    if sem is not None and n >= 2:
        t = t_crit_two_sided(n - 1, ci_level)
        if t is not None:
            ci = t * sem
    return {"n": n, "mean": mean, "sd": sd, "sem": sem, "ci": ci,
            "ci_level": ci_level}


def _error_type_from_header(h):
    hl = str(h).strip().lower()
    if re.search(r"sem|se\b", hl):
        return "sem"
    if re.search(r"sd|stdev|std\b|deviation", hl):
        return "sd"
    if re.search(r"\bci\b|confidence", hl):
        return "ci"
    return "not_reported"


# ----------------------------------------------------------------------------
# 材料抽取 -> evidence_map / figure_spec
# ----------------------------------------------------------------------------

def _row_quote(rows, idx, delim):
    try:
        return delim.join([c.strip() for c in rows[idx] if str(c).strip() != ""])
    except Exception:
        return ""


def _build_summary_evidence(path, rel, rows, delim, label_idx, series_idx,
                            value_idx, error_idx, n_idx):
    headers = [h.strip() or ("col_%d" % i)
               for i, h in enumerate(rows[0])]
    evidence = []
    groups = []
    uncertainty = []
    error_type = _error_type_from_header(
        headers[error_idx]) if error_idx is not None else "not_reported"
    err_claim_kind = "error_bar"
    for r in range(1, len(rows)):
        row = rows[r]
        if all((str(c).strip() == "") for c in row):
            continue
        label = str(row[label_idx]).strip() if label_idx is not None and label_idx < len(row) else "row_%d" % r
        if label == "":
            label = "row_%d" % r
        series = (str(row[series_idx]).strip()
                  if series_idx is not None and series_idx < len(row) else "")
        val_cell = row[value_idx] if value_idx is not None and value_idx < len(row) else ""
        err_cell = row[error_idx] if error_idx is not None and error_idx < len(row) else ""
        n_cell = row[n_idx] if n_idx is not None and n_idx < len(row) else ""
        value, perr = parse_value_error(val_cell)
        errv = to_number(err_cell)
        if perr is not None:
            errv = perr
        n = to_number(n_cell)
        n = int(round(n)) if n is not None else None
        if value is None and errv is None and n is None:
            continue
        quote = _row_quote(rows, r, delim)
        ev_id = "ev_%03d" % (len(evidence) + 1)
        claim = "组 '%s' 的取值=%s" % (label, fmt_num(value))
        if errv is not None:
            claim += ", 误差=%s" % fmt_num(errv)
        if n is not None:
            claim += ", 样本量 n=%d" % n
        evidence.append({
            "id": ev_id, "claim_kind": "datapoint", "claim": claim,
            "source_ref": rel,
            "locator": {"file": rel, "row": r + 2, "columns": {
                "label": label_idx, "value": value_idx,
                "error": error_idx, "n": n_idx}},
            "quote": quote, "status": "confirmed", "basis": "text",
            "maps_to": [], "notes": "",
        })
        groups.append({
            "label": label, "series": series, "value": value,
            "error": errv, "error_low": None, "error_high": None,
            "n": n, "evidence_id": ev_id, "color": None, "notes": "",
            "label_header": headers[label_idx] if label_idx is not None else "Group",
            "value_header": headers[value_idx] if value_idx is not None else "Value",
        })
    # 误差棒语义证据（来自表头；若无明确语义则 not_reported）
    ev_id = "ev_%03d" % (len(evidence) + 1)
    if error_type == "not_reported":
        evidence.append({
            "id": ev_id, "claim_kind": "error_bar",
            "claim": "材料未明确误差棒类型（SD/SEM/CI），按 not_reported 处理",
            "source_ref": rel,
            "locator": {"file": rel, "row": 1, "anchor": "header"},
            "quote": " | ".join(headers), "status": "not_reported",
            "basis": "text", "maps_to": [], "notes": "不臆造误差棒语义",
        })
        uncertainty.append({
            "item": "error_bar_type", "reason": "表头未注明 SD/SEM/CI",
            "impact": "误差棒数值含义无法核实", "mitigation": "在图中标注 not stated，人工补注",
        })
    else:
        evidence.append({
            "id": ev_id, "claim_kind": "error_bar",
            "claim": "误差棒类型=%s（由表头 '%s' 判定）" % (error_type, headers[error_idx]),
            "source_ref": rel,
            "locator": {"file": rel, "row": 1, "anchor": "header"},
            "quote": headers[error_idx], "status": "confirmed", "basis": "text",
            "maps_to": [], "notes": "",
        })
    return groups, evidence, error_type, uncertainty


def _build_raw_evidence(path, rel, rows, delim, label_idx, series_idx, value_idx, rep_idx):
    """原始重复测量：按 label(+series) 分组，计算 n/mean/SD/SEM/CI。"""
    headers = [h.strip() or ("col_%d" % i)
               for i, h in enumerate(rows[0])]
    grouped = {}
    group_rows = {}
    order = []
    for r in range(1, len(rows)):
        row = rows[r]
        if all((str(c).strip() == "") for c in row):
            continue
        label = str(row[label_idx]).strip() if label_idx is not None and label_idx < len(row) else "row_%d" % r
        if label == "":
            label = "row_%d" % r
        series = (str(row[series_idx]).strip()
                  if series_idx is not None and series_idx < len(row) else "")
        key = (label, series)
        if key not in grouped:
            grouped[key] = []
            group_rows[key] = []
            order.append(key)
        group_rows[key].append(r + 2)
        if value_idx is not None and value_idx < len(row):
            grouped[key].append(to_number(row[value_idx]))
        for i in rep_idx:
            if i < len(row):
                grouped[key].append(to_number(row[i]))
    evidence = []
    groups = []
    uncertainty = []
    for (label, series) in order:
        vals = [v for v in grouped[(label, series)] if v is not None]
        stat = summarize(vals)
        if stat is None:
            continue
        row_nums = group_rows[(label, series)]
        quotes = [_row_quote(rows, rn - 2, delim) for rn in row_nums]
        quote = " ; ".join(q for q in quotes if q)
        ev_id = "ev_%03d" % (len(evidence) + 1)
        # 单值无法区分「重复测量=1」与「本身是被计数的值」，不臆造 n
        n_display = stat["n"] if stat["n"] >= 2 else None
        if stat["n"] < 2:
            uncertainty.append({
                "item": "n_ambiguity", "reason": "组 '%s' 仅有 1 个数值，无法判定是否为重复测量" % label,
                "impact": "不标注 n=1，避免把被计数值误当样本量",
                "mitigation": "人工补充重复次数或明确该值为计数",
            })
        claim = ("组 '%s'：n=%d, mean=%s, SD=%s, SEM=%s, 95%%CI=±%s（由原始值确定性计算）"
                 % (label, stat["n"], fmt_num(stat["mean"]), fmt_num(stat["sd"]),
                    fmt_num(stat["sem"]), fmt_num(stat["ci"])))
        evidence.append({
            "id": ev_id, "claim_kind": "datapoint", "claim": claim,
            "source_ref": rel,
            "locator": {"file": rel, "rows": row_nums,
                        "method": "grouped replicates"},
            "quote": quote, "status": "computed", "basis": "computed",
            "maps_to": [], "notes": "mean=Σx/n; SD=样本标准差; SEM=SD/√n; CI=t·SEM",
        })
        groups.append({
            "label": label, "series": series, "value": stat["mean"],
            "error": stat["sem"], "error_low": None, "error_high": None,
            "n": n_display, "evidence_id": ev_id, "color": None,
            "notes": "raw replicates: %s" % (", ".join(fmt_num(v) for v in vals)),
            "label_header": headers[label_idx] if label_idx is not None else "Group",
            "value_header": headers[value_idx] if value_idx is not None else "Value",
        })
    # 误差棒类型：原始数据默认画 SEM，但明确记录这是默认选择而非材料指定
    ev_id = "ev_%03d" % (len(evidence) + 1)
    evidence.append({
        "id": ev_id, "claim_kind": "error_bar",
        "claim": "误差棒默认取 SEM（材料未指定展示类型）",
        "source_ref": rel,
        "locator": {"file": rel, "row": 1, "anchor": "header"},
        "quote": " | ".join(headers), "status": "inferred", "basis": "computed",
        "maps_to": [], "notes": "如材料要求 SD 或 CI，可在 figure_spec 覆盖",
    })
    uncertainty.append({
        "item": "error_bar_type", "reason": "原始重复数据未指定 SD/SEM/CI 展示",
        "impact": "误差棒语义为默认选择 SEM", "mitigation": "图注明示默认，可人工改",
    })
    return groups, evidence, "sem", uncertainty


def extract_table(path, rel):
    """解析单个表格材料，返回 (groups, evidence, error_type, uncertainty, err)。"""
    text, err = read_text(path)
    if text is None:
        return [], [], "not_reported", [], err or "读取失败"
    rows, delim = parse_delimited(text, path)
    if len(rows) < 2:
        return [], [], "not_reported", [], "表格行数不足（无表头或无数据）"
    headers = [str(h).strip() or ("col_%d" % i)
               for i, h in enumerate(rows[0])]
    data = rows[1:]
    data = [r for r in data if any(str(c).strip() != "" for c in r)]
    if not data:
        return [], [], "not_reported", [], "表格没有数据行"
    label_idx, series_idx, value_idx, error_idx, n_idx, rep_idx = \
        _classify_columns(headers, data)
    if value_idx is None and error_idx is None and n_idx is None and not rep_idx:
        return [], [], "not_reported", [], "未识别到数值列"
    # 摘要表：有明确的 value/error/n 列
    if error_idx is not None or n_idx is not None:
        if value_idx is not None or error_idx is not None:
            g, e, et, u = _build_summary_evidence(
                path, rel, rows, delim, label_idx, series_idx,
                value_idx, error_idx, n_idx)
            return g, e, et, u, None
    # 原始重复测量：label + 单个数值列（长格式）或 label + 多个数值列（宽格式）
    if label_idx is not None and (value_idx is not None or rep_idx):
        g, e, et, u = _build_raw_evidence(
            path, rel, rows, delim, label_idx, series_idx, value_idx, rep_idx)
        return g, e, et, u, None
    return [], [], "not_reported", [], "无法判定表格结构（label/value/error/n）"


def extract_pdf_text(path, work_dir):
    """PDF 优先用 pdftotext 抽文本层；无文本层返回空并标记需 OCR。"""
    out = os.path.join(work_dir, os.path.basename(path) + ".txt")
    index = {}
    try:
        r = subprocess.run(["pdftotext", "-layout", path, out],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=180)
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            with open(out, "r", encoding="utf-8", errors="replace") as fh:
                pages = fh.read().split("\f")
            for i, pg in enumerate(pages, 1):
                if pg.strip():
                    index[i] = pg
            return index, "pdftotext"
    except (FileNotFoundError, OSError):
        pass
    except subprocess.TimeoutExpired:
        return {}, "pdftotext timeout"
    except Exception:
        return {}, "pdftotext error"
    return {}, "无文本层或 pdftotext 不可用"


# ----------------------------------------------------------------------------
# 分层可编辑 SVG 渲染
# ----------------------------------------------------------------------------

def nice_number(x, round_=False):
    if x <= 0:
        return 1.0
    exp = math.floor(math.log10(x))
    f = x / (10 ** exp)
    if round_:
        if f < 1.5:
            nf = 1
        elif f < 3:
            nf = 2
        elif f < 7:
            nf = 5
        else:
            nf = 10
    else:
        if f <= 1:
            nf = 1
        elif f <= 2:
            nf = 2
        elif f <= 5:
            nf = 5
        else:
            nf = 10
    return nf * (10 ** exp)


def nice_ticks(vmin, vmax, n=6):
    if vmin == vmax:
        vmax = vmin + 1.0
    rng = nice_number(vmax - vmin, False)
    step = nice_number(rng / max(1, n - 1), True)
    graphmin = math.floor(vmin / step) * step
    graphmax = math.ceil(vmax / step) * step
    ticks = []
    v = graphmin
    guard = 0
    while v <= graphmax + step * 1e-9 and guard < 1000:
        ticks.append(round(v, 12))
        v += step
        guard += 1
    return ticks


def render_svg(spec, out_path):
    """由 figure_spec 渲染分层可编辑 SVG 柱状图 + 误差线 + 样本量标注。"""
    size = spec.get("size", {}) or {}
    W = int(size.get("width", 1600))
    H = int(size.get("height", 1000))
    series_list = spec.get("series") or []
    if not series_list:
        series_list = [{"name": spec.get("series_name", ""),
                        "groups": spec.get("groups", [])}]

    # 收集有序组标签
    group_labels = []
    seen = set()
    for s in series_list:
        for g in s.get("groups", []):
            lb = str(g.get("label", ""))
            if lb not in seen:
                seen.add(lb)
                group_labels.append(lb)
    if not group_labels:
        group_labels = ["no data"]

    n_series = max(1, len(series_list))
    pts = []
    for si, s in enumerate(series_list):
        for g in s.get("groups", []):
            v = to_number(g.get("value"))
            if v is None:
                continue
            e = to_number(g.get("error"))
            el = to_number(g.get("error_low")) if g.get("error_low") not in (None, "") else e
            eh = to_number(g.get("error_high")) if g.get("error_high") not in (None, "") else e
            pts.append((si, str(g.get("label", "")), v, el, eh, g))

    lo = min([0.0] + [p[2] - (p[3] or 0.0) for p in pts])
    hi = max([0.0] + [p[2] + (p[4] or 0.0) for p in pts])
    if hi == lo:
        hi = lo + 1.0
    # 顶部为标签预留空间
    ymax = hi + (hi - lo) * 0.18 if hi >= 0 else hi * 0.9
    ymin = lo - (hi - lo) * 0.05 if lo < 0 else 0.0
    if ymax <= ymin:
        ymax = ymin + 1.0

    ticks = nice_ticks(ymin, ymax, 6)

    m_left, m_right, m_top, m_bottom = 150, 80, 150, 140
    px = m_left
    pw = W - m_left - m_right
    py = m_top
    ph = H - m_top - m_bottom

    def y_of(v):
        return py + ph - (v - ymin) / (ymax - ymin) * ph

    def x_of(frac):
        return px + frac * pw

    n_groups = len(group_labels)
    slot = pw / max(1, n_groups)

    # 轴刻度
    grid = []
    axis = []
    for t in ticks:
        if t < ymin - 1e-9 or t > ymax + 1e-9:
            continue
        yy = y_of(t)
        grid.append('    <line class="grid" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#E3E6EA" stroke-width="1"/>'
                    % (px, yy, px + pw, yy))
        axis.append('    <line class="tick" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#4A4A4A" stroke-width="1.5"/>'
                    % (px - 8, yy, px, yy))
        axis.append('    <text class="tick-label" x="%.2f" y="%.2f" font-size="26" fill="#222" text-anchor="end">%s</text>'
                    % (px - 14, yy + 9, esc(fmt_num(t))))

    # 轴边框
    axis.append('    <line class="axis" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#222" stroke-width="2"/>'
                % (px, y_of(ymin), px + pw, y_of(ymin)))
    axis.append('    <line class="axis" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#222" stroke-width="2"/>'
                % (px, y_of(ymin), px, y_of(ymax)))

    # 柱与误差线
    bars = []
    errs = []
    anns = []
    for p in pts:
        si, label, v, el, eh, g = p
        gi = group_labels.index(label) if label in group_labels else 0
        color = g.get("color") or (PALETTE[si % len(PALETTE)] if n_series > 1
                                   else g.get("color") or PALETTE[0])
        bar_w = min(slot * 0.62 / n_series, 130.0)
        if n_series == 1:
            bar_w = min(slot * 0.55, 120.0)
        cx = px + slot * (gi + 0.5) + (si - (n_series - 1) / 2.0) * bar_w * 1.08
        x0 = cx - bar_w / 2.0
        yv = y_of(v)
        y0 = y_of(0.0)
        yy = min(yv, y0)
        hh = abs(yv - y0)
        bar_id = "bar-%d-%d" % (si, gi)
        ev_id = g.get("evidence_id", "")
        data_attr = (' data-evidence-id="%s" data-source-ref="%s"'
                     % (esc(ev_id), esc(g.get("source_ref", "")))) if ev_id else ""
        bars.append(
            '    <rect id="%s" class="bar" x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s" stroke="%s" stroke-width="1"%s/>'
            % (bar_id, x0, yy, bar_w, max(hh, 0.5), color, color, data_attr))
        # 误差线（含帽）
        if el is not None or eh is not None:
            err_id = "err-%d-%d" % (si, gi)
            y_top = y_of(v + (eh if eh is not None else 0.0))
            y_bot = y_of(v - (el if el is not None else 0.0))
            errs.append(
                '    <line id="%s" class="errorbar" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#1A1A1A" stroke-width="2"%s/>'
                % (err_id, cx, y_top, cx, y_bot, data_attr))
            cap = max(6.0, bar_w * 0.25)
            errs.append(
                '    <line class="errorbar-cap" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#1A1A1A" stroke-width="2"%s/>'
                % (cx - cap / 2.0, y_top, cx + cap / 2.0, y_top, data_attr))
            errs.append(
                '    <line class="errorbar-cap" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="#1A1A1A" stroke-width="2"%s/>'
                % (cx - cap / 2.0, y_bot, cx + cap / 2.0, y_bot, data_attr))
            label_y = min(y_top, yv) - 14
        else:
            label_y = yv - 14 if v >= 0 else yv + 34
        # 数值标签
        anns.append(
            '    <text class="value-label" x="%.2f" y="%.2f" font-size="26" fill="#111" text-anchor="middle">%s</text>'
            % (cx, label_y, esc(fmt_num(v))))
        n = g.get("n")
        if n is not None:
            try:
                n = int(round(float(n)))
            except (TypeError, ValueError):
                pass
            anns.append(
                '    <text class="n-label" x="%.2f" y="%.2f" font-size="22" fill="#5A5A5A" text-anchor="middle">n=%s</text>'
                % (cx, label_y - 30, esc(str(n))))

    # x 轴类别标签
    xlabels = []
    rotate = (n_groups > 4 and
              sum(len(s) for s in group_labels) / max(1, n_groups) > 10)
    for gi, lb in enumerate(group_labels):
        cx = px + slot * (gi + 0.5)
        if rotate:
            xlabels.append(
                '    <text class="x-label" x="%.2f" y="%.2f" font-size="24" fill="#222" text-anchor="end" transform="rotate(-30 %.2f %.2f)">%s</text>'
                % (cx, H - m_bottom + 55, cx, H - m_bottom + 55, esc(lb)))
        else:
            xlabels.append(
                '    <text class="x-label" x="%.2f" y="%.2f" font-size="24" fill="#222" text-anchor="middle">%s</text>'
                % (cx, H - m_bottom + 55, esc(lb)))

    # 图例
    eb_type = spec.get("error_bar", {}).get("type", "not_reported") if isinstance(spec.get("error_bar"), dict) else "not_reported"
    eb_text = {
        "sd": "Mean ± SD",
        "sem": "Mean ± SEM",
        "ci": "Mean ± 95% CI",
        "not_reported": "error bar type not stated in source",
        "none": "no error bars (source has no error values)",
    }.get(eb_type, "error bars: not stated")
    legend_items = [
        '    <text class="legend-text" x="%.2f" y="%.2f" font-size="24" fill="#333" text-anchor="start">%s</text>'
        % (px + 40, py - 25, esc(eb_text)),
        '    <text class="legend-text" x="%.2f" y="%.2f" font-size="22" fill="#666" text-anchor="start">%s</text>'
        % (px + 40, py - 1, "n = sample size per group (shown above bars)"),
    ]
    if n_series > 1:
        for si, s in enumerate(series_list):
            name = s.get("name") or ("series %d" % si)
            y = py - 50 - si * 30
            legend_items.insert(0,
                '    <rect class="legend-swatch" x="%.2f" y="%.2f" width="24" height="16" fill="%s" stroke="#333" stroke-width="1"/>'
                % (px, y - 16, PALETTE[si % len(PALETTE)]))
            legend_items.insert(0,
                '    <text class="legend-text" x="%.2f" y="%.2f" font-size="22" fill="#333" text-anchor="start">%s</text>'
                % (px + 34, y - 1, esc(name)))

    title = esc(spec.get("title", ""))
    x_label = esc(spec.get("x_label", ""))
    y_label = esc(spec.get("y_label", ""))
    y_unit = esc(spec.get("y_unit", ""))
    y_title = (y_label + (" (" + y_unit + ")" if y_unit else ""))

    parts = [xml_decl()]
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" '
                 'width="%d" height="%d" role="img">' % (W, H, W, H))
    parts.append('  <metadata>schema=%s; deterministic; editable SVG</metadata>' % SCHEMA)
    parts.append('  <g id="layer-grid" font-family="%s">' % FONT_FAMILY)
    parts.extend(grid)
    parts.append('  </g>')
    parts.append('  <g id="layer-axes" font-family="%s">' % FONT_FAMILY)
    parts.extend(axis)
    parts.append('  </g>')
    parts.append('  <g id="layer-bars" font-family="%s">' % FONT_FAMILY)
    parts.extend(bars)
    parts.append('  </g>')
    parts.append('  <g id="layer-errorbars" font-family="%s">' % FONT_FAMILY)
    parts.extend(errs)
    parts.append('  </g>')
    parts.append('  <g id="layer-annotations" font-family="%s">' % FONT_FAMILY)
    parts.extend(anns)
    parts.append('  </g>')
    parts.append('  <g id="layer-xlabels" font-family="%s">' % FONT_FAMILY)
    parts.extend(xlabels)
    parts.append('  </g>')
    parts.append('  <g id="layer-legend" font-family="%s">' % FONT_FAMILY)
    parts.extend(legend_items)
    parts.append('  </g>')
    parts.append('  <g id="layer-title" font-family="%s">' % FONT_FAMILY)
    if title:
        parts.append('    <text class="title" x="%.2f" y="%.2f" font-size="38" font-weight="bold" fill="#111" text-anchor="middle">%s</text>'
                     % (W / 2.0, 55, title))
    if y_title:
        parts.append('    <text class="y-label" x="%.2f" y="%.2f" font-size="30" fill="#222" text-anchor="middle" transform="rotate(-90 %.2f %.2f)">%s</text>'
                     % (40, py + ph / 2.0, 40, py + ph / 2.0, y_title))
    if x_label:
        parts.append('    <text class="x-label-title" x="%.2f" y="%.2f" font-size="30" fill="#222" text-anchor="middle">%s</text>'
                     % (px + pw / 2.0, H - 30, x_label))
    parts.append('  </g>')
    parts.append('</svg>')

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return out_path


def svg_inventory(svg_path):
    inv = {"rect": 0, "line": 0, "text": 0, "g": 0, "evidence_refs": 0}
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        for el in root.iter():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag in inv:
                inv[tag] += 1
            if el.get("data-evidence-id"):
                inv["evidence_refs"] += 1
        inv["size_bytes"] = os.path.getsize(svg_path)
        inv["parse_ok"] = True
    except Exception as exc:
        inv["parse_ok"] = False
        inv["error"] = str(exc)
    return inv


# ----------------------------------------------------------------------------
# 导出（真实运行，缺工具则如实降级）
# ----------------------------------------------------------------------------

def _try_commands(commands, out_file, timeout=180):
    for name, cmd in commands:
        try:
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=timeout)
            if r.returncode == 0 and os.path.exists(out_file) and os.path.getsize(out_file) > 0:
                return True, name, ""
        except FileNotFoundError:
            continue
        except subprocess.TimeoutExpired:
            return False, name, "超时"
        except Exception:
            continue
    return False, None, "无可用渲染器"


def export_svg(svg_path, out_dir, work_dir):
    """SVG -> PNG/PDF：依次探测渲染器，全部缺失则诚实记 failed+reason。"""
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")
    records = []
    W = 1600
    png_ok, png_tool, png_reason = False, None, ""
    cmds_png = [
        ("rsvg-convert", ["rsvg-convert", "-w", str(W), "-h", "1000", "-o", png, svg_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=png",
                      "--export-filename", png, "--export-width", str(W)]),
        ("magick", ["magick", "-density", "144", svg_path, png]),
        ("convert", ["convert", "-density", "144", svg_path, png]),
        ("cairosvg", [sys.executable, "-m", "cairosvg", svg_path,
                      "-o", png, "--output-width", str(W)]),
    ]
    png_ok, png_tool, png_reason = _try_commands(cmds_png, png)
    records.append({
        "path": os.path.basename(png), "format": "png",
        "width_px": W, "height_px": 1000, "dpi": 300,
        "color_space": "RGB", "font_check": "rasterized",
        "tool": png_tool, "status": "ok" if png_ok else "failed",
        "reason": "" if png_ok else png_reason,
        "note": "由可编辑 SVG 导出；文本已栅格化",
    })

    pdf_ok, pdf_tool, pdf_reason = False, None, ""
    cmds_pdf = [
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o", pdf, svg_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=pdf",
                      "--export-filename", pdf]),
        ("cairosvg", [sys.executable, "-m", "cairosvg", svg_path, "-o", pdf]),
        ("magick", ["magick", svg_path, pdf]),
    ]
    pdf_ok, pdf_tool, pdf_reason = _try_commands(cmds_pdf, pdf)
    records.append({
        "path": os.path.basename(pdf), "format": "pdf",
        "width_px": None, "height_px": None, "dpi": None,
        "color_space": None, "font_check": "vector" if pdf_ok else None,
        "tool": pdf_tool, "status": "ok" if pdf_ok else "failed",
        "reason": "" if pdf_ok else pdf_reason,
        "note": "由可编辑 SVG 导出；文本保持矢量",
    })
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# ----------------------------------------------------------------------------
# 校验
# ----------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不可解析或为空"], warnings
    for k in ("case_id", "status"):
        if not res.get(k):
            issues.append("缺少字段: %s" % k)
    if res.get("status") not in ("complete", "partial", "failed",
                                 "insufficient_evidence"):
        warnings.append("status 取值非常规: %s" % res.get("status"))
    # 证据完整性：locator + quote
    em = res.get("evidence_map", [])
    for i, e in enumerate(em):
        if not isinstance(e, dict):
            issues.append("evidence_map[%d] 不是对象" % i)
            continue
        if not e.get("quote"):
            issues.append("evidence_map[%d] 缺少逐字 quote" % i)
        if not e.get("locator"):
            issues.append("evidence_map[%d] 缺少 locator" % i)
        if e.get("status") not in STATUSES:
            warnings.append("evidence_map[%d] 状态非常规: %s" % (i, e.get("status")))
    # 产物存在性与可打开性
    for f in res.get("editable_source_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("可编辑源文件不存在: %s" % f.get("path"))
        elif str(f.get("path", "")).endswith(".svg"):
            try:
                ET.parse(p)
            except Exception as exc:
                issues.append("SVG 无法解析 %s: %s" % (f.get("path"), exc))
    for f in res.get("primary_outputs", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("主产物不存在: %s" % f.get("path"))
    return issues, warnings


# ----------------------------------------------------------------------------
# 合并与状态
# ----------------------------------------------------------------------------

def build_provenance(spec, evidence_map):
    prov = []
    if not isinstance(spec, dict):
        return prov
    by_id = {e.get("id"): e for e in evidence_map}
    for si, s in enumerate(spec.get("series", []) or []):
        for gi, g in enumerate(s.get("groups", []) or []):
            ev_id = g.get("evidence_id", "")
            ev = by_id.get(ev_id, {})
            prov.append({
                "element": "bar-%d-%d" % (si, gi),
                "kind": "entity",
                "evidence_id": ev_id,
                "source_ref": ev.get("source_ref", g.get("source_ref", "")),
                "mapping": "group=%s, value=%s, error=%s, n=%s"
                           % (g.get("label"), g.get("value"), g.get("error"), g.get("n")),
                "version": "v1",
                "confirmed": ev.get("status") in ("confirmed", "computed"),
            })
            prov.append({
                "element": "err-%d-%d" % (si, gi),
                "kind": "errorbar",
                "evidence_id": ev_id,
                "source_ref": ev.get("source_ref", g.get("source_ref", "")),
                "mapping": "error low=%s, high=%s" % (g.get("error_low"), g.get("error_high")),
                "version": "v1",
                "confirmed": ev.get("status") in ("confirmed", "computed"),
            })
    return prov


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = make_skeleton({"case_id": "unknown", "output_contract_fields": []},
                            now_iso())
    ev = load_json(evidence_path) if evidence_path else []
    spec = load_json(spec_path) if spec_path else {}
    meta = load_json(os.path.join(work_dir, "extraction_meta.json")) or {}

    if isinstance(ev, list):
        res["evidence_map"] = ev
    res["provenance"] = build_provenance(spec, ev)
    if meta.get("sources"):
        res["sources"] = meta["sources"]
    for key in ("uncertainty", "limitations", "degradations", "pending_human", "errors"):
        if key in meta:
            existing = list(res.get(key, []))
            for item in meta[key]:
                if item not in existing:
                    existing.append(item)
            res[key] = existing

    # 产物登记
    out_dir = os.path.dirname(os.path.abspath(result_path))
    svg_name = "figure.svg"
    svg_path = os.path.join(out_dir, svg_name)
    if os.path.exists(svg_path):
        inv = svg_inventory(svg_path)
        res["primary_outputs"] = [{"path": svg_name, "kind": "svg"}]
        res["editable_source_files"] = [{
            "path": svg_name, "kind": "svg", "layers": True,
            "editable_text": True,
            "note": "分层 SVG：layer-bars / layer-errorbars / layer-annotations / layer-legend",
            "inventory": inv,
        }]
    else:
        res.setdefault("primary_outputs", [])

    export_records = load_json(os.path.join(work_dir, "export_records.json"))
    if isinstance(export_records, dict) and export_records.get("records"):
        res["export_files"] = export_records["records"]
        for rec in export_records["records"]:
            if rec.get("status") == "failed":
                res["degradations"] = list(res.get("degradations", []))
                d = {"item": rec.get("path"),
                     "reason": rec.get("reason", "导出失败"),
                     "impact": "缺少 %s 导出件" % rec.get("format"),
                     "mitigation": "保留可编辑 SVG；安装 rsvg-convert 后重跑 export"}
                if d not in res["degradations"]:
                    res["degradations"].append(d)

    # 状态判定
    has_svg = os.path.exists(svg_path)
    has_evidence = bool(res.get("evidence_map"))
    if has_svg and has_evidence:
        res["status"] = "complete"
    elif has_svg or has_evidence:
        res["status"] = "partial"
    else:
        res["status"] = "insufficient_evidence"

    res["change_log"] = list(res.get("change_log", []))
    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "evidence=%d, provenance=%d, svg=%s, status=%s"
                  % (len(ev), len(res.get("provenance", [])), has_svg, res["status"]),
    })
    save_json(result_path, res)
    return res
