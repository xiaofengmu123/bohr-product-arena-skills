#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — XRD 图稿自查与修复的实现层（纯 Python 标准库）。

设计约定：
- 所有函数确定性：固定遍历顺序、无随机，重复运行结果一致。
- 文本按 utf-8-sig 优先读取并容错（BOM、坏编码、坏 JSON 均降级不崩溃）。
- 单文件大小上限 2MB（PDF 文本 4MB），超限跳过并记录。
- 坐标/几何只由 figure_spec.json 推导，SVG 与 PNG/PDF 同源，保证逐项一致。
"""

import json
import math
import os
import re
import struct
import subprocess
import zlib

TWO_MB = 2 * 1024 * 1024
FOUR_MB = 4 * 1024 * 1024

# ---------------------------------------------------------------------------
# 时间与 JSON / 文本 IO
# ---------------------------------------------------------------------------

def now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_json(path):
    """读取 JSON，容错 BOM/坏编码/坏 JSON；失败返回 {}（调用方自行记录错误）。"""
    if not path or not os.path.exists(path):
        return {}
    raw = _read_bytes(path)
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        return json.loads(text)
    except ValueError:
        return {}


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def read_text(path, limit=TWO_MB):
    """读取文本文件，容错编码；超限/缺失返回空串并给出说明。返回 (text, note)。"""
    if not path or not os.path.exists(path):
        return "", "missing"
    size = os.path.getsize(path)
    if size > limit:
        return "", "too_large:%d" % size
    raw = _read_bytes(path)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), "ok:" + enc
        except (UnicodeDecodeError, ValueError):
            continue
    return raw.decode("utf-8", errors="replace"), "replaced"


# ---------------------------------------------------------------------------
# 输入发现与骨架
# ---------------------------------------------------------------------------

MATERIAL_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff",
                 ".csv", ".tsv", ".txt", ".json", ".md", ".dat", ".xy",
                 ".xye", ".xls", ".xlsx", ".svg")


def discover_inputs(input_dir):
    """扫描输入目录：定位 case.json、task.md 与材料文件，不假设固定文件名。"""
    warnings = []
    case_path = ""
    task_path = ""
    materials = []
    if not os.path.isdir(input_dir):
        return "", "", [], ["input dir 不存在: %s" % input_dir]
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            low = name.lower()
            if low == "case.json":
                case_path = full
            elif low == "task.md":
                task_path = full
            elif os.path.splitext(low)[1] in MATERIAL_EXTS:
                materials.append(full)
    if not case_path:
        warnings.append("未找到 case.json")
    if not task_path:
        warnings.append("未找到 task.md")
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    case = load_json(case_path) if case_path else {}
    task_text = ""
    if task_path:
        task_text, _ = read_text(task_path)
    case_id = str(case.get("case_id") or case.get("id")
                  or case.get("challenge_id") or "unknown")
    contract = case.get("output_contract")
    if not isinstance(contract, dict):
        contract = {}
    return {
        "case_id": case_id,
        "output_contract": contract,
        "task": task_text[:2000],
        "case_keys": sorted(case.keys()) if isinstance(case, dict) else [],
    }


def make_skeleton(summary, started_at):
    """先落一版合法 partial 结果：回填 output_contract 全部键并增补标准字段。"""
    res = dict(summary.get("output_contract") or {})
    res.update({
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
                        "detail": "先落盘 partial 骨架"}],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", [])},
    })
    return res


# ---------------------------------------------------------------------------
# 材料抽取：PDF 文本、数据表、峰位
# ---------------------------------------------------------------------------

def extract_pdf_text(path, work):
    """优先调用 pdftotext；失败返回空字典并记录原因。返回 (page_dict, note)。"""
    os.makedirs(work, exist_ok=True)
    index = {}
    note = ""
    txt_path = os.path.join(work, os.path.basename(path) + ".txt")
    try:
        r = subprocess.run(["pdftotext", "-layout", path, txt_path],
                           capture_output=True, timeout=120)
        if r.returncode == 0 and os.path.exists(txt_path):
            text, _ = read_text(txt_path, limit=FOUR_MB)
            pages = re.split(r"\f", text)
            if len(pages) == 1:
                index = {1: text}
            else:
                for i, p in enumerate(pages, 1):
                    if p.strip():
                        index[i] = p
            note = "pdftotext"
        else:
            note = "pdftotext 退出码 %s" % r.returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        note = "pdftotext 失败: %s" % e
    return index, note


def _detect_delim(lines):
    for ln in lines[:5]:
        ln = ln.split("#")[0]
        for d in (",", ";", "\t"):
            if d in ln:
                return d
    return None


def _split_line(ln, delim):
    if delim:
        return [c.strip() for c in ln.split(delim)]
    return ln.split()


def _num(v):
    """把值转 float；失败返回 None。"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (ValueError, TypeError):
        return None


def _first_number(*vals):
    for v in vals:
        n = _num(v)
        if n is not None:
            return n
    return None


def _json_to_xy(obj):
    """从 JSON 对象抽取 x/y 两列。返回 (xs, ys, note)。"""
    if isinstance(obj, dict):
        if isinstance(obj.get("data"), list):
            return _json_to_xy(obj["data"])
        x = obj.get("x")
        y = obj.get("y")
        if isinstance(x, list) and isinstance(y, list):
            xs = [_num(v) for v in x]
            ys = [_num(v) for v in y]
            if len(xs) == len(ys) and all(v is not None for v in xs + ys):
                return xs, ys, "json:x/y"
    if isinstance(obj, list):
        xs, ys = [], []
        for it in obj:
            if isinstance(it, (list, tuple)) and len(it) >= 2:
                x, y = _num(it[0]), _num(it[1])
                if x is not None and y is not None:
                    xs.append(x)
                    ys.append(y)
            elif isinstance(it, dict):
                x = _first_number(it.get("x"), it.get("2θ"), it.get("2theta"),
                                  it.get("two_theta"), it.get("angle"))
                y = _first_number(it.get("y"), it.get("I"), it.get("intensity"),
                                  it.get("counts"), it.get("int"))
                if x is not None and y is not None:
                    xs.append(x)
                    ys.append(y)
        if xs:
            return xs, ys, "json:list"
    return [], [], "json:unknown"


def _col_index(header, keywords):
    for i, c in enumerate(header):
        cc = (c or "").lower().replace(" ", "").replace("-", "").replace("_", "")
        for k in keywords:
            if cc == k or k in cc:
                return i
    return None


def _first_numeric(cells):
    for c in cells:
        n = _num(c)
        if n is not None:
            return n
    return None


def to_xrd_data(path):
    """把数据文件解析为 {name, x(2θ), y(强度), note, path}。支持 JSON 与分隔文本。"""
    name = os.path.basename(path)
    text, tnote = read_text(path)
    empty = {"name": name, "x": [], "y": [], "note": tnote, "path": path}
    if not text:
        return empty

    if os.path.splitext(name)[1].lower() == ".json" or text.lstrip().startswith(("{", "[")):
        try:
            obj = json.loads(text)
            xs, ys, note = _json_to_xy(obj)
            if xs:
                return {"name": name, "x": xs, "y": ys, "note": note, "path": path}
        except ValueError:
            pass

    lines = [ln for ln in text.splitlines() if ln.strip()]
    delim = _detect_delim(lines)
    header, header_idx = None, -1
    for i, ln in enumerate(lines[:8]):
        cells = _split_line(ln.split("#")[0], delim)
        joined = " ".join(cells).lower()
        if any(k in joined for k in ("2theta", "two_theta", "2-theta", "2θ",
                                     "angle", "theta", "intensity", "counts")):
            header, header_idx = cells, i
            break

    xi = yi = None
    if header is not None:
        xi = _col_index(header, ("2theta", "two_theta", "2-theta", "2θ", "angle", "theta", "x"))
        yi = _col_index(header, ("intensity", "counts", "int", "i", "y"))

    xs, ys = [], []
    start = header_idx + 1 if header_idx >= 0 else 0
    for ln in lines[start:]:
        ln = ln.split("#")[0]
        if not ln.strip():
            continue
        cells = _split_line(ln, delim)
        if not cells:
            continue
        nums = [_num(c) for c in cells]
        x = nums[xi] if xi is not None and xi < len(nums) else None
        y = nums[yi] if yi is not None and yi < len(nums) else None
        if x is None:
            x = _first_numeric(cells)
        if y is None:
            # 取第一个不等于 x 的数值列作为 y
            for n in nums:
                if n is not None and n != x:
                    y = n
                    break
        if x is not None and y is not None:
            xs.append(x)
            ys.append(y)
    return {"name": name, "x": xs, "y": ys,
            "note": "table:" + (delim or "space"), "path": path}


def detect_peaks(x, y, prominence_frac=0.05, min_dist=3, max_peaks=40):
    """简单局部极大值检测，返回峰点下标列表（按 x 升序）。"""
    if len(x) < 3 or len(y) < 3:
        return []
    ymax = max(y)
    if ymax <= 0:
        return []
    thr = prominence_frac * ymax
    idxs = []
    n = len(y)
    for i in range(1, n - 1):
        if y[i] > thr and y[i] >= y[i - 1] and y[i] > y[i + 1]:
            idxs.append(i)
    keep = []
    for i in idxs:
        if keep and i - keep[-1] < min_dist:
            if y[i] > y[keep[-1]]:
                keep[-1] = i
        else:
            keep.append(i)
        if len(keep) >= max_peaks:
            break
    return keep


def extract_peak_annotations(text):
    """从文本抽取 (hkl) 候选及最近邻 2θ 数值，供自查清单参考。"""
    out = []
    for m in re.finditer(r"\(([0-9]{3})\)", text):
        before = text[:m.start()]
        nums = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*(?:°|deg|degree)?", before)
        x = float(nums[-1]) if nums else None
        out.append({"hkl": "(" + m.group(1) + ")", "x": x})
    return out


# ---------------------------------------------------------------------------
# 几何计算（SVG 与 PNG/PDF 同源）
# ---------------------------------------------------------------------------

def _geometry(spec):
    canvas = spec.get("canvas") or {}
    W = int(canvas.get("width", 1200))
    H = int(canvas.get("height", 760))
    ml, mr, mt, mb = 80.0, 30.0, 70.0, 70.0
    patterns = spec.get("patterns") or []
    all_x, all_y = [], []
    for p in patterns:
        off = _num(p.get("offset")) or 0.0
        for pt in p.get("data") or []:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                x, y = _num(pt[0]), _num(pt[1])
                if x is not None and y is not None:
                    all_x.append(x)
                    all_y.append(y + off)
    xa = spec.get("x_axis") or {}
    x_min = _num(xa.get("min"))
    x_max = _num(xa.get("max"))
    if x_min is None or x_max is None or x_max <= x_min:
        x_min = min(all_x) if all_x else 0.0
        x_max = max(all_x) if all_x else 100.0
    y_max = max(all_y) if all_y else 1.0
    y_top = y_max * 1.08 if y_max > 0 else 1.0
    y_min = 0.0
    pw = W - ml - mr
    ph = H - mt - mb

    def px(v):
        return ml + (v - x_min) / (x_max - x_min) * pw

    def py(v):
        return H - mb - (v - y_min) / (y_top - y_min) * ph

    return {"W": W, "H": H, "ml": ml, "mr": mr, "mt": mt, "mb": mb,
            "x_min": x_min, "x_max": x_max, "y_min": y_min, "y_top": y_top,
            "px": px, "py": py}


def _nice_ticks(lo, hi, n=6):
    if hi <= lo:
        return [lo]
    span = hi - lo
    step0 = span / max(n, 1)
    mag = 10 ** math.floor(math.log10(step0))
    step = mag
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        if mult * mag >= step0:
            step = mult * mag
            break
    ticks = []
    v = math.ceil(lo / step) * step
    while v <= hi + 1e-9:
        ticks.append(round(v, 6))
        v += step
    return ticks


def _fmt(v):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%g" % v)


def _hex_color(hexs, default=(0, 0, 0)):
    if not isinstance(hexs, str):
        return default
    h = hexs.lstrip("#")
    if len(h) == 6:
        try:
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return default
    return default


def _escape(txt):
    return (str(txt).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


# ---------------------------------------------------------------------------
# SVG 渲染（可编辑、分层、带溯源属性）
# ---------------------------------------------------------------------------

def render_svg(spec, out_path):
    g = _geometry(spec)
    W, H = g["W"], g["H"]
    px, py = g["px"], g["py"]
    ml, mr, mt, mb = g["ml"], g["mr"], g["mt"], g["mb"]
    canvas = spec.get("canvas") or {}
    bg = canvas.get("background", "#ffffff")
    title = spec.get("title", "")
    xa = spec.get("x_axis") or {}
    ya = spec.get("y_axis") or {}
    x_label = xa.get("label", "2θ (°)")
    y_label = ya.get("label", "Intensity (a.u.)")

    p = []
    p.append('<?xml version="1.0" encoding="UTF-8"?>')
    p.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" font-family="DejaVu Sans, Arial, sans-serif">'
             % (W, H, W, H))
    p.append('  <!-- 图层1：背景 -->')
    p.append('  <rect x="0" y="0" width="%d" height="%d" fill="%s"/>' % (W, H, bg))
    if title:
        p.append('  <!-- 图层2：标题 -->')
        p.append('  <text x="%s" y="%s" font-size="22" font-weight="bold" '
                 'text-anchor="middle" fill="#111111">%s</text>'
                 % (_fmt(W / 2), _fmt(mt * 0.5), _escape(title)))

    p.append('  <!-- 图层3：网格与坐标轴 -->')
    p.append('  <g stroke="#e5e5e5" stroke-width="1">')
    for t in _nice_ticks(g["x_min"], g["x_max"], 8):
        p.append('    <line x1="%s" y1="%s" x2="%s" y2="%s"/>'
                 % (_fmt(px(t)), _fmt(mt), _fmt(px(t)), _fmt(H - mb)))
    for t in _nice_ticks(g["y_min"], g["y_top"], 6):
        p.append('    <line x1="%s" y1="%s" x2="%s" y2="%s"/>'
                 % (_fmt(ml), _fmt(py(t)), _fmt(W - mr), _fmt(py(t))))
    p.append('  </g>')
    p.append('  <g stroke="#333333" stroke-width="1.2" fill="none">')
    p.append('    <line x1="%s" y1="%s" x2="%s" y2="%s"/>'
             % (_fmt(ml), _fmt(py(0)), _fmt(W - mr), _fmt(py(0))))
    p.append('    <line x1="%s" y1="%s" x2="%s" y2="%s"/>'
             % (_fmt(ml), _fmt(mt), _fmt(ml), _fmt(H - mb)))
    p.append('  </g>')

    p.append('  <!-- 图层4：刻度与轴标签 -->')
    p.append('  <g font-size="13" fill="#222222">')
    for t in _nice_ticks(g["x_min"], g["x_max"], 8):
        p.append('    <text x="%s" y="%s" text-anchor="middle">%s</text>'
                 % (_fmt(px(t)), _fmt(H - mb + 22), _escape(_fmt(t))))
    for t in _nice_ticks(g["y_min"], g["y_top"], 6):
        p.append('    <text x="%s" y="%s" text-anchor="end">%s</text>'
                 % (_fmt(ml - 8), _fmt(py(t) + 4), _escape(_fmt(t))))
    p.append('    <text x="%s" y="%s" font-size="16" text-anchor="middle">%s</text>'
             % (_fmt((ml + W - mr) / 2), _fmt(H - 18), _escape(x_label)))
    p.append('    <text x="%s" y="%s" font-size="16" text-anchor="middle" '
             'transform="rotate(-90 %s %s)">%s</text>'
             % (_fmt(20), _fmt((mt + H - mb) / 2), _fmt(20),
                _fmt((mt + H - mb) / 2), _escape(y_label)))
    p.append('  </g>')

    p.append('  <!-- 图层5：数据曲线 -->')
    for pat in spec.get("patterns") or []:
        data = pat.get("data") or []
        off = _num(pat.get("offset")) or 0.0
        color = pat.get("color", "#1f77b4")
        pts = []
        for pt in data:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                x, y = _num(pt[0]), _num(pt[1])
                if x is not None and y is not None:
                    pts.append("%s,%s" % (_fmt(px(x)), _fmt(py(y + off))))
        attrs = []
        if pat.get("evidence_id"):
            attrs.append('data-evidence-id="%s"' % _escape(pat["evidence_id"]))
        if pat.get("source_ref"):
            attrs.append('data-source-ref="%s"' % _escape(pat["source_ref"]))
        p.append('    <polyline points="%s" fill="none" stroke="%s" '
                 'stroke-width="%s" %s/>'
                 % (" ".join(pts), color,
                    _fmt(pat.get("linewidth", 1.6)), " ".join(attrs)))

    p.append('  <!-- 图层6：峰标 -->')
    for pk in spec.get("peaks") or []:
        x = _num(pk.get("x"))
        y = _num(pk.get("y"))
        # 未显式给 y 时从匹配曲线数据反查
        if y is None and x is not None:
            y = _peak_y_from_patterns(spec, pk.get("pattern"), x)
        if x is None or y is None:
            continue
        color = pk.get("color", "#c0392b")
        attrs = []
        if pk.get("evidence_id"):
            attrs.append('data-evidence-id="%s"' % _escape(pk["evidence_id"]))
        if pk.get("source_ref"):
            attrs.append('data-source-ref="%s"' % _escape(pk["source_ref"]))
        p.append('    <circle cx="%s" cy="%s" r="3.5" fill="%s" %s/>'
                 % (_fmt(px(x)), _fmt(py(y)), color, " ".join(attrs)))
        label = pk.get("label") or pk.get("hkl") or ""
        if label:
            p.append('    <text x="%s" y="%s" font-size="13" fill="%s" '
                     'text-anchor="middle">%s</text>'
                     % (_fmt(px(x)), _fmt(py(y) - 10), color, _escape(label)))

    p.append('  <!-- 图层7：图例 -->')
    legend = spec.get("legend") or {}
    items = legend.get("items") or []
    if not items:
        for pat in spec.get("patterns") or []:
            if pat.get("label"):
                items.append({"label": pat["label"], "color": pat.get("color", "#1f77b4")})
    if items and legend.get("show", True):
        lx = W - mr - 180
        ly = mt + 10
        p.append('    <g font-size="14" fill="#111111">')
        for i, it in enumerate(items):
            yy = ly + i * 24
            p.append('      <line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" '
                     'stroke-width="2"/>'
                     % (_fmt(lx), _fmt(yy), _fmt(lx + 30), _fmt(yy),
                        it.get("color", "#1f77b4")))
            p.append('      <text x="%s" y="%s">%s</text>'
                     % (_fmt(lx + 38), _fmt(yy + 4), _escape(it.get("label", ""))))
        p.append('    </g>')

    p.append('</svg>')
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(p) + "\n")
    return out_path


def _peak_y_from_patterns(spec, pattern_id, x):
    for pat in spec.get("patterns") or []:
        if pattern_id and pat.get("id") != pattern_id:
            continue
        data = pat.get("data") or []
        off = _num(pat.get("offset")) or 0.0
        best, best_d = None, None
        for pt in data:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                px0, py0 = _num(pt[0]), _num(pt[1])
                if px0 is None or py0 is None:
                    continue
                d = abs(px0 - x)
                if best_d is None or d < best_d:
                    best_d, best = d, py0 + off
        if best is not None:
            return best
    return None


def svg_inventory(svg_path):
    try:
        import xml.etree.ElementTree as ET
        tree = ET.parse(svg_path)
        root = tree.getroot()
        counts = {}
        ev = 0
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            counts[tag] = counts.get(tag, 0) + 1
            if el.get("data-evidence-id"):
                ev += 1
        return {"elements": counts, "evidence_attrs": ev}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# 纯 Python 栅格化 PNG 与最小矢量 PDF（外部渲染器缺失时的兜底）
# ---------------------------------------------------------------------------

_FONT5 = {
    "0": (0x1F, 0x11, 0x11, 0x11, 0x1F),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x0E),
    "2": (0x1F, 0x01, 0x1F, 0x10, 0x1F),
    "3": (0x1F, 0x01, 0x0F, 0x01, 0x1F),
    "4": (0x11, 0x11, 0x1F, 0x01, 0x01),
    "5": (0x1F, 0x10, 0x1F, 0x01, 0x1F),
    "6": (0x1F, 0x10, 0x1F, 0x11, 0x1F),
    "7": (0x1F, 0x01, 0x01, 0x01, 0x01),
    "8": (0x1F, 0x11, 0x1F, 0x11, 0x1F),
    "9": (0x1F, 0x11, 0x1F, 0x01, 0x1F),
    "-": (0x00, 0x00, 0x1F, 0x00, 0x00),
    ".": (0x00, 0x00, 0x00, 0x00, 0x08),
}


def _draw_text(img, W, H, text, x, y, color):
    cx = x
    for ch in str(text):
        glyph = _FONT5.get(ch)
        if glyph is None:
            cx += 4
            continue
        for r, bits in enumerate(glyph):
            for c in range(5):
                if bits & (1 << (4 - c)):
                    _setpix(img, W, H, cx + c, y + r, color)
        cx += 6


def _setpix(img, W, H, x, y, color):
    xi, yi = int(round(x)), int(round(y))
    if 0 <= xi < W and 0 <= yi < H:
        i = (yi * W + xi) * 3
        img[i] = color[0]
        img[i + 1] = color[1]
        img[i + 2] = color[2]


def _draw_line(img, W, H, x0, y0, x1, y1, color):
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        _setpix(img, W, H, x0, y0, color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def rasterize_png(spec, out_path, width, height):
    g = _geometry(spec)
    W, H = int(width), int(height)
    px, py = g["px"], g["py"]
    ml, mr, mt, mb = g["ml"], g["mr"], g["mt"], g["mb"]
    img = bytearray([255]) * (W * H * 3)
    white = (255, 255, 255)
    gray = (225, 225, 225)
    black = (20, 20, 20)

    for t in _nice_ticks(g["x_min"], g["x_max"], 8):
        _draw_line(img, W, H, px(t), mt, px(t), H - mb, gray)
    for t in _nice_ticks(g["y_min"], g["y_top"], 6):
        _draw_line(img, W, H, ml, py(t), W - mr, py(t), gray)

    _draw_line(img, W, H, ml, py(0), W - mr, py(0), black)
    _draw_line(img, W, H, ml, mt, ml, H - mb, black)
    for t in _nice_ticks(g["x_min"], g["x_max"], 8):
        _draw_text(img, W, H, _fmt(t), px(t) - 8, H - mb + 8, black)

    for pat in spec.get("patterns") or []:
        color = _hex_color(pat.get("color"), (31, 119, 180))
        off = _num(pat.get("offset")) or 0.0
        pts = []
        for pt in pat.get("data") or []:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                x, y = _num(pt[0]), _num(pt[1])
                if x is not None and y is not None:
                    pts.append((px(x), py(y + off)))
        for a, b in zip(pts, pts[1:]):
            _draw_line(img, W, H, a[0], a[1], b[0], b[1], color)

    for pk in spec.get("peaks") or []:
        x = _num(pk.get("x"))
        y = _num(pk.get("y"))
        if y is None and x is not None:
            y = _peak_y_from_patterns(spec, pk.get("pattern"), x)
        if x is None or y is None:
            continue
        color = _hex_color(pk.get("color"), (192, 57, 43))
        cx, cy = int(round(px(x))), int(round(py(y)))
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                if dx * dx + dy * dy <= 9:
                    _setpix(img, W, H, cx + dx, cy + dy, color)

    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    _write_png(out_path, img, W, H)
    return out_path


def _write_png(path, img, W, H):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        c += struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
        return c

    raw = bytearray()
    for y in range(H):
        raw.append(0)  # filter type 0
        raw.extend(img[y * W * 3:(y + 1) * W * 3])
    header = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    data = b"".join([
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", header),
        chunk(b"IDAT", zlib.compress(bytes(raw), 6)),
        chunk(b"IEND", b""),
    ])
    with open(path, "wb") as f:
        f.write(data)


def write_pdf(spec, out_path):
    """最小有效单页矢量 PDF（兜底）：几何用矢量路径，ASCII 文本用 Helvetica。"""
    g = _geometry(spec)
    W, H = g["W"], g["H"]
    px, py = g["px"], g["py"]
    ml, mr, mt, mb = g["ml"], g["mr"], g["mt"], g["mb"]

    def ypdf(v):
        return H - py(v)

    cmds = []
    cmds.append("0.5 w")
    cmds.append("0.90 0.90 0.90 RG")
    for t in _nice_ticks(g["x_min"], g["x_max"], 8):
        cmds.append("%.2f %.2f m %.2f %.2f l S" % (px(t), ypdf(g["y_min"]), px(t), ypdf(g["y_top"])))
    for t in _nice_ticks(g["y_min"], g["y_top"], 6):
        cmds.append("%.2f %.2f m %.2f %.2f l S" % (ml, ypdf(t), W - mr, ypdf(t)))

    cmds.append("0.08 0.08 0.08 RG 1 w")
    cmds.append("%.2f %.2f m %.2f %.2f l S" % (ml, ypdf(0), W - mr, ypdf(0)))
    cmds.append("%.2f %.2f m %.2f %.2f l S" % (ml, ypdf(g["y_min"]), ml, ypdf(g["y_top"])))

    for pat in spec.get("patterns") or []:
        r, gr, b = _hex_color(pat.get("color"), (31, 119, 180))
        cmds.append("%.3f %.3f %.3f RG %.2f w" % (r / 255, gr / 255, b / 255, 1.6))
        off = _num(pat.get("offset")) or 0.0
        pts = []
        for pt in pat.get("data") or []:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                x, y = _num(pt[0]), _num(pt[1])
                if x is not None and y is not None:
                    pts.append((px(x), ypdf(y + off)))
        if pts:
            path = "%.2f %.2f m " % pts[0]
            path += " ".join("%.2f %.2f l" % (a, b) for a, b in pts[1:])
            path += " S"
            cmds.append(path)

    for pk in spec.get("peaks") or []:
        x = _num(pk.get("x"))
        y = _num(pk.get("y"))
        if y is None and x is not None:
            y = _peak_y_from_patterns(spec, pk.get("pattern"), x)
        if x is None or y is None:
            continue
        r, gr, b = _hex_color(pk.get("color"), (192, 57, 43))
        cmds.append("%.3f %.3f %.3f RG" % (r / 255, gr / 255, b / 255))
        cx, cy = px(x), ypdf(y)
        cmds.append("%.2f %.2f 2 0 360 arc f" % (cx, cy))

    # 轴标签（仅 ASCII 可嵌入 Helvetica）
    def _ascii(txt, fallback=""):
        s = str(txt)
        return s if all(32 <= ord(c) < 128 for c in s) else fallback

    x_label = _ascii(spec.get("x_axis", {}).get("label", "2 theta (deg)"),
                     "2 theta (deg)")
    y_label = _ascii(spec.get("y_axis", {}).get("label", "Intensity (a.u.)"),
                     "Intensity (a.u.)")
    cmds.append("BT /F1 12 Tf %.2f %.2f Td (%s) Tj ET"
                % ((ml + W - mr) / 2 - len(x_label) * 3, 20, x_label))
    cmds.append("BT /F1 12 Tf %.2f %.2f Td (%s) Tj ET"
                % (12, (mt + H - mb) / 2, y_label))
    stream = "\n".join(cmds)

    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
        "/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 "
        "/BaseFont /Helvetica >> >> >> /Contents 4 0 R >>" % (W, H),
        "<< /Length %d >>\nstream\n%s\nendstream" % (len(stream.encode("latin-1")), stream),
    ]
    out = ["%PDF-1.4"]
    offsets = [0]
    for i, body in enumerate(objs, 1):
        offsets.append(len("\n".join(out).encode("latin-1")))
        out.append("%d 0 obj" % i)
        out.append(body)
        out.append("endobj")
    xref_pos = len("\n".join(out).encode("latin-1"))
    out.append("xref")
    out.append("0 %d" % (len(objs) + 1))
    out.append("0000000000 65535 f ")
    for off in offsets[1:]:
        out.append("%010d 00000 n " % off)
    out.append("trailer")
    out.append("<< /Size %d /Root 1 0 R >>" % (len(objs) + 1))
    out.append("startxref")
    out.append(str(xref_pos))
    out.append("%%EOF")
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="latin-1", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    return out_path


# ---------------------------------------------------------------------------
# 导出（外部渲染器优先，纯 Python 兜底）
# ---------------------------------------------------------------------------

def _try_external(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def export_svg(svg, out_dir, work, spec=None):
    os.makedirs(out_dir, exist_ok=True)
    if spec is None:
        spec = load_json(os.path.join(work, "figure_spec.json"))
    g = _geometry(spec)
    W, H = g["W"], g["H"]
    records = []
    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")

    # ---- PNG ----
    png_rec = {"path": "figure.png", "format": "png", "width_px": W,
               "height_px": H, "dpi": 96, "color_space": "RGB"}
    png_ok = False
    for cmd in (["rsvg-convert", "-w", str(W), "-h", str(H), svg, "-o", png_path],
                ["inkscape", svg, "--export-filename", png_path,
                 "--export-width", str(W), "--export-height", str(H)],
                ["convert", svg, "-resize", "%dx%d" % (W, H), png_path],
                ["magick", svg, "-resize", "%dx%d" % (W, H), png_path]):
        if _try_external(cmd):
            png_rec.update({"font_check": "rasterized", "tool": cmd[0], "note": ""})
            png_ok = True
            break
    if not png_ok:
        try:
            rasterize_png(spec, png_path, W, H)
            png_rec.update({"font_check": "rasterized", "tool": "python-stdlib",
                            "note": "纯 Python 栅格化，文字以 SVG 为准"})
            png_ok = True
        except Exception as e:  # noqa: BLE001
            png_rec.update({"tool": "failed", "status": "failed", "reason": str(e)})
    records.append(png_rec)

    # ---- PDF ----
    pdf_rec = {"path": "figure.pdf", "format": "pdf"}
    pdf_ok = False
    for cmd in (["rsvg-convert", "-f", "pdf", svg, "-o", pdf_path],
                ["inkscape", svg, "--export-filename", pdf_path],
                ["cairosvg", svg, "-o", pdf_path]):
        if _try_external(cmd):
            pdf_rec.update({"tool": cmd[0], "note": ""})
            pdf_ok = True
            break
    if not pdf_ok:
        try:
            write_pdf(spec, pdf_path)
            pdf_rec.update({"tool": "python-stdlib",
                            "note": "最小矢量 PDF，中文文本以 SVG 为准"})
            pdf_ok = True
        except Exception as e:  # noqa: BLE001
            pdf_rec.update({"tool": "failed", "status": "failed", "reason": str(e)})
    records.append(pdf_rec)
    return records


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not res:
        issues.append("result.json 缺失或不可解析")
        return issues, warnings
    for key in ("case_id", "status"):
        if not res.get(key):
            issues.append("缺少字段 %s" % key)
    if res.get("status") not in ("complete", "partial", "failed"):
        issues.append("status 非法: %r" % res.get("status"))
    for ev in res.get("evidence_map") or []:
        if not ev.get("id"):
            issues.append("evidence_map 项缺 id")
        if not ev.get("locator"):
            issues.append("evidence_map[%s] 缺 locator" % ev.get("id", "?"))
        if not ev.get("quote"):
            issues.append("evidence_map[%s] 缺 quote" % ev.get("id", "?"))
    for f in (res.get("editable_source_files") or []) + (res.get("export_files") or []):
        p = f.get("path") or ""
        if not os.path.exists(os.path.join(output_dir, p)):
            warnings.append("产物不存在: %s" % p)
    for f in res.get("export_files") or []:
        if f.get("status") == "failed" and res.get("status") == "complete":
            warnings.append("export_files 有失败但 status=complete，需降级为 partial")
    if not res.get("primary_outputs") and not res.get("editable_source_files"):
        warnings.append("无主产物")
    return issues, warnings


def _spec_provenance(spec):
    prov = []
    for p in spec.get("patterns") or []:
        if p.get("evidence_id"):
            prov.append({"element": p.get("id", "?"), "kind": "pattern",
                         "evidence_id": p["evidence_id"],
                         "source_ref": p.get("source_ref", ""),
                         "mapping": "line label=%s" % p.get("label", ""),
                         "version": "v1", "confirmed": True})
    for pk in spec.get("peaks") or []:
        if pk.get("evidence_id"):
            prov.append({"element": pk.get("id", "?"), "kind": "peak",
                         "evidence_id": pk["evidence_id"],
                         "source_ref": pk.get("source_ref", ""),
                         "mapping": "peak 2θ=%s hkl=%s"
                         % (pk.get("x"), pk.get("hkl", "")),
                         "version": "v1", "confirmed": True})
    return prov


def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path)
    if not res:
        res = {"case_id": "unknown", "status": "partial"}
    if evidence_path and os.path.exists(evidence_path):
        ev = load_json(evidence_path)
        if ev.get("evidence_map"):
            res["evidence_map"] = ev["evidence_map"]
        if ev.get("sources"):
            res["sources"] = ev["sources"]
    if spec_path and os.path.exists(spec_path):
        spec = load_json(spec_path)
        prov = _spec_provenance(spec)
        if prov:
            res["provenance"] = prov
        if spec.get("primary_outputs"):
            res["primary_outputs"] = spec["primary_outputs"]
    save_json(result_path, res)
    return res
