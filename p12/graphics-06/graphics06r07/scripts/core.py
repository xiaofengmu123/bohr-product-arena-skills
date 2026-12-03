# -*- coding: utf-8 -*-
"""core.py — 电池充放电与循环性能作图 Skill 的核心实现（鲁棒性优先）。

设计目标：本包把「鲁棒性」前置为一级设计取舍。所有 I/O 边界（读文件、解 JSON、
解析表格、调外部渲染器、写盘）都通过 `Result` 容器返回，绝不向调用方抛异常；
任何异常都在内部捕获并降级，最终保证无论空输入、坏 JSON、缺参数、超大文件还是
写盘失败，进程都以受控方式结束并留下合法 result.json，不产生 traceback。

实现约束：仅依赖 Python 标准库。SVG 由内置渲染器直接生成；SVG -> PNG/PDF
经 subprocess 探测外部工具，找不到工具时如实记录 failed，不伪造产物。
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SCHEMA_VERSION = "1.0.0"
MAX_FILE_BYTES = 5_000_000        # 单材料文件读取上限
MAX_TOTAL_BYTES = 40_000_000      # 材料总字节上限
MAX_SERIES_POINTS = 2500          # 单系列内嵌点数上限
MAX_ROWS = 100_000                # 单表读取行数上限
MAX_XLSX_MEMBER_BYTES = 20_000_000
SUBPROCESS_TIMEOUT = 180          # 外部渲染器超时（秒）

MATERIAL_EXTS = {
    ".csv", ".tsv", ".txt", ".dat", ".data", ".xlsx", ".xls", ".ods",
    ".pdf", ".json", ".md", ".png", ".jpg", ".jpeg", ".svg", ".xy",
}
SKIP_BASENAMES = {
    "case.json", "task.md", "task.txt", "result.json", "resources.yaml",
    "figure_model.json", "plan.json", "evidence_map.json",
    "extraction_report.json", "export_records.json",
}

DEFAULT_COLORS = [
    "#1f77b4", "#d62728", "#2ca02c", "#ff7f0e",
    "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
    "#17becf", "#bcbd22",
]

_ROLE_ORDER = ("cycle", "capacity", "voltage", "efficiency",
               "current", "time", "mode")
_PATTERNS = {
    "cycle":      re.compile(r"cycle|循环|周次|圈数|cycle\s*number|cycle\s*index", re.I),
    "capacity":   re.compile(r"capacity|capacit|容量|比容|mah|ah\b|mwh", re.I),
    "voltage":    re.compile(r"volt|potential|电压|电势", re.I),
    "efficiency": re.compile(r"efficien|coulombic|库仑|效率|\bce\b", re.I),
    "current":    re.compile(r"current|电流|rate|倍率|\bma\b|\bca\b", re.I),
    "time":       re.compile(r"time|时间|hour|\bh\b", re.I),
    "mode":       re.compile(r"charge|discharge|chg|dch|mode|step\s*type|方向|状态", re.I),
}


# --------------------------------------------------------------------------
# Result 容器与基础工具（永不抛出）
# --------------------------------------------------------------------------

class Result:
    """统一的降级返回容器。任何函数失败都返回 Result(ok=False)，不 raise。"""

    __slots__ = ("ok", "value", "error", "note")

    def __init__(self, ok=True, value=None, error=None, note=""):
        self.ok = bool(ok)
        self.value = value
        self.error = error
        self.note = note

    def __bool__(self):
        return self.ok


def now_iso():
    try:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return ""


def read_bytes(path, limit=MAX_FILE_BYTES):
    """容错读字节：缺失/超大/IO 错误都降级为 Result。"""
    if not path:
        return Result(False, b"", "path is empty")
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return Result(False, b"", "getsize failed: %s" % e)
    if size > limit:
        return Result(False, b"", "file too large (%d > %d)" % (size, limit))
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            return Result(False, raw[:limit], "truncated at %d bytes" % limit)
        return Result(True, raw)
    except OSError as e:
        return Result(False, b"", "read failed: %s" % e)


def decode_bytes(raw, encodings=("utf-8-sig", "utf-8", "gb18030", "latin-1")):
    """尽力解码，返回 (text, encoding)；失败则 replace 兜底。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    for enc in encodings:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def read_text(path, limit=MAX_FILE_BYTES):
    r = read_bytes(path, limit)
    if not r.ok:
        return r
    text, enc = decode_bytes(r.value)
    return Result(True, text, None, enc)


def load_json(path, limit=MAX_FILE_BYTES):
    if not path or not os.path.exists(path):
        return Result(False, None, "file not found: %s" % path)
    r = read_text(path, limit)
    if not r.ok:
        return Result(False, None, r.error)
    if not r.value.strip():
        return Result(False, None, "empty file")
    try:
        return Result(True, json.loads(r.value))
    except ValueError as e:
        return Result(False, None, "bad json: %s" % e)


def atomic_write_text(path, text):
    """原子写盘：先写临时文件再 os.replace，中断也不留半截产物。"""
    if not path:
        return Result(False, None, "path is empty")
    try:
        d = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json",
                                   dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return Result(True, path)
    except OSError as e:
        # 写盘失败兜底：尝试直接覆盖一次
        try:
            d = os.path.dirname(os.path.abspath(path)) or "."
            os.makedirs(d, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return Result(True, path, None, "atomic write failed, direct write used")
        except OSError as e2:
            return Result(False, None, "write failed: %s" % e2)


def save_json(path, obj):
    try:
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    except (TypeError, ValueError) as e:
        return Result(False, None, "json dump failed: %s" % e)
    return atomic_write_text(path, text)


def xesc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# --------------------------------------------------------------------------
# 数值与表头解析（容错：NA / 千分位 / 欧式小数逗号 / 单位）
# --------------------------------------------------------------------------

def looks_numeric(s):
    return to_float(s) is not None


def to_float(s):
    if s is None:
        return None
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s)
    t = str(s).strip()
    if not t:
        return None
    low = t.lower()
    if low in ("na", "nan", "n/a", "null", "none", "inf", "-inf", ""):
        return None
    t = t.rstrip("%").strip()
    t = t.replace(" ", "").replace("\u00a0", "")
    if "," in t and "." not in t:
        m = re.fullmatch(r"[-+]?\d+,\d{1,2}", t)
        if m:
            t = t.replace(",", ".")
    t = t.replace(",", "")
    try:
        v = float(t)
    except ValueError:
        return None
    if not math.isfinite(v):
        return None
    return v


def strip_unit(name):
    """从表头中分离单位，如 'Capacity (mAh/g)' -> ('Capacity','mAh/g')。"""
    s = str(name).strip()
    m = re.search(r"\(([^()]*)\)\s*$", s)
    if m:
        return s[:m.start()].strip(), m.group(1).strip()
    m = re.search(r"\[([^\[\]]*)\]\s*$", s)
    if m:
        return s[:m.start()].strip(), m.group(1).strip()
    return s, None


def guess_unit(name):
    low = str(name).lower()
    if "mah" in low:
        return "mAh/g"
    if "ah" in low:
        return "Ah"
    if "volt" in low or "potential" in low:
        return "V"
    if "efficien" in low or "coulombic" in low:
        return "%"
    if "current" in low:
        return "mA"
    if "rate" in low:
        return "C"
    return None


def header_unit(name):
    label, unit = strip_unit(name)
    if unit:
        return label, unit
    return label, guess_unit(label)


# --------------------------------------------------------------------------
# 输入发现（不假设固定文件名/键名，路径容错，跳过超大文件）
# --------------------------------------------------------------------------

def discover_inputs(input_dir):
    input_dir = os.path.abspath(input_dir or "/input")
    case_path = task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    try:
        walker = os.walk(input_dir, followlinks=False)
    except OSError as e:
        warnings.append("无法遍历输入目录: %s" % e)
        return case_path, task_path, materials, warnings
    for root, _dirs, files in walker:
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json" and case_path is None:
                case_path = p
            elif low in ("task.md", "task.txt") and task_path is None:
                task_path = p
            elif is_material(fn):
                try:
                    size = os.path.getsize(p)
                except OSError:
                    warnings.append("无法读取大小，跳过: %s" % fn)
                    continue
                if size > MAX_FILE_BYTES:
                    warnings.append("材料过大(%dB)，跳过: %s" % (size, fn))
                    continue
                materials.append(p)
    if not case_path:
        # 兜底：任何名为 case 的 json，或直接位于输入目录下
        candidates = []
        for root, _dirs, files in os.walk(input_dir):
            for fn in files:
                if fn.lower().endswith(".json"):
                    candidates.append(os.path.join(root, fn))
        if candidates:
            case_path = sorted(candidates)[0]
            warnings.append("未找到 case.json，回退使用: %s" % os.path.basename(case_path))
    return case_path, task_path, materials, warnings


def is_material(fn):
    base = os.path.basename(fn).lower()
    if base in SKIP_BASENAMES:
        return False
    return os.path.splitext(fn.lower())[1] in MATERIAL_EXTS


def scan_cases_and_tasks(case_path, task_path):
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "output_contract": None,
        "case_data": None,
        "task_text": "",
        "case_path": case_path,
        "task_path": task_path,
        "case_json_error": None,
    }
    if case_path and os.path.exists(case_path):
        r = load_json(case_path)
        if r.ok and isinstance(r.value, dict):
            summary["case_data"] = r.value
            for k in ("case_id", "id", "challenge_id", "challengeId"):
                if r.value.get(k):
                    summary["case_id"] = str(r.value[k])
                    break
            summary["case_keys"] = sorted(r.value.keys())
            summary["output_contract"] = r.value.get("output_contract")
        else:
            summary["case_json_error"] = r.error or "case.json 不可解析"
    if task_path and os.path.exists(task_path):
        rt = read_text(task_path, 200_000)
        if rt.ok:
            summary["task_text"] = rt.value
    return summary


# --------------------------------------------------------------------------
# 输出契约与骨架
# --------------------------------------------------------------------------

def contract_fields(contract):
    if isinstance(contract, dict):
        return contract.get("required") or contract.get("fields") or \
            list(contract.keys())
    if isinstance(contract, list):
        return [str(x) for x in contract]
    return []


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
             "detail": "写入 partial 结果骨架；后续只做增量改进"}
        ],
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
        },
    }
    for f in contract_fields(summary.get("output_contract")):
        if f not in res:
            res[f] = None
    if summary.get("case_json_error"):
        res["degradations"].append({
            "item": "case.json", "reason": summary["case_json_error"],
            "fallback": "case_id 置 unknown，按剩余材料继续处理"})
    return res


# --------------------------------------------------------------------------
# 表格解析（CSV/TSV 与 xlsx）
# --------------------------------------------------------------------------

def sniff_delimiter(first_lines):
    best, best_score = ",", -1
    for d in (",", "\t", ";", "|", " "):
        counts = [ln.count(d) for ln in first_lines]
        nonz = [c for c in counts if c > 0]
        if nonz and len(nonz) == len(counts):
            score = min(nonz)
            if score > best_score:
                best, best_score = d, score
    return best


def parse_tabular(path):
    r = read_text(path, MAX_FILE_BYTES)
    if not r.ok:
        return [], "", r.error
    text = r.value
    lines = [ln for ln in text.splitlines() if ln.strip()][:MAX_ROWS]
    if not lines:
        return [], "", "empty file"
    delim = sniff_delimiter(lines[:10])
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = []
        for row in reader:
            rows.append([c.strip() for c in row])
            if len(rows) >= MAX_ROWS:
                break
        rows = [rw for rw in rows if any(c for c in rw)]
    except Exception:
        rows = [[c.strip() for c in ln.split(delim)] for ln in lines]
    return rows, delim, None


def parse_xlsx(path):
    """只读标准库 zipfile 抽取工作表，带成员大小防护，防止解压炸弹。"""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        return [], "", "xlsx 打开失败: %s" % e
    try:
        for info in zf.infolist():
            if info.file_size > MAX_XLSX_MEMBER_BYTES:
                return [], "", "xlsx 成员过大，疑似异常文件: %s" % info.filename
        names = zf.namelist()
        sheet = next((n for n in names
                      if re.match(r"xl/worksheets/sheet1\.xml", n)), None)
        shared = "xl/sharedStrings.xml" if "xl/sharedStrings.xml" in names else None
        strings = []
        if shared:
            rt = read_bytes_from_zip(zf, shared)
            if not rt.ok:
                return [], "", rt.error
            try:
                root = ET.fromstring(rt.value)
                ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                strings = [t.text or "" for t in root.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
            except ET.ParseError as e:
                return [], "", "sharedStrings 解析失败: %s" % e
        if not sheet:
            sheet = next((n for n in names if n.endswith(".xml") and "sheet" in n), None)
        if not sheet:
            return [], "", "未找到工作表"
        rt = read_bytes_from_zip(zf, sheet)
        if not rt.ok:
            return [], "", rt.error
        try:
            root = ET.fromstring(rt.value)
            rows = []
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            for row_el in root.iter(ns + "row"):
                cells = []
                for c in row_el.iter(ns + "c"):
                    t = c.get("t")
                    v = c.find(ns + "v")
                    if t == "s" and v is not None:
                        try:
                            cells.append(strings[int(v.text)])
                        except (ValueError, IndexError):
                            cells.append("")
                    elif v is not None:
                        cells.append(v.text or "")
                    else:
                        cells.append("")
                if any(cells):
                    rows.append(cells)
                    if len(rows) >= MAX_ROWS:
                        break
        except ET.ParseError as e:
            return [], "", "worksheet 解析失败: %s" % e
        return rows, ",", None
    finally:
        try:
            zf.close()
        except Exception:
            pass


def read_bytes_from_zip(zf, name):
    try:
        return Result(True, zf.read(name))
    except (OSError, zipfile.BadZipFile, RuntimeError) as e:
        return Result(False, b"", "读取 %s 失败: %s" % (name, e))


def load_tabular(path):
    low = path.lower()
    if low.endswith((".xlsx", ".xls", ".ods")):
        return parse_xlsx(path)
    return parse_tabular(path)


def col_numeric_ratio(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return 0.0
    return sum(1 for v in vals if looks_numeric(v)) / len(vals)


def detect_columns(header, body):
    n = len(header)
    numeric = []
    for i in range(n):
        vals = [r[i] if i < len(r) else None for r in body]
        numeric.append(col_numeric_ratio(vals) > 0.6)
    assigned, used = {}, set()
    for role in _ROLE_ORDER:
        for i in range(n):
            if i in used or not numeric[i]:
                continue
            name = str(header[i]).strip()
            if _PATTERNS[role].search(name):
                assigned[role] = i
                used.add(i)
                break
    return assigned, numeric


# --------------------------------------------------------------------------
# 图形模型构建（charge/discharge 分段是相对参考包的核心改进）
# --------------------------------------------------------------------------

def _header_of(rows):
    if not rows:
        return None, []
    header = rows[0]
    if any(looks_numeric(c) for c in header) and len(rows) > 1:
        n = max(len(r) for r in rows[:20])
        header = ["col%d" % (i + 1) for i in range(n)]
        body = rows
    else:
        body = rows[1:]
    # 统一宽度，缺列补空
    width = max(len(r) for r in ([header] + body)) if body else len(header)
    header = (list(header) + [""] * width)[:width]
    body = [(list(r) + [""] * width)[:width] for r in body]
    return header, body


def _downsample(xs, ys, limit=MAX_SERIES_POINTS):
    if len(xs) <= limit:
        return list(xs), list(ys)
    stride = int(math.ceil(len(xs) / limit))
    return xs[::stride], ys[::stride]


def _split_charge_discharge(caps, vols):
    """按容量拐点把一次循环拆成 charge / discharge 两段。"""
    n = len(caps)
    if n < 4:
        return [("charge/discharge", caps, vols)]
    imax = max(range(n), key=lambda i: caps[i])
    imin = min(range(n), key=lambda i: caps[i])
    early, late = 0.15, 0.85
    if (imin < n * early and imax < n * late
            and imax > n * early and imax > imin):
        # 充电优先：起点低容量，峰值在中部
        return [("charge", caps[:imax + 1], vols[:imax + 1]),
                ("discharge", caps[imax:], vols[imax:])]
    if (imax < n * early and imin > n * early
            and imin < n * late and imin > imax):
        return [("discharge", caps[:imin + 1], vols[:imin + 1]),
                ("charge", caps[imin:], vols[imin:])]
    return [("charge/discharge", caps, vols)]


def _mode_of_value(v):
    s = str(v).strip().lower()
    if re.search(r"discharge|dis|dch|^-", s):
        return "discharge"
    if re.search(r"charge|chg|cha|^\+", s):
        return "charge"
    return None


def _quote_for(header, body, delim, rows=3):
    lines = [delim.join(str(c) for c in header)]
    for r in body[:rows]:
        lines.append(delim.join(str(c) for c in r))
    return "\n".join(lines)[:2000]


def build_figure_model(summary, materials, work_dir):
    case_id = summary.get("case_id", "unknown")
    panels = []
    evidence = []
    sources = []
    warnings = []
    ev_counter = [0]

    def _evid(kind, claim, ref, locator, quote, maps_to, basis="data"):
        ev_counter[0] += 1
        eid = "ev_%03d" % ev_counter[0]
        evidence.append({
            "id": eid, "claim_kind": kind, "claim": claim,
            "source_ref": ref, "locator": locator, "quote": quote,
            "status": "confirmed", "basis": basis, "maps_to": maps_to,
            "notes": "",
        })
        return eid

    for mp in sorted(materials):
        low = mp.lower()
        if not low.endswith((".csv", ".tsv", ".txt", ".dat", ".data",
                             ".json", ".xlsx", ".xls", ".ods", ".xy")):
            continue
        rel = os.path.basename(mp)
        rows, delim, err = load_tabular(mp)
        if err or not rows:
            warnings.append("表格无法解析(%s): %s" % (rel, err or "无有效行"))
            continue
        header, body = _header_of(rows)
        cols, numeric = detect_columns(header, body)
        if not cols:
            warnings.append("未识别出电池数据列: %s" % rel)
            continue

        quote = _quote_for(header, body, delim)
        source_ref = rel
        detected = {k: header[v] for k, v in cols.items()}
        sources.append({
            "ref": rel, "path": mp,
            "locator": "%s:header+rows1-3" % rel,
            "used_for": "电池充放电/循环数据",
            "delimiter": delim, "columns": header, "detected": detected,
        })

        # ---------------- 充放电曲线 ----------------
        if "voltage" in cols and ("capacity" in cols or "time" in cols):
            xcol = cols["capacity"] if "capacity" in cols else cols["time"]
            xvals_by_cycle = {}
            yvals_by_cycle = {}
            order_by_cycle = {}
            if "cycle" in cols:
                for r in body:
                    cyc = to_float(r[cols["cycle"]]) if cols["cycle"] < len(r) else None
                    xv = to_float(r[xcol]) if xcol < len(r) else None
                    yv = to_float(r[cols["voltage"]]) if cols["voltage"] < len(r) else None
                    if xv is None or yv is None:
                        continue
                    key = int(cyc) if cyc is not None and float(cyc).is_integer() else cyc
                    xvals_by_cycle.setdefault(key, []).append(xv)
                    yvals_by_cycle.setdefault(key, []).append(yv)
            else:
                xs, ys = [], []
                for r in body:
                    xv = to_float(r[xcol]) if xcol < len(r) else None
                    yv = to_float(r[cols["voltage"]]) if cols["voltage"] < len(r) else None
                    if xv is None or yv is None:
                        continue
                    xs.append(xv)
                    ys.append(yv)
                xvals_by_cycle[None] = xs
                yvals_by_cycle[None] = ys

            series = []
            keys = sorted([k for k in xvals_by_cycle if k is not None])[:8]
            if None in xvals_by_cycle and not keys:
                keys = [None]
            cidx = 0
            for k in keys:
                xs = xvals_by_cycle[k]
                ys = yvals_by_cycle[k]
                segs = _split_charge_discharge(xs, ys)
                for seg_label, sx, sy in segs:
                    if not sx:
                        continue
                    sx2, sy2 = _downsample(sx, sy)
                    cyc_part = ("cycle %s " % k) if k is not None else ""
                    label = "%s%s" % (cyc_part, seg_label)
                    sid = "cd_%s_%d" % (str(k).replace(" ", "_"), cidx)
                    eid = _evid(
                        "series",
                        "充放电曲线 %s（x=%s, y=%s）" % (
                            label, header[xcol], header[cols["voltage"]]),
                        rel, "%s:%s-vs-%s" % (
                            rel, header[xcol], header[cols["voltage"]]),
                        quote, [sid])
                    series.append({
                        "id": sid, "label": label, "kind": "line",
                        "x_axis": "x", "y_axis": "y",
                        "x": sx2, "y": sy2,
                        "linestyle": "solid" if "charge" == seg_label else
                                     ("dashed" if seg_label == "discharge" else "solid"),
                        "evidence_id": eid, "source_ref": rel,
                    })
                    cidx += 1
            if series:
                xlabel, xunit = header_unit(header[xcol])
                ylabel, yunit = header_unit(header[cols["voltage"]])
                panels.append({
                    "id": "panel_charge_discharge", "kind": "charge_discharge",
                    "title": "充放电曲线",
                    "axes": [
                        {"id": "x", "label": xlabel, "unit": xunit,
                         "scale": "linear", "limits": None},
                        {"id": "y", "label": ylabel, "unit": yunit,
                         "scale": "linear", "limits": None},
                    ],
                    "series": series,
                    "legend": {"loc": "best",
                               "items": [{"label": s["label"],
                                          "series_id": s["id"]} for s in series]},
                    "annotations": [],
                })

        # ---------------- 循环性能 ----------------
        if "cycle" in cols and ("capacity" in cols or "efficiency" in cols):
            cyc_x, cap_y, eff_y = [], [], []
            for r in body:
                cyc = to_float(r[cols["cycle"]]) if cols["cycle"] < len(r) else None
                if cyc is None:
                    continue
                cyc_x.append(cyc)
                if "capacity" in cols and cols["capacity"] < len(r):
                    cap_y.append(to_float(r[cols["capacity"]]))
                if "efficiency" in cols and cols["efficiency"] < len(r):
                    eff_y.append(to_float(r[cols["efficiency"]]))
            series = []
            if any(v is not None for v in cap_y):
                xs2, ys2 = _downsample(cyc_x, cap_y)
                eid = _evid("series",
                            "循环容量（x=%s, y=%s）" % (
                                header[cols["cycle"]], header[cols["capacity"]]),
                            rel, "%s:%s-vs-%s" % (
                                rel, header[cols["cycle"]], header[cols["capacity"]]),
                            quote, ["cyc_cap"])
                series.append({
                    "id": "cyc_cap", "label": "Specific capacity",
                    "kind": "line", "x_axis": "x", "y_axis": "y",
                    "x": xs2, "y": ys2, "evidence_id": eid, "source_ref": rel})
            if "efficiency" in cols and any(v is not None for v in eff_y):
                xs2, ys2 = _downsample(cyc_x, eff_y)
                eid = _evid("series",
                            "库仑效率（x=%s, y=%s）" % (
                                header[cols["cycle"]], header[cols["efficiency"]]),
                            rel, "%s:%s-vs-%s" % (
                                rel, header[cols["cycle"]], header[cols["efficiency"]]),
                            quote, ["cyc_eff"])
                series.append({
                    "id": "cyc_eff", "label": "Coulombic efficiency",
                    "kind": "line", "x_axis": "x", "y_axis": "y2",
                    "x": xs2, "y": ys2, "evidence_id": eid, "source_ref": rel})
            if series:
                y_label = header[cols["capacity"]] if "capacity" in cols else \
                    header[cols["efficiency"]]
                y_label2, y_unit = header_unit(y_label)
                if "capacity" not in cols:
                    y_unit = "%"
                axes = [
                    {"id": "x",
                     "label": header_unit(header[cols["cycle"]])[0],
                     "unit": header_unit(header[cols["cycle"]])[1],
                     "scale": "linear", "limits": None},
                    {"id": "y", "label": y_label2, "unit": y_unit,
                     "scale": "linear", "limits": None},
                ]
                if "efficiency" in cols:
                    elabel, eunit = header_unit(header[cols["efficiency"]])
                    axes.append({"id": "y2", "label": elabel,
                                 "unit": eunit or "%", "scale": "linear",
                                 "limits": None})
                panels.append({
                    "id": "panel_cycling", "kind": "cycling",
                    "title": "循环性能",
                    "axes": axes, "series": series,
                    "legend": {"loc": "best",
                               "items": [{"label": s["label"],
                                          "series_id": s["id"]} for s in series]},
                    "annotations": [],
                })

    if not panels:
        warnings.append("未能从材料构建任何图面；请人工核对数据列名")

    npanels = len(panels)
    model = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "task_hint": "电池充放电与循环性能作图",
        "figure": {
            "title": None,
            "size_cm": [17, 6.2],
            "ncols": npanels if npanels else 1,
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
        "provenance": [
            {"series_id": s["id"], "evidence_id": s["evidence_id"],
             "source_ref": s.get("source_ref", "")}
            for p in panels for s in p.get("series", [])
        ],
        "evidence_map": evidence,
        "sources": sources,
    }
    return model, evidence, warnings


# --------------------------------------------------------------------------
# SVG 渲染器（figure_model -> SVG 的纯函数，确定性输出）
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
    if a >= 1000 or a < 0.001:
        return "%.2g" % v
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


def _collect_bounds(panels):
    for p in panels:
        ax_ids = [a["id"] for a in p.get("axes", [])]
        bounds = {aid: [None, None] for aid in ax_ids}
        for s in p.get("series", []):
            xa = s.get("x_axis", "x")
            ya = s.get("y_axis", "y")
            xs = s.get("x") or []
            ys = s.get("y") or []
            if xs and xa in bounds:
                lo, hi = bounds[xa]
                bounds[xa] = [min(xs) if lo is None else min(lo, min(xs)),
                              max(xs) if hi is None else max(hi, max(xs))]
            if ys and ya in bounds:
                lo, hi = bounds[ya]
                bounds[ya] = [min(ys) if lo is None else min(lo, min(ys)),
                              max(ys) if hi is None else max(hi, max(ys))]
        for a in p.get("axes", []):
            aid = a["id"]
            lim = a.get("limits")
            if isinstance(lim, (list, tuple)) and len(lim) == 2 and \
                    all(v is not None for v in lim):
                a["_bounds"] = [float(lim[0]), float(lim[1])]
            else:
                lo, hi = bounds.get(aid, [None, None])
                a["_bounds"] = list(_pad_bounds(lo, hi))
    return panels


def _render_panel(panel, x, y, w, h, style):
    out = []
    fs = style.get("font_size", 10)
    tfs = style.get("tick_font_size", 9)
    colors = style.get("colors", DEFAULT_COLORS)
    grid = style.get("grid", True)
    lw = style.get("linewidth", 1.3)
    axes = panel.get("axes", [])
    dual = any(a.get("id") == "y2" for a in axes)
    ml, mr = 64.0, (64.0 if dual else 22.0)
    mt, mb = 38.0, 52.0
    plot_x, plot_y = x + ml, y + mt
    plot_w, plot_h = w - ml - mr, h - mt - mb

    scales = {}
    for a in axes:
        aid = a["id"]
        b = a.get("_bounds") or [0, 1]
        lo, hi = b[0], b[1]
        if lo is None or hi is None or hi <= lo:
            lo, hi = 0.0, 1.0
        if aid == "x":
            scales[aid] = _Scale(lo, hi, plot_x, plot_x + plot_w)
        elif aid in ("y", "y2"):
            scales[aid] = _Scale(lo, hi, plot_y + plot_h, plot_y, invert=True)

    out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
               'fill="#ffffff" stroke="none"/>' % (x, y, w, h))

    if grid and "x" in scales and "y" in scales:
        for v in _nice_ticks(scales["x"].lo, scales["x"].hi):
            px = scales["x"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#e3e3e3" stroke-width="0.6"/>'
                       % (px, plot_y, px, plot_y + plot_h))
        for v in _nice_ticks(scales["y"].lo, scales["y"].hi):
            py = scales["y"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#e3e3e3" stroke-width="0.6"/>'
                       % (plot_x, py, plot_x + plot_w, py))

    out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
               'fill="none" stroke="#000000" stroke-width="0.8"/>'
               % (plot_x, plot_y, plot_w, plot_h))

    if "x" in scales:
        for v in _nice_ticks(scales["x"].lo, scales["x"].hi):
            px = scales["x"].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#000000" stroke-width="0.7"/>'
                       % (px, plot_y + plot_h, px, plot_y + plot_h + 4))
            out.append('<text x="%.2f" y="%.2f" text-anchor="middle" '
                       'font-family="%s" font-size="%d" fill="#000000">%s</text>'
                       % (px, plot_y + plot_h + 16, xesc(style["font_family"]),
                          tfs, xesc(_fmt_tick(v))))
    for aid in ("y", "y2"):
        if aid not in scales:
            continue
        anchor_x = plot_x - 6 if aid == "y" else plot_x + plot_w + 6
        anchor = "end" if aid == "y" else "start"
        for v in _nice_ticks(scales[aid].lo, scales[aid].hi):
            py = scales[aid].map(v)
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#000000" stroke-width="0.7"/>'
                       % (plot_x - 4 if aid == "y" else plot_x + plot_w, py,
                          plot_x if aid == "y" else plot_x + plot_w + 4, py))
            out.append('<text x="%.2f" y="%.2f" text-anchor="%s" '
                       'font-family="%s" font-size="%d" fill="#000000">%s</text>'
                       % (anchor_x, py + tfs * 0.35, anchor,
                          xesc(style["font_family"]), tfs, xesc(_fmt_tick(v))))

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
        out.append('<text x="%.2f" y="%.2f" text-anchor="middle" '
                   'font-family="%s" font-size="%d" fill="#000000">%s</text>'
                   % (plot_x + plot_w / 2, y + h - 8, xesc(style["font_family"]),
                      fs, xesc(xlbl)))
    ylbl = _axis_label("y")
    if ylbl:
        out.append('<text transform="rotate(-90 %.2f %.2f)" x="%.2f" y="%.2f" '
                   'text-anchor="middle" font-family="%s" font-size="%d" '
                   'fill="#000000">%s</text>'
                   % (x + 14, plot_y + plot_h / 2, x + 14, plot_y + plot_h / 2,
                      xesc(style["font_family"]), fs, xesc(ylbl)))
    y2lbl = _axis_label("y2")
    if y2lbl:
        out.append('<text transform="rotate(-90 %.2f %.2f)" x="%.2f" y="%.2f" '
                   'text-anchor="middle" font-family="%s" font-size="%d" '
                   'fill="#000000">%s</text>'
                   % (x + w - 14, plot_y + plot_h / 2, x + w - 14,
                      plot_y + plot_h / 2, xesc(style["font_family"]), fs,
                      xesc(y2lbl)))

    for idx, s in enumerate(panel.get("series", [])):
        xs = s.get("x") or []
        ys = s.get("y") or []
        xa, ya = s.get("x_axis", "x"), s.get("y_axis", "y")
        if xa not in scales or ya not in scales:
            continue
        sx, sy = scales[xa], scales[ya]
        color = s.get("color") or colors[idx % len(colors)]
        kind = s.get("kind", "line")
        pts = [(sx.map(vx), sy.map(vy)) for vx, vy in zip(xs, ys)
               if vx is not None and vy is not None]
        if not pts:
            continue
        eid = s.get("evidence_id", "")
        sref = s.get("source_ref", "")
        attrs = ('data-evidence-id="%s" data-source-ref="%s"'
                 % (xesc(eid), xesc(sref)))
        if kind == "scatter":
            mrk = s.get("marker", "circle")
            msize = s.get("markersize", 3.0)
            for px, py in pts:
                out.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s" '
                           'stroke="none" %s/>' % (px, py, msize, color, attrs))
        else:
            dash = s.get("linestyle") == "dashed"
            dash_attr = ' stroke-dasharray="6,4"' if dash else ""
            d = "M %.2f %.2f " % pts[0] + " ".join(
                "L %.2f %.2f" % (px, py) for px, py in pts[1:])
            out.append('<path d="%s" fill="none" stroke="%s" stroke-width="%.2f"%s %s/>'
                       % (d, color, s.get("linewidth", lw), dash_attr, attrs))

    legend = panel.get("legend")
    if legend and legend.get("items"):
        lx, ly = plot_x + 8, plot_y + 8
        line_h = 16
        out.append('<g data-legend="true">')
        for i, it in enumerate(legend["items"]):
            color = colors[i % len(colors)]
            cy = ly + i * line_h
            out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="%s" stroke-width="2.0"/>'
                       % (lx, cy, lx + 16, cy, color))
            out.append('<text x="%.2f" y="%.2f" font-family="%s" font-size="%d" '
                       'fill="#000000">%s</text>'
                       % (lx + 20, cy + 3.5, xesc(style["font_family"]), tfs,
                          xesc(it.get("label", ""))))
        out.append('</g>')

    if panel.get("title"):
        out.append('<text x="%.2f" y="%.2f" text-anchor="middle" '
                   'font-family="%s" font-size="%d" font-weight="bold" '
                   'fill="#000000">%s</text>'
                   % (plot_x + plot_w / 2, y + 16, xesc(style["font_family"]),
                      fs, xesc(panel["title"])))
    return out


def render_svg(model, out_path):
    fig = model.get("figure", {})
    panels = fig.get("panels", [])
    size_cm = fig.get("size_cm", [17, 6.2])
    ncols = int(fig.get("ncols") or max(1, len(panels)))
    nrows = int(fig.get("nrows") or 1)
    style = fig.get("style", {})
    w_cm = float(size_cm[0]) if len(size_cm) > 0 else 17
    h_cm = float(size_cm[1]) if len(size_cm) > 1 else 6.2
    w_px = max(320, int(round(w_cm / 2.54 * 96)))
    h_px = max(240, int(round(h_cm / 2.54 * 96)))
    if not panels:
        w_px, h_px = 800, 400
    else:
        panels = _collect_bounds(panels)

    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" '
                 'height="%d" viewBox="0 0 %d %d" data-schema="figure-model-v1">'
                 % (w_px, h_px, w_px, h_px))
    parts.append('<defs><style>text{font-family:%s;}</style></defs>'
                 % xesc(style.get("font_family", "Arial, sans-serif")))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>'
                 % (w_px, h_px))
    if not panels:
        parts.append('<text x="40" y="60" font-size="14" fill="#333333">'
                     '无可用图面（材料缺失或列未识别）</text>')
    else:
        cols = max(1, ncols)
        rows = max(1, nrows)
        pw, ph = w_px / cols, h_px / rows
        for i, panel in enumerate(panels):
            r, c = i // cols, i % cols
            parts.extend(_render_panel(panel, c * pw, r * ph, pw, ph, style))
    if fig.get("title"):
        parts.append('<text x="%.2f" y="22" text-anchor="middle" '
                     'font-family="%s" font-size="13" font-weight="bold" '
                     'fill="#000000">%s</text>'
                     % (w_px / 2, xesc(style.get("font_family", "Arial")),
                        xesc(fig["title"])))
    parts.append('</svg>')
    r = atomic_write_text(out_path, "\n".join(parts))
    if not r.ok:
        return r
    return Result(True, out_path)


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        tags = {}
        for e in root.iter():
            tag = e.tag.split("}")[-1]
            tags[tag] = tags.get(tag, 0) + 1
        return {"parsed": True, "root": root.tag.split("}")[-1],
                "elements": len(list(root.iter())),
                "viewBox": root.get("viewBox", ""), "tags": tags}
    except Exception as e:
        return {"parsed": False, "error": str(e)}


# --------------------------------------------------------------------------
# 导出（外部渲染器经 subprocess，超时/缺失均降级）
# --------------------------------------------------------------------------

def run_tool(cmd, timeout=SUBPROCESS_TIMEOUT):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr, None
    except FileNotFoundError:
        return None, b"", b"", "tool not found"
    except subprocess.TimeoutExpired as e:
        return None, b"", b"", "timeout after %ds" % timeout
    except OSError as e:
        return None, b"", b"", str(e)


def _file_ok(path):
    return os.path.exists(path) and os.path.getsize(path) > 0


def _try_png(svg, png):
    attempts = [
        ["rsvg-convert", "-w", "1600", "-o", png, svg],
        ["inkscape", svg, "--export-type=png", "--export-filename=" + png,
         "--export-width=1600"],
        ["magick", svg, "-resize", "1600x", png],
        ["convert", svg, "-resize", "1600x", png],
    ]
    for cmd in attempts:
        rc, _o, _e, _err = run_tool(cmd)
        if rc == 0 and _file_ok(png):
            return " ".join(cmd)
    code = ("import cairosvg,sys;"
            "cairosvg.svg2png(url=sys.argv[1],write_to=sys.argv[2],"
            "output_width=1600)")
    rc, _o, _e, _err = run_tool([sys.executable, "-c", code, svg, png])
    if rc == 0 and _file_ok(png):
        return "cairosvg"
    return None


def _try_pdf(svg, pdf):
    attempts = [
        ["rsvg-convert", "-f", "pdf", "-o", pdf, svg],
        ["inkscape", svg, "--export-type=pdf", "--export-filename=" + pdf],
        ["magick", svg, pdf],
        ["convert", svg, pdf],
    ]
    for cmd in attempts:
        rc, _o, _e, _err = run_tool(cmd)
        if rc == 0 and _file_ok(pdf):
            return " ".join(cmd)
    code = ("import cairosvg,sys;"
            "cairosvg.svg2pdf(url=sys.argv[1],write_to=sys.argv[2])")
    rc, _o, _e, _err = run_tool([sys.executable, "-c", code, svg, pdf])
    if rc == 0 and _file_ok(pdf):
        return "cairosvg"
    return None


def export_svg(svg_path, out_dir, work_dir):
    base = os.path.splitext(os.path.basename(svg_path))[0]
    inv = svg_inventory(svg_path)
    try:
        vb = inv.get("viewBox", "")
        parts = vb.split()
        w_px = int(float(parts[2])) if len(parts) >= 4 else 1600
        h_px = int(float(parts[3])) if len(parts) >= 4 else 1000
    except Exception:
        w_px, h_px = 1600, 1000
    records = []
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")
    tool_png = _try_png(svg_path, png)
    if tool_png:
        records.append({"path": base + ".png", "format": "png",
                        "width_px": w_px, "height_px": h_px, "dpi": None,
                        "color_space": "RGB", "font_check": "rasterized",
                        "tool": tool_png, "status": "ok", "note": ""})
    else:
        records.append({"path": base + ".png", "format": "png",
                        "status": "failed",
                        "reason": "未找到可用渲染器（rsvg-convert/inkscape/magick/cairosvg）",
                        "note": "保留 SVG 源文件，不伪造 PNG"})
    tool_pdf = _try_pdf(svg_path, pdf)
    if tool_pdf:
        records.append({"path": base + ".pdf", "format": "pdf",
                        "tool": tool_pdf, "status": "ok",
                        "font_check": "embedded-or-subset", "note": ""})
    else:
        records.append({"path": base + ".pdf", "format": "pdf",
                        "status": "failed", "reason": "未找到可用渲染器",
                        "note": "保留 SVG 源文件"})
    return records


# --------------------------------------------------------------------------
# 校验与合并
# --------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    r = load_json(result_path)
    if not r.ok:
        issues.append("result.json 缺失或不可解析: %s" % r.error)
        return issues, warnings
    res = r.value
    for k in ("case_id", "status"):
        if not res.get(k):
            issues.append("缺少必填字段 %s" % k)
    if res.get("status") not in ("complete", "partial", "failed",
                                 "insufficient_evidence", "input_error"):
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
        if p and not os.path.exists(full):
            issues.append("主产物缺失: %s" % p)
    for ef in res.get("export_files", []):
        if ef.get("status") == "ok":
            full = os.path.join(output_dir, os.path.basename(ef.get("path", "")))
            if not os.path.exists(full):
                issues.append("导出文件缺失: %s" % ef.get("path"))
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    r = load_json(result_path)
    res = r.value if r.ok else make_skeleton(
        {"case_id": "unknown", "case_keys": [], "output_contract": None})
    ev_obj = load_json(evidence_path).value if evidence_path else None
    spec_obj = load_json(spec_path).value if spec_path else None
    if isinstance(ev_obj, dict):
        res["evidence_map"] = ev_obj.get("evidence_map", [])
        res["provenance"] = ev_obj.get("provenance", [])
        res["sources"] = ev_obj.get("sources", [])
    if isinstance(spec_obj, dict):
        res["figure_model_path"] = spec_path
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map/provenance/figure_model 到 result.json"})
    if res.get("errors"):
        res["status"] = "failed"
    elif not res.get("primary_outputs") and not res.get("editable_source_files"):
        res["status"] = "failed"
    elif res.get("uncertainty"):
        res["status"] = "partial"
    elif res.get("export_files") and any(e.get("status") == "failed"
                                         for e in res["export_files"]):
        res["status"] = "partial"
    else:
        res["status"] = "complete"
    res.setdefault("runtime", {})["finished_at"] = now_iso()
    save_json(result_path, res)
    return res


def build_plan(summary, materials, model):
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": summary.get("case_id", "unknown"),
        "created_at": now_iso(),
        "goal": "电池充放电与循环性能作图",
        "plot_types": [p.get("kind") for p in
                       model.get("figure", {}).get("panels", [])],
        "steps": [
            {"no": 1, "action": "scaffold",
             "input": "/input/case.json + /input/task.md",
             "output": "/app/output/result.json", "note": "先落盘 partial 骨架"},
            {"no": 2, "action": "extract", "input": "材料数据文件",
             "output": "figure_model.json + evidence_map.json"},
            {"no": 3, "action": "render", "input": "figure_model.json",
             "output": "figure.svg"},
            {"no": 4, "action": "export", "input": "figure.svg",
             "output": "figure.png/pdf"},
            {"no": 5, "action": "validate+merge",
             "input": "result.json + 产物", "output": "终版 result.json"},
        ],
        "data_sources": model.get("sources", []),
        "assumptions": [
            {"item": "充放电曲线 x 轴取容量列（无容量列时取时间列）",
             "reason": "题目要求充放电曲线，容量-电压是通行画法"},
            {"item": "按容量拐点拆分 charge/discharge 段",
             "reason": "避免把充放电路径混画成一条单调线"},
        ],
        "decisions": [
            {"decision": "以 figure_model.json 作为机器可校验中间表示",
             "reason": "模型与渲染解耦，改数据/改模型可重绘，可独立 diff/审计"},
        ],
    }


def probe_environment():
    tools = {}
    for t in ("rsvg-convert", "inkscape", "magick", "convert", "pdftoppm"):
        rc = run_tool([t, "--version"] if t != "convert" else [t, "-version"])
        tools[t] = "available" if rc[0] == 0 else "missing"
    try:
        import importlib.util
        has_cairo = importlib.util.find_spec("cairosvg") is not None
    except Exception:
        has_cairo = False
    tools["cairosvg"] = "available" if has_cairo else "missing"
    return {"python": sys.version.split()[0], "tools": tools}
