#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-text-bilingual 的确定性实现层。

设计目标：
  * 只用 Python 标准库（外部渲染器经 subprocess 调用，缺失时如实降级）。
  * 同输入、同环境两次运行，产物字节一致（sort_keys、固定顺序、固定小数）。
  * 每个图元/文字结论都能通过 locator + 逐字 quote 指回来源。

本模块只负责「可确定、可复核」的机械操作：发现输入、抽取文字、按 text_plan
应用修正/双语排版、导出、校验、合并。术语判断与翻译质量由调用本 Skill 的
模型完成，并把决定写进 text_plan.json（可编辑、可重跑）。
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"

LIST_KEYS = {
    "sources", "uncertainty", "pending_human", "errors", "degradations",
    "change_log", "provenance", "evidence_map", "editable_source_files",
    "export_files", "primary_outputs", "files", "artifacts", "limitations",
    "warnings",
}

MAX_INPUT_BYTES = 2 * 1024 * 1024  # 2MB，单材料超限跳过并记录


# --------------------------------------------------------------------------
# 时间与 IO
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_json(path):
    """鲁棒读 JSON：容忍 BOM / 坏编码，失败返回 None 而不是抛异常。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None


def save_json(path, obj):
    """稳定序列化：sort_keys 保证同一 obj 两次写出字节一致。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def read_text(path, limit=200_000):
    """文本文件：utf-8-sig 优先，失败退回 gb18030/latin-1。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)[:limit]
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")[:limit]


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def safe_float(s):
    if not s:
        return float("inf")
    m = re.match(r"^\s*(-?[\d.]+)", str(s))
    if not m:
        return float("inf")
    try:
        return float(m.group(1))
    except ValueError:
        return float("inf")


def _local_name(tag):
    return tag.split("}")[-1] if "}" in tag else tag


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------

def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(case_path):
        case_path = None
    if not os.path.isfile(task_path):
        task_path = None
    materials = []
    warnings = []
    exts = {".svg", ".pdf", ".png", ".jpg", ".jpeg", ".json", ".md", ".txt",
            ".csv", ".tsv", ".xlsx"}
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        # 不把自身输出目录当材料
        dirs[:] = [d for d in dirs if os.path.basename(d) not in ("output", "work")]
        for fn in sorted(files):
            if fn in ("case.json", "task.md", "result.json"):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in exts:
                continue
            p = os.path.join(root, fn)
            try:
                if os.path.getsize(p) <= MAX_INPUT_BYTES:
                    materials.append(p)
                else:
                    warnings.append("skip oversized file: %s" % p)
            except OSError:
                warnings.append("unreadable file: %s" % p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [], "output_contract": {},
               "task_title": "", "materials_hint": []}
    case = None
    if case_path and os.path.isfile(case_path):
        case = load_json(case_path)
    if isinstance(case, dict):
        for k in ("case_id", "id", "caseId", "challenge_id"):
            v = case.get(k)
            if v:
                summary["case_id"] = str(v)
                break
        summary["case_keys"] = sorted(k for k in case if isinstance(k, str))
        summary["output_contract"] = case.get("output_contract") or {}
        for k in ("materials", "files", "inputs", "paths", "figure_files"):
            v = case.get(k)
            if isinstance(v, list):
                summary["materials_hint"] += [str(x) for x in v]
            elif isinstance(v, str):
                summary["materials_hint"].append(v)
    if task_path and os.path.isfile(task_path):
        txt = read_text(task_path)
        for line in txt.splitlines():
            s = line.strip().lstrip("#").strip()
            if s:
                summary["task_title"] = s[:160]
                break
    return summary


def output_contract_keys(oc):
    keys = []
    if isinstance(oc, dict):
        if isinstance(oc.get("properties"), dict):
            keys = list(oc["properties"].keys())
        else:
            keys = list(oc.keys())
        if isinstance(oc.get("required"), list):
            for k in oc["required"]:
                if k not in keys:
                    keys.append(k)
    return keys


def contract_default(key, oc):
    val = oc.get(key) if isinstance(oc, dict) else None
    if isinstance(val, dict):
        t = val.get("type")
        if t == "array":
            return []
        if t == "object":
            return {}
        if "default" in val:
            return val["default"]
    elif isinstance(val, str):
        if "array" in val:
            return []
        if "object" in val:
            return {}
    if key == "runtime":
        return {}
    if key in LIST_KEYS or key.endswith("_files") or key.endswith("_map") or key.endswith("_log"):
        return []
    return None


def canonical_result():
    return {
        "case_id": "unknown",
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
        "change_log": [],
        "runtime": {"started_at": None, "finished_at": None, "case_keys": [],
                    "task_title": "", "determinism_key": None},
    }


def make_skeleton(summary, now):
    res = canonical_result()
    res["case_id"] = summary.get("case_id", "unknown")
    res["status"] = "partial"
    res["runtime"]["started_at"] = now
    res["runtime"]["case_keys"] = summary.get("case_keys", [])
    res["runtime"]["task_title"] = summary.get("task_title", "")
    oc = summary.get("output_contract") or {}
    for k in output_contract_keys(oc):
        if k not in res:
            res[k] = contract_default(k, oc)
    return res


# --------------------------------------------------------------------------
# 文字抽取
# --------------------------------------------------------------------------

def _text_content(el):
    parts = []
    if el.text:
        parts.append(el.text)
    for child in el:
        if child.text:
            parts.append(child.text)
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _infer_kind(eid, text):
    s = ("%s %s" % (eid or "", text or "")).lower()
    if any(w in s for w in ("axis", "xlabel", "ylabel", "x_label", "y_label", "坐标")):
        return "axis_label"
    if any(w in s for w in ("legend", "图例")):
        return "legend_entry"
    if any(w in s for w in ("title", "标题")):
        return "title"
    if any(w in s for w in ("caption", "fig", "图注", "说明")):
        return "caption"
    if any(w in s for w in ("tick", "刻度")):
        return "tick"
    if re.fullmatch(r"[-+0-9.,% ]+", (text or "").strip()):
        return "tick_value"
    return "annotation"


def extract_svg_texts(svg_path):
    """抽取 SVG 中全部 <text>，按 (y, x, 文档序) 稳定排序。"""
    try:
        tree = ET.parse(svg_path)
    except ET.ParseError as e:
        return [], "SVG 解析失败: %s" % e
    root = tree.getroot()
    texts = []
    order = 0
    for el in root.iter():
        if _local_name(el.tag) != "text":
            continue
        order += 1
        content = _text_content(el).strip()
        if not content:
            continue
        texts.append({
            "svg_id": el.get("id") or "_auto_text_%03d" % order,
            "order": order,
            "x": el.get("x"),
            "y": el.get("y"),
            "text": content,
            "kind": _infer_kind(el.get("id"), content),
        })
    texts.sort(key=lambda t: (safe_float(t["y"]), safe_float(t["x"]), t["order"]))
    return texts, None


def extract_pdf_texts(pdf_path):
    exe = shutil.which("pdftotext")
    if not exe:
        return [], "未找到 pdftotext，PDF 需 OCR 或人工复核"
    try:
        r = subprocess.run([exe, "-layout", pdf_path, "-"],
                           capture_output=True, text=True, timeout=90)
        pages = [p for p in (r.stdout or "").split("\f") if p.strip()]
        return [{"page": i + 1, "text": p} for i, p in enumerate(pages)], None
    except (OSError, subprocess.TimeoutExpired) as e:
        return [], "pdftotext 失败: %s" % e


# --------------------------------------------------------------------------
# 渲染：把 text_plan 应用到 SVG / 栅格底图
# --------------------------------------------------------------------------

def resolve_source(src, spec_path, input_dir):
    if not src:
        return None
    if os.path.isabs(src):
        return src if os.path.isfile(src) else None
    cands = []
    if spec_path:
        cands.append(os.path.join(os.path.dirname(os.path.abspath(spec_path)), src))
    if input_dir:
        cands.append(os.path.join(input_dir, src))
    cands.append(os.path.abspath(src))
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def _effective_font_size(el):
    for v in (el.get("font-size"),):
        if v:
            m = re.search(r"([\d.]+)", v)
            if m:
                return float(m.group(1))
    style = el.get("style") or ""
    m = re.search(r"font-size\s*:\s*([\d.]+)\s*px", style)
    if m:
        return float(m.group(1))
    return 12.0


def _stamp_provenance(el, item):
    if item.get("evidence_id"):
        el.set("data-evidence-id", str(item["evidence_id"]))
    src = item.get("source_ref")
    if src:
        el.set("data-source-ref", str(src))
    original = item.get("original") or _text_content(el)
    el.set("data-original", original)


def _set_single(el, text):
    for c in list(el):
        el.remove(c)
    el.text = text


def _set_two_lines(el, first, second, fs, scale, secondary_fill=None):
    for c in list(el):
        el.remove(c)
    el.text = None
    x = el.get("x")
    line_h = fs * 1.25
    t1 = ET.SubElement(el, "tspan")
    if x is not None:
        t1.set("x", x)
    t1.text = first
    t2 = ET.SubElement(el, "tspan")
    if x is not None:
        t2.set("x", x)
    t2.set("dy", "%.2f" % line_h)
    t2.set("font-size", "%.1f" % max(fs * scale, 8.0))
    if secondary_fill:
        t2.set("fill", secondary_fill)
    t2.text = second


def _find_text_by_content(root, text):
    if not text:
        return None
    for el in root.iter():
        if _local_name(el.tag) == "text":
            c = _text_content(el)
            if c == text or c.strip() == str(text).strip():
                return el
    return None


def _apply_text_plan(root, spec):
    mode = spec.get("mode", "bilingual")
    lang_order = spec.get("language_order", "zh_first")
    scale = float(spec.get("secondary_scale", 0.82))
    secondary_fill = spec.get("secondary_fill")
    items = spec.get("items", [])
    by_id = {}
    for el in root.iter():
        if _local_name(el.tag) == "text" and el.get("id"):
            by_id[el.get("id")] = el
    applied = 0
    for item in items:
        loc = item.get("locator") or {}
        eid = loc.get("svg_id") or item.get("id")
        el = by_id.get(eid)
        if el is None:
            el = _find_text_by_content(root, item.get("original"))
        if el is None:
            continue
        primary = item.get("corrected") or item.get("original") or ""
        secondary = item.get("translated") or ""
        if item.get("keep_as_is") is True:
            primary = item.get("original") or _text_content(el)
            secondary = ""
        _stamp_provenance(el, item)
        fs = _effective_font_size(el)
        if mode == "bilingual" and secondary and secondary != primary:
            first = primary if lang_order != "en_first" else secondary
            second = secondary if lang_order != "en_first" else primary
            _set_two_lines(el, first, second, fs, scale, secondary_fill)
        elif mode in ("zh2en", "en2zh") and secondary:
            _set_single(el, secondary)
        else:
            _set_single(el, primary)
        applied += 1
    return applied


def _register_svg_ns(root):
    tag = root.tag
    if tag.startswith("{"):
        ns = tag[1:].split("}")[0]
        ET.register_namespace("", ns)
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


def _render_overlay(spec):
    canvas = spec.get("canvas") or {}
    w = int(canvas.get("width", 1600))
    h = int(canvas.get("height", 1000))
    bg = spec.get("background") or {}
    svg = ET.Element("{%s}svg" % SVG_NS, {
        "width": str(w), "height": str(h), "viewBox": "0 0 %d %d" % (w, h)})
    if bg.get("type") == "image" and bg.get("href"):
        ET.SubElement(svg, "{%s}image" % SVG_NS, {
            "x": "0", "y": "0", "width": str(w), "height": str(h),
            "href": bg["href"],
            "preserveAspectRatio": bg.get("preserveAspectRatio", "xMidYMid meet")})
    for item in spec.get("items", []):
        pos = item.get("pos") or {}
        x = pos.get("x", w / 2.0)
        y = pos.get("y", h / 2.0)
        fs = float(item.get("font_size", 16))
        el = ET.SubElement(svg, "{%s}text" % SVG_NS, {
            "x": "%.1f" % x, "y": "%.1f" % y,
            "font-size": "%.1f" % fs,
            "fill": item.get("fill", "#000000"),
            "text-anchor": item.get("anchor", "middle"),
            "font-family": item.get("font_family",
                                     "DejaVu Sans, Noto Sans CJK SC, sans-serif")})
        _stamp_provenance(el, item)
        primary = item.get("corrected") or item.get("original") or ""
        secondary = item.get("translated") or ""
        mode = spec.get("mode", "bilingual")
        if mode == "bilingual" and secondary and secondary != primary:
            _set_two_lines(el, primary, secondary, fs,
                           float(spec.get("secondary_scale", 0.82)),
                           spec.get("secondary_fill"))
        elif mode in ("zh2en", "en2zh") and secondary:
            el.text = secondary
        else:
            el.text = primary
    ET.register_namespace("", SVG_NS)
    return ET.tostring(svg, encoding="utf-8")


def render_svg(spec, out_path, input_dir=None):
    spec_path = spec if isinstance(spec, str) else None
    if isinstance(spec, str):
        spec = load_json(spec) or {}
    if not isinstance(spec, dict):
        raise ValueError("spec 不可解析")
    src_kind = spec.get("source_figure_kind") or ""
    src = spec.get("source_figure") or spec.get("source")
    if not src_kind:
        if src and str(src).lower().endswith(".svg"):
            src_kind = "svg"
        elif spec.get("background"):
            src_kind = "overlay"
    data = None
    if src_kind == "svg" and src:
        resolved = resolve_source(src, spec_path, input_dir)
        if not resolved:
            raise ValueError("源 SVG 不存在: %s" % src)
        tree = ET.parse(resolved)
        root = tree.getroot()
        applied = _apply_text_plan(root, spec)
        _register_svg_ns(root)
        body = ET.tostring(root, encoding="utf-8")
        data = b'<?xml version="1.0" encoding="UTF-8"?>\n' + body
        note = "applied=%d" % applied
    elif spec.get("background"):
        data = _render_overlay(spec)
        note = "overlay"
    else:
        raise ValueError("spec 缺少 source_figure(svg) 或 background(overlay)")
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(data)
    return note


def svg_inventory(path):
    try:
        tree = ET.parse(path)
    except ET.ParseError as e:
        return {"ok": False, "error": str(e)}
    root = tree.getroot()
    counts = {"svg": 1}
    ids = []
    for el in root.iter():
        ln = _local_name(el.tag)
        counts[ln] = counts.get(ln, 0) + 1
        if ln == "text" and el.get("id"):
            ids.append(el.get("id"))
    return {"ok": True, "elements": counts, "text_count": counts.get("text", 0),
            "text_ids": ids, "root_tag": root.tag}


# --------------------------------------------------------------------------
# 导出（仅通过外部渲染器，缺失如实标注）
# --------------------------------------------------------------------------

def _parse_dim(s):
    if not s:
        return None
    m = re.match(r"^\s*([\d.]+)\s*([a-z%]*)\s*$", str(s))
    if not m:
        return None
    v = float(m.group(1))
    u = m.group(2).lower()
    mult = {"": 1, "px": 1, "pt": 96 / 72, "pc": 16, "in": 96,
            "mm": 96 / 25.4, "cm": 96 / 2.54}.get(u, 1)
    return v * mult


def svg_dims(path):
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return 1600, 1000
    w = _parse_dim(root.get("width"))
    h = _parse_dim(root.get("height"))
    if w and h:
        return int(round(w)), int(round(h))
    vb = (root.get("viewBox") or "").replace(",", " ").split()
    if len(vb) >= 4:
        try:
            return int(round(float(vb[2]))), int(round(float(vb[3])))
        except ValueError:
            pass
    return 1600, 1000


def detect_renderer():
    for name in ("rsvg-convert", "inkscape", "magick", "convert", "cairosvg"):
        if shutil.which(name):
            return name
    return None


def _run_ok(cmd, outfile, timeout=180):
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=timeout)
        return r.returncode == 0 and os.path.isfile(outfile)
    except (OSError, subprocess.TimeoutExpired):
        return False


def rasterize_png(svg, png, w, h, tool):
    if tool == "rsvg-convert":
        cmd = ["rsvg-convert", "-w", str(w), "-h", str(h), "-o", png, svg]
    elif tool == "inkscape":
        cmd = ["inkscape", svg, "--export-filename=" + png,
               "--export-width=" + str(w), "--export-height=" + str(h)]
    elif tool == "magick":
        cmd = ["magick", "-density", "150", "-background", "white", svg, png]
    elif tool == "convert":
        cmd = ["convert", "-density", "150", "-background", "white", svg, png]
    elif tool == "cairosvg":
        cmd = ["cairosvg", svg, "-o", png,
               "--output-width", str(w), "--output-height", str(h)]
    else:
        return False
    return _run_ok(cmd, png)


def vectorize_pdf(svg, pdf, tool):
    if tool == "rsvg-convert":
        cmd = ["rsvg-convert", "-f", "pdf", "-o", pdf, svg]
    elif tool == "inkscape":
        cmd = ["inkscape", svg, "--export-filename=" + pdf, "--export-type=pdf"]
    elif tool in ("magick", "convert"):
        cmd = [tool, svg, pdf]
    elif tool == "cairosvg":
        cmd = ["cairosvg", svg, "-o", pdf]
    else:
        return False
    return _run_ok(cmd, pdf)


def export_svg(svg, out_dir, work):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    w, h = svg_dims(svg)
    tool = detect_renderer()
    records = []
    if not tool:
        records.append({"path": "figure.png", "format": "png", "width_px": w,
                        "height_px": h, "dpi": 300, "color_space": "RGB",
                        "font_check": "rasterized", "tool": None,
                        "status": "failed",
                        "reason": "未找到 SVG 渲染器（rsvg-convert/inkscape/magick/cairosvg）"})
        records.append({"path": "figure.pdf", "format": "pdf", "tool": None,
                        "status": "failed", "reason": "未找到 SVG 渲染器"})
        save_json(os.path.join(work, "export_records.json"),
                  {"svg": svg, "records": records, "time": now_iso()})
        return records
    png = os.path.join(out_dir, "figure.png")
    pdf = os.path.join(out_dir, "figure.pdf")
    ok_png = rasterize_png(svg, png, w, h, tool)
    records.append({"path": "figure.png", "format": "png", "width_px": w,
                    "height_px": h, "dpi": 300, "color_space": "RGB",
                    "font_check": "rasterized", "tool": tool,
                    "status": "complete" if ok_png else "failed",
                    "reason": None if ok_png else "渲染器执行失败"})
    ok_pdf = vectorize_pdf(svg, pdf, tool)
    records.append({"path": "figure.pdf", "format": "pdf", "tool": tool,
                    "status": "complete" if ok_pdf else "failed",
                    "reason": None if ok_pdf else "渲染器执行失败"})
    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg, "records": records, "time": now_iso()})
    return records


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------

def _check_format(fmt, path, issues, warnings):
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        issues.append("无法读取产物: %s" % path)
        return
    f = (fmt or "").lower()
    if f == "png":
        if not head.startswith(b"\x89PNG"):
            issues.append("PNG 魔数错误: %s" % path)
    elif f == "pdf":
        if not head.startswith(b"%PDF-"):
            issues.append("PDF 魔数错误: %s" % path)
    elif f in ("svg", "svg+xml"):
        try:
            ET.parse(path)
        except ET.ParseError:
            issues.append("SVG 无法解析: %s" % path)
    else:
        warnings.append("未知格式未做强校验: %s (%s)" % (path, fmt))


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是合法 JSON 对象"], []
    for key in ("case_id", "status"):
        if key not in res or res[key] in (None, ""):
            issues.append("缺少字段: %s" % key)
    for item in res.get("editable_source_files", []):
        p = item.get("path", "")
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.isfile(full):
            issues.append("可编辑源文件缺失: %s" % p)
        else:
            _check_format(item.get("format") or os.path.splitext(p)[1].lstrip("."),
                          full, issues, warnings)
    for item in res.get("export_files", []):
        if item.get("status") == "failed":
            continue
        p = item.get("path", "")
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.isfile(full):
            issues.append("导出文件缺失: %s" % p)
        else:
            _check_format(item.get("format"), full, issues, warnings)
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            issues.append("evidence_map[%d] 缺逐字 quote" % i)
    return issues, warnings


# --------------------------------------------------------------------------
# 合并与确定性
# --------------------------------------------------------------------------

def provenance_from_spec(spec):
    out = []
    for item in spec.get("items", []):
        out.append({
            "element": item.get("id") or item.get("locator", {}).get("svg_id"),
            "kind": item.get("kind", "text"),
            "evidence_id": item.get("evidence_id"),
            "source_ref": item.get("source_ref") or spec.get("source_figure"),
            "mapping": "original=%r -> corrected=%r / translated=%r" % (
                item.get("original", ""), item.get("corrected", ""),
                item.get("translated", "")),
            "version": "v1",
            "confirmed": item.get("confidence") == "confirmed" or item.get("keep_as_is") is True,
        })
    return out


def sources_from_spec(spec):
    src = spec.get("source_figure")
    out = []
    if src:
        out.append({"ref": os.path.basename(str(src)), "path": str(src),
                    "locator": "figure", "used_for": "文字修正与双语排版"})
    for bg in (spec.get("background") or {}).values() if isinstance(spec.get("background"), dict) else []:
        if isinstance(bg, str):
            out.append({"ref": os.path.basename(bg), "path": bg,
                        "locator": "raster-background", "used_for": "底图"})
    return out


def determinism_key(res, output_dir):
    def path_of(p):
        return p if os.path.isabs(p) else os.path.join(output_dir, p)
    artifacts = {}
    for item in res.get("primary_outputs", []) + res.get("editable_source_files", []):
        p = item.get("path")
        if p:
            full = path_of(p)
            if os.path.isfile(full):
                artifacts[str(p)] = sha256_file(full)
    content = {
        "case_id": res.get("case_id"),
        "status": res.get("status"),
        "evidence_map": res.get("evidence_map", []),
        "provenance": res.get("provenance", []),
        "sources": res.get("sources", []),
        "uncertainty": res.get("uncertainty", []),
        "pending_human": res.get("pending_human", []),
        "errors": res.get("errors", []),
        "degradations": res.get("degradations", []),
        "change_actions": [{"action": c.get("action"), "detail": c.get("detail")}
                           for c in res.get("change_log", [])],
        "export_files": res.get("export_files", []),
        "artifacts": artifacts,
    }
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def decide_status(res):
    if res.get("errors"):
        return "failed"
    if not res.get("editable_source_files"):
        return "partial"
    if res.get("pending_human"):
        return "partial"
    if any(x.get("status") == "complete" for x in res.get("export_files", [])):
        return "complete"
    return "partial"


def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = canonical_result()
    spec = None
    if spec_path and os.path.isfile(spec_path):
        spec = load_json(spec_path)
    evidence = None
    if evidence_path and os.path.isfile(evidence_path):
        evidence = load_json(evidence_path)
    ev_list = None
    if isinstance(evidence, dict):
        ev_list = evidence.get("evidence_map")
    elif isinstance(evidence, list):
        ev_list = evidence
    if isinstance(ev_list, list):
        res["evidence_map"] = ev_list
    if isinstance(spec, dict):
        res["provenance"] = provenance_from_spec(spec)
        srcs = sources_from_spec(spec)
        existing = {s.get("ref") for s in res.get("sources", [])}
        for s in srcs:
            if s.get("ref") not in existing:
                res.setdefault("sources", []).append(s)
    exp = load_json(os.path.join(work, "export_records.json"))
    if isinstance(exp, dict) and isinstance(exp.get("records"), list):
        res["export_files"] = exp["records"]
        svg = exp.get("svg")
        if svg and os.path.isfile(svg):
            inv = svg_inventory(svg)
            editable = [{"path": os.path.basename(svg), "format": "svg",
                         "layers": True, "editable_text": True,
                         "note": "text_count=%s" % inv.get("text_count", 0)}]
            res["editable_source_files"] = editable
            if not res.get("primary_outputs"):
                res["primary_outputs"] = [{"path": os.path.basename(svg),
                                           "kind": "svg"}]
    rend = load_json(os.path.join(work, "render_records.json"))
    if isinstance(rend, dict) and isinstance(rend.get("svg"), str) and \
            os.path.isfile(rend["svg"]) and not res.get("editable_source_files"):
        inv = rend.get("inventory") or svg_inventory(rend["svg"])
        res["editable_source_files"] = [{
            "path": os.path.basename(rend["svg"]), "format": "svg",
            "layers": True, "editable_text": True,
            "note": "text_count=%s" % inv.get("text_count", 0)}]
        res.setdefault("primary_outputs", []).append(
            {"path": os.path.basename(rend["svg"]), "kind": "svg"})
    res["status"] = decide_status(res)
    res["runtime"]["finished_at"] = now_iso()
    out_dir = os.path.dirname(os.path.abspath(result_path))
    res["runtime"]["determinism_key"] = determinism_key(res, out_dir)
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "merge",
        "detail": "evidence=%d provenance=%d" % (
            len(res.get("evidence_map", [])), len(res.get("provenance", [])))})
    save_json(result_path, res)
    return res
