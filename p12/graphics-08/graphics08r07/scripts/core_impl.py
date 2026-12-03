#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 生物实验样本计数与误差线绘图 Skill 的实现层（鲁棒性强化版）。

设计目标：在保持「材料 → 中间表示 → 图稿 → 导出 → result.json」完整链路的前提下，
把**空输入、坏 JSON、坏编码、缺参数、超大文件、缺渲染器**等故障当作一等公民处理。
任何单点故障都不允许让进程崩溃，且必须把发生了什么、降级到了哪一级、如何恢复，
如实写入 result.json 的 robustness / degradations / uncertainty。

本文件只依赖 Python 标准库。外部渲染器（rsvg-convert / inkscape / chromium）
通过 subprocess 探测调用，缺失时如实降级，绝不伪造 PNG/PDF。

与本任务参考实现的关键取舍差异：
  1. 所有 I/O 都走「Outcome 字典」：返回 ok / error / recovery / truncated，
     坏 JSON 不再悄悄返回 None，而是保留解析错误行号与列号。
  2. 资源护栏集中成 GUARDRAILS 字典（文件字节、材料数、行数、单元格数、
     单元格字符数、子进程超时），每次触发都记录「实际值 vs 上限」。
  3. 形式化降级阶梯 degradation_level 0–4（full/minor/partial/minimal/blocked），
     由输入事实自动判定，并映射到 result.json 的 status。
  4. 超大文本文件做「前缀解析」而非整体跳过：读取前 max_file_bytes 字节并记录
     截断，CSV 末行不完整时丢弃，尽量保留可用数据。
  5. 原子写盘 + 写盘失败多级回退（输出目录不可写时改写工作目录），并保留
     最终 result.json 的内存态作为兜底。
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
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)

DEFAULT_PALETTE = [
    "#1f77b4", "#d62728", "#2ca02c", "#9467bd",
    "#ff7f0e", "#17becf", "#8c564b", "#e377c2",
]

SVG_NS = "http://www.w3.org/2000/svg"

STATUS_VALUES = {
    "complete", "partial", "failed", "insufficient_evidence", "input_error",
}

# ---------------------------------------------------------------------------
# 资源护栏：所有上限集中于此，触发时记录「实际值 vs 上限」
# ---------------------------------------------------------------------------
GUARDRAILS = {
    "max_file_bytes": 2 * 1024 * 1024,   # 单文件读取上限（前缀解析）
    "max_materials": 64,                 # 材料文件数上限
    "max_rows": 5000,                    # 表内数据行数上限
    "max_cells_per_row": 200,            # 单行列数上限
    "max_cell_chars": 2000,              # 单单元格字符数上限
    "max_text_preview": 240,             # 不可解析文本的预览长度
    "subprocess_timeout": 180,           # 外部渲染器超时（秒）
    "max_json_depth": 24,                # 内嵌 JSON 递归深度上限
}

DEGRADATION_LEVELS = {
    0: "full",       # 数据、误差、n 齐全，导出成功
    1: "minor",      # 数据齐全但误差语义需人工确认（如 error 类型未标明）
    2: "partial",    # 有数据但缺误差列或 n 列
    3: "minimal",    # 有输入但未解析出可用数据表
    4: "blocked",    # 无输入或输入目录不可读
}


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# 安全 I/O：所有读取/写入均返回 Outcome 字典，永不抛异常
# ---------------------------------------------------------------------------

def read_bytes_safe(path, max_bytes=None):
    """读取文件前 max_bytes 字节。返回 {ok, data, size, truncated, error}。"""
    cap = max_bytes if max_bytes is not None else GUARDRAILS["max_file_bytes"]
    out = {"ok": False, "data": None, "size": None, "truncated": False,
           "error": None, "recovery": []}
    try:
        st = os.stat(path)
    except OSError as exc:
        out["error"] = "无法 stat: %s" % exc
        return out
    if not os.path.isfile(path):
        out["size"] = st.st_size
        out["error"] = "不是常规文件（可能为目录或特殊文件）"
        return out
    size = st.st_size
    truncated = size > cap
    read_n = cap if truncated else size
    try:
        with open(path, "rb") as fh:
            data = fh.read(read_n)
    except OSError as exc:
        out["size"] = size
        out["truncated"] = truncated
        out["error"] = "读取失败: %s" % exc
        return out
    if truncated:
        out["recovery"].append("文件 %d 字节超过上限 %d，仅读取前缀 %d 字节" % (size, cap, cap))
    out.update({"ok": True, "data": data, "size": size, "truncated": truncated})
    return out


def decode_bytes_safe(raw):
    """按编码优先级容错解码。返回 {ok, text, encoding, error, recovery}。"""
    out = {"ok": False, "text": None, "encoding": None, "error": None, "recovery": []}
    if raw is None:
        out["error"] = "无字节数据"
        return out
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            text = raw.decode(enc)
            out.update({"ok": True, "text": text, "encoding": enc})
            if enc not in ("utf-8-sig", "utf-8"):
                out["recovery"].append("回退编码 %s 解码" % enc)
            return out
        except (UnicodeDecodeError, ValueError):
            continue
    text = raw.decode("utf-8", "replace")
    out.update({"ok": True, "text": text, "encoding": "utf-8-replace"})
    out["recovery"].append("utf-8 替换解码，部分字符可能失真")
    return out


def read_text_safe(path, max_bytes=None):
    """读取文本。返回 {ok, text, encoding, size, truncated, error, recovery}。"""
    raw = read_bytes_safe(path, max_bytes)
    if not raw["ok"]:
        return {"ok": False, "text": None, "encoding": None,
                "size": raw["size"], "truncated": raw["truncated"],
                "error": raw["error"], "recovery": raw["recovery"]}
    dec = decode_bytes_safe(raw["data"])
    return {"ok": dec["ok"], "text": dec["text"], "encoding": dec["encoding"],
            "size": raw["size"], "truncated": raw["truncated"],
            "error": dec["error"], "recovery": raw["recovery"] + dec["recovery"]}


def read_json_safe(path, max_bytes=None):
    """读取 JSON。返回 {ok, data, encoding, size, truncated, parse_error, error}。"""
    txt = read_text_safe(path, max_bytes)
    base = {"ok": False, "data": None, "encoding": txt.get("encoding"),
            "size": txt.get("size"), "truncated": txt.get("truncated"),
            "parse_error": None, "error": txt.get("error")}
    if not txt["ok"]:
        return base
    text = txt["text"].lstrip("\ufeff")
    try:
        data = json.loads(text)
        base.update({"ok": True, "data": data, "error": None})
        return base
    except (json.JSONDecodeError, ValueError) as exc:
        base["parse_error"] = "%s (第 %s 行第 %s 列)" % (
            getattr(exc, "msg", str(exc)),
            getattr(exc, "lineno", "?"),
            getattr(exc, "colno", "?"))
        base["error"] = "JSON 解析失败"
        return base


def ensure_dir_safe(path):
    try:
        os.makedirs(path, exist_ok=True)
        return {"ok": True, "path": path, "error": None}
    except OSError as exc:
        return {"ok": False, "path": path, "error": "创建目录失败: %s" % exc}


def probe_writable(dir_path):
    """在目录内写入并删除探测文件，判断是否可写。返回 (bool, reason)。"""
    ensure_dir_safe(dir_path)
    probe = os.path.join(dir_path, ".probe_%d" % os.getpid())
    try:
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True, None
    except OSError as exc:
        return False, str(exc)


def write_text_atomic(path, text):
    """原子写文本：临时文件 + os.replace + fsync。返回 Outcome。"""
    out = {"ok": False, "path": path, "error": None}
    try:
        parent = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(parent, exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        out.update({"ok": True})
        return out
    except OSError as exc:
        out["error"] = "写盘失败: %s" % exc
        for tmp in ("%s.%d.tmp" % (path, os.getpid()),):
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
        return out


def write_json_atomic(path, obj):
    return write_text_atomic(
        path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def write_json_failsafe(path, obj, fallback_dir=None):
    """写 result.json，输出目录不可写时回退到 fallback_dir。返回实际落盘路径。"""
    res = write_json_atomic(path, obj)
    if res["ok"]:
        return res
    if fallback_dir:
        alt = os.path.join(fallback_dir, os.path.basename(path))
        res2 = write_json_atomic(alt, obj)
        if res2["ok"]:
            res2["fallback_from"] = path
            return res2
        res["fallback_attempt"] = alt
        res["fallback_error"] = res2.get("error")
    return res


# ---------------------------------------------------------------------------
# 输入发现（目录扫描加固：深度限制、条目上限、去重）
# ---------------------------------------------------------------------------

def list_dir_safe(path, max_entries=1000):
    try:
        entries = sorted(os.listdir(path))
    except OSError as exc:
        return {"ok": False, "entries": [], "error": "无法列出目录: %s" % exc,
                "truncated": False}
    truncated = len(entries) > max_entries
    if truncated:
        entries = entries[:max_entries]
    return {"ok": True, "entries": entries, "error": None, "truncated": truncated}


def _dedup_paths(items):
    seen, uniq = set(), []
    for it in items:
        key = os.path.normcase(os.path.abspath(it))
        if key not in seen:
            seen.add(key)
            uniq.append(it)
    return uniq


def discover_inputs(input_dir):
    """发现 case.json / task.md / 材料文件。返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名；递归一层子目录；材料数量与目录条目均受护栏约束。
    """
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在或不可读: %s" % input_dir]
    listing = list_dir_safe(input_dir, GUARDRAILS["max_materials"] * 4)
    if not listing["ok"]:
        return None, None, [], [listing["error"]]
    if listing.get("truncated"):
        warnings.append("输入目录条目过多，仅扫描前 %d 项" % len(listing["entries"]))
    for name in listing["entries"]:
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            sub = list_dir_safe(full, GUARDRAILS["max_materials"])
            if sub["ok"]:
                for sname in sub["entries"]:
                    sp = os.path.join(full, sname)
                    if os.path.isfile(sp):
                        materials.append(sp)
            continue
        low = name.lower()
        if low == "case.json":
            case_path = full
        elif low == "task.md":
            task_path = full
        elif low.endswith(".json") and case_path is None and "case" in low:
            case_path = full
        else:
            materials.append(full)
    materials = _dedup_paths(materials)
    if len(materials) > GUARDRAILS["max_materials"]:
        warnings.append("材料文件数 %d 超过上限 %d，仅处理前 %d 个"
                        % (len(materials), GUARDRAILS["max_materials"],
                           GUARDRAILS["max_materials"]))
        materials = materials[:GUARDRAILS["max_materials"]]

    # case.json 可能显式给出材料路径
    if case_path:
        case_out = read_json_safe(case_path)
        case = case_out.get("data") if case_out.get("ok") else None
        if isinstance(case, dict):
            for key in ("materials", "files", "inputs", "data_files"):
                val = case.get(key)
                if isinstance(val, list):
                    for it in val:
                        if isinstance(it, str):
                            p = it if os.path.isabs(it) else os.path.join(input_dir, it)
                            if os.path.isfile(p):
                                materials.append(p)
                        elif isinstance(it, dict) and isinstance(it.get("path"), str):
                            p = it["path"] if os.path.isabs(it["path"]) \
                                else os.path.join(input_dir, it["path"])
                            if os.path.isfile(p):
                                materials.append(p)
    materials = _dedup_paths(materials)
    return case_path, task_path, materials, warnings


def read_case_summary(case_path, task_path):
    """读取 case.json / task.md，抽取 case_id、output_contract、标题与输入故障。"""
    summary = {
        "case_id": "unknown", "case_keys": [], "output_contract": None,
        "task_title": "", "warnings": [],
        "case_json_ok": None, "case_parse_error": None,
    }
    if case_path and os.path.isfile(case_path):
        case_out = read_json_safe(case_path)
        summary["case_json_ok"] = case_out.get("ok")
        summary["case_parse_error"] = case_out.get("parse_error")
        case = case_out.get("data") if case_out.get("ok") else None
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
        elif not case_out.get("ok"):
            summary["warnings"].append(
                "case.json 解析失败: %s" % case_out.get("parse_error") or case_out.get("error"))
    if task_path and os.path.isfile(task_path):
        txt = read_text_safe(task_path)
        text = txt.get("text") or ""
        if text:
            m = re.search(r"#\s*(.+)", text)
            if m and not summary["task_title"]:
                summary["task_title"] = m.group(1).strip()
            if summary["case_id"] == "unknown":
                m2 = re.search(r"challenge[-_ ]id[：:\s]*([A-Za-z0-9\-_]+)", text, re.I)
                if m2:
                    summary["case_id"] = m2.group(1)
    return summary


# ---------------------------------------------------------------------------
# 表格解析（CSV / TSV / 文本表格 / JSON，护栏截断）
# ---------------------------------------------------------------------------

def _looks_like_header(cells):
    if not cells:
        return False
    numeric = 0
    for c in cells:
        if c in ("", None):
            continue
        try:
            float(str(c).strip().replace(",", ""))
            numeric += 1
        except ValueError:
            pass
    return numeric <= max(1, len(cells) // 2)


def parse_delimited(text):
    """确定性探测分隔符并解析，返回 (rows, delimiter) 或 (None, None)。"""
    sample = text[:20000]
    scored = []
    for d in (",", "\t", ";"):
        lines = [ln for ln in sample.splitlines()[:100] if ln.strip()]
        if not lines:
            continue
        counts = [ln.count(d) for ln in lines]
        nz = sum(1 for c in counts if c > 0)
        if nz == 0:
            continue
        cols = sorted({c for c in counts if c > 0})
        spread = max(cols) - min(cols)
        scored.append((nz / len(lines), -spread, d))
    if not scored:
        return None, None
    scored.sort(reverse=True)
    delim = scored[0][2]
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    return rows, delim


def parse_text_table(text):
    """解析竖线或空白分隔的文本表格。返回 (rows, delimiter) 或 (None, None)。"""
    lines = [ln.rstrip("\r\n") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return None, None
    if any("|" in ln for ln in lines[:3]):
        rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines]
        return rows, "|"
    rows = [re.split(r"\s{2,}|\t+", ln.strip()) for ln in lines]
    if any(len(r) < 2 for r in rows):
        rows = [ln.split() for ln in lines]
    return rows, "ws"


def normalize_json_rows(obj, depth=0):
    """把常见 JSON 结构归一化为 (header, rows)。rows 为 list[dict] 或 list[list]。"""
    if depth > GUARDRAILS["max_json_depth"]:
        return None, []
    if isinstance(obj, list):
        items = obj
        header = sorted({k for it in items if isinstance(it, dict)
                         for k in it.keys()})
        return header, [it if isinstance(it, dict) else {} for it in items]
    if isinstance(obj, dict):
        if isinstance(obj.get("columns"), list) and isinstance(obj.get("data"), list):
            cols = [str(c) for c in obj["columns"]]
            rows = []
            for rec in obj["data"]:
                if isinstance(rec, list):
                    rows.append({cols[i]: rec[i]
                                 for i in range(min(len(cols), len(rec)))})
                elif isinstance(rec, dict):
                    rows.append(rec)
            return cols, rows
        for key in ("data", "rows", "values", "records", "items"):
            val = obj.get(key)
            if isinstance(val, list):
                return normalize_json_rows(val, depth + 1)
        if isinstance(obj.get("table"), dict):
            return normalize_json_rows(obj["table"], depth + 1)
        return sorted(obj.keys()), [obj]
    return None, []


def apply_row_guardrails(rows, header_len=None, warnings=None):
    """对行数/列数/单元格字符数做截断，返回 (rows, warnings)。"""
    if warnings is None:
        warnings = []
    if len(rows) > GUARDRAILS["max_rows"]:
        warnings.append("数据行 %d 超过上限 %d，截断保留前 %d 行"
                        % (len(rows), GUARDRAILS["max_rows"], GUARDRAILS["max_rows"]))
        rows = rows[:GUARDRAILS["max_rows"]]
    capped = []
    for r in rows:
        if isinstance(r, dict):
            keys = list(r.keys())
            if len(keys) > GUARDRAILS["max_cells_per_row"]:
                keys = keys[:GUARDRAILS["max_cells_per_row"]]
            capped.append({k: (str(r[k])[:GUARDRAILS["max_cell_chars"]]
                               if r[k] is not None else "")
                           for k in keys})
        else:
            r = list(r)
            if len(r) > GUARDRAILS["max_cells_per_row"]:
                r = r[:GUARDRAILS["max_cells_per_row"]]
            capped.append([(str(c)[:GUARDRAILS["max_cell_chars"]] if c is not None else "")
                           for c in r])
    return capped, warnings


def parse_table_safe(path):
    """把单个材料文件解析为表格（护栏截断）。返回 dict，含 warnings。"""
    txt = read_text_safe(path)
    if not txt["ok"]:
        return {"path": path, "kind": "unreadable", "header": None, "rows": [],
                "warnings": [txt["error"]], "truncated": txt.get("truncated"),
                "size": txt.get("size")}
    warnings = list(txt.get("recovery") or [])
    if txt.get("truncated"):
        warnings.append("文件 %d 字节超过上限 %d，仅解析前缀"
                        % (txt["size"], GUARDRAILS["max_file_bytes"]))
    text = (txt["text"] or "").lstrip("\ufeff").strip()
    if not text:
        return {"path": path, "kind": "empty", "header": None, "rows": [],
                "warnings": warnings + ["文件为空"], "truncated": txt.get("truncated"),
                "size": txt.get("size")}

    stripped = text.lstrip("\ufeff").strip()
    if stripped.startswith("{") or stripped.startswith("["):
        jout = read_json_safe(path)
        if not jout["ok"]:
            return {"path": path, "kind": "json_error", "header": None, "rows": [],
                    "warnings": warnings + [jout.get("parse_error") or jout.get("error")],
                    "truncated": txt.get("truncated"), "size": txt.get("size")}
        header, rows = normalize_json_rows(jout["data"])
        rows, warnings = apply_row_guardrails(rows, len(header or []), warnings)
        return {"path": path, "kind": "json", "header": header, "rows": rows,
                "warnings": warnings, "encoding": txt.get("encoding"),
                "truncated": txt.get("truncated"), "size": txt.get("size")}

    header, rows, delim = None, None, None
    if "\t" in text or "," in text or ";" in text:
        parsed, delim = parse_delimited(text)
        if parsed is not None:
            rows = parsed
    if rows is None:
        parsed, delim = parse_text_table(text)
        if parsed is not None:
            rows = parsed
    if rows is None:
        return {"path": path, "kind": "unparsed", "header": None, "rows": [],
                "warnings": warnings + ["无法解析为表格，前 %d 字已保存供人工阅读"
                                        % GUARDRAILS["max_text_preview"]],
                "preview": text[:GUARDRAILS["max_text_preview"]],
                "truncated": txt.get("truncated"), "size": txt.get("size")}

    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if not rows:
        return {"path": path, "kind": "empty", "header": None, "rows": [],
                "warnings": warnings + ["未解析出数据行"],
                "truncated": txt.get("truncated"), "size": txt.get("size")}

    # 截断文件的末行可能不完整：按首行宽度丢弃短尾行
    first_w = len(rows[0])
    if txt.get("truncated") and first_w > 1:
        rows = [r for r in rows if len(r) >= first_w - 1]

    if _looks_like_header(rows[0]):
        header = [str(c).strip() for c in rows[0]]
        data = rows[1:]
    else:
        header = ["col%d" % i for i in range(len(rows[0]))]
        data = rows
    data, warnings = apply_row_guardrails(data, len(header), warnings)
    kind = "csv" if delim == "," else ("tsv" if delim == "\t"
                                       else ("text" if delim else "csv"))
    return {"path": path, "kind": kind, "header": header, "rows": data,
            "delimiter": delim, "warnings": warnings, "encoding": txt.get("encoding"),
            "truncated": txt.get("truncated"), "size": txt.get("size")}


def parse_embedded_table(case):
    """从 case.json 内嵌 data/table/rows 字段提取表格（截断护栏）。"""
    if not isinstance(case, dict):
        return None
    for key in ("data", "table", "rows", "values", "records"):
        val = case.get(key)
        if val is None:
            continue
        if isinstance(val, (list, dict)):
            header, rows = normalize_json_rows(val)
            rows, warnings = apply_row_guardrails(rows, len(header or []), [])
            if rows:
                return {"path": "case.json", "kind": "embedded_json",
                        "header": header, "rows": rows, "warnings": warnings}
        elif isinstance(val, str):
            parsed, delim = parse_delimited(val)
            if parsed is not None:
                parsed = [r for r in parsed if any(str(c).strip() for c in r)]
                if parsed:
                    if _looks_like_header(parsed[0]):
                        header = [str(c).strip() for c in parsed[0]]
                        rows = parsed[1:]
                    else:
                        header = ["col%d" % i for i in range(len(parsed[0]))]
                        rows = parsed
                    rows, warnings = apply_row_guardrails(rows, len(header), [])
                    return {"path": "case.json", "kind": "embedded_csv",
                            "header": header, "rows": rows, "delimiter": delim,
                            "warnings": warnings}
    return None


# ---------------------------------------------------------------------------
# 模式识别：表头 → 字段映射（精确匹配优先，substring 只用于特定字段）
# ---------------------------------------------------------------------------

FIELD_EXACT = {
    "group_col": {"group", "groups", "treatment", "condition", "category",
                  "categories", "label", "name", "sample", "samples", "groupname",
                  "组", "组别", "处理", "条件", "分组", "样本", "时间", "天数",
                  "time", "day", "days", "x", "xlabel", "categoryname"},
    "value_col": {"mean", "value", "values", "average", "avg", "count", "counts",
                  "counting", "counted", "计数", "均值", "平均值", "数值", "表达",
                  "y", "cells", "cfu", "colony", "colonies", "细胞", "菌落",
                  "expression", "number", "num"},
    "error_hi_col": {"upper", "high", "cihigh", "cihi", "errorhigh", "errhigh",
                     "ul", "ucl", "上限", "ci上限", "error_hi", "err_hi"},
    "error_lo_col": {"lower", "low", "cilow", "cilo", "errorlow", "errlow",
                     "ll", "lcl", "下限", "ci下限", "error_lo", "err_lo"},
    "error_col": {"sd", "std", "stddev", "sem", "se", "ste", "error", "errors",
                  "err", "ci", "标准差", "标准误", "误差"},
    "n_col": {"n", "samplen", "nvalue", "n_value", "replicates", "reps",
              "replicate", "样本数", "样本量", "例数", "重复"},
    "unit_col": {"unit", "units", "单位"},
    "color_col": {"color", "colour", "颜色"},
    "series_col": {"series", "group2", "subgroup", "亚组", "系列"},
}

FIELD_SUBSTR = {
    # substring 只用于语义明确的字段，避免把 sample_count 误判为 group_col
    "value_col": ("count", "mean", "average", "value", "计数", "均值", "平均值",
                  "cfu", "colony", "细胞", "菌落", "表达"),
    "error_hi_col": ("upper", "high", "上限", "ci上限", "errorhigh"),
    "error_lo_col": ("lower", "low", "下限", "ci下限", "errorlow"),
    "error_col": ("error", "err", "std", "标准差", "标准误", "误差"),
    "n_col": ("replicate", "样本数", "样本量", "例数", "重复"),
    "series_col": ("series", "subgroup", "亚组", "系列"),
}

FIELDS = ("group_col", "value_col", "error_hi_col", "error_lo_col", "error_col",
          "n_col", "unit_col", "color_col", "series_col")


def norm_header(h):
    if h is None:
        return ""
    return re.sub(r"[\s\(\)（）\[\]\[\]\.\-_/\\]+", "", str(h)).lower()


def detect_schema(header, rows):
    """把表头映射到结构化字段，返回 dict（含 confidence）。"""
    mapping = {f: None for f in FIELDS}
    mapping["confidence"] = {}
    if not header:
        return mapping
    norm = [norm_header(h) for h in header]
    used = set()
    # 第一遍：精确匹配
    for i, n in enumerate(norm):
        for field in FIELDS:
            if mapping[field] is not None or i in used:
                continue
            if n in FIELD_EXACT[field]:
                mapping[field] = i
                mapping["confidence"][field] = "confirmed"
                used.add(i)
                break
    # 第二遍：substring 匹配（仅允许的字段）
    for field in FIELDS:
        if mapping[field] is not None:
            continue
        for i, n in enumerate(norm):
            if i in used:
                continue
            if any(k in n for k in FIELD_SUBSTR.get(field, ())):
                mapping[field] = i
                mapping["confidence"][field] = "confirmed"
                used.add(i)
                break
    # 第三遍：兜底推断
    if mapping["group_col"] is None and rows:
        for i in range(len(header)):
            try:
                float(str(rows[0][i]).strip().replace(",", ""))
            except (ValueError, IndexError, TypeError):
                mapping["group_col"] = i
                mapping["confidence"]["group_col"] = "inferred"
                break
    if mapping["value_col"] is None and rows:
        for i in range(len(header)):
            if i == mapping["group_col"]:
                continue
            try:
                float(str(rows[0][i]).strip().replace(",", ""))
                mapping["value_col"] = i
                mapping["confidence"]["value_col"] = "inferred"
                break
            except (ValueError, IndexError, TypeError):
                continue
    for f in FIELDS:
        mapping["confidence"].setdefault(f, "unknown")
    return mapping


def coerce_number(v):
    """数值强制转换，返回 (value|None, ok, reason)。拒绝 NaN/Inf。"""
    if v is None:
        return None, False, "empty"
    if isinstance(v, bool):
        return None, False, "boolean"
    if isinstance(v, (int, float)):
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None, False, "non_finite"
        return f, True, "number"
    s = str(v).strip()
    s = s.replace(",", "").replace("%", "").replace("±", "")
    s = re.sub(r"\s*\(.*\)\s*$", "", s)  # 去掉尾部括号如 (SEM)
    if s in ("", "-", "—", "－", "NA", "N/A", "na", "n/a", "nan", "NaN",
             "null", "None", "NULL", "ND", "nd", "n.d.", "N.D."):
        return None, False, "missing_token"
    try:
        f = float(s)
    except ValueError:
        return None, False, "non_numeric"
    if math.isnan(f) or math.isinf(f):
        return None, False, "non_finite"
    return f, True, "parsed"


def error_type_from_header(header, error_col):
    if header is None or error_col is None:
        return "not_reported"
    n = norm_header(header[error_col])
    if any(k in n for k in ("sem", "se", "ste", "标准误")):
        return "sem"
    if any(k in n for k in ("sd", "std", "stddev", "标准差")):
        return "sd"
    if any(k in n for k in ("ci", "置信")):
        return "ci"
    return "unspecified"


# ---------------------------------------------------------------------------
# 中间表示一：plan.json
# ---------------------------------------------------------------------------

def build_plan(case_id, inputs, tables, mapping, decisions, open_questions):
    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "generated_at": now_iso(),
        "inputs": inputs,
        "data_sources": [
            {"path": t["path"], "kind": t["kind"], "n_rows": len(t.get("rows", [])),
             "header": t.get("header"), "warning": t.get("warnings")}
            for t in tables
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
            "color_col": mapping["color_col"],
            "confidence": mapping["confidence"],
        },
        "decisions": decisions,
        "open_questions": open_questions,
    }


# ---------------------------------------------------------------------------
# 中间表示二：figure_model.json（渲染的唯一事实来源）
# ---------------------------------------------------------------------------

def _cell(row, idx, header=None):
    if idx is None:
        return None
    if isinstance(row, dict):
        # dict 行按 header 列名取字段，避免依赖 dict 插入顺序与表头顺序不一致
        if header is not None and idx < len(header):
            return row.get(header[idx])
        keys = list(row.keys())
        if idx < len(keys):
            return row[keys[idx]]
        return None
    if idx < len(row):
        return row[idx]
    return None


def build_model(case_id, title, table, mapping, evidence, flags):
    header = table.get("header") or []
    rows = table.get("rows") or []
    source_ref = os.path.basename(table["path"])

    unit = None
    if mapping.get("unit_col") is not None and rows:
        unit = _cell(rows[0], mapping["unit_col"], header)
    y_label = header[mapping["value_col"]] if mapping["value_col"] is not None else "值"

    categories, seen = [], set()
    bars = []
    for r_i, row in enumerate(rows):
        g = _cell(row, mapping["group_col"], header)
        g = str(g).strip() if g is not None else ("#%d" % (r_i + 1))
        if g not in seen:
            seen.add(g)
            categories.append(g)
        value, v_ok, _ = coerce_number(_cell(row, mapping["value_col"], header))
        if not v_ok or value is None:
            continue
        err, _, _ = coerce_number(_cell(row, mapping["error_col"], header))
        err_lo, _, _ = coerce_number(_cell(row, mapping["error_lo_col"], header))
        err_hi, _, _ = coerce_number(_cell(row, mapping["error_hi_col"], header))
        n = None
        nv = _cell(row, mapping["n_col"], header)
        if nv is not None:
            nn, n_ok, _ = coerce_number(nv)
            if n_ok:
                n = int(nn) if float(nn).is_integer() else nn
        et = error_type_from_header(header, mapping["error_col"])
        if (err_lo is not None or err_hi is not None) and et == "unspecified":
            et = "ci"
        series = _cell(row, mapping["series_col"], header)
        color = _cell(row, mapping["color_col"], header)
        ev_id = evidence[r_i].get("id") if (evidence and r_i < len(evidence)) else None
        bars.append({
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
        })

    series_map = {}
    for b in bars:
        series_map.setdefault(b["series"] or "__single__", []).append(b)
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
    show_error = any((b["error"] is not None) or (b["error_lo"] is not None)
                     or (b["error_hi"] is not None) for b in bars)
    show_values = flags.get("show_values", len(bars) <= 24)

    notes = []
    if not show_error:
        notes.append("未发现误差列：本图不绘制误差线（不臆造 SD/SEM/CI）")
    elif error_type_from_header(header, mapping["error_col"]) == "unspecified" \
            and not any(b["error_lo"] != b["error_hi"] for b in bars):
        notes.append("误差类型未标明：按对称误差绘制，需人工确认 SD/SEM/CI")
    if not show_n:
        notes.append("未发现样本量 n 列：本图不标注 n")

    return {
        "schema_version": "1.0",
        "case_id": case_id,
        "figure_type": "bar_with_error",
        "title": title or "生物实验样本计数与误差线",
        "caption": None,
        "axes": {
            "x": {"label": header[mapping["group_col"]]
                  if mapping["group_col"] is not None else "组别",
                  "categories": categories},
            "y": {"label": y_label, "unit": unit, "min": 0, "max": None,
                  "log_scale": False},
        },
        "series": series_list,
        "legend": [{"id": s["id"], "label": s["label"], "color": s["color"]}
                   for s in series_list if s["label"]],
        "flags": {"show_n": show_n, "show_values": show_values,
                  "show_error": show_error, "n_series": n_series},
        "notes": notes,
        "source_ref": source_ref,
        "source_path": table["path"],
    }


# ---------------------------------------------------------------------------
# 证据与溯源（locator + 逐字 quote）
# ---------------------------------------------------------------------------

def build_evidence_map(table, mapping):
    path = table["path"]
    rows = table.get("rows") or []
    header = table.get("header") or []
    raw_lines = None
    if table.get("kind") not in ("json", "embedded_json"):
        txt = read_text_safe(path)
        if txt.get("ok") and txt.get("text"):
            raw_lines = txt["text"].splitlines()
    evs = []
    for r_i, row in enumerate(rows):
        line_no = r_i + 2 if (raw_lines is not None and header) else (r_i + 1)
        quote = None
        basis = "text"
        if raw_lines is not None and 0 <= line_no - 1 < len(raw_lines):
            quote = raw_lines[line_no - 1].strip()
        elif isinstance(row, dict):
            quote = json.dumps(row, ensure_ascii=False)[:GUARDRAILS["max_cell_chars"]]
            basis = "json_field"
        else:
            quote = " | ".join(str(c) for c in row)[:GUARDRAILS["max_cell_chars"]]
            basis = "synthesized_row"
        claim_bits = []
        for f, idx in (("group", mapping["group_col"]), ("value", mapping["value_col"]),
                       ("error", mapping["error_col"]), ("error_lo", mapping["error_lo_col"]),
                       ("error_hi", mapping["error_hi_col"]), ("n", mapping["n_col"])):
            v = _cell(row, idx, header)
            if v is not None and str(v).strip() != "":
                claim_bits.append("%s=%s" % (f, str(v).strip()))
        evs.append({
            "id": "ev_%03d" % (r_i + 1),
            "claim_kind": "data_row",
            "claim": "; ".join(claim_bits),
            "source_ref": os.path.basename(path),
            "locator": {"file": os.path.basename(path), "line": line_no},
            "quote": quote or "",
            "status": "confirmed" if quote else "inferred",
            "basis": basis,
            "maps_to": [],
            "notes": "",
        })
    return evs


def slugify(s):
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "_", str(s), flags=re.UNICODE)
    return s.strip("_") or "x"


# ---------------------------------------------------------------------------
# SVG 渲染（纯标准库，确定性，分图层，可编辑文本）
# ---------------------------------------------------------------------------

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
            if b["value"] is not None and math.isfinite(b["value"]):
                vals.append(b["value"])
            for k in ("error", "error_lo", "error_hi"):
                v = b.get(k)
                if v is not None and math.isfinite(v) and b["value"] is not None:
                    vals.append(b["value"] + v)
                    vals.append(b["value"] - v)
    if not vals:
        return 0.0, 1.0
    lo, hi = min(vals), max(vals)
    if lo > 0:
        lo = 0.0
    if hi <= 0:
        hi = 1.0
    return lo, hi


def render_svg(model, level=0):
    W, H = 1600, 1000
    ML, MR, MT, MB = 150, 70, 150, 190
    ax = model["axes"]
    flags = model["flags"]
    categories = ax["x"]["categories"]
    series = model["series"]
    if not categories or not series or not any(s["data"] for s in series):
        return _empty_svg(W, H, model.get("title", ""), model.get("notes", []))

    lo, hi = _data_range(model)
    lo = float(ax["y"]["min"]) if ax["y"].get("min") is not None else lo
    hi = float(ax["y"]["max"]) if ax["y"].get("max") is not None else (hi * 1.20)
    if hi <= lo:
        hi = lo + 1.0

    px0, px1 = ML, W - MR
    py0, py1 = MT, H - MB
    plot_w, plot_h = px1 - px0, py1 - py0

    def x_of(i):
        return px0 + plot_w * (i + 0.5) / len(categories)

    def y_of(v):
        return py1 - (v - lo) / (hi - lo) * plot_h

    n_cat = len(categories)
    n_ser = max(1, flags.get("n_series", len(series)))
    bar_w = min(plot_w / n_cat * 0.72 / n_ser, 90.0)
    if bar_w < 4:
        bar_w = 4.0

    head = ['<?xml version="1.0" encoding="UTF-8"?>\n',
            '<svg xmlns="%s" width="%d" height="%d" viewBox="0 0 %d %d" '
            'data-case-id="%s" data-degradation-level="%d">\n'
            % (SVG_NS, W, H, W, H, _esc(model.get("case_id", "unknown")), level),
            '  <title>%s</title>\n' % _esc(model.get("title", "")),
            '  <desc>生物实验样本计数与误差线柱状图；由 figure_model.json 确定性渲染，'
            '分图层可编辑，图元带 data-evidence-id 可机器复核。</desc>\n',
            '  <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>\n' % (W, H),
            '  <text x="%d" y="70" text-anchor="middle" '
            'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="40" '
            'font-weight="bold" fill="#111111">%s</text>\n'
            % (W // 2, _esc(model.get("title", "")))]

    ticks, _ = nice_ticks(lo, hi)
    grid_parts = []
    for t in ticks:
        yy = y_of(t)
        grid_parts.append(
            '    <line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e5e5e5" '
            'stroke-width="1"/>\n' % (px0, yy, px1, yy))
        grid_parts.append(
            '    <text x="%d" y="%.1f" text-anchor="end" '
            'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="26" '
            'fill="#333333">%s</text>\n' % (px0 - 14, yy + 9, fmt_num(t)))

    axes_parts = [
        '    <line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#333333" '
        'stroke-width="2"/>\n' % (px0, y_of(lo), px1, y_of(lo)),
        '    <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" '
        'stroke-width="2"/>\n' % (px0, py0, px0, py1)]
    y_label = ax["y"]["label"] or "值"
    if ax["y"].get("unit"):
        y_label = "%s (%s)" % (y_label, ax["y"]["unit"])
    axes_parts.append(
        '    <text transform="translate(48,%d) rotate(-90)" text-anchor="middle" '
        'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="30" '
        'fill="#111111">%s</text>\n' % ((py0 + py1) // 2, _esc(y_label)))
    x_label = ax["x"]["label"] or "组别"
    axes_parts.append(
        '    <text x="%d" y="%d" text-anchor="middle" '
        'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="30" '
        'fill="#111111">%s</text>\n' % ((px0 + px1) // 2, H - 24, _esc(x_label)))

    bar_parts, err_parts, anno_parts = [], [], []
    long_labels = any(len(str(c)) > 8 for c in categories)
    for s_i, s in enumerate(series):
        color = s["color"]
        for b in s["data"]:
            if b["category"] not in categories:
                continue
            ci = categories.index(b["category"])
            center = x_of(ci)
            offset = (s_i - (n_ser - 1) / 2.0) * bar_w
            bx = center + offset - bar_w / 2.0
            by = y_of(b["value"])
            base = y_of(lo)
            h = base - by
            eid = b.get("evidence_id") or ""
            bar_parts.append(
                '    <rect class="bar" data-evidence-id="%s" data-source-ref="%s" '
                'x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="none"/>\n'
                % (_esc(eid), _esc(model["source_ref"]), bx, by, bar_w, h, color))
            has_err = (b.get("error") is not None or b.get("error_lo") is not None
                       or b.get("error_hi") is not None)
            if flags.get("show_error") and has_err:
                e_lo = b.get("error_lo") if b.get("error_lo") is not None \
                    else (b.get("error") or 0)
                e_hi = b.get("error_hi") if b.get("error_hi") is not None \
                    else (b.get("error") or 0)
                ey0, ey1 = y_of(b["value"] + e_hi), y_of(b["value"] - e_lo)
                cap = bar_w * 0.28
                cx = center + offset
                err_parts.append(
                    '    <line class="errorbar" data-evidence-id="%s" x1="%.1f" '
                    'y1="%.1f" x2="%.1f" y2="%.1f" stroke="#111111" stroke-width="2"/>\n'
                    % (_esc(eid), cx, ey0, cx, ey1))
                err_parts.append(
                    '    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                    'stroke="#111111" stroke-width="2"/>\n' % (cx - cap, ey0, cx + cap, ey0))
                err_parts.append(
                    '    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                    'stroke="#111111" stroke-width="2"/>\n' % (cx - cap, ey1, cx + cap, ey1))
            top_y = by
            if flags.get("show_error") and b.get("error_hi") is not None:
                top_y = y_of(b["value"] + b["error_hi"])
            if flags.get("show_values"):
                anno_parts.append(
                    '    <text x="%.1f" y="%.1f" text-anchor="middle" '
                    'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="22" '
                    'fill="#111111">%s</text>\n' % (center + offset, by - 8, fmt_num(b["value"])))
            if flags.get("show_n") and b.get("n") is not None:
                ny = top_y - 12 - (26 if flags.get("show_values") else 0)
                anno_parts.append(
                    '    <text class="sample-n" data-evidence-id="%s" x="%.1f" y="%.1f" '
                    'text-anchor="middle" font-family="DejaVu Sans,Arial,Helvetica,sans-serif" '
                    'font-size="22" font-style="italic" fill="#555555">n=%s</text>\n'
                    % (_esc(eid), center + offset, ny, fmt_num(b["n"])))

    xlabel_parts = []
    for i, cat in enumerate(categories):
        cx = x_of(i)
        if long_labels:
            xlabel_parts.append(
                '    <text x="%.1f" y="%d" text-anchor="end" '
                'transform="rotate(-32 %.1f %d)" '
                'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="24" '
                'fill="#111111">%s</text>\n'
                % (cx, H - MB + 62, cx, H - MB + 62, _esc(cat)))
        else:
            xlabel_parts.append(
                '    <text x="%.1f" y="%d" text-anchor="middle" '
                'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="24" '
                'fill="#111111">%s</text>\n' % (cx, H - MB + 56, _esc(cat)))

    legend_parts = []
    if model.get("legend"):
        lx, ly = px1 - 20, MT + 40
        for lg in model["legend"]:
            legend_parts.append(
                '    <rect x="%.1f" y="%.1f" width="28" height="28" fill="%s"/>\n'
                % (lx - 260, ly - 22, lg["color"]))
            legend_parts.append(
                '    <text x="%.1f" y="%.1f" text-anchor="start" '
                'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="24" '
                'fill="#111111">%s</text>\n' % (lx - 220, ly, _esc(lg["label"])))
            ly += 40

    out = list(head)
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
    if model.get("notes"):
        out.append('  <g id="notes" class="layer">\n')
        for i, note in enumerate(model["notes"]):
            out.append(
                '    <text x="%d" y="%d" text-anchor="middle" '
                'font-family="DejaVu Sans,Arial,Helvetica,sans-serif" font-size="20" '
                'fill="#a33">%s</text>\n'
                % (px0 + plot_w / 2, H - 30 + i * 24, _esc("注：" + note)))
        out.append('  </g>\n')
    out.append('</svg>\n')
    return "".join(out)


def _empty_svg(W, H, title, notes):
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             '<svg xmlns="%s" width="%d" height="%d" viewBox="0 0 %d %d">\n'
             % (SVG_NS, W, H, W, H),
             '  <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>\n' % (W, H),
             '  <text x="%d" y="%d" text-anchor="middle" '
             'font-family="DejaVu Sans,Arial,sans-serif" font-size="40" fill="#111111">%s</text>\n'
             % (W // 2, H // 2, _esc("无可渲染数据（%s）" % title)),
             '  <text x="%d" y="%d" text-anchor="middle" '
             'font-family="DejaVu Sans,Arial,sans-serif" font-size="24" fill="#666666">%s</text>\n'
             % (W // 2, H // 2 + 50, _esc("材料中未解析到可用的样本计数与误差数据")),
             '</svg>\n']
    return "".join(parts)


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        return {
            "parsed": True,
            "width": root.get("width"),
            "height": root.get("height"),
            "bars": len(root.findall(".//{%s}rect[@class='bar']" % SVG_NS)),
            "errorbars": len(root.findall(".//{%s}line[@class='errorbar']" % SVG_NS)),
            "n_labels": len(root.findall(".//{%s}text[@class='sample-n']" % SVG_NS)),
        }
    except Exception as exc:  # noqa: BLE001
        return {"parsed": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# 导出（探测外部工具，缺失如实降级）
# ---------------------------------------------------------------------------

def find_tool(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def _run_tool(cmd, timeout):
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return exc


def _export_png(svg_path, png_path):
    rec = {"path": os.path.basename(png_path), "format": "png", "status": "failed",
           "width_px": None, "height_px": None, "dpi": None, "color_space": "RGB",
           "font_check": "unknown", "tool": None, "note": ""}
    for tool_name, cmd_fn in (
            ("rsvg-convert", lambda p: ["rsvg-convert", "-w", "1600", "-h", "1000", "-o", p, svg_path]),
            ("inkscape", lambda p: ["inkscape", svg_path, "--export-type=png",
                                    "--export-width=1600", "--export-filename=%s" % p]),
            ("chromium", lambda p: ["chromium", "--headless", "--disable-gpu", "--no-sandbox",
                                    "--screenshot=%s" % p, "--window-size=1600,1000", svg_path])):
        tool = find_tool([tool_name])
        if not tool:
            continue
        res = _run_tool(cmd_fn(png_path), GUARDRAILS["subprocess_timeout"])
        if isinstance(res, subprocess.CompletedProcess) and res.returncode == 0 \
                and os.path.exists(png_path):
            rec.update({"status": "ok", "tool": tool_name, "width_px": 1600,
                        "height_px": 1000, "dpi": 300, "font_check": "rasterized"})
            return rec
        rec["note"] = "%s 导出失败" % tool_name
    rec["note"] = "未找到可用渲染器（rsvg-convert/inkscape/chromium），PNG 未生成"
    return rec


def _export_pdf(svg_path, pdf_path, inv):
    rec = {"path": os.path.basename(pdf_path), "format": "pdf", "status": "failed",
           "width_px": inv.get("width"), "height_px": inv.get("height"), "dpi": None,
           "color_space": "RGB", "font_check": "unknown", "tool": None, "note": ""}
    for tool_name, cmd_fn in (
            ("rsvg-convert", lambda p: ["rsvg-convert", "-f", "pdf", "-o", p, svg_path]),
            ("inkscape", lambda p: ["inkscape", svg_path, "--export-type=pdf",
                                    "--export-filename=%s" % p])):
        tool = find_tool([tool_name])
        if not tool:
            continue
        res = _run_tool(cmd_fn(pdf_path), GUARDRAILS["subprocess_timeout"])
        if isinstance(res, subprocess.CompletedProcess) and res.returncode == 0 \
                and os.path.exists(pdf_path):
            rec.update({"status": "ok", "tool": tool_name, "font_check": "embedded"})
            return rec
        rec["note"] = "%s PDF 导出失败" % tool_name
    rec["note"] = "未找到可用渲染器，PDF 未生成"
    return rec


def export_svg(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    inv = svg_inventory(svg_path)
    png_rec = _export_png(svg_path, os.path.join(out_dir, base + ".png"))
    records.append(png_rec)
    pdf_rec = _export_pdf(svg_path, os.path.join(out_dir, base + ".pdf"), inv)
    records.append(pdf_rec)
    for r in records:
        if r["status"] != "ok":
            continue
        p = os.path.join(out_dir, r["path"])
        try:
            with open(p, "rb") as fh:
                head = fh.read(8)
            if r["format"] == "pdf" and not head.startswith(b"%PDF-"):
                r["status"], r["note"] = "failed", "PDF 魔数校验失败"
            elif r["format"] == "png" and not head.startswith(b"\x89PNG"):
                r["status"], r["note"] = "failed", "PNG 魔数校验失败"
        except OSError:
            r["status"], r["note"] = "failed", "产物读取失败"
    return records


# ---------------------------------------------------------------------------
# 契约、降级阶梯、合并与校验
# ---------------------------------------------------------------------------

def make_skeleton(summary, started_at):
    return {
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
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "落盘 partial 结果骨架（前 3 分钟内必须完成）"}],
        "robustness": {
            "guardrails": dict(GUARDRAILS),
            "degradation_level": 4,
            "degradation_note": "尚未开始抽取，暂按 blocked 计",
            "recoveries": [],
            "violations": [],
        },
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", []),
                    "case_json_ok": summary.get("case_json_ok"),
                    "case_parse_error": summary.get("case_parse_error")},
    }


def apply_output_contract(result, contract):
    """把题目 output_contract 要求的字段原样回填（缺值 null/[]，不改名不删键）。"""
    if contract is None:
        return result
    result.setdefault("output_contract", contract)
    if isinstance(contract, list):
        for f in contract:
            if isinstance(f, str) and f not in result:
                result[f] = None
    elif isinstance(contract, dict):
        fields = (contract.get("fields") or contract.get("required")
                  or contract.get("mandatory") or [])
        if isinstance(fields, list):
            for f in fields:
                if isinstance(f, str) and f not in result:
                    result[f] = [] if f in ("sources", "uncertainty",
                                            "pending_human", "change_log") else None
        for k, v in contract.items():
            if k in ("fields", "required", "mandatory"):
                continue
            if k not in result:
                result[k] = v if v is not None else []
    elif isinstance(contract, str) and contract not in result:
        result[contract] = None
    return result


def classify_degradation(input_ok, has_case, has_data, has_error, has_n,
                         error_unspecified, export_ok):
    """由输入事实判定降级等级 0–4 与说明。"""
    if not input_ok:
        return 4, "输入目录不存在或不可读", ["输入目录不可读，返回 input_error 骨架"]
    if not has_case and not has_data:
        return 4, "无 case.json 且无可解析数据", ["空输入，返回 insufficient_evidence 骨架"]
    if not has_data:
        return 3, "有输入但未解析出可用数据表", ["渲染空数据占位 SVG"]
    if not has_error or not has_n:
        missing = []
        if not has_error:
            missing.append("误差列")
        if not has_n:
            missing.append("n 列")
        return 2, "缺%s" % "、".join(missing), ["不臆造缺省图元，写入 uncertainty"]
    if error_unspecified:
        return 1, "误差类型未标明（SD/SEM/CI）", ["按对称误差绘制并标注 uncertainty"]
    if not export_ok:
        return 1, "数据齐全但导出件未全部生成", ["保留 SVG，export_files 记 failed"]
    return 0, "完整出图", []


def decide_status(level, export_ok, input_ok):
    if not input_ok:
        return "input_error"
    if level >= 4:
        return "insufficient_evidence"
    if level == 0:
        return "complete" if export_ok else "partial"
    return "partial"


def merge_result(result_path, evidence_path, model_path, work_dir):
    result = read_json_safe(result_path).get("data") or {}
    evidence = None
    if evidence_path and os.path.exists(evidence_path):
        evidence = read_json_safe(evidence_path).get("data")
    model = None
    if model_path and os.path.exists(model_path):
        model = read_json_safe(model_path).get("data")
    if isinstance(evidence, list):
        result["evidence_map"] = evidence
    if isinstance(model, dict):
        result["figure_model_ref"] = os.path.basename(model_path)
        prov = []
        for s in model.get("series", []):
            for b in s.get("data", []):
                if not b.get("evidence_id"):
                    continue
                prov.append({
                    "element": "bar_%s" % slugify(b.get("category")),
                    "kind": "bar",
                    "evidence_id": b["evidence_id"],
                    "source_ref": model.get("source_ref"),
                    "mapping": "category=%s value=%s n=%s error_type=%s"
                               % (b.get("category"), b.get("value"), b.get("n"),
                                  b.get("error_type")),
                    "version": "v1", "confirmed": True,
                })
        result["provenance"] = prov
    return result


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    result = read_json_safe(result_path).get("data")
    if result is None:
        return ["result.json 不存在或不可解析"], []
    for f in ("case_id", "status", "sources", "uncertainty", "pending_human",
              "change_log", "robustness"):
        if f not in result:
            issues.append("缺少字段 %s" % f)
    if not result.get("case_id"):
        issues.append("case_id 为空")
    if result.get("status") not in STATUS_VALUES:
        warnings.append("status 使用非标准值: %s" % result.get("status"))
    if "degradation_level" not in result.get("robustness", {}):
        issues.append("robustness 缺 degradation_level")
    for item in result.get("primary_outputs", []):
        p = item.get("path")
        if not p:
            continue
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.exists(full):
            issues.append("主产物缺失: %s" % p)
        elif p.lower().endswith(".svg") and not svg_inventory(full).get("parsed"):
            issues.append("SVG 无法解析: %s" % p)
    for r in result.get("export_files", []):
        if r.get("status") == "ok":
            full = os.path.join(output_dir, r["path"])
            if not os.path.exists(full):
                issues.append("导出件缺失: %s" % r["path"])
        elif r.get("status") == "failed":
            warnings.append("导出失败已如实记录: %s (%s)" % (r.get("path"), r.get("note", "")))
    for ev in result.get("evidence_map", []):
        if not ev.get("locator"):
            issues.append("证据 %s 缺 locator" % ev.get("id"))
        if not ev.get("quote"):
            issues.append("证据 %s 缺逐字 quote" % ev.get("id"))
    return issues, warnings


# ---------------------------------------------------------------------------
# 端到端流水线（全程防护：任何异常都落到合法 result.json）
# ---------------------------------------------------------------------------

def run_pipeline(input_dir, out_dir, work_dir, _catch=True):
    """完整流水线。_catch=False 仅用于测试异常路径。"""
    try:
        return _run_pipeline_inner(input_dir, out_dir, work_dir)
    except Exception as exc:  # noqa: BLE001 —— 终极兜底，不允许崩溃
        if not _catch:
            raise
        started = now_iso()
        result = make_skeleton({"case_id": "unknown", "case_keys": [],
                                "case_json_ok": None}, started)
        result["status"] = "failed"
        result["errors"].append("流水线未预期异常: %s: %s" % (type(exc).__name__, exc))
        result["robustness"]["degradation_level"] = 4
        result["robustness"]["degradation_note"] = "未预期异常，已兜底落盘"
        result_path = os.path.join(out_dir, "result.json")
        write_json_failsafe(result_path, result, work_dir)
        return result


def _run_pipeline_inner(input_dir, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    started = now_iso()
    input_ok = os.path.isdir(input_dir)

    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = read_case_summary(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)

    result = make_skeleton(summary, started)
    result_path = os.path.join(out_dir, "result.json")
    write_json_failsafe(result_path, result, work_dir)  # 第一版 partial 先落盘
    changes = [result["change_log"][0]]
    violations = []

    # 材料发现与解析
    tables = []
    degradations = []
    for m in materials:
        size = None
        try:
            size = os.path.getsize(m)
        except OSError:
            pass
        low = m.lower()
        if low.endswith(".json") and os.path.basename(m) != "case.json":
            tables.append(parse_table_safe(m))
        elif low.endswith((".csv", ".tsv", ".txt", ".dat", ".data", ".tab")):
            tables.append(parse_table_safe(m))
        else:
            degradations.append("材料类型暂不支持自动解析: %s (%s 字节)"
                                % (os.path.basename(m), size))
    if case_path:
        case_out = read_json_safe(case_path)
        case = case_out.get("data") if case_out.get("ok") else None
        if isinstance(case, dict):
            emb = parse_embedded_table(case)
            if emb and emb.get("rows"):
                tables.insert(0, emb)
        if not case_out.get("ok"):
            degradations.append("case.json 解析失败: %s"
                                % (case_out.get("parse_error") or case_out.get("error")))

    # 汇总护栏触发记录
    for t in tables:
        for w in t.get("warnings", []):
            degradations.append("%s: %s" % (os.path.basename(t.get("path", "")), w))

    usable = [t for t in tables if t.get("rows")]
    usable.sort(key=lambda t: (len(t.get("header") or []), len(t.get("rows") or [])),
                reverse=True)
    table = usable[0] if usable else None

    has_data = table is not None and bool(table.get("rows"))
    has_error, has_n, error_unspecified = False, False, False

    if not has_data:
        level, note, recoveries = classify_degradation(
            input_ok, bool(case_path), False, False, False, False, False)
        result["status"] = decide_status(level, False, input_ok)
        result["uncertainty"].append({
            "item": "数据表", "reason": "未在材料中解析到可用的样本计数/误差数据表",
            "impact": "无法渲染柱状图", "mitigation": "补充 CSV/TSV/JSON/文本表格后重跑"})
        result["degradations"] = degradations
        result["robustness"] = {
            "guardrails": dict(GUARDRAILS),
            "degradation_level": level,
            "degradation_note": note,
            "recoveries": recoveries,
            "violations": violations,
        }
        result["runtime"]["finished_at"] = now_iso()
        result["runtime"]["materials"] = len(materials)
        changes.append({"time": now_iso(), "action": "extract",
                        "detail": "未解析到数据表，保持骨架并如实标注"})
        result["change_log"] = changes
        result = apply_output_contract(result, summary.get("output_contract"))
        write_json_failsafe(result_path, result, work_dir)
        return result

    mapping = detect_schema(table.get("header"), table.get("rows"))
    err_type = error_type_from_header(table.get("header"), mapping["error_col"])

    decisions = [
        {"subject": "figure_type", "decision": "bar_with_error",
         "basis": "任务主题为「生物实验样本计数与误差线」", "confidence": "confirmed"},
        {"subject": "error_type", "decision": err_type,
         "basis": "由误差列名判定",
         "confidence": "confirmed" if mapping["error_col"] is not None else "unknown"},
        {"subject": "column_mapping",
         "decision": json.dumps({k: v for k, v in mapping.items() if k != "confidence"},
                                ensure_ascii=False),
         "basis": "表头关键词精确匹配优先，缺失字段兜底推断", "confidence": "mixed"},
    ]
    open_questions = []
    if mapping["value_col"] is None:
        open_questions.append("未能确定数值列")
    if mapping["error_col"] is None and mapping["error_lo_col"] is None \
            and mapping["error_hi_col"] is None:
        open_questions.append("未发现误差列，图中将不画误差线（不臆造）")
    if mapping["n_col"] is None:
        open_questions.append("未发现样本量 n 列，图中将不标注 n")

    inputs_meta = {"case": os.path.basename(case_path) if case_path else None,
                   "task": os.path.basename(task_path) if task_path else None,
                   "materials": [os.path.basename(m) for m in materials]}
    plan = build_plan(summary["case_id"], inputs_meta, usable, mapping,
                      decisions, open_questions)
    plan_path = os.path.join(work_dir, "plan.json")
    write_json_atomic(plan_path, plan)

    evidence = build_evidence_map(table, mapping)
    evidence_path = os.path.join(work_dir, "evidence_map.json")
    write_json_atomic(evidence_path, evidence)

    title = summary.get("task_title") or "生物实验样本计数与误差线"
    model = build_model(summary["case_id"], title, table, mapping, evidence,
                        {"show_values": True})
    for ev in evidence:
        for b in [bb for s in model["series"] for bb in s["data"]]:
            if b.get("evidence_id") == ev["id"]:
                ev["maps_to"].append("bar_%s" % slugify(b["category"]))
    write_json_atomic(evidence_path, evidence)
    model_path = os.path.join(work_dir, "figure_model.json")
    write_json_atomic(model_path, model)

    # 渲染（有数据 → 真实柱状图；无误差/n 时通过 notes 如实标注）
    has_error = any((b["error"] is not None) or (b["error_lo"] is not None)
                    or (b["error_hi"] is not None)
                    for s in model["series"] for b in s["data"])
    has_n = any(b["n"] is not None for s in model["series"] for b in s["data"])
    error_unspecified = (err_type == "unspecified")

    level, note, recoveries = classify_degradation(
        input_ok, bool(case_path), True, has_error, has_n, error_unspecified, False)

    svg_text = render_svg(model, level=level)
    svg_path = os.path.join(out_dir, "figure.svg")
    svg_write = write_text_atomic(svg_path, svg_text)
    svg_written = svg_write["ok"]
    if not svg_written:
        result["errors"].append(svg_write.get("error"))
        violations.append({"item": "figure.svg 写盘", "reason": svg_write.get("error")})

    records = export_svg(svg_path, out_dir, work_dir) if svg_written else []
    export_ok = bool(records) and all(r.get("status") == "ok" for r in records)
    export_records_path = os.path.join(work_dir, "export_records.json")
    write_json_atomic(export_records_path,
                      {"svg": "figure.svg", "records": records, "time": now_iso()})

    # 依据实际导出结果重算降级等级与状态
    level, note, recoveries = classify_degradation(
        input_ok, bool(case_path), True, has_error, has_n, error_unspecified, export_ok)

    inv = svg_inventory(svg_path) if svg_written else {}
    result["primary_outputs"] = ([{"path": "figure.svg", "kind": "svg", **inv}]
                                 if svg_written else [])
    result["editable_source_files"] = ([{
        "path": "figure.svg", "kind": "svg", "layers": True, "editable_text": True,
        "note": "分图层 <g id=grid/axes/bars/errorbars/annotations/"
                "x-category-labels/legend/notes>；文本为可编辑 <text>，"
                "图元带 data-evidence-id 可机器复核"}] if svg_written else [])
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
    result["sources"] = [{
        "ref": os.path.basename(table["path"]), "path": table["path"],
        "locator": "全表逐行（见 evidence_map）", "used_for": "样本计数与误差线数据"}]
    if case_path:
        result["sources"].append({"ref": "case.json", "path": case_path,
                                  "locator": "output_contract", "used_for": "输出契约"})
    result["intermediate_artifacts"] = [
        {"path": os.path.basename(plan_path), "kind": "plan", "work_path": plan_path},
        {"path": os.path.basename(model_path), "kind": "figure_model",
         "work_path": model_path},
        {"path": os.path.basename(evidence_path), "kind": "evidence_map",
         "work_path": evidence_path},
    ]
    for oq in open_questions:
        result["uncertainty"].append({"item": oq, "reason": "输入材料未提供",
                                      "impact": "对应图面元素缺省",
                                      "mitigation": "人工补充后重跑 model"})
    if error_unspecified:
        result["uncertainty"].append({
            "item": "误差类型", "reason": "误差列未标明 SD/SEM/CI",
            "impact": "误差线语义可能被误读",
            "mitigation": "图中已标注注记，交由人工确认"})
    result["degradations"] = degradations
    result["robustness"] = {
        "guardrails": dict(GUARDRAILS),
        "degradation_level": level,
        "degradation_note": note,
        "recoveries": recoveries,
        "violations": violations,
    }
    result["runtime"]["finished_at"] = now_iso()
    result["runtime"]["materials"] = len(materials)
    result["runtime"]["n_rows"] = len(table.get("rows") or [])

    result = apply_output_contract(result, summary.get("output_contract"))

    changes.append({"time": now_iso(), "action": "render",
                    "detail": "渲染 figure.svg（bars=%d, errorbars=%d, n_labels=%d）"
                              % (inv.get("bars", 0), inv.get("errorbars", 0),
                                 inv.get("n_labels", 0))})
    changes.append({"time": now_iso(), "action": "export",
                    "detail": "导出 %d 个文件（成功 %d）"
                              % (len(records), sum(1 for r in records if r.get("status") == "ok"))})
    result["status"] = decide_status(level, export_ok, input_ok)
    result["change_log"] = changes
    write_json_failsafe(result_path, result, work_dir)
    return result
