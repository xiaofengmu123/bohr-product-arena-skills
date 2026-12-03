#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — sci-figure-lean 实现层（仅 Python 标准库）。

设计取舍（精简与可读）：
  * 单一事实源：evidence_map.json（证据）与 figure_spec.json（图形）分离、同源；
  * 确定性渲染：同一 spec 两次渲染字节一致，坐标缺省时按确定性网格布局；
  * 图例同源：图例色/标记与节点/边共用一套 STYLE_MAP，改样式自动同步；
  * 诚实降级：缺渲染器/字体/文本层都写入 result.json，不伪造产物。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

MAX_FILE_BYTES = 2 * 1024 * 1024
UTF_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")
SVG_NS = "http://www.w3.org/2000/svg"

# 图元与图例共用的样式映射（改这里即可全局重绘，legend 与 entities 同源）
NODE_STYLE = {
    "default":     {"fill": "#eef2f7", "stroke": "#33415c", "text": "#111827", "label": "节点"},
    "entity":      {"fill": "#e3f2fd", "stroke": "#1565c0", "text": "#0d1b2a", "label": "实体"},
    "process":     {"fill": "#fff3e0", "stroke": "#e65100", "text": "#3e2723", "label": "过程"},
    "measurement": {"fill": "#e8f5e9", "stroke": "#2e7d32", "text": "#1b5e20", "label": "测量/数据"},
    "group":       {"fill": "#f3e5f5", "stroke": "#6a1b9a", "text": "#311b92", "label": "分组"},
}
EDGE_STYLE = {
    "activation": {"marker": "arrow", "stroke": "#2e7d32", "label": "激活 / 促进"},
    "inhibition": {"marker": "bar",   "stroke": "#c62828", "label": "抑制"},
    "binding":    {"marker": "none",  "stroke": "#455a64", "label": "结合 / 关联"},
    "sequence":   {"marker": "arrow", "stroke": "#5e6b7a", "label": "顺序 / 流程"},
    "conversion": {"marker": "arrow", "stroke": "#0277bd", "label": "转化 / 生成"},
}


# --------------------------------------------------------------------------
# 基础 I/O
# --------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def read_text(path):
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except OSError as e:
        return "", "无法读取: %s" % e
    if len(data) > MAX_FILE_BYTES:
        return "", "超过 %d 字节上限，已跳过" % MAX_FILE_BYTES
    for enc in UTF_ENCODINGS:
        try:
            return data.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace"), "坏编码，已用 replace 降级"


# --------------------------------------------------------------------------
# 输入发现与案例扫描
# --------------------------------------------------------------------------
MATERIAL_EXTS = (".pdf", ".txt", ".md", ".csv", ".tsv", ".json",
                 ".png", ".jpg", ".jpeg", ".webp", ".svg")


def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    warnings, materials = [], []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            low = fn.lower()
            if low in ("case.json", "task.md", "result.json"):
                continue
            p = os.path.join(root, fn)
            try:
                if low.endswith(MATERIAL_EXTS) and os.path.getsize(p) <= MAX_FILE_BYTES:
                    materials.append(p)
            except OSError:
                continue
    if not os.path.exists(case_path):
        warnings.append("未找到 %s" % case_path)
    if not os.path.exists(task_path):
        warnings.append("未找到 %s" % task_path)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [], "output_contract": None,
               "task_title": "", "task_notes": ""}
    case = load_json(case_path, {}) or {}
    if isinstance(case, dict):
        cid = case.get("id") or case.get("case_id") or case.get("challenge_id") or "unknown"
        summary["case_id"] = str(cid)
        summary["case_keys"] = [summary["case_id"]]
        for key in ("output_contract", "outputs", "required_outputs"):
            if isinstance(case.get(key), (dict, list)) and case.get(key):
                summary["output_contract"] = case[key]
                break
    if os.path.exists(task_path):
        text, _ = read_text(task_path)
        summary["task_notes"] = (text or "")[:4000]
        m = re.search(r"^#\s+(.+)$", text or "", re.M)
        if m:
            summary["task_title"] = m.group(1).strip()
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
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "落盘 partial 骨架，等待增量改进"}],
        "runtime": {"started_at": started_at,
                    "case_keys": list(summary.get("case_keys", []))},
    }
    contract = summary.get("output_contract")
    if contract is not None:
        res["output_contract_echo"] = contract
        # 原样回填契约键：缺值给 null/[]/{}，不改名、不删未知键
        if isinstance(contract, dict):
            for key, val in contract.items():
                if key not in res:
                    if isinstance(val, list):
                        res[key] = []
                    elif isinstance(val, dict):
                        res[key] = {}
                    else:
                        res[key] = None
    return res


# --------------------------------------------------------------------------
# PDF 文本抽取
# --------------------------------------------------------------------------
def extract_pdf_text(path, work_dir):
    tool = shutil.which("pdftotext")
    if not tool:
        return {}, "pdftotext 不可用，未抽取文本层"
    out_txt = os.path.join(work_dir, os.path.basename(path) + ".txt")
    try:
        r = subprocess.run([tool, "-layout", path, out_txt],
                           capture_output=True, timeout=180)
        if r.returncode != 0:
            return {}, "pdftotext 失败: %s" % (r.stderr.decode("utf-8", "replace")[:200])
    except Exception as e:
        return {}, "pdftotext 调用异常: %s" % e
    if not (os.path.exists(out_txt) and os.path.getsize(out_txt) > 0):
        return {}, "无文本层（扫描件），需 OCR"
    text, _ = read_text(out_txt)
    index = {}
    for i, page in enumerate(re.split(r"\f", text or ""), 1):
        if page.strip():
            index[i] = page
    return index, "文本层已抽取，共 %d 页" % len(index)


# --------------------------------------------------------------------------
# 确定性 SVG 渲染
# --------------------------------------------------------------------------
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _int(v, d):
    try:
        return int(v)
    except (TypeError, ValueError):
        return d


def _nid(n, idx):
    return n.get("id") or ("node%d" % idx)


def _ensure_positions(nodes, w, h):
    missing = [n for n in nodes if "x" not in n or "y" not in n]
    if not missing:
        return
    cols = max(1, int(len(missing) ** 0.5) + 1)
    rows = max(1, (len(missing) + cols - 1) // cols)
    cw, ch = w // cols, h // rows
    for i, n in enumerate(missing):
        r, c = divmod(i, cols)
        n.setdefault("x", int(cw * (c + 0.5)))
        n.setdefault("y", int(ch * (r + 0.5)))


def _half_extent(hw, hh, ux, uy):
    tx = hw / max(abs(ux), 1e-6)
    ty = hh / max(abs(uy), 1e-6)
    return min(tx, ty)


def _edge_geom(x1, y1, w1, h1, x2, y2, w2, h2):
    dx, dy = x2 - x1, y2 - y1
    length = (dx * dx + dy * dy) ** 0.5
    if length < 1e-6:
        return (x1, y1, x2, y2, 0.0, 1.0, 0.0)
    ux, uy = dx / length, dy / length
    t1 = _half_extent(w1 / 2, h1 / 2, ux, uy)
    t2 = _half_extent(w2 / 2, h2 / 2, ux, uy)
    return (x1 + ux * t1, y1 + uy * t1, x2 - ux * t2, y2 - uy * t2, ux, uy, length)


def _arrow_path(x, y, ux, uy, size=12):
    px, py = -uy, ux
    base_x, base_y = x - ux * size, y - uy * size
    ax, ay = base_x + px * size * 0.45, base_y + py * size * 0.45
    bx, by = base_x - px * size * 0.45, base_y - py * size * 0.45
    return "M%g,%g L%g,%g L%g,%g Z" % (x, y, ax, ay, bx, by)


def _bar_line(x, y, ux, uy, size=12):
    px, py = -uy, ux
    cx, cy = x - ux * size * 0.4, y - uy * size * 0.4
    return (cx + px * size * 0.6, cy + py * size * 0.6,
            cx - px * size * 0.6, cy - py * size * 0.6)


def _draw_node(n, idx):
    nid = _nid(n, idx)
    label = n.get("label") or nid
    x, y = float(n.get("x", 0)), float(n.get("y", 0))
    w, h = float(n.get("w", 180)), float(n.get("h", 56))
    kind = n.get("kind") or "default"
    st = NODE_STYLE.get(kind, NODE_STYLE["default"])
    fill = n.get("fill") or st["fill"]
    stroke = n.get("stroke") or st["stroke"]
    tcol = n.get("text") or st["text"]
    rx = float(n.get("rx")) if "rx" in n else 8.0
    fs = float(n.get("font_size") or 20)
    attr = ' data-evidence-id="%s" data-source-ref="%s"' % (
        _esc(n.get("evidence_id") or ""), _esc(n.get("source_ref") or ""))
    lines = [ln for ln in str(label).split("\n") if ln != ""] or [str(label)]
    lh = fs * 1.25
    ty0 = y - (len(lines) - 1) * lh / 2 + fs * 0.35
    out = ['<g id="%s" class="node kind-%s"%s>' % (_esc(nid), _esc(kind), attr)]
    out.append('<rect x="%g" y="%g" width="%g" height="%g" rx="%g" '
               'fill="%s" stroke="%s" stroke-width="2"/>'
               % (x - w / 2, y - h / 2, w, h, rx, _esc(fill), _esc(stroke)))
    for j, ln in enumerate(lines):
        out.append('<text x="%g" y="%g" text-anchor="middle" font-size="%g" '
                   'fill="%s" font-family="sans-serif">%s</text>'
                   % (x, ty0 + j * lh, fs, _esc(tcol), _esc(ln)))
    out.append("</g>")
    return "\n".join(out)


def _draw_edge(e, idx, centers):
    eid = e.get("id") or ("edge%d" % idx)
    a = centers.get(e.get("from"))
    b = centers.get(e.get("to"))
    if a is None or b is None:
        return '<!-- edge %s: 缺失端点，跳过 -->' % _esc(eid)
    kind = e.get("kind") or "binding"
    st = EDGE_STYLE.get(kind, EDGE_STYLE["binding"])
    stroke = e.get("stroke") or st["stroke"]
    sx, sy, ex, ey, ux, uy, _length = _edge_geom(a[0], a[1], a[2], a[3],
                                                 b[0], b[1], b[2], b[3])
    attr = ' data-evidence-id="%s" data-source-ref="%s"' % (
        _esc(e.get("evidence_id") or ""), _esc(e.get("source_ref") or ""))
    out = ['<g id="%s" class="edge kind-%s"%s>' % (_esc(eid), _esc(kind), attr)]
    out.append('<line x1="%g" y1="%g" x2="%g" y2="%g" stroke="%s" stroke-width="2.5"/>'
               % (sx, sy, ex, ey, _esc(stroke)))
    marker = st.get("marker")
    if marker == "arrow":
        out.append('<path d="%s" fill="%s" stroke="none"/>'
                   % (_arrow_path(ex, ey, ux, uy), _esc(stroke)))
    elif marker == "bar":
        xa, ya, xb, yb = _bar_line(ex, ey, ux, uy)
        out.append('<line x1="%g" y1="%g" x2="%g" y2="%g" stroke="%s" stroke-width="3"/>'
                   % (xa, ya, xb, yb, _esc(stroke)))
    if e.get("label"):
        mx, my = (sx + ex) / 2 - uy * 10, (sy + ey) / 2 + ux * 10
        out.append('<text x="%g" y="%g" text-anchor="middle" font-size="15" '
                   'fill="#333333" font-family="sans-serif">%s</text>'
                   % (mx, my, _esc(str(e.get("label")))))
    out.append("</g>")
    return "\n".join(out)


def _legend_swatch(kind, x, y):
    if kind in EDGE_STYLE:
        st = EDGE_STYLE[kind]
        out = '<line x1="%g" y1="%g" x2="%g" y2="%g" stroke="%s" stroke-width="2.5"/>' % (
            x, y, x + 22, y, _esc(st["stroke"]))
        if st.get("marker") == "arrow":
            out += '<path d="%s" fill="%s" stroke="none"/>' % (
                _arrow_path(x + 22, y, 1, 0, 8), _esc(st["stroke"]))
        elif st.get("marker") == "bar":
            out += '<line x1="%g" y1="%g" x2="%g" y2="%g" stroke="%s" stroke-width="3"/>' % (
                x + 19, y - 6, x + 19, y + 6, _esc(st["stroke"]))
        return out
    st = NODE_STYLE.get(kind, NODE_STYLE["default"])
    return ('<rect x="%g" y="%g" width="22" height="14" rx="3" '
            'fill="%s" stroke="%s" stroke-width="1.5"/>'
            % (x, y - 7, _esc(st["fill"]), _esc(st["stroke"])))


def _draw_legend(legend, w, h):
    if not legend:
        return ""
    y = h - 28
    items = ['<g id="legend-box">']
    x = 20
    for lg in legend:
        kind = lg.get("kind") or "default"
        label = lg.get("label") or EDGE_STYLE.get(kind, NODE_STYLE.get(kind, {})).get("label", kind)
        items.append(_legend_swatch(kind, x, y))
        items.append('<text x="%g" y="%g" text-anchor="start" font-size="15" '
                     'fill="#333333" font-family="sans-serif">%s</text>'
                     % (x + 28, y + 5, _esc(str(label))))
        x += 190
    items.append("</g>")
    return "\n".join(items)


def _draw_annotation(a, idx):
    aid = a.get("id") or ("ann%d" % idx)
    attr = ' data-evidence-id="%s" data-source-ref="%s"' % (
        _esc(a.get("evidence_id") or ""), _esc(a.get("source_ref") or ""))
    return ('<text id="%s" class="annotation" x="%g" y="%g" text-anchor="%s" '
            'font-size="%g" fill="#333333" font-family="sans-serif"%s>%s</text>'
            % (_esc(aid), float(a.get("x", 20)), float(a.get("y", 20)),
               _esc(a.get("anchor") or "start"), float(a.get("font_size") or 16),
               attr, _esc(str(a.get("text") or ""))))


def _auto_legend(node_kinds, edge_kinds):
    legend = []
    for k in node_kinds:
        if k in NODE_STYLE:
            legend.append({"kind": k, "label": NODE_STYLE[k]["label"]})
    for k in edge_kinds:
        if k in EDGE_STYLE:
            legend.append({"kind": k, "label": EDGE_STYLE[k]["label"]})
    return legend


def render_svg(spec, out_path):
    spec = spec or {}
    w = _int(spec.get("width_px"), 1600)
    h = _int(spec.get("height_px"), 1000)
    bg = spec.get("background") or "#ffffff"
    title = spec.get("title") or "figure"
    nodes = list(spec.get("nodes") or [])
    edges = list(spec.get("edges") or [])
    annotations = list(spec.get("annotations") or [])
    _ensure_positions(nodes, w, h)
    centers = {_nid(n, i): (float(n.get("x", 0)), float(n.get("y", 0)),
                            float(n.get("w", 180)), float(n.get("h", 56)))
               for i, n in enumerate(nodes)}
    legend = spec.get("legend")
    if legend is None:
        legend = _auto_legend(sorted({n.get("kind", "default") for n in nodes}),
                              sorted({e.get("kind", "binding") for e in edges}))
    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" role="img">' % (w, h, w, h))
    parts.append("<title>%s</title>" % _esc(title))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="%s"/>'
                 % (w, h, _esc(bg)))
    parts.append('<g id="layer-background" data-layer="background"></g>')
    parts.append('<g id="layer-edges" data-layer="edges">')
    for i, e in enumerate(edges):
        parts.append(_draw_edge(e, i, centers))
    parts.append("</g>")
    parts.append('<g id="layer-nodes" data-layer="nodes">')
    for i, n in enumerate(nodes):
        parts.append(_draw_node(n, i))
    parts.append("</g>")
    parts.append('<g id="layer-legend" data-layer="legend">')
    parts.append(_draw_legend(legend, w, h))
    parts.append("</g>")
    parts.append('<g id="layer-annotations" data-layer="annotations">')
    for i, a in enumerate(annotations):
        parts.append(_draw_annotation(a, i))
    parts.append("</g>")
    parts.append("</svg>")
    text = "\n".join(parts) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text)
    return out_path


def svg_inventory(path):
    inv = {"path": path, "bytes": os.path.getsize(path) if os.path.exists(path) else 0,
           "layers": [], "editable_text": False, "text_count": 0,
           "evidence_ids": [], "valid": False}
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        inv["valid"] = True
        inv["width"] = root.get("width")
        inv["height"] = root.get("height")
        inv["viewBox"] = root.get("viewBox")
        for g in root.iter("{%s}g" % SVG_NS):
            gid = g.get("id") or ""
            if gid.startswith("layer-"):
                inv["layers"].append(gid)
        texts = list(root.iter("{%s}text" % SVG_NS))
        inv["text_count"] = len(texts)
        inv["editable_text"] = len(texts) > 0
        evs = set()
        for el in root.iter():
            ev = el.get("data-evidence-id")
            if ev:
                evs.add(ev)
        inv["evidence_ids"] = sorted(evs)
    except Exception as e:
        inv["error"] = str(e)
    return inv


# --------------------------------------------------------------------------
# 导出与文件检查
# --------------------------------------------------------------------------
def detect_renderers():
    found = []
    for name in ("rsvg-convert", "inkscape", "convert", "magick"):
        p = shutil.which(name)
        if p:
            found.append({"tool": name, "path": p})
    return found


def _run_ok(cmd, timeout=240):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode == 0
    except Exception:
        return False


def _png_color_space(color_type):
    return {0: "grayscale", 2: "RGB", 3: "palette",
            4: "grayscale+alpha", 6: "RGBA"}.get(color_type, "unknown")


def png_info(path):
    if not os.path.exists(path):
        return {"exists": False}
    try:
        with open(path, "rb") as f:
            data = f.read(33)
        if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
            return {"exists": True, "valid": False, "error": "非 PNG 魔数"}
        if data[12:16] != b"IHDR":
            return {"exists": True, "valid": False, "error": "缺 IHDR 块"}
        return {"exists": True, "valid": True,
                "width_px": int.from_bytes(data[16:20], "big"),
                "height_px": int.from_bytes(data[20:24], "big"),
                "bit_depth": data[24], "color_type": data[25],
                "color_space": _png_color_space(data[25])}
    except Exception as e:
        return {"exists": True, "valid": False, "error": str(e)}


def pdf_info(path):
    if not os.path.exists(path):
        return {"exists": False}
    try:
        with open(path, "rb") as f:
            data = f.read(1 << 20)
        if not data.startswith(b"%PDF-"):
            return {"exists": True, "valid": False, "error": "非 PDF 头"}
        pages = data.count(b"/Type /Page") + data.count(b"/Type/Page")
        return {"exists": True, "valid": True,
                "header": data[:8].decode("latin-1"),
                "pages_approx": max(1, pages)}
    except Exception as e:
        return {"exists": True, "valid": False, "error": str(e)}


def _export_png(svg_path, png_path, renderers):
    for r in renderers:
        tool = r["tool"]
        ok = False
        if tool == "rsvg-convert":
            ok = _run_ok(["rsvg-convert", "-w", "1600", svg_path, "-o", png_path])
        elif tool == "inkscape":
            ok = _run_ok(["inkscape", svg_path,
                          "--export-filename=%s" % png_path, "--export-width=1600"])
        elif tool in ("convert", "magick"):
            prog = "magick" if tool == "magick" else "convert"
            ok = _run_ok([prog, "-density", "300", svg_path, png_path])
        if ok and os.path.exists(png_path):
            info = png_info(png_path)
            if info.get("valid"):
                return {"format": "png", "path": os.path.basename(png_path),
                        "status": "ok", "tool": tool, "font_check": "rasterized",
                        "note": "", **info}
    return {"format": "png", "path": os.path.basename(png_path), "status": "failed",
            "reason": "无可用渲染器或渲染失败"}


def _export_pdf(svg_path, pdf_path, renderers):
    for r in renderers:
        tool = r["tool"]
        ok = False
        if tool == "rsvg-convert":
            ok = _run_ok(["rsvg-convert", "-f", "pdf", svg_path, "-o", pdf_path])
        elif tool == "inkscape":
            ok = _run_ok(["inkscape", svg_path, "--export-filename=%s" % pdf_path])
        elif tool in ("convert", "magick"):
            prog = "magick" if tool == "magick" else "convert"
            ok = _run_ok([prog, svg_path, pdf_path])
        if ok and os.path.exists(pdf_path):
            info = pdf_info(pdf_path)
            if info.get("valid"):
                return {"format": "pdf", "path": os.path.basename(pdf_path),
                        "status": "ok", "tool": tool, "note": "", **info}
    return {"format": "pdf", "path": os.path.basename(pdf_path), "status": "failed",
            "reason": "无可用渲染器或渲染失败"}


def export_svg(svg_path, out_dir, work):
    os.makedirs(out_dir, exist_ok=True)
    renderers = detect_renderers()
    if not renderers:
        reason = "未找到渲染器(rsvg-convert/inkscape/convert/magick)"
        return [{"format": "png", "path": "figure.png", "status": "failed", "reason": reason},
                {"format": "pdf", "path": "figure.pdf", "status": "failed", "reason": reason}]
    return [_export_png(svg_path, os.path.join(out_dir, "figure.png"), renderers),
            _export_pdf(svg_path, os.path.join(out_dir, "figure.pdf"), renderers)]


# --------------------------------------------------------------------------
# 契约与产物自检
# --------------------------------------------------------------------------
REQUIRED_FIELDS = ["case_id", "status", "primary_outputs", "sources",
                   "uncertainty", "change_log"]
VALID_STATUS = ("complete", "partial", "failed", "insufficient_evidence", "input_error")


def validate_result(result_path, output_dir):
    errors, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不存在或不是合法 JSON 对象"], []
    for k in REQUIRED_FIELDS:
        if k not in res:
            errors.append("result.json 缺字段: %s" % k)
    if not res.get("case_id"):
        errors.append("case_id 缺失或为空")
    if res.get("status") not in VALID_STATUS:
        warnings.append("status 值非常规: %r" % res.get("status"))
    for i, ev in enumerate(res.get("evidence_map") or []):
        if not ev.get("locator"):
            errors.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            errors.append("evidence_map[%d] 缺逐字 quote" % i)
    for out in res.get("primary_outputs") or []:
        p = out.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            errors.append("主产物不存在: %s" % p)
    for rec in res.get("export_files") or []:
        p = rec.get("path")
        if p and rec.get("status") not in ("failed", "skipped") \
                and not os.path.exists(os.path.join(output_dir, p)):
            errors.append("导出件不存在: %s" % p)
    contract = res.get("output_contract_echo")
    if isinstance(contract, dict):
        req = contract.get("required_outputs") or contract.get("required_files")
        if isinstance(req, list):
            for p in req:
                if p and not os.path.exists(os.path.join(output_dir, p)):
                    warnings.append("output_contract 要求但未产出: %s" % p)
    return errors, warnings


# --------------------------------------------------------------------------
# 合并收尾
# --------------------------------------------------------------------------
def _merge_sources(existing, extra):
    seen = {(s.get("ref"), s.get("path")) for s in existing}
    for s in extra or []:
        key = (s.get("ref"), s.get("path"))
        if key not in seen:
            existing.append(s)
            seen.add(key)
    return existing


def _build_provenance(spec):
    prov = []
    for i, n in enumerate(spec.get("nodes") or []):
        prov.append({"element": n.get("id") or ("node%d" % i), "kind": "entity",
                     "evidence_id": n.get("evidence_id", ""),
                     "source_ref": n.get("source_ref", ""),
                     "mapping": "node label=%s" % n.get("label", ""),
                     "version": "v1", "confirmed": bool(n.get("evidence_id"))})
    for i, e in enumerate(spec.get("edges") or []):
        prov.append({"element": e.get("id") or ("edge%d" % i), "kind": "relation",
                     "evidence_id": e.get("evidence_id", ""),
                     "source_ref": e.get("source_ref", ""),
                     "mapping": "edge %s->%s (%s)" % (e.get("from", "?"),
                                                      e.get("to", "?"), e.get("kind", "")),
                     "version": "v1", "confirmed": bool(e.get("evidence_id"))})
    return prov


def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path, {}) or {}
    if not isinstance(res, dict):
        res = {}
    res.setdefault("case_id", "unknown")
    evidence = load_json(evidence_path, {}) or {}
    spec = load_json(spec_path, {}) or {}
    res["evidence_map"] = evidence.get("evidence_map") or evidence.get("items") or []
    res["sources"] = _merge_sources(res.get("sources") or [], evidence.get("sources") or [])
    res["provenance"] = _build_provenance(spec)
    if os.path.isdir(work):
        export_records = load_json(os.path.join(work, "export_records.json"), {}) or {}
        if isinstance(export_records, dict) and export_records.get("records"):
            res["export_files"] = export_records["records"]
    svg = res.get("editable_source_files") or []
    if not svg and os.path.exists(os.path.join(os.path.dirname(result_path), "figure.svg")):
        svg = [{"path": "figure.svg", "kind": "svg", "layers": True,
                "editable_text": True, "note": ""}]
    res["editable_source_files"] = svg
    res["primary_outputs"] = [{"path": s.get("path"), "kind": s.get("kind", "svg")}
                              for s in svg]
    for key in ("uncertainty", "pending_human", "errors", "degradations", "change_log"):
        res.setdefault(key, [])
    res["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "合并 evidence_map 与 provenance"})
    save_json(result_path, res)
    return res
