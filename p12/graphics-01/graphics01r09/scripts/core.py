#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 系列图素材与风格统一 Skill 的确定性实现（仅标准库）。

设计目标：
  1. 任何一步都先落盘合法 JSON，再逐步增强；中途异常不留下残缺产物。
  2. 同一输入重复运行结果一致：布局按 spec 顺序确定，无随机数、无时间依赖的排序。
  3. 对 /input 的坏 JSON、坏编码、超大文件全部降级并写入 errors/degradations。
  4. SVG 图元带 data-object-id / data-evidence-id，便于人工复核与 evidence_map 溯源。

本文件不调用生图模型；生图提示词由 spec + style 展开后交给上层 Agent 执行。
"""
import json
import math
import os
import re
import sys
import time
import html
import xml.etree.ElementTree as ET

try:
    from datetime import datetime, timezone
except ImportError:  # pragma: no cover - 极老解释器
    from datetime import datetime
    timezone = None

# ---------------------------------------------------------------------------
# 常量与安全上限
# ---------------------------------------------------------------------------
MAX_JSON_BYTES = 2 * 1024 * 1024      # 单文件 2MB 上限，超限跳过并记录
MAX_TEXT_BYTES = 2 * 1024 * 1024
ALLOWED_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
ALLOWED_VECTOR_EXT = {".svg", ".pdf", ".eps"}
ALLOWED_TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv", ".xml"}

CONTRACT_KEYS_UNIVERSAL = [
    "case_id", "status", "primary_outputs", "figures",
    "asset_mapping", "style_config", "evidence_map",
    "sources", "uncertainty", "pending_human", "errors",
    "degradations", "change_log", "runtime",
]

EVIDENCE_STATUSES = {"confirmed", "inferred", "pending_human", "conflict", "not_reported"}


# ---------------------------------------------------------------------------
# 时间与通用工具
# ---------------------------------------------------------------------------
def now_iso():
    if timezone is not None:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def log_change(res, action, detail):
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": action, "detail": detail,
    })


def write_json(path, obj):
    """写 JSON（先临时文件再原子替换，避免中途崩溃留半文件）。"""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def read_text_loose(path, limit=MAX_TEXT_BYTES):
    """容错读文本：utf-8-sig 优先，失败回退 latin-1 并记录降级。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, "not_readable"
    if size > limit:
        return None, "too_large"
    data = None
    for enc in ("utf-8-sig", "utf-8"):
        try:
            with open(path, "r", encoding=enc) as f:
                data = f.read()
            break
        except (UnicodeDecodeError, OSError):
            continue
    if data is None:
        try:
            with open(path, "r", encoding="latin-1") as f:
                data = f.read()
            return data, "encoding_fallback"
        except OSError as e:
            return None, "not_readable:%s" % e
    return data, None


def read_json_loose(path):
    """读 JSON，返回 (obj, error_text)；失败返回 (None, error)。"""
    data, err = read_text_loose(path)
    if err:
        return None, err
    try:
        return json.loads(data), None
    except (ValueError, TypeError) as e:
        # 再试去注释/尾逗号的宽松清理
        try:
            cleaned = _strip_json_noise(data)
            return json.loads(cleaned), None
        except Exception:
            return None, "bad_json:%s" % e


def _strip_json_noise(s):
    s = re.sub(r"^\s*//.*$", "", s, flags=re.MULTILINE)
    s = re.sub(r",\s*([}\]])", r"\1", s)
    s = re.sub(r"//[^\n]*", "", s)
    return s


def classify_material(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in ALLOWED_IMAGE_EXT:
        return "image"
    if ext in ALLOWED_VECTOR_EXT:
        return "vector"
    if ext in ALLOWED_TEXT_EXT:
        return "text"
    if ext in (".ipynb", ".pdf"):
        return "pdf" if ext == ".pdf" else "text"
    return "other"


# ---------------------------------------------------------------------------
# 输入发现与案例扫描
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    """发现 case.json / task.md / 材料文件；不做文件名假设。"""
    input_dir = input_dir or "/input"
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["input_dir_missing:%s" % input_dir]
    for name in sorted(os.listdir(input_dir)):
        full = os.path.join(input_dir, name)
        if os.path.isdir(full):
            for sub in sorted(os.listdir(full)):
                materials.append(os.path.join(full, sub))
            continue
        if not os.path.isfile(full):
            continue
        low = name.lower()
        if low == "case.json" and case_path is None:
            case_path = full
        elif low == "task.md" and task_path is None:
            task_path = full
        elif low in ("result.json",):
            continue
        else:
            materials.append(full)
    if case_path is None:
        # 兜底：找任意含 "case" 的 json
        for m in materials:
            if m.lower().endswith(".json") and "case" in os.path.basename(m).lower():
                case_path = m
                break
    if case_path is None:
        warnings.append("case_json_missing")
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    """读 case.json，返回 (summary, warnings)。summary 含 case_id 与 output_contract 键。"""
    summary = {"case_id": "unknown", "output_contract": None, "contract_keys": [],
               "task": None, "case_path": case_path}
    warnings = []
    if not case_path or not os.path.isfile(case_path):
        return summary, ["case_json_not_found"]
    obj, err = read_json_loose(case_path)
    if err:
        summary["_case_parse_error"] = err
        warnings.append("case_json_%s" % err)
        return summary, warnings
    if not isinstance(obj, dict):
        warnings.append("case_json_not_object")
        return summary, warnings
    summary["case_id"] = obj.get("case_id") or obj.get("id") or obj.get("armiId") or "unknown"
    contract = obj.get("output_contract")
    if isinstance(contract, dict):
        summary["output_contract"] = contract
        summary["contract_keys"] = sorted(contract.keys())
    elif isinstance(contract, list):
        # 允许契约以键名列表给出
        summary["output_contract"] = {"_listed_keys": contract}
        summary["contract_keys"] = [str(k) for k in contract]
    else:
        warnings.append("output_contract_missing_or_invalid")
    return summary, warnings


def make_skeleton(summary, started_at=None):
    """落一版 status=partial 的合法骨架：回填契约键 + 统一字段，缺值 null/[]。"""
    started_at = started_at or now_iso()
    res = {"case_id": summary.get("case_id", "unknown"), "status": "partial"}
    contract = summary.get("output_contract")
    # 原样回填契约字段（未知键缺值为 null），随后统一字段可覆盖同名键
    if isinstance(contract, dict):
        for k in contract:
            if k not in res:
                res[k] = _default_for_key(k)
    # 契约以键名列表给出时，同样逐键回填
    for k in (summary.get("contract_keys") or []):
        if k not in res:
            res[k] = _default_for_key(k)
    # 统一字段（允许与契约重叠，取统一语义）
    res.update({
        "primary_outputs": [],
        "figures": [],
        "asset_mapping": {"path": "asset_mapping.json", "schema": "asset-mapping/v1",
                          "assets": [], "stage_mapping": []},
        "style_config": {"path": "style_config.json", "schema": "style-config/v1"},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {"started_at": started_at, "case_keys": summary.get("contract_keys", []),
                    "phase": "scaffold"},
    })
    if summary.get("contract_keys"):
        res["_contract_keys"] = summary["contract_keys"]
    log_change(res, "scaffold", "写入 partial 骨架并回填 output_contract 键")
    return res


def _default_for_key(key):
    if key.endswith("s") or key in ("items", "outputs", "files", "figures"):
        return []
    return None


# ---------------------------------------------------------------------------
# 样式与素材模板
# ---------------------------------------------------------------------------
def default_style():
    """style_config 模板：design tokens 单一事实来源。Agent 应依据案例改写。"""
    return {
        "schema": "style-config/v1",
        "palette": {
            "background": "#ffffff", "text": "#1a1a1a", "edge": "#555555",
            "primary": "#2c6fbb", "secondary": "#e07b39", "accent": "#3aa76d",
            "muted": "#9aa0a6",
        },
        "font": {
            "family": "DejaVu Sans, Arial, sans-serif",
            "size_title": 16, "size_node": 12, "size_label": 11,
        },
        "stroke": {"node_width": 1.5, "edge_width": 1.2},
        "arrow": {"head": "triangle", "size": 9, "color": "#555555"},
        "object_classes": {
            # class → 唯一画法（shape/icon/fill/stroke/尺寸）
            "default": {"shape": "rect", "icon": "none", "fill": "primary",
                        "stroke": "primary", "w": 84, "h": 36},
        },
        "icon_library": {},
        "notes": [],
    }


def default_asset_mapping():
    return {
        "schema": "asset-mapping/v1",
        "assets": [],
        "stage_mapping": [],
        "_note": ("assets：登记案例给定素材（asset_id+locator/quote+视觉说明）；"
                  "stage_mapping：图稿→使用素材与对象 id"),
    }


def default_figure_spec():
    return {
        "schema": "figure-spec/v1",
        "figures": [],
        "_note": ("figures[]: figure_id/source_ref/orientation/title/nodes/edges/"
                  "preserve/counts；内容一律由实际材料抽取，不得脑补"),
    }


# ---------------------------------------------------------------------------
# SVG 渲染（确定性、分层可编辑）
# ---------------------------------------------------------------------------
_SHAPES = {
    "rect": "rect", "rounded-rect": "rounded", "circle": "circle",
    "ellipse": "ellipse", "diamond": "diamond", "hexagon": "hexagon",
    "none": "none", "default": "rect",
}


def _resolve_class_rule(style, cls):
    oc = style.get("object_classes", {}) or {}
    rule = dict(oc.get(cls, oc.get("default", {})))
    rule.setdefault("shape", "rect")
    rule.setdefault("icon", "none")
    rule.setdefault("fill", "primary")
    rule.setdefault("stroke", "primary")
    rule.setdefault("w", 84)
    rule.setdefault("h", 36)
    return rule


def _color(style, name):
    p = style.get("palette", {}) or {}
    if name in p:
        return p[name]
    return name if (name.startswith("#") or name.startswith("rgb")) else "#888888"


def _shape_svg(cx, cy, rule, palette_color):
    """返回 (svg_element_text, label_x, label_y)。"""
    w, h = float(rule.get("w", 84)), float(rule.get("h", 36))
    shape = _SHAPES.get(rule.get("shape", "rect"), "rect")
    fill = _hex(palette_color)
    stroke = fill
    sw = 1.5
    attrs = 'stroke="%s" stroke-width="%s" fill="%s"' % (html.escape(stroke), sw, html.escape(fill))
    if shape == "circle":
        r = max(w, h) / 2.0
        return ('<circle cx="%.1f" cy="%.1f" r="%.1f" %s/>' % (cx, cy, r, attrs), cx, cy)
    if shape == "ellipse":
        return ('<ellipse cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f" %s/>'
                % (cx, cy, w / 2.0, h / 2.0, attrs), cx, cy)
    if shape == "rounded":
        return ('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="6" ry="6" %s/>'
                % (cx - w / 2.0, cy - h / 2.0, w, h, attrs), cx, cy)
    if shape == "diamond":
        pts = [(cx, cy - h / 2.0), (cx + w / 2.0, cy), (cx, cy + h / 2.0), (cx - w / 2.0, cy)]
        pstr = " ".join("%.1f,%.1f" % (a, b) for a, b in pts)
        return ('<polygon points="%s" %s/>' % (pstr, attrs), cx, cy)
    if shape == "hexagon":
        pts = []
        for i in range(6):
            ang = math.pi / 6 + i * math.pi / 3
            pts.append((cx + w / 2.0 * math.cos(ang), cy + h / 2.0 * math.sin(ang)))
        pstr = " ".join("%.1f,%.1f" % (a, b) for a, b in pts)
        return ('<polygon points="%s" %s/>' % (pstr, attrs), cx, cy)
    if shape == "none":
        return ("", cx, cy)
    # 默认矩形
    return ('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" %s/>'
            % (cx - w / 2.0, cy - h / 2.0, w, h, attrs), cx, cy)


def _hex(c):
    if not isinstance(c, str):
        return "#888888"
    if c.startswith("#"):
        return c
    return c


def _edge_path(x1, y1, x2, y2, directed, arrow_spec, index):
    color = _hex(arrow_spec.get("color", "#555555"))
    sw = arrow_spec.get("width", 1.2)
    size = float(arrow_spec.get("size", 9))
    marker = ""
    marker_id = ""
    if directed:
        marker_id = "arrow-%d" % index
        marker = ('<marker id="%s" markerWidth="%s" markerHeight="%s" '
                  'refX="0" refY="3" orient="auto" markerUnits="strokeWidth">'
                  '<path d="M0,0 L0,6 L9,3 z" fill="%s"/></marker>'
                  % (marker_id, size, size, html.escape(color)))
        marker_attr = ' marker-end="url(#%s)"' % marker_id
    else:
        marker_attr = ""
    line = ('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
            'stroke-width="%.2f"%s/>' % (x1, y1, x2, y2, html.escape(color), sw, marker_attr))
    return marker, line, (x1 + x2) / 2.0, (y1 + y2) / 2.0


def render_one_svg(fig, style, style_source_note=""):
    """把一张 figure_spec 渲染为分层 SVG 文本。返回 (svg_text, errors)。"""
    errors = []
    fid = fig.get("figure_id") or "fig"
    title = fig.get("title") or ""
    orientation = (fig.get("orientation") or "lr").lower()
    nodes = fig.get("nodes") or []
    edges = fig.get("edges") or []
    font_family = (style.get("font", {}) or {}).get("family", "Arial, sans-serif")
    font_node = float((style.get("font", {}) or {}).get("size_node", 12))
    font_label = float((style.get("font", {}) or {}).get("size_label", 11))
    font_title = float((style.get("font", {}) or {}).get("size_title", 16))
    bg = _hex((style.get("palette", {}) or {}).get("background", "#ffffff"))
    text_color = _hex((style.get("palette", {}) or {}).get("text", "#1a1a1a"))
    edge_color = _hex((style.get("palette", {}) or {}).get("edge", "#555555"))

    # 布局：水平主序列；节点间距按尺寸估算
    if orientation in ("tb", "bt", "vertical"):
        step_x, step_y = 140.0, 0.0
        start_x, start_y = 120.0, 80.0
        advance = "y"
    else:
        step_x, step_y = 0.0, 140.0
        start_x, start_y = 80.0, 120.0
        advance = "x"

    positions = {}
    for i, node in enumerate(nodes):
        if advance == "y":
            x, y = start_x, start_y + i * step_y
        else:
            x, y = start_x + i * step_x, start_y
        positions[node.get("id")] = (x, y)

    svg_parts = []
    svg_parts.append(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400" '
        'viewBox="0 0 800 400" font-family="%s" role="img" '
        'data-figure-id="%s" data-style-source="%s">\n'
        % (html.escape(font_family), html.escape(fid), html.escape(style_source_note or "style_config"))
    )
    svg_parts.append('<rect x="0" y="0" width="800" height="400" fill="%s"/>\n' % html.escape(bg))
    if title:
        svg_parts.append('<text x="400" y="30" text-anchor="middle" font-size="%.1f" '
                         'fill="%s" font-weight="bold">%s</text>\n'
                         % (font_title, html.escape(text_color), html.escape(title)))

    # 先画边（在节点下方）
    for edge_index, e in enumerate(edges):
        a, b = e.get("from"), e.get("to")
        if a not in positions or b not in positions:
            errors.append("edge endpoint missing: %s -> %s" % (a, b))
            continue
        x1, y1 = positions[a]
        x2, y2 = positions[b]
        marker, line, mx, my = _edge_path(x1, y1, x2, y2, bool(e.get("directed", True)),
                                          style.get("arrow", {}), edge_index)
        if marker:
            svg_parts.append(marker + "\n")
        svg_parts.append(line + "\n")
        if e.get("label"):
            svg_parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="%.1f" '
                             'fill="%s" data-edge-label="1">%s</text>\n'
                             % (mx, my - 6, font_label, html.escape(edge_color),
                                html.escape(str(e["label"]))))

    # 再画节点与标签
    for node in nodes:
        nid = node.get("id") or "node"
        cls = node.get("class") or "default"
        rule = _resolve_class_rule(style, cls)
        fill = _color(style, rule.get("fill", "primary"))
        stroke = _color(style, rule.get("stroke", rule.get("fill", "primary")))
        rule_fill = rule.copy()
        rule_fill["fill"] = fill
        rule_fill["stroke"] = stroke
        x, y = positions.get(nid, (start_x, start_y))
        shape_txt, lx, ly = _shape_svg(x, y, rule_fill, fill)
        evid = node.get("evidence_id", "")
        if shape_txt:
            svg_parts.append('<g data-object-id="%s" data-class="%s"%s>\n%s\n'
                             % (html.escape(str(nid)), html.escape(str(cls)),
                                (' data-evidence-id="%s"' % html.escape(str(evid))) if evid else "",
                                shape_txt))
        label = node.get("label", nid)
        if label != "":
            svg_parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="%.1f" '
                             'fill="%s" data-object-id="%s">%s</text>\n'
                             % (lx, ly + font_node * 0.35, font_node, html.escape(text_color),
                                html.escape(str(nid)), html.escape(str(label))))
        if shape_txt:
            svg_parts.append('</g>\n')

    svg_parts.append('</svg>\n')
    return "".join(svg_parts), errors


def render_svgs(spec_path, style_path, out_dir):
    """读 spec + style，渲染每张图为 SVG 并写盘。返回 (produced, error)。"""
    spec, err = read_json_loose(spec_path)
    if err:
        return [], "spec_%s" % err
    style, serr = read_json_loose(style_path) if style_path else ({}, None)
    if style_path and serr:
        return [], "style_%s" % serr
    if not isinstance(style, dict):
        style = default_style()
    figures = spec.get("figures") or []
    if not figures:
        return [], "no_figures_in_spec"
    produced = []
    os.makedirs(out_dir, exist_ok=True)
    for fig in figures:
        fid = fig.get("figure_id") or "fig"
        svg_text, errors = render_one_svg(fig, style)
        path = os.path.join(out_dir, "%s.svg" % fid)
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg_text)
        produced.append({"path": os.path.basename(path), "kind": "svg",
                         "errors": errors})
    return produced, None


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def _safe_parse_svg(path):
    try:
        ET.parse(path)
        return True, None
    except Exception as e:
        return False, "svg_parse:%s" % e


def validate_result(result_path, output_dir, contract_keys=None):
    """校验 result.json 契约与产物可打开性。返回 (errors, warnings)。"""
    errors, warnings = [], []
    res, err = read_json_loose(result_path)
    if err:
        return ["result_%s" % err], []
    if not isinstance(res, dict):
        return ["result_not_object"], []
    for k in ("case_id", "status", "primary_outputs", "sources",
              "uncertainty", "change_log"):
        if k not in res:
            errors.append("missing_universal_field:%s" % k)
    if res.get("case_id") in (None, ""):
        errors.append("case_id_empty")
    for k in (contract_keys or []):
        if k not in res:
            errors.append("missing_contract_field:%s" % k)
    # 证据溯源：每条必须有 locator 与逐字 quote
    for ev in (res.get("evidence_map") or []):
        if not isinstance(ev, dict):
            continue
        eid = ev.get("id", "?")
        if not ev.get("locator"):
            errors.append("evidence_missing_locator:%s" % eid)
        if ev.get("quote") is None:
            errors.append("evidence_missing_quote:%s" % eid)
        if ev.get("status") not in EVIDENCE_STATUSES:
            warnings.append("evidence_unknown_status:%s" % eid)
    # 主产物存在且可打开
    output_dir = output_dir or os.path.dirname(result_path) or "."
    for item in (res.get("primary_outputs") or []):
        p = item.get("path", "")
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.isfile(full):
            errors.append("output_missing:%s" % p)
            continue
        if p.lower().endswith(".svg"):
            ok, e = _safe_parse_svg(full)
            if not ok:
                errors.append("%s:%s" % (e, p))
    # status 诚实性提示
    st = res.get("status")
    if st == "complete" and errors:
        warnings.append("status_complete_but_errors_present")
    return errors, warnings


# ---------------------------------------------------------------------------
# 合并收尾
# ---------------------------------------------------------------------------
def _load_optional(path):
    if not path or not os.path.isfile(path):
        return None
    obj, err = read_json_loose(path)
    return obj if not err else None


def finalize_result(result_path, evidence_path, assets_path, style_path,
                    spec_path, out_dir):
    res, err = read_json_loose(result_path)
    if err:
        return None, "result_%s" % err
    if not isinstance(res, dict):
        return None, "result_not_object"

    evidence = _load_optional(evidence_path) or []
    assets = _load_optional(assets_path)
    style = _load_optional(style_path)
    spec = _load_optional(spec_path)

    res["evidence_map"] = evidence if isinstance(evidence, list) else []
    if assets:
        res["asset_mapping"] = assets
    if style:
        res["style_config"] = style

    figures = []
    if spec and isinstance(spec.get("figures"), list):
        for f in spec["figures"]:
            fid = f.get("figure_id")
            if not fid:
                continue
            entry = {"figure_id": fid, "source_ref": f.get("source_ref", "")}
            svg_path = os.path.join(out_dir, "%s.svg" % fid)
            png_path = os.path.join(out_dir, "%s.png" % fid)
            entry["outputs"] = []
            if os.path.isfile(svg_path):
                entry["outputs"].append({"path": os.path.basename(svg_path), "kind": "svg"})
            if os.path.isfile(png_path):
                entry["outputs"].append({"path": os.path.basename(png_path), "kind": "png"})
            figures.append(entry)
    if figures:
        res["figures"] = figures

    # 主产物清单（去重、保序）
    seen = set()
    primary = []
    for f in (res.get("figures") or []):
        for o in (f.get("outputs") or []):
            key = o.get("path")
            if key and key not in seen:
                seen.add(key)
                primary.append(o)
    if primary:
        res["primary_outputs"] = primary

    # 状态判定：校验通过 + 有图 + 有证据/风格 → complete；否则 partial
    errors, _w = validate_result(result_path, out_dir,
                                 res.get("_contract_keys") or [])
    has_figures = bool(res.get("figures") or res.get("primary_outputs"))
    has_style = bool((res.get("style_config") or {}).get("object_classes"))
    if not errors and has_figures and has_style:
        res["status"] = "complete"
    elif not has_figures and not (res.get("evidence_map")):
        res["status"] = "insufficient_evidence"
    else:
        res["status"] = "partial"
    res["_validation"] = {"errors": errors, "warnings": _w}
    res["runtime"] = res.get("runtime") or {}
    res["runtime"]["phase"] = "finalize"
    res["runtime"]["finished_at"] = now_iso()
    log_change(res, "finalize", "合并 evidence/asset_mapping/style_config/spec，置 status=%s"
               % res["status"])
    write_json(result_path, res)
    return res, None
