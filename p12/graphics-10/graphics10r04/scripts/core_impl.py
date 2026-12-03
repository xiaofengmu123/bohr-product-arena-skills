#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-export-check 的实现层。

仅依赖 Python 标准库。外部渲染器（rsvg-convert / inkscape / magick / convert /
libreoffice / pdftotext）经 subprocess 按可用性探测调用；全部缺失时退回纯标准库
栅格化与向量 PDF 写出，保证在任何只有 Python 的机器上都能真实产出可打开文件，
并在导出记录中如实标注降级（text/font 处理方式、退化原因），绝不伪造渲染质量。
"""
import json
import math
import os
import re
import shutil
import struct
import subprocess
import zlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SKILL_NAME = "sci-figure-export-check"
SKILL_VERSION = "1.0.0"

ALLOWED_STATUS = ("complete", "partial", "insufficient_evidence",
                  "input_error", "failed")

MATERIAL_EXTS = (".pdf", ".txt", ".md", ".csv", ".tsv", ".json",
                 ".png", ".jpg", ".jpeg", ".svg", ".yaml", ".yml",
                 ".xlsx", ".docx")

RELATION_STYLES = {
    "activates": {"arrow": "triangle", "color": "#16a34a", "label": "activates"},
    "inhibits": {"arrow": "bar", "color": "#dc2626", "label": "inhibits"},
    "inhibition": {"arrow": "bar", "color": "#dc2626", "label": "inhibits"},
    "contains": {"arrow": "none", "color": "#64748b", "label": "contains"},
    "binds": {"arrow": "none", "color": "#7c3aed", "label": "binds"},
    "part_of": {"arrow": "none", "color": "#64748b", "label": "part of"},
    "upstream": {"arrow": "triangle", "color": "#0ea5e9", "label": "upstream of"},
    "downstream": {"arrow": "triangle", "color": "#0ea5e9", "label": "downstream of"},
    "causal": {"arrow": "triangle", "color": "#ea580c", "label": "causes"},
    "temporal": {"arrow": "triangle", "color": "#0d9488", "label": "then"},
    "maps": {"arrow": "triangle", "color": "#a855f7", "label": "maps to"},
    "maps_to": {"arrow": "triangle", "color": "#a855f7", "label": "maps to"},
}


# --------------------------------------------------------------------------- #
# 基础 IO（容错 BOM / 坏编码 / 坏 JSON）
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path):
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path):
    """返回 (对象或 None, 错误字符串或 None)。"""
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        text = data.decode("utf-8", errors="replace")
        return json.loads(text), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


# --------------------------------------------------------------------------- #
# 输入发现与输出契约解析
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """返回 (case_path, task_path, materials, warnings)。"""
    case_path = None
    task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("input directory missing: %s" % input_dir)
        return None, None, [], warnings
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in ("output", "work", ".git")]
        for name in files:
            p = os.path.join(root, name)
            low = name.lower()
            if low == "case.json" and case_path is None:
                case_path = p
            elif low == "task.md" and task_path is None:
                task_path = p
            elif low.endswith(MATERIAL_EXTS) and low != "result.json":
                materials.append(p)
    materials.sort()
    return case_path, task_path, materials, warnings


def normalize_spec(v):
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        return {"type": v, "required": False}
    return {"type": "string", "required": False}


def normalize_fields(fields):
    out = {}
    if isinstance(fields, dict):
        for k, v in fields.items():
            out[str(k)] = normalize_spec(v)
    elif isinstance(fields, (list, tuple)):
        for item in fields:
            if isinstance(item, str):
                out[item] = {"type": "string", "required": False}
            elif isinstance(item, dict):
                name = (item.get("name") or item.get("key")
                        or item.get("field") or item.get("id"))
                if name:
                    out[str(name)] = normalize_spec(item)
    return out


def extract_output_contract(case):
    """把 case.json 里的 output_contract 规范化为 {字段名: spec}。绝不抛异常。"""
    if not isinstance(case, dict):
        return {}
    oc = (case.get("output_contract") or case.get("outputContract")
          or case.get("output") or case.get("outputs"))
    if isinstance(oc, dict):
        if "properties" in oc and isinstance(oc["properties"], dict):
            return normalize_fields(oc["properties"])
        if "fields" in oc:
            return normalize_fields(oc["fields"])
        return normalize_fields(oc)
    if isinstance(oc, (list, tuple)):
        return normalize_fields(oc)
    return {}


def default_for(spec):
    t = str((spec or {}).get("type") or "string").lower()
    if "array" in t or "list" in t:
        return []
    if "object" in t or "dict" in t:
        return {}
    if "number" in t or "float" in t or "int" in t or "integer" in t:
        return None
    if "bool" in t:
        return False
    return ""


def case_identity(case):
    if not isinstance(case, dict):
        return "unknown", []
    cid = (case.get("case_id") or case.get("id") or case.get("caseId")
           or case.get("challenge_id") or "unknown")
    return str(cid), sorted(str(k) for k in case.keys())


def make_skeleton(case, contract, now):
    case_id, case_keys = case_identity(case)
    res = {}
    for name, spec in (contract or {}).items():
        res[name] = default_for(spec)
    res.update({
        "case_id": case_id,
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
        "change_log": [{"time": now, "action": "scaffold",
                        "detail": "wrote legal partial skeleton before analysis"}],
        "runtime": {"started_at": now, "case_keys": case_keys,
                    "contract_fields": list((contract or {}).keys()),
                    "skill": SKILL_NAME, "version": SKILL_VERSION},
    })
    return res


# --------------------------------------------------------------------------- #
# PDF 文本抽取（pdftotext 优先，缺失时退回朴素流正则）
# --------------------------------------------------------------------------- #
def decode_pdf_string(b):
    b = b.strip()
    if b.startswith(b"(") and b.endswith(b")"):
        b = b[1:-1]
    out = bytearray()
    i = 0
    n = len(b)
    while i < n:
        c = b[i]
        if c == 0x5C and i + 1 < n:  # backslash
            nxt = b[i + 1]
            if nxt in (0x28, 0x29, 0x5C):
                out.append(nxt)
                i += 2
                continue
            if nxt == ord("n"):
                out.append(10)
                i += 2
                continue
            if nxt == ord("r"):
                out.append(13)
                i += 2
                continue
            if nxt == ord("t"):
                out.append(9)
                i += 2
                continue
            j = i + 1
            while j < n and j < i + 4 and 48 <= b[j] <= 55:
                j += 1
            if j > i + 1:
                out.append(int(b[i + 1:j], 8) & 0xFF)
                i = j
                continue
            out.append(nxt)
            i += 2
            continue
        out.append(c)
        i += 1
    return bytes(out).decode("latin-1", errors="replace")


def naive_pdf_text(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        return {}, "read failed: %s" % e
    runs = []
    for m in re.finditer(rb"\((?:[^()\\]|\\.)*\)\s*Tj", data):
        s = m.group(0)
        runs.append(decode_pdf_string(s[:s.rfind(b"Tj")]))
    for m in re.finditer(rb"\[((?:[^\[\]\\]|\\.)*)\]\s*TJ", data):
        inner = m.group(1)
        for sm in re.finditer(rb"\((?:[^()\\]|\\.)*\)", inner):
            runs.append(decode_pdf_string(sm.group(0)))
    if runs:
        return {1: " ".join(runs)}, "raw stream regex (no pdftotext)"
    return {}, "no extractable text"


def extract_pdf_text(path, work_dir):
    pages = {}
    note = ""
    try:
        out_txt = os.path.join(work_dir, os.path.basename(path) + ".txt")
        r = subprocess.run(["pdftotext", "-layout", path, out_txt],
                           capture_output=True, timeout=180)
        if r.returncode == 0 and os.path.exists(out_txt):
            text = read_text(out_txt)
            for i, part in enumerate(text.split("\f"), 1):
                if part.strip():
                    pages[i] = part
            if pages:
                note = "pdftotext -layout"
    except Exception as e:  # noqa: BLE001
        note = "pdftotext unavailable: %s" % e
    if not pages:
        pages, note = naive_pdf_text(path)
    if not pages:
        note = "no extractable text layer (%s); OCR required" % note
    return pages, note


# --------------------------------------------------------------------------- #
# SVG 渲染（数据驱动、分层、可编辑文本、证据互指）
# --------------------------------------------------------------------------- #
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def render_entity(e):
    eid = _esc(e.get("id", ""))
    kind = _esc(e.get("kind", "entity"))
    x = _f(e.get("x"))
    y = _f(e.get("y"))
    w = _f(e.get("w"), 160)
    h = _f(e.get("h"), 60)
    rx = _f(e.get("rx"), 8)
    fill = _esc(e.get("fill", "#dbeafe"))
    stroke = _esc(e.get("stroke", "#1e40af"))
    label = _esc(e.get("label", ""))
    size = int(_f(e.get("text_size"), 18))
    ev = _esc(e.get("evidence_id", ""))
    src = _esc(e.get("source_ref", ""))
    cx, cy = x + w / 2.0, y + h / 2.0
    return (
        '<g data-id="%s" data-kind="%s" data-evidence-id="%s" data-source-ref="%s">\n'
        '  <rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f" '
        'fill="%s" stroke="%s" stroke-width="2"/>\n'
        '  <text x="%.1f" y="%.1f" font-size="%d" text-anchor="middle" '
        'dominant-baseline="middle" fill="#111827" font-family="Arial, sans-serif">%s</text>\n'
        '</g>' % (eid, kind, ev, src, x, y, w, h, rx, fill, stroke,
                 cx, cy, size, label))


def render_label(l):
    lid = _esc(l.get("id", ""))
    ev = _esc(l.get("evidence_id", ""))
    src = _esc(l.get("source_ref", ""))
    x = _f(l.get("x"))
    y = _f(l.get("y"))
    text = _esc(l.get("text", ""))
    size = int(_f(l.get("size"), 16))
    anchor = _esc(l.get("anchor", "start"))
    color = _esc(l.get("color", "#111827"))
    return (
        '<g data-id="%s" data-kind="label" data-evidence-id="%s" data-source-ref="%s">\n'
        '  <text x="%.1f" y="%.1f" font-size="%d" text-anchor="%s" fill="%s" '
        'font-family="Arial, sans-serif">%s</text>\n</g>'
        % (lid, ev, src, x, y, size, anchor, color, text))


def render_relation(r, entity_index):
    a = entity_index.get(str(r.get("from", "")))
    b = entity_index.get(str(r.get("to", "")))
    rid = _esc(r.get("id", ""))
    ev = _esc(r.get("evidence_id", ""))
    src = _esc(r.get("source_ref", ""))
    rtype = str(r.get("type", "maps")).lower()
    style = RELATION_STYLES.get(rtype, RELATION_STYLES["maps"])
    color = _esc(r.get("color") or style["color"])
    label = _esc(r.get("label") or style["label"])
    if a is None or b is None:
        return ('<!-- relation %s missing endpoint: from=%s to=%s -->'
                % (rid, r.get("from"), r.get("to")))
    x1 = _f(a.get("x")) + _f(a.get("w"), 160) / 2.0
    y1 = _f(a.get("y")) + _f(a.get("h"), 60) / 2.0
    x2 = _f(b.get("x")) + _f(b.get("w"), 160) / 2.0
    y2 = _f(b.get("y")) + _f(b.get("h"), 60) / 2.0
    out = ['<g data-id="%s" data-relation-type="%s" data-evidence-id="%s" '
           'data-source-ref="%s">' % (rid, rtype, ev, src)]
    out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
               'stroke-width="3" fill="none"/>' % (x1, y1, x2, y2, color))
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length > 1e-6:
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        if style["arrow"] == "triangle":
            tip = (x2, y2)
            base = (x2 - ux * 16, y2 - uy * 16)
            w = 7
            out.append('<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s"/>'
                       % (tip[0], tip[1], base[0] + px * w, base[1] + py * w,
                          base[0] - px * w, base[1] - py * w, color))
        elif style["arrow"] == "bar":
            bx, by = x2 - ux * 8, y2 - uy * 8
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                       'stroke="%s" stroke-width="5"/>'
                       % (bx + px * 8, by + py * 8, bx - px * 8, by - py * 8, color))
    if label:
        out.append('<text x="%.1f" y="%.1f" font-size="14" text-anchor="middle" '
                   'fill="#374151" font-family="Arial, sans-serif">%s</text>'
                   % ((x1 + x2) / 2.0, (y1 + y2) / 2.0 - 10, label))
    out.append('</g>')
    return "\n".join(out)


def render_legend_item(lg):
    lid = _esc(lg.get("id", ""))
    ev = _esc(lg.get("evidence_id", ""))
    src = _esc(lg.get("source_ref", ""))
    x = _f(lg.get("x"))
    y = _f(lg.get("y"))
    label = _esc(lg.get("label", ""))
    symbol = str(lg.get("symbol", "box")).lower()
    color = _esc(lg.get("color", "#16a34a"))
    size = int(_f(lg.get("size"), 14))
    out = ['<g data-id="%s" data-kind="legend-item" data-evidence-id="%s" '
           'data-source-ref="%s">' % (lid, ev, src)]
    if symbol == "arrow":
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                   'stroke-width="3"/>' % (x, y, x + 24, y, color))
        out.append('<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s"/>'
                   % (x + 24, y, x + 16, y - 5, x + 16, y + 5, color))
    elif symbol == "bar":
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                   'stroke-width="3"/>' % (x, y, x + 24, y, color))
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                   'stroke-width="5"/>' % (x + 24, y - 5, x + 24, y + 5, color))
    else:
        out.append('<rect x="%.1f" y="%.1f" width="20" height="12" fill="%s" '
                   'stroke="#111827" stroke-width="1"/>' % (x, y - 6, color))
    out.append('<text x="%.1f" y="%.1f" font-size="%d" text-anchor="start" '
               'fill="#111827" font-family="Arial, sans-serif">%s</text>'
               % (x + 30, y + 4, size, label))
    out.append('</g>')
    return "\n".join(out)


def render_svg(spec, out_path):
    if not isinstance(spec, dict):
        raise ValueError("spec must be a dict")
    meta = spec.get("meta") or {}
    W = int(_f(meta.get("width"), 1600))
    H = int(_f(meta.get("height"), 1000))
    dpi = int(_f(meta.get("dpi"), 300))
    title = str(meta.get("title") or "scientific figure")
    bg = str(meta.get("background") or "#ffffff")
    entity_index = {str(e.get("id")): e for e in (spec.get("entities") or [])}
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" data-dpi="%d" role="img">' % (W, H, W, H, dpi),
        '<title>%s</title>' % _esc(title),
        '<desc>Data-driven editable SVG produced by %s %s</desc>'
        % (SKILL_NAME, SKILL_VERSION),
        '<g id="layer-background" data-layer="background">',
        '  <rect x="0" y="0" width="%d" height="%d" fill="%s"/>' % (W, H, _esc(bg)),
        '</g>',
        '<g id="layer-relations" data-layer="relations">',
    ]
    parts += [render_relation(r, entity_index) for r in (spec.get("relations") or [])]
    parts.append('</g>')
    parts.append('<g id="layer-entities" data-layer="entities">')
    parts += [render_entity(e) for e in (spec.get("entities") or [])]
    parts.append('</g>')
    parts.append('<g id="layer-labels" data-layer="labels">')
    parts += [render_label(l) for l in (spec.get("labels") or [])]
    parts.append('</g>')
    parts.append('<g id="layer-legend" data-layer="legend">')
    parts += [render_legend_item(lg) for lg in (spec.get("legend") or [])]
    parts.append('</g>')
    parts.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception as e:  # noqa: BLE001
        return {"valid": False, "reason": str(e)}
    tags, layers = {}, []
    text_count = 0
    ev_count = 0
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        tags[tag] = tags.get(tag, 0) + 1
        if tag == "text":
            text_count += 1
        if el.get("data-layer"):
            layers.append(el.get("data-layer"))
        if el.get("data-evidence-id"):
            ev_count += 1
    return {"valid": True, "width": root.get("width"), "height": root.get("height"),
            "viewBox": root.get("viewBox"), "tags": tags,
            "layers": sorted(set(layers)), "text_nodes": text_count,
            "evidence_linked_elements": ev_count}


# --------------------------------------------------------------------------- #
# 文件探针（PNG / PDF / SVG 的可打开性与导出参数测量）
# --------------------------------------------------------------------------- #
def png_probe(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        return {"format": "png", "valid": False, "reason": str(e)}
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"format": "png", "valid": False, "reason": "bad PNG signature"}
    info = {"format": "png", "valid": True, "chunks": []}
    i = 8
    while i + 8 <= len(data):
        (length,) = struct.unpack(">I", data[i:i + 4])
        tag = data[i + 4:i + 8]
        payload = data[i + 8:i + 8 + length]
        info["chunks"].append(tag.decode("latin-1", "replace"))
        if tag == b"IHDR" and len(payload) >= 10:
            w, h, bitd, colortype = struct.unpack(">IIBB", payload[:10])
            info["width_px"] = w
            info["height_px"] = h
            info["bit_depth"] = bitd
            info["color_space"] = {0: "Gray", 2: "RGB", 3: "Palette",
                                   4: "Gray+Alpha", 6: "RGBA"}.get(colortype, str(colortype))
        elif tag == b"pHYs" and len(payload) >= 9:
            xppm, yppm, unit = struct.unpack(">IIB", payload)
            if unit == 1:
                info["dpi"] = round(xppm * 0.0254)
                info["dpi_x"] = round(xppm * 0.0254)
                info["dpi_y"] = round(yppm * 0.0254)
        i += 12 + length
    return info


def pdf_probe(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        return {"format": "pdf", "valid": False, "reason": str(e)}
    if not data.startswith(b"%PDF-"):
        return {"format": "pdf", "valid": False, "reason": "bad PDF header"}
    info = {"format": "pdf", "valid": True,
            "version": data[5:8].decode("latin-1", "replace")}
    info["pages"] = len(re.findall(rb"/Type\s*/Page\b(?!s)", data))
    info["embedded_fonts"] = len(re.findall(rb"/FontFile\d*\b", data))
    if b"/DeviceCMYK" in data:
        info["color_space"] = "CMYK"
    elif b"/DeviceRGB" in data:
        info["color_space"] = "RGB"
    elif b"/DeviceGray" in data:
        info["color_space"] = "Gray"
    else:
        info["color_space"] = "unknown"
    return info


# --------------------------------------------------------------------------- #
# SVG -> 形状（供纯标准库栅格化 / 向量 PDF 回退使用）
# --------------------------------------------------------------------------- #
def _parse_dim(v):
    if v is None:
        return None
    m = re.match(r"^([0-9.]+)", str(v).strip())
    return float(m.group(1)) if m else None


def svg_to_shapes(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
    except Exception as e:  # noqa: BLE001
        return None, 0, 0, "unparseable SVG: %s" % e, {"dpi": 300}
    W = _parse_dim(root.get("width"))
    H = _parse_dim(root.get("height"))
    vb = root.get("viewBox")
    if vb:
        parts = [float(x) for x in vb.split() if x.strip()]
        if len(parts) == 4:
            if W is None:
                W = parts[2]
            if H is None:
                H = parts[3]
    W = W or 1600
    H = H or 1000
    shapes = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "rect":
            shapes.append({"type": "rect", "x": _f(el.get("x")), "y": _f(el.get("y")),
                           "w": _f(el.get("width")), "h": _f(el.get("height")),
                           "rx": _f(el.get("rx")), "fill": el.get("fill", "none"),
                           "stroke": el.get("stroke", "none"),
                           "width": _f(el.get("stroke-width"), 1)})
        elif tag == "circle":
            shapes.append({"type": "circle", "cx": _f(el.get("cx")),
                           "cy": _f(el.get("cy")), "r": _f(el.get("r")),
                           "fill": el.get("fill", "none"),
                           "stroke": el.get("stroke", "none")})
        elif tag == "ellipse":
            shapes.append({"type": "ellipse", "cx": _f(el.get("cx")),
                           "cy": _f(el.get("cy")), "rx": _f(el.get("rx")),
                           "ry": _f(el.get("ry")), "fill": el.get("fill", "none"),
                           "stroke": el.get("stroke", "none")})
        elif tag == "line":
            shapes.append({"type": "line", "x1": _f(el.get("x1")),
                           "y1": _f(el.get("y1")), "x2": _f(el.get("x2")),
                           "y2": _f(el.get("y2")), "stroke": el.get("stroke", "none"),
                           "width": _f(el.get("stroke-width"), 1)})
        elif tag in ("polyline", "polygon"):
            pts = []
            for pair in (el.get("points") or "").split():
                pair = pair.strip()
                if "," in pair:
                    a, b = pair.split(",", 1)
                    pts.append((_f(a), _f(b)))
            shapes.append({"type": tag, "points": pts,
                           "fill": el.get("fill", "none"),
                           "stroke": el.get("stroke", "none")})
        elif tag == "text":
            shapes.append({"type": "text", "x": _f(el.get("x")), "y": _f(el.get("y")),
                           "text": el.text or "", "size": _f(el.get("font-size"), 16),
                           "fill": el.get("fill", "#111827"),
                           "anchor": el.get("text-anchor", "start")})
    title_el = root.find("title")
    title = title_el.text if title_el is not None else ""
    meta = {"dpi": int(_f(root.get("data-dpi"), 300))}
    return shapes, W, H, title, meta


def parse_color(s):
    if not s or str(s).lower() in ("none", "transparent"):
        return None
    s = str(s).strip().lower()
    if s.startswith("#"):
        s = s[1:]
        if len(s) == 3:
            s = "".join(c * 2 for c in s)
        if len(s) == 6:
            try:
                return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                return None
    named = {"black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
             "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
             "grey": (128, 128, 128), "yellow": (255, 255, 0),
             "orange": (255, 165, 0)}
    return named.get(s)


def write_png(path, width, height, pixels, dpi=None):
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes(row) for row in pixels)
    idat = zlib.compress(raw, 9)
    chunks = [_png_chunk(b"IHDR", ihdr)]
    if dpi:
        ppm = int(round(dpi / 0.0254))
        chunks.append(_png_chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1)))
    chunks.append(_png_chunk(b"IDAT", idat))
    chunks.append(_png_chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(sig + b"".join(chunks))


def _png_chunk(tag, payload):
    return (struct.pack(">I", len(payload)) + tag + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))


def point_in_poly(px, py, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and \
                (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def rasterize_png(shapes, W, H, out_path, scale=1.0, dpi=300):
    """纯标准库 PNG 栅格化回退：矩形/圆/线/多边形；文本跳过并如实记录。"""
    wpx = max(1, int(round(W * scale)))
    hpx = max(1, int(round(H * scale)))
    img = [bytearray(b"\xff\xff\xff") * wpx for _ in range(hpx)]

    def put(x, y, color):
        if 0 <= x < wpx and 0 <= y < hpx:
            idx = x * 3
            img[y][idx] = color[0]
            img[y][idx + 1] = color[1]
            img[y][idx + 2] = color[2]

    def fill_rect(x0, y0, x1, y1, color):
        x0 = max(0, int(round(x0)))
        y0 = max(0, int(round(y0)))
        x1 = min(wpx - 1, int(round(x1)))
        y1 = min(hpx - 1, int(round(y1)))
        for yy in range(y0, y1 + 1):
            row = img[yy]
            for xx in range(x0, x1 + 1):
                idx = xx * 3
                row[idx] = color[0]
                row[idx + 1] = color[1]
                row[idx + 2] = color[2]

    def stroke_rect(x0, y0, x1, y1, color, w=2):
        stroke_line(x0, y0, x1, y0, color, w)
        stroke_line(x1, y0, x1, y1, color, w)
        stroke_line(x1, y1, x0, y1, color, w)
        stroke_line(x0, y1, x0, y0, color, w)

    def stroke_line(x0, y0, x1, y1, color, w=1):
        dx, dy = x1 - x0, y1 - y0
        n = max(1, int(round(max(abs(dx), abs(dy)))))
        for i in range(n + 1):
            t = i / n
            fill_rect(x0 + dx * t - w / 2, y0 + dy * t - w / 2,
                      x0 + dx * t + w / 2, y0 + dy * t + w / 2, color)

    def fill_circle(cx, cy, r, color):
        r2 = r * r
        x0 = max(0, int(cx - r))
        x1 = min(wpx - 1, int(cx + r))
        y0 = max(0, int(cy - r))
        y1 = min(hpx - 1, int(cy + r))
        for yy in range(y0, y1 + 1):
            dy = yy - cy
            for xx in range(x0, x1 + 1):
                dx = xx - cx
                if dx * dx + dy * dy <= r2:
                    put(xx, yy, color)

    def stroke_circle(cx, cy, r, color, w=2):
        n = max(12, int(round(2 * math.pi * r / 4)))
        for i in range(n):
            a = 2 * math.pi * i / n
            stroke_line(cx + r * math.cos(a), cy + r * math.sin(a),
                        cx + r * math.cos(a + 2 * math.pi / n),
                        cy + r * math.sin(a + 2 * math.pi / n), color, w)

    def fill_polygon(points, color):
        if len(points) < 3:
            return
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        x0 = max(0, int(min(xs)))
        x1 = min(wpx - 1, int(max(xs)))
        y0 = max(0, int(min(ys)))
        y1 = min(hpx - 1, int(max(ys)))
        for yy in range(y0, y1 + 1):
            for xx in range(x0, x1 + 1):
                if point_in_poly(xx + 0.5, yy + 0.5, points):
                    put(xx, yy, color)

    def stroke_polyline(points, color, w=2):
        for i in range(len(points) - 1):
            stroke_line(points[i][0], points[i][1],
                        points[i + 1][0], points[i + 1][1], color, w)

    for s in shapes:
        t = s["type"]
        c = parse_color(s.get("fill"))
        sc = parse_color(s.get("stroke"))
        if t == "rect":
            x, y = s["x"] * scale, s["y"] * scale
            w, h = s["w"] * scale, s["h"] * scale
            if c:
                fill_rect(x, y, x + w, y + h, c)
            if sc:
                stroke_rect(x, y, x + w, y + h, sc)
        elif t == "circle":
            cx, cy, r = s["cx"] * scale, s["cy"] * scale, s["r"] * scale
            if c:
                fill_circle(cx, cy, r, c)
            if sc:
                stroke_circle(cx, cy, r, sc)
        elif t == "ellipse":
            cx, cy = s["cx"] * scale, s["cy"] * scale
            rx, ry = s["rx"] * scale, s["ry"] * scale
            if rx > 1e-6 and ry > 1e-6:
                if c:
                    # 通过缩放为圆近似，回退场景可接受
                    fill_circle(cx, cy, max(rx, ry), c)
                if sc:
                    stroke_circle(cx, cy, max(rx, ry), sc)
        elif t == "line":
            if sc:
                w = max(1, int(round(s.get("width", 3) * scale)))
                stroke_line(s["x1"] * scale, s["y1"] * scale,
                            s["x2"] * scale, s["y2"] * scale, sc, w)
        elif t in ("polyline", "polygon"):
            pts = [(p[0] * scale, p[1] * scale) for p in s.get("points", [])]
            if t == "polygon" and c:
                fill_polygon(pts, c)
            if sc and pts:
                stroke_polyline(pts, sc)
        # text 形状不回退栅格化，交由导出记录标注
    write_png(out_path, wpx, hpx, img, dpi)
    return {"width_px": wpx, "height_px": hpx, "dpi": dpi}


def _pdf_escape(s):
    try:
        s.encode("latin-1")
    except UnicodeEncodeError:
        s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def write_pdf_vector(shapes, W, H, out_path, title="", dpi=300):
    """纯标准库单页向量 PDF 回退：形状矢量绘制，Helvetica 非嵌入文本。"""
    scale = 72.0 / dpi
    hpt = H * scale
    wpt = W * scale

    def X(x):
        return x * scale

    def Y(y):
        return hpt - y * scale

    def col(c):
        return "%.4f %.4f %.4f" % (c[0] / 255.0, c[1] / 255.0, c[2] / 255.0)

    content = []
    for s in shapes:
        t = s["type"]
        c = parse_color(s.get("fill"))
        sc = parse_color(s.get("stroke"))
        if t == "rect":
            x, y, w, h = X(s["x"]), Y(s["y"]) - s["h"] * scale, s["w"] * scale, s["h"] * scale
            if c:
                content.append("%s rg %.3f %.3f %.3f %.3f re f" % (col(c), x, y, w, h))
            if sc:
                content.append("%s RG %.3f w %.3f %.3f %.3f %.3f re S"
                               % (col(sc), s.get("width", 2) * scale, x, y, w, h))
        elif t == "circle":
            cx, cy, r = X(s["cx"]), Y(s["cy"]), s["r"] * scale
            k = 0.5523 * r
            content.append("%.3f %.3f m %.3f %.3f %.3f %.3f %.3f %.3f c "
                           "%.3f %.3f %.3f %.3f %.3f %.3f c "
                           "%.3f %.3f %.3f %.3f %.3f %.3f c "
                           "%.3f %.3f %.3f %.3f %.3f %.3f c"
                           % (cx + r, cy, cx + r, cy + k, cx + k, cy + r, cx, cy + r,
                              cx - k, cy + r, cx - r, cy + k, cx - r, cy,
                              cx - r, cy - k, cx - k, cy - r, cx, cy - r,
                              cx + k, cy - r, cx + r, cy - k, cx + r, cy))
            if c:
                content.append("%s rg f" % col(c))
            if sc:
                content.append("%s RG S" % col(sc))
        elif t == "line":
            if sc:
                content.append("%s RG %.3f w %.3f %.3f m %.3f %.3f l S"
                               % (col(sc), s.get("width", 3) * scale,
                                  X(s["x1"]), Y(s["y1"]), X(s["x2"]), Y(s["y2"])))
        elif t == "polygon":
            if s.get("points"):
                first = s["points"][0]
                content.append("%.3f %.3f m" % (X(first[0]), Y(first[1])))
                for p in s["points"][1:]:
                    content.append("%.3f %.3f l" % (X(p[0]), Y(p[1])))
                content.append("h")
                if c:
                    content.append("%s rg f" % col(c))
                if sc:
                    content.append("%s RG S" % col(sc))
        elif t == "polyline":
            if s.get("points") and sc:
                first = s["points"][0]
                content.append("%s RG %.3f w %.3f %.3f m" % (col(sc), 2 * scale, X(first[0]), Y(first[1])))
                for p in s["points"][1:]:
                    content.append("%.3f %.3f l" % (X(p[0]), Y(p[1])))
                content.append("S")
        elif t == "text":
            txt = _pdf_escape(s.get("text", ""))
            if txt.strip():
                if s.get("fill") and parse_color(s.get("fill")):
                    content.append("%s rg" % col(parse_color(s.get("fill"))))
                content.append("BT /F1 %.2f Tf %.3f %.3f Td (%s) Tj ET"
                               % (s.get("size", 16) * scale, X(s["x"]), Y(s["y"]), txt))
    stream = ("/Cs1 cs\n/Cs1 CS\n" + "\n".join(content)).encode("latin-1", "replace")
    info_title = _pdf_escape(title or "scientific figure")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] "
         b"/Resources << /Font << /F1 4 0 R >> "
         b"/ColorSpace << /Cs1 /DeviceRGB >> >> /Contents 5 0 R >>"
         % (wpt, hpt)),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Title (%s) /Producer (%s %s) >>" % (info_title.encode("latin-1", "replace"),
                                                  SKILL_NAME.encode("latin-1", "replace"),
                                                  SKILL_VERSION.encode("latin-1", "replace")),
    ]
    out = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    offsets = [0]
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n"
            b"%%%%EOF\n" % (len(objs) + 1, xref))
    with open(out_path, "wb") as f:
        f.write(out)


# --------------------------------------------------------------------------- #
# 导出（外部渲染器优先，缺失时标准库回退）
# --------------------------------------------------------------------------- #
def _which(cmd):
    return shutil.which(cmd) is not None


def png_converters(svg, out, wpx, hpx, dpi):
    return [
        ("rsvg-convert", ["rsvg-convert", "-w", str(wpx), "-h", str(hpx),
                          "-o", out, svg]),
        ("inkscape", ["inkscape", svg, "--export-filename", out,
                      "--export-width", str(wpx), "--export-height", str(hpx)]),
        ("magick", ["magick", "-density", str(dpi), svg,
                    "-resize", "%dx%d!" % (wpx, hpx), out]),
        ("convert", ["convert", "-density", str(dpi), svg,
                     "-resize", "%dx%d!" % (wpx, hpx), out]),
    ]


def pdf_converters(svg, out):
    d = os.path.dirname(os.path.abspath(out))
    return [
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o", out, svg]),
        ("inkscape", ["inkscape", svg, "--export-filename", out,
                      "--export-type=pdf"]),
        ("libreoffice", ["libreoffice", "--headless", "--convert-to", "pdf",
                         "--outdir", d, svg]),
    ]


def _try_convert(candidates):
    for name, cmd in candidates:
        if not _which(cmd[0]):
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=300)
            if r.returncode == 0:
                return True, name, ""
        except Exception as e:  # noqa: BLE001
            return False, name, str(e)
    return False, None, "no external converter available"


def export_svg(svg_path, out_dir, work_dir, target=None):
    shapes, W, H, title, meta = svg_to_shapes(svg_path)
    records = []
    if shapes is None:
        return [{"path": "", "format": "svg", "status": "failed", "reason": title}]
    target = target or {}
    dpi = int(target.get("dpi") or meta.get("dpi") or 300)
    scale = float(target.get("scale") or 1.0)
    wpx = int(target.get("width_px") or int(round(W * scale)))
    hpx = int(target.get("height_px") or int(round(H * scale)))
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    os.makedirs(out_dir, exist_ok=True)

    # --- PNG ---
    png_ok, png_tool, png_note = _try_convert(
        png_converters(svg_path, png_path, wpx, hpx, dpi))
    if png_ok and not os.path.exists(png_path):
        png_ok = False
        png_note = "converter exited 0 but no output file"
    if not png_ok:
        rasterize_png(shapes, W, H, png_path, scale=wpx / W, dpi=dpi)
        png_tool = "stdlib-raster-fallback"
        png_note = ("text labels not rasterized in fallback; "
                    + png_note).strip()
    png_info = png_probe(png_path)
    records.append({"path": os.path.basename(png_path), "format": "png",
                    "width_px": png_info.get("width_px"),
                    "height_px": png_info.get("height_px"),
                    "dpi": png_info.get("dpi"),
                    "color_space": png_info.get("color_space"),
                    "font_check": "rasterized", "tool": png_tool,
                    "note": png_note})

    # --- PDF ---
    pdf_ok, pdf_tool, pdf_note = _try_convert(pdf_converters(svg_path, pdf_path))
    if pdf_ok and not os.path.exists(pdf_path):
        pdf_ok = False
        pdf_note = "converter exited 0 but no output file"
    if not pdf_ok:
        write_pdf_vector(shapes, W, H, pdf_path, title, dpi)
        pdf_tool = "stdlib-vector-fallback"
        pdf_note = ("Type1 Helvetica non-embedded; non-Latin text may be "
                    "replaced; " + pdf_note).strip()
    pdf_info = pdf_probe(pdf_path)
    font_check = "embedded" if pdf_info.get("embedded_fonts") else "none"
    records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                    "color_space": pdf_info.get("color_space"),
                    "pages": pdf_info.get("pages"), "font_check": font_check,
                    "tool": pdf_tool, "note": pdf_note})
    return records


# --------------------------------------------------------------------------- #
# 校验与合并
# --------------------------------------------------------------------------- #
def _resolve_file(ref, output_dir):
    if not ref:
        return None
    if os.path.isabs(ref) and os.path.exists(ref):
        return ref
    cand = os.path.join(output_dir, os.path.basename(ref))
    if os.path.exists(cand):
        return cand
    return None


def validate_result(result_path, output_dir):
    errors, warnings = [], []
    obj, err = load_json(result_path)
    if err or not isinstance(obj, dict):
        return ["result.json unparseable: %s" % err], []
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in obj:
            errors.append("missing required key: %s" % key)
    if obj.get("status") not in ALLOWED_STATUS:
        errors.append("invalid status: %r" % obj.get("status"))
    if obj.get("case_id") in (None, "", "unknown"):
        warnings.append("case_id unknown/empty")
    for i, ev in enumerate(obj.get("evidence_map", []) or []):
        if not isinstance(ev, dict):
            errors.append("evidence_map[%d] not an object" % i)
            continue
        if not ev.get("locator"):
            errors.append("evidence_map[%d] missing locator" % i)
        if not ev.get("quote"):
            errors.append("evidence_map[%d] missing quote" % i)
    files = []
    for grp in ("primary_outputs", "editable_source_files", "export_files"):
        for f in (obj.get(grp, []) or []):
            p = f.get("path") if isinstance(f, dict) else None
            if p:
                files.append((grp, p))
    for grp, rel in files:
        fp = _resolve_file(rel, output_dir)
        if fp is None:
            errors.append("referenced file missing: %s" % rel)
            continue
        ext = os.path.splitext(fp)[1].lower()
        probe = {"svg": svg_inventory, "png": png_probe,
                 "pdf": pdf_probe}.get(ext)
        if probe:
            info = probe(fp)
            if not info.get("valid"):
                errors.append("file not openable: %s (%s)"
                              % (rel, info.get("reason", "unknown")))
    if obj.get("status") == "complete":
        if obj.get("errors") or obj.get("pending_human"):
            warnings.append("status=complete but errors/pending_human non-empty")
        if not files:
            errors.append("status=complete but no artifact files listed")
    return errors, warnings


def build_provenance(spec):
    prov = []
    if not isinstance(spec, dict):
        return prov
    for e in (spec.get("entities") or []):
        prov.append({"element": e.get("id"), "kind": "entity",
                     "evidence_id": e.get("evidence_id", ""),
                     "source_ref": e.get("source_ref", ""),
                     "mapping": "node label=%s" % e.get("label", ""),
                     "version": "v1", "confirmed": bool(e.get("evidence_id"))})
    for r in (spec.get("relations") or []):
        prov.append({"element": r.get("id"), "kind": "relation",
                     "evidence_id": r.get("evidence_id", ""),
                     "source_ref": r.get("source_ref", ""),
                     "mapping": "%s --%s--> %s"
                     % (r.get("from"), r.get("type"), r.get("to")),
                     "version": "v1", "confirmed": bool(r.get("evidence_id"))})
    for l in (spec.get("labels") or []):
        prov.append({"element": l.get("id"), "kind": "label",
                     "evidence_id": l.get("evidence_id", ""),
                     "source_ref": l.get("source_ref", ""),
                     "mapping": "label=%s" % l.get("text", ""),
                     "version": "v1", "confirmed": bool(l.get("evidence_id"))})
    return prov


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res, err = load_json(result_path)
    if err or not isinstance(res, dict):
        res = {}
    evidence = []
    if evidence_path and os.path.exists(evidence_path):
        ev_obj, _ = load_json(evidence_path)
        if isinstance(ev_obj, list):
            evidence = ev_obj
        elif isinstance(ev_obj, dict):
            evidence = ev_obj.get("evidence") or ev_obj.get("evidence_map") or []
    spec = {}
    if spec_path and os.path.exists(spec_path):
        spec, _ = load_json(spec_path)
    res["evidence_map"] = evidence or res.get("evidence_map", [])
    res["provenance"] = build_provenance(spec) or res.get("provenance", [])
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": now_iso(), "action": "merge",
        "detail": "merged evidence_map(%d) and provenance(%d)"
        % (len(res["evidence_map"]), len(res["provenance"]))}]
    save_json(result_path, res)
    return res
