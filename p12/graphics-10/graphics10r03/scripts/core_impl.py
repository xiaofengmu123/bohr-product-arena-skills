#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研绘图 Skill 的实现层（仅 Python 标准库）。

设计取向（本变体：自检与确定性）
1. 全部 JSON 采用 canonical 序列化（sort_keys + 紧凑分隔符 + utf-8），
   一切 dict/list 迭代先排序，同输入同字节。
2. 内置渲染（SVG / PDF / PNG）不使用随机数、不依赖墙钟时间，输出字节级可复现；
   外部渲染器只作为可选质量升级，缺失时降级到内置确定性渲染。
3. 结果文件中仅 runtime.started_at / runtime.finished_at / change_log[].time
   三个字段携带墙钟时间；其余字段均由输入内容唯一确定，用 build_fingerprint 锁定。
4. 缺材料、缺软件、导出失败时如实写 degradation / uncertainty，绝不伪造产物。
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
import hashlib
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #


def now_iso():
    """墙钟时间（仅允许出现在 runtime / change_log.time 三个易变字段）。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def canonical_json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha_hex(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def load_json(path, default=None):
    try:
        with open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8-sig"))
    except (OSError, ValueError) as exc:
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    data = canonical_json(obj)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(data)
        f.write("\n")
    os.replace(tmp, path)


def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "0"
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return ("%.4g" % f).rstrip("0").rstrip(".") or "0"


def parse_color(value, default=(255, 255, 255)):
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return tuple(int(v) % 256 for v in value[:3])
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{6}", s):
            return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
        if re.fullmatch(r"[0-9a-fA-F]{3}", s):
            return tuple(int(c * 2, 16) for c in s)
    return default


def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# --------------------------------------------------------------------------- #
# 输入发现与解析
# --------------------------------------------------------------------------- #

MATERIAL_EXT = (".pdf", ".csv", ".tsv", ".txt", ".md", ".png", ".jpg", ".jpeg",
                ".svg", ".xlsx", ".xls", ".json", ".yaml", ".yml", ".tif", ".tiff")


def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(case_path):
        for alt in ("case.JSON", "Case.json"):
            cand = os.path.join(input_dir, alt)
            if os.path.exists(cand):
                case_path = cand
                break
    if not os.path.exists(task_path):
        warnings.append("未找到 /input/task.md，仅有 case.json")

    materials = []
    seen = {os.path.basename(p).lower() for p in (case_path, task_path)}
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            if os.path.basename(p).lower() in seen:
                continue
            if fn.lower().startswith("."):
                continue
            low = fn.lower()
            if low.endswith(MATERIAL_EXT) or low.endswith(".csv"):
                materials.append(p)
    materials = sorted(set(materials))

    # case.json 显式给出的材料路径优先纳入
    explicit = []
    case_data = load_json(case_path, {}) or {}
    if isinstance(case_data, dict):
        for key in ("materials", "files", "inputs", "sources", "data_files", "figures"):
            val = case_data.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        explicit.append(item)
                    elif isinstance(item, dict):
                        for k in ("path", "file", "src", "url"):
                            if isinstance(item.get(k), str) and not str(item[k]).startswith("http"):
                                explicit.append(item[k])
    for rel in explicit:
        cand = rel if os.path.isabs(rel) else os.path.join(input_dir, rel)
        if os.path.isfile(cand) and cand not in materials:
            materials.append(cand)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    case_id = "unknown"
    contract = {}
    layout = {}
    case_keys = []
    task_text = read_text(task_path) if task_path and os.path.exists(task_path) else ""
    case_data = {}
    if case_path and os.path.exists(case_path):
        case_data = load_json(case_path, {}) or {}
        if isinstance(case_data, dict):
            case_keys = sorted(str(k) for k in case_data.keys())
            case_id = (case_data.get("case_id") or case_data.get("id")
                       or case_data.get("caseId") or "unknown")
            contract = case_data.get("output_contract") or case_data.get("outputContract") or {}
            layout = (case_data.get("layout_rules") or case_data.get("format_rules")
                      or case_data.get("style_rules") or {})
    if case_id == "unknown" and case_path and os.path.exists(case_path):
        try:
            case_id = os.path.splitext(os.path.basename(case_path))[0] or "unknown"
        except (TypeError, AttributeError):
            case_id = "unknown"
    return {
        "case_id": str(case_id),
        "case_keys": case_keys,
        "task_text": task_text,
        "output_contract": contract,
        "layout_rules": layout,
        "case_data": case_data,
    }


def resolve_contract(contract):
    """返回 (required_keys, template)。缺值填 null/[]/{}，不删未知键。"""
    if isinstance(contract, dict):
        required = list(contract.keys())
        template = {k: default_for_contract_value(v) for k, v in contract.items()}
        return required, template
    if isinstance(contract, list):
        return [str(x) for x in contract], {}
    if isinstance(contract, str) and contract.strip():
        return [contract.strip()], {}
    return [], {}


def default_for_contract_value(v):
    if isinstance(v, dict):
        return {k: default_for_contract_value(vv) for k, vv in v.items()}
    if isinstance(v, list):
        return []
    if isinstance(v, str):
        low = v.strip().lower()
        if low in ("string", "str", "text", "path", "url", "kind"):
            return ""
        if low in ("number", "int", "float", "integer"):
            return None
        if low in ("array", "list"):
            return []
        if low in ("object", "dict", "map"):
            return {}
        return ""
    if isinstance(v, bool):
        return v
    return None


def make_skeleton(summary, started):
    required, template = resolve_contract(summary.get("output_contract"))
    res = {
        "case_id": summary["case_id"],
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
        "change_log": [{"seq": 0, "time": started, "action": "scaffold",
                        "detail": "先落盘 partial 结果骨架，之后只做增量改进"}],
        "file_checks": {},
        "runtime": {"started_at": started, "finished_at": None,
                    "case_keys": summary.get("case_keys", []),
                    "contract_required": required,
                    "build_fingerprint": "", "deterministic": True},
    }
    for k, v in template.items():
        res.setdefault(k, v)
    return res


# --------------------------------------------------------------------------- #
# 材料抽取（为 Agent 提供可核对证据索引）
# --------------------------------------------------------------------------- #


def extract_pdf_text(path, work_dir):
    """优先 pdftotext；不可用则如实标注无文本层/需 OCR。"""
    index = {}
    note = ""
    exe = shutil.which("pdftotext")
    if not exe:
        return index, "pdftotext 不可用，未抽取文本层（可能需要 OCR）"
    out_dir = os.path.join(work_dir, "pdftext")
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(path))[0]
    for page in range(1, 200):
        out = os.path.join(out_dir, "%s_p%03d.txt" % (base, page))
        try:
            proc = subprocess.run([exe, "-f", str(page), "-l", str(page), "-layout",
                                   path, out], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            break
        if proc.returncode != 0 or not os.path.exists(out):
            break
        txt = read_text(out).strip()
        if not txt:
            break
        index[page] = txt
    if not index:
        note = "pdftotext 未得到文本层；材料可能为扫描件，需 OCR 并标注"
    return index, note


def extract_material(path, input_dir, work_dir):
    rel = os.path.relpath(path, input_dir) if input_dir else os.path.basename(path)
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    item = {"path": path, "rel": rel, "bytes": size, "kind": "unknown",
            "text": "", "pages": {}, "note": ""}
    low = path.lower()
    if low.endswith(".pdf"):
        item["kind"] = "pdf"
        index, note = extract_pdf_text(path, work_dir)
        item["pages"] = index
        item["text"] = "\n\n".join(index[p] for p in sorted(index))
        item["note"] = note
        if not index:
            item["no_text_layer"] = True
    elif low.endswith((".txt", ".md", ".json", ".yaml", ".yml")):
        item["kind"] = "text"
        item["text"] = read_text(path)
    elif low.endswith((".csv", ".tsv")):
        item["kind"] = "table"
        item["text"] = read_text(path)
    elif low.endswith((".png", ".jpg", ".jpeg", ".svg", ".tif", ".tiff")):
        item["kind"] = "image"
        item["note"] = "图像材料，需人工/视觉抽取，未做像素级 OCR"
    return item


# --------------------------------------------------------------------------- #
# 图形规范（figure_spec）规范化
# --------------------------------------------------------------------------- #

ELEMENT_KINDS = ("rect", "circle", "ellipse", "line", "arrow",
                 "polyline", "polygon", "text")

DEFAULT_META = {"title": "figure", "width": 1600, "height": 1000, "dpi": 300,
                "color_space": "RGB", "background": "#ffffff",
                "png_scale": 1.0}


def _as_float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def normalize_spec(spec):
    spec = spec if isinstance(spec, dict) else {}
    meta = dict(DEFAULT_META)
    if isinstance(spec.get("meta"), dict):
        meta.update(spec["meta"])
    for k in ("width", "height", "dpi"):
        meta[k] = _as_float(meta.get(k), DEFAULT_META[k])
    meta["width"] = max(1, int(round(meta["width"])))
    meta["height"] = max(1, int(round(meta["height"])))
    meta["png_scale"] = max(0.1, _as_float(meta.get("png_scale"), 1.0))
    meta["background"] = meta.get("background") or "#ffffff"

    layers_raw = spec.get("layers") or []
    layers = []
    seen_layers = set()
    for i, ly in enumerate(layers_raw):
        if isinstance(ly, dict) and ly.get("id"):
            lid = str(ly["id"])
        else:
            lid = "layer-%d" % i
        if lid in seen_layers:
            continue
        seen_layers.add(lid)
        layers.append({"id": lid,
                       "label": str(ly.get("label", lid)) if isinstance(ly, dict) else lid,
                       "visible": bool(ly.get("visible", True)) if isinstance(ly, dict) else True,
                       "z": i})
    if not layers:
        layers = [{"id": "main", "label": "main", "visible": True, "z": 0}]

    elements = []
    for el in spec.get("elements") or []:
        if not isinstance(el, dict):
            continue
        kind = str(el.get("kind", "rect"))
        if kind not in ELEMENT_KINDS:
            continue
        eid = str(el.get("id") or ("el-%d" % len(elements)))
        layer = str(el.get("layer") or "main")
        if layer not in seen_layers:
            layer = "main"
        e = {"id": eid, "kind": kind, "layer": layer,
             "z": _as_float(el.get("z", 0), 0.0),
             "fill": str(el.get("fill", "#cfe2f3")),
             "stroke": str(el.get("stroke", "#333333")),
             "stroke_width": _as_float(el.get("stroke_width", 1.5), 1.5),
             "evidence_id": str(el.get("evidence_id") or ""),
             "source_ref": str(el.get("source_ref") or ""),
             "notes": str(el.get("notes") or ""),
             "visible": bool(el.get("visible", True))}
        if kind in ("rect",):
            e.update({"x": _as_float(el.get("x")), "y": _as_float(el.get("y")),
                      "w": _as_float(el.get("w", el.get("width"))),
                      "h": _as_float(el.get("h", el.get("height"))),
                      "rx": _as_float(el.get("rx", 0))})
        elif kind in ("circle",):
            e.update({"cx": _as_float(el.get("cx", el.get("x"))),
                      "cy": _as_float(el.get("cy", el.get("y"))),
                      "r": _as_float(el.get("r"))})
        elif kind in ("ellipse",):
            e.update({"cx": _as_float(el.get("cx", el.get("x"))),
                      "cy": _as_float(el.get("cy", el.get("y"))),
                      "rx": _as_float(el.get("rx", el.get("r"))),
                      "ry": _as_float(el.get("ry", el.get("r")))})
        elif kind in ("line", "arrow"):
            e.update({"x1": _as_float(el.get("x1")), "y1": _as_float(el.get("y1")),
                      "x2": _as_float(el.get("x2")), "y2": _as_float(el.get("y2")),
                      "arrow_size": _as_float(el.get("arrow_size", 12))})
        elif kind in ("polyline", "polygon"):
            pts = el.get("points") or []
            pts = [[_as_float(p[0]), _as_float(p[1])] for p in pts
                   if isinstance(p, (list, tuple)) and len(p) >= 2]
            e["points"] = pts
        elif kind in ("text",):
            e.update({"x": _as_float(el.get("x")), "y": _as_float(el.get("y")),
                      "text": str(el.get("text") or el.get("label") or ""),
                      "font_size": _as_float(el.get("font_size", 22), 22),
                      "anchor": str(el.get("anchor", "start")),
                      "fill": str(el.get("fill", el.get("color", "#111111"))),
                      "bold": bool(el.get("bold", False)),
                      "italic": bool(el.get("italic", False))})
        elements.append(e)

    layer_order = {ly["id"]: ly["z"] for ly in layers}
    elements.sort(key=lambda e: (layer_order.get(e["layer"], 0), e["z"], e["id"]))

    legend = []
    for it in spec.get("legend") or []:
        if not isinstance(it, dict):
            continue
        legend.append({"label": str(it.get("label", "")),
                       "color": str(it.get("color", "#888888")),
                       "marker": str(it.get("marker", "rect")),
                       "evidence_id": str(it.get("evidence_id") or "")})
    legend.sort(key=lambda x: x["label"])

    annotations = []
    for it in spec.get("annotations") or []:
        if not isinstance(it, dict):
            continue
        annotations.append({"text": str(it.get("text", "")),
                            "x": _as_float(it.get("x", 0)),
                            "y": _as_float(it.get("y", 0)),
                            "font_size": _as_float(it.get("font_size", 18), 18)})

    return {"meta": meta, "layers": layers, "elements": elements,
            "legend": legend, "annotations": annotations}


# --------------------------------------------------------------------------- #
# SVG 渲染（确定性、分层、可编辑文本）
# --------------------------------------------------------------------------- #

_SVG_HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<svg xmlns="http://www.w3.org/2000/svg" '
             'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
             'version="1.1" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n')


def _svg_attrs(**kw):
    parts = []
    for k, v in sorted(kw.items()):
        if v is None or v == "":
            continue
        parts.append('%s="%s"' % (k, xml_escape(str(v))))
    return " ".join(parts)


def _arrow_head(x2, y2, dx, dy, size):
    L = (dx * dx + dy * dy) ** 0.5 or 1.0
    ux, uy = dx / L, dy / L
    hx, hy = -uy, ux
    tx, ty = x2, y2
    bx = x2 - ux * size
    by = y2 - uy * size
    half = size * 0.42
    return [(tx, ty), (bx + hx * half, by + hy * half), (bx - hx * half, by - hy * half)]


def _svg_element(el):
    kind = el["kind"]
    ev = el.get("evidence_id") or ""
    src = el.get("source_ref") or ""
    extra = {}
    if ev:
        extra["data-evidence-id"] = ev
    if src:
        extra["data-source-ref"] = src

    if kind == "rect":
        inner = _svg_attrs(x=num(el["x"]), y=num(el["y"]), width=num(el["w"]),
                           height=num(el["h"]), rx=num(el["rx"]),
                           fill=el["fill"], stroke=el["stroke"],
                           **({"stroke-width": num(el["stroke_width"])} if el["stroke"] != "none" else {}),
                           **extra)
        return "<rect %s/>" % inner
    if kind == "circle":
        inner = _svg_attrs(cx=num(el["cx"]), cy=num(el["cy"]), r=num(el["r"]),
                           fill=el["fill"], stroke=el["stroke"],
                           **({"stroke-width": num(el["stroke_width"])} if el["stroke"] != "none" else {}),
                           **extra)
        return "<circle %s/>" % inner
    if kind == "ellipse":
        inner = _svg_attrs(cx=num(el["cx"]), cy=num(el["cy"]), rx=num(el["rx"]),
                           ry=num(el["ry"]), fill=el["fill"], stroke=el["stroke"],
                           **({"stroke-width": num(el["stroke_width"])} if el["stroke"] != "none" else {}),
                           **extra)
        return "<ellipse %s/>" % inner
    if kind == "line":
        inner = _svg_attrs(x1=num(el["x1"]), y1=num(el["y1"]), x2=num(el["x2"]),
                           y2=num(el["y2"]), stroke=el["stroke"],
                           **({"stroke-width": num(el["stroke_width"])} if el["stroke"] != "none" else {}),
                           **extra)
        return "<line %s/>" % inner
    if kind == "arrow":
        x1, y1, x2, y2 = el["x1"], el["y1"], el["x2"], el["y2"]
        head = _arrow_head(x2, y2, x2 - x1, y2 - y1, el["arrow_size"])
        pts = " ".join("%s,%s" % (num(p[0]), num(p[1])) for p in head)
        fill = el["stroke"] if el["stroke"] != "none" else "#333333"
        g = _svg_attrs(**extra)
        body = '<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="%s"/>' % (
            num(x1), num(y1), num(x2), num(y2), el["stroke"], num(el["stroke_width"]))
        head_el = '<polygon points="%s" fill="%s"/>' % (pts, fill)
        return "<g %s>%s%s</g>" % (g, body, head_el)
    if kind in ("polyline", "polygon"):
        pts = " ".join("%s,%s" % (num(p[0]), num(p[1])) for p in el["points"])
        tag = "polyline" if kind == "polyline" else "polygon"
        inner = _svg_attrs(points=pts, fill=el["fill"] if kind == "polygon" else "none",
                           stroke=el["stroke"],
                           **({"stroke-width": num(el["stroke_width"])} if el["stroke"] != "none" else {}),
                           **extra)
        return "<%s %s/>" % (tag, inner)
    if kind == "text":
        anchor = el["anchor"] if el["anchor"] in ("start", "middle", "end") else "start"
        style = "font-family: sans-serif;"
        if el["bold"]:
            style += " font-weight: bold;"
        if el["italic"]:
            style += " font-style: italic;"
        inner = _svg_attrs(x=num(el["x"]), y=num(el["y"]), font_size=num(el["font_size"]),
                           **({"text-anchor": anchor} if anchor != "start" else {}),
                           fill=el["fill"], style=style, **extra)
        return "<text %s>%s</text>" % (inner, xml_escape(el["text"]))
    return ""


def render_svg(spec, out_path):
    spec = normalize_spec(spec)
    meta = spec["meta"]
    parts = [_SVG_HEAD.format(w=meta["width"], h=meta["height"])]
    parts.append("<title>%s</title>\n" % xml_escape(meta["title"]))
    # 背景
    bg = parse_color(meta["background"], (255, 255, 255))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#%02x%02x%02x" '
                 'data-layer="background"/>\n' % (meta["width"], meta["height"], bg[0], bg[1], bg[2]))
    # 分层组
    for ly in sorted(spec["layers"], key=lambda x: x["z"]):
        vis = "" if ly["visible"] else ' style="display:none"'
        parts.append('<g id="layer-%s" data-layer="%s" inkscape:groupmode="layer" '
                     'inkscape:label="%s"%s>\n'
                     % (ly["id"], xml_escape(ly["id"]), xml_escape(ly["label"]), vis))
        for el in spec["elements"]:
            if el["layer"] == ly["id"] and el["visible"]:
                parts.append("  " + _svg_element(el) + "\n")
        parts.append("</g>\n")
    # 图例
    if spec["legend"]:
        parts.append('<g id="layer-legend" data-layer="legend" inkscape:groupmode="layer" '
                     'inkscape:label="legend">\n')
        lx, ly = 24.0, 36.0
        for it in spec["legend"]:
            ev = ' data-evidence-id="%s"' % xml_escape(it["evidence_id"]) if it["evidence_id"] else ""
            parts.append('  <rect x="%s" y="%s" width="18" height="18" fill="%s"%s/>\n'
                         % (num(lx), num(ly - 14), it["color"], ev))
            parts.append('  <text x="%s" y="%s" font-size="18" fill="#111111">%s</text>\n'
                         % (num(lx + 26), num(ly), xml_escape(it["label"])))
            ly += 30
        parts.append("</g>\n")
    # 标注
    if spec["annotations"]:
        parts.append('<g id="layer-annotations" data-layer="annotations">\n')
        for a in spec["annotations"]:
            parts.append('  <text x="%s" y="%s" font-size="%s" fill="#333333">%s</text>\n'
                         % (num(a["x"]), num(a["y"]), num(a["font_size"]),
                            xml_escape(a["text"])))
        parts.append("</g>\n")
    parts.append("</svg>\n")
    data = "".join(parts)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(data)
    return data


def svg_inventory(path):
    import xml.etree.ElementTree as ET
    inv = {"layers": 0, "elements": 0, "texts": 0, "evidence_ids": 0, "valid": True,
           "width": None, "height": None}
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        inv["width"] = root.get("width")
        inv["height"] = root.get("height")
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag == "g" and el.get("data-layer"):
                inv["layers"] += 1
            elif tag in ("rect", "circle", "ellipse", "line", "polygon", "polyline", "text"):
                inv["elements"] += 1
            if tag == "text":
                inv["texts"] += 1
            if el.get("data-evidence-id"):
                inv["evidence_ids"] += 1
    except Exception as exc:
        inv["valid"] = False
        inv["error"] = str(exc)
    return inv


# --------------------------------------------------------------------------- #
# 内置确定性 PDF 渲染（向量，标准 Helvetica）
# --------------------------------------------------------------------------- #

_PDF_K = 0.5523


def _pdf_escape(s):
    s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return s


def _latin1_with_missing(s):
    missing = set()
    out = []
    for ch in s:
        try:
            ch.encode("latin-1")
            out.append(ch)
        except UnicodeEncodeError:
            missing.add(ch)
            out.append("?")
    return "".join(out), missing


def _pdf_color(hexcolor):
    r, g, b = parse_color(hexcolor, (0, 0, 0))
    return "%.4f %.4f %.4f" % (r / 255.0, g / 255.0, b / 255.0)


def _pdf_circle(cx, cy, r):
    k = _PDF_K * r
    ops = ["%.3f %.3f m" % (cx + r, cy),
           "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx + r, cy + k, cx + k, cy + r, cx, cy + r),
           "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx - k, cy + r, cx - r, cy + k, cx - r, cy),
           "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx - r, cy - k, cx - k, cy - r, cx, cy - r),
           "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx + k, cy - r, cx + r, cy - k, cx + r, cy)]
    return ops


def _pdf_ellipse(cx, cy, rx, ry):
    kx, ky = _PDF_K * rx, _PDF_K * ry
    return ["%.3f %.3f m" % (cx + rx, cy),
            "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx + rx, cy + ky, cx + kx, cy + ry, cx, cy + ry),
            "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx - kx, cy + ry, cx - rx, cy + ky, cx - rx, cy),
            "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx - rx, cy - ky, cx - kx, cy - ry, cx, cy - ry),
            "%.3f %.3f %.3f %.3f %.3f %.3f c" % (cx + kx, cy - ry, cx + rx, cy - ky, cx + rx, cy)]


def write_pdf_builtin(spec, out_path):
    spec = normalize_spec(spec)
    meta = spec["meta"]
    W, H = meta["width"], meta["height"]
    ops = []
    missing = set()

    def yflip(y):
        return H - y

    for el in spec["elements"]:
        if not el["visible"]:
            continue
        kind = el["kind"]
        if kind == "rect":
            fill = _pdf_color(el["fill"])
            ops.append("%s rg" % fill)
            ops.append("%.3f %.3f %.3f %.3f re" % (el["x"], yflip(el["y"] + el["h"]),
                                                   el["w"], el["h"]))
            ops.append("f" if el["stroke"] == "none" else "B")
        elif kind in ("circle", "ellipse"):
            cx, cy = el["cx"], yflip(el["cy"])
            ops.append("%s rg" % _pdf_color(el["fill"]))
            path = (_pdf_circle(cx, cy, el["r"]) if kind == "circle"
                    else _pdf_ellipse(cx, cy, el["rx"], el["ry"]))
            ops.extend(path)
            ops.append("h")
            if el["stroke"] != "none":
                ops.append("%s RG" % _pdf_color(el["stroke"]))
                ops.append("%.3f w" % el["stroke_width"])
                ops.append("B")
            else:
                ops.append("f")
        elif kind in ("line",):
            ops.append("%s RG" % _pdf_color(el["stroke"]))
            ops.append("%.3f w" % el["stroke_width"])
            ops.append("%.3f %.3f m %.3f %.3f l S" % (el["x1"], yflip(el["y1"]),
                                                       el["x2"], yflip(el["y2"])))
        elif kind == "arrow":
            x1, y1, x2, y2 = el["x1"], yflip(el["y1"]), el["x2"], yflip(el["y2"])
            col = _pdf_color(el["stroke"])
            ops.append("%s RG" % col)
            ops.append("%.3f w" % el["stroke_width"])
            ops.append("%.3f %.3f m %.3f %.3f l S" % (x1, y1, x2, y2))
            head = _arrow_head(el["x2"], el["y2"], el["x2"] - el["x1"],
                               el["y2"] - el["y1"], el["arrow_size"])
            head = [(p[0], yflip(p[1])) for p in head]
            ops.append("%s rg" % col)
            ops.append("%.3f %.3f m" % (head[0][0], head[0][1]))
            for p in head[1:]:
                ops.append("%.3f %.3f l" % (p[0], p[1]))
            ops.append("h f")
        elif kind in ("polygon", "polyline"):
            pts = [(p[0], yflip(p[1])) for p in el["points"]]
            if not pts:
                continue
            ops.append("%s rg" % _pdf_color(el["fill"]))
            ops.append("%.3f %.3f m" % (pts[0][0], pts[0][1]))
            for p in pts[1:]:
                ops.append("%.3f %.3f l" % (p[0], p[1]))
            if kind == "polygon":
                ops.append("h")
            if el["stroke"] != "none":
                ops.append("%s RG" % _pdf_color(el["stroke"]))
                ops.append("%.3f w" % el["stroke_width"])
                ops.append("B" if kind == "polygon" else "S")
            else:
                ops.append("f" if kind == "polygon" else "S")
        elif kind == "text":
            txt, miss = _latin1_with_missing(el["text"])
            missing |= miss
            if not txt:
                continue
            font = "F2" if el["bold"] else "F1"
            ops.append("BT")
            ops.append("%s rg" % _pdf_color(el["fill"]))
            ops.append("/%s %.3f Tf" % (font, el["font_size"]))
            ops.append("%.3f %.3f Td" % (el["x"], yflip(el["y"])))
            ops.append("(%s) Tj" % _pdf_escape(txt))
            ops.append("ET")

    content = "\n".join(ops) + "\n"
    content_b = content.encode("latin-1", "replace")
    objects = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                   b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> "
                   b"/Contents 4 0 R >>" % (int(W), int(H)))
    objects.append(b"<< /Length %d >>\nstream\n" % len(content_b) + content_b + b"endstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                   b"/Encoding /WinAnsiEncoding >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
                   b"/Encoding /WinAnsiEncoding >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += (b"%d 0 obj\n" % i) + body + b"\nendobj\n"
    xref_pos = len(out)
    n = len(objects) + 1
    out += b"xref\n0 %d\n" % n
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (n, xref_pos)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(bytes(out))
    return missing


# --------------------------------------------------------------------------- #
# 内置确定性 PNG 渲染（5x7 位图字模）
# --------------------------------------------------------------------------- #

_FONT_RAW = """
0:01110,10001,10011,10101,11001,10001,01110
1:00100,01100,00100,00100,00100,00100,01110
2:01110,10001,00001,00110,01000,10000,11111
3:11110,00001,00001,01110,00001,00001,11110
4:00010,00110,01010,10010,11111,00010,00010
5:11111,10000,11110,00001,00001,10001,01110
6:00110,01000,10000,11110,10001,10001,01110
7:11111,00001,00010,00100,01000,01000,01000
8:01110,10001,10001,01110,10001,10001,01110
9:01110,10001,10001,01111,00001,00010,01100
A:01110,10001,10001,11111,10001,10001,10001
B:11110,10001,10001,11110,10001,10001,11110
C:01110,10001,10000,10000,10000,10001,01110
D:11100,10010,10001,10001,10001,10010,11100
E:11111,10000,10000,11110,10000,10000,11111
F:11111,10000,10000,11110,10000,10000,10000
G:01110,10001,10000,10111,10001,10001,01111
H:10001,10001,10001,11111,10001,10001,10001
I:01110,00100,00100,00100,00100,00100,01110
J:00111,00010,00010,00010,00010,10010,01100
K:10001,10010,10100,11000,10100,10010,10001
L:10000,10000,10000,10000,10000,10000,11111
M:10001,11011,10101,10101,10001,10001,10001
N:10001,11001,10101,10011,10001,10001,10001
O:01110,10001,10001,10001,10001,10001,01110
P:11110,10001,10001,11110,10000,10000,10000
Q:01110,10001,10001,10001,10101,10010,01101
R:11110,10001,10001,11110,10100,10010,10001
S:01111,10000,10000,01110,00001,00001,11110
T:11111,00100,00100,00100,00100,00100,00100
U:10001,10001,10001,10001,10001,10001,01110
V:10001,10001,10001,10001,10001,01010,00100
W:10001,10001,10001,10101,10101,10101,01010
X:10001,10001,01010,00100,01010,10001,10001
Y:10001,10001,10001,01010,00100,00100,00100
Z:11111,00001,00010,00100,01000,10000,11111
a:00000,00000,01110,00001,01111,10001,01111
b:10000,10000,11110,10001,10001,10001,11110
c:00000,00000,01110,10000,10000,10001,01110
d:00001,00001,01111,10001,10001,10001,01111
e:00000,00000,01110,10001,11111,10000,01110
f:00110,01001,01000,11100,01000,01000,01000
g:00000,01111,10001,10001,01111,00001,01110
h:10000,10000,11110,10001,10001,10001,10001
i:00100,00000,01100,00100,00100,00100,01110
j:00010,00000,00110,00010,00010,10010,01100
k:10000,10000,10010,10100,11000,10100,10010
l:01100,00100,00100,00100,00100,00100,01110
m:00000,00000,11010,10101,10101,10101,10101
n:00000,00000,11110,10001,10001,10001,10001
o:00000,00000,01110,10001,10001,10001,01110
p:00000,00000,11110,10001,10001,11110,10000
q:00000,00000,01111,10001,10001,01111,00001
r:00000,00000,10110,11001,10000,10000,10000
s:00000,00000,01111,10000,01110,00001,11110
t:01000,01000,11100,01000,01000,01001,00110
u:00000,00000,10001,10001,10001,10011,01101
v:00000,00000,10001,10001,10001,01010,00100
w:00000,00000,10001,10101,10101,10101,01010
x:00000,00000,10001,01010,00100,01010,10001
y:00000,00000,10001,10001,01111,00001,01110
z:00000,00000,11111,00010,00100,01000,11111
 :00000,00000,00000,00000,00000,00000,00000
.:00000,00000,00000,00000,00000,01100,01100
,:00000,00000,00000,00000,00110,00100,01000
::00000,01100,01100,00000,01100,01100,00000
;:00000,01100,01100,00000,00110,00100,01000
-:00000,00000,00000,11111,00000,00000,00000
+:00000,00100,00100,11111,00100,00100,00000
=:00000,00000,11111,00000,11111,00000,00000
/:00001,00010,00100,01000,10000,00000,00000
%:11001,11010,00100,01000,10110,10011,00000
(:00010,00100,01000,01000,01000,00100,00010
):01000,00100,00010,00010,00010,00100,01000
[:01110,01000,01000,01000,01000,01000,01110
]:01110,00010,00010,00010,00010,00010,01110
?:01110,10001,00001,00010,00100,00000,00100
!:00100,00100,00100,00100,00100,00000,00100
':00100,00100,00100,00000,00000,00000,00000
":01010,01010,01010,00000,00000,00000,00000
<:00010,00100,01000,10000,01000,00100,00010
>:01000,00100,00010,00001,00010,00100,01000
_:00000,00000,00000,00000,00000,00000,11111
#:01010,01010,11111,01010,11111,01010,01010
@:01110,10001,10011,10101,10111,10000,01110
*:00000,10101,01110,11111,01110,10101,00000
°:01100,10010,10010,01100,00000,00000,00000
±:00100,00100,11111,00100,00100,00000,11111
×:00000,10001,01010,00100,01010,10001,00000
→:00000,00100,00010,11111,00010,00100,00000
←:00000,00100,01000,11111,01000,00100,00000
↑:00100,01110,10101,00100,00100,00100,00000
↓:00100,00100,00100,00100,10101,01110,00100
"""


def _build_font():
    font = {}
    for line in _FONT_RAW.strip().splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        if line.startswith("::"):
            ch, rows = ":", line[2:]
        else:
            ch, rows = line.split(":", 1)
        if ch == " ":
            ch = " "
        glyph = []
        for r in rows.split(",")[:7]:
            r = (r + "00000")[:5]
            bits = 0
            for i, c in enumerate(r):
                if c in ("1", "#"):
                    bits |= 1 << (4 - i)
            glyph.append(bits)
        while len(glyph) < 7:
            glyph.append(0)
        font[ch] = glyph
    return font


FONT = _build_font()


class _Canvas:
    def __init__(self, w, h, bg):
        self.w = w
        self.h = h
        self.buf = bytearray(w * h * 4)
        r, g, b = bg
        for i in range(0, len(self.buf), 4):
            self.buf[i] = r
            self.buf[i + 1] = g
            self.buf[i + 2] = b
            self.buf[i + 3] = 255

    def px(self, x, y, c):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 4
            self.buf[i], self.buf[i + 1], self.buf[i + 2] = c[0], c[1], c[2]

    def fill_rect(self, x0, y0, x1, y1, c):
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(self.w, int(x1)), min(self.h, int(y1))
        for y in range(y0, y1):
            i = (y * self.w + x0) * 4
            for _ in range(x0, x1):
                self.buf[i], self.buf[i + 1], self.buf[i + 2] = c[0], c[1], c[2]
                i += 4

    def fill_poly(self, pts, c):
        if len(pts) < 3:
            return
        ys = [p[1] for p in pts]
        ymin, ymax = int(min(ys)), int(max(ys)) + 1
        n = len(pts)
        for y in range(ymin, ymax):
            xs = []
            for i in range(n):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % n]
                if (y1 <= y < y2) or (y2 <= y < y1):
                    t = (y - y1) / (y2 - y1)
                    xs.append(x1 + t * (x2 - x1))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self.fill_rect(round(xs[i]), y, round(xs[i + 1]) + 1, y + 1, c)

    def fill_ellipse(self, cx, cy, rx, ry, c):
        x0, x1 = int(cx - rx), int(cx + rx) + 1
        y0, y1 = int(cy - ry), int(cy + ry) + 1
        if rx <= 0 or ry <= 0:
            return
        for y in range(max(0, y0), min(self.h, y1)):
            for x in range(max(0, x0), min(self.w, x1)):
                dx = (x - cx) / rx
                dy = (y - cy) / ry
                if dx * dx + dy * dy <= 1.0:
                    self.px(x, y, c)

    def stroke_ellipse(self, cx, cy, rx, ry, c, t):
        x0, x1 = int(cx - rx - t), int(cx + rx + t) + 1
        y0, y1 = int(cy - ry - t), int(cy + ry + t) + 1
        if rx <= 0 or ry <= 0:
            return
        inner, outer = 1.0 - t / max(rx, ry), 1.0 + t / max(rx, ry)
        for y in range(max(0, y0), min(self.h, y1)):
            for x in range(max(0, x0), min(self.w, x1)):
                d = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
                if inner * inner <= d <= outer * outer:
                    self.px(x, y, c)

    def stroke_seg(self, x0, y0, x1, y1, c, t):
        import math
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy)
        if L == 0:
            return
        nx, ny = -dy / L, dx / L
        h = t / 2.0
        self.fill_poly([(x0 + nx * h, y0 + ny * h), (x0 - nx * h, y0 - ny * h),
                        (x1 - nx * h, y1 - ny * h), (x1 + nx * h, y1 + ny * h)], c)

    def text(self, x, y, s, size, anchor, color, bold=False, italic=False):
        if not s:
            return
        scale = max(1, int(round(size / 7.0)))
        advance = 6 * scale
        total = advance * len(s) - scale
        px = x
        if anchor == "middle":
            px = x - total / 2.0
        elif anchor == "end":
            px = x - total
        cx = px
        for ch in s:
            glyph = FONT.get(ch, FONT.get("?", [0] * 7))
            for row in range(7):
                bits = glyph[row]
                skew = int(row * scale * 0.25) if italic else 0
                for col in range(5):
                    if bits & (1 << (4 - col)):
                        self.fill_rect(cx + col * scale + skew, y + row * scale,
                                       cx + (col + 1) * scale + skew, y + (row + 1) * scale, color)
                        if bold:
                            self.fill_rect(cx + col * scale + skew + scale // 3, y + row * scale,
                                           cx + (col + 1) * scale + skew + scale // 3,
                                           y + (row + 1) * scale, color)
            cx += advance


def _png_bytes(w, h, buf):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)
        raw.extend(buf[y * stride:(y + 1) * stride])
    idat = zlib.compress(bytes(raw), 9)
    phys = struct.pack(">IIII", 11811, 11811, 1, 0)  # 300 dpi (ppm)
    return (sig + chunk(b"IHDR", ihdr) + chunk(b"pHYs", phys)
            + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def write_png_builtin(spec, out_path):
    spec = normalize_spec(spec)
    meta = spec["meta"]
    scale = meta["png_scale"]
    w = max(1, int(round(meta["width"] * scale)))
    h = max(1, int(round(meta["height"] * scale)))
    cv = _Canvas(w, h, parse_color(meta["background"], (255, 255, 255)))

    def sx(v):
        return v * scale

    for el in spec["elements"]:
        if not el["visible"]:
            continue
        kind = el["kind"]
        fill = parse_color(el["fill"], (207, 226, 243))
        stroke = parse_color(el["stroke"], (51, 51, 51))
        if kind == "rect":
            x, y = sx(el["x"]), sx(el["y"])
            rw, rh = sx(el["w"]), sx(el["h"])
            cv.fill_rect(x, y, x + rw, y + rh, fill)
            if el["stroke"] != "none":
                cv.fill_rect(x, y, x + rw, y + el["stroke_width"] * scale, stroke)
                cv.fill_rect(x, y + rh - el["stroke_width"] * scale, x + rw, y + rh, stroke)
                cv.fill_rect(x, y, x + el["stroke_width"] * scale, y + rh, stroke)
                cv.fill_rect(x + rw - el["stroke_width"] * scale, y, x + rw, y + rh, stroke)
        elif kind in ("circle", "ellipse"):
            cx, cy = sx(el["cx"]), sx(el["cy"])
            rx = sx(el["r"] if kind == "circle" else el["rx"])
            ry = sx(el["r"] if kind == "circle" else el["ry"])
            cv.fill_ellipse(cx, cy, rx, ry, fill)
            if el["stroke"] != "none":
                cv.stroke_ellipse(cx, cy, rx, ry, stroke, max(1.0, el["stroke_width"] * scale))
        elif kind in ("line", "arrow"):
            x1, y1, x2, y2 = sx(el["x1"]), sx(el["y1"]), sx(el["x2"]), sx(el["y2"])
            cv.stroke_seg(x1, y1, x2, y2, stroke, max(1.0, el["stroke_width"] * scale))
            if kind == "arrow":
                head = _arrow_head(x2, y2, x2 - x1, y2 - y1, el["arrow_size"] * scale)
                cv.fill_poly(head, stroke)
        elif kind in ("polygon", "polyline"):
            pts = [(sx(p[0]), sx(p[1])) for p in el["points"]]
            if len(pts) >= 2:
                if kind == "polygon":
                    cv.fill_poly(pts, fill)
                for i in range(len(pts) - 1):
                    cv.stroke_seg(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                                  stroke, max(1.0, el["stroke_width"] * scale))
        elif kind == "text":
            cv.text(sx(el["x"]), sx(el["y"]) - 6 * max(1, int(round(el["font_size"] / 7.0))) * scale,
                    el["text"], el["font_size"] * scale, el["anchor"],
                    parse_color(el["fill"], (17, 17, 17)), el["bold"], el["italic"])

    data = _png_bytes(w, h, cv.buf)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(data)
    return w, h


# --------------------------------------------------------------------------- #
# 导出：外部工具优先，内置确定性渲染兜底
# --------------------------------------------------------------------------- #

EXTERNAL_TOOLS = ("rsvg-convert", "cairosvg", "inkscape", "magick", "convert")


def _find_external():
    tools = []
    for name in EXTERNAL_TOOLS:
        p = shutil.which(name)
        if p:
            tools.append(name)
    return tools


def _try_rsvg(svg, fmt, out, w=None, h=None):
    exe = shutil.which("rsvg-convert")
    if not exe:
        return False
    cmd = [exe, "-f", fmt]
    if fmt == "png" and w and h:
        cmd += ["-w", str(w), "-h", str(h)]
    cmd += ["-o", out, svg]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _try_cairo(svg, fmt, out):
    exe = shutil.which("cairosvg")
    if not exe:
        return False
    cmd = [exe, svg, "-o", out]
    if fmt == "png":
        cmd += ["-f", "png"]
    elif fmt == "pdf":
        cmd += ["-f", "pdf"]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _try_inkscape(svg, fmt, out):
    exe = shutil.which("inkscape")
    if not exe:
        return False
    cmd = [exe, svg, "--export-filename=" + out]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _try_magick(svg, fmt, out):
    for name in ("magick", "convert"):
        exe = shutil.which(name)
        if not exe:
            continue
        cmd = [exe, "-density", "300", svg, out]
        try:
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False


def export_svg(svg_path, spec_path, out_dir, work_dir, engine="auto"):
    records = []
    svg_name = os.path.splitext(os.path.basename(svg_path))[0]
    spec = load_json(spec_path, None) if spec_path and os.path.exists(spec_path) else None
    normalized = normalize_spec(spec) if spec else normalize_spec({})
    meta = normalized["meta"]
    scale = meta["png_scale"]
    png_w = max(1, int(round(meta["width"] * scale)))
    png_h = max(1, int(round(meta["height"] * scale)))

    png_path = os.path.join(out_dir, svg_name + ".png")
    pdf_path = os.path.join(out_dir, svg_name + ".pdf")
    tools = _find_external()

    def builtin_png():
        w, h = write_png_builtin(normalized, png_path)
        return {"path": os.path.basename(png_path), "format": "png", "width_px": w,
                "height_px": h, "dpi": meta["dpi"], "color_space": meta["color_space"],
                "font_check": "rasterized", "tool": "builtin-png", "engine": "builtin",
                "deterministic": True, "note": "内置确定性渲染；非 ASCII 字符以占位/近似字形呈现"}

    def builtin_pdf():
        missing = write_pdf_builtin(normalized, pdf_path)
        note = "内置向量 PDF，标准 Helvetica（非嵌入）"
        if missing:
            note += "；以下字符超出 Latin-1 以 '?' 替代：" + "".join(sorted(missing))
        return {"path": os.path.basename(pdf_path), "format": "pdf", "tool": "builtin-pdf",
                "engine": "builtin", "deterministic": True, "font_check": "standard-font",
                "note": note}

    # PDF
    pdf_rec = None
    if engine in ("auto", "external"):
        for fn in (_try_rsvg, _try_cairo, _try_inkscape, _try_magick):
            if fn(svg_path, "pdf", pdf_path):
                pdf_rec = {"path": os.path.basename(pdf_path), "format": "pdf",
                           "tool": fn.__name__.replace("_try_", ""), "engine": "external",
                           "deterministic": False, "font_check": "tool-dependent",
                           "note": "外部渲染器导出"}
                break
    if pdf_rec is None and engine in ("auto", "builtin") and spec is not None:
        pdf_rec = builtin_pdf()
    if pdf_rec is None:
        pdf_rec = {"path": os.path.basename(pdf_path), "format": "pdf", "status": "failed",
                   "reason": "无可用导出器且无 figure_spec.json，无法生成 PDF", "engine": engine}
    records.append(pdf_rec)

    # PNG
    png_rec = None
    if engine in ("auto", "external"):
        for fn in (_try_rsvg, _try_cairo, _try_magick):
            if fn(svg_path, "png", png_path, png_w, png_h) if fn.__name__ == "_try_rsvg" else fn(svg_path, "png", png_path):
                png_rec = {"path": os.path.basename(png_path), "format": "png",
                           "width_px": png_w, "height_px": png_h, "dpi": meta["dpi"],
                           "color_space": meta["color_space"], "font_check": "rasterized",
                           "tool": fn.__name__.replace("_try_", ""), "engine": "external",
                           "deterministic": False, "note": "外部渲染器导出"}
                break
    if png_rec is None and engine in ("auto", "builtin") and spec is not None:
        png_rec = builtin_png()
    if png_rec is None:
        png_rec = {"path": os.path.basename(png_path), "format": "png", "status": "failed",
                   "reason": "无可用导出器且无 figure_spec.json，无法生成 PNG", "engine": engine}
    records.append(png_rec)

    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "engine": engine, "tools": tools})
    return records


# --------------------------------------------------------------------------- #
# 文件检查（题名「规范导出与文件检查」的核心）
# --------------------------------------------------------------------------- #


def check_svg(path):
    inv = svg_inventory(path)
    ok = inv.get("valid") and inv.get("width") and inv.get("height")
    return {"ok": bool(ok), "inventory": inv}


def check_png(path):
    res = {"ok": False}
    if not os.path.exists(path):
        res["error"] = "missing"
        return res
    with open(path, "rb") as f:
        head = f.read(8)
    if head != b"\x89PNG\r\n\x1a\n":
        res["error"] = "bad magic"
        return res
    with open(path, "rb") as f:
        f.read(8)
        length, typ = struct.unpack(">I4s", f.read(8))
        if typ != b"IHDR":
            res["error"] = "no IHDR"
            return res
        w, h, depth, ctype = struct.unpack(">IIBB", f.read(10))
    res.update({"ok": True, "width_px": w, "height_px": h, "bit_depth": depth,
                "color_type": ctype})
    return res


def check_pdf(path):
    res = {"ok": False}
    if not os.path.exists(path):
        res["error"] = "missing"
        return res
    with open(path, "rb") as f:
        head = f.read(5)
        body = f.read()
    if head != b"%PDF-":
        res["error"] = "bad magic"
        return res
    if not body.rstrip().endswith(b"%%EOF"):
        res["error"] = "no %%EOF"
        return res
    pages = len(re.findall(rb"/Type\s*/Page[^s]", body))
    res.update({"ok": True, "pages": max(1, pages), "bytes": os.path.getsize(path)})
    return res


def run_checks(result_path, output_dir, spec_path):
    result = load_json(result_path, {}) or {}
    checks = {}
    svg_path = os.path.join(output_dir, "figure.svg")
    png_path = os.path.join(output_dir, "figure.png")
    pdf_path = os.path.join(output_dir, "figure.pdf")
    checks["svg"] = check_svg(svg_path) if os.path.exists(svg_path) else {"ok": False, "error": "missing"}
    checks["png"] = check_png(png_path) if os.path.exists(png_path) else {"ok": False, "error": "missing"}
    checks["pdf"] = check_pdf(pdf_path) if os.path.exists(pdf_path) else {"ok": False, "error": "missing"}
    # 尺寸一致性：PNG 宽高 vs SVG 声明尺寸（png_scale=1 时相等）
    if checks["svg"].get("ok") and checks["png"].get("ok"):
        try:
            sw = int(float(str(checks["svg"]["inventory"]["width"]).replace("px", "")))
            sh = int(float(str(checks["svg"]["inventory"]["height"]).replace("px", "")))
            pw, ph = checks["png"]["width_px"], checks["png"]["height_px"]
            checks["dimension_consistency"] = {"ok": (abs(sw - pw) <= 2 and abs(sh - ph) <= 2),
                                               "svg": [sw, sh], "png": [pw, ph]}
        except (ValueError, TypeError):
            checks["dimension_consistency"] = {"ok": False, "note": "无法解析尺寸"}
    else:
        checks["dimension_consistency"] = {"ok": False, "note": "SVG 或 PNG 不可用"}
    # 契约完整
    required = result.get("runtime", {}).get("contract_required", [])
    missing = [k for k in required if k not in result]
    checks["contract"] = {"ok": not missing, "required": required, "missing": missing}
    # 确定性：重渲染 SVG 比较哈希
    if spec_path and os.path.exists(spec_path):
        spec = load_json(spec_path, None)
        if spec:
            import tempfile
            tmp = os.path.join(tempfile.gettempdir(), "figure_render_check.svg")
            render_svg(spec, tmp)
            try:
                a = open(svg_path, "rb").read()
                b = open(tmp, "rb").read()
                checks["determinism"] = {"ok": a == b, "svg_sha": sha_hex(a.decode("utf-8", "replace")),
                                         "render_sha": sha_hex(b.decode("utf-8", "replace"))}
            except OSError:
                checks["determinism"] = {"ok": False, "error": "读文件失败"}
    return checks


# --------------------------------------------------------------------------- #
# 收尾合并
# --------------------------------------------------------------------------- #


def merge_result(result_path, evidence_path, spec_path, work_dir, checks_path=None):
    result = load_json(result_path, None) or {}
    evidence = load_json(evidence_path, []) if evidence_path and os.path.exists(evidence_path) else []
    spec = load_json(spec_path, None) if spec_path and os.path.exists(spec_path) else None
    if not isinstance(evidence, list):
        evidence = []

    output_dir = os.path.dirname(os.path.abspath(result_path))
    checks = run_checks(result_path, output_dir, spec_path)
    save_json(os.path.join(work_dir, "file_checks.json"), checks)

    result["evidence_map"] = evidence
    result["file_checks"] = checks
    if spec is not None:
        result["figure_spec"] = normalize_spec(spec)

    # provenance 从 evidence_map 反向生成，保证图元与证据互指
    proven = []
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        for m in (ev.get("maps_to") or []):
            proven.append({"element": m, "kind": ev.get("claim_kind", "element"),
                           "evidence_id": ev.get("id", ""),
                           "source_ref": ev.get("source_ref", ""),
                           "mapping": ev.get("claim", ""),
                           "version": "v1", "confirmed": ev.get("status") == "confirmed"})
    result["provenance"] = proven

    # sources 从 evidence_map 去重
    src_map = {}
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        ref = ev.get("source_ref") or "unknown"
        src_map.setdefault(ref, {"ref": ref, "locator": ev.get("locator", {}),
                                 "used_for": ev.get("claim_kind", "")})
    result["sources"] = list(src_map.values())

    # 状态判定
    svg_ok = checks.get("svg", {}).get("ok")
    contract_ok = checks.get("contract", {}).get("ok")
    has_data = bool(evidence) or bool(spec and (spec.get("elements") or spec.get("legend")))
    if not svg_ok:
        result["status"] = "failed"
    elif not has_data:
        result["status"] = "insufficient_evidence"
        result["uncertainty"].append({"item": "figure_spec/evidence_map",
                                      "reason": "未提供可绘图的实体与证据",
                                      "impact": "无图面内容", "mitigation": "补充材料后重跑"})
    elif contract_ok:
        result["status"] = "complete"
    else:
        result["status"] = "partial"

    # 产物清单
    files = sorted(f for f in os.listdir(output_dir)
                   if f.lower().endswith((".svg", ".png", ".pdf")))
    result["primary_outputs"] = [{"path": f, "kind": f.rsplit(".", 1)[-1].lower()}
                                 for f in files if f.endswith(".svg")]
    result["editable_source_files"] = [{"path": f, "kind": "svg", "layers": True,
                                        "editable_text": True, "note": "分层可编辑源文件"}
                                       for f in files if f.endswith(".svg")]
    result["export_files"] = checks_export_records(result_path, work_dir, output_dir)

    # 指纹（锁定除墙钟字段外的全部内容）
    fingerprint_payload = canonical_json({
        "evidence": evidence, "spec": normalize_spec(spec) if spec else None,
        "sources": result.get("sources"), "file_checks": checks,
        "case_id": result.get("case_id"),
    })
    result["runtime"]["build_fingerprint"] = sha_hex(fingerprint_payload)
    result["runtime"]["finished_at"] = now_iso()
    result["change_log"].append({"seq": len(result.get("change_log", [])),
                                 "time": now_iso(), "action": "finalize",
                                 "detail": "合并 evidence/provenance/checks，置 status=%s" % result["status"]})
    save_json(result_path, result)
    return result


def checks_export_records(result_path, work_dir, output_dir):
    rec = load_json(os.path.join(work_dir, "export_records.json"), None) or {}
    records = rec.get("records") or []
    if not records:
        return []
    out = []
    for r in records:
        item = {k: v for k, v in r.items() if k not in ("engine", "deterministic")}
        out.append(item)
    return out
