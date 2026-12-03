#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研绘图·规范导出与文件检查 Skill 的实现层。

设计要点（本版侧重点：中间表示与可复核）
1. 两级中间表示：
   - plan.json          从 case.json + task.md + output_contract 派生的「导出计划」，
                         声明要产出哪些文件、以什么参数导出、契约里要求回填哪些字段。
   - figure_model.json  结构化图模型（画布/图层/图元/图例/证据映射），渲染、导出、
                         校验三者只消费这一个模型，保证「模型→图稿→导出件→校验」全程可复核。
2. 输出契约回填：case.json 的 output_contract 全部键原样回填，不改名、不删除、不静默。
3. 确定性：布局全部由模型显式给出，无随机数；同一模型重复运行产物字节级一致。
4. 降级诚实：外部渲染器（rsvg-convert/inkscape）缺失时，用标准库内置的 PDF/PNG 兜底
   渲染器从同一模型出图，并在 export_files 中如实标注 font_check/tool/limitations。

仅依赖 Python 标准库。
"""
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone

# --------------------------------------------------------------------------
# 常量与通用工具
# --------------------------------------------------------------------------
MAX_READ_BYTES = 2 * 1024 * 1024      # 单文件读取上限 2MB，超限跳过并记录
MAX_PDF_PAGES = 60                     # PDF 文本抽取页数上限
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

MATERIAL_EXTS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".svg",
    ".csv", ".tsv", ".json", ".md", ".txt", ".docx", ".xlsx",
}
META_NAMES = {"case.json", "task.md", "challenge.json", "result.json", "resources.yaml"}

# 期刊安全默认配色（可为模型覆盖）
PALETTE = {
    "bg": "#ffffff",
    "node_fill": "#eef3fb",
    "node_stroke": "#2b5b9e",
    "text": "#14181f",
    "edge": "#444444",
    "accent": "#b3452c",
    "legend_border": "#c9d3e0",
}


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def load_json(path):
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, "无法读取 %s: %s" % (path, e)
    if len(raw) > MAX_READ_BYTES:
        return None, "%s 超过大小上限 %d 字节，已跳过" % (path, MAX_READ_BYTES)
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return json.loads(raw.decode(enc)), None
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None, "%s 无法解析为 JSON（编码或语法错误）" % path


def read_text_file(path, max_bytes=MAX_READ_BYTES):
    """容错读取文本文件，返回 (text, note)。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return "", "无法读取 %s: %s" % (path, e)
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
        note = "文件过大，仅读取前 %d 字节" % max_bytes
    else:
        note = ""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc), note
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), note + "（编码回退 latin-1）"


def find_tool(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def run_cmd(cmd, timeout=120):
    """运行外部命令，返回 (exit_code, stdout, stderr)。任何异常都不抛出。"""
    try:
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout
        )
        return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return -1, "", str(e)


def sha1_text(text):
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12]


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------
def discover_inputs(input_dir):
    """返回 (case_path, task_path, materials, warnings)。不假设固定文件名。"""
    warnings = []
    case_path = task_path = None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                case_path = p
            elif low == "task.md":
                task_path = p
            elif low in META_NAMES:
                continue
            else:
                ext = os.path.splitext(low)[1]
                if ext in MATERIAL_EXTS:
                    materials.append(p)
    if case_path is None:
        warnings.append("未找到 /input/case.json")
    if task_path is None:
        warnings.append("未找到 /input/task.md")
    return case_path, task_path, materials, warnings


# --------------------------------------------------------------------------
# 计划（中间表示 1）
# --------------------------------------------------------------------------
def _pick(case, *keys):
    for k in keys:
        if isinstance(case, dict) and k in case and case[k] not in (None, ""):
            return case[k]
    return None


def _find_contract(case):
    """从 case.json 中定位 output_contract，兼容多种键名。"""
    if not isinstance(case, dict):
        return {}
    for k in ("output_contract", "result_contract", "output", "contract", "outputs"):
        v = case.get(k)
        if isinstance(v, dict):
            return v
        if isinstance(v, list):
            return {item: None for item in v if isinstance(item, str)}
    return {}


def _detect_figure_kind(text):
    t = (text or "").lower()
    if re.search(r"机制|mechanism|通路|pathway|信号|signaling", t):
        return "mechanism"
    if re.search(r"流程|flow|步骤|step|时序", t):
        return "flowchart"
    if re.search(r"数据|曲线|柱状|散点|折线|chart|plot|table|统计", t):
        return "datachart"
    if re.search(r"结构|structure|层级|hierarch", t):
        return "structure"
    if re.search(r"概念|concept|示意", t):
        return "concept"
    return "unknown"


def build_plan(case_path, task_path, materials, warnings):
    """case.json + task.md → plan.json（导出计划）。"""
    case, err = load_json(case_path) if case_path else ({}, "case.json 缺失")
    if err:
        warnings.append(err)
    case = case if isinstance(case, dict) else {}
    task_text, note = read_text_file(task_path) if task_path else ("", "task.md 缺失")
    if note:
        warnings.append(note)

    contract = _find_contract(case)
    case_id = _pick(case, "case_id", "caseId", "id", "challenge_id", "task_id") or "unknown"
    title = _pick(case, "title", "task_title") or _first_heading(task_text) or "科研示意图"

    # 导出规格：优先取 output_contract，其次取 case 显式字段，最后默认。
    export_spec = contract.get("export_spec") or contract.get("export") or {}
    if not isinstance(export_spec, dict):
        export_spec = {}
    export_spec.setdefault("formats", ["svg", "png", "pdf"])
    png_cfg = export_spec.setdefault("png", {})
    if not isinstance(png_cfg, dict):
        png_cfg = export_spec["png"] = {}
    png_cfg.setdefault("dpi", 300)

    required_files = list(contract.get("required_outputs") or contract.get("required_files") or [])
    if not required_files:
        required_files = ["figure.svg", "figure.png", "figure.pdf"]

    plan = {
        "schema_version": "1.0",
        "case_id": case_id,
        "title": title,
        "figure_kind": _detect_figure_kind(task_text + " " + str(case)),
        "output_contract": contract,
        "required_files": required_files,
        "export_spec": export_spec,
        "materials": [{"path": m, "rel": os.path.relpath(m, os.path.dirname(case_path) if case_path else ".")} for m in materials],
        "warnings": warnings,
        "budget": {"total_seconds": 900, "max_requests": 64, "scaffold_by_seconds": 180},
        "decisions": [
            "输出契约键原样回填，缺失键以 null/[] 占位并在 uncertainty 说明",
            "渲染/导出/校验只消费 figure_model.json，保证模型与产物可对账",
        ],
        "unknowns": [],
    }
    return plan


def _first_heading(text):
    for line in (text or "").splitlines():
        s = line.strip().lstrip("#").strip()
        if s:
            return s[:120]
    return None


# --------------------------------------------------------------------------
# 图模型（中间表示 2）
# --------------------------------------------------------------------------
def bootstrap_model(plan, started_at):
    """生成可被 Agent 编辑的骨架模型；不含任何臆造科学内容。"""
    canvas = {"width": 1600, "height": 1000, "bg": PALETTE["bg"], "dpi": 300}
    png_cfg = (plan.get("export_spec") or {}).get("png") or {}
    if png_cfg.get("width_px"):
        canvas["width"] = int(png_cfg["width_px"])
    if png_cfg.get("height_px"):
        canvas["height"] = int(png_cfg["height_px"])

    model = {
        "schema_version": "1.0",
        "model_id": sha1_text(plan.get("case_id", "unknown") + started_at),
        "case_id": plan.get("case_id", "unknown"),
        "figure_kind": plan.get("figure_kind", "unknown"),
        "canvas": canvas,
        "title": {"text": plan.get("title", "示意图"), "evidence_id": None},
        "layers": [
            {"id": "background", "name": "背景", "z": 0, "visible": True},
            {"id": "edges", "name": "关系", "z": 1, "visible": True},
            {"id": "nodes", "name": "实体", "z": 2, "visible": True},
            {"id": "annotations", "name": "标注", "z": 3, "visible": True},
            {"id": "legend", "name": "图例", "z": 4, "visible": True},
        ],
        "elements": [
            {
                "id": "note_skeleton",
                "kind": "text",
                "layer": "annotations",
                "x": 60, "y": 80,
                "label": "骨架模型：科学内容待阶段1从材料抽取后回填",
                "style": {"font_size": 20, "fill": "#8a919b"},
                "evidence_id": None,
            }
        ],
        "legend": {"x": 60, "y": 900, "items": []},
        "evidence_map": [],
        "revision": 1,
        "notes": ["本骨架不包含任何科学结论，仅为可渲染的最小合法模型"],
    }
    return model


def extract_pdf_text(pdf_path, work_dir):
    """用 pdftotext 抽取 PDF 文本，返回 ({page:int: text}, note)。"""
    index = {}
    tool = find_tool("pdftotext")
    if not tool:
        return {}, "未找到 pdftotext，PDF 无文本层时需 OCR（标注需人工复核）"
    for page in range(1, MAX_PDF_PAGES + 1):
        out = os.path.join(work_dir, "_page_%d.txt" % page)
        code, _so, se = run_cmd([tool, "-f", str(page), "-l", str(page), "-layout", pdf_path, out])
        if code != 0 or not os.path.exists(out):
            break
        txt, _ = read_text_file(out)
        if txt.strip():
            index[page] = txt
        os.remove(out)
    if not index:
        return {}, "pdftotext 未得到文本层，疑似扫描件，需 OCR"
    return index, ""


def discover_material_text(materials, work_dir):
    """读取可解析材料的文本/摘要，供 Agent 抽取实体关系与证据。"""
    report = {"materials": [], "pdf_index": {}, "ocr_needed": [], "warnings": []}
    for m in materials:
        item = {"path": m, "bytes": os.path.getsize(m) if os.path.exists(m) else 0}
        low = m.lower()
        if low.endswith(".pdf"):
            index, note = extract_pdf_text(m, work_dir)
            item["pdf_pages"] = sorted(index.keys())
            item["note"] = note
            if note and not index:
                item["no_text_layer"] = True
                report["ocr_needed"].append(m)
            for pg, txt in index.items():
                report["pdf_index"][m + "#p%d" % pg] = txt
        elif low.endswith((".csv", ".tsv", ".md", ".txt", ".json")):
            txt, note = read_text_file(m)
            item["text"] = txt[:20000]
            item["note"] = note
        else:
            item["note"] = "二进制/图像材料，需视觉读取或 OCR"
        report["materials"].append(item)
    return report


# --------------------------------------------------------------------------
# SVG 渲染（同一模型的权威可编辑源文件）
# --------------------------------------------------------------------------
def _esc(s):
    return (
        str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;").replace("'", "&apos;")
    )


def _style_str(st):
    st = st or {}
    parts = []
    for k, v in st.items():
        if v is None:
            continue
        parts.append("%s:%s" % (k, v))
    return ";".join(parts)


def _node_center(model, node_id):
    for el in model.get("elements", []):
        if el.get("id") == node_id and el.get("kind") == "node":
            x = float(el.get("x", 0)); y = float(el.get("y", 0))
            w = float(el.get("w", 120)); h = float(el.get("h", 48))
            return x + w / 2, y + h / 2
    return None


def _svg_element(model, el):
    kind = el.get("kind")
    eid = el.get("id", "")
    ev = el.get("evidence_id")
    src = el.get("source_ref") or ""
    attrs = ""
    if eid:
        attrs += ' id="%s"' % _esc(eid)
    if ev:
        attrs += ' data-evidence-id="%s"' % _esc(ev)
    if src:
        attrs += ' data-source-ref="%s"' % _esc(src)
    attrs += ' data-kind="%s"' % _esc(kind)

    if kind == "node":
        x = float(el.get("x", 0)); y = float(el.get("y", 0))
        w = float(el.get("w", 160)); h = float(el.get("h", 60))
        st = el.get("style") or {}
        fill = st.get("fill", PALETTE["node_fill"])
        stroke = st.get("stroke", PALETTE["node_stroke"])
        rx = st.get("rx", 10)
        label = el.get("label", "")
        fs = int(st.get("font_size", 18))
        out = '<rect%s x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f" fill="%s" stroke="%s" stroke-width="1.5"/>' % (
            attrs, x, y, w, h, rx, _esc(fill), _esc(stroke))
        if label:
            out += '<text x="%.1f" y="%.1f" text-anchor="middle" dominant-baseline="middle" font-family="DejaVu Sans, sans-serif" font-size="%d" fill="%s">%s</text>' % (
                x + w / 2, y + h / 2, fs, _esc(st.get("text_fill", PALETTE["text"])), _esc(label))
        return out

    if kind == "edge":
        a = _node_center(model, el.get("from"))
        b = _node_center(model, el.get("to"))
        if not a or not b:
            return "<!-- edge %s 端点缺失，跳过 -->" % _esc(eid)
        st = el.get("style") or {}
        stroke = st.get("stroke", PALETTE["edge"])
        sw = st.get("stroke_width", 2.0)
        dash = ' stroke-dasharray="%s"' % _esc(st["dash"]) if st.get("dash") else ""
        arrow = ' marker-end="url(#arrow)"' if st.get("arrow", True) else ""
        out = '<line%s x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="%.1f"%s%s/>' % (
            attrs, a[0], a[1], b[0], b[1], _esc(stroke), sw, dash, arrow)
        label = el.get("label")
        if label:
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            out += '<rect x="%.1f" y="%.1f" width="%d" height="18" fill="%s" opacity="0.85"/>' % (
                mx - 40, my - 9, 80, PALETTE["bg"])
            out += '<text x="%.1f" y="%.1f" text-anchor="middle" dominant-baseline="middle" font-family="DejaVu Sans, sans-serif" font-size="14" fill="%s">%s</text>' % (
                mx, my, _esc(st.get("text_fill", PALETTE["text"])), _esc(label))
        return out

    if kind == "text":
        st = el.get("style") or {}
        fs = int(st.get("font_size", 16))
        return '<text%s x="%.1f" y="%.1f" font-family="DejaVu Sans, sans-serif" font-size="%d" fill="%s" text-anchor="%s">%s</text>' % (
            attrs, float(el.get("x", 0)), float(el.get("y", 0)), fs,
            _esc(st.get("fill", PALETTE["text"])), _esc(st.get("anchor", "start")), _esc(el.get("label", "")))

    if kind == "rect":
        st = el.get("style") or {}
        return '<rect%s x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="%s" stroke-width="1"/>' % (
            attrs, float(el.get("x", 0)), float(el.get("y", 0)),
            float(el.get("w", 10)), float(el.get("h", 10)),
            _esc(st.get("fill", "none")), _esc(st.get("stroke", PALETTE["edge"])))

    if kind == "line":
        st = el.get("style") or {}
        return '<line%s x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="%.1f"/>' % (
            attrs, float(el.get("x1", 0)), float(el.get("y1", 0)),
            float(el.get("x2", 0)), float(el.get("y2", 0)),
            _esc(st.get("stroke", PALETTE["edge"])), float(st.get("stroke_width", 1.5)))

    if kind == "table":
        return _svg_table(model, el, attrs)

    return "<!-- unknown kind %s -->" % _esc(kind)


def _svg_table(model, el, attrs):
    x = float(el.get("x", 0)); y = float(el.get("y", 0))
    rows = el.get("rows") or []
    out = []
    rh = float(el.get("row_height", 30))
    for i, row in enumerate(rows):
        row = row if isinstance(row, list) else [row]
        cw = float(el.get("col_width", 160))
        for j, cell in enumerate(row):
            cx = x + j * cw; cy = y + i * rh
            out.append('<rect%s x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="none" stroke="%s" stroke-width="1"/>' % (
                attrs if i == 0 and j == 0 else "", cx, cy, cw, rh, PALETTE["legend_border"]))
            out.append('<text x="%.1f" y="%.1f" font-family="DejaVu Sans, sans-serif" font-size="14" fill="%s">%s</text>' % (
                cx + 6, cy + rh / 2 + 5, PALETTE["text"], _esc(cell)))
    return "".join(out)


def render_svg(model, path):
    canvas = model.get("canvas", {})
    w = int(canvas.get("width", 1600)); h = int(canvas.get("height", 1000))
    bg = canvas.get("bg", PALETTE["bg"])
    title = model.get("title") or {}
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="%s" xmlns:xlink="http://www.w3.org/1999/xlink" width="%d" height="%d" viewBox="0 0 %d %d" role="img">' % (SVG_NS, w, h, w, h),
        '<title>%s</title>' % _esc(title.get("text", "")),
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#444444"/></marker></defs>',
        '<rect id="canvas-bg" x="0" y="0" width="%d" height="%d" fill="%s"/>' % (w, h, _esc(bg)),
    ]
    if title.get("text"):
        ev = title.get("evidence_id")
        t_attr = ' data-evidence-id="%s"' % _esc(ev) if ev else ""
        lines.append('<text id="figure-title"%s x="40" y="48" font-family="DejaVu Sans, sans-serif" font-size="24" font-weight="bold" fill="%s">%s</text>' % (
            t_attr, PALETTE["text"], _esc(title["text"])))

    elements = model.get("elements", [])
    by_layer = {}
    for el in elements:
        by_layer.setdefault(el.get("layer", "nodes"), []).append(el)

    for layer in model.get("layers", []):
        lid = layer.get("id", "layer"); lname = layer.get("name", lid)
        if not layer.get("visible", True):
            continue
        lines.append('<g id="%s" data-layer-name="%s" data-z="%s">' % (_esc(lid), _esc(lname), _esc(layer.get("z", 0))))
        for el in by_layer.get(lid, []):
            lines.append(_svg_element(model, el))
        lines.append("</g>")

    # 图例
    legend = model.get("legend") or {}
    items = legend.get("items") or []
    if items:
        lx = float(legend.get("x", 60)); ly = float(legend.get("y", 900))
        lines.append('<g id="legend" data-layer-name="图例"><rect x="%.1f" y="%.1f" width="360" height="%d" fill="#ffffff" stroke="%s" stroke-width="1"/>' % (
            lx, ly, 30 + 26 * len(items), PALETTE["legend_border"]))
        for i, it in enumerate(items):
            iy = ly + 22 + 26 * i
            ev = it.get("evidence_id")
            eva = ' data-evidence-id="%s"' % _esc(ev) if ev else ""
            sym = it.get("symbol") or "rect"
            color = it.get("color", PALETTE["accent"])
            if sym == "line":
                lines.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="2"%s/>' % (lx + 14, iy, lx + 44, iy, _esc(color), eva))
            else:
                lines.append('<rect x="%.1f" y="%.1f" width="30" height="14" fill="%s" stroke="#333" stroke-width="1"%s/>' % (lx + 14, iy - 7, _esc(color), eva))
            lines.append('<text x="%.1f" y="%.1f" font-family="DejaVu Sans, sans-serif" font-size="14" fill="%s">%s</text>' % (lx + 56, iy + 5, PALETTE["text"], _esc(it.get("label", ""))))
        lines.append("</g>")

    lines.append("</svg>")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "elements": 0, "layers": 0}
    layers = [g for g in root.iter("{%s}g" % SVG_NS)]
    kinds = {}
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        kinds[tag] = kinds.get(tag, 0) + 1
    return {"ok": True, "layers": len(layers), "elements": sum(kinds.values()), "tags": kinds}


# --------------------------------------------------------------------------
# 纯标准库 PDF 兜底渲染（与 SVG 消费同一模型）
# --------------------------------------------------------------------------
def _pdf_escape(s):
    return str(s).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_draw_text(stream, text, x, y, size):
    latin = []; boxes = []
    for ch in str(text):
        try:
            ch.encode("latin-1")
            latin.append(ch)
        except UnicodeEncodeError:
            boxes.append((x + len(latin) * size * 0.5, y, size))
            latin.append(" ")
    if "".join(latin).strip():
        stream.append("BT /F1 %.1f Tf %.1f %.1f Td (%s) Tj ET" % (size, x, y, _pdf_escape("".join(latin))))
    for bx, by, bs in boxes:
        stream.append("1 0 0 RG %.1f %.1f %.1f %.1f re S" % (bx, by, bs * 0.5, bs * 0.7))
    return len(boxes)


def render_pdf(model, path):
    canvas = model.get("canvas", {})
    w_px = float(canvas.get("width", 1600)); h_px = float(canvas.get("height", 1000))
    dpi = float(canvas.get("dpi", 300))
    scale = 72.0 / dpi
    W = w_px * scale; H = h_px * scale
    stream = []
    n_cjk = 0
    # 背景
    stream.append("1 1 1 rg 0 0 %.1f %.1f re f" % (W, H))

    for el in model.get("elements", []):
        kind = el.get("kind")
        x = float(el.get("x", 0)) * scale
        y = H - float(el.get("y", 0)) * scale
        if kind == "node":
            w = float(el.get("w", 160)) * scale; h = float(el.get("h", 60)) * scale
            st = el.get("style") or {}
            rgb = _hex_to_rgb(st.get("fill", PALETTE["node_fill"]))
            stream.append("%.3f %.3f %.3f rg %.1f %.1f %.1f %.1f re f" % (rgb[0], rgb[1], rgb[2], x, y - h, w, h))
            stream.append("%.3f %.3f %.3f RG %.1f %.1f %.1f %.1f re S" % (0.16, 0.36, 0.62, x, y - h, w, h))
            if el.get("label"):
                n_cjk += _pdf_draw_text(stream, el["label"], x + w * 0.15, y - h * 0.55, 9)
        elif kind == "edge":
            a = _node_center(model, el.get("from")); b = _node_center(model, el.get("to"))
            if a and b:
                st = el.get("style") or {}
                rgb = _hex_to_rgb(st.get("stroke", PALETTE["edge"]))
                x1, y1 = a[0] * scale, H - a[1] * scale
                x2, y2 = b[0] * scale, H - b[1] * scale
                stream.append("%.3f %.3f %.3f RG %.1f w %.1f %.1f m %.1f %.1f l S" % (rgb[0], rgb[1], rgb[2], float(st.get("stroke_width", 1.5)), x1, y1, x2, y2))
                if el.get("label"):
                    n_cjk += _pdf_draw_text(stream, el["label"], (x1 + x2) / 2, (y1 + y2) / 2, 8)
        elif kind == "text":
            st = el.get("style") or {}
            rgb = _hex_to_rgb(st.get("fill", PALETTE["text"]))
            stream.append("%.3f %.3f %.3f rg" % rgb)
            n_cjk += _pdf_draw_text(stream, el.get("label", ""), x, y, float(st.get("font_size", 16)) * scale)
        elif kind in ("rect", "line"):
            st = el.get("style") or {}
            rgb = _hex_to_rgb(st.get("stroke", st.get("fill", PALETTE["edge"])))
            if kind == "rect":
                stream.append("%.3f %.3f %.3f RG %.1f %.1f %.1f %.1f re S" % (rgb[0], rgb[1], rgb[2], x, y - float(el.get("h", 10)) * scale, float(el.get("w", 10)) * scale, float(el.get("h", 10)) * scale))
            else:
                stream.append("%.3f %.3f %.3f RG %.1f %.1f m %.1f %.1f l S" % (rgb[0], rgb[1], rgb[2], float(el.get("x1", 0)) * scale, H - float(el.get("y1", 0)) * scale, float(el.get("x2", 0)) * scale, H - float(el.get("y2", 0)) * scale))

    title = model.get("title") or {}
    if title.get("text"):
        n_cjk += _pdf_draw_text(stream, title["text"], 40 * scale, H - 40 * scale, 12)

    content = "\n".join(stream)
    objs = []
    objs.append("<< /Type /Catalog /Pages 2 0 R >>")
    objs.append("<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.1f %.1f] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>" % (W, H))
    objs.append("<< /Length %d >>\nstream\n%s\nendstream" % (len(content.encode("latin-1", "replace")), content))
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")

    out = ["%PDF-1.4"]
    offsets = []
    for i, o in enumerate(objs, start=1):
        offsets.append(len("\n".join(out)) + 1)
        out.append("%d 0 obj" % i)
        out.append(o)
        out.append("endobj")
    xref_pos = len("\n".join(out)) + 1
    out.append("xref")
    out.append("0 %d" % (len(objs) + 1))
    out.append("0000000000 65535 f ")
    for off in offsets:
        out.append("%010d 00000 n " % off)
    out.append("trailer")
    out.append("<< /Size %d /Root 1 0 R >>" % (len(objs) + 1))
    out.append("startxref")
    out.append(str(xref_pos))
    out.append("%%EOF")
    with open(path, "wb") as f:
        f.write(("\n".join(out) + "\n").encode("latin-1", "replace"))
    return n_cjk


def _hex_to_rgb(h):
    h = (h or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)
    except ValueError:
        return (0.0, 0.0, 0.0)


# --------------------------------------------------------------------------
# 纯标准库 PNG 兜底渲染（5x7 位图字体 + Bresenham）
# --------------------------------------------------------------------------
_FONT = {
    "0": [0x3E, 0x51, 0x49, 0x45, 0x3E], "1": [0x00, 0x42, 0x7F, 0x40, 0x00],
    "2": [0x42, 0x61, 0x51, 0x49, 0x46], "3": [0x21, 0x41, 0x45, 0x4B, 0x31],
    "4": [0x18, 0x14, 0x12, 0x7F, 0x10], "5": [0x27, 0x45, 0x45, 0x45, 0x39],
    "6": [0x3C, 0x4A, 0x49, 0x49, 0x30], "7": [0x01, 0x71, 0x09, 0x05, 0x03],
    "8": [0x36, 0x49, 0x49, 0x49, 0x36], "9": [0x06, 0x49, 0x49, 0x29, 0x1E],
    "A": [0x7E, 0x11, 0x11, 0x11, 0x7E], "B": [0x7F, 0x49, 0x49, 0x49, 0x36],
    "C": [0x3E, 0x41, 0x41, 0x41, 0x22], "D": [0x7F, 0x41, 0x41, 0x22, 0x1C],
    "E": [0x7F, 0x49, 0x49, 0x49, 0x41], "F": [0x7F, 0x09, 0x09, 0x09, 0x01],
    "G": [0x3E, 0x41, 0x49, 0x49, 0x7A], "H": [0x7F, 0x08, 0x08, 0x08, 0x7F],
    "I": [0x00, 0x41, 0x7F, 0x41, 0x00], "J": [0x20, 0x40, 0x41, 0x3F, 0x01],
    "K": [0x7F, 0x08, 0x14, 0x22, 0x41], "L": [0x7F, 0x40, 0x40, 0x40, 0x40],
    "M": [0x7F, 0x02, 0x0C, 0x02, 0x7F], "N": [0x7F, 0x04, 0x08, 0x10, 0x7F],
    "O": [0x3E, 0x41, 0x41, 0x41, 0x3E], "P": [0x7F, 0x09, 0x09, 0x09, 0x06],
    "Q": [0x3E, 0x41, 0x51, 0x21, 0x5E], "R": [0x7F, 0x09, 0x19, 0x29, 0x46],
    "S": [0x46, 0x49, 0x49, 0x49, 0x31], "T": [0x01, 0x01, 0x7F, 0x01, 0x01],
    "U": [0x3F, 0x40, 0x40, 0x40, 0x3F], "V": [0x1F, 0x20, 0x40, 0x20, 0x1F],
    "W": [0x3F, 0x40, 0x38, 0x40, 0x3F], "X": [0x63, 0x14, 0x08, 0x14, 0x63],
    "Y": [0x07, 0x08, 0x70, 0x08, 0x07], "Z": [0x61, 0x51, 0x49, 0x45, 0x43],
    " ": [0, 0, 0, 0, 0], ".": [0x00, 0x60, 0x60, 0x00, 0x00],
    ",": [0x00, 0x00, 0x60, 0x40, 0x80], "-": [0x08, 0x08, 0x08, 0x08, 0x08],
    "_": [0x40, 0x40, 0x40, 0x40, 0x40], "+": [0x08, 0x08, 0x3E, 0x08, 0x08],
    "=": [0x14, 0x14, 0x14, 0x14, 0x14], "/": [0x40, 0x20, 0x10, 0x08, 0x04],
    "(": [0x1C, 0x22, 0x41, 0x00, 0x00], ")": [0x00, 0x00, 0x41, 0x22, 0x1C],
    ":": [0x00, 0x36, 0x36, 0x00, 0x00], ";": [0x00, 0x36, 0x36, 0x20, 0x40],
    "!": [0x00, 0x7D, 0x00, 0x00, 0x00], "?": [0x02, 0x01, 0x51, 0x09, 0x06],
    "%": [0x22, 0x10, 0x08, 0x04, 0x22], "*": [0x14, 0x08, 0x3E, 0x08, 0x14],
    "#": [0x14, 0x3E, 0x14, 0x3E, 0x14],
}


class _Raster:
    def __init__(self, w, h, bg=(255, 255, 255)):
        self.w, self.h = w, h
        self.buf = [[bg for _ in range(w)] for _ in range(h)]

    def put(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            self.buf[y][x] = c

    def fill_rect(self, x0, y0, w, h, c):
        for y in range(max(0, int(y0)), min(self.h, int(y0 + h))):
            for x in range(max(0, int(x0)), min(self.w, int(x0 + w))):
                self.buf[y][x] = c

    def stroke_rect(self, x0, y0, w, h, c, t=2):
        self.fill_rect(x0, y0, w, t, c)
        self.fill_rect(x0, y0 + h - t, w, t, c)
        self.fill_rect(x0, y0, t, h, c)
        self.fill_rect(x0 + w - t, y0, t, h, c)

    def line(self, x0, y0, x1, y1, c, t=2):
        dx = abs(x1 - x0); dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1; sy = 1 if y0 < y1 else -1
        err = dx + dy
        x, y = int(x0), int(y0)
        while True:
            self.fill_rect(x - t // 2, y - t // 2, t, t, c)
            if x == int(x1) and y == int(y1):
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy; x += sx
            if e2 <= dx:
                err += dx; y += sy

    def text(self, s, x, y, size, c=(20, 24, 31)):
        sc = max(1, int(round(size / 7)))
        cx = int(x)
        for ch in str(s):
            glyph = _FONT.get(ch.upper() if ch.islower() else ch)
            if glyph is None:
                glyph = _FONT.get("#")
            for col in range(5):
                bits = glyph[col]
                for row in range(7):
                    if bits & (1 << row):
                        self.fill_rect(cx + col * sc, y + row * sc, sc, sc, c)
            cx += 6 * sc


def _png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png(path, w, h, buf, dpi=300):
    raw = bytearray()
    for row in buf:
        raw.append(0)
        for (r, g, b) in row:
            raw += bytes((r, g, b))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    ppm = int(round(dpi / 0.0254))
    phys = struct.pack(">IIB", ppm, ppm, 1)
    out = b"\x89PNG\r\n\x1a\n"
    out += _png_chunk(b"IHDR", ihdr)
    out += _png_chunk(b"pHYs", phys)
    out += _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    out += _png_chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(out)


def render_png(model, path, dpi=300, width_px=None, height_px=None):
    canvas = model.get("canvas", {})
    w = int(width_px or canvas.get("width", 1600))
    h = int(height_px or canvas.get("height", 1000))
    sx = w / float(canvas.get("width", 1600))
    sy = h / float(canvas.get("height", 1000))
    bg = tuple(_hex_to_rgb(canvas.get("bg", PALETTE["bg"])))
    bg = tuple(int(v * 255) for v in bg)
    ras = _Raster(w, h, bg)

    for el in model.get("elements", []):
        kind = el.get("kind")
        if kind == "node":
            x = float(el.get("x", 0)) * sx; y = float(el.get("y", 0)) * sy
            ww = float(el.get("w", 160)) * sx; hh = float(el.get("h", 60)) * sy
            st = el.get("style") or {}
            fill = tuple(int(v * 255) for v in _hex_to_rgb(st.get("fill", PALETTE["node_fill"])))
            ras.fill_rect(x, y, ww, hh, fill)
            ras.stroke_rect(x, y, ww, hh, tuple(int(v * 255) for v in _hex_to_rgb(st.get("stroke", PALETTE["node_stroke"]))), 2)
            if el.get("label"):
                ras.text(el["label"], x + ww * 0.18, y + hh * 0.32, min(int(st.get("font_size", 18) * sx), 22))
        elif kind == "edge":
            a = _node_center(model, el.get("from")); b = _node_center(model, el.get("to"))
            if a and b:
                st = el.get("style") or {}
                c = tuple(int(v * 255) for v in _hex_to_rgb(st.get("stroke", PALETTE["edge"])))
                ras.line(a[0] * sx, a[1] * sy, b[0] * sx, b[1] * sy, c, max(2, int(float(st.get("stroke_width", 2)) * sx)))
                if el.get("label"):
                    ras.text(el["label"], (a[0] + b[0]) / 2 * sx, (a[1] + b[1]) / 2 * sy, 12)
        elif kind == "text":
            st = el.get("style") or {}
            c = tuple(int(v * 255) for v in _hex_to_rgb(st.get("fill", PALETTE["text"])))
            ras.text(el.get("label", ""), float(el.get("x", 0)) * sx, float(el.get("y", 0)) * sy, int(st.get("font_size", 16) * sx), c)
        elif kind == "rect":
            st = el.get("style") or {}
            c = tuple(int(v * 255) for v in _hex_to_rgb(st.get("fill", st.get("stroke", PALETTE["edge"]))))
            ras.stroke_rect(float(el.get("x", 0)) * sx, float(el.get("y", 0)) * sy, float(el.get("w", 10)) * sx, float(el.get("h", 10)) * sy, c, 2)
        elif kind == "line":
            st = el.get("style") or {}
            c = tuple(int(v * 255) for v in _hex_to_rgb(st.get("stroke", PALETTE["edge"])))
            ras.line(float(el.get("x1", 0)) * sx, float(el.get("y1", 0)) * sy, float(el.get("x2", 0)) * sx, float(el.get("y2", 0)) * sy, c, 2)

    title = model.get("title") or {}
    if title.get("text"):
        ras.text(title["text"], 40, 34, 16, (20, 24, 31))
    write_png(path, w, h, ras.buf, dpi)
    return w, h


# --------------------------------------------------------------------------
# 导出编排
# --------------------------------------------------------------------------
def png_info(path):
    try:
        with open(path, "rb") as f:
            sig = f.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return None, "非 PNG 签名"
            f.read(4); f.read(4)  # IHDR length + tag
            w, h = struct.unpack(">II", f.read(8))
            return {"width_px": w, "height_px": h}, None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def export_svg(svg_path, model_path, out_dir, work_dir, export_spec):
    model, err = load_json(model_path)
    if err or not isinstance(model, dict):
        return [{"path": "", "format": "unknown", "status": "failed", "reason": err or "model 不可解析"}]
    records = []
    canvas = model.get("canvas", {})
    base = os.path.splitext(os.path.basename(svg_path))[0] or "figure"

    # 1) SVG 源文件（已由 render 产出）
    if os.path.exists(svg_path):
        inv = svg_inventory(svg_path)
        records.append({
            "path": os.path.basename(svg_path), "format": "svg", "kind": "editable_source",
            "layers": inv.get("layers", 0), "elements": inv.get("elements", 0),
            "status": "complete" if inv.get("ok") else "failed",
            "note": "" if inv.get("ok") else inv.get("error", ""),
        })

    formats = export_spec.get("formats", ["svg", "png", "pdf"])
    png_cfg = export_spec.get("png") or {}
    dpi = int(png_cfg.get("dpi", 300))
    png_w = png_cfg.get("width_px") or canvas.get("width", 1600)
    png_h = png_cfg.get("height_px") or canvas.get("height", 1000)

    if "png" in formats:
        png_path = os.path.join(out_dir, base + ".png")
        rec = _export_png(svg_path, model, png_path, dpi, png_w, png_h)
        records.append(rec)

    if "pdf" in formats:
        pdf_path = os.path.join(out_dir, base + ".pdf")
        rec = _export_pdf(svg_path, model, pdf_path)
        records.append(rec)

    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


def _export_png(svg_path, model, png_path, dpi, w, h):
    # 注意：不探测裸 convert —— Windows 上 convert.exe 是磁盘转换工具而非 ImageMagick。
    tool = find_tool("rsvg-convert", "inkscape", "magick")
    if tool:
        if tool.endswith("rsvg-convert"):
            code, _so, se = run_cmd([tool, "-w", str(w), "-h", str(h), "-d", str(dpi), "-p", str(dpi), "-f", "png", "-o", png_path, svg_path])
        elif tool.endswith("inkscape"):
            code, _so, se = run_cmd([tool, svg_path, "--export-type=png", "--export-filename=" + png_path, "-w", str(w), "-h", str(h)])
        else:
            code, _so, se = run_cmd([tool, "-density", str(dpi), "-resize", "%dx%d" % (w, h), svg_path, png_path])
        if code == 0 and os.path.exists(png_path):
            info, _ = png_info(png_path)
            return {"path": os.path.basename(png_path), "format": "png", "width_px": w, "height_px": h,
                    "dpi": dpi, "color_space": "RGB", "font_check": "embedded_or_rasterized", "tool": os.path.basename(tool),
                    "status": "complete", "note": ""}
        se = se or "退出码 %d" % code
    else:
        se = "未找到 rsvg-convert/inkscape/ImageMagick"
    # 标准库兜底
    try:
        render_png(model, png_path, dpi, w, h)
        info, e2 = png_info(png_path)
        if info:
            return {"path": os.path.basename(png_path), "format": "png", "width_px": info["width_px"], "height_px": info["height_px"],
                    "dpi": dpi, "color_space": "RGB", "font_check": "rasterized_stdlib", "tool": "stdlib-raster",
                    "status": "complete", "note": "外部渲染器不可用，使用标准库兜底栅格化；小写字母近似为大写，CJK 用占位框"}
    except Exception as e:  # noqa: BLE001
        return {"path": os.path.basename(png_path), "format": "png", "status": "failed",
                "reason": "外部失败: %s；stdlib 兜底失败: %s" % (se, e)}
    return {"path": os.path.basename(png_path), "format": "png", "status": "failed",
            "reason": "PNG 导出失败（%s），已保留 SVG 源文件" % se}


def _export_pdf(svg_path, model, pdf_path):
    tool = find_tool("rsvg-convert", "inkscape")
    if tool:
        if tool.endswith("rsvg-convert"):
            code, _so, se = run_cmd([tool, "-f", "pdf", "-o", pdf_path, svg_path])
        else:
            code, _so, se = run_cmd([tool, svg_path, "--export-type=pdf", "--export-filename=" + pdf_path])
        if code == 0 and os.path.exists(pdf_path) and _looks_pdf(pdf_path):
            return {"path": os.path.basename(pdf_path), "format": "pdf", "font_check": "embedded",
                    "tool": os.path.basename(tool), "status": "complete", "note": ""}
        se = se or "退出码 %d" % code
    else:
        se = "未找到 rsvg-convert/inkscape"
    try:
        n_cjk = render_pdf(model, pdf_path)
        if _looks_pdf(pdf_path):
            note = "标准库兜底 PDF（Type1 Helvetica）；CJK 字符以占位框呈现 %d 处" % n_cjk if n_cjk else "标准库兜底 PDF（Type1 Helvetica）"
            return {"path": os.path.basename(pdf_path), "format": "pdf", "font_check": "partial", "tool": "stdlib-pdf",
                    "status": "complete", "note": note}
    except Exception as e:  # noqa: BLE001
        return {"path": os.path.basename(pdf_path), "format": "pdf", "status": "failed",
                "reason": "外部失败: %s；stdlib 兜底失败: %s" % (se, e)}
    return {"path": os.path.basename(pdf_path), "format": "pdf", "status": "failed",
            "reason": "PDF 导出失败（%s），已保留 SVG 源文件" % se}


def _looks_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


# --------------------------------------------------------------------------
# 校验（文件检查）
# --------------------------------------------------------------------------
def validate_result(result_path, output_dir, work_dir):
    issues, warnings = [], []
    res, err = load_json(result_path)
    if err or not isinstance(res, dict):
        return ["result.json 不可解析: %s" % err], warnings

    # 1) 身份与状态
    if not res.get("case_id"):
        issues.append("result.json 缺 case_id")
    if res.get("status") not in ("complete", "partial", "failed", "insufficient_evidence", "input_error", "ok"):
        warnings.append("status 值非标准: %r" % res.get("status"))

    # 2) 契约字段存在性（可空数组，但键必须在）
    for key in ("editable_source_files", "export_files", "provenance", "sources",
                "uncertainty", "pending_human", "change_log", "errors"):
        if key not in res:
            issues.append("result.json 缺输出契约字段 %s" % key)

    # 3) 产物文件存在且非空
    out_dir = output_dir or os.path.dirname(result_path)
    for rec in res.get("export_files", []):
        p = os.path.join(out_dir, rec.get("path", ""))
        if not rec.get("path") or not os.path.exists(p):
            issues.append("导出文件缺失: %s" % rec.get("path"))
            continue
        if os.path.getsize(p) == 0:
            issues.append("导出文件为空: %s" % rec.get("path"))
        if rec.get("format") == "png":
            info, e = png_info(p)
            if info is None:
                issues.append("PNG 无法读取尺寸: %s (%s)" % (rec.get("path"), e))
            elif rec.get("width_px") and int(info["width_px"]) != int(rec["width_px"]):
                warnings.append("PNG 实际尺寸与记录不一致: %s" % rec.get("path"))
        if rec.get("format") == "pdf" and not _looks_pdf(p):
            issues.append("PDF 签名错误: %s" % rec.get("path"))
        if rec.get("status") == "failed":
            warnings.append("导出记录标记失败: %s (%s)" % (rec.get("path"), rec.get("reason", "")))

    for f in res.get("editable_source_files", []):
        p = os.path.join(out_dir, f.get("path", ""))
        if not f.get("path") or not os.path.exists(p):
            issues.append("可编辑源文件缺失: %s" % f.get("path"))
            continue
        if f.get("kind") == "svg":
            inv = svg_inventory(p)
            if not inv.get("ok"):
                issues.append("SVG 无法解析: %s" % f.get("path"))

    # 4) 证据映射
    for ev in res.get("evidence_map", []):
        if not ev.get("locator"):
            issues.append("evidence_map 项缺 locator: %s" % ev.get("id", "?"))
        if not ev.get("quote"):
            issues.append("evidence_map 项缺逐字 quote: %s" % ev.get("id", "?"))

    # 5) provenance 引用的图元必须在模型中
    model, _ = load_json(os.path.join(work_dir, "figure_model.json")) if work_dir else (None, "")
    if isinstance(model, dict):
        ids = {el.get("id") for el in model.get("elements", [])}
        for pr in res.get("provenance", []):
            el = pr.get("element")
            if el and el not in ids and not el.startswith("legend"):
                warnings.append("provenance 引用不存在的图元: %s" % el)

    # 6) change_log 非空
    if not res.get("change_log"):
        warnings.append("change_log 为空")

    return issues, warnings


# --------------------------------------------------------------------------
# 合并收尾
# --------------------------------------------------------------------------
def merge_result(result_path, plan_path, model_path, work_dir, status=None):
    plan, _ = load_json(plan_path) if os.path.exists(plan_path) else ({}, "")
    plan = plan if isinstance(plan, dict) else {}
    model, _ = load_json(model_path) if os.path.exists(model_path) else ({}, "")
    model = model if isinstance(model, dict) else {}

    res, err = load_json(result_path) if os.path.exists(result_path) else (None, "")
    if err or not isinstance(res, dict):
        res = {}

    started = res.get("runtime", {}).get("started_at", now_iso())
    case_id = plan.get("case_id") or model.get("case_id") or res.get("case_id") or "unknown"

    # 契约键原样回填：已产出值优先，缺值给 []/null，标量保留契约自身默认。
    out = {}
    contract = plan.get("output_contract") if isinstance(plan.get("output_contract"), dict) else {}
    for k, v in contract.items():
        if k in res and res[k] not in (None, []):
            out[k] = res[k]
        elif isinstance(v, list):
            out[k] = []
        elif v is None:
            out[k] = None
        else:
            out[k] = v
    out["case_id"] = case_id
    out.setdefault("primary_outputs", res.get("primary_outputs", []))
    out.setdefault("editable_source_files", res.get("editable_source_files", []))
    out.setdefault("export_files", res.get("export_files", []))
    out.setdefault("provenance", res.get("provenance", []))
    out.setdefault("evidence_map", res.get("evidence_map", []))
    out.setdefault("sources", res.get("sources", []))
    out.setdefault("uncertainty", res.get("uncertainty", []))
    out.setdefault("pending_human", res.get("pending_human", []))
    out.setdefault("errors", res.get("errors", []))
    out.setdefault("degradations", res.get("degradations", []))
    out.setdefault("change_log", res.get("change_log", []))
    out.setdefault("runtime", res.get("runtime", {"started_at": started, "case_keys": []}))

    # 从模型同步 provenance / evidence_map / sources
    ev_map = model.get("evidence_map") or []
    if ev_map:
        out["evidence_map"] = ev_map
    prov = [{
        "element": el.get("id"),
        "kind": el.get("kind"),
        "evidence_id": el.get("evidence_id"),
        "source_ref": el.get("source_ref"),
        "mapping": "label=%s" % el.get("label", ""),
        "version": "v%d" % model.get("revision", 1),
        "confirmed": bool(el.get("evidence_id")),
    } for el in model.get("elements", [])]
    if prov:
        out["provenance"] = prov

    sources = []
    for m in plan.get("materials", []):
        sources.append({"ref": os.path.basename(m.get("path", "")), "path": m.get("path", ""),
                        "used_for": "绘图内容抽取"})
    if sources:
        out["sources"] = sources

    # SVG 记录
    svg_rel = res.get("editable_source_files")
    if not svg_rel:
        for f in (os.path.join(os.path.dirname(result_path), "figure.svg"),):
            if os.path.exists(f):
                svg_rel = [{"path": os.path.basename(f), "kind": "svg", "layers": True,
                            "editable_text": True, "note": ""}]
                break
    if svg_rel:
        out["editable_source_files"] = svg_rel
        if not out["primary_outputs"]:
            out["primary_outputs"] = [{"path": svg_rel[0].get("path", "figure.svg"), "kind": "svg"}]

    # 导出记录（优先读 export_records.json）
    er_path = os.path.join(work_dir, "export_records.json")
    er, _ = load_json(er_path) if os.path.exists(er_path) else (None, "")
    if isinstance(er, dict) and er.get("records"):
        out["export_files"] = er["records"]

    # 状态判定：所有 required_files 存在且无 failed 记录 → complete
    if status:
        out["status"] = status
    else:
        required = plan.get("required_files") or []
        ok_all = True
        for rf in required:
            if not os.path.exists(os.path.join(os.path.dirname(result_path), rf)):
                ok_all = False
                break
        if any(r.get("status") == "failed" for r in out["export_files"]):
            ok_all = False
        out["status"] = "complete" if (ok_all and required) else ("partial" if out.get("export_files") else "failed")

    out["change_log"] = list(out["change_log"]) or []
    out["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "合并 plan/figure_model/export 记录，status=%s" % out["status"]})
    save_json(result_path, out)
    return out


# --------------------------------------------------------------------------
# 骨架（前 3 分钟内落盘 partial 结果）
# --------------------------------------------------------------------------
def make_skeleton(plan, started_at, out_dir):
    contract = plan.get("output_contract") if isinstance(plan.get("output_contract"), dict) else {}
    res = {"case_id": plan.get("case_id", "unknown"), "status": "partial"}
    for k, v in contract.items():
        if k in res:
            continue
        if isinstance(v, list):
            res[k] = []
        elif v is None:
            res[k] = None
        else:
            res[k] = v
    res.setdefault("primary_outputs", [])
    res.setdefault("editable_source_files", [])
    res.setdefault("export_files", [])
    res.setdefault("provenance", [])
    res.setdefault("evidence_map", [])
    res.setdefault("sources", [])
    res.setdefault("uncertainty", [])
    res.setdefault("pending_human", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res.setdefault("change_log", [{"time": started_at, "action": "scaffold",
                                   "detail": "写入部分结果骨架，后续阶段增量改进"}])
    res.setdefault("runtime", {"started_at": started_at, "case_keys": []})
    if plan.get("warnings"):
        res["uncertainty"].append({"item": "输入发现", "reason": "; ".join(plan["warnings"]),
                                   "impact": "可能缺材料或契约字段", "mitigation": "补足输入后重跑 scaffold"})
    return res
