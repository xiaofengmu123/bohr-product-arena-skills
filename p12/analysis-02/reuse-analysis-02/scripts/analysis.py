#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据读取、清洗与统计分析流水线（analysis）。

只依赖 Python 标准库（csv/json/sqlite3/xml/statistics）。把"读材料 → 建数据字典 →
清洗 → 描述统计 → 假设检验 → 效应量/CI → 图表/报告"固化为确定性步骤，
供 main.py 的 `analyze` / `build` 子命令调用，也供 Agent 逐函数调用做交叉核对。

所有数值结果都从实际数据算得；本模块不编造任何数字。读不出/不适用时返回
dict 并带 method/note 字段说明，由上层写入 uncertainties。
"""

from __future__ import annotations

import csv
import io
import json
import math
import sqlite3
from pathlib import Path

import statlib as S

MISSING_TOKENS = {"", "na", "nan", "null", "none", "n/a", "?", "-", "--", "missing", "n.d.", "nd"}


def read_bytes(path: Path) -> str:
    """utf-8-sig 优先，失败降级 latin-1（尽量不因编码崩溃）。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def load_json(path: Path):
    """容错读 JSON。返回 (obj, err)。"""
    try:
        return json.loads(read_bytes(path)), ""
    except (ValueError, OSError) as exc:
        return None, f"{exc.__class__.__name__}: {exc}"


def sniff_delimiter(text: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",\t;|")
        return dialect.delimiter
    except csv.Error:
        first = text.split("\n", 1)[0]
        for ch in ("\t", ";", "|", ","):
            if first.count(ch) > 0:
                return ch
        return ","


def read_table(path: Path) -> dict:
    """读 CSV/TSV/定界文本。返回 {headers, rows, path, n_rows, n_cols, error}。

    rows 为 dict 列表（按表头）；空单元格与常见缺失标记统一保留为 None。
    """
    try:
        text = read_bytes(path)
        delim = sniff_delimiter(text)
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        raw = [r for r in reader if r and any(c.strip() != "" for c in r)]
        if not raw:
            return {"headers": [], "rows": [], "path": str(path), "error": "empty file"}
        headers = [h.strip() or f"col_{i + 1}" for i, h in enumerate(raw[0])]
        rows = []
        for line in raw[1:]:
            rec = {}
            for i, h in enumerate(headers):
                val = line[i].strip() if i < len(line) else ""
                rec[h] = None if val.lower() in MISSING_TOKENS else val
            rows.append(rec)
        return {"headers": headers, "rows": rows, "path": str(path),
                "n_rows": len(rows), "n_cols": len(headers), "delimiter": delim, "error": None}
    except (OSError, UnicodeError, csv.Error) as exc:
        return {"headers": [], "rows": [], "path": str(path), "error": f"{exc.__class__.__name__}: {exc}"}


def read_sqlite(path: Path) -> dict:
    """读 SQLite 数据库，返回 {tables: {name: {headers, rows}}}。"""
    result = {"tables": {}, "path": str(path), "error": None}
    try:
        conn = sqlite3.connect(str(path))
        cur = conn.cursor()
        names = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for name in names:
            try:
                cur.execute(f'SELECT * FROM "{name}"')
                headers = [d[0] for d in cur.description]
                rows = []
                for row in cur.fetchall():
                    rec = {}
                    for h, v in zip(headers, row):
                        if v is None:
                            rec[h] = None
                        elif isinstance(v, (int, float)):
                            rec[h] = v
                        else:
                            s = str(v).strip()
                            rec[h] = None if s.lower() in MISSING_TOKENS else s
                    rows.append(rec)
                result["tables"][name] = {"headers": headers, "rows": rows,
                                          "n_rows": len(rows), "n_cols": len(headers)}
            except sqlite3.Error as exc:
                result["tables"][name] = {"headers": [], "rows": [], "error": str(exc)}
        conn.close()
    except sqlite3.Error as exc:
        result["error"] = f"{exc.__class__.__name__}: {exc}"
    return result


def _try_float(v) -> bool:
    if v is None:
        return False
    if isinstance(v, (int, float)):
        return True
    if not isinstance(v, str):
        return False
    try:
        float(v.replace(",", ""))
        return True
    except (ValueError, AttributeError):
        return False


def infer_column(rows, header) -> dict:
    """推断列类型与缺失/唯一值概况。"""
    vals = [r.get(header) for r in rows]
    n = len(vals)
    present = [v for v in vals if v is not None]
    missing = n - len(present)
    numeric_count = sum(1 for v in present if _try_float(v))
    numeric = numeric_count > 0 and numeric_count == len(present)
    if numeric:
        nums = [float(v) if not isinstance(v, (int, float)) else float(v) for v in present]
        uniq = len(set(nums))
        return {"header": header, "type": "numeric", "n": n, "present": len(present),
                "missing": missing, "unique": uniq, "n_unique": uniq}
    uniq = len(set(present))
    return {"header": header, "type": "categorical", "n": n, "present": len(present),
            "missing": missing, "unique": uniq, "n_unique": uniq,
            "levels": sorted({str(v) for v in present})[:50] if present else []}


def numeric_values(rows, header):
    """返回该列可解析为 float 的值列表（跳过缺失/非数值）。"""
    out = []
    for r in rows:
        v = r.get(header)
        if v is None:
            continue
        try:
            out.append(float(v) if not isinstance(v, (int, float)) else float(v))
        except (ValueError, TypeError):
            continue
    return out


def outlier_iqr(values, k: float = 1.5) -> dict:
    """基于 IQR 的异常值识别（报告，不删除）。"""
    srt = sorted(values)
    q1 = S.quantile(srt, 0.25)
    q3 = S.quantile(srt, 0.75)
    iqr = q3 - q1
    lo = q1 - k * iqr
    hi = q3 + k * iqr
    flags = [i for i, v in enumerate(values) if v < lo or v > hi]
    return {"q1": q1, "q3": q3, "iqr": iqr, "lower": lo, "upper": hi,
            "n_outliers": len(flags), "outlier_indices": flags, "k": k,
            "method": "IQR 1.5 规则（识别，不自动删除）"}


def clean_table(table: dict, duplicate_subset=None) -> dict:
    """清洗一张表：记录缺失/重复/异常，返回清洗后 rows 与质量报告。

    原则：不静默删除。缺失不做默认填充；重复记录给出数量与保留规则；
    异常值只标记不删除。所有动作记入报告，供 Agent 决策后写入 change_log。
    """
    headers = table.get("headers", [])
    rows = table.get("rows", [])
    report = {"table": table.get("path"), "n_raw_rows": len(rows),
              "n_raw_cols": len(headers), "missing": {}, "duplicates": {},
              "outliers": {}, "columns": {}, "actions": []}
    if not headers or not rows:
        report["error"] = "empty table"
        return {"rows": [], "headers": headers, "report": report}

    # 列概况与缺失
    for h in headers:
        info = infer_column(rows, h)
        report["columns"][h] = info
        if info["missing"]:
            report["missing"][h] = info["missing"]

    # 重复记录（按全部列）
    seen = {}
    dup_indices = []
    for i, r in enumerate(rows):
        key = json.dumps([r.get(h) for h in headers], ensure_ascii=False, default=str)
        if key in seen:
            dup_indices.append(i)
        else:
            seen[key] = i
    report["duplicates"] = {"n_duplicates": len(dup_indices),
                            "indices": dup_indices[:200],
                            "method": "整行完全一致视为重复，保留首条"}
    if dup_indices:
        report["actions"].append(f"detected {len(dup_indices)} duplicate rows (first kept)")

    # 异常值（数值列）
    for h in headers:
        info = report["columns"][h]
        if info["type"] != "numeric":
            continue
        vals = numeric_values(rows, h)
        if len(vals) >= 4:
            report["outliers"][h] = outlier_iqr(vals)
            if report["outliers"][h]["n_outliers"]:
                report["actions"].append(
                    f"{h}: {report['outliers'][h]['n_outliers']} IQR outliers flagged (kept)")

    # 去重后的行（保留首条）
    clean_rows = [rows[i] for i in sorted(set(range(len(rows))) - set(dup_indices))]
    report["n_clean_rows"] = len(clean_rows)
    return {"rows": clean_rows, "headers": headers, "report": report}


def describe_table(table: dict) -> dict:
    """对表内所有数值列计算描述统计 + 正态性近似。"""
    headers = table.get("headers", [])
    rows = table.get("rows", [])
    out = {"table": table.get("path"), "numeric_columns": {}}
    for h in headers:
        info = infer_column(rows, h)
        if info["type"] != "numeric":
            continue
        vals = numeric_values(rows, h)
        if not vals:
            continue
        desc = S.describe(vals)
        desc["normal"] = S.shapiro_francia(vals) if len(vals) >= 3 else None
        desc["outliers"] = outlier_iqr(vals) if len(vals) >= 4 else None
        desc["ci_mean"] = S.mean_ci(vals) if len(vals) >= 2 else None
        out["numeric_columns"][h] = desc
    return out


def group_comparison(rows, numeric_col, group_col, groups_order=None) -> dict:
    """按 group_col 分组，比较 numeric_col。

    2 组 → Welch t + Mann-Whitney + Cohen's d + 均值差 CI + 方差齐性；
    >=3 组 → ANOVA + Kruskal-Wallis + eta^2；并做组内描述统计。
    """
    groups = {}
    for r in rows:
        g = r.get(group_col)
        if g is None:
            continue
        g = str(g)
        groups.setdefault(g, []).append(r)
    order = groups_order or sorted(groups.keys())
    groups = {g: groups[g] for g in order if g in groups}
    if len(groups) < 2:
        return {"error": "分组水平不足 2，无法比较", "groups": order}
    summaries = {}
    for g, recs in groups.items():
        vals = numeric_values(recs, numeric_col)
        summaries[g] = S.describe(vals) if vals else {"n": 0}
    out = {"numeric_col": numeric_col, "group_col": group_col,
           "groups": list(groups.keys()), "summaries": summaries, "n_groups": len(groups)}

    # 方差齐性（对参与组）
    vals_by_group = [numeric_values(recs, numeric_col) for recs in groups.values()]
    vals_by_group = [v for v in vals_by_group if len(v) >= 2]
    if len(vals_by_group) >= 2:
        out["levene"] = S.levene_brown_forsythe(*vals_by_group)

    if len(groups) == 2:
        gkeys = list(groups.keys())
        a = numeric_values(groups[gkeys[0]], numeric_col)
        b = numeric_values(groups[gkeys[1]], numeric_col)
        if len(a) >= 2 and len(b) >= 2:
            out["welch_ttest"] = S.ttest_ind(a, b, welch=True)
            out["student_ttest"] = S.ttest_ind(a, b, welch=False)
            out["mannwhitney"] = S.mannwhitney_u(a, b)
            out["cohens_d"] = S.cohens_d(a, b)
            out["glass_delta"] = S.glass_delta(a, b)
            out["diff_ci"] = S.diff_ci(a, b)
            out["direction"] = f"{gkeys[0]} - {gkeys[1]}"
    else:
        out["anova"] = S.anova_oneway(*vals_by_group)
        out["kruskal_wallis"] = S.kruskal_wallis(*vals_by_group)
    return out


def correlation(rows, col_x, col_y) -> dict:
    """两数值列相关（Pearson + Spearman），按行成对（缺失成对删除）。"""
    x, y = [], []
    for r in rows:
        vx, vy = r.get(col_x), r.get(col_y)
        if vx is None or vy is None:
            continue
        try:
            x.append(float(vx))
            y.append(float(vy))
        except (ValueError, TypeError):
            continue
    if len(x) < 3:
        return {"error": "成对观测不足 3", "n": len(x)}
    return {"x": col_x, "y": col_y, "n": len(x),
            "pearson": S.pearson_r(x, y), "spearman": S.spearman_r(x, y)}


def boxplot_svg(groups: dict, title: str = "", unit: str = "") -> str:
    """确定性分组箱线图 SVG（min/Q1/median/Q3/max + 异常点）。

    groups: {组名: 数值列表}。纯文本 <text>，可编辑，无需外部库。
    """
    import xml.etree.ElementTree as ET
    from xml.dom import minidom

    names = list(groups.keys())
    data = [sorted(float(v) for v in groups[g]) for g in names]
    W = max(240, 90 * len(names) + 80)
    H = 360
    plot_l, plot_r, plot_t, plot_b = 70, W - 30, 30, 300
    allv = [v for d in data for v in d]
    vmin = min(allv) if allv else 0.0
    vmax = max(allv) if allv else 1.0
    if vmax == vmin:
        vmax = vmin + 1.0
    pad = (vmax - vmin) * 0.05
    vmin, vmax = vmin - pad, vmax + pad

    def y(v):
        return plot_b - (v - vmin) / (vmax - vmin) * (plot_b - plot_t)

    svg = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg",
                             "width": str(W), "height": str(H),
                             "viewBox": f"0 0 {W} {H}"})
    ET.SubElement(svg, "rect", {"x": "0", "y": "0", "width": str(W), "height": str(H),
                                "fill": "white"})
    ET.SubElement(svg, "text", {"x": str(W / 2), "y": "20", "text-anchor": "middle",
                                "font-size": "14", "font-family": "sans-serif"}).text = title
    for t in range(5):
        yy = plot_t + (plot_b - plot_t) * t / 4
        val = vmax - (vmax - vmin) * t / 4
        ET.SubElement(svg, "line", {"x1": str(plot_l), "y1": f"{yy:.1f}",
                                    "x2": str(plot_r), "y2": f"{yy:.1f}",
                                    "stroke": "#ddd", "stroke-width": "1"})
        ET.SubElement(svg, "text", {"x": str(plot_l - 6), "y": f"{yy + 4:.1f}",
                                    "text-anchor": "end", "font-size": "10",
                                    "font-family": "sans-serif"}).text = f"{val:.3g}"
    slot = (plot_r - plot_l) / len(names)
    for i, (name, d) in enumerate(zip(names, data)):
        cx = plot_l + slot * (i + 0.5)
        bw = slot * 0.5
        q1 = S.quantile(d, 0.25)
        med = S.quantile(d, 0.5)
        q3 = S.quantile(d, 0.75)
        iqr = q3 - q1
        whisk_lo = min(d)
        whisk_hi = max(d)
        ET.SubElement(svg, "line", {"x1": f"{cx - bw / 2:.1f}", "y1": f"{y(q1):.1f}",
                                    "x2": f"{cx + bw / 2:.1f}", "y2": f"{y(q1):.1f}",
                                    "stroke": "#333", "stroke-width": "1.5"})
        ET.SubElement(svg, "line", {"x1": f"{cx - bw / 2:.1f}", "y1": f"{y(q3):.1f}",
                                    "x2": f"{cx + bw / 2:.1f}", "y2": f"{y(q3):.1f}",
                                    "stroke": "#333", "stroke-width": "1.5"})
        ET.SubElement(svg, "rect", {"x": f"{cx - bw / 2:.1f}", "y": f"{y(q3):.1f}",
                                    "width": f"{bw:.1f}", "height": f"{y(q1) - y(q3):.1f}",
                                    "fill": "none", "stroke": "#333", "stroke-width": "1.5"})
        ET.SubElement(svg, "line", {"x1": f"{cx:.1f}", "y1": f"{y(med):.1f}",
                                    "x2": f"{cx + bw:.1f}", "y2": f"{y(med):.1f}",
                                    "stroke": "#c00", "stroke-width": "2"})
        ET.SubElement(svg, "line", {"x1": f"{cx:.1f}", "y1": f"{y(whisk_hi):.1f}",
                                    "x2": f"{cx:.1f}", "y2": f"{y(q3):.1f}",
                                    "stroke": "#333", "stroke-width": "1"})
        ET.SubElement(svg, "line", {"x1": f"{cx:.1f}", "y1": f"{y(q1):.1f}",
                                    "x2": f"{cx:.1f}", "y2": f"{y(whisk_lo):.1f}",
                                    "stroke": "#333", "stroke-width": "1"})
        ET.SubElement(svg, "text", {"x": f"{cx:.1f}", "y": str(H - 14), "text-anchor": "middle",
                                    "font-size": "11", "font-family": "sans-serif"}).text = name
    if unit:
        ET.SubElement(svg, "text", {"x": "14", "y": str(plot_t), "font-size": "10",
                                    "font-family": "sans-serif"}).text = f"unit: {unit}"
    rough = ET.tostring(svg, encoding="unicode")
    try:
        return minidom.parseString(rough).toprettyxml(indent="  ")
    except Exception:
        return rough


def write_csv(path: Path, headers, rows) -> bool:
    """写 UTF-8 CSV（BOM，便于 Excel 打开）。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(headers)
            for r in rows:
                w.writerow(["" if r.get(h) is None else r.get(h) for h in headers])
        return True
    except OSError:
        return False


def discover_tables(input_root: Path) -> list:
    """发现输入目录中所有可读表格数据文件（含 SQLite 内嵌表）。"""
    found = []
    exts = {".csv": "csv", ".tsv": "csv", ".txt": "csv", ".tab": "csv",
            ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db": "sqlite"}
    for p in sorted(input_root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        try:
            if p.stat().st_size > 2_000_000:
                found.append({"path": str(p), "kind": exts[p.suffix.lower()],
                              "skipped": "size>2MB"})
                continue
            if exts[p.suffix.lower()] == "sqlite":
                db = read_sqlite(p)
                for name, t in db.get("tables", {}).items():
                    t = dict(t)
                    t["path"] = f"{p}::table:{name}"
                    t["kind"] = "sqlite"
                    found.append(t)
            else:
                t = read_table(p)
                t["kind"] = "csv"
                found.append(t)
        except OSError as exc:
            found.append({"path": str(p), "kind": exts[p.suffix.lower()],
                          "error": str(exc)})
    return found
