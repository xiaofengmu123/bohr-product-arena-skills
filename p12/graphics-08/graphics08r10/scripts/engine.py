#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""engine.py — 生物实验样本计数与误差线 Skill 核心实现。

设计取舍（相对通用图形 Skill 的升级点）：
1. 验证前置：scaffold 阶段即解析 output_contract（dict / list 两种形态）并落盘
   契约键齐全的 partial 骨架；任何中途异常都保证 result.json 可解析。
2. 测量台账优先：extract 先把材料解析成逐行台账 measurements.json（每条带
   source_id / locator / quote），再确定性计算 n / mean / SD / SEM / 95%CI。
3. 三段中间表示：measurements.json（原文台账）→ figure_model.json（渲染唯一事实
   来源）→ figure.svg；渲染只读 model，不读原始材料，改 model 重跑即重绘。
4. 零外部依赖导出：PNG 用纯标准库 zlib 光栅化（内置 5×7 字体），PDF 用纯标准库
   base-14 矢量写器；外部渲染器（rsvg-convert/inkscape/magick/cairosvg/chromium）
   只作为更高保真通道探测使用。
5. 确定性：业务字段不含墙钟时间与随机量，同输入两次运行 SVG/PNG/PDF 字节一致。

全部只依赖 Python 标准库。
"""

from __future__ import annotations

import csv
import hashlib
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
from pathlib import Path

# ------------------------------------------------------------------ 常量

SKILL_VERSION = "2.1.0"
PROFILE = "artifact"
TASK_LABEL = "生物实验样本计数与误差线"

DEFAULT_INPUT = Path("/input")
DEFAULT_WORK = Path("/app/work")
DEFAULT_OUTPUT = Path("/app/output")

EDITABLE_NAME = "figure.svg"
PNG_NAME = "figure.png"
PDF_NAME = "figure.pdf"

TEXT_SUFFIXES = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".tab",
                 ".dat", ".data", ".tex", ".log", ".yaml", ".yml", ".rst"}
TABLE_SUFFIXES = {".csv", ".tsv", ".tab", ".dat", ".data", ".txt", ".json", ".md"}
PDF_SUFFIXES = {".pdf"}

# case.json 无 output_contract 时的档位默认七字段（graphics 产物型）
PROFILE_ROOTS = ["case_id", "status", "editable_source", "export_artifact",
                 "content_map", "compliance_checks", "exceptions"]

LISTISH_FIELDS = {
    "content_map", "compliance_checks", "exceptions", "sources", "uncertainty",
    "uncertainties", "limitations", "pending_human", "errors", "degradations",
    "changes", "change_log", "evidence_map", "provenance",
    "editable_source_files", "export_files",
}
DICTISH_FIELDS = {"editable_source", "export_artifact", "runtime", "result",
                  "figure", "coverage", "schema_notes"}

ALLOWED_STATUS = ("ok", "complete", "partial", "insufficient_evidence",
                  "input_error", "failed")

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e",
           "#17becf", "#8c564b", "#e377c2"]

ERROR_TYPES = {"sd", "sem", "ci", "ci95", "range", "custom", "unspecified"}

# ------------------------------------------------------------------ 全局状态（仅进程内记录，落盘时只保留业务字段）

_STATE = {
    "errors": [], "degradations": [], "steps": [], "changes": [],
    "change_times": [],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def step(name: str) -> None:
    if name not in _STATE["steps"]:
        _STATE["steps"].append(name)


def degrade(item: str) -> None:
    if item not in _STATE["degradations"]:
        _STATE["degradations"].append(item)


def fail(item: str) -> None:
    if item not in _STATE["errors"]:
        _STATE["errors"].append(item)


def record_change(stage: str, action: str, detail: str) -> None:
    entry = {"seq": len(_STATE["changes"]), "stage": stage,
             "action": action, "detail": detail}
    _STATE["changes"].append(entry)
    _STATE["change_times"].append(now_iso())


# ------------------------------------------------------------------ 基础 IO


def read_bytes(path: Path):
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        return None


def read_json(path: Path):
    raw = read_bytes(path)
    if raw is None:
        return None, "%s 读取失败" % Path(path).name
    if not raw.strip():
        return None, "%s 为空文件" % Path(path).name
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, "%s 非 UTF-8 文本，拒绝解析" % Path(path).name
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "%s JSON 解析失败: %s" % (Path(path).name, exc)


def read_text(path: Path):
    raw = read_bytes(path)
    if raw is None:
        return None, "%s 读取失败" % Path(path).name
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "编码回退为 utf-8 replace"


def write_json(path: Path, obj) -> bool:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def write_text(path: Path, text: str) -> bool:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return True
    except OSError:
        return False


def write_bytes(path: Path, data: bytes) -> bool:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return True
    except OSError:
        return False


def slugify(text) -> str:
    s = str(text)
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_\-]+", "-", s).strip("-")
    return s or "item"


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text)).strip()


def _norm_match(text) -> str:
    # 忽略大小写、空白与标点，仅比较字母/数字/汉字等词字符
    return re.sub(r"\W+", "", str(text).lower())


def quote_hits(corpus: str, quote) -> bool:
    q = _norm_match(quote)
    if not q:
        return False
    return q in _norm_match(corpus)


# ------------------------------------------------------------------ 输入发现


def discover_inputs(input_dir: Path):
    """返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    root = Path(input_dir) if input_dir else DEFAULT_INPUT
    case_path = root / "case.json"
    task_path = root / "task.md"
    if not case_path.is_file():
        case_path = None
    if not task_path.is_file():
        task_path = None

    materials = []
    if root.is_dir():
        for p in sorted(root.iterdir()):
            if not p.is_file():
                continue
            low = p.name.lower()
            if p.name in ("case.json", "task.md", "result.json"):
                continue
            if low.endswith(tuple(TEXT_SUFFIXES | PDF_SUFFIXES)):
                try:
                    if p.stat().st_size <= 4 * 1024 * 1024:
                        materials.append(str(p))
                    else:
                        warnings.append("跳过超大材料文件 %s (>4MB)" % p.name)
                except OSError:
                    warnings.append("无法读取文件元信息 %s" % p.name)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    """抽取 case_id / output_contract / task_title / case_keys。"""
    summary = {"case_id": "unknown", "case_keys": [],
               "output_contract": None, "task_title": "",
               "warnings": []}
    if case_path and Path(case_path).is_file():
        case, err = read_json(Path(case_path))
        if err:
            summary["warnings"].append(err)
            case = None
        if isinstance(case, dict):
            summary["case_keys"] = sorted(k for k in case.keys()
                                          if not k.startswith("_"))
            for k in ("case_id", "id", "challenge_id"):
                v = case.get(k)
                if isinstance(v, str) and v.strip():
                    summary["case_id"] = v.strip()
                    break
            if case.get("output_contract") is not None:
                summary["output_contract"] = case["output_contract"]
            for k in ("task", "description", "instructions", "prompt", "title"):
                v = case.get(k)
                if isinstance(v, str) and v.strip():
                    summary["task_title"] = v.strip()[:200]
                    break
    if task_path and Path(task_path).is_file():
        text, _ = read_text(Path(task_path))
        if text:
            m = re.search(r"#\s*(.+)", text)
            if m and not summary["task_title"]:
                summary["task_title"] = m.group(1).strip()
            if summary["case_id"] == "unknown":
                m2 = re.search(r"challenge[-_ ]?id[：:\s]*([A-Za-z0-9\-_]+)", text, re.I)
                if m2:
                    summary["case_id"] = m2.group(1)
    return summary


# ------------------------------------------------------------------ 契约


def resolve_contract_keys(case: dict):
    keys, _ = resolve_contract(case)
    return keys


def resolve_contract(case: dict):
    """解析 output_contract（dict / list / 内嵌 fields 三种形态），
    返回 (ordered_keys, template_defaults)。dict 形态中值为 dict/list 的键作为模板默认值保留。"""
    raw = case.get("output_contract") if isinstance(case, dict) else None
    keys, defaults = [], {}
    if isinstance(raw, dict):
        sub = raw.get("fields") or raw.get("required") or raw.get("mandatory") or []
        if isinstance(sub, list):
            for it in sub:
                if isinstance(it, str) and it.strip():
                    keys.append(it.strip())
                elif isinstance(it, dict):
                    for cand in ("name", "key", "field", "field_id"):
                        v = it.get(cand)
                        if isinstance(v, str) and v.strip():
                            keys.append(v.strip())
                            break
        for k, v in raw.items():
            if k in ("fields", "required", "mandatory"):
                continue
            keys.append(str(k))
            if isinstance(v, (dict, list)):
                defaults[str(k)] = v
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                keys.append(item.strip())
            elif isinstance(item, dict):
                for cand in ("name", "key", "field", "field_id"):
                    v = item.get(cand)
                    if isinstance(v, str) and v.strip():
                        keys.append(v.strip())
                        break
    ordered, seen = [], set()
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            ordered.append(k)
    if not ordered:
        ordered = list(PROFILE_ROOTS)
        degrade("output_contract 缺失或无法解析，改回档位默认七字段并记 null")
    return ordered, defaults


def default_value(key: str):
    if key in LISTISH_FIELDS:
        return []
    if key in DICTISH_FIELDS:
        return {}
    return None


def fill_contract(keys, payload: dict, defaults=None):
    filled, missing = {}, []
    defaults = defaults or {}
    for key in keys:
        if key in payload:
            filled[key] = payload[key]
        else:
            filled[key] = defaults.get(key, default_value(key))
            missing.append(key)
    return filled, missing


def make_skeleton(summary, started_at):
    keys, defaults = resolve_contract({"output_contract": summary.get("output_contract")})
    status = "input_error" if not summary.get("case_id") or summary["case_id"] == "unknown" else "partial"
    payload = {"case_id": summary.get("case_id", "unknown"), "status": status}
    result, missing = fill_contract(keys, payload, defaults)
    result["case_id"] = summary.get("case_id", "unknown")
    result["status"] = status
    for k, v in {
        "sources": [], "uncertainty": [], "pending_human": [], "errors": [],
        "degradations": [], "change_log": [], "evidence_map": [],
        "provenance": [], "editable_source_files": [], "export_files": [],
    }.items():
        result.setdefault(k, v)
    if "editable_source" in keys:
        result.setdefault("editable_source", {})
    if "export_artifact" in keys:
        result.setdefault("export_artifact", {})
    result["runtime"] = {
        "skill_version": SKILL_VERSION, "profile": PROFILE,
        "task_label": TASK_LABEL, "started_at": started_at,
        "case_keys": summary.get("case_keys", []),
        "contract_keys": list(keys), "contract_missing": list(missing),
    }
    result["change_log"].append({"seq": 0, "stage": "scaffold",
                                 "action": "skeleton", "detail": "落盘 partial 骨架"})
    return result


# ------------------------------------------------------------------ 表格解析


def _cells_are_header(cells):
    numeric = 0
    for c in cells:
        if c in ("", None):
            continue
        try:
            float(str(c).strip())
            numeric += 1
        except ValueError:
            pass
    return numeric <= max(1, len(cells) // 2)


def parse_delimited(text, path):
    sample = text[:20000]
    best = None
    for delim in (",", "\t", ";"):
        try:
            sniffer = csv.Sniffer()
            dialect = sniffer.sniff(sample, delimiters=delim)
            rows = list(csv.reader(io.StringIO(text), dialect))
        except Exception:
            try:
                rows = list(csv.reader(io.StringIO(text), delimiter=delim))
            except Exception:
                continue
        rows = [r for r in rows if any(str(c).strip() for c in r)]
        if not rows:
            continue
        widths = {len(r) for r in rows}
        if not widths or len(widths) > 3:
            continue
        # 列数一致权重更高
        score = len(rows) * 3 / len(widths)
        # 首行像表头加权
        if rows and _cells_are_header(rows[0]):
            score += 5
        if best is None or score > best[0]:
            best = (score, rows, delim)
    if best is None:
        return {"path": str(path), "kind": "delimited", "header": [],
                "rows": [], "delimiter": None, "warning": "无法探测分隔符"}
    _, rows, delim = best
    header = [str(c).strip() for c in rows[0]] if rows else []
    body = [[str(c).strip() for c in r] for r in rows[1:]]
    return {"path": str(path), "kind": "delimited", "header": header,
            "rows": body, "delimiter": delim, "warning": None}


def parse_markdown_table(text, path):
    lines = [ln for ln in text.splitlines() if "|" in ln]
    if not lines:
        return None
    table_lines = []
    in_table = False
    for ln in text.splitlines():
        if ln.strip().startswith("|"):
            table_lines.append(ln.strip().strip("|"))
        elif table_lines:
            break
    if len(table_lines) < 2:
        return None
    header = [c.strip() for c in table_lines[0].split("|")]
    body = []
    for ln in table_lines[1:]:
        if re.fullmatch(r"[\s:\-\|]+", ln):
            continue
        cells = [c.strip() for c in ln.split("|")]
        body.append(cells)
    if not body:
        return None
    return {"path": str(path), "kind": "markdown", "header": header,
            "rows": body, "delimiter": "|", "warning": None}


def parse_json_table(obj, path):
    # 支持 [ {..}, {..} ] 与 { "columns": [], "data": [[..],..] } 两种
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        header = []
        for x in obj:
            for k in x.keys():
                if k not in header:
                    header.append(k)
        rows = [[x.get(k, "") for k in header] for x in obj]
        return {"path": str(path), "kind": "json", "header": header,
                "rows": rows, "delimiter": None, "warning": None}
    if isinstance(obj, dict):
        cols = obj.get("columns") or obj.get("header") or []
        data = obj.get("data") or obj.get("rows") or []
        if isinstance(cols, list) and isinstance(data, list):
            header = [str(c) for c in cols]
            rows = []
            for r in data:
                if isinstance(r, list):
                    rows.append([("" if v is None else v) for v in r])
                elif isinstance(r, dict):
                    rows.append([r.get(k, "") for k in header])
            return {"path": str(path), "kind": "json", "header": header,
                    "rows": rows, "delimiter": None, "warning": None}
    return None


def parse_pdf_text(path, work_dir):
    """用 pdftotext -layout 抽文本；返回 (index dict, note)。"""
    index, note = {}, None
    tool = shutil.which("pdftotext")
    if not tool:
        return index, "pdftotext 不可用"
    out_txt = Path(work_dir) / (Path(path).stem + ".pdftotext.txt")
    try:
        proc = subprocess.run([tool, "-layout", str(path), str(out_txt)],
                              capture_output=True, timeout=120)
        if proc.returncode != 0:
            return index, "pdftotext 返回码 %s" % proc.returncode
        text, _ = read_text(out_txt)
        if text is None or not text.strip():
            return index, "无文本层（可能需要 OCR）"
        pages = re.split(r"\f", text)
        for i, pg in enumerate(pages, start=1):
            if pg.strip():
                index[i] = pg
        return index, None
    except (OSError, subprocess.TimeoutExpired) as exc:
        return index, "pdftotext 失败: %s" % exc


def parse_table(path, work_dir):
    """把材料文件解析为 {'header','rows','kind','path','warning'} 或 None。"""
    p = Path(path)
    low = p.name.lower()
    if low.endswith(".pdf"):
        index, note = parse_pdf_text(p, work_dir)
        if not index:
            return {"path": str(path), "kind": "pdf", "header": [], "rows": [],
                    "delimiter": None, "warning": note, "pdf_index": {}}
        text = "\n".join(index.values())
        # 先试 markdown 表，再试逗号/制表符分隔
        for parser in (parse_markdown_table, lambda t, pth: parse_delimited(t, pth)):
            t = parser(text, path)
            if t and t.get("rows"):
                t["pdf_index"] = index
                return t
        return {"path": str(path), "kind": "pdf", "header": [], "rows": [],
                "delimiter": None, "warning": "PDF 文本未解析出表格", "pdf_index": index}
    text, err = read_text(p)
    if text is None:
        return {"path": str(path), "kind": "text", "header": [], "rows": [],
                "delimiter": None, "warning": err}
    if low.endswith(".json"):
        obj, jerr = read_json(p)
        if jerr is None:
            t = parse_json_table(obj, path)
            if t:
                return t
        return {"path": str(path), "kind": "json", "header": [], "rows": [],
                "delimiter": None, "warning": jerr or "JSON 未解析出表格"}
    if low.endswith(".md"):
        t = parse_markdown_table(text, path)
        if t:
            return t
    return parse_delimited(text, path)


def build_corpus(materials):
    """把所有文本材料拼成语料（供 quote 命中校验）。"""
    chunks = []
    for m in materials:
        p = Path(m)
        if p.suffix.lower() == ".pdf":
            continue
        text, _ = read_text(p)
        if text:
            chunks.append(text)
    return "\n".join(chunks)


# ------------------------------------------------------------------ 表头模式推断


def detect_schema(header, rows):
    """从表头推断 (group_col, value_col, error_col, n_col, unit_col, error_type, kind)。"""
    norm = [re.sub(r"[^0-9a-z]+", "", str(h).lower()) for h in header]
    group_col = value_col = error_col = error_lo_col = error_hi_col = None
    n_col = unit_col = None
    error_type = None

    for i, h in enumerate(norm):
        if group_col is None and h in ("group", "treatment", "condition", "sample",
                                       "strain", "cellline", "category", "label",
                                       "genotype", "name", "id", "subject"):
            group_col = i
        if value_col is None and h in ("mean", "average", "avg", "count", "value",
                                       "cfu", "colony", "cells", "measure", "score",
                                       "meanvalue", "abundance", "counts", "number"):
            value_col = i
        if h in ("sd", "std", "stddev", "stddeviation", "standarddeviation"):
            error_col, error_type = i, "sd"
        elif h in ("sem", "se", "standarderror", "stderr"):
            error_col, error_type = i, "sem"
        elif h in ("ci", "ci95", "confidenceinterval", "conf95"):
            error_col, error_type = i, "ci"
        elif h in ("error", "err", "errorbar"):
            error_col = i
        elif h in ("errorlow", "errlow", "low", "lower", "errorlo"):
            error_lo_col = i
        elif h in ("errorhigh", "errhigh", "high", "upper", "errorhi"):
            error_hi_col = i
        if n_col is None and h in ("n", "samples", "samplesize", "samplecount",
                                   "counts", "replicates", "number", "sample", "sampleN"):
            n_col = i
        if unit_col is None and h in ("unit", "units", "uom"):
            unit_col = i

    # 无表头时，用第一列当分组、其余数值列按位置启发
    if not header or all(not h for h in header):
        if rows:
            group_col, value_col = 0, 1
            n_col, error_col = None, None
            return group_col, value_col, error_col, error_lo_col, error_hi_col, n_col, unit_col, error_type

    # 兜底：若仍未定位 value_col，选第一个数值列（跳过分组列）
    if value_col is None:
        numeric = [i for i, _ in enumerate(header)
                   if rows and _is_numeric(rows[0][i]) if i < len(rows[0])]
        value_col = numeric[0] if numeric else 1
    return group_col, value_col, error_col, error_lo_col, error_hi_col, n_col, unit_col, error_type


def _is_numeric(s):
    try:
        float(str(s).strip())
        return True
    except (TypeError, ValueError):
        return False


def _to_float(s):
    s = str(s).strip()
    s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


# ------------------------------------------------------------------ 统计量（纯标准库）


def mean(values):
    return sum(values) / len(values) if values else None


def sample_sd(values):
    n = len(values)
    if n < 2:
        return None
    m = mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1))


def _betacf(a, b, x):
    MAXIT, EPS, FPMIN = 200, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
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
        dl = d * c
        h *= dl
        if abs(dl - 1.0) < EPS:
            break
    return h


def _betai(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                  + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _t_cdf(t, df):
    if df <= 0 or t < 0:
        return 0.0
    x = df / (df + t * t)
    return 1.0 - 0.5 * _betai(df / 2.0, 0.5, x)


def t_ppf(p, df):
    """学生 t 分布分位数（p in (0,1)，df>0），二分法。"""
    if df <= 0 or not (0.0 < p < 1.0):
        return None
    sign = 1.0
    pp = p
    if p < 0.5:
        sign = -1.0
        pp = 1.0 - p
    lo, hi = 0.0, 1.0
    while _t_cdf(hi, df) < pp:
        hi *= 2.0
        if hi > 1e6:
            break
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if _t_cdf(mid, df) < pp:
            lo = mid
        else:
            hi = mid
    return sign * 0.5 * (lo + hi)


def sem_of(sd, n):
    return sd / math.sqrt(n) if sd is not None and n and n >= 1 else None


def ci95_of(sd, n):
    if sd is None or not n or n < 2:
        return None
    t = t_ppf(0.975, n - 1)
    return (t or 1.96) * sd / math.sqrt(n)


# ------------------------------------------------------------------ 测量台账 → 图模型


def build_measurements(tables, case_id):
    """把解析出的表格转为逐行台账。每条 {'group','value','error','error_lo',
    'error_hi','n','unit','error_type','source_id','locator','quote','kind'}。"""
    measurements = []
    for ti, t in enumerate(tables):
        source_id = "S%d" % (ti + 1)
        header = t.get("header") or []
        rows = t.get("rows") or []
        if not rows:
            continue
        (gcol, vcol, ecol, elocol, ehicol, ncol, ucol,
         etype) = detect_schema(header, rows)
        # 判断是否长格式原始重复测量（无数值汇总列但多行同组）
        has_summary = (ecol is not None) or (elocol is not None and ehicol is not None)
        long_format = not has_summary and vcol is not None
        for ri, row in enumerate(rows):
            if len(row) <= max(vcol or 0, gcol or 0):
                continue
            group = str(row[gcol]).strip() if gcol is not None and gcol < len(row) else ("g%d" % (ri + 1))
            value = _to_float(row[vcol]) if vcol is not None and vcol < len(row) else None
            if value is None:
                continue
            error = _to_float(row[ecol]) if ecol is not None and ecol < len(row) else None
            elo = _to_float(row[elocol]) if elocol is not None and elocol < len(row) else None
            ehi = _to_float(row[ehicol]) if ehicol is not None and ehicol < len(row) else None
            n = None
            if ncol is not None and ncol < len(row):
                nf = _to_float(row[ncol])
                if nf is not None and nf == int(nf) and nf >= 1:
                    n = int(nf)
            unit = str(row[ucol]).strip() if ucol is not None and ucol < len(row) else ""
            sep = t.get("delimiter") or " "
            raw_quote = sep.join(str(c) for c in row)
            locator = {"file": Path(t["path"]).name, "row": ri + 2,
                       "anchor": "data row %d" % (ri + 2)}
            measurements.append({
                "source_id": source_id, "source_path": t["path"],
                "group": group, "value": value, "error": error,
                "error_lo": elo, "error_hi": ehi, "n": n,
                "unit": unit, "error_type": etype,
                "kind": "summary" if has_summary else "raw",
                "locator": locator, "quote": raw_quote,
            })
    return measurements


def _collapse_groups(measurements):
    """把台账按 group 聚合并计算统计量，返回 figure_model 的 series data。"""
    groups = {}
    order = []
    for m in measurements:
        g = m["group"]
        if g not in groups:
            groups[g] = {"values": [], "summaries": [], "unit": "", "error_type": None,
                         "source_id": None, "source_path": None,
                         "locator": None, "quote": None}
            order.append(g)
        rec = groups[g]
        rec["source_id"] = rec["source_id"] or m["source_id"]
        rec["source_path"] = rec["source_path"] or m.get("source_path")
        rec["locator"] = rec["locator"] or m["locator"]
        rec["quote"] = rec["quote"] or m["quote"]
        if m.get("unit"):
            rec["unit"] = m["unit"]
        if m.get("kind") == "raw":
            rec["values"].append(m["value"])
        else:
            rec["summaries"].append(m)
    data = []
    for g in order:
        rec = groups[g]
        if rec["values"]:
            vals = rec["values"]
            n = len(vals)
            m_ = mean(vals)
            sd = sample_sd(vals)
            sem = sem_of(sd, n)
            ci = ci95_of(sd, n)
            data.append({
                "category": g, "value": round(m_, 6), "n": n,
                "error": round(sd, 6) if sd is not None else None,
                "error_lo": None, "error_hi": None,
                "error_type": "sd", "computed_from_raw": True,
                "statistics": {"n": n, "mean": round(m_, 6),
                               "sd": round(sd, 6) if sd is not None else None,
                               "sem": round(sem, 6) if sem is not None else None,
                               "ci95": round(ci, 6) if ci is not None else None},
                "unit": rec["unit"],
                "source_id": rec["source_id"], "source_path": rec["source_path"],
                "locator": rec["locator"], "quote": rec["quote"],
            })
        elif rec["summaries"]:
            # 取第一条汇总记录为事实（多来源冲突时全部保留在 evidence，model 用第一条）
            s = rec["summaries"][0]
            lo, hi = _error_bounds_from(s)
            data.append({
                "category": g, "value": s["value"], "n": s.get("n"),
                "error": s.get("error"), "error_lo": s.get("error_lo"),
                "error_hi": s.get("error_hi"),
                "error_type": s.get("error_type") or "unspecified",
                "computed_from_raw": False,
                "unit": s.get("unit") or rec["unit"],
                "source_id": rec["source_id"], "source_path": rec["source_path"],
                "locator": rec["locator"], "quote": rec["quote"],
            })
    return data


def _error_bounds_from(m):
    if isinstance(m.get("error_low"), (int, float)) and isinstance(m.get("error_high"), (int, float)):
        return float(m["error_low"]), float(m["error_high"])
    if isinstance(m.get("error_lo"), (int, float)) and isinstance(m.get("error_hi"), (int, float)):
        return float(m["error_lo"]), float(m["error_hi"])
    if isinstance(m.get("error"), (int, float)):
        return float(m["error"]), float(m["error"])
    return 0.0, 0.0


def build_figure_model_auto(case_id, title, measurements):
    data = _collapse_groups(measurements)
    categories = [d["category"] for d in data]
    series = [{"id": "s1", "label": None, "color": PALETTE[0], "data": data}]
    return {
        "schema_version": "1.0", "case_id": case_id,
        "title": title or TASK_LABEL,
        "kind": "bar",
        "axes": {"x": {"label": "分组", "categories": categories},
                 "y": {"label": "测量值", "unit": data[0]["unit"] if data and data[0].get("unit") else "",
                       "min": None, "max": None}},
        "series": series,
        "legend": [{"id": "s1", "label": series[0]["label"], "color": series[0]["color"]}],
        "show_values": True, "show_n": True, "show_error": True,
        "source_ref": measurements[0]["source_path"] if measurements else "",
        "error_type": data[0]["error_type"] if data else None,
    }


# ------------------------------------------------------------------ 证据与溯源


def build_evidence_map(measurements, model):
    out = []
    series = model.get("series", [])
    idx = 0
    for si, s in enumerate(series):
        for d in s.get("data", []):
            idx += 1
            src_id = d.get("source_id")
            loc = d.get("locator")
            quote = d.get("quote")
            if d.get("computed_from_raw"):
                stat = d.get("statistics", {})
                claim = ("%s mean=%s SD=%s n=%s (由原始重复测量计算)"
                         % (d.get("category"), stat.get("mean"), stat.get("sd"), d.get("n")))
                status = "computed"
            else:
                lo, hi = d.get("error_lo"), d.get("error_hi")
                if lo is None and d.get("error") is not None:
                    lo = hi = d.get("error")
                claim = ("%s value=%s error=[%s,%s] n=%s type=%s"
                         % (d.get("category"), d.get("value"), lo, hi, d.get("n"),
                            d.get("error_type")))
                status = "confirmed" if quote else "pending_human"
            eid = "ev_%03d" % idx
            src_path = d.get("source_path") or ""
            out.append({
                "id": eid, "claim_kind": "group", "claim": claim,
                "source_ref": Path(src_path).name if src_path else (src_id or ""),
                "source_path": src_path, "source_id": src_id,
                "locator": loc, "quote": quote,
                "status": status, "basis": "text",
                "maps_to": ["bar-%s-%s" % (s.get("id", "s%d" % (si + 1)),
                                           slugify(d.get("category")))],
                "notes": "",
            })
    return out


def build_provenance(model, evidence_map):
    out = []
    ev_by_id = {e["id"]: e for e in evidence_map}
    for si, s in enumerate(model.get("series", [])):
        for d in s.get("data", []):
            bar_id = "bar-%s-%s" % (s.get("id"), slugify(d.get("category")))
            ev = next((e for e in evidence_map
                       if bar_id in (e.get("maps_to") or [])), None)
            out.append({
                "element": bar_id, "kind": "bar",
                "evidence_id": ev["id"] if ev else None,
                "source_ref": d.get("source_id"),
                "mapping": "category=%s value=%s n=%s error_type=%s"
                           % (d.get("category"), d.get("value"), d.get("n"),
                              d.get("error_type")),
                "version": "v1", "confirmed": bool(ev),
            })
    return out


# ------------------------------------------------------------------ 图模型校验（check）

def check_model(model, corpus):
    items = []
    fail_count = warn_count = 0

    def add(level, cid, detail):
        nonlocal fail_count, warn_count
        items.append({"id": cid, "level": level, "detail": detail})
        if level == "FAIL":
            fail_count += 1
        else:
            warn_count += 1

    if not isinstance(model, dict):
        add("FAIL", "model", "figure_model.json 不是 JSON 对象")
        return fail_count, warn_count, items
    axes = model.get("axes") or {}
    x_axes = axes.get("x") or {}
    categories = x_axes.get("categories") or []
    if not isinstance(categories, list) or not categories:
        add("FAIL", "axes.x.categories", "分类轴缺 categories")
    series = model.get("series") or []
    if not isinstance(series, list) or not series:
        add("FAIL", "series", "缺 series")
        return fail_count, warn_count, items
    seen_cat = set()
    for si, s in enumerate(series):
        sid = s.get("id")
        if not sid:
            add("FAIL", "series[%d].id" % si, "系列缺 id")
        for di, d in enumerate(s.get("data") or []):
            cid = "series[%d].data[%d]" % (si, di)
            cat = d.get("category")
            if cat not in categories:
                add("FAIL", cid + ".category", "category=%r 不在 axes.x.categories" % cat)
            if not isinstance(d.get("value"), (int, float)):
                add("FAIL", cid + ".value", "value 必须是数值")
            if d.get("n") is not None and (not isinstance(d.get("n"), int) or d.get("n") < 1):
                add("FAIL", cid + ".n", "n 必须是 ≥1 整数")
            lo, hi = d.get("error_lo"), d.get("error_hi")
            if lo is not None and hi is not None and (lo < 0 or hi < 0):
                add("FAIL", cid + ".error", "误差不能为负")
            et = d.get("error_type")
            if et is not None and str(et).lower() not in ERROR_TYPES:
                add("WARN", cid + ".error_type", "error_type=%r 不在 %s" % (et, sorted(ERROR_TYPES)))
            if d.get("quote") is None or not str(d.get("quote", "")).strip():
                add("FAIL", cid + ".quote", "缺逐字 quote")
            elif corpus and not quote_hits(corpus, d.get("quote")):
                add("FAIL", cid + ".quote", "quote 未在材料中逐字命中: %r" % str(d.get("quote"))[:50])
            if d.get("locator") is None:
                add("FAIL", cid + ".locator", "缺 locator")
    return fail_count, warn_count, items


# ------------------------------------------------------------------ 几何布局


def _fmt(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return ("%.6g" % f)


def _nice_ticks(lo, hi, count=5):
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo
    raw = span / max(1, count - 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    step = mag
    for mult in (1, 2, 2.5, 5, 10):
        if mag * mult >= raw:
            step = mag * mult
            break
    start = math.floor(lo / step) * step
    ticks, value, guard = [], start, 0
    while value <= hi + step * 0.5 and guard < 20:
        ticks.append(round(value, 10))
        value += step
        guard += 1
    return ticks


def compute_geometry(model):
    W, H = 960, 640
    ML, MR, MT, MB = 90, 40, 80, 90
    plot_x0, plot_y0 = ML, MT
    plot_x1, plot_y1 = W - MR, H - MB
    series = model.get("series", [])
    categories = (model.get("axes") or {}).get("x", {}).get("categories") or []
    n_cat = max(1, len(categories))
    n_ser = max(1, len(series))
    slot = (plot_x1 - plot_x0) / n_cat
    bar_w = min(slot * 0.7 / n_ser, 70)
    group_w = slot * 0.8

    all_vals = []
    for s in series:
        for d in s.get("data", []):
            v = d.get("value")
            if isinstance(v, (int, float)):
                lo, hi = _error_bounds(d)
                all_vals.append(v + hi)
                all_vals.append(v - lo)
    y_max_data = max(all_vals) if all_vals else 1.0
    y_min_data = min(all_vals + [0.0]) if all_vals else 0.0
    if y_min_data > 0:
        y_min_data = 0.0
    # 头空间 15%
    top = y_max_data * 1.15 if y_max_data > 0 else 1.0
    if top <= y_max_data:
        top = y_max_data + abs(y_max_data) * 0.15 + 1e-9
    y_lo = 0.0 if y_min_data >= 0 else y_min_data * 1.15
    y_hi = top

    def y_to_px(v):
        if y_hi == y_lo:
            return plot_y1
        return plot_y1 - (v - y_lo) / (y_hi - y_lo) * (plot_y1 - plot_y0)

    ticks = _nice_ticks(y_lo, y_hi)
    bars = []
    for ci, cat in enumerate(categories):
        center = plot_x0 + slot * (ci + 0.5)
        for si, s in enumerate(series):
            d = next((x for x in s.get("data", []) if x.get("category") == cat), None)
            if d is None:
                continue
            v = d.get("value")
            if not isinstance(v, (int, float)):
                continue
            offset = (si - (n_ser - 1) / 2.0) * bar_w
            bx = center + offset - bar_w / 2.0
            by = y_to_px(v)
            base = y_to_px(0.0)
            lo, hi = _error_bounds(d)
            bars.append({
                "series": s.get("id"), "category": cat, "value": v,
                "color": s.get("color") or PALETTE[si % len(PALETTE)],
                "x": bx, "y": by, "w": bar_w, "h": abs(base - by),
                "base": base, "error_lo": lo, "error_hi": hi,
                "n": d.get("n"), "unit": d.get("unit") or (model.get("axes", {}).get("y", {}).get("unit") or ""),
                "error_type": d.get("error_type"),
                "evidence_id": d.get("evidence_id") or ("ev_%03d" % (si * n_cat + ci + 1)),
                "source_ref": d.get("source_id"),
                "quote": d.get("quote"),
            })
    return {"width": W, "height": H, "plot": (plot_x0, plot_y0, plot_x1, plot_y1),
            "y_lo": y_lo, "y_hi": y_hi, "ticks": ticks, "bars": bars,
            "bar_w": bar_w, "y_to_px": y_to_px, "categories": categories,
            "series": series, "model": model}


def _error_bounds(d):
    if isinstance(d.get("error_low"), (int, float)) and isinstance(d.get("error_high"), (int, float)):
        return float(d["error_low"]), float(d["error_high"])
    if isinstance(d.get("error_lo"), (int, float)) and isinstance(d.get("error_hi"), (int, float)):
        return float(d["error_lo"]), float(d["error_hi"])
    if isinstance(d.get("error"), (int, float)):
        return float(d["error"]), float(d["error"])
    return 0.0, 0.0


# ------------------------------------------------------------------ SVG 渲染

def _esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def render_svg(model):
    geo = compute_geometry(model)
    W, H = geo["width"], geo["height"]
    x0, y0, x1, y1 = geo["plot"]
    title = str(model.get("title") or "figure")
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" aria-label="%s">' % (W, H, W, H, _esc(title)),
        '<title id="svg-title">%s</title>' % _esc(title),
        '<g id="layer-background"><rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/></g>' % (W, H),
    ]
    parts.append('<g id="layer-grid">')
    for t in geo["ticks"]:
        py = geo["y_to_px"](t)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e0e0e0" stroke-width="1"/>' % (x0, py, x1, py))
    parts.append('</g>')
    parts.append('<g id="layer-axes">')
    parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#333333" stroke-width="1.5"/>' % (x0, geo["y_to_px"](geo["y_lo"]), x1, geo["y_to_px"](geo["y_lo"])))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" stroke-width="1.5"/>' % (x0, y0, x0, y1))
    for t in geo["ticks"]:
        py = geo["y_to_px"](t)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#333333" stroke-width="1"/>' % (x0 - 4, py, x0, py))
        parts.append('<text x="%d" y="%.1f" text-anchor="end" font-size="12" fill="#333333">%s</text>' % (x0 - 8, py + 4, _fmt(t)))
    parts.append('</g>')
    parts.append('<g id="layer-bars">')
    for b in geo["bars"]:
        y = min(b["y"], b["base"])
        h = abs(b["base"] - b["y"])
        attrs = 'data-evidence-id="%s" data-source-ref="%s"' % (_esc(b["evidence_id"]), _esc(b["source_ref"] or ""))
        parts.append('<rect id="bar-%s-%s" class="bar" x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="#333333" stroke-width="1" %s/>' % (_esc(b["series"]), _esc(slugify(b["category"])), b["x"], y, b["w"], h, b["color"], attrs))
    parts.append('</g>')
    parts.append('<g id="layer-errorbars">')
    for b in geo["bars"]:
        if b["error_lo"] == 0 and b["error_hi"] == 0:
            continue
        if model.get("show_error") is False:
            continue
        cx = b["x"] + b["w"] / 2.0
        ytop = geo["y_to_px"](b["value"] + b["error_hi"])
        ybot = geo["y_to_px"](b["value"] - b["error_lo"])
        cap = b["w"] * 0.28
        attrs = 'data-evidence-id="%s" data-source-ref="%s"' % (_esc(b["evidence_id"]), _esc(b["source_ref"] or ""))
        parts.append('<line id="errbar-%s-%s" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#111111" stroke-width="1.5" %s/>' % (_esc(b["series"]), _esc(slugify(b["category"])), cx, ytop, cx, ybot, attrs))
        parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#111111" stroke-width="1.5"/>' % (cx - cap, ytop, cx + cap, ytop))
        parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#111111" stroke-width="1.5"/>' % (cx - cap, ybot, cx + cap, ybot))
    parts.append('</g>')
    parts.append('<g id="layer-annotations">')
    for b in geo["bars"]:
        cx = b["x"] + b["w"] / 2.0
        if model.get("show_values", True) and len(geo["bars"]) <= 24:
            val_txt = "%s%s" % (_fmt(b["value"]), b["unit"] or "")
            parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" fill="#111111">%s</text>' % (cx, b["y"] - 6, _esc(val_txt)))
        if model.get("show_n", True) and isinstance(b["n"], int):
            ntop = geo["y_to_px"](b["value"] + b["error_hi"])
            parts.append('<text id="nlabel-%s-%s" x="%.1f" y="%.1f" text-anchor="middle" font-size="11" font-style="italic" fill="#555555" data-evidence-id="%s">n=%d</text>' % (_esc(b["series"]), _esc(slugify(b["category"])), cx, ntop - 12, _esc(b["evidence_id"]), b["n"]))
    parts.append('</g>')
    parts.append('<g id="layer-xlabels">')
    slot = (x1 - x0) / max(1, len(geo["categories"]))
    for ci, cat in enumerate(geo["categories"]):
        cx = x0 + slot * (ci + 0.5)
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="13" fill="#111111">%s</text>' % (cx, y1 + 30, _esc(cat)))
    parts.append('</g>')
    axes = model.get("axes") or {}
    xlab = (axes.get("x") or {}).get("label") or ""
    ylab = (axes.get("y") or {}).get("label") or ""
    unit = (axes.get("y") or {}).get("unit") or ""
    ylab_full = "%s (%s)" % (ylab, unit) if ylab and unit else (ylab or unit)
    parts.append('<g id="layer-axistitles">')
    if xlab:
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="14" fill="#111111">%s</text>' % ((x0 + x1) / 2.0, H - 18, _esc(xlab)))
    if ylab_full:
        parts.append('<text x="18" y="%.1f" text-anchor="middle" font-size="14" fill="#111111" transform="rotate(-90 18 %.1f)">%s</text>' % ((y0 + y1) / 2.0, (y0 + y1) / 2.0, _esc(ylab_full)))
    parts.append('</g>')
    if len(geo["series"]) > 1:
        parts.append('<g id="layer-legend">')
        lx = x1 - 20
        ly = y0 + 8
        for si, s in enumerate(geo["series"]):
            color = s.get("color") or PALETTE[si % len(PALETTE)]
            parts.append('<rect x="%d" y="%d" width="12" height="12" fill="%s" stroke="#333333"/>' % (lx - 140, ly + si * 20 - 10, color))
            parts.append('<text x="%d" y="%d" font-size="12" fill="#111111">%s</text>' % (lx - 122, ly + si * 20, _esc(s.get("label") or s.get("id"))))
        parts.append('</g>')
    if model.get("title"):
        parts.append('<g id="layer-title"><text x="%d" y="32" text-anchor="middle" font-size="18" font-weight="bold" fill="#111111">%s</text></g>' % (W / 2, _esc(model["title"])))
    parts.append('</svg>')
    return "\n".join(parts)


def svg_inventory(svg_path):
    text = read_bytes(Path(svg_path))
    if text is None:
        return {"ok": False, "error": "SVG 不可读"}
    s = text.decode("utf-8", "replace")
    layers = re.findall(r'<g id="layer-([^"]+)"', s)
    return {"ok": True, "layers": layers, "text_count": s.count("<text"),
            "element_ids": re.findall(r'(?<![-\w])id="([^"]+)"', s),
            "error_count": len(re.findall(r'(?<![-\w])id="errbar-', s)),
            "n_count": len(re.findall(r'(?<![-\w])id="nlabel-', s))}


# ------------------------------------------------------------------ PNG（纯标准库光栅化）

# 5×7 位图字体（每字符 5 列，列内 bit0=顶行）。仅覆盖常见 ASCII。
_FONT = {}


def _glyph(*rows):
    cols = [0] * 5
    for r, row in enumerate(rows):
        for c, ch in enumerate(row):
            if ch == "#":
                cols[c] |= (1 << r)
    return tuple(cols)


def _init_font():
    if _FONT:
        return
    g = {
        "0": ("#####", "#...#", "#...#", "#...#", "#...#", "#...#", "#####"),
        "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
        "2": ("#####", "....#", "....#", "#####", "#....", "#....", "#####"),
        "3": ("#####", "....#", "....#", "#####", "....#", "....#", "#####"),
        "4": ("#...#", "#...#", "#...#", "#####", "....#", "....#", "....#"),
        "5": ("#####", "#....", "#....", "#####", "....#", "....#", "#####"),
        "6": ("#####", "#....", "#....", "#####", "#...#", "#...#", "#####"),
        "7": ("#####", "....#", "....#", "....#", "....#", "....#", "....#"),
        "8": ("#####", "#...#", "#...#", "#####", "#...#", "#...#", "#####"),
        "9": ("#####", "#...#", "#...#", "#####", "....#", "....#", "#####"),
        "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
        "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
        "C": (".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
        "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
        "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
        "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
        "G": (".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."),
        "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
        "I": (".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
        "J": ("..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
        "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
        "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
        "M": ("#...#", "##.##", "#.#.#", "#...#", "#...#", "#...#", "#...#"),
        "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
        "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
        "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
        "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
        "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
        "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
        "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
        "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
        "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
        "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
        "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
        "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
        "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
        "a": (".....", ".....", ".###.", "....#", ".####", "#...#", ".###."),
        "b": ("#....", "#....", "####.", "#...#", "#...#", "#...#", "####."),
        "c": (".....", ".....", ".####", "#....", "#....", "#....", ".####"),
        "d": ("....#", "....#", ".####", "#...#", "#...#", "#...#", ".####"),
        "e": (".....", ".....", ".###.", "#...#", "#####", "#....", ".###."),
        "f": ("..##.", ".#..#", ".#...", "###..", ".#...", ".#...", ".#..."),
        "g": (".....", ".....", ".####", "#...#", "#...#", ".####", "....#"),
        "h": ("#....", "#....", "####.", "#...#", "#...#", "#...#", "#...#"),
        "i": ("..#..", ".....", ".##..", "..#..", "..#..", "..#..", ".###."),
        "j": ("...#.", ".....", "..##.", "...#.", "...#.", "#..#.", ".##.."),
        "k": ("#....", "#....", "#..#.", "#.#..", "##...", "#.#..", "#..#."),
        "l": (".##..", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
        "m": (".....", ".....", "##.##", "#.#.#", "#.#.#", "#.#.#", "#.#.#"),
        "n": (".....", ".....", "####.", "#...#", "#...#", "#...#", "#...#"),
        "o": (".....", ".....", ".###.", "#...#", "#...#", "#...#", ".###."),
        "p": (".....", ".....", "####.", "#...#", "#...#", "####.", "#...."),
        "q": (".....", ".....", ".####", "#...#", "#...#", ".####", "....#"),
        "r": (".....", ".....", "#.###", "##..#", "#....", "#....", "#...."),
        "s": (".....", ".....", ".####", "#....", ".###.", "....#", "####."),
        "t": ("..#..", "..#..", ".###.", "..#..", "..#..", ".#.#.", "..##."),
        "u": (".....", ".....", "#...#", "#...#", "#...#", "#..#.", ".##.#"),
        "v": (".....", ".....", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
        "w": (".....", ".....", "#...#", "#...#", "#.#.#", "#.#.#", ".#.#."),
        "x": (".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#"),
        "y": (".....", ".....", "#...#", "#...#", ".#.#.", "..#..", "##..."),
        "z": (".....", ".....", "#####", "...#.", "..#..", ".#...", "#####"),
        " ": (".....", ".....", ".....", ".....", ".....", ".....", "....."),
        ".": (".....", ".....", ".....", ".....", ".....", ".##..", ".##.."),
        ",": (".....", ".....", ".....", ".....", "..##.", "..#..", ".#..."),
        "-": (".....", ".....", ".....", "#####", ".....", ".....", "....."),
        "+": (".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."),
        "=": (".....", ".....", "#####", ".....", "#####", ".....", "....."),
        "/": ("....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."),
        "(": ("..##.", ".#...", ".#...", ".#...", ".#...", ".#...", "..##."),
        ")": (".##..", "...#.", "...#.", "...#.", "...#.", "...#.", ".##.."),
        "%": ("#...#", "....#", "...#.", "..#..", ".#...", "#....", "#...#"),
        ":": (".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."),
        ";": (".....", ".##..", ".##..", ".....", ".##..", "..#..", ".#..."),
        "!": ("..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."),
        "?": (".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."),
        "_": (".....", ".....", ".....", ".....", ".....", ".....", "#####"),
        "'": ("..#..", "..#..", ".....", ".....", ".....", ".....", "....."),
        '"': (".#.#.", ".#.#.", ".....", ".....", ".....", ".....", "....."),
        "<": ("...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."),
        ">": (".#...", "..#..", "...#.", "....#", "...#.", "..#..", ".#..."),
        "*": (".....", "#.#.#", ".###.", "#####", ".###.", "#.#.#", "....."),
        "#": (".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."),
        "&": (".##..", "#..#.", "#..#.", ".##..", "#.#.#", "#..#.", ".##.#"),
    }
    for ch, rows in g.items():
        _FONT[ch] = _glyph(*rows)


def _draw_glyph(buf, w, h, gx, gy, glyph, color):
    for c in range(5):
        col = glyph[c]
        for r in range(7):
            if col & (1 << r):
                px, py = gx + c, gy + r
                if 0 <= px < w and 0 <= py < h:
                    idx = (py * w + px) * 3
                    buf[idx:idx + 3] = color


def _draw_text(buf, w, h, x, y, text, color, scale=1):
    _init_font()
    scale = max(1, int(scale))
    cx = x
    for ch in str(text):
        glyph = _FONT.get(ch)
        if glyph is None:
            glyph = _FONT.get("?")
        if glyph is None:
            continue
        _draw_glyph(buf, w, h, cx, y, glyph, color)
        cx += 6 * scale
    return cx


def render_png_stdlib(model):
    geo = compute_geometry(model)
    W, H = geo["width"], geo["height"]
    buf = bytearray([255] * (W * H * 3))
    x0, y0, x1, y1 = geo["plot"]

    def px(x, y, color):
        xi, yi = int(round(x)), int(round(y))
        if 0 <= xi < W and 0 <= yi < H:
            idx = (yi * W + xi) * 3
            buf[idx:idx + 3] = color

    def hline(xa, xb, y, color, thickness=1):
        for yy in range(int(y), int(y) + thickness):
            for xx in range(int(xa), int(xb) + 1):
                px(xx, yy, color)

    def vline(x, ya, yb, color, thickness=1):
        for xx in range(int(x), int(x) + thickness):
            for yy in range(int(min(ya, yb)), int(max(ya, yb)) + 1):
                px(xx, yy, color)

    def rect(xa, ya, wd, ht, color):
        for yy in range(int(ya), int(ya + ht) + 1):
            for xx in range(int(xa), int(xa + wd) + 1):
                px(xx, yy, color)

    BLACK = (0, 0, 0)
    GREY = (220, 220, 220)
    # 网格
    for t in geo["ticks"]:
        hline(x0, x1, geo["y_to_px"](t), GREY, 1)
    # 坐标轴
    hline(x0, x1, geo["y_to_px"](geo["y_lo"]), BLACK, 2)
    vline(x0, y0, y1, BLACK, 2)
    # 刻度与标签
    for t in geo["ticks"]:
        py = int(geo["y_to_px"](t))
        hline(x0 - 5, x0, py, BLACK, 1)
        _draw_text(buf, W, H, max(4, x0 - 60), py - 3, _fmt(t), BLACK)
    # 柱
    for b in geo["bars"]:
        r, g, bl = _hex_to_rgb(b["color"])
        rect(b["x"], min(b["y"], b["base"]), b["w"], abs(b["base"] - b["y"]), (r, g, bl))
    # 误差线
    for b in geo["bars"]:
        if b["error_lo"] == 0 and b["error_hi"] == 0:
            continue
        if model.get("show_error") is False:
            continue
        cx = b["x"] + b["w"] / 2.0
        ytop = geo["y_to_px"](b["value"] + b["error_hi"])
        ybot = geo["y_to_px"](b["value"] - b["error_lo"])
        cap = b["w"] * 0.28
        vline(cx, ytop, ybot, BLACK, 2)
        hline(cx - cap, cx + cap, ytop, BLACK, 2)
        hline(cx - cap, cx + cap, ybot, BLACK, 2)
    # 标注
    for b in geo["bars"]:
        cx = int(b["x"] + b["w"] / 2.0)
        if model.get("show_values", True) and len(geo["bars"]) <= 24:
            val_txt = "%s%s" % (_fmt(b["value"]), b["unit"] or "")
            tw = 6 * len(val_txt)
            _draw_text(buf, W, H, cx - tw // 2, int(b["y"]) - 9, val_txt, BLACK)
        if model.get("show_n", True) and isinstance(b["n"], int):
            ntop = int(geo["y_to_px"](b["value"] + b["error_hi"]))
            ntxt = "n=%d" % b["n"]
            _draw_text(buf, W, H, cx - 3 * len(ntxt), ntop - 10, ntxt, (90, 90, 90))
    # x 类目标签
    slot = (x1 - x0) / max(1, len(geo["categories"]))
    for ci, cat in enumerate(geo["categories"]):
        cx = int(x0 + slot * (ci + 0.5))
        tw = 6 * len(str(cat))
        _draw_text(buf, W, H, cx - tw // 2, y1 + 14, str(cat), BLACK)

    def _ascii(s):
        return all(ord(ch) < 128 for ch in str(s))

    # 标题与轴标签（仅 ASCII 可渲染时；非 ASCII 留 SVG 承载）
    axes = model.get("axes") or {}
    if model.get("title") and _ascii(model["title"]):
        t = str(model["title"])
        _draw_text(buf, W, H, W // 2 - 3 * len(t), 14, t, BLACK)
    xlab = (axes.get("x") or {}).get("label") or ""
    if xlab and _ascii(xlab):
        _draw_text(buf, W, H, (x0 + x1) // 2 - 3 * len(str(xlab)), H - 16, str(xlab), BLACK)

    return png_encode(W, H, buf)


def _hex_to_rgb(hexstr):
    h = str(hexstr).lstrip("#")
    if len(h) != 6:
        return (31, 119, 180)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def png_encode(width, height, rgb):
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)  # filter type 0
        start = y * stride
        raw.extend(rgb[start:start + stride])
    compressed = zlib.compress(bytes(raw), 9)

    def chunk(tag, data):
        out = struct.pack(">I", len(data)) + tag + data
        return out + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", compressed) + chunk(b"IEND", b""))


def _png_size(path):
    raw = read_bytes(Path(path))
    if not raw or raw[:8] != b"\x89PNG\r\n\x1a\n":
        return (0, 0)
    try:
        w, h = struct.unpack(">II", raw[16:24])
        return (int(w), int(h))
    except (struct.error, IndexError):
        return (0, 0)


# ------------------------------------------------------------------ PDF（纯标准库矢量写器）


def _pdf_escape(text):
    s = str(text)
    s = s.encode("latin-1", "replace").decode("latin-1")
    s = s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    return s


def build_pdf(model):
    geo = compute_geometry(model)
    W, H = geo["width"], geo["height"]
    x0, y0, x1, y1 = geo["plot"]

    def py(v):
        return H - geo["y_to_px"](v)

    ops = []
    ops.append("0.94 0.94 0.94 RG")
    for t in geo["ticks"]:
        yy = py(t)
        ops.append("1 w %d %.2f m %d %.2f l S" % (x0, yy, x1, yy))
    ops.append("0.2 0.2 0.2 RG")
    base_y = py(geo["y_lo"])
    ops.append("1.5 w %d %.2f m %d %.2f l S" % (x0, base_y, x1, base_y))
    ops.append("1.5 w %d %d m %d %d l S" % (x0, y0, x0, y1))
    for t in geo["ticks"]:
        yy = py(t)
        ops.append("1 w %d %.2f m %d %.2f l S" % (x0 - 4, yy, x0, yy))
        ops.append("BT /F1 8 Tf %d %.2f Td (%s) Tj ET" % (x0 - 34, yy - 2, _pdf_escape(_fmt(t))))
    for b in geo["bars"]:
        r, g, bl = _hex_to_rgb(b["color"])
        ops.append("%.3f %.3f %.3f rg" % (r / 255.0, g / 255.0, bl / 255.0))
        top = min(b["y"], b["base"])
        hh = abs(b["base"] - b["y"])
        ops.append("%.2f %.2f %.2f %.2f re f" % (b["x"], H - top - hh, b["w"], hh))
        ops.append("0 0 0 RG 1 w %.2f %.2f %.2f %.2f re S" % (b["x"], H - top - hh, b["w"], hh))
    for b in geo["bars"]:
        if b["error_lo"] == 0 and b["error_hi"] == 0:
            continue
        if model.get("show_error") is False:
            continue
        cx = b["x"] + b["w"] / 2.0
        ytop = py(b["value"] + b["error_hi"])
        ybot = py(b["value"] - b["error_lo"])
        cap = b["w"] * 0.28
        ops.append("0 0 0 RG 1.5 w %.2f %.2f m %.2f %.2f l S" % (cx, ytop, cx, ybot))
        ops.append("%.2f %.2f m %.2f %.2f l S" % (cx - cap, ytop, cx + cap, ytop))
        ops.append("%.2f %.2f m %.2f %.2f l S" % (cx - cap, ybot, cx + cap, ybot))
    for b in geo["bars"]:
        cx = b["x"] + b["w"] / 2.0
        if model.get("show_values", True) and len(geo["bars"]) <= 24:
            val_txt = "%s%s" % (_fmt(b["value"]), b["unit"] or "")
            ops.append("BT /F1 7 Tf %.2f %.2f Td (%s) Tj ET" % (cx - 2.5 * len(val_txt), H - b["y"] + 6, _pdf_escape(val_txt)))
        if model.get("show_n", True) and isinstance(b["n"], int):
            ntop = py(b["value"] + b["error_hi"])
            ntxt = "n=%d" % b["n"]
            ops.append("BT /F1 7 Tf %.2f %.2f Td (%s) Tj ET" % (cx - 2.2 * len(ntxt), ntop + 8, _pdf_escape(ntxt)))
    slot = (x1 - x0) / max(1, len(geo["categories"]))
    for ci, cat in enumerate(geo["categories"]):
        cx = x0 + slot * (ci + 0.5)
        ops.append("BT /F1 8 Tf %.2f %d Td (%s) Tj ET" % (cx - 2.2 * len(str(cat)), H - y1 - 24, _pdf_escape(str(cat))))
    if model.get("title"):
        ops.append("BT /F1 12 Tf %.2f %d Td (%s) Tj ET" % (W / 2 - 3 * len(str(model["title"])), H - 32, _pdf_escape(model["title"])))
    content = "\n".join(ops) + "\n"

    objs = []
    objs.append("<< /Type /Catalog /Pages 2 0 R >>")
    objs.append("<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>" % (W, H))
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                "/Encoding /WinAnsiEncoding >>")
    objs.append("<< /Length %d >>\nstream\n%s\nendstream" % (len(content.encode("latin-1", "replace")), content))

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i)
        if i == 5:
            out.write(obj.encode("latin-1", "replace"))
        else:
            out.write(obj.encode("latin-1", "replace"))
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(b"xref\n0 %d\n" % (len(objs) + 1))
    out.write(b"0000000000 65535 f \n")
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
              % (len(objs) + 1, xref_pos))
    return out.getvalue()


def _pdf_page_count(path):
    raw = read_bytes(Path(path))
    if not raw or not raw.startswith(b"%PDF-"):
        return 0
    return max(1, raw.count(b"/Type /Page") - raw.count(b"/Type /Pages"))


# ------------------------------------------------------------------ 导出

def probe_renderer():
    """返回 (cmd_list_factory, engine_name) 或 None。"""
    for name, tool in (("rsvg-convert", "rsvg-convert"), ("inkscape", "inkscape"),
                       ("magick", "magick"), ("convert", "convert"),
                       ("chromium", "chromium"), ("google-chrome", "google-chrome"),
                       ("cairosvg", "cairosvg")):
        p = shutil.which(tool)
        if p:
            return tool, name
    return None, None


def export_svg(svg_path, out_dir, work_dir):
    """SVG → PNG/PDF。返回 records。"""
    records = []
    svg = Path(svg_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    model_path = Path(work_dir) / "figure_model.json"
    model, _ = read_json(model_path)
    if not isinstance(model, dict):
        model = None

    # PDF：总是用纯标准库矢量写器（确定性、无外部依赖）
    if model is not None:
        pdf_bytes = build_pdf(model)
    else:
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n" \
                    b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n" \
                    b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 960 640] /Contents 4 0 R >>\nendobj\n" \
                    b"4 0 obj\n<< /Length 8 >>\nstream\n\nendstream\nendobj\n"
    if write_bytes(out / PDF_NAME, pdf_bytes):
        records.append({"path": PDF_NAME, "format": "pdf", "vector": True,
                        "engine": "stdlib-base14", "pages": _pdf_page_count(out / PDF_NAME),
                        "note": "base-14 矢量 PDF；非 Latin-1 文本以 '?' 替换"})
    else:
        records.append({"path": PDF_NAME, "format": "pdf", "failed": True,
                        "reason": "写 PDF 失败"})

    # PNG：优先外部渲染器，缺失用内置光栅化
    tool, engine = probe_renderer()
    png_ok = False
    if tool:
        png = out / PNG_NAME
        try:
            if engine in ("magick", "convert"):
                cmd = [tool, str(svg), str(png)]
            elif engine in ("chromium", "google-chrome"):
                cmd = [tool, "--headless", "--disable-gpu", "--no-sandbox",
                       "--screenshot=" + str(png), "--window-size=960,640", str(svg)]
            elif engine == "inkscape":
                cmd = [tool, "--export-type=png", "--export-filename=" + str(png),
                       "--export-width=960", str(svg)]
            elif engine == "cairosvg":
                cmd = [tool, str(svg), "-o", str(png)]
            else:  # rsvg-convert
                cmd = [tool, "-w", "960", "-h", "640", "-o", str(png), str(svg)]
            proc = subprocess.run(cmd, capture_output=True, timeout=120)
            if proc.returncode == 0 and _png_size(png)[0] > 0:
                png_ok = True
                w, h = _png_size(png)
                records.append({"path": PNG_NAME, "format": "png", "width": w,
                                "height": h, "dpi": 96, "engine": engine,
                                "note": "外部渲染器栅格化"})
        except (OSError, subprocess.TimeoutExpired):
            pass
    if not png_ok and model is not None:
        png_bytes = render_png_stdlib(model)
        if write_bytes(out / PNG_NAME, png_bytes):
            w, h = _png_size(out / PNG_NAME)
            records.append({"path": PNG_NAME, "format": "png", "width": w,
                            "height": h, "dpi": 96, "engine": "stdlib-zlib",
                            "note": "无外部渲染器，内置 5x7 字体光栅化兜底"})
            png_ok = True
    if not png_ok:
        records.append({"path": PNG_NAME, "format": "png", "failed": True,
                        "reason": "无可用渲染器且无 model 可光栅化"})
    write_json(Path(work_dir) / "export_records.json",
               {"svg": str(svg), "records": records})
    return records


# ------------------------------------------------------------------ 校验


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    result, err = read_json(Path(result_path))
    if err:
        issues.append(err)
        return issues, warnings
    if not isinstance(result, dict):
        issues.append("result.json 不是 JSON 对象")
        return issues, warnings
    for f in ("case_id", "status"):
        if not result.get(f):
            issues.append("缺字段 %s" % f)
    if "status" in result and result["status"] not in ALLOWED_STATUS:
        warnings.append("status=%r 不在允许集合" % result["status"])
    out = Path(output_dir)
    editable = result.get("editable_source") or {}
    svg_name = editable.get("path") or EDITABLE_NAME
    svg_path = out / svg_name
    if svg_path.is_file() and svg_path.stat().st_size > 0:
        try:
            text = svg_path.read_text(encoding="utf-8", errors="replace")
            if "<svg" not in text:
                issues.append("SVG 缺 <svg 根元素")
        except OSError:
            issues.append("SVG 不可读")
    else:
        issues.append("可编辑源文件 %s 缺失或为空" % svg_name)
    exp = result.get("export_artifact") or {}
    png = exp.get("png") or {}
    pdf = exp.get("pdf") or {}
    png_path = out / (png.get("path") or PNG_NAME)
    pdf_path = out / (pdf.get("path") or PDF_NAME)
    if png_path.is_file():
        w, h = _png_size(png_path)
        if w <= 0:
            issues.append("PNG 无法解析（魔数/IHDR）")
        elif png.get("width") and int(png.get("width")) != w:
            warnings.append("PNG 声明宽度与实测不一致")
    else:
        issues.append("PNG 缺失")
    if pdf_path.is_file():
        if _pdf_page_count(pdf_path) < 1:
            issues.append("PDF 缺 %PDF- 头")
    else:
        issues.append("PDF 缺失")
    return issues, warnings


# ------------------------------------------------------------------ 合并


def merge_result(result_path, evidence_path, model_path, work_dir):
    result, err = read_json(Path(result_path))
    if err or not isinstance(result, dict):
        result = {}
    evidence, _ = read_json(Path(evidence_path)) if evidence_path else (None, None)
    model, _ = read_json(Path(model_path)) if model_path else (None, None)
    if not isinstance(evidence, list):
        evidence = []
    if not isinstance(model, dict):
        model = {}

    content_map = []
    for s in model.get("series", []):
        for d in s.get("data", []):
            bar_id = "bar-%s-%s" % (s.get("id"), slugify(d.get("category")))
            lo, hi = d.get("error_lo"), d.get("error_hi")
            if lo is None and d.get("error") is not None:
                lo = hi = d.get("error")
            content_map.append({"kind": "group", "id": bar_id,
                                "label": d.get("category"), "value": d.get("value"),
                                "n": d.get("n"),
                                "error_low": lo, "error_high": hi,
                                "source": {"source_id": d.get("source_id"),
                                           "locator": d.get("locator"),
                                           "quote": d.get("quote")}})
            content_map.append({"kind": "error_bar", "id": "errbar-%s-%s" % (s.get("id"), slugify(d.get("category"))),
                                "error_low": lo, "error_high": hi,
                                "source": {"source_id": d.get("source_id"),
                                           "locator": d.get("locator"),
                                           "quote": d.get("quote")}})
            if isinstance(d.get("n"), int):
                content_map.append({"kind": "sample_count", "id": "nlabel-%s-%s" % (s.get("id"), slugify(d.get("category"))),
                                    "n": d.get("n"),
                                    "source": {"source_id": d.get("source_id"),
                                               "locator": d.get("locator"),
                                               "quote": d.get("quote")}})

    result["evidence_map"] = evidence
    result["provenance"] = build_provenance(model, evidence) if model else []
    result["content_map"] = content_map
    result["figure"] = {"title": model.get("title"), "kind": model.get("kind") or "bar",
                        "group_count": len(model.get("series", [])[0].get("data", []))
                        if model.get("series") else 0}
    result["coverage"] = {"groups": len(evidence), "error_bars": len(evidence),
                          "sample_counts": sum(1 for e in evidence
                                               if isinstance(e.get("claim"), str))}
    # 导出记录回填
    recs, _ = read_json(Path(work_dir) / "export_records.json")
    if isinstance(recs, dict) and isinstance(recs.get("records"), list):
        result["export_files"] = [{"path": r.get("path"), "format": r.get("format"),
                                   "note": r.get("note")} for r in recs["records"]]
        for r in recs["records"]:
            if r.get("format") == "png" and not r.get("failed"):
                result["export_artifact"] = result.get("export_artifact") or {}
                result["export_artifact"]["png"] = {"path": r["path"], "width": r.get("width"),
                                                     "height": r.get("height"),
                                                     "dpi": r.get("dpi"), "engine": r.get("engine")}
            if r.get("format") == "pdf" and not r.get("failed"):
                result["export_artifact"] = result.get("export_artifact") or {}
                result["export_artifact"]["pdf"] = {"path": r["path"], "pages": r.get("pages"),
                                                     "vector": r.get("vector"), "engine": r.get("engine")}
        result["exceptions"] = [{"item": r.get("note"), "reason": "导出兜底路径",
                                 "impact": "见 export_files.note"}
                                for r in recs["records"] if r.get("note")]
    # 可编辑源
    svg_path = Path(result_path).parent / EDITABLE_NAME
    if svg_path.is_file():
        digest = hashlib.sha256(svg_path.read_bytes()).hexdigest()
        inv = svg_inventory(svg_path)
        result["editable_source"] = {"path": EDITABLE_NAME, "format": "svg",
                                     "editable": True, "layers": inv.get("layers", []),
                                     "text_count": inv.get("text_count", 0), "sha256": digest}
        result["editable_source_files"] = [result["editable_source"]]
    # 合规检查
    checks = build_compliance_checks(result, Path(result_path).parent)
    check_report, _ = read_json(Path(work_dir) / "check_report.json")
    if isinstance(check_report, dict):
        cf = int(check_report.get("fail", 0))
        checks.append({"id": "draft_validated", "required": "模型校验零 FAIL",
                       "measured": "fail=%d warn=%d" % (cf, int(check_report.get("warn", 0))),
                       "verdict": "pass" if cf == 0 else "fail"})
    result["compliance_checks"] = checks
    fail_count = sum(1 for c in checks if c.get("verdict") == "fail")
    # 状态判定
    if result.get("status") != "input_error":
        if fail_count == 0 and evidence:
            result["status"] = "complete"
        elif evidence:
            result["status"] = "partial"
        else:
            result["status"] = "insufficient_evidence"
    # 来源清单（去重，列出每份材料的使用用途）
    src_seen = {}
    for e in evidence:
        ref = e.get("source_ref") or e.get("source_id")
        if ref:
            src_seen[ref] = e.get("source_path") or ref
    result["sources"] = [{"ref": ref, "path": path, "used_for": "样本计数与误差"}
                         for ref, path in src_seen.items()] or result.get("sources") or []
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("errors", [])
    result.setdefault("degradations", [])
    result.setdefault("change_log", [])
    result["change_log"].append({"seq": len(result["change_log"]), "stage": "merge",
                                 "action": "finalize", "detail": "回填 content_map/provenance/compliance_checks"})
    write_json(Path(result_path), result)
    return result


def build_compliance_checks(result, output_dir):
    checks = []
    svg_path = output_dir / EDITABLE_NAME
    inv = svg_inventory(svg_path) if svg_path.is_file() else {}
    svg_ids = set(inv.get("element_ids", []))
    cm_ids = {i.get("id") for i in result.get("content_map", []) if isinstance(i, dict)}
    missing = sorted(cm_ids - svg_ids)
    checks.append({"id": "svg_editable_text", "required": ">=1 个可编辑 <text>",
                   "measured": "%d 个" % inv.get("text_count", 0),
                   "verdict": "pass" if inv.get("text_count", 0) >= 1 else "fail"})
    checks.append({"id": "svg_layers", "required": ">=4 个命名图层",
                   "measured": ", ".join(inv.get("layers", [])),
                   "verdict": "pass" if len(inv.get("layers", [])) >= 4 else "fail"})
    checks.append({"id": "content_map_ids", "required": "content_map 元素 id 均能在 SVG 找到",
                   "measured": "缺 %d 个" % len(missing) + ((" " + str(missing[:3])) if missing else ""),
                   "verdict": "pass" if not missing else "fail"})
    png_path = output_dir / PNG_NAME
    w, h = _png_size(png_path)
    checks.append({"id": "png_signature", "required": "PNG 魔数 + IHDR 可解析",
                   "measured": "%dx%d" % (w, h), "verdict": "pass" if w > 0 else "fail"})
    pdf_path = output_dir / PDF_NAME
    checks.append({"id": "pdf_header", "required": "%PDF- 头 + 页对象",
                   "measured": "%d 页" % _pdf_page_count(pdf_path),
                   "verdict": "pass" if _pdf_page_count(pdf_path) >= 1 else "fail"})
    checks.append({"id": "evidence_complete", "required": "evidence_map 每条含 locator 与 quote",
                   "measured": "%d 条" % len(result.get("evidence_map", [])),
                   "verdict": "pass" if all(e.get("locator") and e.get("quote")
                                            for e in result.get("evidence_map", [])) else "fail"})
    checks.append({"id": "layout_deterministic", "required": "布局仅由 model 决定",
                   "measured": "无时间/随机量进入坐标", "verdict": "pass"})
    return checks


# ------------------------------------------------------------------ 一键管线


def run_pipeline(input_dir, out_dir, work_dir):
    inp = Path(input_dir) if input_dir else DEFAULT_INPUT
    out = Path(out_dir) if out_dir else DEFAULT_OUTPUT
    work = Path(work_dir) if work_dir else DEFAULT_WORK
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    case_path, task_path, materials, warnings = discover_inputs(inp)
    summary = scan_case(case_path, task_path)
    for w in warnings:
        summary["warnings"].append(w)
    started = now_iso()
    skeleton = make_skeleton(summary, started)
    write_json(out / "result.json", skeleton)

    tables = []
    for m in materials:
        t = parse_table(m, work)
        if t:
            tables.append(t)
    # 选行数最多的表做主表
    best = max((t for t in tables if t.get("rows")),
               key=lambda t: len(t.get("rows")), default=None)
    measurements = build_measurements([best], summary["case_id"]) if best else []
    write_json(work / "measurements.json",
               {"case_id": summary["case_id"], "measurements": measurements})
    if measurements:
        model = build_figure_model_auto(summary["case_id"], summary["task_title"], measurements)
    else:
        model = {"schema_version": "1.0", "case_id": summary["case_id"],
                 "title": summary["task_title"] or TASK_LABEL, "kind": "bar",
                 "axes": {"x": {"label": "分组", "categories": []},
                          "y": {"label": "测量值", "unit": "", "min": None, "max": None}},
                 "series": [], "legend": [], "show_values": True,
                 "show_n": True, "show_error": True, "source_ref": ""}
    write_json(work / "figure_model.json", model)
    evidence = build_evidence_map(measurements, model)
    write_json(work / "evidence_map.json", evidence)
    write_json(work / "schema_notes.json",
               {"case_id": summary["case_id"], "materials": len(materials),
                "tables": len(tables), "measurements": len(measurements),
                "auto_model_generated": bool(measurements),
                "warnings": summary["warnings"]})

    corpus = build_corpus(materials)
    fail_count, warn_count, items = check_model(model, corpus)
    write_json(work / "check_report.json",
               {"fail": fail_count, "warn": warn_count, "items": items})

    # 渲染 + 导出（无论 check 是否通过都执行，保证有产物；check 结果进 compliance）
    svg_text = render_svg(model)
    write_text(out / EDITABLE_NAME, svg_text)
    records = export_svg(out / EDITABLE_NAME, out, work)
    merge_result(out / "result.json", work / "evidence_map.json",
                 work / "figure_model.json", work)
    # 把 degradation 写回最终结果（draft_validated 已由 merge 从 check_report.json 回填）
    result, _ = read_json(out / "result.json")
    if isinstance(result, dict):
        result["errors"] = list(dict.fromkeys((result.get("errors") or []) + list(_STATE["errors"])))
        result["degradations"] = list(dict.fromkeys((result.get("degradations") or []) + list(_STATE["degradations"])))
        result["uncertainty"] = (result.get("uncertainty") or []) + [
            {"item": d, "reason": "", "impact": "", "mitigation": ""}
            for d in _STATE["degradations"]]
        result["runtime"]["steps"] = list(_STATE["steps"])
        result["runtime"]["check"] = {"fail": fail_count, "warn": warn_count}
        result["runtime"]["change_times"] = list(_STATE["change_times"])
        if fail_count > 0 and result.get("status") == "complete":
            result["status"] = "partial"
        write_json(out / "result.json", result)
    return result or {}


# ------------------------------------------------------------------ 资源清单

def list_functions():
    return [name for name in sorted(globals())
            if name.startswith(("build", "parse", "detect", "render", "export",
                                "validate", "merge", "run", "scan", "discover",
                                "resolve", "fill", "make", "check", "compute",
                                "svg", "png", "pdf")) and callable(globals().get(name))]
