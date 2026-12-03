#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 生物实验样本计数与误差线绘图 Skill 的实现层。

只依赖 Python 标准库。外部渲染器（rsvg-convert / inkscape / ImageMagick /
cairosvg）通过 subprocess 调用，全部失败时退回纯 Python 位图光栅器，保证
figure.png 始终存在；figure.svg 始终为可编辑分层主产物。

设计取舍（区别于模板化示意图管线）：
- 以「数据表 → 统计量 → 图元」为唯一事实链：每组样本的 n / mean / SD / SEM /
  95%CI 都从材料逐字单元格推导，不脑补数值；
- 渲染器由同一份 figure_spec.json 同时驱动 SVG 与 PNG，改动数据重跑即可重绘；
- 时间预算与早落盘作为一等公民：scaffold 先写 partial 骨架，后续只增量合并。
"""
import csv
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
ISO_FMT = "%Y-%m-%dT%H:%M:%S%z"


def now_iso():
    return datetime.now(timezone.utc).astimezone().strftime(ISO_FMT)


def load_text(path, limit=2_000_000):
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            return raw[:limit].decode("utf-8", "replace") + "\n[TRUNCATED]"
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                return raw.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("utf-8", "replace")
    except OSError as e:
        return ""


def load_json(path):
    if not os.path.exists(path):
        return None
    text = load_text(path)
    try:
        return json.loads(text)
    except ValueError:
        # 尝试截到最后一个完整对象，容错坏 JSON 尾部
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
        return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def list_files(root, exts):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            if exts is None or fn.lower().endswith(exts):
                out.append(os.path.join(dirpath, fn))
    return out


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
DATA_EXTS = (".csv", ".tsv", ".md", ".txt", ".json", ".xlsx", ".xls",
             ".pdf", ".png", ".jpg", ".jpeg")


def discover_inputs(input_dir):
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.exists(case_path):
        cands = [p for p in list_files(input_dir, (".json",))
                 if os.path.basename(p).lower() == "case.json"]
        case_path = cands[0] if cands else None
        if case_path is None:
            warnings.append("未找到 /input/case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(task_path):
        cands = [p for p in list_files(input_dir, (".md",))
                 if os.path.basename(p).lower() == "task.md"]
        task_path = cands[0] if cands else None
    materials = list_files(input_dir, DATA_EXTS)
    materials = [m for m in materials if m not in (case_path, task_path)]
    return case_path, task_path, materials, warnings


def _find_contract(data):
    for key in ("output_contract", "outputContract", "outputs",
                "required_outputs", "expected_outputs", "output"):
        v = data.get(key)
        if isinstance(v, (dict, list)) and v:
            return v
    # 有时藏在 task 子对象里
    for key in ("task", "spec", "config"):
        v = data.get(key)
        if isinstance(v, dict):
            c = _find_contract(v)
            if c is not None:
                return c
    return None


def scan_case(case_path, task_path):
    info = {"case_id": "unknown", "title": "", "output_contract": None,
            "hints": {}, "case_data": None, "task_text": "",
            "case_path": case_path}
    if case_path and os.path.exists(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            info["case_id"] = (data.get("case_id") or data.get("id")
                               or data.get("challenge_id") or "unknown")
            info["title"] = data.get("title") or data.get("task") or ""
            info["output_contract"] = _find_contract(data)
            hint_keys = ("chart_type", "error_bar", "errorbar", "unit",
                         "error_type", "x_label", "y_label", "groups", "title")
            for k in hint_keys:
                if k in data and not isinstance(data[k], (dict, list)):
                    info["hints"][k] = data[k]
            for k in ("data", "table", "values", "samples", "groups", "records"):
                if k in data and data[k] is not None:
                    info["case_data"] = data[k]
                    info["hints"]["_case_data_key"] = k
                    break
    if task_path and os.path.exists(task_path):
        info["task_text"] = load_text(task_path)
        m = re.search(r"^#\s*(.+)$", info["task_text"], re.M)
        if m:
            info["title"] = info["title"] or m.group(1).strip()
    return info


def contract_keys(contract):
    """从 output_contract 归一化出字段名清单。"""
    keys = []
    if isinstance(contract, dict):
        keys = list(contract.keys())
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                for k in ("name", "key", "field", "id"):
                    if k in item:
                        keys.append(str(item[k]))
                        break
    return keys or []


# --------------------------------------------------------------------------- #
# 表格解析
# --------------------------------------------------------------------------- #
def parse_float(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace(",", "").replace(" ", "")
    if not t:
        return None
    m = re.match(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$", t)
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def split_pm(s):
    """把 "1.05 ± 0.21" 或 "1.05±0.21" 拆成 (mean, error)，失败返回 None。"""
    if not isinstance(s, str):
        return None
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:[±+-]|\u00b1)\s*(\d+(?:\.\d+)?)\s*$",
                 s)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None


def col_is_numeric(rows, col):
    vals = [parse_float(r[col]) for r in rows
            if col < len(r) and parse_float(r[col]) is not None]
    return bool(vals) and len(vals) >= max(1, int(len(rows) * 0.8))


def _cell(r, i):
    return r[i] if i < len(r) else ""


def read_delimited(source, delim):
    text = load_text(source)
    if not text:
        return []
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if len(rows) < 2:
        return []
    header = [str(h).strip().lstrip("\ufeff") for h in rows[0]]
    return [{"source": source, "kind": "csv", "header": header,
             "rows": rows[1:]}]


def parse_markdown_tables(source, text):
    tables = []
    block = []

    def flush():
        if len(block) >= 2:
            header = block[0]
            rows = []
            for r in block[1:]:
                if all(re.match(r"^:?-{2,}:?$", str(c).strip() or "-") for c in r):
                    continue
                rows.append(r)
            if rows:
                tables.append({"source": source, "kind": "markdown",
                               "header": header, "rows": rows})
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("|") and s.rstrip().endswith("|"):
            inner = s.strip("|").strip()
            cells = [c.strip() for c in inner.split("|")]
            block.append(cells)
        else:
            flush()
            block = []
    flush()
    return tables


def _find_record_lists(obj, path=""):
    out = []
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            out.append((path, obj))
        else:
            for i, x in enumerate(obj):
                out.extend(_find_record_lists(x, "%s[%d]" % (path, i)))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_find_record_lists(v, "%s.%s" % (path, k)))
    return out


def read_json_tables(source):
    data = load_json(source)
    if data is None:
        return []
    out = []
    if isinstance(data, dict):
        # {group: [values...]} 长表
        if data and all(isinstance(v, list) and v and
                        all(isinstance(x, (int, float)) for x in v)
                        for v in data.values()):
            header = ["group", "value"]
            rows = []
            for g, vals in data.items():
                for v in vals:
                    rows.append([g, v])
            out.append({"source": source, "kind": "json",
                        "header": header, "rows": rows})
            return out
    for path, recs in _find_record_lists(data):
        keys = []
        for x in recs:
            for k in x:
                if k not in keys:
                    keys.append(str(k))
        rows = [[x.get(k, "") for k in keys] for x in recs]
        out.append({"source": source, "kind": "json", "path": path,
                    "header": keys, "rows": rows})
    if isinstance(data, list) and data and all(
            isinstance(x, (int, float)) for x in data):
        out.append({"source": source, "kind": "json",
                    "header": ["value"], "rows": [[v] for v in data]})
    return out


def read_pdf(source, work_dir):
    text = ""
    for cmd in (["pdftotext", "-layout", source, "-"],
                ["pdftotext", source, "-"]):
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=120)
            if p.returncode == 0 and p.stdout.strip():
                text = p.stdout.decode("utf-8", "replace")
                break
        except (OSError, subprocess.TimeoutExpired):
            continue
    if not text:
        return []
    return parse_markdown_tables(source, text) + \
        [{"source": source, "kind": "pdf-text", "header": [], "rows": [],
          "note": "PDF 无文本层或无法解析出表格", "raw_text": text[:4000]}]


def extract_tables(materials, work_dir=None):
    tables = []
    for m in materials or []:
        low = m.lower()
        try:
            if low.endswith(".csv"):
                tables.extend(read_delimited(m, ","))
            elif low.endswith((".tsv", ".tab")):
                tables.extend(read_delimited(m, "\t"))
            elif low.endswith((".md", ".txt")):
                tables.extend(parse_markdown_tables(m, load_text(m)))
            elif low.endswith(".json"):
                tables.extend(read_json_tables(m))
            elif low.endswith(".pdf"):
                tables.extend(read_pdf(m, work_dir))
            # xlsx/xls/png/jpg 需要额外依赖，发现即记录，不编造
            elif low.endswith((".xlsx", ".xls")):
                tables.append({"source": m, "kind": "spreadsheet",
                               "header": [], "rows": [],
                               "note": "需要 openpyxl/xlrd，标准库不可读"})
        except Exception as e:  # noqa: BLE001
            tables.append({"source": m, "kind": "error", "header": [],
                           "rows": [], "note": "解析异常: %s" % e})
    return tables


def table_from_obj(source, obj, key=""):
    """把 case.json 内嵌数据对象转成表格。"""
    tables = []
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        keys = []
        for x in obj:
            for k in x:
                if str(k) not in keys:
                    keys.append(str(k))
        rows = [[x.get(k, "") for k in keys] for x in obj]
        tables.append({"source": "%s#%s" % (source, key), "kind": "inline",
                       "header": keys, "rows": rows})
    elif isinstance(obj, dict):
        if all(isinstance(v, list) and v and
               all(isinstance(x, (int, float)) for x in v)
               for v in obj.values()):
            header = ["group", "value"]
            rows = []
            for g, vals in obj.items():
                for v in vals:
                    rows.append([g, v])
            tables.append({"source": "%s#%s" % (source, key), "kind": "inline",
                           "header": header, "rows": rows})
        elif any(isinstance(v, list) for v in obj.values()):
            for k, v in obj.items():
                tables.extend(table_from_obj(source, v, "%s.%s" % (key, k)))
    elif isinstance(obj, list) and obj and all(
            isinstance(x, (int, float)) for x in obj):
        tables.append({"source": "%s#%s" % (source, key), "kind": "inline",
                       "header": ["value"], "rows": [[v] for v in obj]})
    return tables


# --------------------------------------------------------------------------- #
# 统计量与分组抽取
# --------------------------------------------------------------------------- #
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
       7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
       13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101,
       19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064,
       25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}


def t_critical(df):
    if df < 1:
        return 1.96
    return T95.get(int(df), 1.96)


def stats_from_values(vals):
    n = len(vals)
    if n == 0:
        return None
    mean = sum(vals) / n
    if n > 1:
        var = sum((x - mean) ** 2 for x in vals) / (n - 1)
        sd = math.sqrt(var)
    else:
        sd = 0.0
    sem = sd / math.sqrt(n)
    ci = t_critical(n - 1) * sem
    return {"n": n, "mean": mean, "sd": sd, "sem": sem, "ci": ci,
            "values": vals}


ROLE_ALIASES = {
    "group": ["group", "condition", "treatment", "genotype", "strain",
              "sample", "cell", "cellline", "line", "category", "label",
              "组", "分组", "处理", "样本", "组别", "类别", "基因型", "品系"],
    "n": ["n", "count", "counts", "replicates", "replicate", "size",
          "number", "样本数", "计数", "重复数", "重复", "例数", "n值"],
    "mean": ["mean", "average", "avg", "value", "values", "measurement",
             "measure", "expression", "intensity", "concentration",
             "foldchange", "均值", "平均值", "表达", "表达量", "浓度",
             "强度", "数值", "测量值", "mean值"],
    "sd": ["sd", "std", "stdev", "stddev", "standarddeviation", "标准差",
           "sd值"],
    "sem": ["sem", "se", "standarderror", "标准误", "sem值"],
    "ci": ["ci", "conf", "confidence", "置信区间", "95%ci", "95%ci"],
    "unit": ["unit", "单位"],
    "values": ["values", "measurements", "data", "raw", "observations",
               "个体值", "原始值", "观测值", "测量数据", "replicatesvalues"],
}


def normalize_header(h):
    h = str(h).strip().lower()
    h = re.sub(r"[\s_\-()（）\[\]{}%:：.,，/\\]+", "", h)
    return h


def detect_roles(header):
    roles = {}
    for i, h in enumerate(header):
        hl = normalize_header(h)
        r = set()
        for role, aliases in ROLE_ALIASES.items():
            for a in aliases:
                na = normalize_header(a)
                if not na:
                    continue
                if len(na) == 1:
                    # 单字符别名（n/se/sd/ci）只做精确匹配，避免 "n" 命中 "mean"
                    hit = hl == na or hl == na + "值" or hl == "值" + na
                else:
                    hit = (hl == na or na in hl)
                if hit:
                    r.add(role)
                    break
        roles[i] = r
    return roles


def _fmt_num(x):
    if x is None:
        return ""
    if abs(x) >= 10000 or (abs(x) != 0 and abs(x) < 1e-3):
        return "%.4g" % x
    return ("%g" % x)


def _quote_row(r, cols):
    # 逐字保留源单元格原文（不做数值重格式化），保证可对源复核
    return ", ".join(str(_cell(r, c)).strip() for c in cols)


def extract_groups(table):
    """单表 → (groups, evidence)。evidence 每条带 locator 与逐字 quote。"""
    header = [str(h).strip() for h in table.get("header", [])]
    rows = table.get("rows", [])
    source = table.get("source", "")
    groups, evidence = [], []
    ncols = len(header)
    if not rows or ncols == 0:
        return groups, evidence
    rows = [list(r) for r in rows]
    numeric = [i for i in range(ncols) if col_is_numeric(rows, i)]
    if not numeric:
        return groups, evidence
    stringc = [i for i in range(ncols) if i not in numeric]
    roles = detect_roles(header)
    has = lambda i, role: role in roles.get(i, set())  # noqa: E731
    evid = 0

    def ev(claim, r, cols, kind="datum", group_label=None):
        nonlocal evid
        evid += 1
        return {"id": "ev_%03d" % evid, "claim_kind": kind,
                "claim": claim, "source_ref": os.path.basename(source),
                "locator": {"table": os.path.basename(source),
                            "row": r, "columns": [header[c] for c in cols]},
                "quote": _quote_row(rows[r], cols), "status": "confirmed",
                "basis": "text", "maps_to": [],
                "group_label": group_label, "notes": ""}

    # ---- 长表：一个分组列 + 一个数值列，且分组重复 ----
    if len(stringc) == 1 and len(numeric) == 1:
        gc, vc = stringc[0], numeric[0]
        by = {}
        row_map = {}
        for ri, r in enumerate(rows):
            g = str(_cell(r, gc)).strip() or "?"
            v = parse_float(_cell(r, vc))
            if v is not None:
                by.setdefault(g, []).append(v)
                row_map.setdefault(g, ri)
        if len(by) < len(rows) and any(len(v) > 1 for v in by.values()):
            for g, vals in by.items():
                st = stats_from_values(vals)
                if not st:
                    continue
                e = ev("%s n=%d mean=%s SD=%s" % (
                    g, st["n"], _fmt_num(st["mean"]), _fmt_num(st["sd"])),
                    row_map.get(g, 0), [gc, vc], group_label=g)
                evidence.append(e)
                groups.append({"label": g, "source_ref": e["source_ref"],
                               "locator": e["locator"], "quote": e["quote"],
                               **st})
            return groups, evidence

    # ---- 宽表 ----
    group_col = next((i for i in stringc if has(i, "group")), None)
    if group_col is None and stringc:
        group_col = stringc[0]
    if group_col is None:
        group_col = 0
    n_col = next((i for i in numeric if has(i, "n")), None)
    mean_col = next((i for i in numeric if has(i, "mean")), None)
    sd_col = next((i for i in numeric if has(i, "sd")), None)
    sem_col = next((i for i in numeric if has(i, "sem")), None)
    ci_col = next((i for i in numeric if has(i, "ci")), None)
    used = {n_col, mean_col, sd_col, sem_col, ci_col}
    value_cols = [i for i in numeric if i not in used]
    if mean_col is None and len(value_cols) == 1:
        mean_col = value_cols[0]
        value_cols = []

    for ri, r in enumerate(rows):
        label = str(_cell(r, group_col)).strip() or "?"
        n = parse_float(_cell(r, n_col)) if n_col is not None else None
        g = {"label": label, "n": int(n) if n else None,
             "source_ref": os.path.basename(source), "values": []}

        # 显式 error 列
        error_type, error = None, None
        if sd_col is not None and parse_float(_cell(r, sd_col)) is not None:
            error_type, error = "SD", parse_float(_cell(r, sd_col))
        if sem_col is not None and parse_float(_cell(r, sem_col)) is not None:
            error_type, error = "SEM", parse_float(_cell(r, sem_col))
        if ci_col is not None and parse_float(_cell(r, ci_col)) is not None:
            error_type, error = "95% CI", parse_float(_cell(r, ci_col))

        # "mean ± err" 单元格拆分
        if mean_col is not None:
            sp = split_pm(str(_cell(r, mean_col)))
            if sp:
                g["mean"], error = sp[0], sp[1]
                error_type = error_type or "SD"
            else:
                g["mean"] = parse_float(_cell(r, mean_col))

        # 原始个体值列（replicates）
        raw = []
        for vc in value_cols:
            v = parse_float(_cell(r, vc))
            if v is not None:
                raw.append(v)
        if raw:
            st = stats_from_values(raw)
            g["values"] = raw
            if g.get("mean") is None:
                g["mean"] = st["mean"]
            if error_type is None:
                error_type, error = "SD", st["sd"]
            if g.get("n") is None:
                g["n"] = st["n"]
            g["_computed"] = True

        if g.get("mean") is None:
            # 无有效数值，跳过
            continue
        g["error"] = error
        g["error_type"] = error_type or "SEM"
        # 若只给 mean+n 且无 error，标记缺失
        if g.get("error") is None:
            g["_missing_error"] = True
        cols = [c for c in (group_col, n_col, mean_col, sd_col, sem_col, ci_col)
                if c is not None] + value_cols
        e = ev("%s mean=%s%s" % (label, _fmt_num(g["mean"]),
                                 (" error=%s(%s)" % (_fmt_num(error),
                                                     g["error_type"]))
                                 if error is not None else ""),
               ri, cols, group_label=label)
        evidence.append(e)
        groups.append(g)
    return groups, evidence


# --------------------------------------------------------------------------- #
# figure_spec 组装
# --------------------------------------------------------------------------- #
PALETTE = ["#4C72B0", "#DD8452", "#55A868", "#C44E52", "#8172B2",
           "#937860", "#DA8BC3", "#8C8C8C", "#CCB974", "#64B5CD",
           "#3B6FB5", "#E0634B", "#3F8F5C", "#A03C46", "#6B5BA3"]


def build_spec(tables, case_info, work_dir=None):
    hints = case_info.get("hints", {}) or {}
    groups, evidence, sources, unc = [], [], [], []
    for t in tables:
        if t.get("note") and not t.get("rows"):
            unc.append({"item": os.path.basename(t.get("source", "")),
                        "reason": t.get("note", ""),
                        "impact": "该材料未进入图表数据",
                        "mitigation": "改用可解析格式或补充依赖"})
            continue
        gs, evs = extract_groups(t)
        if gs:
            groups.extend(gs)
            evidence.extend(evs)
            src = os.path.basename(t.get("source", ""))
            if src and not any(s["ref"] == src for s in sources):
                sources.append({"ref": src, "path": t.get("source", ""),
                                "locator": "table rows",
                                "used_for": "样本计数/均值/误差线"})

    # 去重：同一 label 合并（保守：合并 values，重算统计）
    merged = {}
    for g in groups:
        key = str(g.get("label"))
        if key in merged:
            prev = merged[key]
            prev.setdefault("values", [])
            prev["values"].extend(g.get("values", []))
            if prev.get("mean") is None and g.get("mean") is not None:
                prev["mean"] = g["mean"]
            if prev.get("error") is None and g.get("error") is not None:
                prev["error"] = g["error"]
                prev["error_type"] = g["error_type"]
            if prev.get("n") is None and g.get("n") is not None:
                prev["n"] = g["n"]
            merged[key] = prev
        else:
            merged[key] = g
    groups = list(merged.values())

    # 重新计算：有 values 但无显式统计时补齐
    for g in groups:
        if g.get("values"):
            st = stats_from_values([float(x) for x in g["values"]])
            g.setdefault("n", st["n"])
            g.setdefault("mean", st["mean"])
            if g.get("error") is None and g.get("error_type") in (None, "SD"):
                g["error"] = st["sd"]
                g["error_type"] = "SD"
            g.setdefault("_computed", True)

    if not groups and case_info.get("case_data") is not None:
        inline = table_from_obj(case_info.get("case_path", "case.json"),
                                case_info["case_data"],
                                hints.get("_case_data_key", "data"))
        for t in inline:
            gs, evs = extract_groups(t)
            groups.extend(gs)
            evidence.extend(evs)

    # 误差线类型解析优先级：case 提示 > 显式列 > 计算默认
    err_hint = str(hints.get("error_bar") or hints.get("error_type") or "").lower()
    if err_hint in ("sd", "std", "standard deviation"):
        want = "SD"
    elif err_hint in ("sem", "se", "standard error"):
        want = "SEM"
    elif err_hint in ("ci", "95%ci", "confidence interval"):
        want = "95% CI"
    else:
        want = None

    for idx, g in enumerate(groups):
        g["id"] = "g%d" % (idx + 1)
        g["color"] = PALETTE[idx % len(PALETTE)]
        # 统一误差值
        et = g.get("error_type") or "SEM"
        if want and g.get("values"):
            st = stats_from_values([float(x) for x in g["values"]])
            if want == "SD":
                g["error"], et = st["sd"], "SD"
            elif want == "SEM":
                g["error"], et = st["sem"], "SEM"
            elif want == "95% CI":
                g["error"], et = st["ci"], "95% CI"
            g["error_type"] = et
        if g.get("error") is None and g.get("values"):
            st = stats_from_values([float(x) for x in g["values"]])
            g["error"] = st["sem"]
            et = "SEM"
            g["error_type"] = et
        # 若 error 缺失但给定 n/mean，显式标 not_reported
        if g.get("error") is None:
            unc.append({"item": "group:%s" % g["label"],
                        "reason": "材料未给出误差（SD/SEM/CI）或个体值",
                        "impact": "该组误差线无法绘制",
                        "mitigation": "补充误差列或原始个体值"})

    # 重建 evidence ↔ 图元互指（按 label 对齐，兼容多表/去重）
    for e in evidence:
        lbl = e.get("group_label")
        e["maps_to"] = [g["id"] for g in groups
                        if str(g.get("label")) == str(lbl)]
    for g in groups:
        g["evidence_id"] = next(
            (e["id"] for e in evidence
             if g["id"] in (e.get("maps_to") or [])), None)

    # 图类型
    chart = str(hints.get("chart_type") or "").lower()
    if chart in ("bar", "barplot"):
        chart_type = "bar"
    elif chart in ("dot", "dotplot", "scatter"):
        chart_type = "dot"
    elif chart in ("box", "boxplot", "violin"):
        chart_type = "bar"
    else:
        has_vals = any(g.get("values") for g in groups)
        chart_type = "bar_dot" if has_vals else "bar"

    y_lo = min([g.get("mean", 0) - (g.get("error") or 0)
                for g in groups] or [0])
    y_hi = max([g.get("mean", 0) + (g.get("error") or 0)
                for g in groups] or [1])
    if chart_type in ("bar", "bar_dot"):
        y_lo = min(y_lo, 0.0)
    if y_hi <= y_lo:
        y_hi = y_lo + 1.0

    x_label = str(hints.get("x_label") or "Group")
    y_label = str(hints.get("y_label") or "Value")
    unit = str(hints.get("unit") or groups[0].get("unit") or "") if groups else ""
    title = str(hints.get("title") or case_info.get("title") or
                "Sample counts and error bars")

    spec = {
        "schema": "bio-count-plot/1.0",
        "title": title,
        "chart": {"type": chart_type,
                  "error_bar": want or _dominant_error(groups),
                  "show_counts": True,
                  "show_individual": chart_type in ("dot", "bar_dot")},
        "x": {"label": x_label, "groups": groups},
        "y": {"label": y_label, "unit": unit, "min": y_lo, "max": y_hi},
        "canvas": {"width": 1600, "height": 1000},
        "colors": PALETTE,
        "evidence_map": [e["id"] for e in evidence],
        "_sources": sources,
        "_uncertainty": unc,
    }
    return spec, evidence, sources, unc


def _dominant_error(groups):
    from collections import Counter
    c = Counter(g.get("error_type") for g in groups)
    return c.most_common(1)[0][0] if c else "SEM"


# --------------------------------------------------------------------------- #
# SVG 渲染
# --------------------------------------------------------------------------- #
def _esc(s):
    import xml.sax.saxutils as sax
    return sax.escape(str(s), {'"': "&quot;"})


def nice_ticks(lo, hi, n=6):
    if hi <= lo:
        hi = lo + 1.0
    rng = hi - lo
    step0 = rng / max(n - 1, 1)
    mag = 10 ** math.floor(math.log10(step0))
    norm = step0 / mag
    if norm < 1.5:
        step = 1
    elif norm < 3:
        step = 2
    elif norm < 7:
        step = 5
    else:
        step = 10
    step *= mag
    start = math.ceil(lo / step) * step
    ticks = []
    t = start
    while t <= hi + 1e-9 * step:
        ticks.append(round(t, 12))
        t += step
    return ticks


def _fmt_tick(x):
    if x == 0:
        return "0"
    a = abs(x)
    if a >= 10000 or a < 1e-3:
        return "%.3g" % x
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return ("%.3g" % x)


def render_svg(spec, out_path):
    W = int(spec.get("canvas", {}).get("width", 1600))
    H = int(spec.get("canvas", {}).get("height", 1000))
    groups = spec["x"]["groups"]
    chart = spec["chart"]
    y = spec["y"]
    ml, mr, mt, mb = 130, 60, 110, 150
    px, py = ml, mt
    pw, ph = W - ml - mr, H - mt - mb
    ymin, ymax = float(y["min"]), float(y["max"])
    if ymax <= ymin:
        ymax = ymin + 1.0

    def X(v):
        # 数据值 → 相对图区底边的像素偏移
        return (v - ymin) / (ymax - ymin) * ph

    n = len(groups)
    slot = pw / max(n, 1)
    barw = min(110.0, slot * 0.55)
    cw = 12.0  # error cap 半宽

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" '
                 'height="%d" viewBox="0 0 %d %d" '
                 'font-family="DejaVu Sans, Arial, sans-serif">' % (W, H, W, H))
    parts.append('<metadata>bio-count-plot v1.0; editable layered SVG</metadata>')
    parts.append('<g id="layer-background">')
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>'
                 % (W, H))
    parts.append('</g>')

    # grid + y ticks
    parts.append('<g id="layer-grid" stroke="#d9d9d9" stroke-width="1">')
    for t in nice_ticks(ymin, ymax, 6):
        yy = H - mb - X(t)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
                     % (px, yy, px + pw, yy))
    parts.append('</g>')

    # axes
    parts.append('<g id="layer-axes" stroke="#333333" stroke-width="2" '
                 'fill="#333333">')
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d"/>'
                 % (px, H - mb, px + pw, H - mb))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d"/>'
                 % (px, mt, px, H - mb))
    for t in nice_ticks(ymin, ymax, 6):
        yy = H - mb - X(t)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
                     % (px - 8, yy, px, yy))
        parts.append('<text x="%d" y="%.1f" font-size="26" '
                     'text-anchor="end" dominant-baseline="middle">%s</text>'
                     % (px - 16, yy, _esc(_fmt_tick(t))))
    parts.append('</g>')

    # plot + error bars
    parts.append('<g id="layer-plot">')
    for i, g in enumerate(groups):
        cx = px + slot * (i + 0.5)
        color = g.get("color", "#4C72B0")
        mean = float(g.get("mean") or 0)
        err = float(g.get("error") or 0)
        ymean = H - mb - X(mean)
        ybase = H - mb - X(0.0 if chart["type"] in ("bar", "bar_dot")
                           else ymin)
        if chart["type"] in ("bar", "bar_dot"):
            top = min(ymean, ybase)
            hh = abs(ybase - ymean)
            parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                         'fill="%s" fill-opacity="0.75" stroke="%s" '
                         'stroke-width="1.5" data-evidence-id="%s" '
                         'data-group="%s" data-role="bar"/>'
                         % (cx - barw / 2, top, barw, max(hh, 1.0), color,
                            color, _esc(g.get("evidence_id", "")),
                            _esc(g.get("label", ""))))
        if chart["type"] in ("dot", "bar_dot") and g.get("values"):
            vals = [float(v) for v in g["values"]]
            for j, v in enumerate(vals):
                jit = (((i * 7 + j * 13) % 11) - 5) / 5.0 * (barw * 0.22)
                vx = cx + jit
                vy = H - mb - X(v)
                parts.append('<circle cx="%.1f" cy="%.1f" r="6" fill="%s" '
                             'fill-opacity="0.85" stroke="#ffffff" '
                             'stroke-width="1" data-group="%s" data-role="dot"/>'
                             % (vx, vy, color, _esc(g.get("label", ""))))
        if chart["type"] == "dot" and mean is not None:
            parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="5"/>'
                         % (cx - barw / 2, ymean, cx + barw / 2, ymean, color))
        # error bar
        if err is not None and err >= 0:
            yup = H - mb - X(mean + err)
            ydn = H - mb - X(mean - err)
            parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="#111111" stroke-width="2.5" '
                         'data-group="%s" data-role="errorbar"/>'
                         % (cx, yup, cx, ydn, _esc(g.get("label", ""))))
            parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="#111111" stroke-width="2.5"/>'
                         % (cx - cw, yup, cx + cw, yup))
            parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="#111111" stroke-width="2.5"/>'
                         % (cx - cw, ydn, cx + cw, ydn))
    parts.append('</g>')

    # x labels + n
    parts.append('<g id="layer-labels" fill="#333333" font-size="24">')
    for i, g in enumerate(groups):
        cx = px + slot * (i + 0.5)
        label = g.get("label", "")
        if g.get("n") is not None:
            label = "%s\n(n=%d)" % (label, g["n"])
        lines = str(label).split("\n")
        for li, ln in enumerate(lines):
            parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" '
                         'dominant-baseline="middle">%s</text>'
                         % (cx, H - mb + 34 + li * 30, _esc(ln)))
    # y label (vertical)
    ylab = str(y.get("label") or "Value") + ((" (" + y.get("unit") + ")")
                                             if y.get("unit") else "")
    parts.append('<text x="28" y="%.1f" font-size="28" text-anchor="middle" '
                 'transform="rotate(-90 28 %.1f)">%s</text>'
                 % ((mt + H - mb) / 2, (mt + H - mb) / 2, _esc(ylab)))
    parts.append('</g>')

    # legend
    parts.append('<g id="layer-legend" fill="#333333" font-size="24">')
    eb = chart.get("error_bar") or "SEM"
    leg = ["Error bar: mean \u00b1 %s" % eb]
    if chart.get("show_counts"):
        leg.append("n = sample count")
    for li, txt in enumerate(leg):
        parts.append('<text x="%d" y="%d">%s</text>'
                     % (px, mt - 40 - li * 30, _esc(txt)))
    parts.append('</g>')

    # title
    parts.append('<g id="layer-title" fill="#111111" font-size="32" '
                 'font-weight="bold">')
    parts.append('<text x="%d" y="%d" text-anchor="middle">%s</text>'
                 % (W / 2, 48, _esc(spec.get("title", ""))))
    parts.append('</g>')
    parts.append('</svg>')

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


def svg_inventory(svg_path):
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(svg_path).getroot()
        layers = [g.get("id") for g in root.findall(
            ".//{http://www.w3.org/2000/svg}g")]
        texts = len(root.findall(".//{http://www.w3.org/2000/svg}text"))
        return {"layers": layers, "texts": texts,
                "size": os.path.getsize(svg_path)}
    except Exception as e:  # noqa: BLE001
        return {"layers": [], "texts": 0, "size": 0, "error": str(e)}


# --------------------------------------------------------------------------- #
# 纯 Python PNG 位图渲染（外部渲染器全部失败时的兜底）
# --------------------------------------------------------------------------- #
FONT = {
    ' ': "00000 00000 00000 00000 00000 00000 00000",
    '0': "01110 10001 10011 10101 11001 10001 01110",
    '1': "00100 01100 00100 00100 00100 00100 01110",
    '2': "01110 10001 00001 00010 00100 01000 11111",
    '3': "11111 00010 00100 00010 00001 10001 01110",
    '4': "00010 00110 01010 10010 11111 00010 00010",
    '5': "11111 10000 11110 00001 00001 10001 01110",
    '6': "00110 01000 10000 11110 10001 10001 01110",
    '7': "11111 00001 00010 00100 01000 01000 01000",
    '8': "01110 10001 10001 01110 10001 10001 01110",
    '9': "01110 10001 10001 01111 00001 00010 01100",
    'A': "01110 10001 10001 11111 10001 10001 10001",
    'B': "11110 10001 10001 11110 10001 10001 11110",
    'C': "01110 10001 10000 10000 10000 10001 01110",
    'D': "11110 10001 10001 10001 10001 10001 11110",
    'E': "11111 10000 10000 11110 10000 10000 11111",
    'F': "11111 10000 10000 11110 10000 10000 10000",
    'G': "01110 10001 10000 10111 10001 10001 01110",
    'H': "10001 10001 10001 11111 10001 10001 10001",
    'I': "01110 00100 00100 00100 00100 00100 01110",
    'J': "00111 00010 00010 00010 00010 10010 01100",
    'K': "10001 10010 10100 11000 10100 10010 10001",
    'L': "10000 10000 10000 10000 10000 10000 11111",
    'M': "10001 11011 10101 10101 10001 10001 10001",
    'N': "10001 10001 11001 10101 10011 10001 10001",
    'O': "01110 10001 10001 10001 10001 10001 01110",
    'P': "11110 10001 10001 11110 10000 10000 10000",
    'Q': "01110 10001 10001 10001 10101 10010 01101",
    'R': "11110 10001 10001 11110 10100 10010 10001",
    'S': "01111 10000 10000 01110 00001 00001 11110",
    'T': "11111 00100 00100 00100 00100 00100 00100",
    'U': "10001 10001 10001 10001 10001 10001 01110",
    'V': "10001 10001 10001 10001 10001 01010 00100",
    'W': "10001 10001 10001 10101 10101 10101 01010",
    'X': "10001 10001 01010 00100 01010 10001 10001",
    'Y': "10001 10001 01010 00100 00100 00100 00100",
    'Z': "11111 00001 00010 00100 01000 10000 11111",
    'a': "00000 00000 01110 00001 01111 10001 01111",
    'b': "10000 10000 10110 11001 10001 10001 11110",
    'c': "00000 00000 01110 10000 10000 10001 01110",
    'd': "00001 00001 01101 10011 10001 10001 01111",
    'e': "00000 00000 01110 10001 11111 10000 01110",
    'f': "00110 01001 01000 11100 01000 01000 01000",
    'g': "00000 00000 01111 10001 10001 01111 00001 01110",
    'h': "10000 10000 10110 11001 10001 10001 10001",
    'i': "00100 00000 01100 00100 00100 00100 01110",
    'j': "00010 00000 00110 00010 00010 10010 01100",
    'k': "10000 10000 10010 10100 11000 10100 10010",
    'l': "01100 00100 00100 00100 00100 00100 01110",
    'm': "00000 00000 11010 10101 10101 10101 10101",
    'n': "00000 00000 10110 11001 10001 10001 10001",
    'o': "00000 00000 01110 10001 10001 10001 01110",
    'p': "00000 00000 11110 10001 10001 11110 10000 10000",
    'q': "00000 00000 01101 10011 10001 01111 00001 00001",
    'r': "00000 00000 10110 11001 10000 10000 10000",
    's': "00000 00000 01111 10000 01110 00001 11110",
    't': "01000 01000 11100 01000 01000 01001 00110",
    'u': "00000 00000 10001 10001 10001 10011 01101",
    'v': "00000 00000 10001 10001 10001 01010 00100",
    'w': "00000 00000 10001 10001 10101 10101 01010",
    'x': "00000 00000 10001 01010 00100 01010 10001",
    'y': "00000 00000 10001 10001 10001 01111 00001 01110",
    'z': "00000 00000 11111 00010 00100 01000 11111",
    '.': "00000 00000 00000 00000 00000 00100 00100",
    ',': "00000 00000 00000 00000 00100 00100 01000",
    '-': "00000 00000 00000 01110 00000 00000 00000",
    '+': "00000 00100 00100 11111 00100 00100 00000",
    '(': "00010 00100 01000 01000 01000 00100 00010",
    ')': "01000 00100 00010 00010 00010 00100 01000",
    '/': "00001 00010 00010 00100 01000 01000 10000",
    '%': "11001 11010 00010 00100 01000 01011 10011",
    '=': "00000 00000 11111 00000 11111 00000 00000",
    ':': "00000 00100 00100 00000 00100 00100 00000",
    ';': "00000 00100 00100 00000 00100 00100 01000",
    '?': "01110 10001 00001 00010 00100 00000 00100",
    '!': "00100 00100 00100 00100 00100 00000 00100",
    "'": "00100 00100 00100 00000 00000 00000 00000",
    '"': "01010 01010 01010 00000 00000 00000 00000",
    '[': "01110 01000 01000 01000 01000 01000 01110",
    ']': "01110 00010 00010 00010 00010 00010 01110",
    '_': "00000 00000 00000 00000 00000 00000 11111",
    '\u00b7': "00000 00000 01100 01100 00000 00000 00000",
    '\u00b1': "00100 00100 11111 00100 00100 00000 11111",
    '\u00b0': "01100 10010 10010 01100 00000 00000 00000",
    '\u00d7': "00000 00000 10001 01010 00100 01010 10001",
    '\u2264': "00001 00010 00100 01000 00100 00010 00001",
    '\u2265': "10000 01000 00100 00010 00100 01000 10000",
    '\u00b5': "10001 10001 10001 10011 11101 10000 10000",
    '\u0394': "00100 01010 01010 10001 10001 10001 11111",
    '\u03b1': "00000 00000 01101 10010 10010 10010 01101",
    '\u03b2': "11110 10001 10001 11110 10001 10001 11110",
    '\u03b3': "00000 00000 10001 10001 01010 00100 00100",
}
FONT_CACHE = {}


def _glyph(ch):
    if ch not in FONT_CACHE:
        parts = FONT.get(ch, FONT.get('?', FONT[' '])).split()
        FONT_CACHE[ch] = [int(p, 2) for p in parts]
    return FONT_CACHE[ch]


def _text_w(text, scale):
    return sum((6 if ch != ' ' else 4) for ch in text) * scale


class Bitmap:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.buf = bytearray(b"\xff" * (w * h * 4))  # 白底 RGBA

    def put(self, x, y, c):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 4
            self.buf[i:i + 4] = bytes(c)

    def rect(self, x0, y0, x1, y1, c):
        for y in range(int(y0), int(y1) + 1):
            for x in range(int(x0), int(x1) + 1):
                self.put(x, y, c)

    def fill_rect(self, x0, y0, x1, y1, c):
        x0, x1 = sorted((int(x0), int(x1)))
        y0, y1 = sorted((int(y0), int(y1)))
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                self.put(x, y, c)

    def line(self, x0, y0, x1, y1, c):
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            self.put(x0, y0, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx, cy, r, c, fill=False):
        cx, cy, r = int(cx), int(cy), int(r)
        for y in range(cy - r, cy + r + 1):
            for x in range(cx - r, cx + r + 1):
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r + r:
                    self.put(x, y, c)

    def char(self, x, y, ch, c, scale):
        rows = _glyph(ch)
        for ry, row in enumerate(rows):
            for col in range(5):
                if row & (1 << (4 - col)):
                    self.fill_rect(x + col * scale, y + ry * scale,
                                   x + (col + 1) * scale - 1,
                                   y + (ry + 1) * scale - 1, c)

    def text(self, x, y, s, c, scale):
        for ch in s:
            self.char(x, y, ch, c, scale)
            x += (6 if ch != ' ' else 4) * scale

    def text_rot90(self, x, y, s, c, scale):
        # 逆时针 90°：绕 (x,y) 向上书写
        for ch in s:
            rows = _glyph(ch)
            for ry, row in enumerate(rows):
                for col in range(5):
                    if row & (1 << (4 - col)):
                        self.fill_rect(x - (col + 1) * scale + 1,
                                       y + ry * scale,
                                       x - col * scale,
                                       y + (ry + 1) * scale - 1, c)
            y += (6 if ch != ' ' else 4) * scale


def write_png(path, bmp):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        c += struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
        return c
    raw = bytearray()
    stride = bmp.w * 4
    for y in range(bmp.h):
        raw.append(0)
        raw += bmp.buf[y * stride:(y + 1) * stride]
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", bmp.w, bmp.h, 8, 6, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(sig)
        f.write(chunk(b"IHDR", ihdr))
        f.write(chunk(b"IDAT", zlib.compress(bytes(raw), 6)))
        f.write(chunk(b"IEND", b""))


def render_png_fallback(spec, out_path):
    W, H = 1400, 875
    ml, mr, mt, mb = 120, 50, 90, 130
    groups = spec["x"]["groups"]
    chart = spec["chart"]
    y = spec["y"]
    ymin, ymax = float(y["min"]), float(y["max"])
    if ymax <= ymin:
        ymax = ymin + 1.0
    pw, ph = W - ml - mr, H - mt - mb
    bmp = Bitmap(W, H)
    black = (17, 17, 17, 255)
    grey = (217, 217, 217, 255)

    def px_(v):
        return ml + (v - ymin) / (ymax - ymin) * ph

    def py_(v):
        return H - mb - (v - ymin) / (ymax - ymin) * ph

    # 网格与轴
    for t in nice_ticks(ymin, ymax, 6):
        yy = int(py_(t))
        bmp.line(ml, yy, ml + pw, yy, grey)
        bmp.text(ml - 90, yy - 4, _fmt_tick(t), black, 2)
    bmp.line(ml, H - mb, ml + pw, H - mb, black)
    bmp.line(ml, mt, ml, H - mb, black)

    n = len(groups)
    slot = pw / max(n, 1)
    barw = min(100.0, slot * 0.55)
    cw = 8.0
    for i, g in enumerate(groups):
        cx = ml + slot * (i + 0.5)
        color = tuple(int(g.get("color", "#4C72B0")[j:j + 2], 16)
                      for j in (1, 3, 5)) + (255,)
        mean = float(g.get("mean") or 0)
        err = float(g.get("error") or 0)
        ymean = py_(mean)
        ybase = py_(0.0 if chart["type"] in ("bar", "bar_dot") else ymin)
        if chart["type"] in ("bar", "bar_dot"):
            bmp.fill_rect(cx - barw / 2, min(ymean, ybase),
                          cx + barw / 2, max(ymean, ybase), color)
        if chart["type"] in ("dot", "bar_dot") and g.get("values"):
            for j, v in enumerate([float(x) for x in g["values"]]):
                jit = (((i * 7 + j * 13) % 11) - 5) / 5.0 * (barw * 0.22)
                bmp.circle(cx + jit, py_(v), 4, color, fill=True)
        if chart["type"] == "dot":
            bmp.line(cx - barw / 2, ymean, cx + barw / 2, ymean, color)
        if err >= 0:
            yup, ydn = py_(mean + err), py_(mean - err)
            bmp.line(cx, yup, cx, ydn, black)
            bmp.line(cx - cw, yup, cx + cw, yup, black)
            bmp.line(cx - cw, ydn, cx + cw, ydn, black)
        label = str(g.get("label", ""))
        if g.get("n") is not None:
            label = "%s (n=%d)" % (label, g["n"])
        lw = _text_w(label, 2)
        bmp.text(cx - lw / 2, H - mb + 16, label, black, 2)

    ylab = str(y.get("label") or "Value")
    if y.get("unit"):
        ylab += " (%s)" % y["unit"]
    bmp.text_rot90(ml - 40, (mt + H - mb) / 2 + _text_w(ylab, 2) / 2,
                   ylab, black, 2)
    title = str(spec.get("title", ""))
    bmp.text(W / 2 - _text_w(title, 3) / 2, 26, title, black, 3)
    eb = chart.get("error_bar") or "SEM"
    bmp.text(ml, mt - 50, "Error bar: mean \u00b1 %s" % eb, black, 2)
    bmp.text(ml, mt - 28, "n = sample count", black, 2)
    write_png(out_path, bmp)
    return out_path


# --------------------------------------------------------------------------- #
# 导出与校验
# --------------------------------------------------------------------------- #
def _tool_png(svg, out):
    cmds = [
        ["rsvg-convert", "-w", "1600", "-h", "1000", "-b", "#ffffff",
         "-o", out, svg],
        ["inkscape", "-z", "-w", "1600", "-h", "1000", "-b", "#ffffff",
         svg, "-o", out],
        ["magick", "-density", "150", "-background", "white", svg, out],
        ["convert", "-density", "150", "-background", "white", svg, out],
        [sys.executable, "-c",
         "import cairosvg,sys;cairosvg.svg2png(url=sys.argv[1],write_to=sys.argv[2],output_width=1600,output_height=1000,background_color='white')",
         svg, out],
    ]
    for c in cmds:
        if shutil.which(c[0]) is None:
            continue
        try:
            p = subprocess.run(c, capture_output=True, timeout=180)
            if p.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 8:
                with open(out, "rb") as f:
                    if f.read(8).startswith(b"\x89PNG"):
                        return c[0]
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def _tool_pdf(svg, out):
    cmds = [
        ["rsvg-convert", "-f", "pdf", "-o", out, svg],
        ["inkscape", "-z", svg, "-A", out],
        ["magick", "-density", "150", svg, out],
        ["convert", "-density", "150", svg, out],
    ]
    for c in cmds:
        if shutil.which(c[0]) is None:
            continue
        try:
            p = subprocess.run(c, capture_output=True, timeout=180)
            if p.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 8:
                with open(out, "rb") as f:
                    if f.read(4) == b"%PDF":
                        return c[0]
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def export_artifacts(svg_path, spec, out_dir, work_dir):
    records = []
    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")
    tool = _tool_png(svg_path, png_path)
    method = tool or "python-fallback-rasterizer"
    if not tool:
        try:
            render_png_fallback(spec, png_path)
            ok = os.path.exists(png_path) and os.path.getsize(png_path) > 8
        except Exception as e:  # noqa: BLE001
            ok = False
            method += " (failed: %s)" % e
    else:
        ok = True
    records.append({"path": "figure.png", "format": "png", "ok": ok,
                    "tool": method, "width_px": 1600, "height_px": 1000,
                    "dpi": 150, "color_space": "RGB",
                    "font_check": "embedded/rasterized" if ok else "none",
                    "note": "" if ok else "PNG 导出失败"})

    tool = _tool_pdf(svg_path, pdf_path)
    if tool:
        ok = True
        note = ""
    else:
        ok = False
        if os.path.exists(pdf_path):
            os.remove(pdf_path)
        note = "无可用 PDF 渲染器（rsvg-convert/inkscape/ImageMagick）"
    records.append({"path": "figure.pdf", "format": "pdf", "ok": ok,
                    "tool": tool or "none", "note": note})
    return records


def validate_result(result_path, output_dir):
    import xml.etree.ElementTree as ET
    issues, warnings = [], []
    r = load_json(result_path)
    if not r:
        return ["result.json 缺失或不可解析"], []
    for k in ("case_id", "status"):
        if k not in r:
            issues.append("缺少字段 %s" % k)
    for f in r.get("editable_source_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("editable_source_files 指向不存在: %s" % p)
    for f in r.get("export_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if f.get("ok") is not False and not os.path.exists(p):
            issues.append("export_files 指向不存在: %s" % p)
    # SVG 可解析
    svg = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg):
        try:
            ET.parse(svg)
        except Exception as e:  # noqa: BLE001
            issues.append("figure.svg 无法解析: %s" % e)
    else:
        warnings.append("figure.svg 未生成")
    # PNG 魔数
    png = os.path.join(output_dir, "figure.png")
    if os.path.exists(png):
        with open(png, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                issues.append("figure.png 魔数错误")
    else:
        warnings.append("figure.png 未生成")
    # 证据完整性
    for e in r.get("evidence_map", []):
        if not e.get("locator") or not e.get("quote"):
            issues.append("evidence %s 缺 locator/quote" % e.get("id", "?"))
    return issues, warnings


def make_skeleton(case_info, started_at):
    contract = case_info.get("output_contract")
    res = {
        "case_id": case_info.get("case_id") or "unknown",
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
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "早落盘 partial 骨架"}],
        "runtime": {"started_at": started_at,
                    "case_keys": list(contract_keys(contract))},
    }
    for k in contract_keys(contract):
        res[k] = None
    return res


def fulfill_contract(res, contract, artifacts):
    keys = contract_keys(contract)
    svg, png, pdf = "figure.svg", "figure.png", "figure.pdf"

    def value_for(k):
        kl = str(k).lower()
        if "svg" in kl:
            return svg
        if "png" in kl:
            return png
        if "pdf" in kl:
            return pdf
        if any(s in kl for s in ("figure", "plot", "image", "chart", "图")):
            return ["figure.svg"] + [a["path"] for a in artifacts
                                     if a.get("ok") is not False]
        return None
    for k in keys:
        v = value_for(k)
        res[k] = v if v is not None else res.get(k)
    return res


def merge_result(result_path, evidence_path, spec_path, work_dir,
                 export_records=None, case_info=None):
    res = load_json(result_path) or make_skeleton(
        case_info or {"case_id": "unknown", "output_contract": None}, now_iso())
    evidence = load_json(evidence_path) if evidence_path else []
    spec = load_json(spec_path) if spec_path else {}
    evidence = evidence or []
    spec = spec or {}
    groups = (spec.get("x") or {}).get("groups", []) or []

    res["evidence_map"] = evidence
    provenance = []
    for i, g in enumerate(groups):
        provenance.append({
            "element": g.get("id", "g%d" % (i + 1)), "kind": "group",
            "evidence_id": next((e["id"] for e in evidence
                                 if g.get("id") in (e.get("maps_to") or [])),
                                None),
            "source_ref": g.get("source_ref", ""),
            "mapping": "label=%s n=%s mean=%s error=%s" % (
                g.get("label"), g.get("n"), _fmt_num(g.get("mean")),
                _fmt_num(g.get("error"))), "version": "v1",
            "confirmed": True})
    res["provenance"] = provenance

    # sources / uncertainty 增量合并
    for s in (spec.get("_sources") or []):
        if not any(x.get("ref") == s.get("ref") for x in res["sources"]):
            res["sources"].append(s)
    for u in (spec.get("_uncertainty") or []):
        if not any(x.get("item") == u.get("item") for x in res["uncertainty"]):
            res["uncertainty"].append(u)

    editable = [{"path": "figure.svg", "kind": "svg", "layers": True,
                 "editable_text": True, "note": "分层可编辑主产物"}]
    res["editable_source_files"] = editable
    export_records = export_records or []
    res["export_files"] = [
        {"path": r["path"], "format": r["format"], "ok": r.get("ok", True),
         "tool": r.get("tool", ""), "note": r.get("note", "")}
        for r in export_records]
    ok_exports = [r for r in export_records if r.get("ok") is not False]
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}] + \
        [{"path": r["path"], "kind": r["format"]} for r in ok_exports]

    if case_info and case_info.get("output_contract"):
        res = fulfill_contract(res, case_info["output_contract"], export_records)

    res["runtime"]["finished_at"] = now_iso()
    issues, warnings = validate_result(result_path,
                                       os.path.dirname(os.path.abspath(result_path)))
    res["errors"] = list(set(res.get("errors", []) + issues))
    res["degradations"] = list(set(res.get("degradations", []) + warnings))
    if not issues and ok_exports and groups:
        res["status"] = "complete"
    elif groups and os.path.exists(os.path.join(
            os.path.dirname(os.path.abspath(result_path)), "figure.svg")):
        res["status"] = "partial"
    else:
        res["status"] = "failed"
    res["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "合并 evidence/provenance/导出记录"})
    save_json(result_path, res)
    return res
