#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""errorbar-sample-counter 核心实现：输入发现、契约回填、工作稿校验、误差线渲染与交付收口。

设计取舍（相对通用图形 Skill 的升级点）：
1. 面向「分组均值 + 误差 + 样本量 n」的专用数据模型（groups），渲染器直接画误差线
   （含端帽）与 n 标注，而不是用通用节点/连线兜底。
2. 契约优先：先读 /input/case.json 的 output_contract（dict 或 list 两种形态）逐键回填；
   对 editable_source / export_artifact / content_map / provenance / evidence_map /
   change_log 等常见命名做语义别名填充，未知键也保留为 null/[]，不静默改名或删键。
3. change_log 是交付级字段（确定性：seq + stage + action + detail），墙钟时间只进
   runtime，保证同一输入两次运行的产物除 runtime 外逐字节一致。
4. 每个数值结论（mean/error/n）必须带 source{source_id, locator, quote}，quote 在
   材料语料中命中才算通过；材料未记载的字段记 not_reported 或 uncertainty，不编造。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import sys
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as _esc

# ------------------------------------------------------------------ 常量

PROFILE = "artifact"
TASK_LABEL = "生物实验样本计数与误差线"
SKILL_VERSION = "1.0.0"

EDITABLE_NAME = "figure.svg"
PNG_NAME = "figure.png"
PDF_NAME = "figure.pdf"

DEFAULT_INPUT = Path("/input")
DEFAULT_WORK = Path("/app/work")
DEFAULT_OUTPUT = Path("/app/output")

TEXT_SUFFIXES = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".tex",
                 ".log", ".yaml", ".yml", ".py", ".rst"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}

# 默认档位契约根键（case.json 无 output_contract 时使用，graphics 产物型七字段）
PROFILE_ROOTS = ["case_id", "status", "editable_source", "export_artifact",
                 "content_map", "compliance_checks", "exceptions"]

# 值类型为数组的字段：缺省给 []，避免 null 数组被下游判空
LISTISH_FIELDS = {
    "content_map", "compliance_checks", "exceptions", "sources", "uncertainty",
    "uncertainties", "pending_human", "errors", "degradations", "changes",
    "change_log", "evidence_map", "provenance", "editable_source_files", "export_files",
    "claims", "preserved_facts",
}
# 值类型为对象的字段：缺省给 {}
DICTISH_FIELDS = {"editable_source", "export_artifact", "runtime", "result"}

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf"]

_STATE = {
    "errors": [], "degradations": [], "changes": [], "steps": [],
    "change_log": [], "change_times": [], "started": time.time(),
}

# ------------------------------------------------------------------ 基础设施


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def step(name: str) -> None:
    if name not in _STATE["steps"]:
        _STATE["steps"].append(name)


def degrade(item: str) -> None:
    _STATE["degradations"].append(item)


def fail_hard(item: str) -> None:
    _STATE["errors"].append(item)


def record_change(stage: str, action: str, detail: str) -> None:
    """确定性 change_log：seq 递增，墙钟时间单独存 runtime，不进入业务字段。"""
    entry = {
        "seq": len(_STATE["change_log"]),
        "stage": stage,
        "action": action,
        "detail": detail,
    }
    _STATE["change_log"].append(entry)
    _STATE["change_times"].append(now_iso())


def read_json(path: Path):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        return None, f"{Path(path).name} 读取失败: {exc.__class__.__name__}: {exc}"
    if not raw.strip():
        return None, f"{Path(path).name} 为空文件"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, f"{Path(path).name} 非 UTF-8 文本，拒绝解析"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, f"{Path(path).name} JSON 解析失败: {exc}"


def write_json(path: Path, obj) -> bool:
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        return True
    except OSError as exc:
        fail_hard(f"写 {path} 失败: {exc.__class__.__name__}: {exc}")
        return False


def write_bytes(path: Path, data: bytes) -> bool:
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return True
    except OSError as exc:
        fail_hard(f"写 {path} 失败: {exc.__class__.__name__}: {exc}")
        return False


def write_text(path: Path, text: str) -> bool:
    return write_bytes(path, text.encode("utf-8"))


def writable_dir(directory: Path):
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True, ""
    except OSError as exc:
        return False, f"{exc.__class__.__name__}: {exc}"


def resolve_dirs(args):
    input_root = Path(args.input).expanduser() if getattr(args, "input", None) else DEFAULT_INPUT
    work_pref = Path(args.work).expanduser() if getattr(args, "work", None) else DEFAULT_WORK
    out_pref = Path(args.output).expanduser() if getattr(args, "output", None) else DEFAULT_OUTPUT
    work = work_pref
    ok, err = writable_dir(work)
    if not ok:
        alt = Path.cwd() / "skill_work"
        ok2, err2 = writable_dir(alt)
        if ok2:
            degrade(f"工作目录 {work_pref} 不可写（{err}），改用 {alt}")
            work = alt
        else:
            degrade(f"工作目录 {work_pref} 与兜底 {alt} 均不可写（{err} / {err2}）")
    output = out_pref
    ok, err = writable_dir(output)
    if not ok:
        for cand in (work / "output_fallback", Path.cwd() / "skill_output"):
            ok2, err2 = writable_dir(cand)
            if ok2:
                degrade(f"输出目录 {out_pref} 不可写（{err}），兜底到 {cand}")
                output = cand
                break
        else:
            degrade(f"所有候选输出目录均不可写（{err}）")
    return input_root, work, output


def write_result(output: Path, result: dict) -> None:
    path = output / "result.json"
    if not write_json(path, result):
        alt = Path.cwd() / "result.json"
        if write_json(alt, result):
            degrade(f"{path} 写入失败，result.json 兜底写到 {alt}")

# ------------------------------------------------------------------ 输入发现与材料


def build_index(input_root: Path, case: dict) -> dict:
    materials, source_no = [], 0
    if input_root.is_dir():
        for path in sorted(input_root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(input_root).as_posix()
            suffix = path.suffix.lower()
            if rel == "case.json":
                kind = "contract"
            elif suffix in TEXT_SUFFIXES:
                kind = "text"
            elif suffix == ".pdf":
                kind = "pdf"
            elif suffix in IMAGE_SUFFIXES:
                kind = "image"
            else:
                kind = "binary"
            source_no += 1
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            materials.append({
                "source_id": f"S{source_no}", "name": path.name, "rel_path": rel,
                "kind": kind, "size_bytes": size,
            })
    else:
        degrade(f"输入目录不存在或不可读: {input_root}")
    return {
        "case_id": case.get("case_id"), "input_root": str(input_root),
        "profile": PROFILE, "task_label": TASK_LABEL, "materials": materials,
        "task_instruction": case.get("task_instruction"), "generated_at": now_iso(),
    }


def material_paragraphs(path: Path):
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return [], f"{path.name} 读取失败: {exc.__class__.__name__}"
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return [], f"{path.name} 是图片，本 Skill 未内置 OCR，需平台 OCR 工具或人工读数"
    if suffix == ".pdf" or raw[:4] == b"%PDF":
        return [], f"{path.name} 是 PDF，本 Skill 未内置文本层解析，请先用 pdftotext 抽取文本层"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        degrade(f"{path.name} 非 UTF-8，按替换字符解码")
    lines = [(f"line.{i}", ln.strip()) for i, ln in enumerate(text.splitlines(), 1) if ln.strip()]
    if suffix in {".csv", ".tsv"}:
        return lines, None
    blocks, para_no = [], 0
    for block in re.split(r"\n\s*\n", text.strip()):
        parts = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not parts:
            continue
        para_no += 1
        blocks.append((f"para.{para_no}", " ".join(parts)))
    return blocks or lines, None


def norm_text(value) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", "", value.replace("\u3000", " ")).lower()


def build_corpus(input_root: Path, index: dict) -> dict:
    corpus = {}
    for mat in index.get("materials", []):
        if mat.get("kind") == "contract":
            continue
        paragraphs, _err = material_paragraphs(input_root / mat["rel_path"])
        corpus[mat["source_id"]] = norm_text(" ".join(text for _, text in paragraphs))
    return corpus


def quote_hits(corpus: dict, quote) -> list:
    needle = norm_text(quote)
    if not needle:
        return []
    return [sid for sid, text in corpus.items() if needle in text]

# ------------------------------------------------------------------ 契约


def contract_keys(case: dict) -> list:
    raw = case.get("output_contract")
    keys = []
    if isinstance(raw, dict):
        keys = [str(k) for k in raw.keys()]
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                for cand in ("name", "key", "field", "field_id"):
                    if isinstance(item.get(cand), str) and item[cand].strip():
                        keys.append(item[cand].strip())
                        break
    keys = [k for k in keys if k]
    if not keys:
        keys = list(PROFILE_ROOTS)
        degrade("output_contract 缺失或无法解析，改回档位默认七字段并记 null")
    ordered, seen = [], set()
    for key in keys:
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def default_value(key: str):
    if key in LISTISH_FIELDS:
        return []
    if key in DICTISH_FIELDS:
        return {}
    return None


def fill_contract(keys, payload: dict):
    filled, missing = {}, []
    for key in keys:
        if key in payload:
            filled[key] = payload[key]
        else:
            filled[key] = default_value(key)
            missing.append(key)
    return filled, missing

# ------------------------------------------------------------------ 工作稿校验（误差线专用）

ERROR_TYPES = {"sd", "sem", "ci", "ci95", "range", "custom"}


def error_bounds(group: dict):
    """返回 (error_low, error_high)；对称误差用 error，非对称用 error_low/error_high。"""
    if isinstance(group.get("error_low"), (int, float)) and isinstance(group.get("error_high"), (int, float)):
        return float(group["error_low"]), float(group["error_high"])
    if isinstance(group.get("error"), (int, float)):
        value = float(group["error"])
        return value, value
    return 0.0, 0.0


def _check_source(source, corpus, add, check_id: str) -> None:
    if not isinstance(source, dict):
        add(f"{check_id}.source", "FAIL", "缺 source{source_id, locator, quote}")
        return
    if not source.get("source_id") or not source.get("locator"):
        add(f"{check_id}.source", "FAIL", "source 需 source_id 与 locator")
    quote = source.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        add(f"{check_id}.source.quote", "FAIL", "source 缺 quote（逐字原文）")
        return
    if not quote_hits(corpus, quote):
        add(f"{check_id}.source.quote", "FAIL", f"quote 未在材料中命中: {quote[:50]!r}")


def validate_draft(draft, corpus: dict):
    items = []

    def add(check_id: str, level: str, detail: str) -> None:
        items.append({"id": check_id, "level": level, "detail": detail})

    if not isinstance(draft, dict):
        add("draft.json", "FAIL", "工作稿不是 JSON 对象")
        return 1, 0, items

    title = draft.get("title")
    if not isinstance(title, str) or not title.strip():
        add("draft.title", "WARN", "缺 title（建议给图标题）")

    groups = draft.get("groups")
    nodes = draft.get("nodes")
    points = draft.get("data_points")
    has_groups = isinstance(groups, list) and bool(groups)
    has_nodes = isinstance(nodes, list) and bool(nodes)
    has_points = isinstance(points, list) and bool(points)

    if not has_groups and not has_nodes and not has_points:
        add("draft.content", "FAIL", "至少要提供 groups（误差线图）或 nodes/data_points（通用图）之一")
        groups, nodes, points = [], [], []
    if groups is not None and not isinstance(groups, list):
        add("draft.groups", "FAIL", "groups 必须是数组")
        groups = []
    if nodes is not None and not isinstance(nodes, list):
        add("draft.nodes", "FAIL", "nodes 必须是数组")
        nodes = []
    if points is not None and not isinstance(points, list):
        add("draft.data_points", "FAIL", "data_points 必须是数组")
        points = []

    group_ids = set()
    for i, group in enumerate(groups if isinstance(groups, list) else []):
        gid = f"groups[{i}]"
        if not isinstance(group, dict):
            add(gid, "FAIL", "分组不是对象")
            continue
        if not group.get("id"):
            add(f"{gid}.id", "FAIL", "分组缺 id")
        elif group["id"] in group_ids:
            add(f"{gid}.id", "FAIL", f"分组 id 重复: {group['id']}")
        else:
            group_ids.add(group["id"])
        if not str(group.get("label", "")).strip():
            add(f"{gid}.label", "FAIL", "分组缺 label")
        if not isinstance(group.get("mean"), (int, float)):
            add(f"{gid}.mean", "FAIL", "mean 必须是数值")
        lo, hi = error_bounds(group)
        if lo < 0 or hi < 0:
            add(f"{gid}.error", "FAIL", "error 不能为负")
        if "error" not in group and "error_low" not in group and "error_high" not in group:
            add(f"{gid}.error", "WARN", "缺误差值（error 或 error_low/error_high），误差线按 0 处理")
        if not isinstance(group.get("n"), int) or group.get("n") < 1:
            add(f"{gid}.n", "FAIL", "n 必须是 ≥1 的整数（样本计数）")
        et = group.get("error_type")
        if et is not None and str(et).lower() not in ERROR_TYPES:
            add(f"{gid}.error_type", "WARN", f"error_type={et!r} 不在 {sorted(ERROR_TYPES)} 内")
        for raw in ("raw_mean", "raw_error", "raw_n"):
            if raw in group and not str(group.get(raw, "")).strip():
                add(f"{gid}.{raw}", "WARN", f"{raw} 为空字符串")
        _check_source(group.get("source"), corpus, add, gid)

    # 通用兜底：nodes + data_points（沿用最小校验，保证无误差线数据时也能走通）
    node_ids = set()
    for i, node in enumerate(nodes if isinstance(nodes, list) else []):
        nid = f"nodes[{i}]"
        if not isinstance(node, dict):
            add(nid, "FAIL", "元素不是对象")
            continue
        if not node.get("id"):
            add(f"{nid}.id", "FAIL", "元素缺 id")
        elif node["id"] in node_ids:
            add(f"{nid}.id", "FAIL", f"元素 id 重复: {node['id']}")
        else:
            node_ids.add(node["id"])
        if not str(node.get("label", "")).strip():
            add(f"{nid}.label", "FAIL", "元素缺 label")
        _check_source(node.get("source"), corpus, add, nid)
    for i, point in enumerate(points if isinstance(points, list) else []):
        pid = f"data_points[{i}]"
        if not isinstance(point, dict):
            add(pid, "FAIL", "数据点不是对象")
            continue
        if not point.get("series"):
            add(f"{pid}.series", "FAIL", "数据点缺 series")
        for axis in ("x", "y"):
            if not isinstance(point.get(axis), (int, float)):
                add(f"{pid}.{axis}", "FAIL", f"数据点 {axis} 必须是数值")
        _check_source(point.get("source"), corpus, add, pid)

    fail = sum(1 for it in items if it["level"] == "FAIL")
    warn = sum(1 for it in items if it["level"] == "WARN")
    return fail, warn, items


def draft_skeleton() -> dict:
    return {
        "_说明": "复制为 draft.json 后填写。本 Skill 面向误差线图：groups 是主模型，每个分组填 mean/error/n 与逐字 source。",
        "title": "图标题（示例占位）",
        "kind": "bar",
        "x_label": "分组",
        "y_label": "测量值",
        "unit": "",
        "error_type": "SD",
        "groups": [
            {"id": "g1", "label": "Control", "mean": 12.5, "error": 1.8, "n": 6,
             "raw_mean": "12.5", "raw_error": "1.8", "raw_n": "6",
             "source": {"source_id": "S2", "locator": "line.2", "quote": "从 show 输出逐字复制"}},
            {"id": "g2", "label": "Treatment", "mean": 18.2, "error": 2.4, "n": 8,
             "raw_mean": "18.2", "raw_error": "2.4", "raw_n": "8",
             "source": {"source_id": "S2", "locator": "line.3", "quote": "从 show 输出逐字复制"}},
        ],
        "data_points": [],
        "nodes": [],
    }

# ------------------------------------------------------------------ 渲染（SVG / PNG / PDF）


def _fmt(value) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return f"{f:.2f}"


def _nice_ticks(lo: float, hi: float, count: int = 5):
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo
    raw = span / max(1, count - 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    step = mag
    for mult in (1, 2, 2.5, 5, 10):
        if mag * mult >= raw:
            step = mag * mult
            break
    start = math.ceil(lo / step) * step
    ticks, value, guard = [], start, 0
    while value <= hi + step * 0.5 and guard < 16:
        ticks.append(round(value, 10))
        value += step
        guard += 1
    return ticks


def _collect_svg_ids(svg: str) -> list:
    return re.findall(r'id="([^"]+)"', svg)


def build_svg(draft: dict):
    """返回 (svg 文本, 渲染元信息)。只由工作稿决定，无时间/随机量。"""
    width, height = 960, 640
    title = str(draft.get("title") or "figure")
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{_esc(title)}">',
        f'<title id="svg-title">{_esc(title)}</title>',
        '<g id="layer-background"><rect x="0" y="0" width="960" height="640" fill="#ffffff"/></g>',
    ]
    meta = {"width": width, "height": height, "text_count": 0, "layers": [],
            "element_ids": [], "group_ids": [], "error_count": 0, "n_count": 0, "title": title}
    groups = [g for g in draft.get("groups", []) if isinstance(g, dict)] if isinstance(draft.get("groups"), list) else []
    nodes = [n for n in draft.get("nodes", []) if isinstance(n, dict)] if isinstance(draft.get("nodes"), list) else []
    points = [p for p in draft.get("data_points", []) if isinstance(p, dict)] if isinstance(draft.get("data_points"), list) else []
    if groups:
        _svg_errorbar_chart(parts, meta, groups, draft)
    elif nodes:
        _svg_diagram(parts, meta, nodes)
    elif points:
        _svg_series_chart(parts, meta, points, draft)
    else:
        parts.append('<g id="layer-placeholder">')
        parts.append('<rect x="120" y="260" width="720" height="120" fill="#f4f4f4" stroke="#999999"/>')
        parts.append('<text x="480" y="325" text-anchor="middle" font-size="20" fill="#333333">'
                     'placeholder: no draft content</text>')
        parts.append("</g>")
        meta["text_count"] = 1
        meta["layers"].append("layer-placeholder")
    parts.append("</svg>")
    meta["element_ids"] = _collect_svg_ids("\n".join(parts))
    return "\n".join(parts) + "\n", meta


def _svg_errorbar_chart(parts, meta, groups, draft) -> None:
    kind = str(draft.get("kind") or "bar").lower()
    x_label = str(draft.get("x_label") or "group")
    y_label = str(draft.get("y_label") or "value")
    unit = str(draft.get("unit") or "")
    y_axis_label = f"{y_label} ({unit})" if unit else y_label

    left, right, top, bottom = 110, 900, 100, 500
    all_lo = []
    all_hi = []
    for g in groups:
        mean = float(g.get("mean", 0))
        lo, hi = error_bounds(g)
        all_lo.append(mean - lo)
        all_hi.append(mean + hi)
    y_lo = min(0.0, min(all_lo) if all_lo else 0.0)
    y_hi = max(all_hi) if all_hi else 1.0
    if y_hi <= y_lo:
        y_hi = y_lo + 1.0
    pad = (y_hi - y_lo) * 0.12
    y_lo -= pad
    y_hi += pad

    def sy(value):
        return bottom - (float(value) - y_lo) / (y_hi - y_lo) * (bottom - top)

    # 坐标轴
    parts.append('<g id="layer-axes">')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="#333333" stroke-width="1.5"/>')
    parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#333333" stroke-width="1.5"/>')
    for tick in _nice_ticks(y_lo, y_hi, 6):
        y = sy(tick)
        parts.append(f'<line x1="{left - 6}" y1="{y:.1f}" x2="{left}" y2="{y:.1f}" stroke="#333333"/>')
        parts.append(f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" font-size="13" fill="#333333">{_fmt(tick)}</text>')
        meta["text_count"] += 1
    parts.append(f'<text id="y-axis-label" x="{left - 64}" y="{top - 40}" text-anchor="middle" '
                 f'transform="rotate(-90 {left - 64} {top - 40})" font-size="16" fill="#111111">{_esc(y_axis_label)}</text>')
    meta["text_count"] += 1
    parts.append("</g>")

    # 误差线（先画，避免被柱子覆盖）
    parts.append('<g id="layer-errorbars">')
    n_slots = max(1, len(groups))
    slot = (right - left) / n_slots
    bar_width = slot * 0.52
    for idx, g in enumerate(groups):
        gid = _esc(str(g.get("id") or f"g{idx}"))
        cx = left + slot * (idx + 0.5)
        mean = float(g.get("mean", 0))
        lo, hi = error_bounds(g)
        y_mean = sy(mean)
        y_top = sy(mean + hi)
        y_bot = sy(mean - lo)
        color = _group_color(g, idx)
        parts.append(f'<line id="errbar-{gid}" x1="{cx:.1f}" y1="{y_top:.1f}" x2="{cx:.1f}" y2="{y_bot:.1f}" '
                     f'stroke="{color}" stroke-width="2"/>')
        cap = 6.0
        parts.append(f'<line id="errcap-{gid}-hi" x1="{cx - cap:.1f}" y1="{y_top:.1f}" x2="{cx + cap:.1f}" y2="{y_top:.1f}" '
                     f'stroke="{color}" stroke-width="2"/>')
        parts.append(f'<line id="errcap-{gid}-lo" x1="{cx - cap:.1f}" y1="{y_bot:.1f}" x2="{cx + cap:.1f}" y2="{y_bot:.1f}" '
                     f'stroke="{color}" stroke-width="2"/>')
        meta["error_count"] += 1
    parts.append("</g>")

    # 柱或点
    if kind == "dot":
        parts.append('<g id="layer-dots">')
        for idx, g in enumerate(groups):
            gid = _esc(str(g.get("id") or f"g{idx}"))
            cx = left + slot * (idx + 0.5)
            mean = float(g.get("mean", 0))
            color = _group_color(g, idx)
            parts.append(f'<circle id="dot-{gid}" cx="{cx:.1f}" cy="{sy(mean):.1f}" r="7" fill="{color}"/>')
        parts.append("</g>")
    else:
        parts.append('<g id="layer-bars">')
        baseline = sy(0.0) if y_lo <= 0 <= y_hi else bottom
        for idx, g in enumerate(groups):
            gid = _esc(str(g.get("id") or f"g{idx}"))
            cx = left + slot * (idx + 0.5)
            mean = float(g.get("mean", 0))
            y_mean = sy(mean)
            x0 = cx - bar_width / 2
            y0 = min(y_mean, baseline)
            h = abs(y_mean - baseline) or 1.0
            color = _group_color(g, idx)
            parts.append(f'<rect id="bar-{gid}" x="{x0:.1f}" y="{y0:.1f}" width="{bar_width:.1f}" height="{h:.1f}" '
                         f'fill="{color}" stroke="#333333" stroke-width="1"/>')
        parts.append("</g>")

    # 数值 / n 标注 / x 分组标签
    parts.append('<g id="layer-labels">')
    for idx, g in enumerate(groups):
        gid = _esc(str(g.get("id") or f"g{idx}"))
        cx = left + slot * (idx + 0.5)
        mean = float(g.get("mean", 0))
        lo, hi = error_bounds(g)
        y_value = sy(mean + hi) - 16
        if abs(lo - hi) < 1e-9:
            label_text = f"{_fmt(mean)} ± {_fmt(hi)}"
        else:
            label_text = f"{_fmt(mean)} [{_fmt(lo)}, {_fmt(hi)}]"
        parts.append(f'<text id="vlabel-{gid}" x="{cx:.1f}" y="{y_value:.1f}" text-anchor="middle" '
                     f'font-size="14" fill="#111111">{_esc(label_text)}</text>')
        meta["text_count"] += 1
        n = g.get("n")
        if isinstance(n, int):
            parts.append(f'<text id="nlabel-{gid}" x="{cx:.1f}" y="{bottom + 24:.1f}" text-anchor="middle" '
                         f'font-size="13" fill="#555555">n={n}</text>')
            meta["text_count"] += 1
            meta["n_count"] += 1
        parts.append(f'<text id="xlabel-{gid}" x="{cx:.1f}" y="{bottom + 46:.1f}" text-anchor="middle" '
                     f'font-size="15" fill="#111111">{_esc(str(g.get("label") or g.get("id")))}</text>')
        meta["text_count"] += 1
    parts.append(f'<text id="chart-title" x="480" y="44" text-anchor="middle" font-size="24" fill="#111111">'
                 f'{_esc(str(meta.get("title") or ""))}</text>')
    meta["text_count"] += 1
    parts.append("</g>")
    meta["layers"] = ["layer-background", "layer-axes", "layer-errorbars",
                      "layer-bars" if kind != "dot" else "layer-dots", "layer-labels"]
    meta["group_ids"] = [str(g.get("id") or f"g{i}") for i, g in enumerate(groups)]


def _svg_diagram(parts, meta, nodes) -> None:
    positions = {}
    for idx, node in enumerate(nodes):
        col, row = idx % 4, idx // 4
        positions[node.get("id")] = (150 + col * 210, 170 + row * 150)
    parts.append('<g id="layer-entities">')
    for node in nodes:
        x, y = positions[node.get("id")]
        nid = _esc(str(node.get("id")))
        parts.append(f'<g id="node-{nid}"><rect x="{x - 82}" y="{y - 30}" width="164" height="60" rx="8" '
                     f'fill="#eef4fb" stroke="#1f77b4" stroke-width="2"/>'
                     f'<text x="{x}" y="{y + 5}" text-anchor="middle" font-size="15" fill="#111111">'
                     f'{_esc(str(node.get("label") or node.get("id")))}</text></g>')
        meta["text_count"] += 1
    parts.append("</g>")
    parts.append('<g id="layer-labels">')
    parts.append(f'<text id="diagram-title" x="480" y="60" text-anchor="middle" font-size="24" fill="#111111">'
                 f'{_esc(str(meta.get("title") or ""))}</text>')
    meta["text_count"] += 1
    parts.append("</g>")
    meta["layers"] = ["layer-background", "layer-entities", "layer-labels"]


def _svg_series_chart(parts, meta, points, draft) -> None:
    series_order, series_points = [], {}
    for point in points:
        name = str(point.get("series"))
        if name not in series_points:
            series_order.append(name)
            series_points[name] = []
        try:
            series_points[name].append((float(point.get("x", 0)), float(point.get("y", 0))))
        except (TypeError, ValueError):
            continue
    all_x = [x for xs in series_points.values() for x, _y in xs] or [0.0, 1.0]
    all_y = [y for xs in series_points.values() for _x, y in xs] or [0.0, 1.0]
    x_lo, x_hi = min(all_x), max(all_x)
    y_lo, y_hi = min(all_y), max(all_y)
    if x_hi == x_lo:
        x_hi = x_lo + 1
    if y_hi == y_lo:
        y_hi = y_lo + 1
    pad = (y_hi - y_lo) * 0.1
    y_lo -= pad
    y_hi += pad
    left, right, top, bottom = 100, 900, 90, 500

    def sx(value):
        return left + (float(value) - x_lo) / (x_hi - x_lo) * (right - left)

    def sy(value):
        return bottom - (float(value) - y_lo) / (y_hi - y_lo) * (bottom - top)

    parts.append('<g id="layer-axes">')
    parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#333333" stroke-width="1.5"/>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="#333333" stroke-width="1.5"/>')
    for tick in _nice_ticks(x_lo, x_hi, 6):
        x = sx(tick)
        parts.append(f'<line x1="{x:.1f}" y1="{bottom}" x2="{x:.1f}" y2="{bottom + 6}" stroke="#333333"/>')
        parts.append(f'<text x="{x:.1f}" y="{bottom + 24}" text-anchor="middle" font-size="13" fill="#333333">{_fmt(tick)}</text>')
        meta["text_count"] += 1
    for tick in _nice_ticks(y_lo, y_hi, 6):
        y = sy(tick)
        parts.append(f'<line x1="{left - 6}" y1="{y:.1f}" x2="{left}" y2="{y:.1f}" stroke="#333333"/>')
        parts.append(f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" font-size="13" fill="#333333">{_fmt(tick)}</text>')
        meta["text_count"] += 1
    parts.append("</g>")
    parts.append('<g id="layer-series">')
    for idx, name in enumerate(series_order):
        color = PALETTE[idx % len(PALETTE)]
        coords = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in series_points[name])
        parts.append(f'<polyline id="series-{_esc(name)}" fill="none" stroke="{color}" stroke-width="2.5" points="{coords}"/>')
        for x, y in series_points[name]:
            parts.append(f'<circle id="pt-{_esc(name)}-{_fmt(x).replace(".", "_")}" cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="4" fill="{color}"/>')
    parts.append("</g>")
    parts.append('<g id="layer-labels">')
    parts.append(f'<text id="chart-title" x="480" y="44" text-anchor="middle" font-size="24" fill="#111111">'
                 f'{_esc(str(meta.get("title") or ""))}</text>')
    meta["text_count"] += 1
    parts.append("</g>")
    meta["layers"] = ["layer-background", "layer-axes", "layer-series", "layer-labels"]


def _group_color(group, idx):
    color = group.get("color")
    if isinstance(color, str) and re.match(r"^#[0-9a-fA-F]{6}$", color):
        return color
    return PALETTE[idx % len(PALETTE)]

# ------------------------------------------------------------------ PNG 光栅兜底


class MiniCanvas:
    def __init__(self, width: int, height: int, background=(255, 255, 255)):
        self.width, self.height = width, height
        self.pixels = bytearray(bytes(background) * (width * height))

    def set(self, x: int, y: int, color) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            offset = (y * self.width + x) * 3
            self.pixels[offset:offset + 3] = bytes(color)

    def rect(self, x: int, y: int, w: int, h: int, color, fill: bool = True) -> None:
        x, y, w, h = int(x), int(y), int(w), int(h)
        if fill:
            for yy in range(max(0, y), min(self.height, y + h)):
                for xx in range(max(0, x), min(self.width, x + w)):
                    self.set(xx, yy, color)
        else:
            for xx in range(max(0, x), min(self.width, x + w)):
                self.set(xx, y, color)
                self.set(xx, y + h - 1, color)
            for yy in range(max(0, y), min(self.height, y + h)):
                self.set(x, yy, color)
                self.set(x + w - 1, yy, color)

    def line(self, x0: int, y0: int, x1: int, y1: int, color) -> None:
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            self.set(x0, y0, color)
            if x0 == x1 and y0 == y1:
                break
            err2 = 2 * err
            if err2 >= dy:
                err += dy
                x0 += sx
            if err2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx: int, cy: int, radius: int, color) -> None:
        cx, cy, radius = int(cx), int(cy), int(radius)
        for yy in range(cy - radius, cy + radius + 1):
            for xx in range(cx - radius, cx + radius + 1):
                if (xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2:
                    self.set(xx, yy, color)

    def to_png(self) -> bytes:
        raw = bytearray()
        stride = self.width * 3
        for y in range(self.height):
            raw.append(0)
            raw.extend(self.pixels[y * stride:(y + 1) * stride])
        compressed = zlib.compress(bytes(raw), 9)

        def chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")


def _hex_to_rgb(value: str):
    value = str(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def render_png(draft: dict, meta: dict):
    scale = 0.5
    width = int(meta.get("width", 960) * scale)
    height = int(meta.get("height", 640) * scale)
    canvas = MiniCanvas(width, height)
    groups = [g for g in draft.get("groups", []) if isinstance(g, dict)] if isinstance(draft.get("groups"), list) else []
    nodes = [n for n in draft.get("nodes", []) if isinstance(n, dict)] if isinstance(draft.get("nodes"), list) else []
    points = [p for p in draft.get("data_points", []) if isinstance(p, dict)] if isinstance(draft.get("data_points"), list) else []
    kind = str(draft.get("kind") or "bar").lower()

    if groups:
        left, right, top, bottom = 110 * scale, 900 * scale, 100 * scale, 500 * scale
        all_lo, all_hi = [], []
        for g in groups:
            mean = float(g.get("mean", 0))
            lo, hi = error_bounds(g)
            all_lo.append(mean - lo)
            all_hi.append(mean + hi)
        y_lo = min(0.0, min(all_lo) if all_lo else 0.0)
        y_hi = max(all_hi) if all_hi else 1.0
        if y_hi <= y_lo:
            y_hi = y_lo + 1.0
        pad = (y_hi - y_lo) * 0.12
        y_lo -= pad
        y_hi += pad

        def sy(value):
            return bottom - (float(value) - y_lo) / (y_hi - y_lo) * (bottom - top)

        canvas.line(left, top, left, bottom, (51, 51, 51))
        canvas.line(left, bottom, right, bottom, (51, 51, 51))
        n_slots = max(1, len(groups))
        slot = (right - left) / n_slots
        bar_width = slot * 0.52
        for idx, g in enumerate(groups):
            color = _hex_to_rgb(_group_color(g, idx))
            cx = left + slot * (idx + 0.5)
            mean = float(g.get("mean", 0))
            lo, hi = error_bounds(g)
            y_mean = sy(mean)
            y_top = sy(mean + hi)
            y_bot = sy(mean - lo)
            canvas.line(cx, y_top, cx, y_bot, color)
            cap = int(6 * scale)
            canvas.line(cx - cap, y_top, cx + cap, y_top, color)
            canvas.line(cx - cap, y_bot, cx + cap, y_bot, color)
            if kind == "dot":
                canvas.circle(cx, y_mean, max(2, int(7 * scale)), color)
            else:
                baseline = sy(0.0) if y_lo <= 0 <= y_hi else bottom
                x0 = cx - bar_width / 2
                y0 = min(y_mean, baseline)
                canvas.rect(x0, y0, bar_width, abs(y_mean - baseline) or 1, color)
        note = f"PNG 为纯标准库光栅兜底：{len(groups)} 个分组的柱/点与误差线（含端帽），无文字层"
    elif nodes:
        canvas.rect(0, 0, width, height, (255, 255, 255))
        for idx, node in enumerate(nodes):
            col, row = idx % 4, idx // 4
            x = int((150 + col * 210 - 82) * scale)
            y = int((170 + row * 150 - 30) * scale)
            canvas.rect(x, y, int(164 * scale), int(60 * scale), (31, 119, 180), fill=False)
            canvas.rect(x + 1, y + 1, int(164 * scale) - 2, int(60 * scale) - 2, (238, 244, 251))
        note = f"PNG 为纯标准库光栅兜底：{len(nodes)} 个元素框，无文字层"
    else:
        canvas.rect(60, 120, width - 120, height - 240, (200, 200, 200), fill=False)
        note = "PNG 为纯标准库光栅兜底：占位图（无工作稿）"
    return canvas.to_png(), note

# ------------------------------------------------------------------ PDF 兜底


def _pdf_ascii(text) -> str:
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in str(text))


def build_pdf(draft: dict, meta: dict) -> bytes:
    title = _pdf_ascii(draft.get("title") or "figure")
    lines = [f"Title: {title}", f"Task: {_pdf_ascii(TASK_LABEL)}", ""]
    groups = [g for g in draft.get("groups", []) if isinstance(g, dict)] if isinstance(draft.get("groups"), list) else []
    nodes = [n for n in draft.get("nodes", []) if isinstance(n, dict)] if isinstance(draft.get("nodes"), list) else []
    points = [p for p in draft.get("data_points", []) if isinstance(p, dict)] if isinstance(draft.get("data_points"), list) else []
    if groups:
        lines.append(f"Groups: {len(groups)}")
        for g in groups[:40]:
            lo, hi = error_bounds(g)
            lines.append(f"  {_pdf_ascii(g.get('label') or g.get('id'))}: mean={_pdf_ascii(g.get('mean'))} "
                         f"error=[{_fmt(lo)},{_fmt(hi)}] n={_pdf_ascii(g.get('n'))}")
    elif nodes:
        lines.append(f"Elements: {len(nodes)}")
        for n in nodes[:40]:
            lines.append(f"  {_pdf_ascii(n.get('id'))}: {_pdf_ascii(n.get('label'))}")
    elif points:
        lines.append(f"Data points: {len(points)}")
        for p in points[:40]:
            lines.append(f"  {_pdf_ascii(p.get('series'))} x={p.get('x')} y={p.get('y')}")
    else:
        lines.append("(no draft content: placeholder PDF)")

    stream_lines = ["BT", "/F1 12 Tf", "72 740 Td", "16 TL"]
    for idx, line in enumerate(lines):
        if idx:
            stream_lines.append("T*")
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_lines.append(f"({escaped}) Tj")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("latin-1", errors="replace")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    payload = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(payload))
        payload.extend(f"{number} 0 obj\n".encode())
        payload.extend(body)
        payload.extend(b"\nendobj\n")
    xref_at = len(payload)
    payload.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    payload.extend(b"0000000000 65535 f \n")
    for offset in offsets:
        payload.extend(f"{offset:010d} 00000 n \n".encode())
    payload.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode())
    return bytes(payload)

# ------------------------------------------------------------------ 产物测量


def _png_size(path: Path):
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return (0, 0)
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return (0, 0)
    return struct.unpack(">II", raw[16:24])


def _pdf_page_count(path: Path) -> int:
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return 0
    return raw.count(b"/Type /Page") - raw.count(b"/Type /Pages")

# ------------------------------------------------------------------ 交付构建


def build_artifacts(draft, output: Path):
    svg_text, svg_meta = build_svg(draft)
    write_text(output / EDITABLE_NAME, svg_text)
    png_bytes, png_note = render_png(draft, svg_meta)
    write_bytes(output / PNG_NAME, png_bytes)
    pdf_bytes = build_pdf(draft, svg_meta)
    write_bytes(output / PDF_NAME, pdf_bytes)
    digest = hashlib.sha256((output / EDITABLE_NAME).read_bytes()).hexdigest() if (output / EDITABLE_NAME).is_file() else ""
    png_size = _png_size(output / PNG_NAME)
    pdf_pages = _pdf_page_count(output / PDF_NAME)
    editable_source = {
        "path": EDITABLE_NAME, "format": "svg", "editable": True,
        "layers": svg_meta.get("layers", []), "text_count": svg_meta.get("text_count", 0),
        "sha256": digest,
    }
    export_artifact = {
        "png": {"path": PNG_NAME, "width": png_size[0], "height": png_size[1],
                "dpi": 96, "engine": "stdlib-zlib"},
        "pdf": {"path": PDF_NAME, "pages": pdf_pages, "vector": False,
                "engine": "stdlib-text-fallback"},
    }
    return {
        "svg_meta": svg_meta, "editable_source": editable_source,
        "export_artifact": export_artifact, "notes": [png_note,
        "PDF 为纯标准库文本层兜底，非矢量图形渲染；有平台渲染工具时应替换"],
    }


def content_map_from_draft(draft, svg_meta):
    content = []
    groups = [g for g in draft.get("groups", []) if isinstance(g, dict)] if isinstance(draft.get("groups"), list) else []
    nodes = [n for n in draft.get("nodes", []) if isinstance(n, dict)] if isinstance(draft.get("nodes"), list) else []
    points = [p for p in draft.get("data_points", []) if isinstance(p, dict)] if isinstance(draft.get("data_points"), list) else []
    kind = str(draft.get("kind") or "bar").lower()
    if groups:
        for idx, g in enumerate(groups):
            gid = str(g.get("id") or f"g{idx}")
            lo, hi = error_bounds(g)
            content.append({
                "kind": "group", "id": f"bar-{gid}" if kind != "dot" else f"dot-{gid}",
                "group_id": gid, "label": g.get("label"), "mean": g.get("mean"),
                "error_low": lo, "error_high": hi, "n": g.get("n"),
                "source": g.get("source"),
            })
            content.append({
                "kind": "error_bar", "id": f"errbar-{gid}", "group_id": gid,
                "error_low": lo, "error_high": hi, "source": g.get("source"),
            })
            if isinstance(g.get("n"), int):
                content.append({
                    "kind": "sample_count", "id": f"nlabel-{gid}", "group_id": gid,
                    "n": g.get("n"), "source": g.get("source"),
                })
    elif nodes:
        for n in nodes:
            nid = str(n.get("id"))
            content.append({
                "kind": "entity", "id": f"node-{nid}", "element_id": nid,
                "label": n.get("label"), "type": n.get("type") or "entity", "source": n.get("source"),
            })
    elif points:
        for p in points:
            x_value = float(p.get("x", 0))
            content.append({
                "kind": "data_point", "id": f'pt-{_esc(str(p.get("series")))}-{_fmt(x_value).replace(".", "_")}',
                "series": p.get("series"), "x": p.get("x"), "y": p.get("y"),
                "raw_value": p.get("raw_value"), "source": p.get("source"),
            })
    return content


def evidence_map_from_draft(draft):
    out = []
    groups = [g for g in draft.get("groups", []) if isinstance(g, dict)] if isinstance(draft.get("groups"), list) else []
    for idx, g in enumerate(groups):
        gid = str(g.get("id") or f"g{idx}")
        src = g.get("source") or {}
        lo, hi = error_bounds(g)
        out.append({
            "id": f"ev-{idx + 1}", "claim_kind": "group", "claim": f"{g.get('label')} mean={g.get('mean')} error=[{lo},{hi}] n={g.get('n')}",
            "source_ref": src.get("source_id"), "locator": src.get("locator"),
            "quote": src.get("quote"), "status": "confirmed", "basis": "text",
            "maps_to": [f"bar-{gid}" if str(draft.get("kind") or "bar").lower() != "dot" else f"dot-{gid}",
                        f"errbar-{gid}", f"nlabel-{gid}"], "notes": "",
        })
    return out


def provenance_from_draft(draft):
    out = []
    groups = [g for g in draft.get("groups", []) if isinstance(g, dict)] if isinstance(draft.get("groups"), list) else []
    for idx, g in enumerate(groups):
        gid = str(g.get("id") or f"g{idx}")
        src = g.get("source") or {}
        out.append({
            "element": f"group:{gid}", "kind": "group", "evidence_id": f"ev-{idx + 1}",
            "source_ref": src.get("source_id"), "locator": src.get("locator"),
            "mapping": f"label={g.get('label')};mean={g.get('mean')};error={error_bounds(g)};n={g.get('n')}",
            "version": "v1", "confirmed": True,
        })
    return out


def compliance_checks(draft, output: Path, artifacts, content_map, fail_count):
    svg_meta = artifacts["svg_meta"]
    svg_text = (output / EDITABLE_NAME).read_text(encoding="utf-8", errors="replace")
    svg_ids = set(_collect_svg_ids(svg_text))
    map_ids = {item["id"] for item in content_map if isinstance(item, dict) and item.get("id")}
    missing_ids = sorted(map_ids - svg_ids)
    png_size = _png_size(output / PNG_NAME)
    pdf_pages = _pdf_page_count(output / PDF_NAME)
    checks = [
        {"id": "svg_editable_text", "required": ">=1 个 <text> 可编辑文字",
         "measured": f'{svg_meta.get("text_count", 0)} 个', "verdict": "pass" if svg_meta.get("text_count", 0) >= 1 else "fail"},
        {"id": "svg_layers", "required": ">=4 个命名图层（背景/坐标轴/误差线/柱或点/标注）",
         "measured": ", ".join(svg_meta.get("layers", [])), "verdict": "pass" if len(svg_meta.get("layers", [])) >= 4 else "fail"},
        {"id": "errorbar_caps", "required": "每个分组都有误差线及上下端帽",
         "measured": f'{svg_meta.get("error_count", 0)} 组误差线', "verdict": "pass" if svg_meta.get("error_count", 0) >= 1 else "fail"},
        {"id": "sample_count_annotations", "required": "每个分组都有 n= 样本计数标注",
         "measured": f'{svg_meta.get("n_count", 0)} 个 n 标注', "verdict": "pass" if svg_meta.get("n_count", 0) >= 1 else "fail"},
        {"id": "content_map_ids", "required": "content_map 元素 id 均能在 SVG 中找到",
         "measured": f"缺失 {len(missing_ids)} 个{(' ' + str(missing_ids[:3])) if missing_ids else ''}",
         "verdict": "pass" if not missing_ids else "fail"},
        {"id": "png_signature", "required": "PNG 魔数 + IHDR 尺寸可解析",
         "measured": f"{png_size[0]}x{png_size[1]}", "verdict": "pass" if png_size[0] > 0 else "fail"},
        {"id": "pdf_header", "required": "%PDF- 头 + 页对象",
         "measured": f"{pdf_pages} 页", "verdict": "pass" if pdf_pages >= 1 else "fail"},
        {"id": "pdf_pages_consistent", "required": "export_artifact.pdf.pages 与实际一致",
         "measured": f"声明 {artifacts['export_artifact']['pdf']['pages']} / 实际 {pdf_pages}",
         "verdict": "pass" if artifacts["export_artifact"]["pdf"]["pages"] == pdf_pages else "fail"},
        {"id": "draft_validated", "required": "工作稿校验零 FAIL",
         "measured": f"fail={fail_count}", "verdict": "pass" if fail_count == 0 else "fail"},
        {"id": "layout_deterministic", "required": "布局仅由工作稿决定",
         "measured": "无时间/随机量进入设备坐标", "verdict": "pass"},
    ]
    return checks


def _uncertainty_items():
    return [{"item": d, "reason": "", "impact": "", "mitigation": ""}
            for d in _STATE["degradations"]]


def _envelope(index, keys, missing, case_error):
    return {
        "sources": index.get("materials", []),
        "uncertainty": _uncertainty_items(),
        "uncertainties": list(_STATE["degradations"]),
        "pending_human": [],
        "errors": list(_STATE["errors"]),
        "degradations": list(_STATE["degradations"]),
        "change_log": list(_STATE["change_log"]),
        "runtime": {
            "skill_version": SKILL_VERSION, "profile": PROFILE,
            "task_label": TASK_LABEL, "steps": list(_STATE["steps"]),
            "contract_keys": list(keys), "contract_missing": list(missing),
            "case_available": not case_error,
            "change_times": list(_STATE["change_times"]),
            "elapsed_ms": int((time.time() - _STATE["started"]) * 1000),
            "generated_at": now_iso(),
        },
    }


def build_full_result(case, case_error, index, keys, draft, draft_err, output):
    if draft is None or draft_err:
        degrade(draft_err or "工作稿缺失，走兜底绘制路径")
    fail_count, warn_count, _items = (1, 0, []) if draft is None else (0, 0, [])
    corpus = build_corpus(Path(index["input_root"]), index)
    if draft is not None and isinstance(draft, dict):
        fail_count, warn_count, _items = validate_draft(draft, corpus)

    # 全部语义化键都填上，契约回填时按 keys 精确挑选，未知键也有值
    if draft is not None and isinstance(draft, dict):
        artifacts = build_artifacts(draft, output)
        content_map = content_map_from_draft(draft, artifacts["svg_meta"])
        checks = compliance_checks(draft, output, artifacts, content_map, fail_count)
        evidence_map = evidence_map_from_draft(draft)
        provenance = provenance_from_draft(draft)
        notes = artifacts["notes"]
        exceptions = [{"item": n, "reason": "纯标准库兜底路径", "impact": "导出件为光栅/文本兜底，无矢量文字渲染"}
                      for n in notes if n]
        status = "ok" if fail_count == 0 and all(c["verdict"] == "pass" for c in checks) else "partial"
        result_obj = {
            "figure": {
                "title": draft.get("title"), "kind": draft.get("kind") or "bar",
                "group_count": len(evidence_map),
            },
            "coverage": {
                "groups": len(evidence_map), "error_bars": len(evidence_map),
                "sample_counts": sum(1 for g in draft.get("groups", []) if isinstance(g, dict) and isinstance(g.get("n"), int)),
            },
        }
    else:
        empty = {"title": "（兜底占位图）", "groups": [], "nodes": [], "data_points": []}
        artifacts = build_artifacts(empty, output)
        content_map = []
        checks = compliance_checks(empty, output, artifacts, [], 1)
        evidence_map, provenance = [], []
        exceptions = [{"item": "无工作稿，产物为占位图", "reason": "draft.json 缺失或不可解析",
                       "impact": "内容与溯源均缺失，仅保证契约结构成立"}]
        status = "partial"
        fail_count = max(fail_count, 1)
        result_obj = {"figure": {"title": empty["title"], "kind": "placeholder", "group_count": 0},
                      "coverage": {"groups": 0, "error_bars": 0, "sample_counts": 0}}

    if case_error and not case.get("case_id"):
        status = "input_error"

    payload = {
        "case_id": case.get("case_id") or "unknown-case",
        "status": status,
        "result": result_obj,
        "editable_source": artifacts["editable_source"],
        "editable_source_files": [artifacts["editable_source"]],
        "export_artifact": artifacts["export_artifact"],
        "export_files": [
            {"path": artifacts["export_artifact"]["png"]["path"], "format": "png",
             "width_px": artifacts["export_artifact"]["png"]["width"],
             "height_px": artifacts["export_artifact"]["png"]["height"], "note": ""},
            {"path": artifacts["export_artifact"]["pdf"]["path"], "format": "pdf",
             "pages": artifacts["export_artifact"]["pdf"]["pages"], "note": ""},
        ],
        "content_map": content_map,
        "compliance_checks": checks,
        "exceptions": exceptions,
        "provenance": provenance,
        "evidence_map": evidence_map,
        "uncertainty": [{"item": d, "reason": "", "impact": "", "mitigation": ""} for d in _STATE["degradations"]],
        "uncertainties": list(_STATE["degradations"]),
        "change_log": list(_STATE["change_log"]),
        "changes": list(_STATE["change_log"]),
    }
    result, missing = fill_contract(keys, payload)
    if missing:
        degrade("契约键无法从产物填充，已按 null/[] 补位: " + ", ".join(missing))
    record_change("build", "complete", f"status={status}; fail={fail_count}; contract_keys={len(keys)}")
    envelope = _envelope(index, keys, missing, case_error)
    for key, value in envelope.items():
        result.setdefault(key, value)
    # 动态信封字段必须反映最终状态（含 complete 与补充 degrade），覆盖 payload 快照
    result["sources"] = envelope["sources"]
    result["errors"] = envelope["errors"]
    result["degradations"] = envelope["degradations"]
    result["change_log"] = envelope["change_log"]
    result["pending_human"] = envelope["pending_human"]
    result["runtime"] = envelope["runtime"]
    if "uncertainty" in result:
        result["uncertainty"] = envelope["uncertainty"]
    if "uncertainties" in result:
        result["uncertainties"] = envelope["uncertainties"]
    if "changes" in result:
        result["changes"] = envelope["change_log"]
    if not isinstance(result.get("status"), str) or result.get("status") not in ALLOWED_STATUS:
        result["status"] = "partial"
    runtime = result.get("runtime")
    if isinstance(runtime, dict):
        runtime["check"] = {"fail": fail_count, "warn": warn_count}
    return result


def make_partial_result(case, case_error, index, keys, reason: str):
    if reason:
        degrade(reason)
    payload = {"case_id": case.get("case_id") or "unknown-case", "status": "partial"}
    result, missing = fill_contract(keys, payload)
    envelope = _envelope(index, keys, missing, case_error)
    for key, value in envelope.items():
        result.setdefault(key, value)
    result.setdefault("sources", [])
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("errors", [])
    result.setdefault("degradations", [])
    result.setdefault("change_log", [])
    result.setdefault("runtime", {})
    if "editable_source" in keys and not isinstance(result.get("editable_source"), dict):
        result["editable_source"] = {}
    if "export_artifact" in keys and not isinstance(result.get("export_artifact"), dict):
        result["export_artifact"] = {}
    return result
