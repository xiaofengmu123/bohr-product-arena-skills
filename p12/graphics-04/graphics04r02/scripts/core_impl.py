#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研图「文字修正与中英双语排版」Skill 的核心实现（纯标准库）。

设计取舍（相对通用绘图包的定向强化）：
1. 本包只做一件事：把来源图中的文字逐项核对、修正错误、补中英双语，并原位
   重写可编辑 SVG。不重画整张图，因此版式、箭头、配色不因改字而漂移。
2. 每个关键结论/改字都要求 locator + 逐字 quote，渲染时把 evidence_id 与
   source_ref 写成 SVG 上的 data-* 属性，图元与证据可机器复核。
3. 输入「先发现、再假设」：不假定 case.json 的键名，output_contract 原样回填；
   坏 JSON / 坏编码 / 空输入目录都降级为合法结果，不崩溃。
4. 导出按可用工具探测（rsvg-convert / cairosvg / inkscape / ImageMagick），
   用标准库解析 PNG 头取真实宽高与 DPI，绝不伪造导出参数。
5. 全流程确定性：无随机数，重复运行结果一致；中途异常只降级不编造。
"""

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SVG_NS = "http://www.w3.org/2000/svg"
ALLOWED_STATUS = {"complete", "partial", "failed", "insufficient_evidence", "input_error"}

TEXT_EXTS = {".svg", ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

# 中英文双语排版字体栈：优先 CJK 无衬线，退级到常见系统字体。
FONT_STACK = (
    "Noto Sans CJK SC, Source Han Sans SC, WenQuanYi Micro Hei, "
    "Microsoft YaHei, SimHei, PingFang SC, Arial, sans-serif"
)

CJK_FONT_FILES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
]


# --------------------------------------------------------------------------- #
# 通用容错工具
# --------------------------------------------------------------------------- #

def now_iso():
    return datetime.now(timezone.utc).isoformat()


def read_text(path, max_bytes=2 * 1024 * 1024):
    """容错读文本：BOM、坏编码、超大文件都降级。返回 (text, error_or_none)。"""
    if not path or not os.path.exists(path):
        return "", "not found: %s" % path
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return "", "oversize: %d bytes (limit %d)" % (size, max_bytes)
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(), None
    except OSError as exc:
        return "", "read error: %s" % exc


def load_json(path):
    """容错读 JSON：坏文件返回 {}，绝不抛异常。"""
    if not path or not os.path.exists(path):
        return {}
    text, err = read_text(path)
    if err and "not found" in err:
        return {}
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return {}


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


# --------------------------------------------------------------------------- #
# 输入发现与扫描
# --------------------------------------------------------------------------- #

def discover_inputs(input_dir):
    """扫描输入目录：找 case.json / task.md 与所有材料文件。"""
    warnings = []
    input_dir = os.path.abspath(input_dir or "/input")
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(case_path):
        case_path = ""
        warnings.append("未找到 /input/case.json")
    if not os.path.exists(task_path):
        task_path = ""
        warnings.append("未找到 /input/task.md")

    materials = []
    if os.path.isdir(input_dir):
        for name in sorted(os.listdir(input_dir)):
            full = os.path.join(input_dir, name)
            if os.path.isfile(full) and os.path.abspath(full) not in {
                    os.path.abspath(case_path) if case_path else "",
                    os.path.abspath(task_path) if task_path else ""}:
                materials.append(full)

    # case.json 里声明的材料路径也纳入（相对 /input 解析）
    case = load_json(case_path) if case_path else {}
    for key in ("materials", "files", "inputs", "figures"):
        for item in (case.get(key) or []):
            if isinstance(item, str):
                p = item if os.path.isabs(item) else os.path.join(input_dir, item)
                if os.path.isfile(p) and p not in materials:
                    materials.append(p)
            elif isinstance(item, dict):
                for sub in ("path", "file", "src", "url"):
                    v = item.get(sub)
                    if isinstance(v, str):
                        p = v if os.path.isabs(v) else os.path.join(input_dir, v)
                        if os.path.isfile(p) and p not in materials:
                            materials.append(p)
    return case_path, task_path, materials, warnings


def contract_field_names(contract):
    """从 output_contract 中提取必须回填的字段名（尽量不臆测类型）。"""
    if isinstance(contract, dict):
        for key in ("required_fields", "fields", "required"):
            if isinstance(contract.get(key), list):
                return [str(x) for x in contract[key]]
        return [str(k) for k in contract.keys()]
    if isinstance(contract, list):
        return [str(x) for x in contract]
    return []


def scan_cases_and_tasks(case_path, task_path):
    """读 case.json / task.md，产出骨架所需的 summary。"""
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "contract_keys": [],
        "task_title": "",
        "task_exists": False,
        "materials_declared": [],
    }
    case = load_json(case_path) if case_path else {}
    if case:
        summary["case_id"] = str(
            case.get("case_id") or case.get("id") or case.get("caseId") or "unknown")
        summary["case_keys"] = sorted([str(k) for k in case.keys()])
        summary["contract_keys"] = contract_field_names(case.get("output_contract"))
        for key in ("materials", "files", "inputs", "figures"):
            summary["materials_declared"].extend(
                [x if isinstance(x, str) else str(x) for x in (case.get(key) or [])])
    if task_path:
        text, _err = read_text(task_path)
        if text:
            summary["task_exists"] = True
            for line in text.splitlines():
                line = line.strip()
                if line.startswith("#") and not line.startswith("##"):
                    summary["task_title"] = line.lstrip("# ").strip()
                    break
    return summary


# --------------------------------------------------------------------------- #
# 结果骨架（前 3 分钟必须落盘的 partial 版本）
# --------------------------------------------------------------------------- #

def make_skeleton(summary, started_at=None):
    started_at = started_at or now_iso()
    res = {
        "case_id": summary.get("case_id", "unknown"),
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
        "change_log": [
            {
                "time": started_at,
                "action": "scaffold",
                "detail": "写入 partial 结果骨架；后续仅做增量改进",
            }
        ],
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
            "contract_keys": summary.get("contract_keys", []),
            "tool": "sci-bilingual-figure-fixer",
        },
    }
    # 回填题目 output_contract 声明的全部字段（缺失一律 null，不静默省略）
    for name in summary.get("contract_keys", []):
        if name not in res:
            res[name] = None
    if summary.get("task_title"):
        res["runtime"]["task_title"] = summary["task_title"]
    return res


# --------------------------------------------------------------------------- #
# SVG 文本抽取（先读实际文件，禁止脑补）
# --------------------------------------------------------------------------- #

def _svg_tag(tag):
    return "{%s}%s" % (SVG_NS, tag)


def _text_content(el):
    parts = []
    if el.text:
        parts.append(el.text)
    for child in list(el):
        parts.append(_text_content(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _num(value, default=0.0):
    try:
        return float(str(value).replace("px", "").strip())
    except (ValueError, TypeError):
        return default


def _parse_svg_bytes(data):
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        # 宽松处理：去掉可能的 DOCTYPE 声明与外部实体，再试
        try:
            cleaned = data.split(b"?>", 1)[-1]
            return ET.fromstring(cleaned)
        except ET.ParseError as exc:
            raise exc


def extract_svg_text(path):
    """从 SVG 抽取所有 <text> 元素，返回带定位的可编辑文本清单。"""
    out = []
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        root = _parse_svg_bytes(data)
    except (OSError, ET.ParseError) as exc:
        return out, "SVG 解析失败: %s" % exc

    for idx, el in enumerate(root.iter(_svg_tag("text"))):
        text = _text_content(el).strip()
        if not text:
            continue
        style = el.get("style") or ""
        font_size = el.get("font-size") or _css_prop(style, "font-size")
        fill = el.get("fill") or _css_prop(style, "fill")
        out.append({
            "id": el.get("id") or "text-%03d" % idx,
            "role": el.get("data-role") or _guess_role(el, text),
            "text": text,
            "x": el.get("x"),
            "y": el.get("y"),
            "font_size": font_size,
            "fill": fill,
            "anchor": el.get("text-anchor"),
            "family": el.get("font-family"),
        })
    return out, None


def _css_prop(style, name):
    if not style:
        return None
    for part in style.split(";"):
        if ":" in part:
            k, _, v = part.partition(":")
            if k.strip() == name:
                return v.strip()
    return None


def _guess_role(el, text):
    if el.get("id"):
        low = el.get("id").lower()
        for role in ("legend", "title", "caption", "axis", "label", "annotation"):
            if role in low:
                return role
    lower = text.lower()
    if any(k in lower for k in ("fig", "图", "figure")):
        return "caption"
    return "label"


def extract_pdf_text(path, work_dir=None):
    """优先用 pdftotext 抽取 PDF 文本层；不可用时如实标注。返回 (index, note)。"""
    index, note = {}, None
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", path, "-"],
            capture_output=True, text=True, timeout=120,
        )
        if proc.returncode == 0 and proc.stdout:
            pages = proc.stdout.split("\f")
            for i, page in enumerate(pages, start=1):
                if page.strip():
                    index[i] = page.strip()
        else:
            note = "pdftotext 退出码 %s" % proc.returncode
    except FileNotFoundError:
        note = "pdftotext 不可用，PDF 文本层需人工/OCR 复核"
    except subprocess.TimeoutExpired:
        note = "pdftotext 超时"
    return index, note


# --------------------------------------------------------------------------- #
# 文本清单与规格模板（prepare 供模型填写改字与双语）
# --------------------------------------------------------------------------- #

def build_inventory(materials, work_dir):
    """扫描材料，产出 text_inventory 与 ocr_needed 摘要。"""
    inv = {"items": [], "ocr_needed": [], "warnings": []}
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        if ext not in TEXT_EXTS:
            continue
        base = {"path": m, "rel": os.path.basename(m), "format": ext.lstrip(".")}
        if ext == ".svg":
            entries, err = extract_svg_text(m)
            if err:
                inv["warnings"].append({"path": m, "error": err})
            for e in entries:
                inv["items"].append(dict(base, **e, **{"element_id": e["id"]}))
        elif ext == ".pdf":
            index, note = extract_pdf_text(m, work_dir)
            if note:
                inv["warnings"].append({"path": m, "error": note})
            if not index:
                inv["ocr_needed"].append(m)
            for page, text in index.items():
                inv["items"].append({
                    "path": m, "rel": os.path.basename(m), "format": "pdf",
                    "id": "pdf-p%d" % page, "role": "page_text",
                    "text": text[:4000], "x": None, "y": None,
                    "font_size": None, "fill": None, "anchor": None,
                    "family": None,
                })
        elif ext in RASTER_EXTS:
            inv["ocr_needed"].append(m)
            inv["items"].append({
                "path": m, "rel": os.path.basename(m), "format": ext.lstrip("."),
                "id": "img-%s" % os.path.basename(m), "role": "image",
                "text": "", "x": None, "y": None, "font_size": None,
                "fill": None, "anchor": None, "family": None,
                "note": "无文本层，需 OCR 或模型视觉读图",
            })
    return inv


def build_spec_template(inventory, case_id):
    """由清单生成 figure_spec.json 模板，模型只需填 corrected/zh/en/evidence。"""
    texts = []
    svg_source = None
    for it in inventory.get("items", []):
        if it.get("format") == "svg" and not svg_source:
            svg_source = it.get("path")
        if it.get("role") == "image":
            continue
        texts.append({
            "id": it.get("id"),
            "role": it.get("role", "label"),
            "match_by": "id",
            "match_value": it.get("id"),
            "original_text": it.get("text", ""),
            "corrected_text": "",
            "fix_kind": "none",
            "zh": "",
            "en": "",
            "bilingual": True,
            "order": "zh_first",
            "x": it.get("x"),
            "y": it.get("y"),
            "style": {"font_size": it.get("font_size"), "fill": it.get("fill")},
            "evidence_id": "",
            "source_ref": "",
            "status": "not_reported",
        })
    spec = {
        "meta": {
            "case_id": case_id,
            "source_svg": svg_source,
            "generated_by": "prepare",
        },
        "bilingual": {
            "mode": "stacked",
            "primary": "zh",
            "secondary_font_scale": 0.8,
            "line_gap": 1.25,
            "font_stack": FONT_STACK,
        },
        "texts": texts,
        "evidence_map": [],
    }
    return spec


# --------------------------------------------------------------------------- #
# 渲染：原位改字 + 双语排版，保留版式
# --------------------------------------------------------------------------- #

def _build_index(root):
    by_id, by_text = {}, {}
    for el in root.iter(_svg_tag("text")):
        if el.get("id"):
            by_id[el.get("id")] = el
        txt = _text_content(el).strip()
        if txt:
            by_text.setdefault(txt, el)
    return by_id, by_text


def _add_tspans(el, lines, base_font, line_gap, scale, x, y):
    for child in list(el):
        el.remove(child)
    el.text = None
    if x is not None:
        el.set("x", str(x))
    if y is not None:
        el.set("y", str(y))
    for i, line in enumerate(lines):
        tspan = ET.SubElement(el, _svg_tag("tspan"))
        if i == 0:
            tspan.set("x", str(x) if x is not None else el.get("x", "0"))
            tspan.set("y", str(y) if y is not None else el.get("y", "0"))
        else:
            tspan.set("x", str(x) if x is not None else el.get("x", "0"))
            tspan.set("dy", str(round(base_font * line_gap, 2)))
            tspan.set("font-size", str(round(base_font * scale, 2)))
        tspan.text = line


def _resolve_lines(elem, bilingual_cfg):
    zh = (elem.get("zh") or "").strip()
    en = (elem.get("en") or "").strip()
    corrected = (elem.get("corrected_text") or "").strip()
    original = (elem.get("original_text") or "").strip()
    order = elem.get("order") or bilingual_cfg.get("primary", "zh") + "_first"
    if elem.get("bilingual") and zh and en:
        primary, secondary = (zh, en) if order.startswith("zh") else (en, zh)
        return [primary, secondary]
    if corrected:
        return [corrected]
    if zh:
        return [zh]
    if en:
        return [en]
    if original:
        return [original]
    return []


def _font_size_of(el, elem):
    if elem.get("style", {}).get("font_size"):
        try:
            return float(elem["style"]["font_size"])
        except (ValueError, TypeError):
            pass
    if el.get("font-size"):
        try:
            return float(el.get("font-size"))
        except (ValueError, TypeError):
            pass
    return 12.0


def edit_svg_in_place(source, spec, out_path):
    with open(source, "rb") as fh:
        data = fh.read()
    root = _parse_svg_bytes(data)
    ET.register_namespace("", SVG_NS)
    by_id, by_text = _build_index(root)
    cfg = spec.get("bilingual", {})
    applied, missing = 0, []

    for elem in spec.get("texts", []):
        target = None
        if elem.get("match_by") == "id":
            target = by_id.get(elem.get("match_value"))
        if target is None and elem.get("match_value"):
            target = by_text.get(str(elem.get("match_value")).strip())
        if target is None and elem.get("original_text"):
            target = by_text.get(str(elem.get("original_text")).strip())

        if target is None:
            missing.append(elem.get("id") or elem.get("original_text", "?"))
            continue

        lines = _resolve_lines(elem, cfg)
        if not lines:
            continue
        base_font = _font_size_of(target, elem)
        scale = float(cfg.get("secondary_font_scale", 0.8))
        gap = float(cfg.get("line_gap", 1.25))
        x = elem.get("x") or target.get("x")
        y = elem.get("y") or target.get("y")
        _add_tspans(target, lines, base_font, gap, scale, x, y)

        for attr, val in (
            ("data-role", elem.get("role")),
            ("data-fix-kind", elem.get("fix_kind")),
            ("data-status", elem.get("status")),
            ("data-evidence-id", elem.get("evidence_id")),
            ("data-source-ref", elem.get("source_ref")),
        ):
            if val:
                target.set(attr, str(val))
        # 没有显式字体时补齐双语字体栈，避免导出缺字形
        if not target.get("font-family") and any(
                ord(ch) > 0x2E80 for ch in "".join(lines)):
            target.set("font-family", cfg.get("font_stack", FONT_STACK))
        applied += 1

    tree = ET.ElementTree(root)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)
    return applied, missing


def build_svg_new(spec, out_path):
    cfg = spec.get("bilingual", {})
    width = int(float((spec.get("canvas") or {}).get("width") or 1600))
    height = int(float((spec.get("canvas") or {}).get("height") or 1000))
    ET.register_namespace("", SVG_NS)
    root = ET.Element(_svg_tag("svg"), {
        "xmlns": SVG_NS,
        "width": str(width),
        "height": str(height),
        "viewBox": "0 0 %d %d" % (width, height),
    })
    bg = ET.SubElement(root, _svg_tag("rect"), {
        "x": "0", "y": "0", "width": str(width), "height": str(height),
        "fill": (spec.get("canvas") or {}).get("background", "#FFFFFF"),
    })
    for elem in spec.get("texts", []):
        lines = _resolve_lines(elem, cfg)
        if not lines:
            continue
        x = float(elem.get("x") or width / 2)
        y = float(elem.get("y") or 40)
        base_font = float((elem.get("style") or {}).get("font_size") or 14)
        fill = (elem.get("style") or {}).get("fill") or "#000000"
        el = ET.SubElement(root, _svg_tag("text"), {
            "x": str(x), "y": str(y), "font-size": str(base_font), "fill": fill,
            "font-family": cfg.get("font_stack", FONT_STACK),
        })
        _add_tspans(el, lines, base_font, float(cfg.get("line_gap", 1.25)),
                    float(cfg.get("secondary_font_scale", 0.8)), str(x), str(y))
        if elem.get("evidence_id"):
            el.set("data-evidence-id", str(elem["evidence_id"]))
        if elem.get("source_ref"):
            el.set("data-source-ref", str(elem["source_ref"]))
    tree = ET.ElementTree(root)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)
    return len(spec.get("texts", [])), []


def render_svg(spec, out_path):
    source = (spec.get("meta") or {}).get("source_svg")
    if source and os.path.exists(source) and source.lower().endswith(".svg"):
        return edit_svg_in_place(source, spec, out_path)
    return build_svg_new(spec, out_path)


def svg_inventory(path):
    try:
        with open(path, "rb") as fh:
            root = _parse_svg_bytes(fh.read())
    except (OSError, ET.ParseError):
        return {"ok": False, "texts": 0, "evidence_linked": 0}
    texts = list(root.iter(_svg_tag("text")))
    linked = sum(1 for t in texts if t.get("data-evidence-id"))
    return {"ok": True, "texts": len(texts), "evidence_linked": linked}


# --------------------------------------------------------------------------- #
# 导出（按可用工具探测；PNG 参数用标准库解析，不伪造）
# --------------------------------------------------------------------------- #

def _png_info(path):
    try:
        with open(path, "rb") as fh:
            sig = fh.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return None
            data = fh.read()
        # IHDR: 长度(4) 类型(4) 宽(4) 高(4) 位深(1) 颜色类型(1)
        if data[:4] == b"IHDR":
            w = int.from_bytes(data[8:12], "big")
            h = int.from_bytes(data[12:16], "big")
        else:
            w = h = None
        dpi = None
        i = 0
        while i + 12 <= len(data):
            ln = int.from_bytes(data[i:i + 4], "big")
            typ = data[i + 4:i + 8]
            if typ == b"pHYs":
                ppux = int.from_bytes(data[i + 8:i + 12], "big")
                unit = data[i + 16]
                if unit == 1:
                    dpi = round(ppux * 0.0254)
                break
            i += 12 + ln
        return {"width_px": w, "height_px": h, "dpi": dpi}
    except (OSError, ValueError):
        return None


def _try_export_png(svg, out, width, height):
    attempts = [
        (["rsvg-convert", "-w", str(width), "-h", str(height), "-o", out, svg], "rsvg-convert"),
        (["inkscape", "--export-type=png", "--export-width=%d" % width,
          "--export-height=%d" % height, "--export-filename=%s" % out, svg], "inkscape"),
    ]
    for cmd, tool in attempts:
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=240)
            if proc.returncode == 0 and os.path.exists(out):
                return tool
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            continue
    # cairosvg（第三方 Python 库，若环境已装则可用）
    try:
        code = (
            "import cairosvg,sys;"
            "cairosvg.svg2png(url=sys.argv[1], write_to=sys.argv[2],"
            " output_width=%d, output_height=%d)" % (width, height)
        )
        proc = subprocess.run([sys.executable, "-c", code, svg, out],
                              capture_output=True, timeout=240)
        if proc.returncode == 0 and os.path.exists(out):
            return "cairosvg"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _try_export_pdf(svg, out):
    attempts = [
        (["rsvg-convert", "-f", "pdf", "-o", out, svg], "rsvg-convert"),
        (["inkscape", "--export-type=pdf", "--export-filename=%s" % out, svg], "inkscape"),
    ]
    for cmd, tool in attempts:
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=240)
            if proc.returncode == 0 and os.path.exists(out):
                return tool
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            continue
    try:
        code = "import cairosvg,sys;cairosvg.svg2pdf(url=sys.argv[1], write_to=sys.argv[2])"
        proc = subprocess.run([sys.executable, "-c", code, svg, out],
                              capture_output=True, timeout=240)
        if proc.returncode == 0 and os.path.exists(out):
            return "cairosvg"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def export_svg(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0] or "figure"
    width, height = 1600, 1000
    try:
        with open(svg_path, "rb") as fh:
            root = _parse_svg_bytes(fh.read())
        w = root.get("width")
        h = root.get("height")
        if w and str(w).replace(".", "").replace("px", "").isdigit():
            width = int(float(str(w).replace("px", "")))
        if h and str(h).replace(".", "").replace("px", "").isdigit():
            height = int(float(str(h).replace("px", "")))
    except (OSError, ET.ParseError):
        pass

    records = []
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    png_tool = _try_export_png(svg_path, png_path, width, height)
    if png_tool:
        info = _png_info(png_path) or {}
        records.append({
            "path": os.path.basename(png_path), "format": "png", "tool": png_tool,
            "width_px": info.get("width_px", width), "height_px": info.get("height_px", height),
            "dpi": info.get("dpi"), "color_space": "RGB",
            "font_check": "rasterized", "note": "",
        })
    else:
        records.append({
            "path": os.path.basename(png_path), "format": "png", "tool": None,
            "status": "failed", "reason": "无可用导出器(rsvg-convert/inkscape/cairosvg)",
        })
    pdf_tool = _try_export_pdf(svg_path, pdf_path)
    if pdf_tool:
        is_pdf = False
        try:
            with open(pdf_path, "rb") as fh:
                is_pdf = fh.read(5) == b"%PDF-"
        except OSError:
            pass
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf", "tool": pdf_tool,
            "valid": is_pdf, "font_check": "embedded-unknown", "note": "",
        })
    else:
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf", "tool": None,
            "status": "failed", "reason": "无可用导出器",
        })
    return records


def discover_fonts():
    found = [p for p in CJK_FONT_FILES if os.path.exists(p)]
    return found


# --------------------------------------------------------------------------- #
# 校验与合并
# --------------------------------------------------------------------------- #

def _artifact_paths(res):
    paths = []
    for key in ("primary_outputs", "editable_source_files", "export_files"):
        for item in (res.get(key) or []):
            if isinstance(item, dict) and item.get("path"):
                paths.append((item["path"], item.get("status")))
    return paths


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not res:
        return ["result.json 缺失或不可解析"], warnings
    if not res.get("case_id"):
        issues.append("result.json 缺少 case_id")
    if res.get("status") not in ALLOWED_STATUS:
        issues.append("status 非法: %r" % res.get("status"))
    for key in ("editable_source_files", "export_files", "provenance",
                "evidence_map", "sources", "uncertainty", "change_log"):
        if key not in res:
            issues.append("缺少字段 %s" % key)
        elif not isinstance(res[key], list):
            issues.append("字段 %s 应为数组" % key)

    for rel, status in _artifact_paths(res):
        full = os.path.join(output_dir, rel) if not os.path.isabs(rel) else rel
        if status == "failed":
            warnings.append("产物导出失败(已如实标注): %s" % rel)
            continue
        if not os.path.exists(full):
            issues.append("声明产物不存在: %s" % rel)
            continue
        if rel.lower().endswith(".svg"):
            try:
                ET.parse(full)
            except ET.ParseError:
                issues.append("SVG 无法解析: %s" % rel)

    for i, ev in enumerate(res.get("evidence_map") or []):
        if not isinstance(ev, dict):
            issues.append("evidence_map[%d] 不是对象" % i)
            continue
        if not ev.get("id"):
            issues.append("evidence_map[%d] 缺 id" % i)
        if not (ev.get("quote") or "").strip():
            issues.append("evidence_map[%d] 缺逐字 quote" % i)
        if not (ev.get("locator") or ev.get("source_ref")):
            issues.append("evidence_map[%d] 缺 locator/source_ref" % i)

    for i, pv in enumerate(res.get("provenance") or []):
        if not isinstance(pv, dict):
            issues.append("provenance[%d] 不是对象" % i)
            continue
        if not (pv.get("element") and pv.get("evidence_id") and pv.get("source_ref")):
            warnings.append("provenance[%d] 要素不完整" % i)

    if not res.get("change_log"):
        warnings.append("change_log 为空")
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path)
    if not res:
        return {"case_id": "unknown", "status": "failed",
                "errors": ["result.json 不存在，无法合并"]}

    evidence = load_json(evidence_path) if evidence_path else {}
    ev_list = evidence.get("evidence_map") or evidence.get("items") or []
    if isinstance(ev_list, dict):
        ev_list = list(ev_list.values())
    spec = load_json(spec_path) if spec_path else {}

    res["evidence_map"] = ev_list
    res["sources"] = []
    seen_refs = set()
    for ev in ev_list:
        ref = ev.get("source_ref") or ev.get("source")
        if ref and ref not in seen_refs:
            seen_refs.add(ref)
            res["sources"].append({
                "ref": ref, "path": ev.get("path", ""),
                "locator": ev.get("locator", ""), "used_for": ev.get("claim_kind", ""),
            })

    provenance = []
    for t in (spec.get("texts") or []):
        if t.get("evidence_id"):
            provenance.append({
                "element": t.get("id"), "kind": "text",
                "evidence_id": t.get("evidence_id"),
                "source_ref": t.get("source_ref"),
                "mapping": "fix=%s -> %s | %s" % (
                    t.get("fix_kind"), t.get("zh", ""), t.get("en", "")),
                "version": "v1", "confirmed": t.get("status") == "confirmed",
            })
    if not provenance and ev_list:
        for ev in ev_list:
            for m in (ev.get("maps_to") or []):
                provenance.append({
                    "element": m, "kind": "text", "evidence_id": ev.get("id"),
                    "source_ref": ev.get("source_ref"), "mapping": ev.get("claim", ""),
                    "version": "v1", "confirmed": ev.get("status") == "confirmed",
                })
    res["provenance"] = provenance

    res["runtime"] = res.get("runtime", {})
    res["runtime"]["text_count"] = len(spec.get("texts") or [])
    res["runtime"]["evidence_count"] = len(ev_list)
    res["runtime"]["merged_at"] = now_iso()

    # 自动补齐产物清单（若模型未显式写入），减少人工遗漏面：
    # editable/primary 指向 result.json 同目录的 figure.svg；export 取自 export_records。
    out_dir = os.path.dirname(os.path.abspath(result_path))
    svg_rel = "figure.svg"
    svg_abs = os.path.join(out_dir, svg_rel)
    if os.path.exists(svg_abs):
        if not res.get("editable_source_files"):
            res["editable_source_files"] = [{
                "path": svg_rel, "kind": "svg", "layers": True,
                "editable_text": True, "note": "原位改字生成的编辑源",
            }]
        if not res.get("primary_outputs"):
            res["primary_outputs"] = [{"path": svg_rel, "kind": "svg"}]
    if not res.get("export_files"):
        rec_path = os.path.join(work_dir, "export_records.json") if work_dir else ""
        records = load_json(rec_path).get("records") if rec_path else []
        if isinstance(records, list) and records:
            res["export_files"] = records

    # 状态判定：有证据、有可编辑源文件且无阻断错误 → complete；否则 partial
    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map(%d) / provenance(%d)" % (
            len(ev_list), len(provenance)),
    })
    has_editable = any(
        isinstance(x, dict) and x.get("path") for x in res.get("editable_source_files") or [])
    if ev_list and has_editable and res.get("status") != "failed":
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------- #
# 主流程包装
# --------------------------------------------------------------------------- #

def run_pipeline(input_dir, out_dir, work_dir, started_at=None):
    """一次性跑通 scaffold -> extract -> prepare（供 selftest 与应急全自动使用）。"""
    for d in (out_dir, work_dir):
        os.makedirs(d, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    res = make_skeleton(summary, started_at or now_iso())
    for w in warnings:
        res["uncertainty"].append({"item": "input", "reason": w,
                                   "impact": "输入不完整", "mitigation": "补足输入后重跑"})
    save_json(os.path.join(out_dir, "result.json"), res)

    report = {"case": summary, "materials": [], "warnings": warnings, "pdf_index": {}}
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        item = {"path": m, "rel": os.path.basename(m), "bytes": os.path.getsize(m)}
        if ext == ".pdf":
            index, note = extract_pdf_text(m, work_dir)
            item["pdf"] = {"pages": list(index.keys()), "note": note}
            if not index:
                item["pdf"]["no_text_layer"] = True
        report["materials"].append(item)
    save_json(os.path.join(work_dir, "extraction_report.json"), report)

    inventory = build_inventory(materials, work_dir)
    save_json(os.path.join(work_dir, "text_inventory.json"), inventory)
    spec = build_spec_template(inventory, summary["case_id"])
    save_json(os.path.join(work_dir, "figure_spec.json"), spec)
    return res, report, inventory, spec
