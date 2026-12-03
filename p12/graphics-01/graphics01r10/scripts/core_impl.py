#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — figure-series-harmonizer 的确定性实现层（仅标准库）。

设计取舍（与常见「spec 直接画 SVG」的写法不同）：
  1. 场景图 IR（ir.json）是唯一事实来源：对象、关系、计数、保留不变量、
     朝向、素材引用全部落在 IR 里，提示词与 SVG 兜底都从 IR 展开。
  2. 提示词计划（prompts.json）把「逐字相同的风格块」与「随图变化的内容块」
     显式分离并哈希，一致性可程序化校验而不是口头承诺。
  3. 校验先于收尾：verify 在 finalize 之前跑不变量检查，未通过不得置 complete。
  4. 契约回填是结构保持的深拷贝：只把叶子默认成 null/[]，不改名、不删键。

本模块不做视觉识别、不调生图模型，也不伪造 PNG；这些由 Agent 完成并如实标注
basis 与降级原因。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
ALLOWED_STATUS = {
    "ok", "complete", "partial", "failed",
    "insufficient_evidence", "input_error", "conflict",
}
EVIDENCE_BASIS = {"vision", "ocr", "text", "given", "mixed"}
EVIDENCE_STATUS = {"confirmed", "inferred", "pending_human", "conflict", "not_reported"}
ROLE_SET = {"node", "edge", "container", "label", "icon", "group"}
ORIENTATION_SET = {"horizontal", "vertical", "grid", "radial", "free"}
MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 单文本材料上限，超限跳过并记录

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"}
VECTOR_EXT = {".svg", ".eps", ".ai"}
PDF_EXT = {".pdf"}
TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv", ".xml", ".log", ".rst"}
SKIP_NAMES = {"case.json", "task.md", "result.json", "inventory.json",
              "prompts.json", "ir.json", "style_config.json",
              "asset_mapping.json", "evidence_map.json"}
SKIP_DIRS = {".git", "__pycache__", ".parser", "node_modules"}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso() -> str:
    """返回带时区的 ISO8601 时间（UTC）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: str, data, ensure_ascii: bool = False) -> str:
    """原子写 JSON：先写临时文件再替换，失败不留下半截文件。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=ensure_ascii, indent=2, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)
    return path


def read_text_safe(path: str):
    """容错读文本：优先 utf-8-sig，失败回退 latin-1；超限截断并返回警告。

    返回 (text, warnings)。文本材料只用于辅助抽取，视觉判断仍以 Agent 为准。
    """
    warnings = []
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return "", [f"无法读取大小 {path}: {e}"]
    if size > MAX_MATERIAL_BYTES:
        return "", [f"材料超限已跳过({size} > {MAX_MATERIAL_BYTES} bytes): {path}"]
    if size == 0:
        return "", [f"空文件: {path}"]
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                return f.read(), warnings
        except UnicodeDecodeError:
            continue
        except OSError as e:
            return "", [f"读取失败 {path}: {e}"]
    return "", ["文本编码无法解析，已跳过: " + path]


def read_json_safe(path: str):
    """容错读 JSON：返回 (data, errors)。坏 JSON 不抛异常，记录错误。"""
    text, warns = read_text_safe(path)
    errors = list(warns)
    if not text.strip():
        return None, errors + ["空 JSON: " + path]
    try:
        return json.loads(text), errors
    except json.JSONDecodeError as e:
        return None, errors + [f"JSON 解析失败 {path}: {e}"]


def classify_material(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VECTOR_EXT:
        return "vector"
    if ext in PDF_EXT:
        return "pdf"
    if ext in TEXT_EXT:
        return "text"
    if ext in {".py", ".sh", ".js", ".ts"}:
        return "code"
    return "other"


# ---------------------------------------------------------------------------
# 输入发现与契约解析
# ---------------------------------------------------------------------------
def _walk_files(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            yield os.path.join(dirpath, fn)


def discover_inputs(input_dir: str):
    """发现 /input 下的 case.json、task.md 与材料文件。

    返回 (case_path, task_path, materials, warnings)。
    不假设固定文件名层级：先在根目录找，找不到再递归搜索。
    """
    warnings = []
    input_dir = os.path.abspath(input_dir)
    case_path = ""
    task_path = ""
    materials = []

    if not os.path.isdir(input_dir):
        return "", "", [], [f"输入目录不存在: {input_dir}"]

    cand_case = os.path.join(input_dir, "case.json")
    cand_task = os.path.join(input_dir, "task.md")
    if os.path.isfile(cand_case):
        case_path = cand_case
    if os.path.isfile(cand_task):
        task_path = cand_task

    for fp in _walk_files(input_dir):
        base = os.path.basename(fp)
        if not case_path and base == "case.json":
            case_path = fp
        elif not task_path and base == "task.md":
            task_path = fp
        elif base in SKIP_NAMES:
            continue
        else:
            materials.append(fp)

    materials = sorted(set(materials))
    if not case_path:
        warnings.append("未发现 case.json，将以 insufficient_evidence 骨架落盘")
    return case_path, task_path, materials, warnings


def _dig(obj, *keys, default=None):
    """按多个候选键依次取值（大小写不敏感的常见变体）。"""
    if not isinstance(obj, dict):
        return default
    for k in keys:
        if k in obj and obj[k] not in (None, "", []):
            return obj[k]
    # 小写/驼峰兜底
    lowered = {str(k).lower(): v for k, v in obj.items()}
    for k in keys:
        lk = k.lower()
        if lk in lowered and lowered[lk] not in (None, "", []):
            return lowered[lk]
    return default


def parse_case(case_path: str):
    """解析 case.json，返回 (summary, warnings)。

    summary 含 case_id、contract、materials_hint、case_keys。
    """
    warnings = []
    summary = {"case_id": "unknown", "contract": None, "case_keys": [],
               "materials_hint": [], "notes": ""}
    if not case_path or not os.path.isfile(case_path):
        return summary, ["无 case.json"]
    data, errors = read_json_safe(case_path)
    warnings.extend(errors)
    if not isinstance(data, dict):
        return summary, warnings + ["case.json 顶层不是对象"]

    summary["case_id"] = _dig(data, "case_id", "id", "caseId", "armiId", "challenge_id",
                              default="unknown") or "unknown"
    summary["case_keys"] = sorted(data.keys())
    contract = _dig(data, "output_contract", "contract", "outputs", "output_spec",
                    "result_schema", default=None)
    summary["contract"] = contract if isinstance(contract, dict) else None

    mat_hint = _dig(data, "materials", "assets", "files", "inputs", default=None)
    if isinstance(mat_hint, list):
        summary["materials_hint"] = [x for x in mat_hint if isinstance(x, str)]
    elif isinstance(mat_hint, dict):
        summary["materials_hint"] = [v for v in mat_hint.values() if isinstance(v, str)]

    notes = _dig(data, "task", "description", "notes", "instruction", default="")
    if isinstance(notes, str):
        summary["notes"] = notes
    return summary, warnings


def default_leaf(v):
    """把契约叶子默认成 null/[]，dict 递归、list 置空、标量置 null。"""
    if isinstance(v, dict):
        return {k: default_leaf(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def echo_contract(contract):
    """结构保持地回填契约：深拷贝形状，叶子默认 null/[]，不改名不删键。"""
    if not isinstance(contract, dict):
        return {}
    return default_leaf(contract)


def deep_overlay(base, overlay):
    """把 overlay 深合并进 base：dict 递归保留未知键，标量/列表以 overlay 为准。"""
    if isinstance(base, dict) and isinstance(overlay, dict):
        out = dict(base)
        for k, v in overlay.items():
            out[k] = deep_overlay(out[k], v) if k in out else v
        return out
    return overlay


def missing_contract_keys(contract, result, prefix=""):
    """递归检查 result 是否包含 contract 的全部键，返回缺失路径列表。"""
    missing = []
    if not isinstance(contract, dict) or not isinstance(result, dict):
        return missing
    for k in contract:
        path = f"{prefix}.{k}" if prefix else k
        if k not in result:
            missing.append(path)
        elif isinstance(contract[k], dict) and isinstance(result[k], dict):
            missing.extend(missing_contract_keys(contract[k], result[k], path))
    return missing


# ---------------------------------------------------------------------------
# 骨架与中间表示
# ---------------------------------------------------------------------------
def default_style():
    return {
        "schema": "style-config/v1",
        "palette": {"background": "#ffffff", "ink": "#1a1a1a", "accent": "#2c6fbb"},
        "font": {"family": "system-ui,sans-serif", "size_px": 12, "title_size_px": 14},
        "line": {"width_px": 1.5, "arrow_style": "solid"},
        "tokens": {},
        "_note": "tokens: 每个 object class 唯一一套 draw/icon/color/font；新增 class 只加 token",
    }


def default_assets():
    return {
        "schema": "asset-mapping/v1",
        "assets": [],
        "stage_mapping": [],
        "_note": "assets: asset_id+locator/quote+视觉说明；stage_mapping: 图稿→使用素材 id",
    }


def default_ir_template(case_id: str):
    return {
        "schema": "figure-ir/v1",
        "case_id": case_id,
        "figures": [],
        "_note": ("figures 每项含 figure_id/source_ref/orientation/preserve/"
                  "objects(含 class,label,count,asset_id,evidence_id)/relations"),
    }


def make_skeleton(summary, now: str):
    """构造合法 partial 骨架；契约键原样回填，标准字段全量初始化。"""
    contract = summary.get("contract") if isinstance(summary.get("contract"), dict) else {}
    case_id = summary.get("case_id") or "unknown"
    status = ("partial" if contract or summary.get("materials_hint")
              else "insufficient_evidence")
    base = {
        "case_id": case_id,
        "status": status,
        "primary_outputs": [],
        "figures": [],
        "asset_mapping": {
            "path": "asset_mapping.json", "schema": "asset-mapping/v1",
            "assets": [], "stage_mapping": [],
        },
        "style_config": {"path": "style_config.json", "schema": "style-config/v1"},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": now, "action": "scaffold",
                        "detail": "先落盘 partial/insufficient 骨架，之后只做增量改进"}],
        "runtime": {
            "started_at": now,
            "case_keys": sorted(summary.get("case_keys", [])),
            "contract_keys": list(contract.keys()),
        },
    }
    return deep_overlay(echo_contract(contract), base)


# ---------------------------------------------------------------------------
# IR / 样式 / 素材加载
# ---------------------------------------------------------------------------
def load_json_opt(path: str):
    if not path or not os.path.isfile(path):
        return None, [f"缺失文件: {path or '<空路径>'}"]
    data, errors = read_json_safe(path)
    if not isinstance(data, dict):
        return None, errors + [f"顶层不是对象: {path}"]
    return data, errors


def norm_ir(ir, case_id: str):
    """补全 IR 缺省字段，保证下游 render/plan/verify 不因缺键崩溃。"""
    if not isinstance(ir, dict):
        ir = {}
    ir.setdefault("schema", "figure-ir/v1")
    ir.setdefault("case_id", case_id or "unknown")
    ir.setdefault("figures", [])
    return ir


# ---------------------------------------------------------------------------
# 提示词计划：风格块只定义一次，内容块随图变化
# ---------------------------------------------------------------------------
def render_style_block(style) -> str:
    """由 style_config 确定性展开「风格块」。所有图共享同一字符串。"""
    if not isinstance(style, dict):
        style = {}
    palette = style.get("palette", {}) or {}
    font = style.get("font", {}) or {}
    line = style.get("line", {}) or {}
    tokens = style.get("tokens", {}) or {}
    lines = [
        "【系列统一风格 · 所有图逐字一致，不得改动】",
        f"调色板: {json.dumps(palette, ensure_ascii=False)}",
        f"字体: {json.dumps(font, ensure_ascii=False)}",
        f"线宽与箭头: {json.dumps(line, ensure_ascii=False)}",
        "对象画法令牌(object class → 唯一 draw/icon/color):",
    ]
    for cls in sorted(tokens):
        tok = tokens[cls]
        if isinstance(tok, dict):
            lines.append(f"- {cls}: {json.dumps(tok, ensure_ascii=False, sort_keys=True)}")
        else:
            lines.append(f"- {cls}: {tok}")
    lines.append("")
    return "\n".join(lines)


def _obj_line(obj):
    cls = obj.get("class", "未命名")
    label = obj.get("label", "")
    count = obj.get("count", 1)
    asset = obj.get("asset_id", "")
    s = f"- 对象[{cls}] 标签={label!r} 数量={count}"
    if asset:
        s += f" 素材={asset}"
    if obj.get("evidence_id"):
        s += f" 证据={obj['evidence_id']}"
    return s


def render_content_block(fig, assets) -> str:
    """由 IR 单图展开「内容块」。"""
    f_id = fig.get("figure_id", "未命名")
    orientation = fig.get("orientation", "free")
    preserve = fig.get("preserve", []) or []
    lines = [
        f"【内容块 · 图 {f_id}】",
        f"版式方向: {orientation}",
        "必须保留(不得增删改): " + ("、".join(map(str, preserve)) if preserve else "无"),
        "对象与数量:",
    ]
    for obj in fig.get("objects", []) or []:
        lines.append(_obj_line(obj))
    rels = fig.get("relations", []) or []
    if rels:
        lines.append("关系(方向不可反):")
        for r in rels:
            lines.append(f"- {r.get('from')} --{r.get('kind','关联')}--> {r.get('to')}")
    if fig.get("source_ref"):
        lines.append(f"内容来源: {fig['source_ref']}")
    lines.append("")
    return "\n".join(lines)


def build_prompts(ir, style, assets):
    """返回 prompts.json 结构：style_block 一次、每图 content_block + 组装 prompt。"""
    style_block = render_style_block(style)
    digest = hashlib.sha1(style_block.encode("utf-8")).hexdigest()[:12]
    figures = []
    for fig in ir.get("figures", []) or []:
        content = render_content_block(fig, assets)
        figures.append({
            "figure_id": fig.get("figure_id", "未命名"),
            "style_block_hash": digest,
            "content_block": content,
            "prompt": style_block + "\n" + content,
        })
    return {
        "schema": "prompt-plan/v1",
        "style_block": style_block,
        "style_block_hash": digest,
        "figures": figures,
    }


# ---------------------------------------------------------------------------
# SVG 兜底渲染（确定性、可编辑、带溯源属性）
# ---------------------------------------------------------------------------
def _svg_attr(**kw):
    return " ".join(f'{k}="{html.escape(str(v), quote=True)}"' for k, v in kw.items() if v is not None)


def _layout_positions(flat, orientation, width=1200, height=800):
    n = max(len(flat), 1)
    margin = 70
    if orientation == "vertical":
        return [(width / 2, margin + i * (height - 2 * margin) / max(n - 1, 1)) for i in range(n)]
    if orientation == "grid":
        import math
        cols = max(1, math.ceil(math.sqrt(n)))
        rows = math.ceil(n / cols)
        pos = []
        for i in range(n):
            r, c = divmod(i, cols)
            x = margin + (c + 0.5) * (width - 2 * margin) / cols
            y = margin + (r + 0.5) * (height - 2 * margin) / max(rows, 1)
            pos.append((x, y))
        return pos
    # 默认水平
    return [(margin + i * (width - 2 * margin) / max(n - 1, 1), height / 2) for i in range(n)]


def _token_for(style, cls):
    tokens = (style or {}).get("tokens", {}) or {}
    tok = tokens.get(cls)
    if isinstance(tok, dict):
        return tok
    return {}


def _svg_color(tok, key, default):
    v = tok.get(key)
    if isinstance(v, dict):
        v = v.get("fill") or v.get("color")
    return v or default


def render_svg(fig, style):
    """由单图 IR 确定性渲染可编辑 SVG；画不出来就返回错误，绝不伪造 PNG。"""
    orientation = fig.get("orientation", "free")
    preserve = fig.get("preserve", []) or []
    objects = fig.get("objects", []) or []
    relations = fig.get("relations", []) or []

    flat = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        count = obj.get("count", 1)
        try:
            count = max(1, int(count))
        except (TypeError, ValueError):
            count = 1
        for i in range(count):
            flat.append((obj.get("object_id", f"o{len(flat)}"),
                         obj.get("class", "未命名"), obj.get("label", ""), obj, i))
    pos = _layout_positions(flat, orientation)
    id2pos = {}
    for (oid, cls, label, obj, idx), (x, y) in zip(flat, pos):
        key = oid if idx == 0 else f"{oid}__{idx}"
        id2pos[key] = (x, y)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="800" '
                 'viewBox="0 0 1200 800" data-schema="figure-ir/svg/v1" '
                 f'data-figure-id="{html.escape(str(fig.get("figure_id", "fig")), quote=True)}">')
    parts.append('<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" '
                 'refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#1a1a1a"/></marker></defs>')
    parts.append(f'<!-- 兜底 SVG：科学内容已由 IR 程序化展开；请按 style_config 复核。 -->')
    parts.append(f'<!-- preserve: {html.escape("、".join(map(str, preserve)))} -->')

    for r in relations:
        if not isinstance(r, dict):
            continue
        a = id2pos.get(r.get("from"))
        b = id2pos.get(r.get("to"))
        if a and b:
            kind = r.get("kind", "关联")
            parts.append(f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" '
                         f'y2="{b[1]:.1f}" stroke="#1a1a1a" stroke-width="1.5" '
                         'marker-end="url(#arrow)" '
                         f'data-relation="{html.escape(str(kind), quote=True)}"/>')

    for (oid, cls, label, obj, idx), (x, y) in zip(flat, pos):
        tok = _token_for(style, cls)
        fill = _svg_color(tok, "color", "#ffffff")
        stroke = _svg_color(tok, "color", "#1a1a1a")
        shape = tok.get("shape", "circle")
        ev = obj.get("evidence_id", "")
        attrs = {"data-object-id": oid, "data-class": cls,
                 "data-evidence-id": ev or None, "data-instance": idx}
        if shape == "rect":
            parts.append(f'<rect x="{x-38:.1f}" y="{y-24:.1f}" width="76" height="48" '
                         f'rx="6" fill="{html.escape(str(fill))}" stroke="{html.escape(str(stroke))}" '
                         f'stroke-width="1.5" {_svg_attr(**attrs)}/>')
        else:
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="30" '
                         f'fill="{html.escape(str(fill))}" stroke="{html.escape(str(stroke))}" '
                         f'stroke-width="1.5" {_svg_attr(**attrs)}/>')
        if label:
            parts.append(f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="middle" '
                         f'dominant-baseline="middle" font-family="system-ui,sans-serif" '
                         f'font-size="12" fill="#1a1a1a" {_svg_attr(**attrs)}>'
                         f'{html.escape(str(label))}</text>')
    parts.append('</svg>')
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def verify_evidence(evidence):
    errors, warnings = [], []
    if not isinstance(evidence, list):
        return [f"evidence_map 应为列表，实际 {type(evidence).__name__}"], warnings
    seen = set()
    for i, e in enumerate(evidence):
        idx = e.get("id", f"#{i}")
        if idx in seen:
            warnings.append(f"evidence 重复 id: {idx}")
        seen.add(idx)
        if not e.get("locator"):
            errors.append(f"evidence[{idx}] 缺 locator")
        if not isinstance(e.get("quote"), str) or not e["quote"].strip():
            errors.append(f"evidence[{idx}] 缺逐字 quote")
        if e.get("basis") not in EVIDENCE_BASIS:
            warnings.append(f"evidence[{idx}] basis 不在枚举: {e.get('basis')}")
        if e.get("status") not in EVIDENCE_STATUS:
            warnings.append(f"evidence[{idx}] status 不在枚举: {e.get('status')}")
    return errors, warnings


def verify_ir(ir, style, assets, evidence):
    errors, warnings = [], []
    figures = ir.get("figures", []) or []
    if not isinstance(figures, list):
        return ["figures 应为列表"], warnings
    if not figures:
        errors.append("IR 未登记任何 figure")

    style_tokens = (style or {}).get("tokens", {}) or {}
    asset_ids = {a.get("asset_id") for a in ((assets or {}).get("assets", []) or [])
                 if isinstance(a, dict)}
    ev_ids = {e.get("id") for e in (evidence or []) if isinstance(e, dict)}

    for fi, fig in enumerate(figures):
        f_id = fig.get("figure_id", f"#{fi}")
        if not fig.get("figure_id"):
            errors.append(f"figure[{fi}] 缺 figure_id")
        if not fig.get("source_ref"):
            warnings.append(f"figure[{f_id}] 未登记 source_ref")
        orientation = fig.get("orientation", "free")
        if orientation not in ORIENTATION_SET:
            warnings.append(f"figure[{f_id}] orientation 非标准值: {orientation}")
        if not isinstance(fig.get("preserve", []), list):
            errors.append(f"figure[{f_id}] preserve 应为列表")

        objs = fig.get("objects", []) or []
        oids = set()
        for oi, obj in enumerate(objs):
            oid = obj.get("object_id")
            if not oid:
                errors.append(f"figure[{f_id}].objects[{oi}] 缺 object_id")
                continue
            if oid in oids:
                warnings.append(f"figure[{f_id}] object_id 重复: {oid}")
            oids.add(oid)
            cls = obj.get("class")
            if not cls:
                errors.append(f"figure[{f_id}].{oid} 缺 class")
            elif cls not in style_tokens:
                warnings.append(f"object class 无 style token: {cls}")
            if not isinstance(obj.get("label", ""), str) or not obj.get("label"):
                warnings.append(f"figure[{f_id}].{oid} 缺 label")
            count = obj.get("count", 1)
            if not isinstance(count, int) or count < 1:
                errors.append(f"figure[{f_id}].{oid} count 应为 ≥1 整数: {count!r}")
            if obj.get("asset_id") and obj["asset_id"] not in asset_ids:
                warnings.append(f"asset_id 未在 asset_mapping 登记: {obj['asset_id']}")
            if obj.get("evidence_id") and obj["evidence_id"] not in ev_ids:
                warnings.append(f"evidence_id 未在 evidence_map 登记: {obj['evidence_id']}")

        for ri, r in enumerate(fig.get("relations", []) or []):
            if not r.get("from") or not r.get("to"):
                errors.append(f"figure[{f_id}].relations[{ri}] 缺 from/to")
            elif r.get("from") not in oids or r.get("to") not in oids:
                errors.append(f"figure[{f_id}].relations[{ri}] 指向未定义 object_id")
            if not r.get("kind"):
                warnings.append(f"figure[{f_id}].relations[{ri}] 缺 kind")
    return errors, warnings


def verify_assets(assets):
    errors, warnings = [], []
    if not isinstance(assets, dict):
        return ["asset_mapping 顶层应为对象"], warnings
    seen = set()
    for i, a in enumerate(assets.get("assets", []) or []):
        aid = a.get("asset_id", f"#{i}")
        if aid in seen:
            warnings.append(f"asset_id 重复: {aid}")
        seen.add(aid)
        if not a.get("asset_id"):
            errors.append(f"assets[{i}] 缺 asset_id")
        if not a.get("locator") or not isinstance(a.get("quote"), str) or not a["quote"].strip():
            errors.append(f"asset[{aid}] 缺 locator 或逐字 quote")
    return errors, warnings


def verify_files(result, output_dir):
    errors, warnings = [], []
    if not os.path.isdir(output_dir):
        return [f"输出目录不存在: {output_dir}"], warnings
    for p in result.get("primary_outputs", []) or []:
        if not isinstance(p, dict) or not p.get("path"):
            continue
        fp = os.path.join(output_dir, p["path"])
        if not os.path.isfile(fp):
            errors.append(f"primary_outputs 产物不存在: {p['path']}")
            continue
        kind = (p.get("kind") or "").lower()
        if kind == "svg":
            try:
                ET.parse(fp)
            except Exception as e:
                errors.append(f"SVG 无法解析 {p['path']}: {e}")
        elif kind == "png":
            with open(fp, "rb") as f:
                if f.read(8)[:8] != b"\x89PNG\r\n\x1a\n":
                    errors.append(f"PNG 魔数不符: {p['path']}")
    return errors, warnings


def verify_result(result, ir, style, assets, evidence, output_dir, contract):
    """汇总校验：返回 (errors, warnings)。errors 非空则不能置 complete。"""
    errors, warnings = [], []
    if not isinstance(result, dict):
        return ["result 顶层应为对象"], warnings
    if not result.get("case_id"):
        errors.append("result 缺 case_id")
    if result.get("status") not in ALLOWED_STATUS:
        errors.append(f"status 非法: {result.get('status')!r}")

    if isinstance(contract, dict):
        miss = missing_contract_keys(contract, result)
        if miss:
            errors.append("result 缺契约键: " + ", ".join(miss[:12]))

    e1, w1 = verify_evidence(evidence)
    e2, w2 = verify_ir(ir, style, assets, evidence)
    e3, w3 = verify_assets(assets)
    e4, w4 = verify_files(result, output_dir)
    errors += e1 + e2 + e3 + e4
    warnings += w1 + w2 + w3 + w4
    return errors, warnings


# ---------------------------------------------------------------------------
# 合并收尾
# ---------------------------------------------------------------------------
def finalize_result(result_path, ir_path, evidence_path, assets_path, style_path,
                    out_dir, contract=None):
    """把 IR/证据/素材/样式合并进 result.json，校验后诚实置 status。

    contract：case.json 的 output_contract（dict 或 None），用于契约键校验；
    不写入产物内部字段。
    """
    result, rerr = load_json_opt(result_path)
    if result is None:
        return {"ok": False, "error": "; ".join(rerr)}
    ir, _ = load_json_opt(ir_path)
    if ir is None:
        ir = default_ir_template(result.get("case_id", "unknown"))
    evidence = (load_json_opt(evidence_path)[0] or {}).get("evidence_map", [])
    assets = load_json_opt(assets_path)[0] or default_assets()
    style = load_json_opt(style_path)[0] or default_style()

    ir = norm_ir(ir, result.get("case_id", "unknown"))
    now = now_iso()

    primary = []
    figures = []
    for fig in ir.get("figures", []) or []:
        fid = fig.get("figure_id", "fig")
        svg_rel = f"{fid}.svg"
        svg_abs = os.path.join(out_dir, svg_rel)
        os.makedirs(out_dir, exist_ok=True)
        svg_text = render_svg(fig, style)
        with open(svg_abs, "w", encoding="utf-8", newline="\n") as f:
            f.write(svg_text + "\n")
        primary.append({"path": svg_rel, "kind": "svg"})
        figures.append({"figure_id": fid, "source_ref": fig.get("source_ref", "")})

    evidence_full = {"schema": "evidence-map/v1", "evidence_map": evidence}
    ev_path = os.path.join(out_dir, "evidence_map.json")
    write_json(ev_path, evidence_full)

    assets["path"] = "asset_mapping.json"
    style["path"] = "style_config.json"
    write_json(os.path.join(out_dir, "asset_mapping.json"), assets)
    write_json(os.path.join(out_dir, "style_config.json"), style)
    write_json(os.path.join(out_dir, "ir.json"), ir)

    overlay = {
        "case_id": result.get("case_id", ir.get("case_id", "unknown")),
        "primary_outputs": primary,
        "figures": figures,
        "asset_mapping": assets,
        "style_config": style,
        "evidence_map": evidence,
        "ir": {"path": "ir.json", "schema": "figure-ir/v1"},
        "change_log": (result.get("change_log") or []) +
                      [{"time": now, "action": "finalize",
                        "detail": f"合并 {len(figures)} 图、{len(evidence)} 条证据"}],
    }
    merged = deep_overlay(result, overlay)

    if not isinstance(contract, dict):
        contract = {}
        if isinstance(merged.get("runtime"), dict) and isinstance(merged["runtime"].get("contract"), dict):
            contract = merged["runtime"]["contract"]

    errors, warnings = verify_result(merged, ir, style, assets, evidence, out_dir, contract)
    if errors:
        merged["status"] = "partial"
        merged.setdefault("errors", [])
        for e in errors:
            if e not in merged["errors"]:
                merged["errors"].append(e)
    else:
        # 无素材/无图稿时不可自称 complete
        if not ir.get("figures"):
            merged["status"] = "insufficient_evidence"
        elif not result.get("case_id") or result["case_id"] == "unknown":
            merged["status"] = "partial"
        else:
            merged["status"] = "complete"
    merged.setdefault("degradations", [])
    merged.setdefault("uncertainty", [])
    merged.setdefault("pending_human", [])
    merged["_validation"] = {"errors": errors, "warnings": warnings}
    write_json(result_path, merged)
    return {"ok": True, "status": merged["status"], "errors": errors,
            "warnings": warnings, "figures": len(figures),
            "evidence": len(evidence), "result": result_path}
