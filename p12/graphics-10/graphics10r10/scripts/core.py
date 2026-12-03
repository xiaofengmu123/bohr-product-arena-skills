#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — sci-figure-exporter 引擎（纯标准库、无 CLI、确定性）。

设计取舍（与常见单文件实现不同）：
- 契约优先：所有阶段围绕解析到的 output_contract 展开，校验顺序为
  契约 -> 材料 -> 成图 -> 导出 -> 交叉复核。
- 单一中间态：/app/work/manifest.json 是唯一中间表示，承载 case_id、
  contract、evidence_map、provenance、figure_spec、sources、uncertainty、
  change_log、runtime，避免多文件漂移。
- 导出分层：SVG 恒可由 figure_spec 生成；PNG 经多后端外部渲染器；
  PDF 优先用 PNG 做栅格回退（纯标准库写 PDF），失败时再用矢量后端，
  从而在缺外部渲染器时仍尽量交付真实 PDF。
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))

UTF_BOMS = (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MB
KNOWN_OUTPUT_FIELDS = [
    "case_id", "status", "primary_outputs", "editable_source_files",
    "export_files", "provenance", "evidence_map", "sources",
    "uncertainty", "pending_human", "errors", "degradations",
    "change_log", "runtime",
]
EVIDENCE_STATUSES = ("confirmed", "inferred", "pending_human",
                     "conflict", "not_reported")


# ---------------------------------------------------------------------------
# 基础 I/O
# ---------------------------------------------------------------------------
def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


def load_json(path):
    """读取 JSON，容错 BOM/坏编码；失败返回 None 并记录不抛异常。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError) as _e:
        return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_text(path, limit=2 * 1024 * 1024):
    """按 utf-8-sig / gbk / latin-1 顺序容错读文本，返回 (text, encoding)。"""
    raw = b""
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
    except OSError:
        return "", "unreadable"
    truncated = len(raw) > limit
    if truncated:
        raw = raw[:limit]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            if truncated:
                text += "\n[截断]"
            return text, enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


def find_executable(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


# ---------------------------------------------------------------------------
# 输入发现与契约解析
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描输入目录，识别 case.json / task.md 与材料文件；不假设固定文件名。"""
    warnings = []
    case_path = None
    task_path = None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            low = fn.lower()
            try:
                size = os.path.getsize(fp)
            except OSError:
                warnings.append("无法读取大小: %s" % fp)
                continue
            if size > MAX_FILE_BYTES:
                warnings.append("跳过超大文件(>2MB): %s" % fn)
                continue
            if low == "case.json" and case_path is None:
                case_path = fp
            elif low == "task.md" and task_path is None:
                task_path = fp
            elif low.endswith((".pdf", ".csv", ".tsv", ".txt", ".md",
                               ".json", ".png", ".jpg", ".jpeg", ".tif",
                               ".tiff", ".xlsx", ".xls")):
                materials.append(fp)
            elif low.endswith((".yaml", ".yml")):
                # resources.yaml 属于环境说明，不作为绘图材料
                continue
    return case_path, task_path, materials, warnings


def parse_output_contract(case):
    """把 output_contract 规整为 [{'name','required','kind'}]。

    兼容 dict{name:spec}、{'fields':[...]}、[name,...]、[{name,...}]、
    以及字符串。无法识别的形式返回空列表并交由调用方记 uncertainty。
    """
    if not isinstance(case, dict):
        return [], ["case.json 不是 JSON 对象"]
    oc = case.get("output_contract")
    fields = []
    warnings = []

    def add(name, spec=None):
        if not name:
            return
        req, kind = True, None
        if isinstance(spec, dict):
            req = bool(spec.get("required", spec.get("mandatory", True)))
            kind = spec.get("type", spec.get("kind"))
        elif isinstance(spec, str) and spec.strip():
            kind = spec.strip()
        fields.append({"name": name, "required": bool(req), "kind": kind})

    if oc is None:
        warnings.append("output_contract 缺失，回退到内置契约字段")
    elif isinstance(oc, dict):
        if isinstance(oc.get("fields"), list):
            for f in oc["fields"]:
                if isinstance(f, str):
                    add(f)
                elif isinstance(f, dict):
                    add(f.get("name") or f.get("field"), f)
        else:
            for name, spec in oc.items():
                if name == "fields":
                    continue
                add(name, spec)
    elif isinstance(oc, list):
        for f in oc:
            if isinstance(f, str):
                add(f)
            elif isinstance(f, dict):
                add(f.get("name") or f.get("field"), f)
    elif isinstance(oc, str) and oc.strip():
        add(oc.strip())
    else:
        warnings.append("output_contract 形式无法识别，回退到内置契约字段")
    return fields, warnings


def scan_case_and_task(case_path, task_path):
    case = load_json(case_path) if case_path else None
    task_text = ""
    if task_path:
        task_text, _ = read_text(task_path)
    case_id = "unknown"
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id")
                   or case.get("caseId") or "unknown")
    case_keys = []
    if isinstance(case, dict):
        case_keys = sorted(str(k) for k in case.keys())
    return {"case_id": case_id, "case_keys": case_keys,
            "task_first_line": task_text.splitlines()[0] if task_text else ""}


# ---------------------------------------------------------------------------
# manifest 与 result.json
# ---------------------------------------------------------------------------
def make_manifest(case, summary, contract_fields, contract_warnings):
    case_id = summary["case_id"]
    m = {
        "case_id": case_id,
        "status": "partial",
        "contract_fields": [f["name"] for f in contract_fields],
        "contract_warnings": contract_warnings,
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "figure_spec": {"meta": {}, "nodes": [], "edges": [],
                        "legends": [], "annotations": []},
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": now_iso(), "action": "scaffold",
                        "detail": "契约骨架落盘"}],
        "runtime": {"started_at": now_iso(), "case_keys": summary["case_keys"]},
    }
    if not case:
        m["uncertainty"].append({
            "item": "case.json", "reason": "未找到或无法解析 /input/case.json",
            "impact": "无案例标识与 output_contract，无法确定交付字段",
            "mitigation": "补足输入后重跑 scaffold"})
    for w in contract_warnings:
        m["uncertainty"].append({"item": "output_contract", "reason": w,
                                 "impact": "契约字段可能不完整",
                                 "mitigation": "逐字段核对 result.json"})
    return m


def result_from_manifest(m):
    """由 manifest 组装 result.json：契约字段必在，未知字段按类型补值。"""
    known = {}
    for k in KNOWN_OUTPUT_FIELDS:
        if k in m:
            known[k] = m[k]
    known["case_id"] = m.get("case_id", "unknown")
    known["status"] = m.get("status", "partial")
    res = dict(known)
    # 回填 output_contract 声明的字段：内置字段用 manifest 值，其余补占位
    for name in m.get("contract_fields", []):
        if name in res:
            continue
        # 尽量按类型给出空值；类型名带 list/array 的给 []
        kind = ""
        for f in m.get("_contract_specs", []):
            if f.get("name") == name:
                kind = str(f.get("kind") or "")
                break
        res[name] = [] if ("list" in kind.lower() or "array" in kind.lower()) else None
        m.setdefault("uncertainty", []).append({
            "item": name,
            "reason": "output_contract 声明字段 %s 暂无内置提供者" % name,
            "impact": "该字段当前为占位值",
            "mitigation": "据材料填写并回写 manifest"})
    return res


# ---------------------------------------------------------------------------
# 材料抽取
# ---------------------------------------------------------------------------
def extract_pdf_text(pdf_path):
    """用 pdftotext 抽取 PDF 文本；返回 {page:int -> text} 与 note。"""
    exe = find_executable(["pdftotext"])
    if not exe:
        return {}, "pdftotext 不可用，需 OCR/pdftoppm"
    try:
        out = subprocess.run(
            [exe, "-layout", pdf_path, "-"],
            capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return {}, "pdftotext 失败: %s" % e
    text = out.stdout or ""
    pages = {}
    if "\f" in text:
        for i, chunk in enumerate(text.split("\f"), 1):
            pages[i] = chunk.strip()
    else:
        pages[1] = text.strip()
    if not any(v for v in pages.values()):
        return {}, "PDF 无文本层，需 OCR/pdftoppm"
    return pages, "pdftotext"


def build_extraction_report(input_dir, work_dir):
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_case_and_task(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, input_dir),
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0}
        if low.endswith(".pdf"):
            pages, note = extract_pdf_text(m)
            item["pdf"] = {"pages": list(pages.keys()), "note": note}
            item["text"] = pages
            if not pages:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
        elif low.endswith((".csv", ".tsv")):
            txt, enc = read_text(m)
            item["encoding"] = enc
            item["text"] = txt
        elif low.endswith((".txt", ".md", ".json")):
            txt, enc = read_text(m)
            item["encoding"] = enc
            item["text"] = txt
        elif low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff")):
            item["note"] = "位图草图，需视觉读取或 OCR"
        elif low.endswith((".xlsx", ".xls")):
            item["note"] = "二进制表格，需 openpyxl/xlrd 或转 CSV 后读取"
        report["materials"].append(item)
    save_json(os.path.join(work_dir, "extraction_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 确定性布局
# ---------------------------------------------------------------------------
def auto_layout(nodes, edges):
    """无坐标时做确定性分层布局：按入边层级水平分列，层内纵向均布。"""
    if not nodes:
        return nodes
    ids = [n.get("id") or ("n%d" % (i + 1)) for i, n in enumerate(nodes)]
    indeg = {i: 0 for i in ids}
    adj = {i: [] for i in ids}
    for e in edges:
        f, t = e.get("from"), e.get("to")
        if f in adj and t in adj:
            adj[f].append(t)
            indeg[t] += 1
    # 拓扑分层
    level = {}
    frontier = [i for i in ids if indeg[i] == 0] or ids[:1]
    for i in frontier:
        level[i] = 0
    changed = True
    while changed:
        changed = False
        for i in ids:
            if i in level:
                for t in adj[i]:
                    nl = level[i] + 1
                    if level.get(t, -1) < nl:
                        level[t] = nl
                        changed = True
    # 无入边的孤立节点统一放第 0 层
    for i in ids:
        level.setdefault(i, 0)
    layers = {}
    for i, l in level.items():
        layers.setdefault(l, []).append(i)
    for l in sorted(layers):
        layers[l].sort()
    max_w = max(layers)
    col_gap = 260.0
    row_gap = 90.0
    x0, y0 = 80.0, 70.0
    for i, node in enumerate(nodes):
        nid = ids[i]
        l = level[nid]
        rank = layers[l].index(nid)
        # 居中：把该列所有节点按该列最大行数居中
        max_rows = max(len(v) for v in layers.values())
        offset = (max_rows - len(layers[l])) * row_gap / 2.0
        node["x"] = x0 + l * col_gap
        node["y"] = y0 + offset + rank * row_gap
        node["id"] = nid
    return nodes


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------
def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def svg_attrs(d):
    out = []
    for k, v in d.items():
        if v is None or v == "":
            continue
        out.append('%s="%s"' % (k, xml_escape(v)))
    return " ".join(out)


NODE_SHAPES = {
    "rect": lambda x, y, w, h: (x, y, w, h, 0),
    "roundrect": lambda x, y, w, h: (x, y, w, h, min(12.0, h / 2)),
    "circle": lambda x, y, w, h: (x, y, w, h, 10 ** 9),
    "pill": lambda x, y, w, h: (x, y, w, h, h / 2),
}

DEFAULT_PALETTE = {
    "entity": "#dbeafe", "process": "#dcfce7", "output": "#fef9c3",
    "state": "#f3e8ff", "group": "#e5e7eb", "unknown": "#f8fafc",
}
DEFAULT_STROKE = "#1f2937"
KIND_EDGE_STYLE = {
    "activation": {"color": "#b91c1c", "head": "arrow", "dash": None},
    "inhibition": {"color": "#1d4ed8", "head": "bar", "dash": None},
    "containment": {"color": "#6b7280", "head": "none", "dash": None},
    "flow": {"color": "#374151", "head": "arrow", "dash": None},
    "causal": {"color": "#7c2d12", "head": "arrow", "dash": "6,3"},
    "timeline": {"color": "#374151", "head": "arrow", "dash": None},
    "mapping": {"color": "#0f766e", "head": "arrow", "dash": "2,3"},
    "parallel": {"color": "#6b7280", "head": "none", "dash": None},
    "default": {"color": "#374151", "head": "arrow", "dash": None},
}


def _edge_anchor(nx, ny, nw, nh, tx, ty):
    """从节点矩形边缘指向目标中心的最短出点。"""
    cx, cy = nx + nw / 2.0, ny + nh / 2.0
    if abs(tx - cx) < 1e-6:
        return (cx, ny + nh if ty > cy else ny)
    slope = (ty - cy) / (tx - cx)
    # 交左右边界
    if tx > cx:
        px = nx + nw
        py = cy + slope * (px - cx)
    else:
        px = nx
        py = cy + slope * (px - cx)
    if ny <= py <= ny + nh:
        return (px, py)
    # 交上下边界
    if ty > cy:
        py = ny + nh
    else:
        py = ny
    px = cx + (py - cy) / slope if slope else cx
    return (px, py)


def render_svg(spec, out_path):
    """把 figure_spec 渲染为分层可编辑 SVG（纯标准库，确定性）。"""
    if not isinstance(spec, dict):
        raise ValueError("figure_spec 必须是 JSON 对象")
    meta = spec.get("meta") or {}
    nodes = [dict(n) for n in (spec.get("nodes") or [])]
    edges = [dict(e) for e in (spec.get("edges") or [])]
    legends = list(spec.get("legends") or [])
    annotations = list(spec.get("annotations") or [])
    need_layout = any(n.get("x") is None or n.get("y") is None for n in nodes)
    if need_layout:
        nodes = auto_layout(nodes, edges)
    W = float(meta.get("width") or 1000)
    H = float(meta.get("height") or 700)
    bg = meta.get("background") or "#ffffff"
    title = meta.get("title") or ""
    font = meta.get("font_family") or "Arial, Helvetica, sans-serif"
    default_fs = float(meta.get("font_size") or 14)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%s" '
                 'height="%s" viewBox="0 0 %s %s" role="img">'
                 % (W, H, W, H))
    parts.append("<title>%s</title>" % xml_escape(title))
    parts.append("<defs>")
    parts.append('<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
                 'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                 '<path d="M0,0 L10,5 L0,10 z" fill="context-stroke"/></marker>')
    parts.append('<marker id="bar" viewBox="0 0 10 10" refX="8" refY="5" '
                 'markerWidth="8" markerHeight="8" orient="auto">'
                 '<path d="M2,1 L2,9" stroke="context-stroke" stroke-width="2.5"/></marker>')
    parts.append("</defs>")

    # 分层：background / edges / nodes / labels / legend / annotations
    parts.append('<g id="background" data-layer="background">')
    parts.append('<rect x="0" y="0" width="%s" height="%s" fill="%s"/>'
                 % (W, H, xml_escape(bg)))
    parts.append("</g>")

    node_by_id = {}
    for n in nodes:
        nid = n.get("id") or ("n%d" % (len(node_by_id) + 1))
        node_by_id[nid] = n
        n.setdefault("id", nid)

    parts.append('<g id="edges" data-layer="edges">')
    for e in edges:
        f = e.get("from")
        t = e.get("to")
        if f not in node_by_id or t not in node_by_id:
            continue
        a = node_by_id[f]
        b = node_by_id[t]
        x1, y1 = _edge_anchor(float(a["x"]), float(a["y"]),
                              float(a.get("w") or 120), float(a.get("h") or 44),
                              float(b["x"]), float(b["y"]))
        x2, y2 = _edge_anchor(float(b["x"]), float(b["y"]),
                              float(b.get("w") or 120), float(b.get("h") or 44),
                              float(a["x"]), float(a["y"]))
        kind = e.get("kind") or "default"
        st = KIND_EDGE_STYLE.get(kind, KIND_EDGE_STYLE["default"])
        color = e.get("color") or st["color"]
        dash = e.get("dash") or st["dash"]
        head = e.get("head") or st["head"]
        marker = ""
        if head == "arrow":
            marker = 'marker-end="url(#arrow)"'
        elif head == "bar":
            marker = 'marker-end="url(#bar)"'
        dash_attr = 'stroke-dasharray="%s"' % dash if dash else ""
        attrs = {
            "id": e.get("id") or ("e%d" % (len(parts))),
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "stroke": color, "stroke-width": e.get("stroke_width") or 2,
            "fill": "none", "stroke-linecap": "round",
            "data-kind": kind,
            "data-evidence-id": e.get("evidence_id"),
            "data-source-ref": e.get("source_ref"),
        }
        line = ('<line %s %s %s/>' % (svg_attrs(attrs), dash_attr, marker)).strip()
        parts.append("  " + line)
        if e.get("label"):
            lx, ly = (x1 + x2) / 2.0, (y1 + y2) / 2.0 - 6
            parts.append('  <text x="%s" y="%s" text-anchor="middle" '
                         'font-size="%s" fill="%s" font-family="%s">%s</text>'
                         % (lx, ly, e.get("label_size") or default_fs - 2,
                            xml_escape(color), xml_escape(font),
                            xml_escape(e["label"])))
    parts.append("</g>")

    parts.append('<g id="nodes" data-layer="nodes">')
    for n in nodes:
        x = float(n["x"])
        y = float(n["y"])
        w = float(n.get("w") or 120)
        h = float(n.get("h") or 44)
        shape = n.get("shape") or "roundrect"
        if shape not in NODE_SHAPES:
            shape = "roundrect"
        kind = n.get("kind") or "unknown"
        fill = n.get("fill") or DEFAULT_PALETTE.get(kind, DEFAULT_PALETTE["unknown"])
        stroke = n.get("stroke") or DEFAULT_STROKE
        sw = n.get("stroke_width") or 1.5
        attrs = {
            "id": n["id"], "fill": fill, "stroke": stroke,
            "stroke-width": sw, "data-kind": kind,
            "data-evidence-id": n.get("evidence_id"),
            "data-source-ref": n.get("source_ref"),
        }
        if shape == "circle":
            parts.append('  <ellipse %s cx="%s" cy="%s" rx="%s" ry="%s"/>'
                         % (svg_attrs(attrs), x + w / 2, y + h / 2, w / 2, h / 2))
        else:
            rx, ry, rw, rh, r = NODE_SHAPES[shape](x, y, w, h)
            r = min(r, rw / 2, rh / 2)
            parts.append('  <rect %s x="%s" y="%s" width="%s" height="%s" rx="%s"/>'
                         % (svg_attrs(attrs), rx, ry, rw, rh, r))
    parts.append("</g>")

    parts.append('<g id="labels" data-layer="labels">')
    for n in nodes:
        x = float(n["x"])
        y = float(n["y"])
        w = float(n.get("w") or 120)
        h = float(n.get("h") or 44)
        label = n.get("label") or n.get("id") or ""
        fs = n.get("font_size") or default_fs
        parts.append('  <text x="%s" y="%s" text-anchor="middle" '
                     'dominant-baseline="central" font-size="%s" '
                     'font-family="%s" fill="%s">%s</text>'
                     % (x + w / 2, y + h / 2, fs, xml_escape(font),
                        xml_escape(n.get("text_color") or "#111827"),
                        xml_escape(label)))
    parts.append("</g>")

    if legends:
        parts.append('<g id="legend" data-layer="legend">')
        parts.extend(_render_legend(legends, W, font, default_fs))
        parts.append("</g>")
    if annotations:
        parts.append('<g id="annotations" data-layer="annotations">')
        parts.extend(_render_annotations(annotations, font, default_fs))
        parts.append("</g>")

    parts.append("</svg>")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return out_path


def _render_legend(legends, W, font, fs):
    """数据表驱动的图例：每个 legend 项与 entities 同源。"""
    out = []
    # 默认把图例横排放在右上角
    n = len(legends)
    total_w = 0.0
    items = []
    for lg in legends:
        label = lg.get("label") or lg.get("text") or ""
        color = lg.get("color") or lg.get("fill") or "#9ca3af"
        w = max(60.0, 18.0 + len(str(label)) * (float(lg.get("font_size") or fs) * 0.62))
        items.append((label, color, w))
        total_w += w + 24
    x = max(20.0, W - total_w - 20)
    y = 20.0
    h = 26.0
    cx = x
    for label, color, w in items:
        out.append('  <rect x="%s" y="%s" width="18" height="18" rx="3" fill="%s" '
                   'stroke="%s" stroke-width="1"/>'
                   % (cx, y, xml_escape(color), xml_escape(DEFAULT_STROKE)))
        out.append('  <text x="%s" y="%s" font-size="%s" font-family="%s" '
                   'fill="#111827">%s</text>'
                   % (cx + 22, y + 14, fs - 1, xml_escape(font),
                      xml_escape(label)))
        cx += w + 24
    return out


def _render_annotations(annotations, font, fs):
    out = []
    for a in annotations:
        x = float(a.get("x") or 0)
        y = float(a.get("y") or 0)
        text = a.get("text") or a.get("label") or ""
        size = float(a.get("font_size") or fs - 1)
        anchor = a.get("anchor") or "start"
        out.append('  <text x="%s" y="%s" text-anchor="%s" font-size="%s" '
                   'font-family="%s" fill="%s">%s</text>'
                   % (x, y, xml_escape(anchor), size, xml_escape(font),
                      xml_escape(a.get("color") or "#374151"), xml_escape(text)))
    return out


def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        ns = {"s": "http://www.w3.org/2000/svg"}
        nodes = (root.findall(".//s:g[@id='nodes']/s:rect", ns)
                 + root.findall(".//s:g[@id='nodes']/s:ellipse", ns))
        edges = root.findall(".//s:g[@id='edges']/s:line", ns)
        labels = root.findall(".//s:g[@id='labels']/s:text", ns)
        evid = root.findall(".//*[@data-evidence-id]", ns)
        return {"nodes": len(nodes), "edges": len(edges), "labels": len(labels),
                "evidence_links": len(evid)}
    except (ET.ParseError, OSError) as e:
        return {"parse_error": str(e)}


# ---------------------------------------------------------------------------
# PNG 导出（多后端外部渲染器）
# ---------------------------------------------------------------------------
def _png_size(path):
    """读 PNG IHDR 得到 (width, height)。"""
    with open(path, "rb") as f:
        sig = f.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            return None
        _len = f.read(4)
        _typ = f.read(4)
        if _typ != b"IHDR":
            return None
        w, h = struct.unpack(">II", f.read(8))
        return int(w), int(h)


def _try_rasterize(svg_path, out_dir):
    """依序尝试外部渲染器；成功返回 (png_path, tool)。"""
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png = os.path.join(out_dir, base + ".png")
    tools = [
        ("rsvg-convert", lambda e: [e, "-w", "1600", "-h", "1000", "-b",
                                    "#ffffff", "-o", png, svg_path]),
        ("cairosvg", lambda e: [sys.executable, "-c",
                                "import cairosvg,sys;"
                                "cairosvg.svg2png(url=sys.argv[1],write_to=sys.argv[2],"
                                "output_width=1600,output_height=1000,background_color='white')",
                                svg_path, png]),
        ("inkscape", lambda e: [e, svg_path, "--export-type=png",
                                "--export-filename=" + png,
                                "--export-width=1600", "--export-height=1000",
                                "--export-background=#ffffff"]),
        ("magick", lambda e: [e, "-background", "white", "-density", "300",
                              svg_path, "-resize", "1600x1000", png]),
        ("convert", lambda e: [e, "-background", "white", "-density", "300",
                               svg_path, "-resize", "1600x1000", png]),
    ]
    errors = []
    for name, cmd_fn in tools:
        exe = find_executable([name])
        if not exe:
            errors.append("%s: not found" % name)
            continue
        cmd = cmd_fn(exe)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=120, encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired) as e:
            errors.append("%s: %s" % (name, e))
            continue
        if os.path.exists(png) and _png_size(png):
            return png, name
        errors.append("%s: exit=%s %s" % (name, r.returncode,
                                          (r.stderr or "")[:200]))
    return None, "; ".join(errors)


# ---------------------------------------------------------------------------
# PDF 导出（优先 PNG 栅格回退，纯标准库写 PDF；否则矢量后端）
# ---------------------------------------------------------------------------
def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _decode_png_rgb(path):
    """解码 8-bit 非隔行 PNG（color type 0/2/4/6）为原始 RGB。"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not png")
    pos = 8
    width = height = bit_depth = color_type = None
    idat = b""
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(
                ">IIBB", chunk[:10])
        elif typ == b"IDAT":
            idat += chunk
        elif typ == b"IEND":
            break
        pos += 12 + ln
    if width is None or bit_depth != 8 or color_type not in (0, 2, 4, 6):
        raise ValueError("unsupported png: bit=%s color=%s"
                         % (bit_depth, color_type))
    raw = zlib.decompress(idat)
    ch = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    stride = width * ch
    out = bytearray(width * height * 3)
    prev = bytearray(stride)
    rp = 0
    for y in range(height):
        ft = raw[rp]
        rp += 1
        line = bytearray(raw[rp:rp + stride])
        rp += stride
        for i in range(stride):
            a = line[i - ch] if i >= ch else 0
            b = prev[i]
            c = prev[i - ch] if i >= ch else 0
            if ft == 1:
                line[i] = (line[i] + a) & 0xFF
            elif ft == 2:
                line[i] = (line[i] + b) & 0xFF
            elif ft == 3:
                line[i] = (line[i] + ((a + b) >> 1)) & 0xFF
            elif ft == 4:
                line[i] = (line[i] + _paeth(a, b, c)) & 0xFF
        prev = line
        row = y * width * 3
        for x in range(width):
            if color_type == 0:
                v = line[x]
                out[row + 3 * x] = out[row + 3 * x + 1] = out[row + 3 * x + 2] = v
            elif color_type == 2:
                out[row + 3 * x] = line[3 * x]
                out[row + 3 * x + 1] = line[3 * x + 1]
                out[row + 3 * x + 2] = line[3 * x + 2]
            else:  # 4 (gray+alpha) / 6 (rgba)：alpha 合成到白底
                if color_type == 4:
                    r = g = b = line[2 * x]
                    a = line[2 * x + 1]
                else:
                    r, g, b, a = line[4 * x:4 * x + 4]
                a = a / 255.0
                out[row + 3 * x] = int(r * a + 255 * (1 - a))
                out[row + 3 * x + 1] = int(g * a + 255 * (1 - a))
                out[row + 3 * x + 2] = int(b * a + 255 * (1 - a))
    return width, height, bytes(out)


def _write_raster_pdf(png_path, pdf_path):
    """把 PNG 栅格封装成单页 PDF（纯标准库，FlateDecode 无损嵌入）。"""
    width, height, rgb = _decode_png_rgb(png_path)
    compressed = zlib.compress(rgb, 6)
    objects = []

    def add(obj_body):
        objects.append(obj_body)
        return len(objects)

    # 对象 1..6
    add("<< /Type /Catalog /Pages 2 0 R >>")
    add("<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
        "/Resources << /XObject << /Im0 5 0 R >> /ProcSet [/PDF /ImageC] >> "
        "/Contents 4 0 R >>" % (width, height))
    stream = ("q\n%d 0 0 %d 0 0 cm\n/Im0 Do\nQ\n" % (width, height)).encode("latin-1")
    add("<< /Length %d >>\nstream\n%s\nendstream" % (len(stream),
                                                     stream.decode("latin-1")))
    add("<< /Type /XObject /Subtype /Image /Width %d /Height %d "
        "/ColorSpace /DeviceRGB /BitsPerComponent 8 "
        "/Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream"
        % (width, height, len(compressed), compressed.decode("latin-1")))

    out = bytearray()
    out += b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    offsets = [0]
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % i).encode("latin-1")
        out += body.encode("latin-1")
        out += b"\nendobj\n"
    xref_pos = len(out)
    out += ("xref\n0 %d\n" % (len(objects) + 1)).encode("latin-1")
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += ("%010d 00000 n \n" % off).encode("latin-1")
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref_pos)).encode("latin-1")
    with open(pdf_path, "wb") as f:
        f.write(out)


def _try_vector_pdf(svg_path, out_dir):
    base = os.path.splitext(os.path.basename(svg_path))[0]
    pdf = os.path.join(out_dir, base + ".pdf")
    tools = [
        ("rsvg-convert", lambda e: [e, "-f", "pdf", "-o", pdf, svg_path]),
        ("cairosvg", lambda e: [sys.executable, "-c",
                                "import cairosvg,sys;"
                                "cairosvg.svg2pdf(url=sys.argv[1],write_to=sys.argv[2])",
                                svg_path, pdf]),
        ("inkscape", lambda e: [e, svg_path, "--export-type=pdf",
                                "--export-filename=" + pdf]),
    ]
    errors = []
    for name, cmd_fn in tools:
        exe = find_executable([name])
        if not exe:
            errors.append("%s: not found" % name)
            continue
        try:
            r = subprocess.run(cmd_fn(exe), capture_output=True, text=True,
                               timeout=120, encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired) as e:
            errors.append("%s: %s" % (name, e))
            continue
        if os.path.exists(pdf) and os.path.getsize(pdf) > 8:
            with open(pdf, "rb") as f:
                if f.read(5) == b"%PDF-":
                    return pdf, name
        errors.append("%s: exit=%s" % (name, r.returncode))
    return None, "; ".join(errors)


def export_svg(svg_path, out_dir, work_dir):
    """SVG -> PNG/PDF，返回记录列表（诚实记录成功/失败与工具）。"""
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")

    # PNG
    png_path, png_tool = _try_rasterize(svg_path, out_dir)
    if png_path and _png_size(png_path):
        w, h = _png_size(png_path)
        records.append({"path": base + ".png", "format": "png",
                        "width_px": w, "height_px": h, "dpi": 300,
                        "color_space": "RGB", "font_check": "rasterized",
                        "tool": png_tool, "note": ""})
    else:
        records.append({"path": base + ".png", "format": "png",
                        "width_px": None, "height_px": None, "dpi": None,
                        "color_space": None, "font_check": None,
                        "tool": None, "status": "failed",
                        "reason": png_tool or "无可用渲染器",
                        "note": "保留 SVG 源文件，PNG 未生成"})

    # PDF：优先用 PNG 做栅格回退（保真 CJK），否则矢量后端
    pdf_record = None
    if png_path:
        try:
            _write_raster_pdf(png_path, pdf)
            pdf_record = {"path": base + ".pdf", "format": "pdf",
                          "width_px": _png_size(png_path)[0] if _png_size(png_path) else None,
                          "height_px": _png_size(png_path)[1] if _png_size(png_path) else None,
                          "color_space": "RGB", "font_check": "rasterized",
                          "tool": "stdlib-raster-wrap", "note": "PNG 栅格封装，保真文字"}
        except (ValueError, OSError, zlib.error) as e:
            pdf_record = None
    if pdf_record is None:
        pdf_path2, pdf_tool = _try_vector_pdf(svg_path, out_dir)
        if pdf_path2:
            pdf_record = {"path": base + ".pdf", "format": "pdf",
                          "width_px": None, "height_px": None,
                          "color_space": "RGB", "font_check": "vector",
                          "tool": pdf_tool, "note": "矢量后端导出"}
    if pdf_record is None:
        pdf_record = {"path": base + ".pdf", "format": "pdf",
                      "status": "failed", "reason": "无 PNG 且无矢量渲染器",
                      "note": "保留 SVG 源文件，PDF 未生成"}
    records.append(pdf_record)
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# ---------------------------------------------------------------------------
# 校验与收尾
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir, case_path=None):
    issues = []
    warnings = []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不存在或不可解析"], []
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], []
    if "case_id" not in res or not res.get("case_id"):
        issues.append("缺少 case_id")
    if "status" not in res:
        issues.append("缺少 status")
    for item in res.get("evidence_map", []):
        if not item.get("id"):
            issues.append("evidence_map 存在缺 id 的条目")
        if not item.get("quote"):
            issues.append("evidence_map 条目 %s 缺逐字 quote"
                          % (item.get("id") or "?"))
        if not item.get("locator"):
            issues.append("evidence_map 条目 %s 缺 locator"
                          % (item.get("id") or "?"))
        if item.get("status") not in EVIDENCE_STATUSES:
            warnings.append("evidence_map 条目 %s 状态非法: %s"
                            % (item.get("id"), item.get("status")))
    for p in res.get("provenance", []):
        if not p.get("element"):
            issues.append("provenance 存在缺 element 的条目")
        if not p.get("evidence_id") and not p.get("source_ref"):
            warnings.append("provenance 条目 %s 缺证据互指"
                            % (p.get("element") or "?"))
    for f in res.get("editable_source_files", []):
        fp = os.path.join(output_dir, f.get("path", ""))
        if not f.get("path"):
            issues.append("editable_source_files 存在缺 path 的条目")
        elif not os.path.exists(fp):
            issues.append("editable_source_files 引用的文件不存在: %s" % f["path"])
        else:
            try:
                ET.parse(fp)
            except (ET.ParseError, OSError):
                issues.append("editable_source_files 的 SVG 不可解析: %s" % f["path"])
    for f in res.get("export_files", []):
        if f.get("status") == "failed":
            warnings.append("export_files 存在失败记录: %s (%s)"
                            % (f.get("path"), f.get("reason")))
            continue
        fp = os.path.join(output_dir, f.get("path", ""))
        if not f.get("path"):
            issues.append("export_files 存在缺 path 的条目")
        elif not os.path.exists(fp):
            issues.append("export_files 引用的文件不存在: %s" % f["path"])
    # 契约字段核对
    contract_names = set()
    if case_path:
        case = load_json(case_path)
        if isinstance(case, dict):
            fields, _ = parse_output_contract(case)
            contract_names = {f["name"] for f in fields}
    for name in contract_names:
        if name not in res:
            issues.append("output_contract 字段缺失: %s" % name)
    return issues, warnings


def finalize(result_path, manifest_path):
    m = load_json(manifest_path)
    if m is None:
        print("finalize: manifest 不可解析，终止")
        return None
    m["change_log"].append({"time": now_iso(), "action": "finalize",
                            "detail": "合并 manifest 到 result.json"})
    res = result_from_manifest(m)
    # 保存时剥离内部字段
    res.pop("contract_fields", None)
    save_json(result_path, res)
    return res


# ---------------------------------------------------------------------------
# 自检辅助
# ---------------------------------------------------------------------------
def run_pipeline(input_dir, out_dir, work_dir):
    """供 selftest 调用的完整管线（确定性、无网络）。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    case = load_json(case_path) if case_path else None
    summary = scan_case_and_task(case_path, task_path)
    fields, cw = parse_output_contract(case or {})
    m = make_manifest(case, summary, fields, cw)
    m["_contract_specs"] = fields
    if materials:
        build_extraction_report(input_dir, work_dir)
    save_json(os.path.join(work_dir, "manifest.json"), m)
    save_json(os.path.join(out_dir, "result.json"), result_from_manifest(m))
    spec = m["figure_spec"]
    if spec.get("nodes"):
        svg = os.path.join(out_dir, "figure.svg")
        render_svg(spec, svg)
        m["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        m["editable_source_files"] = [
            {"path": "figure.svg", "kind": "svg", "layers": True,
             "editable_text": True, "note": ""}]
        records = export_svg(svg, out_dir, work_dir)
        m["export_files"] = records
    save_json(os.path.join(work_dir, "manifest.json"), m)
    finalize(os.path.join(out_dir, "result.json"),
             os.path.join(work_dir, "manifest.json"))
    return os.path.join(out_dir, "result.json")
