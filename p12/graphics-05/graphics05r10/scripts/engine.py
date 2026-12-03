#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""engine.py — 审计优先引擎 + 重绘 + 导出 + 校验 + 合并。

与常见「figure_spec → SVG」线性渲染不同，本层以「审计 → 修复」为主线：
- XRD_RULES 是声明式规则表（科学内容 + 版式 + 溯源）；
- run_audit 只做机械可判定的部分（数据列、2θ 范围、峰位、单调性、表头单位），
  并把结果写进 workbook.json 的 audit 视图，留给 Agent 补逐字证据；
- render_svg 从 workbook 的 plan 视图重绘 SVG，图元带 data-evidence-id；
- export_svg 探测外部转换器，缺工具时如实记 failed，不伪造 PNG/PDF；
- validate_result 按「契约键 + 证据完整性 + 产物可打开性」三道闸门校验；
- finalize 把 workbook 合并进 result.json 并诚实判定 status。
"""

import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import contract as C

# ---------------------------------------------------------------------------
# 声明式 XRD 规则表：rule_id 供 workbook 与 references/xrd-checklist.md 互指
# ---------------------------------------------------------------------------
XRD_RULES = [
    {"id": "xrd-xaxis-2theta", "dim": "科学内容", "severity": "critical",
     "rule": "横轴必须是 2θ（度）",
     "check": "横轴标签/数据列是否以 2θ（degree）表示，而非 θ（常见单位错误）"},
    {"id": "xrd-yaxis-intensity", "dim": "科学内容", "severity": "major",
     "rule": "纵轴为衍射强度",
     "check": "纵轴标签为 Intensity (a.u.) 或 counts，且未漏标单位"},
    {"id": "xrd-axis-range", "dim": "科学内容", "severity": "major",
     "rule": "坐标轴范围覆盖有效衍射区间",
     "check": "2θ 范围是否覆盖主要衍射峰，横轴标题未被裁剪出界"},
    {"id": "xrd-peak-hkl", "dim": "科学内容", "severity": "critical",
     "rule": "峰位与 (hkl) 标注一致",
     "check": "每个 (hkl) 标注的 2θ 峰位与布拉格位置/参考卡一致，无张冠李戴"},
    {"id": "xrd-phase-match", "dim": "科学内容", "severity": "critical",
     "rule": "物相峰位与参考卡一致",
     "check": "标注物相的衍射峰位与 PDF/ICSD 参考卡一致；偏移应解释而非隐藏"},
    {"id": "xrd-no-fabrication", "dim": "科学内容", "severity": "critical",
     "rule": "不出现材料中不存在的峰/物相/数值",
     "check": "图中每个峰、物相、浓度、时间点、单位都能溯源到材料，无编造"},
    {"id": "xrd-legend-series", "dim": "版式", "severity": "major",
     "rule": "图例与数据序列一一对应",
     "check": "图例项、颜色、线型与每个系列逐项一致，无缺项或多画"},
    {"id": "xrd-stack-order", "dim": "版式", "severity": "major",
     "rule": "叠图顺序自下而上与图例一致",
     "check": "多条谱叠放时，自下而上的顺序与图例/文字标注顺序一致"},
    {"id": "xrd-labels-legible", "dim": "版式", "severity": "major",
     "rule": "峰标注与刻度可读",
     "check": "峰标签不互相重叠、不压线，刻度值字体可读"},
    {"id": "xrd-subfigure", "dim": "版式", "severity": "minor",
     "rule": "子图编号齐全",
     "check": "多子图时 (a)(b)(c) 编号齐全、顺序正确"},
    {"id": "xrd-font-embed", "dim": "导出", "severity": "major",
     "rule": "导出件字体合规",
     "check": "PDF 字体可嵌入，或 PNG 栅格化；缺字体时如实标注"},
    {"id": "xrd-evidence", "dim": "溯源", "severity": "critical",
     "rule": "每个关键结论可溯源",
     "check": "evidence_map 每条含 locator 与逐字 quote，图元带 data-evidence-id"},
]

PALETTE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
           "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]

NUMERIC_EXT = {".csv", ".txt", ".dat", ".xy", ".asc", ".raw"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".svg", ".tif", ".tiff", ".bmp", ".webp"}


# ---------------------------------------------------------------------------
# 数据读取与机械审计
# ---------------------------------------------------------------------------
def load_xy_data(path):
    """把两列表格读成 [[x, y], ...]；只做机械解析，不猜测单位。"""
    text, err = C.load_text(path, max_bytes=5 * 1024 * 1024)
    info = {"path": path, "header": None, "points": [], "n_rows": 0,
            "error": err, "x_range": None, "peaks": []}
    if err or text is None:
        info["error"] = err or "empty"
        return info
    header = None
    data_rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#!%;":
            continue
        parts = re.split(r"[,;\t ]+", line)
        nums = []
        for part in parts:
            part = part.strip()
            if not part:
                continue
            try:
                nums.append(float(part))
            except ValueError:
                nums.append(None)
        valid = [n for n in nums if n is not None]
        if len(valid) >= 2:
            data_rows.append(valid[:2])
        elif re.search(r"[A-Za-zα-ωΑ-Ωθ°]", line) and header is None:
            header = line
    info["header"] = header
    info["points"] = [[float(r[0]), float(r[1])] for r in data_rows]
    info["n_rows"] = len(data_rows)
    if not info["points"]:
        info["error"] = "no two numeric columns"
    return info


def find_peaks(points, min_prominence=0.03):
    """窗口=1 的局部极大值检测；用于标注峰位，不用于定量。"""
    peaks = []
    if len(points) < 3:
        return peaks
    ys = [p[1] for p in points]
    span = max(ys) - min(ys)
    if span <= 0:
        return peaks
    for i in range(1, len(points) - 1):
        if points[i][1] > points[i - 1][1] and points[i][1] > points[i + 1][1]:
            peaks.append({"x": points[i][0], "y": points[i][1], "index": i})
    return peaks


def _series_name(path, idx):
    stem = os.path.splitext(os.path.basename(path))[0]
    return stem or ("series_%d" % (idx + 1))


def run_audit(case, task_path, case_path, materials, workbook, input_dir):
    """机械审计：读材料 → 填 data_summary/audit 的可自动判定部分。"""
    workbook["audit"]["checks"] = [
        {"rule_id": r["id"], "rule": r["rule"], "check": r["check"],
         "dim": r["dim"], "severity": r["severity"], "status": "pending",
         "evidence_id": None, "source_ref": None, "locator": None,
         "quote": None, "basis": None, "action": None, "auto": {}, "notes": ""}
        for r in XRD_RULES
    ]
    data = workbook["data_summary"]
    data["numeric_series"] = []
    data["images"] = []
    data["pdfs"] = []
    for m in materials:
        ext = os.path.splitext(m.lower())[1]
        if ext in NUMERIC_EXT:
            series = load_xy_data(m)
            series["name"] = _series_name(m, len(data["numeric_series"]))
            if series["points"]:
                xs = [p[0] for p in series["points"]]
                series["x_range"] = [min(xs), max(xs)]
                series["peaks"] = find_peaks(series["points"])
                series["n_peaks"] = len(series["peaks"])
            data["numeric_series"].append(series)
        elif ext in IMAGE_EXT:
            data["images"].append({"path": m, "needs": "visual/OCR 复核"})
        elif ext == ".pdf":
            text, note = extract_pdf_text(m, os.path.dirname(workbook.get("_work_path", "/app/work")))
            data["pdfs"].append({"path": m, "text_ok": text is not None,
                                 "note": note, "text_chars": len(text or "")})
    _apply_auto_checks(workbook)
    return workbook


def _get_check(workbook, rule_id):
    for ch in workbook["audit"]["checks"]:
        if ch["rule_id"] == rule_id:
            return ch
    return None


def _apply_auto_checks(workbook):
    """仅填机械可判定的证据；不确定的保持 pending，不假装通过。"""
    data = workbook["data_summary"]
    series_list = data["numeric_series"]
    if not series_list:
        for rule_id in ("xrd-xaxis-2theta", "xrd-yaxis-intensity", "xrd-axis-range"):
            ch = _get_check(workbook, rule_id)
            if ch:
                ch["status"] = "pending"
                ch["notes"] = "未发现可解析的数据列，需人工核对图稿"
        return
    s0 = series_list[0]
    header = (s0.get("header") or "").lower()
    xch = _get_check(workbook, "xrd-xaxis-2theta")
    if xch:
        loc = {"file": s0.get("path"), "anchor": "header line"}
        if re.search(r"2\s*theta|2θ", s0.get("header") or ""):
            xch["status"] = "confirmed"
            xch["basis"] = "data_header"
            xch["auto"] = {"header": s0.get("header")}
            xch["locator"] = loc
            xch["quote"] = s0.get("header")
            xch["notes"] = "表头明示 2θ"
        elif re.search(r"\btheta\b|θ", header):
            xch["status"] = "fail"
            xch["basis"] = "data_header"
            xch["auto"] = {"header": s0.get("header")}
            xch["locator"] = loc
            xch["quote"] = s0.get("header")
            xch["action"] = "横轴标签改为 2θ (degree)"
            xch["notes"] = "表头疑似 θ，需复核是否漏乘 2"
        else:
            xch["status"] = "pending"
            xch["auto"] = {"x_range": s0.get("x_range")}
            xch["notes"] = "表头未明示角度单位，x_range=%s，需人工确认" % (
                s0.get("x_range"),)
    ych = _get_check(workbook, "xrd-yaxis-intensity")
    if ych:
        loc = {"file": s0.get("path"), "anchor": "header line"}
        if re.search(r"intensity|counts|a\.u\.|强度", header):
            ych["status"] = "confirmed"
            ych["basis"] = "data_header"
            ych["auto"] = {"header": s0.get("header")}
            ych["locator"] = loc
            ych["quote"] = s0.get("header")
        else:
            ych["status"] = "pending"
            ych["notes"] = "表头未明示强度单位，需人工补齐"
    rch = _get_check(workbook, "xrd-axis-range")
    if rch:
        rch["auto"] = {"x_range": s0.get("x_range"), "n_peaks": s0.get("n_peaks")}
        rch["notes"] = "已解析 %d 行数据，检测到 %d 个局部峰" % (
            s0.get("n_rows", 0), s0.get("n_peaks", 0))
    # 峰位一致性：有数据即可标记待核，绝不自动断言 hkl
    pch = _get_check(workbook, "xrd-peak-hkl")
    if pch:
        pch["auto"] = {"peaks": [p["x"] for p in s0.get("peaks", [])][:12]}
        pch["notes"] = "峰位已提取，hkl 归属需依据材料逐峰核对"


def extract_pdf_text(path, work_dir):
    """优先用 pdftotext；失败返回 None 并说明，不伪造文本。"""
    if not shutil.which("pdftotext"):
        return None, "pdftotext 不可用，需 OCR"
    out_txt = os.path.join(work_dir, os.path.splitext(os.path.basename(path))[0] + ".txt")
    try:
        subprocess.run(["pdftotext", "-layout", path, out_txt],
                       timeout=120, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None, "pdftotext 执行失败"
    text, err = C.load_text(out_txt)
    if err or not text or not text.strip():
        return None, "无文本层，需 OCR"
    return text, None


# ---------------------------------------------------------------------------
# plan 视图：从数据派生重绘计划（峰标注由 Agent 补 hkl，脚本只放可编辑占位）
# ---------------------------------------------------------------------------
def build_plan(workbook):
    data = workbook["data_summary"]
    plan = workbook["plan"]
    plan["series"] = []
    plan["annotations"] = []
    plan["legend"] = []
    for i, series in enumerate(data["numeric_series"]):
        if not series.get("points"):
            continue
        entry = {
            "name": series.get("name", _series_name(series["path"], i)),
            "path": series["path"],
            "color": PALETTE[i % len(PALETTE)],
            "points": series["points"],
            "offset": i,
            "peaks": series.get("peaks", []),
            "evidence_id": None,
            "source_ref": None,
        }
        plan["series"].append(entry)
        plan["legend"].append({"name": entry["name"], "color": entry["color"]})
        for pk in entry["peaks"][:12]:
            plan["annotations"].append({
                "x": pk["x"], "y": pk["y"], "offset": i,
                "series": entry["name"], "text": "",
                "evidence_id": None, "source_ref": None,
                "note": "待补 (hkl)，见 audit/xrd-peak-hkl",
            })
    all_x = [p[0] for s in plan["series"] for p in s["points"]]
    if all_x:
        plan["xaxis"]["min"] = min(all_x)
        plan["xaxis"]["max"] = max(all_x)
    if not plan["series"]:
        plan["notes"].append("未发现可解析数据列，图稿为坐标轴骨架，等待材料")
    return plan


# ---------------------------------------------------------------------------
# SVG 渲染（确定性、分层、可编辑、可溯源）
# ---------------------------------------------------------------------------
def _fmt_num(v):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return "%.1f" % v


def _ticks(lo, hi, n=6):
    if hi <= lo:
        return [lo]
    step = (hi - lo) / (n - 1)
    return [lo + step * i for i in range(n)]


def render_svg(plan, out_path):
    size = plan.get("size", {})
    W = int(size.get("width", 1600))
    H = int(size.get("height", 1000))
    margin = {"l": 150, "r": 40, "t": 70, "b": 120}
    pw = W - margin["l"] - margin["r"]
    ph = H - margin["t"] - margin["b"]
    xaxis = plan.get("xaxis", {})
    yaxis = plan.get("yaxis", {})
    xmin = xaxis.get("min")
    xmax = xaxis.get("max")
    if xmin is None or xmax is None or xmax <= xmin:
        xmin, xmax = 5.0, 90.0
    all_y = [p[1] for s in plan.get("series", []) for p in s.get("points", [])]
    ymin = min(all_y) if all_y else 0.0
    ymax = max(all_y) if all_y else 1.0
    if ymax <= ymin:
        ymax = ymin + 1.0

    def X(x):
        return margin["l"] + (float(x) - xmin) / (xmax - xmin) * pw

    def Y(y, off=0.0):
        v = (float(y) - ymin) / (ymax - ymin) + float(off) * 0.15
        return margin["t"] + (1.0 - v) * ph

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" role="img">' % (W, H, W, H))
    title = escape(str(plan.get("title", "") or "XRD 修复图稿"))
    parts.append("<title>%s</title>" % title)
    parts.append('<desc>由 xrd-figure-audit-repair 生成的分层可编辑图稿；'
                 '图元经 data-evidence-id 溯源。</desc>')

    # 背景层
    parts.append('<g id="layer-background">'
                 '<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>'
                 '</g>' % (W, H))

    # 坐标轴层
    parts.append('<g id="layer-axes" stroke="#222222" fill="#222222" '
                 'font-family="DejaVu Sans, Arial, sans-serif" font-size="26">')
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke-width="2"/>'
                 % (margin["l"], margin["t"] + ph, margin["l"] + pw, margin["t"] + ph))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke-width="2"/>'
                 % (margin["l"], margin["t"], margin["l"], margin["t"] + ph))
    for v in _ticks(xmin, xmax, 6):
        xp = X(v)
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke-width="1"/>'
                     % (xp, margin["t"] + ph, xp, margin["t"] + ph + 8))
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="24">%s</text>'
                     % (xp, margin["t"] + ph + 40, _fmt_num(v)))
    for v in _ticks(ymin, ymax, 5):
        yp = Y(v)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke-width="1"/>'
                     % (margin["l"] - 8, yp, margin["l"], yp))
        parts.append('<text x="%d" y="%.1f" text-anchor="end" font-size="24">%s</text>'
                     % (margin["l"] - 14, yp + 8, _fmt_num(v)))
    xlabel = escape(str(xaxis.get("label", "2θ (degree)")))
    ylabel = escape(str(yaxis.get("label", "Intensity (a.u.)")))
    parts.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="30" '
                 'font-weight="bold">%s</text>' % (margin["l"] + pw / 2.0,
                                                    H - 28, xlabel))
    parts.append('<text x="%d" y="%.1f" text-anchor="middle" font-size="30" '
                 'font-weight="bold" transform="rotate(-90 %d %.1f)">%s</text>'
                 % (36, margin["t"] + ph / 2.0, 36, margin["t"] + ph / 2.0, ylabel))
    parts.append('</g>')

    # 数据序列层
    parts.append('<g id="layer-series">')
    for s in plan.get("series", []):
        pts = s.get("points") or []
        if not pts:
            continue
        off = float(s.get("offset", 0))
        coords = " ".join("%.1f,%.1f" % (X(p[0]), Y(p[1], off)) for p in pts)
        evid = escape(str(s.get("evidence_id") or ""))
        src = escape(str(s.get("source_ref") or ""))
        attrs = ""
        if evid:
            attrs += ' data-evidence-id="%s"' % evid
        if src:
            attrs += ' data-source-ref="%s"' % src
        parts.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="3" '
                     'data-name="%s"%s/>'
                     % (coords, escape(s.get("color", "#1f77b4")),
                        escape(str(s.get("name", ""))), attrs))
    parts.append('</g>')

    # 峰标记层（不编造 hkl：无标签只画竖直短线）
    parts.append('<g id="layer-peaks" stroke="#555555" stroke-width="2">')
    for s in plan.get("series", []):
        off = float(s.get("offset", 0))
        for pk in s.get("peaks", []):
            xp = X(pk["x"])
            yp = Y(pk["y"], off)
            parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>'
                         % (xp, yp - 14, xp, yp + 14))
    parts.append('</g>')

    # 标注层（仅渲染已提供文本的标注，占位空文本不输出）
    parts.append('<g id="layer-annotations" fill="#111111" '
                 'font-family="DejaVu Sans, Arial, sans-serif" font-size="22">')
    for a in plan.get("annotations", []):
        if not (a.get("text") or "").strip():
            continue
        xp = X(a["x"])
        # 标注放在对应峰上方约 30px 处；无峰高信息则放上部
        if a.get("y") is not None:
            yp = Y(a["y"], float(a.get("offset", 0))) - 30
        else:
            yp = margin["t"] + 30
        evid = escape(str(a.get("evidence_id") or ""))
        src = escape(str(a.get("source_ref") or ""))
        attrs = ""
        if evid:
            attrs += ' data-evidence-id="%s"' % evid
        if src:
            attrs += ' data-source-ref="%s"' % src
        parts.append('<text x="%.1f" y="%.1f" text-anchor="middle"%s>%s</text>'
                     % (xp, yp, attrs, escape(str(a.get("text")))))
    parts.append('</g>')

    # 图例层
    if plan.get("legend"):
        parts.append('<g id="layer-legend" font-family="DejaVu Sans, Arial, sans-serif" '
                     'font-size="24" fill="#111111">')
        lx = margin["l"] + pw - 10
        ly = margin["t"] + 10
        for i, lg in enumerate(plan["legend"]):
            yl = ly + i * 34
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="3"/>' % (lx - 320, yl + 12, lx - 260, yl + 12,
                                                 escape(lg.get("color", "#1f77b4"))))
            parts.append('<text x="%d" y="%d">%s</text>'
                         % (lx - 250, yl + 22, escape(str(lg.get("name", "")))))
        parts.append('</g>')

    # 诚实提示：无数据时明确标注，不画假曲线
    if not plan.get("series"):
        parts.append('<g id="layer-notice" fill="#888888" font-size="28" '
                     'font-family="DejaVu Sans, Arial, sans-serif">'
                     '<text x="%d" y="%d" text-anchor="middle">'
                     '数据待补充（见 result.json 的 uncertainty）</text></g>'
                     % (W / 2.0, margin["t"] + ph / 2.0))
    parts.append('</svg>')

    parent = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return out_path


def svg_inventory(path):
    """解析 SVG，返回图元计数与是否可解析。"""
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        counts = {"polyline": 0, "text": 0, "line": 0, "g": 0, "rect": 0}
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag in counts:
                counts[tag] += 1
        return {"ok": True, "counts": counts,
                "width": root.get("width"), "height": root.get("height")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# 纯标准库 PDF 兜底导出（无外部转换器时的诚实降级：真实矢量 PDF）
# ---------------------------------------------------------------------------
_ASCII_MAP = {
    "θ": "theta", "°": "deg", "μ": "u", "Å": "A", "α": "alpha", "β": "beta",
    "γ": "gamma", "λ": "lambda", "×": "x", "–": "-", "−": "-", "→": "->",
    "≤": "<=", "≥": ">=", "±": "+/-",
}


def _asciify(text):
    out = []
    for ch in str(text):
        if ord(ch) < 128:
            out.append(ch)
        elif ch in _ASCII_MAP:
            out.append(_ASCII_MAP[ch])
        else:
            out.append("?")
    return "".join(out)


def _pdf_escape(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _hex_rgb(color):
    color = (color or "#000000").lstrip("#")
    if len(color) != 6:
        return (0.0, 0.0, 0.0)
    try:
        return tuple(int(color[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return (0.0, 0.0, 0.0)


def render_pdf_fallback(plan, out_path):
    """把 plan 视图写成最小合法矢量 PDF（Helvetica 标准字体，标签 ASCII 化）。"""
    size = plan.get("size", {})
    W = float(size.get("width", 1600))
    H = float(size.get("height", 1000))
    margin = {"l": 150.0, "r": 40.0, "t": 70.0, "b": 120.0}
    pw = W - margin["l"] - margin["r"]
    ph = H - margin["t"] - margin["b"]
    xaxis = plan.get("xaxis", {})
    yaxis = plan.get("yaxis", {})
    xmin = xaxis.get("min")
    xmax = xaxis.get("max")
    if xmin is None or xmax is None or xmax <= xmin:
        xmin, xmax = 5.0, 90.0
    all_y = [float(p[1]) for s in plan.get("series", []) for p in s.get("points", [])]
    ymin = min(all_y) if all_y else 0.0
    ymax = max(all_y) if all_y else 1.0
    if ymax <= ymin:
        ymax = ymin + 1.0

    def X(x):
        return margin["l"] + (float(x) - xmin) / (xmax - xmin) * pw

    def Y(y, off=0.0):
        v = (float(y) - ymin) / (ymax - ymin) + float(off) * 0.15
        return margin["t"] + (1.0 - v) * ph

    def py(svg_y):
        return H - float(svg_y)

    ops = []
    # 坐标轴与刻度
    ops.append("0.2 0.2 0.2 RG 2 w")
    ops.append("%.2f %.2f m %.2f %.2f l S" % (margin["l"], py(margin["t"] + ph),
                                              margin["l"] + pw, py(margin["t"] + ph)))
    ops.append("%.2f %.2f m %.2f %.2f l S" % (margin["l"], py(margin["t"]),
                                              margin["l"], py(margin["t"] + ph)))
    for v in _ticks(xmin, xmax, 6):
        xp = X(v)
        ops.append("%.2f %.2f m %.2f %.2f l S" % (xp, py(margin["t"] + ph),
                                                  xp, py(margin["t"] + ph + 8)))
        label = _asciify(_fmt_num(v))
        ops.append("BT /F1 18 Tf %.2f %.2f Td (%s) Tj ET"
                   % (xp - 0.55 * 18 * len(label), py(margin["t"] + ph + 36), _pdf_escape(label)))
    for v in _ticks(ymin, ymax, 5):
        yp = Y(v)
        ops.append("%.2f %.2f m %.2f %.2f l S" % (margin["l"] - 8, py(yp),
                                                  margin["l"], py(yp)))
        label = _asciify(_fmt_num(v))
        ops.append("BT /F1 18 Tf %.2f %.2f Td (%s) Tj ET"
                   % (margin["l"] - 14 - 9 * len(label), py(yp) - 6, _pdf_escape(label)))
    xlabel = _asciify(xaxis.get("label", "2-theta (degree)"))
    ylabel = _asciify(yaxis.get("label", "Intensity (a.u.)"))
    ops.append("BT /F1 24 Tf %.2f %.2f Td (%s) Tj ET"
               % (margin["l"] + pw / 2.0 - 0.55 * 24 * len(xlabel), py(H - 30),
                  _pdf_escape(xlabel)))
    ops.append("BT /F1 24 Tf 0 1 -1 0 %.2f %.2f Tm (%s) Tj ET"
               % (34, py(margin["t"] + ph / 2.0 - 0.55 * 24 * len(ylabel)),
                  _pdf_escape(ylabel)))

    # 序列折线
    for s in plan.get("series", []):
        pts = s.get("points") or []
        if len(pts) < 2:
            continue
        off = float(s.get("offset", 0))
        r, g, b = _hex_rgb(s.get("color"))
        ops.append("%.3f %.3f %.3f RG 3 w" % (r, g, b))
        ops.append("%.2f %.2f m" % (X(pts[0][0]), py(Y(pts[0][1], off))))
        for p in pts[1:]:
            ops.append("%.2f %.2f l" % (X(p[0]), py(Y(p[1], off))))
        ops.append("S")

    # 峰标记与标注
    ops.append("0.33 0.33 0.33 RG 2 w")
    for s in plan.get("series", []):
        off = float(s.get("offset", 0))
        for pk in s.get("peaks", []):
            xp, yp = X(pk["x"]), py(Y(pk["y"], off))
            ops.append("%.2f %.2f m %.2f %.2f l S" % (xp, yp - 14, xp, yp + 14))
    for a in plan.get("annotations", []):
        if not (a.get("text") or "").strip():
            continue
        xp = X(a["x"])
        yp = py(Y(a.get("y"), float(a.get("offset", 0))) - 30) if a.get("y") is not None \
            else py(margin["t"] + 30)
        label = _asciify(a.get("text"))
        ops.append("BT /F1 18 Tf %.2f %.2f Td (%s) Tj ET"
                   % (xp - 0.55 * 18 * len(label), yp, _pdf_escape(label)))

    # 图例
    if plan.get("legend"):
        lx = margin["l"] + pw - 10
        ly = margin["t"] + 20
        for i, lg in enumerate(plan["legend"]):
            yl = ly + i * 34
            r, g, b = _hex_rgb(lg.get("color"))
            ops.append("%.3f %.3f %.3f RG 3 w" % (r, g, b))
            ops.append("%.2f %.2f m %.2f %.2f l S" % (lx - 320, py(yl + 6),
                                                      lx - 260, py(yl + 6)))
            label = _asciify(lg.get("name", ""))
            ops.append("BT /F1 18 Tf %.2f %.2f Td (%s) Tj ET"
                       % (lx - 250, py(yl + 12), _pdf_escape(label)))

    content = "\n".join(ops).encode("latin-1", "replace")
    objects = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                   b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
                   % (int(W), int(H)))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                   b"/Encoding /WinAnsiEncoding >>")
    objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += ("%d 0 obj\n" % i).encode("ascii")
        pdf += obj + b"\nendobj\n"
    xref_pos = len(pdf)
    pdf += ("xref\n0 %d\n" % (len(objects) + 1)).encode("ascii")
    pdf += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        pdf += ("%010d 00000 n \n" % off).encode("ascii")
    pdf += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref_pos)).encode("ascii")
    with open(out_path, "wb") as fh:
        fh.write(bytes(pdf))
    return out_path


# ---------------------------------------------------------------------------
# 导出（外部转换器探测；失败如实记录）
# ---------------------------------------------------------------------------
def _svg_size(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            head = fh.read(4000)
        m = re.search(r'width="(\d+(?:\.\d+)?)"', head)
        w = float(m.group(1)) if m else 1600.0
        m = re.search(r'height="(\d+(?:\.\d+)?)"', head)
        h = float(m.group(1)) if m else 1000.0
        return int(w), int(h)
    except OSError:
        return 1600, 1000


def _file_ok(path):
    return bool(path) and os.path.exists(path) and os.path.getsize(path) > 0


def _run_converters(svg, out, fmt, width, height):
    """按优先级探测转换器；返回 (ok, tool, reason)。"""
    if fmt == "png":
        candidates = [
            ("rsvg-convert", ["rsvg-convert", "-o", out, "-w", str(width),
                              "-h", str(height), svg]),
            ("inkscape", ["inkscape", svg, "--export-type=png",
                          "--export-filename=" + out, "-w", str(width),
                          "-h", str(height)]),
            ("magick", ["magick", "-density", "300", "-background", "white",
                        svg, out]),
            ("convert", ["convert", "-density", "300", "-background", "white",
                         svg, out]),
        ]
    else:
        candidates = [
            ("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o", out, svg]),
            ("inkscape", ["inkscape", svg, "--export-type=pdf",
                          "--export-filename=" + out]),
            ("magick", ["magick", "-density", "300", svg, out]),
            ("convert", ["convert", "-density", "300", svg, out]),
        ]
    # 可选 Python 模块 cairosvg（若已安装）
    try:
        import cairosvg  # noqa: F401
        if fmt == "png":
            cairosvg.svg2png(url=svg, write_to=out, output_width=width,
                             output_height=height)
        else:
            cairosvg.svg2pdf(url=svg, write_to=out)
        if _file_ok(out):
            return True, "cairosvg", None
    except Exception:  # noqa: BLE001
        pass
    for name, argv in candidates:
        if not shutil.which(name):
            continue
        try:
            subprocess.run(argv, timeout=180, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if _file_ok(out):
            return True, name, None
    return False, None, "无可用的 SVG 转换器（rsvg-convert/inkscape/magick/convert/cairosvg 均缺失）"


def export_svg(svg_path, out_dir, work_dir):
    """导出 PNG/PDF，逐项记成功或失败；PDF 缺转换器时用纯标准库兜底。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    width, height = _svg_size(svg_path)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    workbook = C.load_json(os.path.join(work_dir, "workbook.json"))
    plan = (workbook or {}).get("plan")
    records = []
    for fmt in ("png", "pdf"):
        out = os.path.join(out_dir, base + "." + fmt)
        ok, tool, reason = _run_converters(svg_path, out, fmt, width, height)
        if not ok and fmt == "pdf" and plan:
            try:
                render_pdf_fallback(plan, out)
                if _file_ok(out):
                    ok, tool, reason = True, "builtin-pdf", None
            except Exception as exc:  # noqa: BLE001
                reason = "builtin-pdf 失败: %s" % exc
        rec = {
            "path": os.path.basename(out), "format": fmt,
            "ok": ok, "tool": tool, "reason": reason,
            "width_px": width, "height_px": height, "dpi": 300,
            "color_space": "RGB",
            "font_check": "rasterized" if fmt == "png" else "unchecked",
        }
        records.append(rec)
    C.save_json(os.path.join(work_dir, "export_records.json"),
                {"svg": svg_path, "records": records, "time": C.now_iso()})
    return records


# ---------------------------------------------------------------------------
# 校验（三道闸门：契约键 / 证据完整性 / 产物可打开性）
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = C.load_json(result_path)
    if res is None:
        return ["result.json 缺失或不可解析"], []
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in res:
            issues.append("缺少必填字段: %s" % key)
    case_keys = (res.get("runtime") or {}).get("case_keys", [])
    for key in case_keys:
        if key not in res:
            issues.append("output_contract 字段未回显: %s" % key)
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not isinstance(ev, dict):
            continue
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 quote" % i)
    status = res.get("status")
    primaries = res.get("primary_outputs", [])
    for item in primaries:
        path = item.get("path") if isinstance(item, dict) else item
        if path and not os.path.exists(os.path.join(output_dir, os.path.basename(path))):
            issues.append("主产物不存在: %s" % path)
    if status == "complete" and not primaries:
        issues.append("status=complete 但 primary_outputs 为空")
    for ef in res.get("export_files", []):
        if not isinstance(ef, dict):
            continue
        if ef.get("ok") is False:
            if not ef.get("reason"):
                warnings.append("export_files 失败项缺 reason: %s" % ef.get("path"))
        else:
            path = ef.get("path")
            if path and not os.path.exists(os.path.join(output_dir, os.path.basename(path))):
                issues.append("导出文件缺失: %s" % path)
    # 编辑源文件可解析性
    for ef in res.get("editable_source_files", []):
        path = ef.get("path") if isinstance(ef, dict) else ef
        if path and os.path.exists(os.path.join(output_dir, os.path.basename(path))):
            if str(path).lower().endswith(".svg"):
                inv = svg_inventory(os.path.join(output_dir, os.path.basename(path)))
                if not inv.get("ok"):
                    issues.append("SVG 不可解析: %s (%s)" % (path, inv.get("error")))
    return issues, warnings


# ---------------------------------------------------------------------------
# 合并收尾：workbook → result.json，诚实判定 status
# ---------------------------------------------------------------------------
def _audit_to_outputs(workbook):
    """把审计项按状态路由到 evidence_map / pending_human / uncertainty。"""
    evidence, pending, uncertain = [], [], []
    for ch in workbook.get("audit", {}).get("checks", []):
        status = ch.get("status") or "pending"
        quote = (ch.get("quote") or "").strip()
        claimed = status in ("confirmed", "inferred", "conflict", "not_reported")
        if claimed and quote:
            evidence.append({
                "id": ch.get("evidence_id") or ("ev_" + ch.get("rule_id")),
                "claim_kind": "check",
                "claim": "%s -> %s" % (ch.get("rule", ""), ch.get("check", "")),
                "source_ref": ch.get("source_ref") or "",
                "locator": ch.get("locator"),
                "quote": quote,
                "status": status,
                "basis": ch.get("basis") or "text",
                "maps_to": ch.get("maps_to") or [],
                "notes": ch.get("notes") or "",
            })
        elif claimed and not quote:
            # 有结论但缺逐字证据：不得静默丢弃，转入待人工
            pending.append({"item": ch.get("rule_id"),
                            "reason": "状态为 %s 但缺逐字 quote，需补 locator" % status,
                            "impact": ch.get("rule", ""),
                            "mitigation": ch.get("action") or "补充逐字原文后重跑 finalize"})
        elif status == "pending":
            pending.append({"item": ch.get("rule_id"),
                            "reason": (ch.get("notes") or "未提供证据"),
                            "impact": ch.get("rule", ""),
                            "mitigation": ch.get("action") or "补充 locator 与逐字 quote"})
        elif status == "fail":
            uncertain.append({"item": ch.get("rule_id"),
                              "reason": ch.get("notes") or "审计未通过",
                              "impact": ch.get("rule", ""),
                              "mitigation": ch.get("action") or "修复图稿并复核"})
        else:
            pending.append({"item": ch.get("rule_id"),
                            "reason": "未知审计状态 %s" % status,
                            "impact": ch.get("rule", ""),
                            "mitigation": "核对 audit 状态后重跑 finalize"})
    return evidence, pending, uncertain


def finalize(result_path, work_dir):
    res = C.load_json(result_path)
    if res is None:
        return None
    workbook = C.load_json(os.path.join(work_dir, "workbook.json"))
    output_dir = os.path.dirname(os.path.abspath(result_path))
    started = (res.get("runtime") or {}).get("started_at") or C.now_iso()

    # 主产物与可编辑源文件按实际落盘文件登记
    svg_path = os.path.join(output_dir, "figure.svg")
    primary, editable = [], []
    if os.path.exists(svg_path):
        inv = svg_inventory(svg_path)
        primary.append({"path": "figure.svg", "kind": "svg", "parseable": inv.get("ok")})
        editable.append({"path": "figure.svg", "kind": "svg", "layers": True,
                         "editable_text": True,
                         "note": "counts=%s" % (inv.get("counts", {}))})
    res["primary_outputs"] = primary
    res["editable_source_files"] = editable

    # 导出记录
    rec_path = os.path.join(work_dir, "export_records.json")
    export_records = (C.load_json(rec_path) or {}).get("records", [])
    if export_records:
        res["export_files"] = export_records
    else:
        for fmt in ("png", "pdf"):
            p = os.path.join(output_dir, "figure." + fmt)
            if os.path.exists(p):
                res["export_files"].append({"path": "figure." + fmt, "format": fmt,
                                            "ok": True, "note": "已存在"})

    # 合并 workbook 审计
    if workbook:
        evidence, pending, uncertain = _audit_to_outputs(workbook)
        if evidence:
            res["evidence_map"] = evidence
        res["pending_human"].extend(pending)
        res["uncertainty"].extend(uncertain)
        if workbook.get("sources"):
            res["sources"] = workbook["sources"]

    # status 判定（诚实：有 SVG 且证据完整且至少一个导出成功才算 complete）
    issues, _warnings = validate_result(result_path, output_dir)
    has_svg = os.path.exists(svg_path)
    export_ok = [ef for ef in res.get("export_files", []) if isinstance(ef, dict)
                 and ef.get("ok")]
    export_failed = [ef for ef in res.get("export_files", []) if isinstance(ef, dict)
                     and not ef.get("ok")]
    has_export = bool(export_ok)
    has_evidence = bool(res.get("evidence_map"))
    has_pending = bool(res.get("pending_human"))
    if export_failed:
        res["degradations"].extend(
            {"item": "export:" + (ef.get("format") or "?"),
             "reason": ef.get("reason") or "导出失败",
             "impact": "缺少 %s 导出件" % (ef.get("format") or "?")}
            for ef in export_failed)
    if not has_svg:
        res["status"] = "failed"
    elif issues or has_pending or (not has_evidence) or (not has_export):
        res["status"] = "partial"
    else:
        res["status"] = "complete"
    res["change_log"].append({
        "time": C.now_iso(), "action": "finalize",
        "detail": ("merge workbook→result.json；svg=%s，export_ok=%d，"
                   "evidence=%d，pending=%d，errors=%d → %s"
                   % (has_svg, len(export_ok), len(res.get("evidence_map", [])),
                      len(res.get("pending_human", [])), len(issues),
                      res["status"])),
    })
    C.save_json(result_path, res)
    return res


# ---------------------------------------------------------------------------
# 自检：无副作用的内存级测试（供 main.py selftest 调用）
# ---------------------------------------------------------------------------
def selftest():
    """内存级自检：逐项断言，任一失败打印原因并返回非 0。"""
    import tempfile
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))

    tmp = os.environ.get("TEMP") or "/tmp"
    with tempfile.TemporaryDirectory(dir=tmp) as d:
        # 1) 空输入骨架：status=partial、case_id=unknown、uncertainty 非空
        res = C.build_skeleton({}, None, None, [], [], started_at="2026-01-01T00:00:00Z")
        check("skeleton status=partial", res["status"] == "partial")
        check("skeleton case_id=unknown", res["case_id"] == "unknown")
        check("skeleton uncertainty 非空", bool(res["uncertainty"]))

        # 2) 契约回显：不删键、不改名
        case = {"id": "xrd-test", "output_contract": {
            "case_id": "", "editable_source_files": [], "export_files": [],
            "sources": [], "uncertainty": [], "change_log": []}}
        res2 = C.build_skeleton(case, None, None, [], [], started_at="2026-01-01T00:00:00Z")
        check("case_id 提取", res2["case_id"] == "xrd-test")
        check("契约键回显", set(["editable_source_files", "export_files",
                                 "sources"]).issubset(res2))

        # 3) SVG 渲染可解析且可溯源
        plan = {"size": {"width": 800, "height": 600},
                "xaxis": {"label": "2θ (degree)", "min": 10, "max": 80},
                "yaxis": {"label": "Intensity (a.u.)"},
                "series": [{"name": "s", "color": "#1f77b4", "offset": 0,
                            "points": [[10, 1], [20, 3], [30, 2], [40, 5]],
                            "peaks": [{"x": 20, "y": 3}], "evidence_id": "ev_1"}],
                "annotations": [{"x": 20, "y": 3, "offset": 0, "text": "(111)",
                                 "evidence_id": "ev_1"}],
                "legend": [{"name": "s", "color": "#1f77b4"}],
                "title": "", "notes": []}
        svg = os.path.join(d, "figure.svg")
        render_svg(plan, svg)
        inv = svg_inventory(svg)
        check("SVG 可解析", inv.get("ok") is True)
        with open(svg, "r", encoding="utf-8") as fh:
            svg_text = fh.read()
        check("SVG 含溯源属性", "data-evidence-id" in svg_text)

        # 4) validate 能识别缺失证据
        result_path = os.path.join(d, "result.json")
        C.save_json(result_path, {
            "case_id": "xrd-test", "status": "complete",
            "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
            "editable_source_files": [{"path": "figure.svg", "kind": "svg"}],
            "export_files": [], "provenance": [],
            "evidence_map": [{"locator": None, "quote": ""}],
            "sources": [], "uncertainty": [], "pending_human": [],
            "errors": [], "degradations": [], "change_log": [], "runtime": {"case_keys": []},
        })
        issues, _ = validate_result(result_path, d)
        check("validate 识别缺证据", any("evidence_map" in x for x in issues))

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print("[%s] %s" % ("PASS" if ok else "FAIL", name))
    if failed:
        print("selftest FAILED: %s" % ", ".join(failed))
        return 1
    print("selftest ok")
    return 0
