#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — figure-series-unifier 的确定性实现（仅标准库）。

本模块承担全部 I/O 与纯函数逻辑，供 main.py（CLI 调度）与 selftest.py（自检）复用。
设计取舍（鲁棒性变体）：
  * 空输入目录、坏 JSON、坏编码、超大文本文件、缺参数、写盘失败 —— 全部降级为
    带 errors/degradations 的合法产物，进程退出码保持 0（validate 除外，按约定）。
  * 所有随机行为固定（无随机数）；渲染确定性，重复运行结果一致。
  * 不依赖工作目录：脚本自身目录定位 core.py，相对产物路径一律以输出目录为基。
"""
import datetime
import json
import os
import sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

# 平台文本资源上限 500KB/文件；此处取 2MB 作为读取安全上限，超出即跳过并记录。
MAX_TEXT_BYTES = 2 * 1024 * 1024
# 目录遍历文件数上限，防止极端输入拖垮运行时。
MAX_WALK_FILES = 5000

RESULT_STATUSES = {
    "complete", "partial", "failed", "insufficient_evidence", "input_error", "ok",
}
EVIDENCE_STATUSES = {
    "confirmed", "inferred", "pending_human", "conflict", "not_reported",
}

SCHEMAS = {
    "asset_mapping": "asset-mapping/v1",
    "style_config": "style-config/v1",
    "figure_spec": "figure-spec/v1",
    "evidence_map": "evidence-map/v1",
    "result": "result/v1",
}


# --------------------------------------------------------------------------- #
# 时间 / 文件 I/O
# --------------------------------------------------------------------------- #
def now_iso():
    """UTC ISO8601 秒级时间戳（确定性字符串格式）。"""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
        return None
    except OSError as e:
        return "cannot create dir {}: {}".format(path, e)


def write_text(path, text):
    """原子写入文本：先写临时文件再替换，避免中途崩溃留下半截产物。"""
    err = ensure_dir(os.path.dirname(path))
    if err:
        return err
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
        return None
    except OSError as e:
        return "cannot write {}: {}".format(path, e)


def write_json(path, obj):
    return write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_bytes_robust(path, max_bytes=MAX_TEXT_BYTES):
    """读取文本文件字节并限制大小；返回 (bytes|None, error|None)。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, "stat failed {}: {}".format(path, e)
    if size > max_bytes:
        return None, "file {} exceeds {} bytes (actual {})".format(path, max_bytes, size)
    try:
        with open(path, "rb") as f:
            return f.read(), None
    except OSError as e:
        return None, "read failed {}: {}".format(path, e)


def read_text_robust(path, max_bytes=MAX_TEXT_BYTES):
    """多编码容错读取；返回 (text|None, error|None)。

    编码回退顺序：utf-8-sig（去 BOM）→ utf-8 → gb18030 → latin-1。
    latin-1 永不抛解码错误，作为最后兜底，避免坏编码直接崩溃。
    """
    raw, err = read_bytes_robust(path, max_bytes)
    if err:
        return None, err
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, ValueError):
            continue
    return None, "unable to decode {}".format(path)


def load_json_robust(path, max_bytes=MAX_TEXT_BYTES):
    """容错读取 JSON；返回 (obj|None, error|None)。"""
    text, err = read_text_robust(path, max_bytes)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except ValueError as e:
        return None, "invalid JSON {}: {}".format(path, e)


# --------------------------------------------------------------------------- #
# 输入发现与扫描
# --------------------------------------------------------------------------- #
def _walk_files(root, cap=MAX_WALK_FILES):
    """递归收集文件，返回 (files, truncated_flag)。忽略隐藏目录。"""
    files = []
    truncated = False
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                files.append(os.path.join(dirpath, fn))
                if len(files) >= cap:
                    return files, True
    except OSError:
        pass
    return files, False


def _pick_basename(files, target):
    """按文件名（大小写不敏感）匹配，返回第一个命中路径。"""
    for p in files:
        if os.path.basename(p).lower() == target:
            return p
    return None


def discover_inputs(input_dir=DEFAULT_INPUT):
    """发现输入：case.json / task.md / 其余材料。返回 4 元组。"""
    warnings = []
    if not input_dir or not os.path.isdir(input_dir):
        warnings.append("input dir not found: {}".format(input_dir or "<empty>"))
        return None, None, [], warnings
    files, truncated = _walk_files(input_dir)
    if truncated:
        warnings.append("input dir listing truncated at {} files".format(MAX_WALK_FILES))
    case_path = _pick_basename(files, "case.json")
    task_path = _pick_basename(files, "task.md")
    materials = [p for p in files if p != case_path and p != task_path]
    materials.sort()
    return case_path, task_path, materials, warnings


def classify_material(path):
    """按扩展名粗分类；仅用于 inventory，不做内容判断。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"):
        return "image"
    if ext in (".svg",):
        return "vector"
    if ext in (".pdf",):
        return "pdf"
    if ext in (".json", ".md", ".txt", ".csv", ".yaml", ".yml", ".html", ".xml"):
        return "text"
    return "other"


def scan_case(case_path):
    """读取 case.json，提取 case_id / output_contract / 契约键。

    返回 (summary, warnings)。case.json 缺失或坏 JSON 均不崩溃：
    summary 仍给出可用的骨架信息。
    """
    summary = {
        "case_path": case_path,
        "has_case": False,
        "case_id": "unknown",
        "output_contract": {},
        "contract_keys": [],
        "title": "",
        "materials_refs": [],
    }
    warnings = []
    if not case_path:
        warnings.append("case.json not found; no output_contract available")
        return summary, warnings
    obj, err = load_json_robust(case_path)
    if err:
        warnings.append("case.json unreadable: {}".format(err))
        return summary, warnings
    if not isinstance(obj, dict):
        warnings.append("case.json is not a JSON object")
        return summary, warnings
    summary["has_case"] = True
    for key in ("case_id", "caseId", "id"):
        if isinstance(obj.get(key), str) and obj.get(key):
            summary["case_id"] = obj[key]
            break
    summary["title"] = obj.get("title") or obj.get("name") or ""
    contract = obj.get("output_contract", obj.get("outputContract", obj.get("outputs", {})))
    if isinstance(contract, dict):
        summary["output_contract"] = contract
        summary["contract_keys"] = sorted(contract.keys())
    elif isinstance(contract, list):
        summary["output_contract"] = contract
        summary["contract_keys"] = [k for k in contract if isinstance(k, str)]
    elif contract is None:
        summary["output_contract"] = {}
        summary["contract_keys"] = []
    else:
        warnings.append("output_contract has unexpected type {}, ignored".format(type(contract).__name__))
    refs = obj.get("materials") or obj.get("files") or obj.get("material_files") or []
    if isinstance(refs, list):
        summary["materials_refs"] = [r for r in refs if isinstance(r, (str, dict))]
    return summary, warnings


# --------------------------------------------------------------------------- #
# 契约回填与骨架
# --------------------------------------------------------------------------- #
def _default_for_contract(spec):
    if isinstance(spec, dict):
        t = str(spec.get("type") or spec.get("kind") or "").lower()
        if t in ("list", "array", "[]"):
            return []
        if t in ("object", "dict", "{}"):
            return {}
        if spec.get("required") is False:
            return None
    return None


def backfill_contract(result, contract):
    """把 output_contract 的全部键原样回填到 result（缺值给 null/[]/{}/{}）。

    只补缺失键，不覆盖已有值、不删未知键。
    """
    if isinstance(contract, dict):
        for k, spec in contract.items():
            if k not in result:
                result[k] = _default_for_contract(spec)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str) and item not in result:
                result[item] = None
            elif isinstance(item, dict) and item.get("name") not in result:
                name = item.get("name")
                if isinstance(name, str):
                    result[name] = _default_for_contract(item)
    return result


def make_skeleton(summary, started_at=None):
    """构造合法 partial/insufficient 骨架；含全部统一字段并回填契约。"""
    summary = summary or {}
    contract = summary.get("output_contract") or {}
    contract_keys = summary.get("contract_keys") or []
    started_at = started_at or now_iso()
    status = "partial" if summary.get("has_case") else "insufficient_evidence"
    res = {
        "case_id": summary.get("case_id") or "unknown",
        "status": status,
        "schema": SCHEMAS["result"],
        "primary_outputs": [],
        "figures": [],
        "asset_mapping": {"path": None, "schema": SCHEMAS["asset_mapping"],
                          "assets": [], "stage_mapping": []},
        "style_config": {"path": None, "schema": SCHEMAS["style_config"]},
        "figure_spec": {"path": None, "schema": SCHEMAS["figure_spec"]},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "partial skeleton written before deep analysis"}],
        "runtime": {"started_at": started_at, "case_keys": contract_keys,
                    "input_dir": DEFAULT_INPUT, "output_dir": DEFAULT_OUTPUT,
                    "work_dir": DEFAULT_WORK},
    }
    backfill_contract(res, contract)
    return res


# --------------------------------------------------------------------------- #
# 默认模板（style / asset / spec）
# --------------------------------------------------------------------------- #
def default_style():
    return {
        "schema": SCHEMAS["style_config"],
        "name": "default-series-style",
        "canvas": {"background": "#ffffff", "margin": 40},
        "palette": {
            "primary": "#1A73E8",
            "accent": "#E8710A",
            "text": "#202124",
            "muted": "#5f6368",
            "neutral_fill": "#f1f3f4",
            "neutral_stroke": "#9aa0a6",
            "series": ["#1A73E8", "#E8710A", "#188038", "#D93025",
                       "#9334E6", "#12A4AF"],
        },
        "font": {"family": "Arial, Helvetica, sans-serif", "size": 14,
                 "size_small": 12, "size_title": 18, "weight": "normal"},
        "line": {"width": 2.0, "color": "#5f6368", "dash": None},
        "arrow": {"head_size": 8, "width": 2.0, "color": "#5f6368"},
        "object_classes": {
            "node": {"shape": "rounded_rect", "fill": "#E8F0FE",
                     "stroke": "#1A73E8", "stroke_width": 2.0,
                     "radius": 10, "font_size": 14},
            "source": {"shape": "ellipse", "fill": "#FCE8E6",
                       "stroke": "#D93025", "stroke_width": 2.0, "font_size": 14},
            "target": {"shape": "ellipse", "fill": "#E6F4EA",
                       "stroke": "#188038", "stroke_width": 2.0, "font_size": 14},
            "label": {"shape": "text", "fill": "#202124", "font_size": 12},
            "default": {"shape": "rect", "fill": "#f1f3f4",
                        "stroke": "#9aa0a6", "stroke_width": 1.5,
                        "radius": 6, "font_size": 14},
        },
    }


def default_asset_mapping():
    return {
        "schema": SCHEMAS["asset_mapping"],
        "assets": [],
        "stage_mapping": [],
        "_note": "assets: 登记案例给定素材；stage_mapping: figure_id+object_id → asset_id",
    }


def default_spec():
    return {
        "schema": SCHEMAS["figure_spec"],
        "style_ref": "style_config.json",
        "figures": [],
    }


# --------------------------------------------------------------------------- #
# 确定性 SVG 渲染
# --------------------------------------------------------------------------- #
def _fmt(v, digits=2):
    if isinstance(v, float):
        s = ("{:." + str(digits) + "f}").format(v)
        return s.rstrip("0").rstrip(".")
    return str(v)


def _get(spec, key, default):
    if isinstance(spec, dict):
        return spec.get(key, default)
    return default


def _class_spec(classes, cls):
    base = classes.get(cls, None)
    if isinstance(base, dict):
        return base
    return classes.get("default") or {
        "shape": "rect", "fill": "#f1f3f4", "stroke": "#9aa0a6",
        "stroke_width": 1.5, "radius": 6, "font_size": 14,
    }


def _object_attrs(obj):
    oid = xml_escape(str(obj.get("id") or ""))
    attrs = 'data-object-id="{}"'.format(oid)
    ev = obj.get("evidence_ids") or []
    if isinstance(ev, (list, tuple)) and ev:
        joined = ",".join(str(e) for e in ev)
        attrs += ' data-evidence-id="{}"'.format(xml_escape(joined))
    return attrs


def _draw_object(obj, classes, font, palette, lines):
    cls = obj.get("class") or "default"
    spec = _class_spec(classes, cls)
    shape = _get(spec, "shape", "rect")
    fill = _get(spec, "fill", "#f1f3f4")
    stroke = _get(spec, "stroke", "#9aa0a6")
    sw = _get(spec, "stroke_width", 1.5)
    radius = _get(spec, "radius", 6)
    fs = _get(spec, "font_size", font.get("size", 14))
    x = float(obj.get("x", 0))
    y = float(obj.get("y", 0))
    w = float(obj.get("w", 0))
    h = float(obj.get("h", 0))
    label = str(obj.get("label") if obj.get("label") is not None else obj.get("id", ""))
    attrs = _object_attrs(obj)
    family = xml_escape(str(font.get("family", "Arial, Helvetica, sans-serif")))
    text_color = xml_escape(str(palette.get("text", "#202124")))
    fill_s = xml_escape(str(fill))
    stroke_s = xml_escape(str(stroke))
    if shape == "ellipse":
        rx = w / 2.0 if w else 60.0
        ry = h / 2.0 if h else 30.0
        lines.append(
            '    <ellipse {} cx="{}" cy="{}" rx="{}" ry="{}" fill="{}" '
            'stroke="{}" stroke-width="{}"/>'.format(
                attrs, _fmt(x), _fmt(y), _fmt(rx), _fmt(ry), fill_s,
                stroke_s, _fmt(sw)))
    elif shape == "circle":
        r = w / 2.0 if w else 30.0
        lines.append(
            '    <circle {} cx="{}" cy="{}" r="{}" fill="{}" stroke="{}" '
            'stroke-width="{}"/>'.format(
                attrs, _fmt(x), _fmt(y), _fmt(r), fill_s, stroke_s, _fmt(sw)))
    elif shape == "rounded_rect":
        rw = w if w else 120.0
        rh = h if h else 40.0
        lines.append(
            '    <rect {} x="{}" y="{}" width="{}" height="{}" rx="{}" '
            'fill="{}" stroke="{}" stroke-width="{}"/>'.format(
                attrs, _fmt(x - rw / 2.0), _fmt(y - rh / 2.0), _fmt(rw),
                _fmt(rh), _fmt(radius), fill_s, stroke_s, _fmt(sw)))
    elif shape == "text":
        pass  # 纯文本对象：仅画文字，不画形状
    else:  # 默认 rect
        rw = w if w else 120.0
        rh = h if h else 40.0
        lines.append(
            '    <rect {} x="{}" y="{}" width="{}" height="{}" fill="{}" '
            'stroke="{}" stroke-width="{}"/>'.format(
                attrs, _fmt(x - rw / 2.0), _fmt(y - rh / 2.0), _fmt(rw),
                _fmt(rh), fill_s, stroke_s, _fmt(sw)))
    if label:
        lines.append(
            '    <text {} x="{}" y="{}" text-anchor="middle" '
            'font-family="{}" font-size="{}" fill="{}">{}</text>'.format(
                attrs, _fmt(x), _fmt(y + float(fs) * 0.36), family,
                _fmt(fs), text_color, xml_escape(label)))


def _draw_relation(rel, obj_by_id, style, lines):
    rid = xml_escape(str(rel.get("id") or rel.get("from") or ""))
    attrs = 'data-relation-id="{}"'.format(rid)
    ev = rel.get("evidence_ids") or []
    if isinstance(ev, (list, tuple)) and ev:
        attrs += ' data-evidence-id="{}"'.format(
            xml_escape(",".join(str(e) for e in ev)))
    line = style.get("line") or {}
    arrow = style.get("arrow") or {}
    color = xml_escape(str(rel.get("color") or arrow.get("color", "#5f6368")))
    width = _fmt(rel.get("width", arrow.get("width", 2.0)))
    dash = rel.get("dash", line.get("dash"))

    def _xy(ref):
        if isinstance(ref, (list, tuple)) and len(ref) >= 2:
            return float(ref[0]), float(ref[1])
        if isinstance(ref, dict):
            return float(ref.get("x", 0)), float(ref.get("y", 0))
        o = obj_by_id.get(ref)
        if isinstance(o, dict):
            return float(o.get("x", 0)), float(o.get("y", 0))
        return 0.0, 0.0

    x1, y1 = _xy(rel.get("from"))
    x2, y2 = _xy(rel.get("to"))
    kind = rel.get("kind", "arrow")
    marker = ' marker-end="url(#arrowhead)"' if kind in ("arrow", "directed") else ""
    dash_attr = ' stroke-dasharray="{}"'.format(xml_escape(str(dash))) if dash else ""
    lines.append(
        '    <line {} x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" '
        'stroke-width="{}{}"{}/>'.format(
            attrs, _fmt(x1), _fmt(y1), _fmt(x2), _fmt(y2), color, width,
            dash_attr, marker))
    if kind == "bidirectional":
        lines.append(
            '    <line {} x1="{}" y1="{}" x2="{}" y2="{}" stroke="{}" '
            'stroke-width="{}{}" marker-end="url(#arrowhead)"/>'.format(
                attrs, _fmt(x2), _fmt(y2), _fmt(x1), _fmt(y1), color, width,
                dash_attr))
    label = rel.get("label")
    if label:
        family = xml_escape(str((style.get("font") or {}).get(
            "family", "Arial, Helvetica, sans-serif")))
        fs = (style.get("font") or {}).get("size_small", 12)
        lines.append(
            '    <text x="{}" y="{}" text-anchor="middle" font-family="{}" '
            'font-size="{}" fill="{}">{}</text>'.format(
                _fmt((x1 + x2) / 2.0), _fmt((y1 + y2) / 2.0 - 4.0), family,
                _fmt(fs), color, xml_escape(str(label))))


def render_figure(fig, style=None):
    """由单张 figure 规格 + 风格令牌，渲染分层可编辑 SVG 文本。"""
    style = style or default_style()
    fig = fig or {}
    w = float(fig.get("width", 800))
    h = float(fig.get("height", 600))
    title = str(fig.get("title") or fig.get("figure_id") or "figure")
    canvas = style.get("canvas") or {}
    font = style.get("font") or {}
    palette = style.get("palette") or {}
    classes = style.get("object_classes") or {}
    arrow = style.get("arrow") or {}
    bg = xml_escape(str(canvas.get("background", "#ffffff")))
    family = xml_escape(str(font.get("family", "Arial, Helvetica, sans-serif")))
    title_size = _fmt(font.get("size_title", 18))
    text_color = xml_escape(str(palette.get("text", "#202124")))
    head = float(arrow.get("head_size", 8))
    ac = xml_escape(str(arrow.get("color", "#5f6368")))
    lines = []
    lines.append(
        '<svg xmlns="http://www.w3.org/2000/svg" width="{}" height="{}" '
        'viewBox="0 0 {} {}">'.format(_fmt(w), _fmt(h), _fmt(w), _fmt(h)))
    lines.append('  <!-- figure-series-unifier: editable layered SVG -->')
    lines.append(
        '  <rect id="background" x="0" y="0" width="{}" height="{}" '
        'fill="{}"/>'.format(_fmt(w), _fmt(h), bg))
    lines.append('  <defs>')
    lines.append(
        '    <marker id="arrowhead" markerWidth="{}" markerHeight="{}" '
        'refX="{}" refY="{}" orient="auto" markerUnits="userSpaceOnUse">'
        .format(_fmt(head + 2.0), _fmt(head + 2.0), _fmt(head), _fmt(head / 2.0)))
    lines.append(
        '      <path d="M 0 0 L {} {} L 0 {} z" fill="{}"/>'
        .format(_fmt(head), _fmt(head / 2.0), _fmt(head), ac))
    lines.append('    </marker>')
    lines.append('  </defs>')
    lines.append(
        '  <text id="title" x="{}" y="24" text-anchor="middle" '
        'font-family="{}" font-size="{}" fill="{}">{}</text>'
        .format(_fmt(w / 2.0), family, title_size, text_color,
                xml_escape(title)))
    objects = fig.get("objects") or []
    obj_by_id = {o.get("id"): o for o in objects if isinstance(o, dict)}
    lines.append('  <g id="relations">')
    for rel in sorted((fig.get("relations") or []),
                      key=lambda r: str(r.get("id") or r.get("from") or "")):
        _draw_relation(rel, obj_by_id, style, lines)
    lines.append('  </g>')
    lines.append('  <g id="objects">')
    for obj in sorted(objects, key=lambda o: str(o.get("id") or "")):
        if isinstance(obj, dict):
            _draw_object(obj, classes, font, palette, lines)
    lines.append('  </g>')
    lines.append('</svg>')
    return "\n".join(lines) + "\n"


def render_svgs(spec, style, out_dir):
    """渲染 spec 中全部图 → out_dir/*.svg。返回 (produced, error)。"""
    spec = spec or {}
    style = style or default_style()
    figures = spec.get("figures") or []
    if not isinstance(figures, list):
        return [], "spec.figures is not a list"
    produced = []
    err = ensure_dir(out_dir)
    if err:
        return [], err
    for fig in figures:
        if not isinstance(fig, dict):
            continue
        fid = str(fig.get("figure_id") or fig.get("id") or "figure")
        svg_text = render_figure(fig, style)
        out_path = os.path.join(out_dir, fid + ".svg")
        werr = write_text(out_path, svg_text)
        if werr:
            return produced, werr
        produced.append({"figure_id": fid, "path": fid + ".svg",
                         "abs": out_path})
    return produced, None


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def _rel_path(path):
    return path if os.path.isabs(path) else path


def validate_result(result_path, output_dir, contract_keys=None):
    """校验 result.json 与产物可打开性。返回 (errors, warnings)。"""
    errors = []
    warnings = []
    result, err = load_json_robust(result_path)
    if err:
        return [err], warnings
    if not isinstance(result, dict):
        return ["result.json is not a JSON object"], warnings
    if not result.get("case_id"):
        errors.append("missing case_id")
    if result.get("status") not in RESULT_STATUSES:
        errors.append("invalid status: {}".format(result.get("status")))
    # 契约键回填核验
    for k in (contract_keys or []):
        if k not in result:
            errors.append("output_contract key missing: {}".format(k))
    # 主产物存在性
    for item in result.get("primary_outputs") or []:
        if not isinstance(item, dict) or not item.get("path"):
            errors.append("primary_outputs item missing path")
            continue
        p = _rel_path(item["path"])
        fp = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.isfile(fp):
            errors.append("primary output missing: {}".format(p))
        elif p.lower().endswith(".svg"):
            try:
                ET.parse(fp)
            except Exception as e:
                errors.append("invalid SVG {}: {}".format(p, e))
    # figures
    for fig in result.get("figures") or []:
        if not isinstance(fig, dict) or not fig.get("figure_id"):
            errors.append("figure missing figure_id")
    # 证据溯源
    for ev in result.get("evidence_map") or []:
        if not isinstance(ev, dict):
            errors.append("evidence_map entry is not an object")
            continue
        if not ev.get("locator"):
            errors.append("evidence entry missing locator: {}".format(ev.get("id")))
        if ev.get("quote") is None or ev.get("quote") == "":
            errors.append("evidence entry missing quote: {}".format(ev.get("id")))
        if ev.get("status") and ev.get("status") not in EVIDENCE_STATUSES:
            warnings.append("evidence status unknown: {}".format(ev.get("status")))
    # 配置产物
    for key in ("style_config", "asset_mapping"):
        block = result.get(key) or {}
        p = block.get("path") if isinstance(block, dict) else None
        if p:
            fp = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.isfile(fp):
                errors.append("{} file missing: {}".format(key, p))
            else:
                cfg, cerr = load_json_robust(fp)
                if cerr:
                    errors.append("{} invalid: {}".format(key, cerr))
    return errors, warnings


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def finalize_result(result_path, evidence_path, assets_path, style_path,
                    spec_path, output_dir):
    """把 evidence/assets/style/spec 合并进 result.json，写交付配置。

    返回 (result, error)。保留 result.json 已有值，不覆盖 output_contract 回填键。
    """
    result, err = load_json_robust(result_path)
    if err:
        return None, err
    result = result if isinstance(result, dict) else {}
    result.setdefault("case_id", "unknown")

    def _load(p, key):
        if not p or not os.path.isfile(p):
            return None, None
        obj, e = load_json_robust(p)
        if e:
            return None, "{} unreadable: {}".format(key, e)
        return obj, None

    ev_obj, e1 = _load(evidence_path, "evidence_map")
    assets_obj, e2 = _load(assets_path, "asset_mapping")
    style_obj, e3 = _load(style_path, "style_config")
    spec_obj, e4 = _load(spec_path, "figure_spec")
    if e1 or e2 or e3 or e4:
        return result, (e1 or e2 or e3 or e4)

    err = ensure_dir(output_dir)
    if err:
        return result, err

    # 写可复用配置到输出目录（真实交付物）
    style_obj = style_obj if isinstance(style_obj, dict) else default_style()
    assets_obj = assets_obj if isinstance(assets_obj, dict) else default_asset_mapping()
    spec_obj = spec_obj if isinstance(spec_obj, dict) else default_spec()
    style_obj.setdefault("schema", SCHEMAS["style_config"])
    assets_obj.setdefault("schema", SCHEMAS["asset_mapping"])
    spec_obj.setdefault("schema", SCHEMAS["figure_spec"])
    for name, obj in (("style_config.json", style_obj),
                      ("asset_mapping.json", assets_obj),
                      ("figure_spec.json", spec_obj)):
        werr = write_json(os.path.join(output_dir, name), obj)
        if werr:
            return result, werr
    result["style_config"] = {"path": "style_config.json",
                              "schema": SCHEMAS["style_config"]}
    result["asset_mapping"] = {"path": "asset_mapping.json",
                               "schema": SCHEMAS["asset_mapping"]}
    result["figure_spec"] = {"path": "figure_spec.json",
                             "schema": SCHEMAS["figure_spec"]}

    if ev_obj is not None:
        result["evidence_map"] = ev_obj if isinstance(ev_obj, list) else []

    # figures 由 spec 生成
    if spec_obj and isinstance(spec_obj.get("figures"), list):
        figures = []
        for f in spec_obj["figures"]:
            if not isinstance(f, dict):
                continue
            figures.append({
                "figure_id": f.get("figure_id") or f.get("id"),
                "source_ref": f.get("source_ref"),
                "counts": f.get("counts", {}),
                "preserve": f.get("preserve", []),
            })
        if figures:
            result["figures"] = figures

    # 根据输出目录里真实存在的产物刷新 primary_outputs
    produced = []
    for f in result.get("figures") or []:
        fid = f.get("figure_id")
        if not fid:
            continue
        svg = os.path.join(output_dir, fid + ".svg")
        png = os.path.join(output_dir, fid + ".png")
        if os.path.isfile(svg):
            produced.append({"path": fid + ".svg", "kind": "svg"})
        if os.path.isfile(png):
            produced.append({"path": fid + ".png", "kind": "png"})
    if produced:
        result["primary_outputs"] = produced

    # 状态评估：全部图有 SVG 且证据非空 → complete；否则 partial
    result["status"] = _assess_status(result, output_dir)

    # 变更日志
    change = result.get("change_log") or []
    if not isinstance(change, list):
        change = []
    change.append({"time": now_iso(), "action": "finalize",
                   "detail": "merged evidence/assets/style/spec; status={}".format(
                       result.get("status"))})
    result["change_log"] = change

    werr = write_json(result_path, result)
    if werr:
        return result, werr
    return result, None


def _assess_status(result, output_dir):
    figures = result.get("figures") or []
    if not figures:
        return "insufficient_evidence"
    all_svg = all(
        os.path.isfile(os.path.join(output_dir, str(f.get("figure_id")) + ".svg"))
        for f in figures if f.get("figure_id"))
    has_evidence = bool(result.get("evidence_map"))
    has_errors = bool(result.get("errors"))
    if all_svg and has_evidence and not has_errors:
        return "complete"
    if all_svg or has_evidence:
        return "partial"
    return "insufficient_evidence"
