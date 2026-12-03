#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 「科研绘图·文字修正与中英双语排版」Skill 的核心实现。

只依赖 Python 标准库；外部矢量渲染器（rsvg-convert / inkscape / cairosvg）经
subprocess 按序探测调用，缺省时不伪造导出件，只做诚实降级。所有路径用 os.path
拼接，兼容 Linux 评测机（/input、/app/output、/app/work）与 Windows 本地自检。

设计取舍（相对通用图稿包的差异点）：
  1. 契约优先：从 case.json 动态抽取 output_contract，result.json 只按契约键 +
     标准键（status/sources/uncertainty/change_log/runtime）回填，不删未知键。
  2. 双语文字模型：每个文字元素带 original_text / corrected_text / translation /
     bilingual_mode，渲染器据此做确定性排版，不靠人工拼 SVG 字符串。
  3. change_log 为一等字段：每个阶段操作都追加带时间戳的记录。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SIZE_LIMIT = 2 * 1024 * 1024
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

STATUS_OK = {"complete", "partial", "failed", "ok", "insufficient_evidence", "input_error"}

DEFAULT_FIELDS = [
    "case_id", "status", "primary_outputs",
    "editable_source", "editable_source_files",
    "export_artifact", "export_files",
    "content_map", "provenance", "evidence_map",
    "compliance_checks", "exceptions",
    "sources", "uncertainty", "pending_human",
    "errors", "degradations", "change_log", "runtime",
]

ARRAY_FIELDS = {
    "primary_outputs", "editable_source_files", "export_files", "provenance",
    "evidence_map", "compliance_checks", "exceptions", "sources", "uncertainty",
    "pending_human", "errors", "degradations", "change_log",
}
OBJ_FIELDS = {"editable_source", "export_artifact", "content_map", "runtime"}
STR_FIELDS = {"case_id", "status"}

MATERIAL_EXTS = {
    ".svg", ".png", ".jpg", ".jpeg", ".pdf", ".txt", ".md",
    ".csv", ".tsv", ".json", ".tif", ".tiff", ".webp",
}

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
UNIT_HINT_RE = re.compile(
    r"[µμmMnM]|%|°|℃|℉|mol|g/L|mg|ug|mmol|cm|mm|nm|min|h\b|s\b|pH|10[-−]?\d+",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- #
# 基础 I/O 与容错
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text_safe(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return ""
    return ""


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    try:
        if os.path.getsize(path) > SIZE_LIMIT:
            return None
    except OSError:
        return None
    text = read_text_safe(path)
    if not text.strip():
        return None
    for candidate in (text, re.sub(r"^\ufeff", "", text)):
        try:
            return json.loads(candidate)
        except Exception:
            continue
    return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def append_change_log(obj, action, detail):
    log = obj.setdefault("change_log", [])
    if not isinstance(log, list):
        log = []
        obj["change_log"] = log
    log.append({"time": now_iso(), "action": action, "detail": detail})
    return obj


# --------------------------------------------------------------------------- #
# 输入发现与输出契约
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.exists(case_path):
        case_path = _find_any(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(task_path):
        task_path = _find_any(input_dir, "task.md")
    materials = []
    if os.path.isdir(input_dir):
        for root, _dirs, files in os.walk(input_dir):
            for f in files:
                if f in ("case.json", "task.md"):
                    continue
                ext = os.path.splitext(f)[1].lower()
                if ext in MATERIAL_EXTS:
                    p = os.path.join(root, f)
                    try:
                        if os.path.getsize(p) <= SIZE_LIMIT:
                            materials.append(p)
                    except OSError:
                        continue
    return case_path, task_path, materials


def _find_any(base, name):
    if not os.path.isdir(base):
        return os.path.join(base, name)
    for root, _dirs, files in os.walk(base):
        if name in files:
            return os.path.join(root, name)
    return os.path.join(base, name)


def parse_case(case_path):
    warnings = []
    case_id = "unknown"
    contract_raw = None
    if case_path and os.path.exists(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            case_id = (data.get("case_id") or data.get("id")
                       or data.get("caseId") or data.get("caseID") or "unknown")
            for key in ("output_contract", "outputContract", "contract",
                        "result_schema", "output_schema", "output", "deliverables"):
                if key in data:
                    contract_raw = data[key]
                    break
            if contract_raw is None and isinstance(data.get("task"), dict):
                for key in ("output_contract", "outputContract", "contract",
                            "result_schema", "output_schema", "output", "deliverables"):
                    if key in data["task"]:
                        contract_raw = data["task"][key]
                        break
        else:
            warnings.append("case.json 顶层不是对象，按默认契约处理")
    return case_id, contract_raw, warnings


def infer_default(field, schema):
    if schema is None:
        schema = {}
    if isinstance(schema, dict):
        stype = str(schema.get("type", "")).lower()
        sdesc = json.dumps(schema, ensure_ascii=False).lower()
    else:
        stype = ""
        sdesc = str(schema).lower()
    if (field in ARRAY_FIELDS or "array" in stype or "list" in stype
            or "列表" in sdesc or "数组" in sdesc):
        return []
    if (field in OBJ_FIELDS or "object" in stype or "对象" in sdesc
            or "map" in stype or "结构" in sdesc):
        return {}
    if field in STR_FIELDS or "string" in stype:
        return ""
    return None


def normalize_contract(raw):
    """把 case.json 中的 output_contract 归一化为 (fields, meta, source_kind)。

    支持 dict（键即字段）、dict.fields 列表、字段名列表、dict 列表（name/key）、
    逗号/换行分隔字符串；找不到契约时回退到图形赛道常用字段全集。
    """
    meta = {}
    if isinstance(raw, dict):
        if isinstance(raw.get("fields"), (list, tuple)):
            raw = raw["fields"]
        else:
            fields = list(raw.keys())
            for f in fields:
                meta[f] = {"schema": raw.get(f), "default": infer_default(f, raw.get(f))}
            return fields, meta, "dict"
    if isinstance(raw, list):
        fields = []
        for item in raw:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                name = item.get("name") or item.get("key") or item.get("field")
                if name:
                    fields.append(name)
                    meta[name] = {"schema": item, "default": infer_default(name, item)}
        if fields:
            return fields, meta, "list"
    if isinstance(raw, str):
        fields = [s.strip() for s in re.split(r"[,\n;]+", raw) if s.strip()]
        if fields:
            return fields, meta, "string"
    fields = list(DEFAULT_FIELDS)
    for f in fields:
        meta[f] = {"schema": None, "default": infer_default(f, None)}
    return fields, meta, "default"


def make_skeleton(case_id, fields, meta, now):
    res = {}
    for f in fields:
        res[f] = (meta.get(f) or {}).get("default", None)
    res["case_id"] = case_id or "unknown"
    res["status"] = "partial"
    res.setdefault("primary_outputs", [])
    res.setdefault("editable_source_files", [])
    res.setdefault("export_files", [])
    res.setdefault("content_map", {})
    res.setdefault("evidence_map", [])
    res.setdefault("provenance", [])
    res.setdefault("compliance_checks", [])
    res.setdefault("exceptions", [])
    res.setdefault("sources", [])
    res.setdefault("uncertainty", [])
    res.setdefault("pending_human", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res["change_log"] = [
        {"time": now, "action": "scaffold", "detail": "写入 partial 骨架，按输出契约初始化字段"}
    ]
    res["runtime"] = {
        "started_at": now,
        "contract_fields": list(fields),
        "contract_source": "case.json.output_contract",
        "case_keys": [res["case_id"]],
    }
    return res


# --------------------------------------------------------------------------- #
# SVG 文本抽取
# --------------------------------------------------------------------------- #
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _q(name):
    return "{%s}%s" % (SVG_NS, name)


def _iter_text_content(el):
    return "".join(el.itertext()).strip()


def _build_parent_map(root):
    parent = {root: None}
    for p in root.iter():
        for c in p:
            parent[c] = p
    return parent


def _detect_locale(text):
    cjk = len(CJK_RE.findall(text))
    ascii_letters = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    if cjk > ascii_letters:
        return "zh"
    if ascii_letters > cjk:
        return "en"
    return "mixed" if (cjk and ascii_letters) else "unknown"


def _guess_text_type(content, layer):
    low = (layer or "").lower()
    if "title" in low or "标题" in content:
        return "title"
    if "legend" in low or "图例" in content:
        return "legend_item"
    if "axis" in low or "tick" in low or "axis" in content.lower() or UNIT_HINT_RE.search(content):
        return "tick_label"
    if "caption" in low or "fig" in low or "图注" in content:
        return "caption"
    return "annotation"


def extract_svg_text(svg_path):
    """抽取 SVG 中所有 <text> 元素，返回 (items, info)。"""
    info = {}
    try:
        tree = ET.parse(svg_path)
    except Exception as exc:
        info["error"] = str(exc)
        return [], info
    root = tree.getroot()
    parent_map = _build_parent_map(root)
    items = []
    idx = 0
    for el in root.iter():
        if _local(el.tag) != "text":
            continue
        content = _iter_text_content(el)
        if not content:
            continue
        layer = ""
        p = parent_map.get(el)
        while p is not None:
            if _local(p.tag) == "g" and p.get("id"):
                layer = p.get("id")
                break
            p = parent_map.get(p)
        items.append({
            "id": el.get("id") or "text-%03d" % idx,
            "type": _guess_text_type(content, layer),
            "original_text": content,
            "x": el.get("x"),
            "y": el.get("y"),
            "font_size": el.get("font-size"),
            "fill": el.get("fill"),
            "font_style": el.get("font-style"),
            "font_family": el.get("font-family"),
            "transform": el.get("transform"),
            "layer": layer,
            "locale": _detect_locale(content),
        })
        idx += 1
    info["count"] = len(items)
    return items, info


def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    root = tree.getroot()
    texts = [e for e in root.iter() if _local(e.tag) == "text"]
    groups = [e for e in root.iter() if _local(e.tag) == "g" and e.get("id")]
    editable = any(_iter_text_content(e) for e in texts)
    try:
        size = os.path.getsize(svg_path)
    except OSError:
        size = 0
    return {
        "ok": True,
        "width": root.get("width"),
        "height": root.get("height"),
        "text_count": len(texts),
        "layer_count": len(groups),
        "editable_text": editable,
        "bytes": size,
    }


def png_size(path):
    try:
        with open(path, "rb") as fh:
            data = fh.read(26)
        if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
            w = int.from_bytes(data[16:20], "big")
            h = int.from_bytes(data[20:24], "big")
            return w, h
    except OSError:
        pass
    return None, None


def new_svg_from_raster(raster_path, out_path, width=None, height=None):
    """位图输入时生成可编辑 SVG 骨架：内嵌位图 + 空 text-overlay 图层。"""
    w, h = width, height
    if w is None or h is None:
        w, h = png_size(raster_path)
    w = w or 1000
    h = h or 700
    rel = os.path.basename(raster_path)
    svg = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="%s" height="%s" viewBox="0 0 %s %s">\n'
        '  <image xlink:href="%s" x="0" y="0" width="%s" height="%s" '
        'preserveAspectRatio="xMidYMid meet"/>\n'
        '  <g id="text-overlay"></g>\n'
        '</svg>\n' % (w, h, w, h, rel, w, h)
    )
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(svg)
    return out_path


# --------------------------------------------------------------------------- #
# 双语排版应用（plan.json -> 可编辑 SVG）
# --------------------------------------------------------------------------- #
def _find_text_el(text_els, ch):
    tid = ch.get("id")
    if tid:
        for e in text_els:
            if e.get("id") == tid:
                return e
    orig = ch.get("original_text")
    if orig is not None:
        for e in text_els:
            if _iter_text_content(e) == orig:
                return e
    return None


def _apply_change(el, ch):
    corrected = ch.get("corrected_text")
    if corrected is None:
        corrected = ch.get("original_text") or ""
    segs = ch.get("segments")
    if not segs:
        segs = [{"text": corrected, "style": ch.get("style", "normal")}]
    segs = [dict(s) for s in segs]
    tr = ch.get("translation")
    mode = ch.get("bilingual_mode", "line_below")
    if tr and mode in ("inline", "bracket"):
        ttext = tr.get("text", "")
        if mode == "inline":
            segs[-1]["text"] = segs[-1].get("text", "") + " / " + ttext
        else:
            segs[-1]["text"] = segs[-1].get("text", "") + " (%s)" % ttext

    for c in list(el):
        el.remove(c)
    base_x = el.get("x")
    base_y = el.get("y")
    for i, seg in enumerate(segs):
        t = ET.SubElement(el, _q("tspan"))
        if base_x is not None:
            t.set("x", str(base_x))
        if i == 0 and base_y is not None:
            t.set("y", str(base_y))
        style = seg.get("style", "normal")
        if style == "sub":
            t.set("baseline-shift", "sub")
            t.set("font-size", seg.get("font_size", "0.7em"))
        elif style == "sup":
            t.set("baseline-shift", "super")
            t.set("font-size", seg.get("font_size", "0.7em"))
        if style == "italic" or seg.get("italic"):
            t.set("font-style", "italic")
        if seg.get("fill"):
            t.set("fill", seg["fill"])
        t.text = seg.get("text", "")

    if tr and mode in ("line_below", "line_above"):
        t = ET.SubElement(el, _q("tspan"))
        if base_x is not None:
            t.set("x", str(base_x))
        t.set("dy", "-1.15em" if mode == "line_above" else "1.15em")
        ratio = ch.get("font_size_ratio", 0.78)
        t.set("font-size", "%gem" % (ratio * 100))
        t.set("fill", ch.get("translation_fill", "#444444"))
        if tr.get("lang") == "zh":
            t.set("font-family", "Noto Sans CJK SC, Source Han Sans SC, "
                  "WenQuanYi Micro Hei, Microsoft YaHei, sans-serif")
        t.text = tr.get("text", "")

    el.set("data-evidence-id", str(ch.get("evidence_id", "")))
    el.set("data-source-ref", str(ch.get("source_ref", "")))
    el.set("data-locale", str(ch.get("locale", "")))
    el.set("data-original", str(ch.get("original_text", "")))


def apply_text_plan(svg_path, plan, out_path):
    if not os.path.exists(svg_path):
        return [], ["SVG 不存在: %s" % svg_path], {"error": "missing_svg"}
    try:
        tree = ET.parse(svg_path)
    except Exception as exc:
        return [], [str(exc)], {"error": str(exc)}
    root = tree.getroot()
    text_els = [e for e in root.iter() if _local(e.tag) == "text"]
    changes = plan.get("text_changes", []) if isinstance(plan, dict) else []
    applied, missing = [], []
    for ch in changes:
        el = _find_text_el(text_els, ch)
        if el is None:
            missing.append(ch.get("id") or ch.get("original_text"))
            continue
        _apply_change(el, ch)
        applied.append(ch.get("id") or ch.get("original_text"))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)
    inv = svg_inventory(out_path)
    return applied, missing, inv


# --------------------------------------------------------------------------- #
# 导出（真实 PNG / PDF，缺工具则诚实降级）
# --------------------------------------------------------------------------- #
def _detect_renderers():
    out = []
    for name in ("rsvg-convert", "inkscape"):
        if shutil.which(name):
            out.append(name)
    return out


def _run(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout)
        return r.returncode == 0
    except Exception:
        return False


def _try_cairosvg(svg_path, out_dir, base):
    try:
        import cairosvg  # noqa: F401
        png_path = os.path.join(out_dir, base + ".png")
        pdf_path = os.path.join(out_dir, base + ".pdf")
        cairosvg.svg2png(url=svg_path, write_to=png_path)
        cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
        return True, True
    except Exception:
        return False, False


def _artifact_record(path, fmt, ok, note=""):
    rec = {"path": os.path.basename(path), "format": fmt, "status": "ok" if ok else "failed"}
    if ok and os.path.exists(path):
        rec["bytes"] = os.path.getsize(path)
        if fmt == "png":
            w, h = png_size(path)
            rec["width_px"], rec["height_px"] = w, h
    if not ok:
        rec["reason"] = note or "无可用渲染器"
    return rec


def export_artifacts(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    records = []
    png_ok = pdf_ok = False
    for tool in _detect_renderers():
        if tool == "rsvg-convert":
            if not png_ok:
                png_ok = _run(["rsvg-convert", "-f", "png", "-o", png_path, svg_path])
            if not pdf_ok:
                pdf_ok = _run(["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path])
        elif tool == "inkscape":
            if not png_ok:
                png_ok = _run(["inkscape", svg_path, "--export-type=png",
                               "--export-filename=%s" % png_path])
            if not pdf_ok:
                pdf_ok = _run(["inkscape", svg_path, "--export-type=pdf",
                               "--export-filename=%s" % pdf_path])
        if png_ok and pdf_ok:
            break
    if not (png_ok and pdf_ok):
        c_png, c_pdf = _try_cairosvg(svg_path, out_dir, base)
        png_ok = png_ok or c_png
        pdf_ok = pdf_ok or c_pdf
    records.append(_artifact_record(png_path, "png", png_ok))
    records.append(_artifact_record(pdf_path, "pdf", pdf_ok))
    return records


def is_png(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(64)
        return head[:8] == b"\x89PNG\r\n\x1a\n" and b"IHDR" in head
    except OSError:
        return False


def is_pdf(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(1024)
        return head.startswith(b"%PDF-")
    except OSError:
        return False


def write_text_pdf(items, out_path, title="text-manifest"):
    """纯标准库生成含真实文本的合法 PDF（文本清单），用于无渲染器时的降级。"""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = ["BT /F1 11 Tf 40 790 Td (%s) Tj ET" % esc(title)]
    y = 760
    for it in items:
        if y < 40:
            break
        label = "%s | %s" % (it.get("id", "?"), it.get("original_text", ""))
        label = label.encode("ascii", "replace").decode("ascii")
        content.append("BT /F1 9 Tf 40 %d Td (%s) Tj ET" % (y, esc(label)))
        y -= 16
    stream = ("\n".join(content)).encode("latin-1", "replace")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
         b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % i).encode("ascii")
        out += body + b"\nendobj\n"
    xref_pos = len(out)
    n = len(objs) + 1
    out += ("xref\n0 %d\n" % n).encode("ascii")
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += ("%010d 00000 n \n" % off).encode("ascii")
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (n, xref_pos)).encode("ascii")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(out)
    return out_path


# --------------------------------------------------------------------------- #
# 校验与合并
# --------------------------------------------------------------------------- #
def validate_result(result_path, output_dir):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], []
    if not res.get("case_id"):
        issues.append("缺 case_id")
    if res.get("status") not in STATUS_OK:
        issues.append("status 非法: %r" % res.get("status"))
    for f in (res.get("runtime") or {}).get("contract_fields") or []:
        if f not in res:
            issues.append("缺契约字段: %s" % f)
    for o in res.get("primary_outputs") or []:
        p = o.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            issues.append("主产物缺失: %s" % p)
    for src in res.get("editable_source_files") or []:
        p = src.get("path")
        if not p:
            continue
        full = os.path.join(output_dir, p)
        if not os.path.exists(full):
            issues.append("可编辑源缺失: %s" % p)
        elif p.endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("ok"):
                issues.append("SVG 不可解析: %s (%s)" % (p, inv.get("error")))
    for ex in res.get("export_files") or []:
        p = ex.get("path")
        if not p:
            continue
        full = os.path.join(output_dir, p)
        if ex.get("status") == "failed":
            # 诚实降级：导出失败已在 export_files 记录，属 degradation 而非致命错误
            warnings.append("导出件降级（未产出）: %s (%s)" % (p, ex.get("reason", "")))
            continue
        if not os.path.exists(full):
            issues.append("导出件缺失: %s" % p)
            continue
        fmt = str(ex.get("format", "")).lower()
        if fmt == "png" and not is_png(full):
            issues.append("PNG 签名非法: %s" % p)
        if fmt == "pdf" and not is_pdf(full):
            issues.append("PDF 签名非法: %s" % p)
    if not res.get("change_log"):
        warnings.append("change_log 为空")
    for ev in res.get("evidence_map") or []:
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("evidence_map 缺 locator/quote: %s" % ev.get("id", "?"))
    return issues, warnings


def finalize_result(result_path, work_dir, svg_name="figure.svg"):
    """回填主产物/可编辑源/导出件/来源，并按导出结果诚实置 status。"""
    res = load_json(result_path) or {}
    recs = load_json(os.path.join(work_dir, "export_records.json")) or {}
    export_files = recs.get("records", [])
    res["primary_outputs"] = [{"path": svg_name, "kind": "svg"}]
    res["editable_source_files"] = [{"path": svg_name, "kind": "svg",
                                     "layers": True, "editable_text": True}]
    res["export_files"] = export_files
    rep = load_json(os.path.join(work_dir, "extraction_report.json")) or {}
    sources = []
    for m in rep.get("materials", []):
        p = m.get("path", "")
        sources.append({
            "ref": m.get("rel") or os.path.basename(p),
            "path": p,
            "used_for": "文字修正与中英双语排版",
        })
    if sources:
        res["sources"] = sources
    ok_exports = bool(export_files) and all(r.get("status") == "ok" for r in export_files)
    if ok_exports and not res.get("pending_human"):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    append_change_log(res, "finalize",
                      "回填主产物/可编辑源/导出件，置状态 %s" % res["status"])
    save_json(result_path, res)
    return res


def merge_plan(result_path, plan_path, evidence_path):
    res = load_json(result_path) or {}
    plan = load_json(plan_path) or {}
    evmap = load_json(evidence_path) or []
    changes = plan.get("text_changes", []) if isinstance(plan, dict) else []
    cm = res.get("content_map")
    if not isinstance(cm, dict):
        cm = {}
        res["content_map"] = cm
    cm["text_elements"] = changes
    cm["summary"] = {
        "total": len(changes),
        "corrected": sum(1 for c in changes
                         if (c.get("correction") or {}).get("kind") not in (None, "none")),
        "bilingual": sum(1 for c in changes if c.get("translation")),
    }
    prov = res.setdefault("provenance", [])
    if not isinstance(prov, list):
        prov = []
        res["provenance"] = prov
    for c in changes:
        prov.append({
            "element": c.get("id") or c.get("original_text"),
            "kind": "text",
            "evidence_id": c.get("evidence_id"),
            "source_ref": c.get("source_ref"),
            "mapping": "original=%r -> final=%r" % (
                c.get("original_text"), c.get("corrected_text") or c.get("original_text")),
            "version": "v1",
            "confirmed": True,
        })
    res["evidence_map"] = evmap
    append_change_log(res, "merge",
                      "合并 %d 条文字变更与 %d 条证据" % (len(changes), len(evmap)))
    save_json(result_path, res)
    return res
