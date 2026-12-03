#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — figure-series-contract 的确定性实现。

职责：输入发现、output_contract 归一化与逐字段回填、结果骨架、可编辑 SVG 渲染、
提示词组合、结果校验与合并。本文件被 scripts/main.py 与 scripts/selftest.py 引用，
只依赖 Python 标准库。所有读取容错 BOM/坏 JSON，所有写入先建目录并统一 utf-8。
"""

import json
import os
import re
from datetime import datetime, timezone

SKILL_NAME = "figure-series-contract"
STATUS_VALUES = {"complete", "partial", "failed", "insufficient_evidence", "ok", "input_error"}
CORE_FIELDS = {
    "case_id", "status", "primary_outputs", "figures", "sources",
    "uncertainty", "pending_human", "errors", "degradations",
    "change_log", "runtime", "_contract",
}
_MAX_TEXT_BYTES = 2 * 1024 * 1024


# --------------------------------------------------------------------------- #
# 基础 IO
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path, default=None):
    """读取 JSON，容忍 BOM；任何异常返回 (default, error)。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except Exception as exc:  # noqa: BLE001
        return default, str(exc)


def read_text(path, max_bytes=_MAX_TEXT_BYTES):
    """读取文本，容忍编码；超限返回错误，避免一次性读入超大文件。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    if 0 <= size and size > max_bytes:
        return None, "file too large: %d bytes (limit %d)" % (size, max_bytes)
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(), None
    except UnicodeDecodeError as exc:
        try:
            with open(path, "r", encoding="latin-1") as f:
                return f.read(), "decode degraded to latin-1: %s" % exc
        except Exception as exc2:  # noqa: BLE001
            return None, str(exc2)
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def write_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def write_text(path, text):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


# --------------------------------------------------------------------------- #
# 输入发现与解析
# --------------------------------------------------------------------------- #
_EXT_KIND = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image",
    ".gif": "image", ".bmp": "image", ".tif": "image", ".tiff": "image",
    ".svg": "vector", ".pdf": "pdf",
    ".json": "text", ".md": "text", ".txt": "text", ".csv": "text",
    ".yaml": "text", ".yml": "text", ".toml": "text",
}


def classify_material(path):
    return _EXT_KIND.get(os.path.splitext(path)[1].lower(), "other")


def discover_inputs(input_dir):
    """发现 case.json / task.md 与其余材料；缺目录或缺 case.json 仅记 warning。"""
    warnings = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["input dir missing: %s" % input_dir]
    case_path = None
    for name in ("case.json", "input.json"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            case_path = p
            break
    if case_path is None:
        warnings.append("case.json not found in %s" % input_dir)
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(task_path):
        task_path = None
    materials = []
    for root, _dirs, files in os.walk(input_dir):
        for fn in files:
            if fn in ("case.json", "task.md"):
                continue
            materials.append(os.path.join(root, fn))
    return case_path, task_path, sorted(materials), warnings


def parse_case(case_path):
    """解析 case.json，提取 case_id、output_contract、材料路径与原始键。"""
    base = {"ok": False, "error": None, "case_id": None, "output_contract": None,
            "case_keys": [], "materials": []}
    if not case_path or not os.path.isfile(case_path):
        base["error"] = "case.json missing"
        return base
    data, err = read_json(case_path)
    if err:
        base["error"] = "case.json parse failed: %s" % err
        return base
    if not isinstance(data, dict):
        base["error"] = "case.json is not an object"
        return base
    base["ok"] = True
    base["case_keys"] = sorted(str(k) for k in data.keys())
    for k in ("case_id", "caseId", "id", "challenge_id"):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            base["case_id"] = v.strip()
            break
    base["output_contract"] = data.get("output_contract")
    materials = []
    for k in ("materials", "assets", "files", "inputs", "figures"):
        v = data.get(k)
        if isinstance(v, list):
            for item in v:
                if isinstance(item, str):
                    materials.append(item)
                elif isinstance(item, dict):
                    for kk in ("path", "file", "src", "url"):
                        if isinstance(item.get(kk), str):
                            materials.append(item[kk])
        elif isinstance(v, str):
            materials.append(v)
    base["materials"] = materials
    return base


# --------------------------------------------------------------------------- #
# output_contract 归一化与回填（本版核心）
# --------------------------------------------------------------------------- #
def normalize_contract(contract):
    """把任意形态的 output_contract 归一化为 (field_names, template, shape, notes)。

    支持：字段名数组 / 单字符串 / {字段: 描述} 模板 / {properties+required} schema
    / {字段: {type/required/default}} 规格。
    """
    if contract is None:
        return [], {}, "none", ["output_contract absent"]
    if isinstance(contract, list):
        return [str(x) for x in contract if isinstance(x, (str, int))], {}, "list", []
    if isinstance(contract, str):
        return [contract], {}, "string", []
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            props = contract["properties"]
            template = {}
            for k, spec in props.items():
                if isinstance(spec, dict) and "default" in spec:
                    template[k] = spec["default"]
            notes = ["schema.required=%r" % (contract.get("required"),)]
            return list(props.keys()), template, "schema", notes
        if contract and all(isinstance(v, dict) for v in contract.values()):
            template = {}
            for k, spec in contract.items():
                if isinstance(spec, dict) and "default" in spec:
                    template[k] = spec["default"]
            return list(contract.keys()), template, "spec", []
        return list(contract.keys()), dict(contract), "template", []
    return [], {}, "none", ["output_contract unsupported type: %s" % type(contract).__name__]


def _field_default(name, spec):
    if isinstance(spec, dict):
        if "default" in spec:
            return spec["default"]
        t = spec.get("type")
        if isinstance(t, str):
            if t in ("array", "list"):
                return []
            if t in ("object", "dict", "map"):
                return {}
    return None


def backfill_contract(result, case):
    """确保 output_contract 的每个字段都出现在 result 顶层。

    返回 {field_names, template, shape, notes, added, preserved, missing_filled}。
    契约模板值原样保留；缺失字段按类型给 null/[]/{}；核心字段冲突记为 notes。
    """
    contract = case.get("output_contract")
    field_names, template, shape, notes = normalize_contract(contract)
    type_hints = {}
    if isinstance(contract, dict):
        if shape == "schema":
            for k, spec in contract.get("properties", {}).items():
                if isinstance(spec, dict) and "type" in spec:
                    type_hints[k] = spec
        elif shape == "spec":
            for k, spec in contract.items():
                if isinstance(spec, dict):
                    type_hints[k] = spec

    added, preserved, missing_filled, collisions = [], [], [], []
    for k, v in template.items():
        if k not in result:
            result[k] = v
            added.append(k)
        else:
            preserved.append(k)
    for k in field_names:
        if k in CORE_FIELDS:
            collisions.append(k)
        if k not in result:
            dv = _field_default(k, type_hints.get(k))
            result[k] = dv
            if dv is None or dv == [] or dv == {}:
                missing_filled.append(k)
            else:
                added.append(k)
        elif result[k] is None or result[k] == [] or result[k] == {}:
            missing_filled.append(k)
    if collisions:
        notes.append("contract fields collide with core fields: %s" % ", ".join(sorted(collisions)))
    return {"field_names": field_names, "template": template, "shape": shape,
            "notes": notes, "added": added, "preserved": preserved,
            "missing_filled": missing_filled}


def add_change_log(result, action, detail, **extra):
    entry = {"time": now_iso(), "action": action, "detail": detail}
    entry.update(extra)
    if not isinstance(result.get("change_log"), list):
        result["change_log"] = []
    result["change_log"].append(entry)
    return entry


def make_skeleton(case, started_at=None):
    """落盘合法 partial/insufficient 骨架并回填契约（前 3 分钟必须调用一次）。"""
    started_at = started_at or now_iso()
    ok = bool(case.get("ok"))
    case_id = case.get("case_id") or "unknown"
    status = "partial" if ok else "insufficient_evidence"
    res = {
        "case_id": case_id,
        "status": status,
        "primary_outputs": [],
        "figures": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {"started_at": started_at, "skill": SKILL_NAME,
                    "case_keys": case.get("case_keys", [])},
        "_contract": {"fields": [], "shape": "none", "notes": []},
    }
    if not ok:
        res["errors"].append(case.get("error", "input unavailable"))
    info = backfill_contract(res, case)
    res["_contract"] = {
        "fields": info["field_names"],
        "shape": info["shape"],
        "notes": info["notes"],
        "added": info["added"],
        "missing_filled": info["missing_filled"],
    }
    add_change_log(res, "scaffold",
                   "skeleton written; status=%s; contract shape=%s; declared fields=%d"
                   % (res["status"], info["shape"], len(info["field_names"])),
                   status_before=None, status_after=res["status"])
    return res


# --------------------------------------------------------------------------- #
# 风格 / 规格默认值
# --------------------------------------------------------------------------- #
def default_style():
    return {
        "schema": "style-config/v1",
        "palette": {"background": "#ffffff", "primary": "#1f77b4",
                    "accent": "#d62728", "neutral": "#7f7f7f",
                    "edge": "#333333", "text": "#0f172a"},
        "font": {"family": "Arial, sans-serif", "size": 14, "color": "#0f172a"},
        "stroke": {"width": 1.6, "color": "#333333", "join": "round"},
        "object_classes": {
            "node": {"shape": "rect", "fill": "#e8f1fb", "stroke": "#1f77b4"},
            "input": {"shape": "rect", "fill": "#eef7ee", "stroke": "#2ca02c"},
            "output": {"shape": "rect", "fill": "#fdf2e9", "stroke": "#ff7f0e"},
            "process": {"shape": "ellipse", "fill": "#f4eefc", "stroke": "#9467bd"},
        },
        "prompt_style_block": (
            "Maintain one shared visual style across all figures. "
            "Palette background #ffffff, primary #1f77b4, accent #d62728, neutral #7f7f7f. "
            "Sans-serif font, uniform size and weight. Consistent stroke width 1.6 and rounded joins. "
            "Identical object class must use an identical shape, icon, fill and stroke in every figure."
        ),
    }


# --------------------------------------------------------------------------- #
# 可编辑 SVG 渲染（确定性、可重绘）
# --------------------------------------------------------------------------- #
def _esc(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def _safe_name(s):
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(s)).strip("._")
    return s or "figure"


def render_one_svg(fig, style):
    """由 figure 对象（figure_spec 单条）+ style tokens 生成分层可编辑 SVG。"""
    style = style if isinstance(style, dict) else {}
    fig = fig if isinstance(fig, dict) else {}
    font = style.get("font") or {}
    palette = style.get("palette") or {}
    stroke = style.get("stroke") or {}
    classes = style.get("object_classes") or {}
    font_family = font.get("family", "Arial, sans-serif")
    font_size = float(font.get("size", 14))
    bg = palette.get("background", "#ffffff")
    edge_color = stroke.get("color", "#333333")
    text_color = font.get("color", "#0f172a")
    stroke_width = float(stroke.get("width", 1.6))
    default_cls = {"shape": "rect", "fill": "#e8f1fb", "stroke": "#1f77b4"}

    objects = fig.get("objects") if isinstance(fig.get("objects"), list) else []
    relations = fig.get("relations") if isinstance(fig.get("relations"), list) else []

    node_w, node_h = 130, 58
    gap, x0, y_mid, W, H = 90, 70, 190.0, 720, 380
    positions = {}
    for i, obj in enumerate(objects):
        oid = str(obj.get("id") or ("n%d" % (i + 1)))
        x, y = obj.get("x"), obj.get("y")
        if x is None or y is None:
            x, y = float(x0 + i * (node_w + gap)), float(y_mid - node_h / 2)
        positions[oid] = (float(x), float(y),
                          float(obj.get("w", node_w)), float(obj.get("h", node_h)))

    if positions:
        minx = min(p[0] for p in positions.values())
        miny = min(p[1] for p in positions.values())
        maxx = max(p[0] + p[2] for p in positions.values())
        maxy = max(p[1] + p[3] for p in positions.values())
    else:
        minx = miny = maxx = maxy = 0.0
    pad = 40.0
    offx, offy = pad - minx, pad - miny
    vb_w = max(W, (maxx - minx) + 2 * pad)
    vb_h = max(H, (maxy - miny) + 2 * pad)

    L = []
    L.append('<?xml version="1.0" encoding="UTF-8"?>')
    L.append('<svg xmlns="http://www.w3.org/2000/svg" width="%g" height="%g" viewBox="0 0 %g %g">'
             % (vb_w, vb_h, vb_w, vb_h))
    L.append('<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="%s"/></marker></defs>'
             % _esc(edge_color))
    L.append('<rect x="0" y="0" width="%g" height="%g" fill="%s"/>' % (vb_w, vb_h, _esc(bg)))

    title = str(fig.get("title") or fig.get("figure_id") or "figure")
    L.append('<text x="%g" y="26" font-family="%s" font-size="%g" fill="%s" data-figure-title="%s">%s</text>'
             % (pad, _esc(font_family), font_size + 2, _esc(text_color), _esc(title), _esc(title)))

    for rel in relations:
        if not isinstance(rel, dict):
            continue
        frm, to = str(rel.get("from", "")), str(rel.get("to", ""))
        if frm not in positions or to not in positions:
            continue
        fx, fy, fw, fh = positions[frm]
        tx, ty, tw, _th = positions[to]
        x1, y1 = fx + fw + offx, fy + fh / 2 + offy
        x2, y2 = tx + offx, ty + tw / 2 + offy
        L.append('<line x1="%g" y1="%g" x2="%g" y2="%g" stroke="%s" stroke-width="%g" marker-end="url(#arrow)" data-relation-from="%s" data-relation-to="%s"/>'
                 % (x1, y1, x2, y2, _esc(edge_color), stroke_width, _esc(frm), _esc(to)))
        if rel.get("label"):
            L.append('<text x="%g" y="%g" font-family="%s" font-size="%g" fill="%s" text-anchor="middle">%s</text>'
                     % ((x1 + x2) / 2, (y1 + y2) / 2 - 6, _esc(font_family),
                        font_size - 2, _esc(text_color), _esc(rel["label"])))

    for i, obj in enumerate(objects):
        oid = str(obj.get("id") or ("n%d" % (i + 1)))
        cls = str(obj.get("class", "node"))
        cls_spec = classes.get(cls) if isinstance(classes.get(cls), dict) else {}
        cls_spec = cls_spec if isinstance(cls_spec, dict) else {}
        shape = cls_spec.get("shape", default_cls["shape"])
        fill = cls_spec.get("fill", default_cls["fill"])
        outline = cls_spec.get("stroke", default_cls["stroke"])
        label = str(obj.get("label", oid))
        x, y, w, h = positions[oid]
        X, Y = x + offx, y + offy
        attrs = 'data-object-id="%s"' % _esc(oid)
        if obj.get("evidence_id"):
            attrs += ' data-evidence-id="%s"' % _esc(obj["evidence_id"])
        if shape == "ellipse":
            node_svg = ('<ellipse cx="%g" cy="%g" rx="%g" ry="%g" fill="%s" stroke="%s" stroke-width="%g" %s/>'
                        % (X + w / 2, Y + h / 2, w / 2, h / 2, _esc(fill), _esc(outline), stroke_width, attrs))
        elif shape == "diamond":
            node_svg = ('<polygon points="%g,%g %g,%g %g,%g %g,%g" fill="%s" stroke="%s" stroke-width="%g" %s/>'
                        % (X + w / 2, Y, X + w, Y + h / 2, X + w / 2, Y + h, X, Y + h / 2,
                           _esc(fill), _esc(outline), stroke_width, attrs))
        else:
            node_svg = ('<rect x="%g" y="%g" width="%g" height="%g" rx="6" fill="%s" stroke="%s" stroke-width="%g" %s/>'
                        % (X, Y, w, h, _esc(fill), _esc(outline), stroke_width, attrs))
        L.append(node_svg)
        L.append('<text x="%g" y="%g" font-family="%s" font-size="%g" fill="%s" text-anchor="middle" dominant-baseline="middle" data-object-id="%s">%s</text>'
                 % (X + w / 2, Y + h / 2, _esc(font_family), font_size, _esc(text_color), _esc(oid), _esc(label)))

    for lbl in fig.get("labels", []) if isinstance(fig.get("labels"), list) else []:
        if not isinstance(lbl, dict):
            continue
        L.append('<text x="%g" y="%g" font-family="%s" font-size="%g" fill="%s" text-anchor="middle" data-evidence-id="%s">%s</text>'
                 % (float(lbl.get("x", pad)) + offx, float(lbl.get("y", vb_h - 16)) + offy,
                    _esc(font_family), font_size, _esc(text_color),
                    _esc(lbl.get("evidence_id", "")), _esc(lbl.get("text", ""))))

    L.append("</svg>")
    return "\n".join(L)


def render_svgs(spec_path, style_path, out_dir):
    """figure_spec.json + style_config.json → 每图一个可编辑 SVG。"""
    spec, err = read_json(spec_path)
    if err:
        return [], "spec read failed: %s" % err
    style = {}
    if style_path:
        style, err = read_json(style_path)
        if err:
            return [], "style read failed: %s" % err
    figures = spec.get("figures") if isinstance(spec, dict) else None
    if not isinstance(figures, list) or not figures:
        return [], "spec.figures missing or empty"
    os.makedirs(out_dir, exist_ok=True)
    produced = []
    for fig in figures:
        if not isinstance(fig, dict):
            continue
        fid = fig.get("figure_id") or fig.get("id") or "figure"
        path = os.path.join(out_dir, "%s.svg" % _safe_name(fid))
        write_text(path, render_one_svg(fig, style))
        produced.append({"path": os.path.basename(path), "figure_id": str(fid), "kind": "svg"})
    return produced, None


# --------------------------------------------------------------------------- #
# 提示词组合（风格块全图逐字一致）
# --------------------------------------------------------------------------- #
def _style_block(style):
    if isinstance(style, dict) and style.get("prompt_style_block"):
        return style["prompt_style_block"]
    style = style if isinstance(style, dict) else {}
    font = style.get("font") or {}
    palette = style.get("palette") or {}
    stroke = style.get("stroke") or {}
    parts = [
        "Use a single shared visual style for all figures.",
        "Palette: " + json.dumps(palette, ensure_ascii=False),
        "Font: family %s, size %s" % (font.get("family", "Arial, sans-serif"), font.get("size", 14)),
        "Stroke: width %s, rounded joins, standard arrowheads" % stroke.get("width", 1.6),
        "Identical object class must use an identical shape, icon, fill and stroke in every figure.",
    ]
    return " ".join(parts)


def _content_block(fig):
    objects = fig.get("objects") if isinstance(fig.get("objects"), list) else []
    relations = fig.get("relations") if isinstance(fig.get("relations"), list) else []
    counts = {}
    for o in objects:
        cls = o.get("class", "node")
        counts[cls] = counts.get(cls, 0) + 1
    parts = [
        "Figure " + str(fig.get("figure_id", "?")),
        "Objects: " + json.dumps([{"id": o.get("id"), "class": o.get("class"),
                                    "label": o.get("label")} for o in objects], ensure_ascii=False),
        "Counts per class: " + json.dumps(counts, ensure_ascii=False),
        "Relations: " + json.dumps([{"from": r.get("from"), "to": r.get("to"),
                                     "label": r.get("label")} for r in relations], ensure_ascii=False),
        "Preserve exactly (do not alter): " + json.dumps(fig.get("preserve", []), ensure_ascii=False),
        "Do not add, remove or rename objects, values, units, time points or concentrations.",
    ]
    return " ".join(parts)


def compose_prompts(spec, style):
    figures = spec.get("figures") if isinstance(spec, dict) and isinstance(spec.get("figures"), list) else []
    sb = _style_block(style)
    out = []
    for fig in figures:
        cb = _content_block(fig)
        out.append({"figure_id": fig.get("figure_id"), "style_block": sb,
                    "content_block": cb, "prompt": sb + "\n\n" + cb})
    return out


# --------------------------------------------------------------------------- #
# 校验与合并
# --------------------------------------------------------------------------- #
def validate_obj(res, output_dir, expected_fields=None):
    errors, warnings = [], []
    if not isinstance(res, dict):
        return ["result.json is not an object"], []
    if not res.get("case_id"):
        errors.append("missing case_id")
    if res.get("status") not in STATUS_VALUES:
        errors.append("invalid status: %r" % res.get("status"))
    if not isinstance(res.get("change_log"), list):
        errors.append("change_log missing or not a list")
    for k in (expected_fields or []):
        if k not in res:
            errors.append("output_contract field missing: %s" % k)
    for po in res.get("primary_outputs", []):
        if isinstance(po, dict) and po.get("path"):
            p = po["path"]
            if not os.path.isabs(p):
                p = os.path.join(output_dir, p)
            if not os.path.isfile(p):
                errors.append("primary output missing: %s" % po["path"])
    ev = res.get("evidence_map", [])
    if isinstance(ev, list):
        for i, e in enumerate(ev):
            if not isinstance(e, dict):
                warnings.append("evidence_map[%d] is not an object" % i)
                continue
            if not e.get("locator"):
                errors.append("evidence_map[%d] missing locator" % i)
            if not e.get("quote"):
                errors.append("evidence_map[%d] missing quote" % i)
    return errors, warnings


def validate_result(result_path, output_dir, expected_fields=None):
    res, err = read_json(result_path)
    if err:
        return ["result.json unreadable: %s" % err], []
    if not isinstance(res, dict):
        return ["result.json is not an object"], []
    return validate_obj(res, output_dir, expected_fields)


def finalize_result(result_path, evidence_path, assets_path, style_path, spec_path, out_dir):
    """把 evidence/asset_mapping/style_config/spec 合并进 result.json 并重算 status。"""
    res, err = read_json(result_path)
    if err or not isinstance(res, dict):
        return None, "result.json unreadable: %s" % err

    evidence = []
    if evidence_path:
        ev, e2 = read_json(evidence_path)
        if e2:
            res.setdefault("errors", []).append("evidence read failed: %s" % e2)
        elif isinstance(ev, dict) and isinstance(ev.get("evidence"), list):
            evidence = ev["evidence"]
        elif isinstance(ev, list):
            evidence = ev
    res["evidence_map"] = evidence

    if assets_path:
        am, e3 = read_json(assets_path)
        if e3:
            res.setdefault("errors", []).append("asset_mapping read failed: %s" % e3)
        elif isinstance(am, dict):
            res["asset_mapping"] = {
                "path": assets_path, "schema": am.get("schema", "asset-mapping/v1"),
                "assets": am.get("assets", []), "stage_mapping": am.get("stage_mapping", []),
            }

    if style_path:
        sc, e4 = read_json(style_path)
        if e4:
            res.setdefault("errors", []).append("style_config read failed: %s" % e4)
        else:
            res["style_config"] = {"path": style_path, "schema": "style-config/v1"}

    if spec_path:
        spec, e5 = read_json(spec_path)
        if e5:
            res.setdefault("errors", []).append("figure_spec read failed: %s" % e5)
        elif isinstance(spec, dict) and isinstance(spec.get("figures"), list):
            res["figures"] = [
                {"figure_id": f.get("figure_id"), "source_ref": f.get("source_ref", "")}
                for f in spec["figures"] if isinstance(f, dict)
            ]

    primary = res.get("primary_outputs", [])
    if not primary and os.path.isdir(out_dir):
        for f in sorted(os.listdir(out_dir)):
            low = f.lower()
            if low.endswith(".svg"):
                primary.append({"path": f, "kind": "svg"})
            elif low.endswith(".png"):
                primary.append({"path": f, "kind": "png"})
        res["primary_outputs"] = primary

    fields = res.get("_contract", {}).get("fields", [])
    errors_now, _w = validate_obj(res, out_dir, fields)
    if errors_now:
        res["status"] = "partial"
    elif primary and all(isinstance(p, dict) and os.path.isfile(
            p["path"] if os.path.isabs(p["path"]) else os.path.join(out_dir, p["path"]))
            for p in primary):
        res["status"] = "complete"
    else:
        res["status"] = "partial"

    add_change_log(res, "finalize",
                   "merged evidence=%d figures=%d primary_outputs=%d; status=%s"
                   % (len(evidence), len(res.get("figures", [])), len(primary), res["status"]),
                   status_after=res["status"])
    write_json(result_path, res)
    return res, None
