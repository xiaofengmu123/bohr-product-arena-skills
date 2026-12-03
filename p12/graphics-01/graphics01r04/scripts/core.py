#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — figure-series-unifier 的确定性实现。

只依赖 Python 标准库。所有写盘使用 UTF-8（无 BOM），JSON 输出 ensure_ascii=False。
设计原则：宁可显式报告 uncertain / not_reported / pending_human，也不编造对象、
数量、关系、浓度、时间点、单位或未完成的软件检查。
"""

import json
import math
import os
import re
import time
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

RESULT_STATUSES = {"complete", "partial", "failed", "insufficient_evidence", "ok",
                   "input_error"}
EVIDENCE_STATUSES = {"confirmed", "inferred", "pending_human", "conflict", "not_reported"}
MAX_TEXT_BYTES = 2 * 1024 * 1024

IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "bmp", "webp", "tif", "tiff"}
VECTOR_EXT = {"svg"}
PDF_EXT = {"pdf"}
TEXT_EXT = {"md", "txt", "csv", "tsv", "rst"}
JSON_EXT = {"json"}
ARCHIVE_EXT = {"zip", "tar", "gz", "tgz", "7z", "rar"}


# --------------------------------------------------------------------------- #
# 基础 IO（容错）
# --------------------------------------------------------------------------- #
def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_text(path, text):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        if text and not text.endswith("\n"):
            f.write("\n")


def write_json(path, obj):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def read_text(path, max_bytes=MAX_TEXT_BYTES):
    """返回 (text, warnings)。支持 BOM、坏编码回退与超限截断，不抛异常。"""
    warnings = []
    if not os.path.exists(path):
        return "", [f"文件不存在: {path}"]
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return "", [f"读取失败 {path}: {e}"]
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
        warnings.append(f"{path} 超过 {max_bytes} 字节，仅读取前段")
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), warnings
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), warnings + \
        [f"{path} 编码无法识别，使用 replace 解码"]


def read_json_tolerant(path):
    """返回 (obj_or_None, errors, warnings)。坏 JSON / 坏编码不抛异常。"""
    text, warnings = read_text(path)
    if not text and not os.path.exists(path):
        return None, [f"文件缺失: {path}"], warnings
    try:
        obj = json.loads(text)
        return ({} if obj is None else obj), [], warnings
    except Exception as e:
        return None, [f"坏 JSON {path}: {e}"], warnings


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
def classify_material(path):
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext in IMAGE_EXT:
        return "image"
    if ext in VECTOR_EXT:
        return "vector"
    if ext in PDF_EXT:
        return "pdf"
    if ext in TEXT_EXT:
        return "text"
    if ext in JSON_EXT:
        return "json"
    if ext in ARCHIVE_EXT:
        return "archive"
    return "other"


def discover_inputs(input_dir):
    """扫描输入目录。返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = None
    task_path = None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], [f"输入目录不存在: {input_dir}"]
    try:
        entries = sorted(os.listdir(input_dir))
    except OSError as e:
        return None, None, [], [f"无法列举 {input_dir}: {e}"]
    for name in entries:
        p = os.path.join(input_dir, name)
        if os.path.isdir(p):
            try:
                for sub in sorted(os.listdir(p)):
                    sp = os.path.join(p, sub)
                    if os.path.isfile(sp):
                        materials.append(sp)
            except OSError:
                pass
            continue
        if name == "case.json":
            case_path = p
        elif name == "task.md":
            task_path = p
        else:
            materials.append(p)
    return case_path, task_path, materials, warnings


_SCHEMA_KEYWORDS = {"type", "$schema", "$id", "title", "description", "required",
                    "additionalProperties", "default", "examples", "enum", "items",
                    "properties", "fields", "outputs", "schema", "definitions"}


def extract_contract_keys(contract):
    """把 output_contract 归一化成 (keys, required_keys) 两个有序列表。"""
    keys, required = [], []

    def add(k, req=True):
        k = (k or "").strip()
        if not k or k in keys:
            return
        keys.append(k)
        if req:
            required.append(k)

    if isinstance(contract, dict):
        top_required = contract.get("required")
        if not isinstance(top_required, list):
            top_required = []
        inner = contract
        for nest in ("fields", "outputs", "properties", "schema"):
            v = inner.get(nest)
            if isinstance(v, (dict, list)):
                inner = v
                break
        if isinstance(inner, dict):
            req_list = inner.get("required")
            if not isinstance(req_list, list):
                req_list = list(inner.keys())
            for k in inner.keys():
                if k in _SCHEMA_KEYWORDS:
                    continue
                add(k, k in req_list or k in top_required)
        elif isinstance(inner, list):
            for it in inner:
                if isinstance(it, str):
                    add(it, True)
                elif isinstance(it, dict):
                    add(it.get("name") or it.get("key") or it.get("field"),
                        it.get("required", True))
    elif isinstance(contract, list):
        for it in contract:
            if isinstance(it, str):
                add(it, True)
            elif isinstance(it, dict):
                add(it.get("name") or it.get("key") or it.get("field"),
                    it.get("required", True))
    elif isinstance(contract, str):
        s = contract.strip()
        if s.startswith("{"):
            try:
                return extract_contract_keys(json.loads(s))
            except Exception:
                pass
        else:
            for part in re.split(r"[,\n，、]", s):
                add(part, True)
    return keys, required


def scan_case(case_path):
    summary = {
        "case_id": "unknown", "case_present": bool(case_path),
        "contract_keys": [], "contract_required": [],
        "task": "", "material_refs": [],
    }
    warnings = []
    if not case_path:
        warnings.append("case.json 缺失，case_id 置 unknown，输出 insufficient_evidence")
        return summary, warnings
    obj, errors, warns = read_json_tolerant(case_path)
    warnings += errors + warns
    if obj is None:
        warnings.append("case.json 不可解析，无法提取 output_contract")
        return summary, warnings
    if not isinstance(obj, dict):
        warnings.append("case.json 顶层不是对象，按空案例处理")
        obj = {}
    case_id = (obj.get("case_id") or obj.get("caseId") or obj.get("id")
               or obj.get("challenge_id") or "unknown")
    summary["case_id"] = str(case_id)
    summary["task"] = obj.get("task") or obj.get("instruction") or obj.get("title") or ""
    contract = (obj.get("output_contract") or obj.get("outputContract")
                or obj.get("outputs") or {})
    keys, req = extract_contract_keys(contract)
    summary["contract_keys"] = keys
    summary["contract_required"] = req
    summary["material_refs"] = (obj.get("materials") or obj.get("inputs")
                                or obj.get("files") or [])
    return summary, warnings


# --------------------------------------------------------------------------- #
# 结果骨架与契约回填
# --------------------------------------------------------------------------- #
def make_skeleton(summary, started_at=None):
    now = started_at or now_iso()
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "figures": [],
        "asset_mapping": {"schema": "asset-mapping/v1", "assets": [], "stage_mapping": []},
        "style_config": {"schema": "style-config/v1"},
        "figure_spec": {"schema": "figure-spec/v1", "figures": []},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "limitations": [],
        "change_log": [{
            "time": now, "action": "scaffold",
            "detail": "落盘 partial 骨架；后续只做增量改进",
        }],
        "runtime": {
            "started_at": now,
            "finished_at": None,
            "elapsed_seconds": None,
            "model_requests_used": 0,
            "budget": {"seconds": 900, "model_requests": 64},
            "case_keys": summary.get("contract_keys", []),
        },
    }
    if not summary.get("case_present"):
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "code": "no_case_json", "blocking": True, "status": "pending_human",
            "claim": "输入目录缺少 case.json，无法确定案例对象与交付字段",
        })
    for k in summary.get("contract_keys") or []:
        if k not in res:
            res[k] = None
    res["_contract_keys"] = summary.get("contract_keys") or []
    res["_contract_required"] = summary.get("contract_required") or []
    if not (summary.get("contract_keys") or []):
        res["uncertainty"].append({
            "code": "no_contract", "blocking": False, "status": "pending_human",
            "claim": "case.json 未提供 output_contract，交付字段无法逐项校验",
        })
    return res


# --------------------------------------------------------------------------- #
# 默认样式 / 素材模板与提示词块
# --------------------------------------------------------------------------- #
def default_style():
    return {
        "schema": "style-config/v1",
        "version": "3.0.0",
        "name": "scientific-unified",
        "canvas": {"width": 800, "height": 600, "background": "#FFFFFF", "margin": 40},
        "palette": {
            "primary": "#3B6FB6", "secondary": "#7A9BCE", "accent": "#D97706",
            "positive": "#2E8B57", "negative": "#C0392B", "neutral": "#6B7280",
            "surface": "#F4F6F9", "edge": "#1F2937", "text": "#111827",
        },
        "typography": {
            "family": "Arial, Helvetica, sans-serif",
            "label_size": 14, "title_size": 18, "weight": "normal",
        },
        "stroke": {"width": 1.5, "edge_width": 1.6},
        "arrow": {"head_size": 8, "fill": "#1F2937"},
        "object_classes": {
            "default": {"shape": "roundrect", "fill": "primary", "stroke": "edge",
                        "text_fill": "surface", "rx": 8},
            "protein": {"shape": "roundrect", "fill": "primary", "stroke": "edge",
                        "text_fill": "#FFFFFF", "rx": 10},
            "cell": {"shape": "ellipse", "fill": "surface", "stroke": "edge",
                     "text_fill": "text"},
            "gene": {"shape": "pill", "fill": "secondary", "stroke": "edge",
                     "text_fill": "text"},
            "small_molecule": {"shape": "circle", "fill": "accent", "stroke": "edge",
                               "text_fill": "#FFFFFF"},
            "state": {"shape": "diamond", "fill": "neutral", "stroke": "edge",
                      "text_fill": "#FFFFFF"},
            "process": {"shape": "hexagon", "fill": "positive", "stroke": "edge",
                        "text_fill": "#FFFFFF"},
        },
        "shared_prompt_block": None,
    }


def default_asset_mapping():
    return {
        "schema": "asset-mapping/v1",
        "assets": [],
        "stage_mapping": [],
        "_note": "assets：登记案例给定素材（asset_id + locator/quote + 视觉说明）；"
                 "stage_mapping：图稿 → 使用的 asset_id / evidence_id",
    }


def _deep_merge(base, override):
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override if override is not None else base
    out = dict(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def style_prompt_block(style):
    lines = ["[STYLE BLOCK — 本系列所有图逐字复用，不得改动]"]
    lines.append("palette: " + json.dumps(style.get("palette", {}), ensure_ascii=False))
    lines.append("typography: " + json.dumps(style.get("typography", {}), ensure_ascii=False))
    lines.append("stroke: " + json.dumps(style.get("stroke", {}), ensure_ascii=False))
    lines.append("arrow: " + json.dumps(style.get("arrow", {}), ensure_ascii=False))
    lines.append("object_classes: "
                 + json.dumps(style.get("object_classes", {}), ensure_ascii=False))
    return "\n".join(lines)


def content_prompt_block(fig):
    lines = ["[CONTENT BLOCK — 仅本图内容，可随图变化]"]
    lines.append("figure_id: " + str(fig.get("figure_id") or fig.get("id") or "?"))
    lines.append("objects: " + json.dumps(fig.get("objects", []), ensure_ascii=False))
    lines.append("relationships: "
                 + json.dumps(fig.get("relationships", []), ensure_ascii=False))
    lines.append("labels: " + json.dumps(fig.get("labels", []), ensure_ascii=False))
    lines.append("preserve(内容不变量): "
                 + json.dumps(fig.get("preserve", {}), ensure_ascii=False))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 确定性 SVG 渲染
# --------------------------------------------------------------------------- #
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def _hex_points(cx, cy, r):
    pts = []
    for i in range(6):
        a = math.pi / 180.0 * (60.0 * i - 30.0)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _color(oc, pal, key, fallback):
    v = oc.get(key)
    if isinstance(v, str) and v.startswith("#"):
        return v
    return pal.get(v, fallback)


def _shape_element(obj, cls, oc, style):
    pal = style.get("palette", {})
    fill = _color(oc, pal, "fill", "#3B6FB6")
    stroke = _color(oc, pal, "stroke", "#1F2937")
    sw = float(style.get("stroke", {}).get("width", 1.5))
    cx = float(obj.get("x", 0))
    cy = float(obj.get("y", 0))
    r = float(obj.get("r") or obj.get("radius") or 24)
    w = float(obj.get("w") or obj.get("width") or 2 * r)
    h = float(obj.get("h") or obj.get("height") or 1.2 * r)
    shape = oc.get("shape", "roundrect")
    if shape == "circle":
        return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" '
                f'stroke="{stroke}" stroke-width="{sw}"/>')
    if shape == "ellipse":
        return (f'<ellipse cx="{cx}" cy="{cy}" rx="{w / 2.0}" ry="{h / 2.0}" '
                f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
    if shape == "hexagon":
        pts = " ".join(f"{x},{y}" for x, y in _hex_points(cx, cy, max(w, h) / 2.0))
        return (f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
                f'stroke-width="{sw}"/>')
    if shape == "diamond":
        pts = " ".join(f"{x},{y}" for x, y in
                       [(cx, cy - h / 2.0), (cx + w / 2.0, cy),
                        (cx, cy + h / 2.0), (cx - w / 2.0, cy)])
        return (f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
                f'stroke-width="{sw}"/>')
    if shape == "rect":
        return (f'<rect x="{cx - w / 2.0}" y="{cy - h / 2.0}" width="{w}" '
                f'height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
    rx = float(oc.get("rx", 8)) if shape != "pill" else min(w, h) / 2.0
    return (f'<rect x="{cx - w / 2.0}" y="{cy - h / 2.0}" width="{w}" height="{h}" '
            f'rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')


def _render_object(obj, style):
    cls = obj.get("class", "default")
    classes = style.get("object_classes", {})
    oc = classes.get(cls) or classes.get("default") or {}
    typo = style.get("typography", {})
    family = typo.get("family", "Arial, Helvetica, sans-serif")
    size = int(typo.get("label_size", 14))
    pal = style.get("palette", {})
    text_fill = _color(oc, pal, "text_fill", "#FFFFFF")
    label = obj.get("label") if obj.get("label") is not None else obj.get("id", "")
    attrs = (f'data-object-id="{_esc(obj.get("id", ""))}" '
             f'data-class="{_esc(cls)}" '
             f'data-evidence-id="{_esc(obj.get("evidence_id", ""))}"')
    body = _shape_element(obj, cls, oc, style)
    text = (f'<text x="{float(obj.get("x", 0))}" y="{float(obj.get("y", 0))}" '
            f'text-anchor="middle" dominant-baseline="central" '
            f'font-family="{_esc(family)}" font-size="{size}" fill="{text_fill}">'
            f'{_esc(label)}</text>')
    return f'<g {attrs}>{body}{text}</g>'


def _render_relationship(rel, fig, style):
    objs = {o.get("id"): o for o in fig.get("objects", [])}
    a = objs.get(rel.get("from"))
    b = objs.get(rel.get("to"))
    if a is None or b is None:
        return (f'<!-- relationship {_esc(rel.get("id", "?"))}: '
                f'unresolved endpoint -->')
    x1, y1 = float(a.get("x", 0)), float(a.get("y", 0))
    x2, y2 = float(b.get("x", 0)), float(b.get("y", 0))
    pal = style.get("palette", {})
    edge = pal.get("edge", "#1F2937")
    ew = float(style.get("stroke", {}).get("edge_width", 1.6))
    kind = rel.get("kind", "arrow")
    marker = ' marker-end="url(#arrowhead)"' if kind in ("arrow", "directed") else ""
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{edge}" '
            f'stroke-width="{ew}"{marker} '
            f'data-relationship-id="{_esc(rel.get("id", ""))}" '
            f'data-evidence-id="{_esc(rel.get("evidence_id", ""))}"/>')


def _render_label(lab, style):
    typo = style.get("typography", {})
    family = typo.get("family", "Arial, Helvetica, sans-serif")
    size = int(typo.get("label_size", 14))
    pal = style.get("palette", {})
    fill = lab.get("fill") or pal.get("text", "#111827")
    x = float(lab.get("x", 0))
    y = float(lab.get("y", 0))
    anchor = lab.get("anchor", "middle")
    return (f'<text x="{x}" y="{y}" text-anchor="{_esc(anchor)}" '
            f'font-family="{_esc(family)}" font-size="{size}" fill="{_esc(fill)}" '
            f'data-evidence-id="{_esc(lab.get("evidence_id", ""))}">'
            f'{_esc(lab.get("text", ""))}</text>')


def render_svg(fig, style):
    width = float(fig.get("width") or style.get("canvas", {}).get("width") or 800)
    height = float(fig.get("height") or style.get("canvas", {}).get("height") or 600)
    bg = style.get("canvas", {}).get("background", "#FFFFFF")
    typo = style.get("typography", {})
    family = typo.get("family", "Arial, Helvetica, sans-serif")
    title_size = int(typo.get("title_size", 18))
    arrow_fill = style.get("arrow", {}).get("fill", "#1F2937")
    pal = style.get("palette", {})
    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} '
                 f'{height}" width="{width}" height="{height}" role="img">')
    parts.append('<defs><marker id="arrowhead" markerWidth="10" markerHeight="7" '
                 'refX="9" refY="3.5" orient="auto" markerUnits="strokeWidth">'
                 f'<polygon points="0 0, 10 3.5, 0 7" fill="{arrow_fill}"/>'
                 '</marker></defs>')
    parts.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="{bg}"/>')
    for rel in fig.get("relationships", []):
        parts.append(_render_relationship(rel, fig, style))
    for obj in fig.get("objects", []):
        parts.append(_render_object(obj, style))
    for lab in fig.get("labels", []):
        parts.append(_render_label(lab, style))
    title = fig.get("title")
    if title:
        parts.append(f'<text x="{width / 2.0}" y="24" text-anchor="middle" '
                     f'font-family="{_esc(family)}" font-size="{title_size}" '
                     f'fill="{pal.get("text", "#111827")}">{_esc(title)}</text>')
    parts.append('</svg>')
    return "\n".join(parts)


def render_svgs(spec_path, style_path, out_dir):
    spec, errs, _w = read_json_tolerant(spec_path)
    if spec is None or not isinstance(spec, dict):
        return [], "figure_spec 不可解析: " + "; ".join(errs)
    style = default_style()
    if style_path:
        s, _e, _w2 = read_json_tolerant(style_path)
        if isinstance(s, dict):
            style = _deep_merge(style, s)
    os.makedirs(out_dir, exist_ok=True)
    produced = []
    for fig in spec.get("figures", []):
        fid = fig.get("figure_id") or fig.get("id") or "figure"
        svg = render_svg(fig, style)
        p = os.path.join(out_dir, str(fid) + ".svg")
        write_text(p, svg)
        produced.append({"path": os.path.basename(p), "kind": "svg"})
    return produced, None


# --------------------------------------------------------------------------- #
# 校验（契约、证据、产物、诚实门）
# --------------------------------------------------------------------------- #
def _check_svg(path):
    try:
        ET.parse(path)
        return None
    except Exception as e:
        return f"SVG 解析失败: {e}"


def _check_png(path):
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError as e:
        return f"PNG 读取失败: {e}"
    return None if head == b"\x89PNG\r\n\x1a\n" else "PNG 魔数错误"


def grounding_check(res, errors, warnings):
    ev_ids = set()
    for e in res.get("evidence_map", []):
        if isinstance(e, dict) and e.get("id"):
            ev_ids.add(e.get("id"))
    spec = res.get("figure_spec")
    if not isinstance(spec, dict) or not spec.get("figures"):
        warnings.append("figure_spec 缺失，无法核验图元溯源与数量")
        return
    for fig in spec.get("figures", []):
        fid = fig.get("figure_id") or fig.get("id") or "?"
        seen = {}
        for obj in fig.get("objects", []):
            cls = obj.get("class", "default")
            seen[cls] = seen.get(cls, 0) + 1
            ev = obj.get("evidence_id")
            if ev and ev not in ev_ids:
                errors.append(f"[{fid}] 对象 {obj.get('id')} 引用未知证据 {ev}")
            if not ev and not obj.get("inferred"):
                warnings.append(f"[{fid}] 对象 {obj.get('id')} 无 evidence_id 且未标 inferred")
        for cls, n in (fig.get("counts") or {}).items():
            if seen.get(cls, 0) != n:
                errors.append(f"[{fid}] counts[{cls}]={n} 与实际对象数 {seen.get(cls, 0)} 不一致")
        for rel in fig.get("relationships", []):
            ev = rel.get("evidence_id")
            if ev and ev not in ev_ids:
                errors.append(f"[{fid}] 关系 {rel.get('id')} 引用未知证据 {ev}")
        preserve = fig.get("preserve")
        if not isinstance(preserve, dict) or not preserve:
            warnings.append(f"[{fid}] 缺 preserve（内容不变量），无法做前后核对")
        elif preserve.get("nodes") is not None:
            pn = int(preserve["nodes"])
            if pn != len(fig.get("objects", [])):
                errors.append(f"[{fid}] preserve.nodes={pn} 与 objects 数 "
                              f"{len(fig.get('objects', []))} 不一致")


def validate_result_doc(res, output_dir, contract_keys):
    errors, warnings = [], []
    if not isinstance(res, dict):
        return ["result 顶层不是对象"], []
    if res.get("case_id") in (None, ""):
        errors.append("case_id 缺失或为空")
    if res.get("status") not in RESULT_STATUSES:
        errors.append(f"status 非法: {res.get('status')!r}")
    for k in (contract_keys or res.get("_contract_keys") or []):
        if k not in res:
            errors.append(f"output_contract 字段缺失: {k}")
    for e in res.get("evidence_map", []):
        if not isinstance(e, dict):
            errors.append("evidence_map 含非对象条目")
            continue
        st = e.get("status")
        if st not in EVIDENCE_STATUSES:
            errors.append(f"evidence {e.get('id')} status 非法: {st!r}")
        if not e.get("locator"):
            errors.append(f"evidence {e.get('id')} 缺 locator")
        if st != "not_reported" and not e.get("quote"):
            errors.append(f"evidence {e.get('id')} 缺 quote（not_reported 除外）")
    for o in res.get("primary_outputs", []):
        p = o.get("path")
        if not p:
            errors.append("primary_outputs 条目缺 path")
            continue
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.exists(full):
            errors.append(f"产物不存在: {p}")
            continue
        kind = o.get("kind") or os.path.splitext(p)[1].lstrip(".").lower()
        if kind == "svg":
            err = _check_svg(full)
            if err:
                errors.append(f"{p}: {err}")
        elif kind == "png":
            err = _check_png(full)
            if err:
                errors.append(f"{p}: {err}")
    grounding_check(res, errors, warnings)
    if res.get("status") == "complete" and errors:
        errors.append("status=complete 但存在校验错误，应降级为 partial")
    return errors, warnings


def validate_result(result_path, output_dir, contract_keys):
    res, errs, warns = read_json_tolerant(result_path)
    if res is None:
        return [f"result.json 不可解析: {'; '.join(errs)}"], warns
    return validate_result_doc(res, output_dir, contract_keys)


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def scan_outputs(out_dir):
    produced = []
    if not os.path.isdir(out_dir):
        return produced
    for name in sorted(os.listdir(out_dir)):
        p = os.path.join(out_dir, name)
        if not os.path.isfile(p):
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext == ".svg":
            produced.append({"path": name, "kind": "svg"})
        elif ext == ".png":
            produced.append({"path": name, "kind": "png"})
        elif ext == ".pdf":
            produced.append({"path": name, "kind": "pdf"})
    return produced


def compute_status(res, errors):
    if errors:
        return "partial"
    if not res.get("primary_outputs"):
        return "insufficient_evidence"
    for u in res.get("uncertainty", []):
        if isinstance(u, dict) and u.get("blocking"):
            return "partial"
    for p in res.get("pending_human", []):
        if isinstance(p, dict) and p.get("blocking"):
            return "partial"
    return "complete"


def finalize_result(result_path, evidence_path, assets_path, style_path,
                    spec_path, out_dir):
    res, errs, _w = read_json_tolerant(result_path)
    if res is None or not isinstance(res, dict):
        return None, "result.json 不可解析: " + "; ".join(errs)
    for key, path in (("evidence_map", evidence_path), ("asset_mapping", assets_path),
                      ("style_config", style_path), ("figure_spec", spec_path)):
        if path and os.path.exists(path):
            obj, e2, _w2 = read_json_tolerant(path)
            if obj is not None:
                res[key] = obj
            else:
                res["errors"].append(f"合并 {key} 失败: {'; '.join(e2)}")
    res["primary_outputs"] = scan_outputs(out_dir)
    spec = res.get("figure_spec") if isinstance(res.get("figure_spec"), dict) else {}
    figs = []
    for f in spec.get("figures", []):
        figs.append({
            "figure_id": f.get("figure_id") or f.get("id"),
            "source_ref": f.get("source_ref", ""),
            "evidence_ids": f.get("evidence_ids", []),
        })
    if not figs:
        for o in res["primary_outputs"]:
            if o.get("kind") == "svg":
                figs.append({"figure_id": os.path.splitext(o["path"])[0],
                             "source_ref": ""})
    res["figures"] = figs
    for k in res.get("_contract_keys") or []:
        if k not in res:
            res[k] = None
    contract_keys = res.get("_contract_keys") or []
    errors, warnings = validate_result_doc(res, out_dir, contract_keys)
    res["_validation"] = {"errors": errors, "warnings": warnings, "time": now_iso()}
    res["status"] = compute_status(res, errors)
    res["runtime"]["finished_at"] = now_iso()
    start = _parse_iso(res["runtime"].get("started_at"))
    if start is not None:
        res["runtime"]["elapsed_seconds"] = round(
            (datetime.now(timezone.utc) - start).total_seconds(), 1)
    write_json(result_path, res)
    return res, None


def _parse_iso(s):
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None
