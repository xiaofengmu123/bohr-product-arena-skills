#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — deterministic implementation for series-figure-style-engine.

Design invariants
-----------------
1. Standard library only; no network, no binary dependencies.
2. Same substantive input -> same substantive output. JSON is serialised with
   ``sort_keys=True`` and a trailing newline; SVG layout is computed from fixed
   coordinates in ``figure_spec`` (no randomness, no timestamps in content).
   Only ``runtime`` and ``change_log`` timestamps are permitted to vary, and the
   deterministic ``fingerprint()`` excludes them.
3. Robust degradation: empty input, bad JSON and bad encodings are recorded in
   ``errors``/``degradations`` instead of crashing; an initial partial skeleton
   is always written first.
"""

import hashlib
import json
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SCHEMA_STYLE = "style-config/v1"
SCHEMA_ASSET = "asset-mapping/v1"
SCHEMA_SPEC = "figure-spec/v1"

ALLOWED_STATUS = {
    "complete", "partial", "failed", "insufficient_evidence", "ok", "input_error",
}

# Fields that legitimately vary between two runs of the same input; excluded
# from the determinism fingerprint.
RUNTIME_FIELDS = {"runtime", "change_log"}

_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
_VECTOR_EXT = {".svg", ".eps", ".ai"}
_PDF_EXT = {".pdf"}
_TEXT_EXT = {".md", ".txt", ".json", ".csv", ".yaml", ".yml", ".tsv"}


def now_iso():
    """UTC timestamp for runtime metadata only (never part of content)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# I/O helpers (tolerant, deterministic)
# --------------------------------------------------------------------------- #
def read_text(path):
    """Read text with BOM / encoding fallback. Returns (text, warning-or-None)."""
    for enc in ("utf-8-sig", "utf-8"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            return None, f"unreadable {path}: {exc}"
    try:
        with open(path, "r", encoding="latin-1") as fh:
            return fh.read(), f"decoded as latin-1 fallback: {path}"
    except OSError as exc:
        return None, f"unreadable {path}: {exc}"


def read_json_safe(path):
    """Return (parsed, warnings). Never raises."""
    if not os.path.isfile(path):
        return None, [f"missing file: {path}"]
    txt, warn = read_text(path)
    if txt is None:
        return None, [warn or f"unreadable {path}"]
    warnings = [warn] if warn else []
    try:
        return json.loads(txt), warnings
    except (json.JSONDecodeError, ValueError) as exc:
        return None, warnings + [f"bad JSON {path}: {exc}"]


def write_json(path, obj):
    """Atomic, deterministic JSON write (sorted keys, trailing newline)."""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    if not data.endswith("\n"):
        data += "\n"
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(data)
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# Input discovery / case contract
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """Locate case.json, task.md and material files. Deterministic order."""
    input_dir = input_dir or "/input"
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        warnings.append(f"input directory missing: {input_dir}")
        return case_path, task_path, materials, warnings
    for name in sorted(os.listdir(input_dir)):
        if name in ("case.json", "task.md"):
            continue
        path = os.path.join(input_dir, name)
        if os.path.isfile(path):
            materials.append(path)
    if not os.path.isfile(case_path):
        warnings.append("case.json missing")
    if not os.path.isfile(task_path):
        warnings.append("task.md missing")
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    """Read case.json; extract case_id and output_contract keys. Never raises."""
    summary = {"case_id": "unknown", "output_contract": None, "case": None,
               "case_path": case_path}
    warnings = []
    data, warns = read_json_safe(case_path)
    warnings.extend(warns)
    if isinstance(data, dict):
        summary["case_id"] = (data.get("id") or data.get("case_id")
                              or data.get("caseId") or "unknown")
        summary["output_contract"] = (data.get("output_contract")
                                      or data.get("outputContract"))
        summary["case"] = data
    return summary, warnings


def contract_keys(contract):
    """Normalise output_contract (dict / {"fields": [...]} / list) to key list."""
    keys = []
    if isinstance(contract, dict):
        fields = contract.get("fields")
        if isinstance(fields, list):
            keys = _field_names(fields)
        else:
            keys = sorted(contract.keys())
    elif isinstance(contract, list):
        keys = _field_names(contract)
    return [k for k in keys if isinstance(k, str) and k]


def _field_names(items):
    names = []
    for item in items:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict):
            names.append(item.get("name") or item.get("key") or item.get("id"))
    return [n for n in names if n]


def classify_material(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in _IMAGE_EXT:
        return "image"
    if ext in _VECTOR_EXT:
        return "vector"
    if ext in _PDF_EXT:
        return "pdf"
    if ext in _TEXT_EXT:
        return "text"
    return "other"


# --------------------------------------------------------------------------- #
# Result skeleton (contract echo + standard fields)
# --------------------------------------------------------------------------- #
def make_skeleton(summary, started_at, has_case=False):
    """Build the standard result envelope and echo all output_contract keys."""
    res = {
        "case_id": summary.get("case_id") or "unknown",
        "status": "partial" if has_case else "insufficient_evidence",
        "primary_outputs": [],
        "figures": [],
        "asset_mapping": {"path": "", "schema": SCHEMA_ASSET,
                          "assets": [], "stage_mapping": []},
        "style_config": {"path": "", "schema": SCHEMA_STYLE},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "initial partial skeleton; to be refined incrementally"}],
        "runtime": {"started_at": started_at, "case_keys": []},
    }
    keys = contract_keys(summary.get("output_contract"))
    res["runtime"]["case_keys"] = keys
    # Standard fields that share a contract key already satisfy the echo;
    # unknown keys are echoed as null so the contract is never dropped.
    for key in keys:
        if key not in res:
            res[key] = None
    return res


# --------------------------------------------------------------------------- #
# Style defaults
# --------------------------------------------------------------------------- #
def default_style():
    return {
        "schema": SCHEMA_STYLE,
        "palette": {
            "background": "#ffffff",
            "text": "#1a1a1a",
            "node_fill": "#eef3fb",
            "node_stroke": "#2b5c8a",
            "edge_stroke": "#4a4a4a",
        },
        "font": {
            "family": "Arial, Helvetica, sans-serif",
            "size": 14,
            "label_size": 12,
            "title_size": 16,
        },
        "line": {"node_width": 1.6, "edge_width": 1.8},
        "arrow": {"type": "closed", "size": 9},
        "object_classes": {},
        "_note": "object_classes keyed by object class name; missing classes fall "
                 "back to palette.node_fill / node_stroke and shape=ellipse",
    }


# --------------------------------------------------------------------------- #
# Deterministic SVG rendering
# --------------------------------------------------------------------------- #
def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _esc(value):
    if value is None:
        return ""
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _shape_geom(shape, x, y, w, h):
    cx = x + w / 2.0
    cy = y + h / 2.0
    if shape == "rect":
        return {"tag": "rect",
                "attrs": f'x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}"'}
    if shape in ("roundrect", "rounded-rect", "rounded"):
        r = min(w, h) * 0.2
        return {"tag": "rect",
                "attrs": f'x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" '
                         f'rx="{r:g}" ry="{r:g}"'}
    if shape == "circle":
        r = min(w, h) / 2.0
        return {"tag": "circle", "attrs": f'cx="{cx:g}" cy="{cy:g}" r="{r:g}"'}
    if shape == "diamond":
        pts = f"{cx:g},{y:g} {x + w:g},{cy:g} {cx:g},{y + h:g} {x:g},{cy:g}"
        return {"tag": "polygon", "attrs": f'points="{pts}"'}
    if shape == "hexagon":
        hw, hh = w / 2.0, h / 2.0
        pts = (f"{cx - hw / 2:g},{y:g} {cx + hw / 2:g},{y:g} "
               f"{x + w:g},{cy:g} {cx + hw / 2:g},{y + h:g} "
               f"{cx - hw / 2:g},{y + h:g} {x:g},{cy:g}")
        return {"tag": "polygon", "attrs": f'points="{pts}"'}
    return {"tag": "ellipse",
            "attrs": f'cx="{cx:g}" cy="{cy:g}" rx="{w / 2:g}" ry="{h / 2:g}"'}


def _evidence_attr(evids):
    if not evids:
        return ""
    joined = ",".join(str(v) for v in evids)
    return f' data-evidence-id="{_esc(joined)}"'


def _node_elements(node, classes, node_fill, node_stroke, node_sw, text_color,
                   font_family, font_size, label_size):
    if not isinstance(node, dict):
        return []
    cls = node.get("object_class") or "default"
    cls_style = classes.get(cls, {}) if isinstance(classes, dict) else {}
    shape = cls_style.get("shape") or node.get("shape") or "ellipse"
    fill = cls_style.get("fill") or node_fill
    stroke = cls_style.get("stroke") or node_stroke
    sw = _num(cls_style.get("sw"), node_sw)
    x = _num(node.get("x"))
    y = _num(node.get("y"))
    w = _num(node.get("w"), 80)
    h = _num(node.get("h"), 60)
    cx, cy = x + w / 2.0, y + h / 2.0
    nid = _esc(node.get("id", ""))
    attrs = (f'data-object-id="{nid}"'
             + _evidence_attr(node.get("evidence_ids")))
    geom = _shape_geom(shape, x, y, w, h)
    out = [f'<{geom["tag"]} {geom["attrs"]} fill="{fill}" stroke="{stroke}" '
           f'stroke-width="{sw:g}" {attrs}/>']
    label = node.get("label") or ""
    out.append(f'<text x="{cx:g}" y="{cy:g}" text-anchor="middle" '
               f'dominant-baseline="middle" font-family="{_esc(font_family)}" '
               f'font-size="{font_size:g}" fill="{text_color}" '
               f'data-object-id="{nid}" data-kind="label">{_esc(label)}</text>')
    sub = node.get("sub") or ""
    if sub:
        out.append(f'<text x="{cx:g}" y="{cy + font_size + 2:g}" '
                   f'text-anchor="middle" font-family="{_esc(font_family)}" '
                   f'font-size="{label_size:g}" fill="{text_color}" '
                   f'data-object-id="{nid}" data-kind="sublabel">{_esc(sub)}</text>')
    return out


def _edge_elements(edge, nodes_by_id, edge_stroke, edge_sw, arrow_type, fid):
    if not isinstance(edge, dict):
        return []
    frm = nodes_by_id.get(edge.get("from"))
    to = nodes_by_id.get(edge.get("to"))
    if not frm or not to:
        return []
    x1 = _num(frm.get("x")) + _num(frm.get("w"), 80) / 2.0
    y1 = _num(frm.get("y")) + _num(frm.get("h"), 60) / 2.0
    x2 = _num(to.get("x")) + _num(to.get("w"), 80) / 2.0
    y2 = _num(to.get("y")) + _num(to.get("h"), 60) / 2.0
    direction = edge.get("direction") or "forward"
    eid = _esc(edge.get("id", ""))
    attrs = (f'data-object-id="{eid}"'
             + _evidence_attr(edge.get("evidence_ids")))
    start, end = "", ""
    if arrow_type != "none":
        if direction == "bidirectional":
            start = f'marker-start="url(#arr-{fid})" '
            end = f'marker-end="url(#arr-{fid})" '
        elif direction == "backward":
            start = f'marker-start="url(#arr-{fid})" '
        else:
            end = f'marker-end="url(#arr-{fid})" '
    out = [f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" '
           f'stroke="{edge_stroke}" stroke-width="{edge_sw:g}" '
           f'{start}{end}{attrs}/>']
    label = edge.get("label")
    if label:
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        out.append(f'<text x="{mx:g}" y="{my - 4:g}" text-anchor="middle" '
                   f'font-size="11" fill="{edge_stroke}" data-object-id="{eid}" '
                   f'data-kind="edge-label">{_esc(label)}</text>')
    return out


def render_svg_string(fig, style):
    style = style or {}
    palette = style.get("palette", {}) or {}
    font = style.get("font", {}) or {}
    line = style.get("line", {}) or {}
    arrow = style.get("arrow", {}) or {}
    classes = style.get("object_classes", {}) or {}

    bg = palette.get("background", "#ffffff")
    text_color = palette.get("text", "#1a1a1a")
    node_fill = palette.get("node_fill", "#eef3fb")
    node_stroke = palette.get("node_stroke", "#2b5c8a")
    edge_stroke = palette.get("edge_stroke", "#4a4a4a")
    font_family = font.get("family", "Arial, Helvetica, sans-serif")
    font_size = _num(font.get("size"), 14)
    label_size = _num(font.get("label_size"), 12)
    title_size = _num(font.get("title_size"), 16)
    node_sw = _num(line.get("node_width"), 1.6)
    edge_sw = _num(line.get("edge_width"), 1.8)
    arrow_type = arrow.get("type", "closed")
    arrow_size = _num(arrow.get("size"), 9)

    vb_w = _num((fig.get("viewbox") or {}).get("w"), 800)
    vb_h = _num((fig.get("viewbox") or {}).get("h"), 600)
    title = fig.get("title", "")
    fid = _esc(fig.get("figure_id", "fig"))

    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
             f'width="{vb_w:g}" height="{vb_h:g}" viewBox="0 0 {vb_w:g} {vb_h:g}" '
             f'data-figure-id="{fid}">',
             f'<title>{_esc(title)}</title>']
    if arrow_type != "none":
        fill = edge_stroke
        d = f"M0,0 L{arrow_size:g},{arrow_size / 2:g} L0,{arrow_size:g} z"
        parts.append("<defs>")
        parts.append(f'<marker id="arr-{fid}" viewBox="0 0 {arrow_size:g} {arrow_size:g}" '
                     f'refX="{arrow_size:g}" refY="{arrow_size / 2:g}" '
                     f'markerWidth="{arrow_size:g}" markerHeight="{arrow_size:g}" '
                     f'orient="auto-start-reverse"><path d="{d}" fill="{fill}"/></marker>')
        parts.append("</defs>")
    parts.append(f'<rect x="0" y="0" width="{vb_w:g}" height="{vb_h:g}" '
                 f'fill="{bg}"/>')

    nodes = [n for n in (fig.get("nodes") or []) if isinstance(n, dict)]
    nodes_by_id = {n.get("id"): n for n in nodes if n.get("id")}
    for edge in (fig.get("edges") or []):
        parts.extend(_edge_elements(edge, nodes_by_id, edge_stroke, edge_sw,
                                    arrow_type, fid))
    for node in nodes:
        parts.extend(_node_elements(node, classes, node_fill, node_stroke,
                                    node_sw, text_color, font_family, font_size,
                                    label_size))
    if title:
        parts.append(f'<text x="{vb_w / 2:g}" y="24" text-anchor="middle" '
                     f'font-family="{_esc(font_family)}" font-size="{title_size:g}" '
                     f'fill="{text_color}" data-kind="title">{_esc(title)}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def render_svgs(spec_path, style_path, out_dir):
    spec, warns = read_json_safe(spec_path)
    if spec is None:
        return [], "spec unreadable: " + "; ".join(warns)
    style = default_style()
    if style_path and os.path.isfile(style_path):
        loaded, _ = read_json_safe(style_path)
        if isinstance(loaded, dict):
            style = loaded
    figures = spec.get("figures") if isinstance(spec, dict) else None
    if not isinstance(figures, list):
        return [], "spec.figures must be a list"
    os.makedirs(out_dir, exist_ok=True)
    produced = []
    for fig in figures:
        if not isinstance(fig, dict):
            continue
        fid = fig.get("figure_id") or "figure"
        name = fid if fid.endswith(".svg") else f"{fid}.svg"
        with open(os.path.join(out_dir, name), "w", encoding="utf-8",
                  newline="\n") as fh:
            fh.write(render_svg_string(fig, style))
        produced.append(name)
    return produced, None


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def _validate_data(data, output_dir, contract_keys_list):
    errors = []
    if not data.get("case_id"):
        errors.append("case_id missing or empty")
    status = data.get("status")
    if status not in ALLOWED_STATUS:
        errors.append(f"unknown status: {status!r}")
    for key in (contract_keys_list or []):
        if key not in data:
            errors.append(f"output_contract key missing: {key}")
    for po in data.get("primary_outputs") or []:
        if not isinstance(po, dict):
            continue
        path = po.get("path") or ""
        full = path if os.path.isabs(path) else os.path.join(output_dir, path)
        if not os.path.isfile(full):
            errors.append(f"primary output missing: {path}")
            continue
        kind = po.get("kind", "")
        if kind == "svg":
            try:
                ET.parse(full)
            except Exception as exc:
                errors.append(f"SVG not parseable: {path}: {exc}")
        elif kind == "png":
            with open(full, "rb") as fh:
                if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                    errors.append(f"PNG magic mismatch: {path}")
    for ev in data.get("evidence_map") or []:
        if not isinstance(ev, dict):
            continue
        ident = ev.get("id", "?")
        if not ev.get("locator") and not ev.get("quote"):
            errors.append(f"evidence item missing locator and quote: {ident}")
        elif not ev.get("locator"):
            errors.append(f"evidence item missing locator: {ident}")
        elif not ev.get("quote"):
            errors.append(f"evidence item missing quote: {ident}")
    if status == "complete":
        if not data.get("primary_outputs"):
            errors.append("status=complete but primary_outputs empty")
        if data.get("errors"):
            errors.append("status=complete but errors non-empty")
    return errors


def validate_result(result_path, output_dir, contract_keys_list=None):
    if not os.path.isfile(result_path):
        return ["result.json missing"], []
    data, warns = read_json_safe(result_path)
    if data is None:
        return ["result.json not parseable"], warns
    if not isinstance(data, dict):
        return ["result.json must be a JSON object"], warns
    errors = _validate_data(data, output_dir, contract_keys_list)
    return errors, warns


# --------------------------------------------------------------------------- #
# Output collection / finalize
# --------------------------------------------------------------------------- #
def collect_outputs(out_dir):
    items = []
    if not os.path.isdir(out_dir):
        return items
    kinds = {".svg": "svg", ".png": "png", ".pdf": "pdf", ".json": "json",
             ".md": "md"}
    for name in sorted(os.listdir(out_dir)):
        if name == "result.json":
            continue
        path = os.path.join(out_dir, name)
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(name)[1].lower()
        items.append({"path": name, "kind": kinds.get(ext, "file")})
    return items


def finalize_result(result_path, evidence_path, assets_path, style_path,
                    spec_path, out_dir, contract_keys_list):
    data, warns = read_json_safe(result_path)
    if data is None:
        return None, "result.json unreadable: " + "; ".join(warns)
    if evidence_path and os.path.isfile(evidence_path):
        ev, _ = read_json_safe(evidence_path)
        if isinstance(ev, list):
            data["evidence_map"] = ev
        elif isinstance(ev, dict):
            data["evidence_map"] = ev.get("evidence_map") or ev.get("items") or []
    if assets_path and os.path.isfile(assets_path):
        am, _ = read_json_safe(assets_path)
        if isinstance(am, dict):
            merged = dict(data.get("asset_mapping") or {})
            merged.update(am)
            merged["path"] = os.path.basename(assets_path)
            data["asset_mapping"] = merged
    if style_path and os.path.isfile(style_path):
        st, _ = read_json_safe(style_path)
        if isinstance(st, dict):
            merged = dict(data.get("style_config") or {})
            merged.update(st)
            merged["path"] = os.path.basename(style_path)
            data["style_config"] = merged
    if spec_path and os.path.isfile(spec_path):
        sp, _ = read_json_safe(spec_path)
        if isinstance(sp, dict) and isinstance(sp.get("figures"), list):
            fig_rows = []
            for f in sp["figures"]:
                if not isinstance(f, dict):
                    continue
                fid = f.get("figure_id", "")
                svg_name, png_name = f"{fid}.svg", f"{fid}.png"
                fig_rows.append({
                    "figure_id": fid,
                    "source_ref": f.get("source_ref", ""),
                    "svg": svg_name if os.path.isfile(os.path.join(out_dir, svg_name)) else None,
                    "png": png_name if os.path.isfile(os.path.join(out_dir, png_name)) else None,
                })
            data["figures"] = fig_rows
    outputs = collect_outputs(out_dir)
    if outputs:
        data["primary_outputs"] = outputs
    errors = _validate_data(data, out_dir, contract_keys_list)
    missing = [f.get("figure_id") for f in data.get("figures", [])
               if not f.get("svg") or not f.get("png")]
    if missing:
        data.setdefault("uncertainty", []).append(
            "missing SVG or PNG preview for figures: " + ", ".join(missing))
    if not errors and data.get("primary_outputs") and not missing:
        data["status"] = "complete"
    else:
        data["status"] = "partial"
    write_json(result_path, data)
    return data, None


# --------------------------------------------------------------------------- #
# Determinism fingerprint
# --------------------------------------------------------------------------- #
def stable_subset(obj):
    if isinstance(obj, dict):
        return {k: stable_subset(v) for k, v in obj.items()
                if k not in RUNTIME_FIELDS}
    if isinstance(obj, list):
        return [stable_subset(v) for v in obj]
    return obj


def fingerprint(obj):
    payload = json.dumps(stable_subset(obj), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
