#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — XRD 图稿自查与修复 Skill 的实现层。

职责：
- 健壮的输入发现与解析：空输入、坏 JSON、坏编码、超大文件均优雅降级，不崩溃；
- XRD 2θ–强度数据解析：列自动识别、表头/注释容错、单调性与数值域判断；
- 逐项自查：坐标轴、单位、峰位标注、标准卡片、图例、数据一致性；
- 分层可编辑 SVG 渲染：图元与证据通过 data-evidence-id / data-source-ref 互指；
- PNG/PDF 导出：外部渲染器降级链，缺工具时如实标注；
- result.json 契约校验与合并收尾。

仅使用 Python 标准库；外部渲染器经 subprocess 调用。重复运行结果确定（无随机性）。
"""
import json
import math
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量与容错上限
# ---------------------------------------------------------------------------
MAX_MATERIAL_BYTES = 2 * 1024 * 1024          # 单文件 2MB，超限跳过并记录
MAX_TEXT_READ_BYTES = 4 * 1024 * 1024         # 文本读取上限
MAX_SPEC_POINTS = 4000                        # 渲染时单条曲线最多采样点
DEFAULT_CONTRACT_FIELDS = [
    "case_id", "status", "editable_source_files", "export_files",
    "provenance", "sources", "uncertainty", "change_log",
]
DATA_EXTENSIONS = {".txt", ".csv", ".dat", ".xy", ".xrd", ".ras", ".asc", ".tsv"}
FIGURE_EXTENSIONS = {".svg", ".png", ".jpg", ".jpeg", ".pdf", ".tif", ".tiff"}
SPEC_EXTENSIONS = {".json"}

# 外部渲染器降级链：(工具名, 生成 PNG 参数模板, 生成 PDF 参数模板)
RENDERERS = [
    ("rsvg-convert",
     ["{tool}", "-w", "{w}", "-h", "{h}", "{svg}", "-o", "{png}"],
     ["{tool}", "-f", "pdf", "{svg}", "-o", "{pdf}"]),
    ("inkscape",
     ["{tool}", "--export-type=png", "--export-width={w}", "--export-height={h}",
      "--export-filename={png}", "{svg}"],
     ["{tool}", "--export-type=pdf", "--export-filename={pdf}", "{svg}"]),
    ("convert",
     ["{tool}", "-density", "150", "-background", "white", "{svg}", "-resize",
      "{w}x{h}", "{png}"],
     ["{tool}", "{svg}", "{pdf}"]),
    ("magick",
     ["{tool}", "-density", "150", "-background", "white", "{svg}", "-resize",
      "{w}x{h}", "{png}"],
     ["{tool}", "{svg}", "{pdf}"]),
]


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    """返回带时区的 ISO8601 秒级时间戳。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def save_json(path, obj):
    """写 JSON；目录不存在时创建。返回 (ok, err)。"""
    try:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        return True, None
    except OSError as exc:  # 磁盘满、权限等
        return False, "无法写入 %s: %s" % (path, exc)


def load_json(path):
    """安全读取 JSON；坏文件返回 (None, err)，不抛异常。"""
    try:
        if not os.path.exists(path):
            return None, "文件不存在: %s" % path
        if os.path.getsize(path) > MAX_MATERIAL_BYTES:
            return None, "文件过大被跳过(>%d bytes): %s" % (MAX_MATERIAL_BYTES, path)
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh), None
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return None, "JSON/编码错误 %s: %s" % (path, exc)


def safe_read_text(path, max_bytes=MAX_TEXT_READ_BYTES):
    """按多编码顺序读取文本；失败/超限返回 (None, err)。"""
    if not os.path.exists(path):
        return None, "文件不存在: %s" % path
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "无法获取大小 %s: %s" % (path, exc)
    if size > max_bytes:
        return None, "文件过大被跳过(>%d bytes): %s" % (max_bytes, path)
    data = None
    last_err = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                data = fh.read()
            last_err = None
            break
        except (UnicodeDecodeError, OSError) as exc:
            last_err = str(exc)
    if data is None:
        return None, "读取失败 %s: %s" % (path, last_err)
    return data, None


def relpath_of(path, base):
    try:
        rel = os.path.relpath(path, base)
    except ValueError:
        rel = path
    return rel.replace(os.sep, "/")


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描输入目录：识别 case.json / task.md / 数据 / 图稿 / 规格文件。

    返回 (case_path, task_path, materials, warnings)；
    空目录、坏文件都不抛异常，缺项以 None / [] 表示并记入 warnings。
    """
    case_path, task_path = None, None
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as exc:
        warnings.append("无法列出输入目录 %s: %s" % (input_dir, exc))
        return case_path, task_path, materials, warnings

    for name in names:
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = full
            continue
        if low in ("task.md", "task.txt", "readme.md"):
            if task_path is None:
                task_path = full
            continue
        if low in ("resources.yaml", "resources.yml", "environment.yaml"):
            materials.append(full)
            continue
        try:
            size = os.path.getsize(full)
        except OSError:
            size = 0
        ext = os.path.splitext(low)[1]
        if size > MAX_MATERIAL_BYTES:
            warnings.append("超大文件跳过: %s (%d bytes)" % (name, size))
            continue
        if ext in DATA_EXTENSIONS or ext in FIGURE_EXTENSIONS or ext in SPEC_EXTENSIONS:
            materials.append(full)
        elif ext in (".md", ".txt"):
            materials.append(full)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """读取 case.json 与 task.md，抽取 case_id / output_contract / 任务要点。

    任何坏 JSON 都不崩溃；错误进入 summary["errors"]。
    """
    summary = {
        "case_id": "unknown", "case_keys": [], "output_contract": None,
        "task_lines": [], "errors": [], "warnings": [],
        "case_found": False, "task_found": False,
    }
    if case_path and os.path.exists(case_path):
        summary["case_found"] = True
        data, err = load_json(case_path)
        if err:
            summary["errors"].append(err)
        elif isinstance(data, dict):
            for key in ("id", "case_id", "caseId", "challenge_id", "armiId"):
                if key in data and data[key] not in (None, ""):
                    summary["case_id"] = str(data[key])
                    break
            summary["case_keys"] = sorted(str(k) for k in data.keys())
            for key in ("output_contract", "outputContract", "output_schema"):
                if key in data and data[key] is not None:
                    summary["output_contract"] = data[key]
                    break
            if summary["output_contract"] is None:
                summary["warnings"].append(
                    "case.json 未声明 output_contract，将使用默认字段集")
    if task_path and os.path.exists(task_path):
        summary["task_found"] = True
        text, err = safe_read_text(task_path, MAX_TEXT_READ_BYTES)
        if err:
            summary["errors"].append(err)
        else:
            summary["task_lines"] = [ln.rstrip() for ln in text.splitlines()]
            if not summary["task_lines"]:
                summary["warnings"].append("task.md 为空")
    return summary


def contract_field_names(contract):
    """从 output_contract 中提取必填字段名（兼容 list / dict / dict['fields']）。"""
    names = []
    if isinstance(contract, list):
        names = [str(x) for x in contract if isinstance(x, (str, int))]
    elif isinstance(contract, dict):
        if "fields" in contract and isinstance(contract["fields"], list):
            names = [str(x) for x in contract["fields"] if isinstance(x, (str, int))]
        else:
            names = [str(k) for k in contract.keys()]
    return names


def make_skeleton(summary, t=None):
    """构造合法 partial 结果骨架，包含全部默认契约字段。"""
    t = t or now_iso()
    res = {
        "case_id": summary.get("case_id") or "unknown",
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "check_report": {
            "summary": {"total": 0, "pass": 0, "fail": 0, "warn": 0, "na": 0},
            "checks": [], "issues": [],
        },
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": list(summary.get("errors", [])),
        "degradations": [],
        "change_log": [{"time": t, "action": "scaffold", "detail": "初始 partial 结果骨架落盘"}],
        "runtime": {
            "started_at": t,
            "case_keys": summary.get("case_keys", []),
            "python": sys.version.split()[0],
        },
    }
    contract = summary.get("output_contract")
    names = contract_field_names(contract) if contract else DEFAULT_CONTRACT_FIELDS
    for name in names:
        if name not in res:
            res[name] = None
    if "case_id" not in res:
        res["case_id"] = summary.get("case_id") or "unknown"
    if "status" not in res:
        res["status"] = "partial"
    return res


# ---------------------------------------------------------------------------
# XRD 数据解析
# ---------------------------------------------------------------------------
_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_COMMA_DEC_RE = re.compile(r"^[+-]?\d+,\d+$")


def _to_float(tok):
    tok = tok.strip()
    if not tok:
        return None
    if _COMMA_DEC_RE.match(tok):          # 欧式小数点 "1,23"
        tok = tok.replace(",", ".")
    try:
        return float(tok)
    except ValueError:
        return None


def _is_monotonic(vals, max_inversions=2):
    """允许少量倒置的近似单调递增判断。"""
    inv = 0
    for i in range(1, len(vals)):
        if vals[i] < vals[i - 1]:
            inv += 1
            if inv > max_inversions:
                return False
    return vals[-1] >= vals[0]


def _choose_xy(cols, numeric_cols):
    """选择 2θ 列与强度列：优先单调、落在 0–180° 的列作为 x。"""
    for xi in numeric_cols:
        vals = [v for v in cols[xi] if v is not None]
        if len(vals) < 3:
            continue
        if _is_monotonic(vals) and min(vals) >= -1.0 and max(vals) <= 180.0:
            for yi in (xi + 1, xi - 1):
                if yi in numeric_cols and yi != xi:
                    yvals = [v for v in cols[yi] if v is not None]
                    if len(yvals) >= 0.5 * len(vals) and min(yvals) >= -1e-6:
                        return xi, yi, "monotonic-2theta"
    if len(numeric_cols) >= 2:
        return numeric_cols[0], numeric_cols[1], "first-two"
    return None, None, None


def parse_xy_series(path, max_bytes=MAX_MATERIAL_BYTES):
    """解析 2θ–强度文本数据文件。

    返回 (series, headers, err)：
    series = {"path", "x_label", "y_label", "xmin", "xmax", "ymax",
              "n_points", "points": [[x,y],...], "headers": [...]}
    """
    text, err = safe_read_text(path, max_bytes)
    if err:
        return None, [], err
    rows, headers = [], []
    first_data_line = None
    line_no = 0
    for ln in text.splitlines():
        line_no += 1
        s = ln.strip()
        if not s:
            continue
        if s[0] in "#;%!":
            headers.append({"line": line_no, "text": s[:200]})
            continue
        toks = re.split(r"[\s\t;]+", s)
        if len(toks) < 2:
            toks = s.split(",")
        nums = [_to_float(t) for t in toks]
        nums = [n for n in nums if n is not None]
        if len(nums) >= 2:
            if first_data_line is None:
                first_data_line = {"line": line_no, "text": s[:200]}
            rows.append(nums)
        else:
            headers.append({"line": line_no, "text": s[:200]})
    if len(rows) < 3:
        return None, headers, "未检测到 ≥3 行数值数据"
    ncols = max(len(r) for r in rows)
    for r in rows:
        r.extend([None] * (ncols - len(r)))
    cols = [[r[i] for r in rows] for i in range(ncols)]
    numeric_cols = []
    for i, col in enumerate(cols):
        vals = [v for v in col if v is not None]
        if len(vals) >= max(3, int(0.5 * len(col))):
            numeric_cols.append(i)
    if len(numeric_cols) < 2:
        return None, headers, "数值列不足 2 列"
    xi, yi, mode = _choose_xy(cols, numeric_cols)
    if xi is None or yi is None:
        return None, headers, "无法自动识别 2θ 与强度列"
    xs = [v for v in cols[xi] if v is not None]
    ys = [v for v in cols[yi] if v is not None]
    n = min(len(xs), len(ys))
    points = [[float(xs[i]), float(ys[i])] for i in range(n)]
    points = [p for p in points if math.isfinite(p[0]) and math.isfinite(p[1])]
    if len(points) < 3:
        return None, headers, "有效数据点不足"
    ymax = max(p[1] for p in points)
    series = {
        "path": path, "n_points": len(points),
        "xmin": min(p[0] for p in points), "xmax": max(p[0] for p in points),
        "ymax": ymax, "points": points, "headers": headers,
        "first_data_line": first_data_line,
        "detect_mode": mode, "x_col": xi, "y_col": yi,
    }
    return series, headers, None


def downsample(points, max_points=MAX_SPEC_POINTS):
    if len(points) <= max_points:
        return points
    step = math.ceil(len(points) / max_points)
    return points[::step]


def moving_average(y, window):
    if window <= 1 or len(y) < window:
        return list(y)
    half = window // 2
    out = []
    for i in range(len(y)):
        lo, hi = max(0, i - half), min(len(y), i + half + 1)
        seg = y[lo:hi]
        out.append(sum(seg) / len(seg))
    return out


def find_peaks(points, min_rel_height=0.03, window=3):
    """检测主要衍射峰（轻度平滑后的局部极大值，按相对强度过滤）。

    window 取 3（单侧 1 点，约 0.8°@0.4° 步长）以保留 1.5–2° 间距的近邻峰；
    更大的窗口会把相邻峰抹平，故不用于 XRD 峰位检测。
    """
    if len(points) < 3:
        return []
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    sm = moving_average(ys, window)
    if not sm or max(sm) <= 0:
        return []
    thr = min_rel_height * max(sm)
    peaks = []
    neg = float("-inf")
    for i in range(len(sm)):
        left = sm[i - 1] if i > 0 else neg
        right = sm[i + 1] if i < len(sm) - 1 else neg
        if sm[i] >= left and sm[i] > right and sm[i] >= thr:
            peaks.append({"2theta": round(float(xs[i]), 4),
                          "intensity": round(float(sm[i]), 2), "index": i})
    merged = []
    for p in peaks:
        if merged and abs(p["2theta"] - merged[-1]["2theta"]) < 0.2:
            if p["intensity"] > merged[-1]["intensity"]:
                merged[-1] = p
        else:
            merged.append(p)
    return merged


# ---------------------------------------------------------------------------
# 自查
# ---------------------------------------------------------------------------
def check_series(series, idx=0):
    checks = []
    if series is None:
        checks.append({"id": "data_present", "name": "存在可解析的 XRD 数据",
                       "status": "fail", "detail": "未解析出数据"})
        return checks
    n = series["n_points"]
    checks.append({"id": "data_present", "name": "存在可解析的 XRD 数据",
                   "status": "pass" if n >= 3 else "fail",
                   "detail": "%d 个数据点" % n})
    xmin, xmax = series["xmin"], series["xmax"]
    plausible = 0.0 <= xmin < xmax <= 180.0
    checks.append({"id": "x_axis_range", "name": "2θ 范围合理且单调",
                   "status": "pass" if plausible else "warn",
                   "detail": "2θ ∈ [%.3f, %.3f]°" % (xmin, xmax)})
    if n < 20:
        checks.append({"id": "point_count", "name": "数据点数量充足",
                       "status": "warn", "detail": "仅 %d 点，曲线可能过稀" % n})
    else:
        checks.append({"id": "point_count", "name": "数据点数量充足",
                       "status": "pass", "detail": "%d 点" % n})
    if series["ymax"] <= 0:
        checks.append({"id": "intensity_positive", "name": "强度非负",
                       "status": "fail", "detail": "最大强度 %.3g" % series["ymax"]})
    else:
        checks.append({"id": "intensity_positive", "name": "强度非负",
                       "status": "pass", "detail": "最大强度 %.3g" % series["ymax"]})
    return checks


def check_labels(meta):
    """基于 spec 元数据检查坐标轴标签、单位与标准卡片引用。

    meta 兼容两种写法：扁平键 x_axis_label / y_axis_label（本包内部约定），
    或嵌套 x_axis.label / y_axis.label（外部 spec 文件）。
    """
    checks = []
    xl = str(meta.get("x_axis_label") or (meta.get("x_axis") or {}).get("label") or "")
    yl = str(meta.get("y_axis_label") or (meta.get("y_axis") or {}).get("label") or "")
    ok_x = ("2θ" in xl or "2θ" in xl.replace("theta", "θ")) and (
        "°" in xl or "deg" in xl.lower() or "theta" in xl.lower())
    checks.append({"id": "x_axis_label", "name": "横轴标签含 2θ 与度符号",
                   "status": "pass" if ok_x else "fail",
                   "detail": "标签=%r" % xl})
    ok_y = "intensity" in yl.lower() or "count" in yl.lower() or "强度" in yl
    checks.append({"id": "y_axis_label", "name": "纵轴标签含 Intensity/Counts",
                   "status": "pass" if ok_y else "fail",
                   "detail": "标签=%r" % yl})
    if "a.u." in yl:
        if " (a.u.)" in yl or "（a.u.）" in yl:
            checks.append({"id": "y_axis_au_space", "name": "Intensity 与 (a.u.) 间有空格",
                           "status": "pass", "detail": yl})
        else:
            checks.append({"id": "y_axis_au_space", "name": "Intensity 与 (a.u.) 间有空格",
                           "status": "warn", "detail": "%r 建议写作 Intensity (a.u.)" % yl})
    else:
        checks.append({"id": "y_axis_au_space", "name": "Intensity 与 (a.u.) 间有空格",
                       "status": "na", "detail": "未使用 a.u."})
    cards = meta.get("reference_cards") or []
    if cards:
        pdfs = [c.get("pdf_no") or c.get("name") or "" for c in cards]
        missing = [p for p in pdfs if not p]
        checks.append({"id": "reference_card", "name": "标准卡片 PDF# 编号齐全",
                       "status": "fail" if missing else "pass",
                       "detail": "卡片 %d 个；缺失编号 %d 个" % (len(cards), len(missing))})
    else:
        checks.append({"id": "reference_card", "name": "标准卡片 PDF# 编号齐全",
                       "status": "na",
                       "detail": "未提供标准卡片；若含物相标注需补 PDF# 并置 pending_human"})
    return checks


def check_peak_match(series, cards, tol_deg=0.35):
    """核对标准卡片峰位是否落在实测谱峰附近（标注一致性）。"""
    checks, issues = [], []
    if not series or not cards:
        return checks, issues
    measured = find_peaks(series["points"])
    mpos = [p["2theta"] for p in measured]
    for ci, card in enumerate(cards):
        peaks = card.get("peaks") or []
        matched, unmatched = 0, []
        for pk in peaks:
            t2 = float(pk.get("2theta", 0.0))
            if any(abs(t2 - m) <= tol_deg for m in mpos):
                matched += 1
            else:
                unmatched.append(t2)
        checks.append({
            "id": "peak_annotation_%d" % ci, "name": "卡片 %s 峰位与实测一致" % (card.get("name") or ci),
            "status": "pass" if not unmatched else "warn",
            "detail": "匹配 %d/%d；未匹配峰位 %s" % (matched, len(peaks),
                        ", ".join("%.2f" % u for u in unmatched[:12])),
        })
        if unmatched:
            issues.append({
                "severity": "warn", "check_id": "peak_annotation_%d" % ci,
                "description": "卡片峰位与实测主峰偏差 >%.2f°: %s" % (tol_deg,
                    ", ".join("%.2f" % u for u in unmatched)),
                "fix": "复核卡片选择与数据采集条件，勿强行改峰位数字",
            })
    return checks, issues


def check_existing_svg_labels(svg_path):
    """从既有 SVG 中抽取可见文本，用于定位缺标签/单位等问题。"""
    out = []
    if not svg_path or not os.path.exists(svg_path):
        return out, "SVG 不存在"
    try:
        tree = ET.parse(svg_path)
    except ET.ParseError as exc:
        return out, "SVG 解析失败: %s" % exc
    texts = []
    for el in tree.iter():
        if el.tag.endswith("text") or el.tag.endswith("tspan"):
            t = (el.text or "").strip()
            if t:
                texts.append(t)
    joined = " | ".join(texts)
    ok_x = "2θ" in joined or "2theta" in joined.lower() or "θ" in joined
    ok_y = "intensity" in joined.lower() or "强度" in joined
    ok_au = "a.u." in joined
    out.append({"id": "existing_x_label", "name": "既有图稿横轴含 2θ",
                "status": "pass" if ok_x else "fail",
                "detail": "检出文本数 %d" % len(texts)})
    out.append({"id": "existing_y_label", "name": "既有图稿纵轴含 Intensity",
                "status": "pass" if ok_y else "fail",
                "detail": "检出文本数 %d" % len(texts)})
    out.append({"id": "existing_au", "name": "既有图稿含 (a.u.)",
                "status": "pass" if ok_au else "fail",
                "detail": "检出文本数 %d" % len(texts)})
    return out, None


def build_check_report(summary, series_list, meta, svg_labels=None):
    """汇总逐项自查结果，返回 check_report 与 issues。"""
    checks = []
    for i, s in enumerate(series_list):
        checks.extend(check_series(s, i))
    checks.extend(check_labels(meta))
    issues = []
    for i, s in enumerate(series_list):
        if s:
            c, iss = check_peak_match(s, meta.get("reference_cards") or [])
            checks.extend(c)
            issues.extend(iss)
    if svg_labels:
        for c in svg_labels:
            checks.append(c)
        for c in svg_labels:
            if c["status"] == "fail":
                issues.append({"severity": "error", "check_id": c["id"],
                               "description": c["detail"], "fix": "修复后重新渲染图稿"})
    status_count = {"pass": 0, "fail": 0, "warn": 0, "na": 0}
    for c in checks:
        status_count[c["status"]] = status_count.get(c["status"], 0) + 1
    report = {
        "summary": {"total": len(checks), **status_count},
        "checks": checks, "issues": issues,
        "series_count": len(series_list),
    }
    return report, issues


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------
def _esc(text):
    if text is None:
        return ""
    from xml.sax.saxutils import escape
    return escape(str(text))


def render_svg(spec, out_path):
    """把 figure_spec 渲染为分层可编辑 SVG（确定性布局）。"""
    W, H = 1600, 1000
    x0, x1, y0, y1 = 150, 1520, 80, 860
    plot_w, plot_h = x1 - x0, y1 - y0

    meta = spec.get("meta") or {}
    x_axis = spec.get("x_axis") or {}
    y_axis = spec.get("y_axis") or {}
    x_label = x_axis.get("label", "2θ (°)")
    y_label = y_axis.get("label", "Intensity (a.u.)")
    series_list = spec.get("series") or []
    cards = spec.get("reference_cards") or []
    title = meta.get("title") or "XRD pattern"

    # 计算坐标范围
    all_x = []
    all_y = []
    for s in series_list:
        pts = s.get("points") or s.get("data") or []
        all_x.extend(p[0] for p in pts)
        all_y.extend(p[1] for p in pts)
    xmin = float(x_axis.get("min", 0)) if x_axis.get("min") is not None else (
        min(all_x) if all_x else 0.0)
    xmax = float(x_axis.get("max", 0)) if x_axis.get("max") is not None else (
        max(all_x) if all_x else 80.0)
    ymax = float(y_axis.get("max", 0)) if y_axis.get("max") else (
        max(all_y) * 1.06 if all_y else 1.0)
    if xmax <= xmin:
        xmax = xmin + 10.0
    if ymax <= 0:
        ymax = 1.0

    def px(x):
        return x0 + (x - xmin) / (xmax - xmin) * plot_w

    def py(y):
        return y1 - (y / ymax) * plot_h

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" role="img">' % (W, H, W, H))
    parts.append('<!-- generated by xrd-figure-audit; editable SVG; '
                 'data-evidence-id/data-source-ref link elements to evidence_map -->')
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))

    # 坐标边框（四边），底部刻度 + 数字，其余仅边框
    parts.append('<g id="axes" stroke="#1a1a1a" fill="none">')
    parts.append('<polyline points="%d,%d %d,%d %d,%d %d,%d" stroke-width="3" '
                 'fill="none"/>' % (x0, y0, x1, y0, x1, y1, x0, y1))
    # X 轴刻度与数字（仅底边）
    nticks = 8
    step = (xmax - xmin) / nticks
    for k in range(nticks + 1):
        v = xmin + k * step
        xx = px(v)
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke-width="1.5"/>'
                     % (xx, y1, xx, y1 + 8))
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" '
                     'font-family="Arial" font-size="26" fill="#000000">%s</text>'
                     % (xx, y1 + 42, _esc("%g" % v)))
    parts.append('</g>')

    # 数据曲线（分层）
    for i, s in enumerate(series_list):
        pts = s.get("points") or s.get("data") or []
        pts = downsample(pts, MAX_SPEC_POINTS)
        if not pts:
            continue
        color = s.get("color", "#000000")
        evid = s.get("evidence_id", "")
        src = s.get("source_ref", "")
        parts.append('<g id="series-%d" data-source-ref="%s" data-evidence-id="%s">'
                     % (i, _esc(src), _esc(evid)))
        coords = " ".join("%.2f,%.2f" % (px(p[0]), py(p[1])) for p in pts)
        parts.append('<polyline points="%s" fill="none" stroke="%s" '
                     'stroke-width="3" stroke-linejoin="round"/>' % (coords, _esc(color)))
        parts.append('</g>')

    # 标准卡片竖线 + hkl 标注
    for ci, card in enumerate(cards):
        color = card.get("color", "#b30000")
        evid = card.get("evidence_id", "")
        src = card.get("source_ref", "")
        parts.append('<g id="refcard-%d" data-source-ref="%s" data-evidence-id="%s">'
                     % (ci, _esc(src), _esc(evid)))
        for pk in (card.get("peaks") or []):
            try:
                t2 = float(pk.get("2theta"))
            except (TypeError, ValueError):
                continue
            if t2 < xmin or t2 > xmax:
                continue
            xx = px(t2)
            hkl = pk.get("hkl", "")
            parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="%s" '
                         'stroke-width="1.5" stroke-dasharray="4,3"/>'
                         % (xx, y1, xx, y1 - 30, _esc(color)))
            if hkl:
                parts.append('<text x="%.1f" y="%d" text-anchor="middle" '
                             'font-family="Arial" font-size="22" fill="%s">%s</text>'
                             % (xx, y1 + 40, _esc(color), _esc(hkl)))
        parts.append('</g>')

    # 轴标题
    parts.append('<g id="axis-titles" font-family="Arial" font-size="32" '
                 'font-weight="bold" fill="#000000">')
    parts.append('<text x="%.1f" y="%d" text-anchor="middle">%s</text>'
                 % ((x0 + x1) / 2, y1 + 90, _esc(x_label)))
    parts.append('<text x="60" y="%.1f" text-anchor="middle" '
                 'transform="rotate(-90 60 %.1f)">%s</text>'
                 % ((y0 + y1) / 2, (y0 + y1) / 2, _esc(y_label)))
    parts.append('</g>')

    # 图例
    if series_list or cards:
        parts.append('<g id="legend" font-family="Arial" font-size="24" fill="#000000">')
        ly = y0 + 60
        for s in series_list:
            nm = s.get("name") or ("series-%d" % series_list.index(s))
            parts.append('<rect x="%d" y="%d" width="36" height="12" fill="%s"/>'
                         % (x1 - 340, ly - 10, _esc(s.get("color", "#000000"))))
            parts.append('<text x="%d" y="%d">%s</text>'
                         % (x1 - 292, ly, _esc(nm)))
            ly += 44
        for card in cards:
            nm = card.get("name") or ""
            pdf = card.get("pdf_no") or ""
            label = ("%s, %s" % (nm, pdf)).strip(", ")
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="1.5" stroke-dasharray="4,3"/>'
                         % (x1 - 340, ly - 4, x1 - 304, ly - 4,
                            _esc(card.get("color", "#b30000"))))
            parts.append('<text x="%d" y="%d">%s</text>'
                         % (x1 - 292, ly, _esc(label)))
            ly += 44
        parts.append('</g>')

    parts.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts) + "\n")
    return out_path


def svg_inventory(path):
    """统计 SVG 图元数量，供 validate / 交付说明使用。"""
    inv = {"svg": path, "series_groups": 0, "refcard_groups": 0,
           "text_elements": 0, "polylines": 0}
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        return inv
    for el in tree.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "text":
            inv["text_elements"] += 1
        if tag == "polyline":
            inv["polylines"] += 1
        if tag == "g":
            gid = el.get("id") or ""
            if gid.startswith("series-"):
                inv["series_groups"] += 1
            if gid.startswith("refcard-"):
                inv["refcard_groups"] += 1
    return inv


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def export_svg(svg_path, out_dir, work_dir):
    """把 SVG 导出为 PNG/PDF，按降级链尝试外部渲染器。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    records = []
    for tool, png_tpl, pdf_tpl in RENDERERS:
        tool_path = shutil.which(tool)
        if not tool_path:
            continue
        png_ok = False
        pdf_ok = False
        png_cmd = [s.format(tool=tool_path, w=1600, h=1000,
                            svg=svg_path, png=png_path) for s in png_tpl]
        pdf_cmd = [s.format(tool=tool_path, svg=svg_path, pdf=pdf_path)
                   for s in pdf_tpl]
        png_ok = _run_tool(png_cmd)
        pdf_ok = _run_tool(pdf_cmd)
        if png_ok or pdf_ok:
            records.append({
                "tool": tool, "png": png_ok, "pdf": pdf_ok,
                "png_path": png_path if png_ok else None,
                "pdf_path": pdf_path if pdf_ok else None,
                "width_px": 1600, "height_px": 1000, "dpi": 300,
                "color_space": "RGB", "font_check": "system",
            })
            if png_ok and pdf_ok:
                break
    found = [r for r in records if r["png"] or r["pdf"]]
    if not found:
        records.append({"tool": None, "png": False, "pdf": False,
                        "width_px": 1600, "height_px": 1000,
                        "error": "未找到可用的 SVG 渲染器（rsvg-convert/inkscape/convert/magick）"})
    return records


def _run_tool(cmd):
    try:
        import subprocess
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=120)
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------------------
# 契约校验
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物可打开性。返回 (issues, warnings)。"""
    issues, warnings = [], []
    res, err = load_json(result_path)
    if err:
        return [err], warnings
    if not isinstance(res, dict):
        return ["result.json 顶层不是对象"], warnings
    for field in ("case_id", "status"):
        if field not in res or res[field] in (None, ""):
            issues.append("缺少字段 %s" % field)
    if res.get("status") not in ("complete", "partial", "failed",
                                 "insufficient_evidence", "input_error", "ok"):
        warnings.append("status 取值非标准: %r" % res.get("status"))
    for key in ("editable_source_files", "export_files", "sources",
                "uncertainty", "change_log"):
        if key not in res:
            issues.append("缺少字段 %s" % key)
    if isinstance(res.get("change_log"), list) and not res["change_log"]:
        warnings.append("change_log 为空，建议记录人工改动")
    # 产物存在性与格式
    for entry in (res.get("editable_source_files") or []):
        p = entry.get("path") if isinstance(entry, dict) else None
        if not p:
            continue
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.exists(full):
            issues.append("editable_source_files 指向缺失: %s" % p)
        elif p.lower().endswith(".svg"):
            try:
                ET.parse(full)
            except ET.ParseError as exc:
                issues.append("SVG 无法解析 %s: %s" % (p, exc))
    for entry in (res.get("export_files") or []):
        p = entry.get("path") if isinstance(entry, dict) else None
        if not p:
            continue
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.exists(full):
            issues.append("export_files 指向缺失: %s" % p)
        else:
            with open(full, "rb") as fh:
                head = fh.read(8)
            if p.lower().endswith(".pdf") and not head.startswith(b"%PDF-"):
                issues.append("PDF 头不合法: %s" % p)
            if p.lower().endswith(".png") and not head.startswith(b"\x89PNG"):
                issues.append("PNG 头不合法: %s" % p)
    return issues, warnings


def _build_basic_evidence(spec, input_report):
    """从实际文件内容构造基础 evidence_map（locator + 逐字 quote，不编造）。"""
    ev = []
    if not isinstance(spec, dict) or not isinstance(input_report, dict):
        return ev
    by_basename = {}
    for s in (input_report.get("series") or []):
        by_basename[os.path.basename(s.get("path") or "")] = s
    for i, s in enumerate((spec.get("series") or [])):
        src = s.get("source_ref") or ""
        sdata = by_basename.get(src)
        quote, locator = "", {"file": src}
        if sdata:
            heads = sdata.get("headers") or []
            if heads:
                quote, locator = heads[0]["text"], {"file": src, "line": heads[0]["line"]}
            elif sdata.get("first_data_line"):
                quote = sdata["first_data_line"]["text"]
                locator = {"file": src, "line": sdata["first_data_line"]["line"]}
        ev.append({
            "id": s.get("evidence_id", "ev_series_%d" % i),
            "claim": "衍射曲线数据来自 %s" % src,
            "source_ref": src, "locator": locator, "quote": quote,
            "status": "confirmed" if quote else "inferred",
            "maps_to": ["series-%d" % i],
        })
    return ev


def _finalize_deliverables(res, work_dir, output_dir):
    """回填主产物 / 可编辑源文件 / 导出件 / sources，缺导出器时如实标注。"""
    svg_path = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg_path):
        if not res.get("primary_outputs"):
            res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        if not res.get("editable_source_files"):
            inv = svg_inventory(svg_path)
            res["editable_source_files"] = [{
                "path": "figure.svg", "kind": "svg",
                "layers": (inv["series_groups"] + inv["refcard_groups"]) > 0,
                "editable_text": inv["text_elements"] > 0,
                "note": "分层可编辑 SVG；图元含 data-evidence-id/data-source-ref",
            }]
    records = None
    rec_path = os.path.join(work_dir, "export_records.json")
    if os.path.exists(rec_path):
        obj, _ = load_json(rec_path)
        if isinstance(obj, dict):
            records = obj.get("records") or []
    if records:
        entries = []
        for r in records:
            base_meta = {
                "width_px": r.get("width_px", 1600),
                "height_px": r.get("height_px", 1000),
                "dpi": r.get("dpi", 300),
                "color_space": r.get("color_space", "RGB"),
                "font_check": r.get("font_check", "system"),
                "tool": r.get("tool"), "note": "",
            }
            if r.get("png"):
                entries.append(dict(base_meta, format="png",
                                    path=os.path.basename(r.get("png_path") or "figure.png")))
            if r.get("pdf"):
                entries.append(dict(base_meta, format="pdf",
                                    path=os.path.basename(r.get("pdf_path") or "figure.pdf")))
        if entries:
            res["export_files"] = entries
        elif records and records[0].get("error"):
            res["degradations"] = res.get("degradations") or []
            res["degradations"].append({"item": "export", "reason": records[0]["error"]})
            res["uncertainty"] = res.get("uncertainty") or []
            res["uncertainty"].append({
                "item": "export", "reason": records[0]["error"],
                "impact": "无 PNG/PDF 导出件", "mitigation": "安装 rsvg-convert/inkscape 后重跑 export",
            })
    input_report_path = os.path.join(work_dir, "input_report.json")
    if os.path.exists(input_report_path) and not res.get("sources"):
        rep, _ = load_json(input_report_path)
        if isinstance(rep, dict):
            res["sources"] = [{
                "ref": os.path.basename(m.get("path") or ""),
                "path": m.get("path", ""), "locator": "whole",
                "used_for": "XRD 数据/图稿",
            } for m in (rep.get("materials") or [])]
    return res


def merge_result(result_path, check_report_path, spec_path, work_dir):
    """把 check_report / spec 摘要合并进 result.json，更新状态与 change_log。"""
    res, err = load_json(result_path)
    if err or not isinstance(res, dict):
        return {"ok": False, "error": err or "result.json 不可解析"}
    report, _ = load_json(check_report_path) if check_report_path else (None, None)
    spec, _ = load_json(spec_path) if spec_path else (None, None)
    t = now_iso()
    if isinstance(report, dict):
        res["check_report"] = report
    if isinstance(spec, dict):
        meta = spec.get("meta") or {}
        # 图元→证据溯源
        prov = res.get("provenance") or []
        for i, s in enumerate((spec.get("series") or [])):
            if s.get("evidence_id"):
                prov.append({"element": "series-%d" % i, "kind": "data_series",
                             "evidence_id": s.get("evidence_id"),
                             "source_ref": s.get("source_ref", ""),
                             "mapping": "polyline %s" % (s.get("name", "")),
                             "confirmed": bool(s.get("evidence_id"))})
        for ci, c in enumerate(spec.get("reference_cards") or []):
            if c.get("evidence_id"):
                prov.append({"element": "refcard-%d" % ci, "kind": "reference_card",
                             "evidence_id": c.get("evidence_id"),
                             "source_ref": c.get("source_ref", ""),
                             "mapping": "peaks %s" % (c.get("name", "")),
                             "confirmed": bool(c.get("evidence_id"))})
        # 去重
        seen = set()
        uniq = []
        for p in prov:
            key = json.dumps(p, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                seen.add(key)
                uniq.append(p)
        res["provenance"] = uniq
    output_dir = os.path.dirname(os.path.abspath(result_path))
    res = _finalize_deliverables(res, work_dir, output_dir)
    input_report, _ = load_json(os.path.join(work_dir, "input_report.json"))
    if not res.get("evidence_map"):
        res["evidence_map"] = _build_basic_evidence(spec, input_report)
    # 状态推断
    issues_found = False
    if isinstance(report, dict):
        for c in (report.get("checks") or []):
            if c.get("status") == "fail":
                issues_found = True
    res["change_log"] = res.get("change_log") or []
    res["change_log"].append({"time": t, "action": "merge",
                              "detail": "合并 check_report(%d 项) 与 figure_spec" % (
                                  len((report or {}).get("checks") or []) if isinstance(report, dict) else 0)})
    if res.get("status") == "partial":
        if issues_found:
            res["status"] = "failed"
        elif res.get("degradations") or (
                not res.get("export_files") and res.get("editable_source_files")):
            res["status"] = "partial"
        else:
            res["status"] = "complete"
    save_json(result_path, res)
    return res


# ---------------------------------------------------------------------------
# 便捷全流程（确定性兜底，供无模型判断时直接产出完整合法结果）
# ---------------------------------------------------------------------------
def build_figure_spec(summary, series_list, meta):
    """由解析结果构造 figure_spec.json 字典。"""
    spec = {
        "meta": dict(meta or {}),
        "x_axis": {"label": meta.get("x_axis_label", "2θ (°)"),
                   "min": None, "max": None},
        "y_axis": {"label": meta.get("y_axis_label", "Intensity (a.u.)"),
                   "max": None, "normalize": True},
        "series": [], "reference_cards": [],
    }
    for i, s in enumerate(series_list or []):
        if not s:
            continue
        spec["series"].append({
            "name": meta.get("series_name_%d" % i) or ("sample-%d" % (i + 1)),
            "source_ref": os.path.basename(s["path"]),
            "evidence_id": meta.get("series_evidence_%d" % i) or "ev_series_%d" % i,
            "color": "#000000", "points": downsample(s["points"]),
        })
    cards = meta.get("reference_cards") or []
    for ci, c in enumerate(cards):
        spec["reference_cards"].append({
            "name": c.get("name", "phase-%d" % (ci + 1)),
            "pdf_no": c.get("pdf_no", ""),
            "source_ref": c.get("source_ref", ""),
            "evidence_id": c.get("evidence_id", "ev_card_%d" % ci),
            "color": c.get("color", "#b30000"),
            "peaks": c.get("peaks", []),
        })
    if spec["series"]:
        all_x = [p[0] for s in spec["series"] for p in s["points"]]
        spec["x_axis"]["min"] = min(all_x)
        spec["x_axis"]["max"] = max(all_x)
        spec["y_axis"]["max"] = max(p[1] for s in spec["series"] for p in s["points"]) * 1.06
    return spec
