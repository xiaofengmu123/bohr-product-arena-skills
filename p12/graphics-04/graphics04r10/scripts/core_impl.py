#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 「科研绘图·文字修正与中英双语排版」Skill 核心实现。

只依赖 Python 标准库；外部矢量渲染器（rsvg-convert / inkscape / cairosvg）经
subprocess 按序探测调用，缺省时不伪造位图，只做诚实降级。路径全部用 os.path
拼接，兼容 Linux 评测机（/input、/app/output、/app/work）与 Windows 本地自检。

架构差异点（相对通用「plan → render → validate」图稿包）：
  1. 规范元素寻址：extract 阶段给每个 <text> 注入稳定的 data-eid（按文档序），
     edit manifest 只按 eid 定位，杜绝 id 缺失 / 重复文本歧义。
  2. 单一事实源 text_model.json：inventory / edits / evidence / layout 集中在一个
     中间表示里，SVG 图面与 result.json（content_map / evidence_map）同源派生。
  3. 双段校验：lint（渲染前校验模型：引用可解析、quote 与源逐字命中、保护符号
     未被译改、无虚构内容）→ build → verify（渲染后校验产物与契约）。
  4. 单向幂等流水线：instrument → lint → build → export → verify → finalize，
     每步只读自己的输入、只写自己的输出、追加 change_log，重跑字节级一致。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import hashlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SIZE_LIMIT = 2 * 1024 * 1024
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
MODEL_VERSION = "2.0"

STATUS_OK = {"complete", "partial", "failed", "ok", "insufficient_evidence", "input_error"}
STATUS_TERMINAL = {"complete", "ok", "insufficient_evidence", "input_error"}

ISSUE_KINDS = {
    "none", "typo", "spelling", "unit", "subscript", "superscript", "italic",
    "gene_symbol", "naming", "consistency", "punctuation", "spacing", "term",
    "translation_quality", "missing",
}
TERM_KINDS = {"standard_term", "protected_symbol", "literal", "unit", "abbreviation"}
SEGMENT_STYLES = {"normal", "sub", "sup", "italic"}
BILINGUAL_MODES = {"line_below", "line_above", "inline", "bracket", "none"}

MATERIAL_EXTS = {
    ".svg", ".png", ".jpg", ".jpeg", ".pdf", ".txt", ".md",
    ".csv", ".tsv", ".json", ".tif", ".tiff", ".webp",
}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
NUM_RE = re.compile(r"(-?\d+(?:\.\d+)?)")

ZH_FONT = ("Noto Sans CJK SC, Source Han Sans SC, WenQuanYi Micro Hei, "
           "Microsoft YaHei, PingFang SC, sans-serif")
EN_FONT = "Arial, Helvetica, DejaVu Sans, sans-serif"

# 默认契约：本题（graphics-04 文字修正与中英双语排版）官方 list-7 产物契约 +
# 统一信封 + 本包溯源增补。case.json 的 output_contract 存在时以其为准。
DEFAULT_FIELDS = [
    "case_id", "status",
    "editable_source", "export_artifact", "content_map",
    "compliance_checks", "exceptions",
    "primary_outputs", "editable_source_files", "export_files",
    "provenance", "evidence_map",
    "sources", "uncertainty", "pending_human",
    "errors", "degradations", "change_log", "runtime",
]
ARRAY_FIELDS = {
    "content_map", "compliance_checks", "exceptions",
    "primary_outputs", "editable_source_files", "export_files",
    "provenance", "evidence_map", "sources", "uncertainty", "pending_human",
    "errors", "degradations", "change_log",
}
OBJ_FIELDS = {"editable_source", "export_artifact", "runtime"}
STR_FIELDS = {"case_id", "status"}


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
    log = obj.get("change_log")
    if not isinstance(log, list):
        log = []
        obj["change_log"] = log
    log.append({"time": now_iso(), "action": action, "detail": detail})
    return obj


def sha256_hex(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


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
    task_text = ""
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
            if isinstance(data.get("task"), dict):
                for key in ("output_contract", "outputContract", "contract",
                            "result_schema", "output_schema", "output", "deliverables"):
                    if key in data["task"]:
                        contract_raw = data["task"][key]
                        break
            task_text = (data.get("task_text") or data.get("instruction")
                         or data.get("description") or "")
            if not isinstance(task_text, str):
                task_text = ""
        else:
            warnings.append("case.json 顶层不是对象，按默认契约处理")
    return case_id, contract_raw, task_text, warnings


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
    """把 output_contract 归一化为 (fields, meta, source_kind)。

    支持 dict（键即字段）、dict.fields 列表、字段名列表、dict 列表（name/key）、
    逗号/换行分隔字符串；找不到契约时回退到本题 list-7 契约 + 信封全集。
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
    res.setdefault("editable_source", {})
    res.setdefault("export_artifact", {})
    res.setdefault("content_map", [])
    res.setdefault("compliance_checks", [])
    res.setdefault("exceptions", [])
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
    res["change_log"] = [
        {"time": now, "action": "scaffold",
         "detail": "写入 partial 骨架，按输出契约初始化字段"}
    ]
    res["runtime"] = {
        "started_at": now,
        "contract_fields": list(fields),
        "contract_source": "case.json.output_contract",
        "case_keys": [res["case_id"]],
    }
    return res


# --------------------------------------------------------------------------- #
# SVG 工具
# --------------------------------------------------------------------------- #
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _q(name):
    return "{%s}%s" % (SVG_NS, name)


def _iter_text(el):
    return "".join(el.itertext())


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


def _guess_role(content, layer):
    low = (layer or "").lower()
    if "title" in low or content.startswith("Fig") or content.startswith("图"):
        return "title"
    if "legend" in low or "图例" in content:
        return "legend_item"
    if "tick" in low or re.match(r"^[-+]?\d+(\.\d+)?\s*(%|[µμmMkK]?[a-zA-Z/²³]+)?$", content.strip()):
        return "tick_label"
    if "axis" in low:
        return "axis_label"
    if "caption" in low or "图注" in content:
        return "caption"
    return "annotation"


def _parse_num(v):
    if not v:
        return None
    m = NUM_RE.search(str(v))
    return float(m.group(1)) if m else None


def instrument_svg(svg_path):
    """解析 SVG，按文档序给每个 <text> 注入 data-eid，返回 (root, items)。"""
    try:
        tree = ET.parse(svg_path)
    except Exception as exc:
        return None, [], {"error": str(exc)}
    root = tree.getroot()
    parent_map = _build_parent_map(root)
    items = []
    idx = 0
    for el in root.iter():
        if _local(el.tag) != "text":
            continue
        content = _iter_text(el).strip()
        idx += 1
        eid = "e%04d" % idx
        el.set("data-eid", eid)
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
            "eid": eid,
            "id": el.get("id") or "",
            "role": _guess_role(content, layer),
            "original_text": content,
            "x": el.get("x"),
            "y": el.get("y"),
            "font_size": el.get("font-size"),
            "fill": el.get("fill"),
            "font_style": el.get("font-style"),
            "font_family": el.get("font-family"),
            "text_anchor": el.get("text-anchor"),
            "transform": el.get("transform"),
            "layer": layer,
            "locale": _detect_locale(content),
        })
    info = {"count": len(items), "eid_count": idx}
    return root, items, info


def write_svg(root, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    ET.ElementTree(root).write(out_path, encoding="utf-8", xml_declaration=True)


def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    root = tree.getroot()
    texts = [e for e in root.iter() if _local(e.tag) == "text"]
    groups = [e for e in root.iter() if _local(e.tag) == "g" and e.get("id")]
    eids = [e.get("data-eid") for e in texts if e.get("data-eid")]
    editable = any(_iter_text(e).strip() for e in texts)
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
        "data_eids": eids,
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


# --------------------------------------------------------------------------- #
# 中间表示 text_model.json 的生成与校验（lint）
# --------------------------------------------------------------------------- #
def make_model_template(items, source_ref, source_kind, text_layer=True):
    edits = []
    for i, it in enumerate(items):
        edits.append({
            "eid": it.get("eid") or "",
            "role": it.get("role", "annotation"),
            "locale": it.get("locale", "unknown"),
            "original_text": it.get("original_text", ""),
            "corrected_text": it.get("original_text", ""),
            "issue_kind": "none",
            "correction_note": "",
            "segments": None,
            "translation": None,
            "bilingual_mode": "line_below",
            "font_size_ratio": 0.78,
            "x": it.get("x"),
            "y": it.get("y"),
            "font_size": it.get("font_size"),
            "anchor": it.get("text_anchor", "start"),
            "fill": it.get("fill"),
            "evidence": {
                "id": "ev-%03d" % (i + 1),
                "locator": ("%s#%s" % (source_ref, it.get("eid"))) if it.get("eid") else source_ref,
                "quote": it.get("original_text", ""),
                "basis": "text" if text_layer else "ocr",
            },
        })
    model = {
        "model_version": MODEL_VERSION,
        "source_ref": source_ref,
        "source_kind": source_kind,
        "text_layer": text_layer,
        "layout": {
            "font_size_ratio": 0.78,
            "translation_fill": "#444444",
            "zh_font_family": ZH_FONT,
            "en_font_family": EN_FONT,
        },
        "protected_symbols": [],
        "edits": edits,
    }
    return model


def _norm(s):
    return re.sub(r"\s+", "", s or "")


def validate_model(model, inventory):
    """lint：渲染前校验中间表示。返回 (errors, warnings)。"""
    errors, warnings = [], []
    if not isinstance(model, dict):
        return ["text_model.json 不是对象"], []
    edits = model.get("edits")
    if not isinstance(edits, list):
        return ["text_model.json 缺 edits 数组"], []
    inv_by_eid = {it.get("eid"): it for it in (inventory or [])}
    kind = model.get("source_kind", "svg")
    seen_ids = set()
    for i, ed in enumerate(edits):
        tag = "edits[%d]" % i
        eid = ed.get("eid") or ""
        orig = ed.get("original_text") or ""
        corr = ed.get("corrected_text")
        issue = ed.get("issue_kind") or "none"
        tr = ed.get("translation")
        ev = ed.get("evidence") or {}

        if issue not in ISSUE_KINDS:
            errors.append("%s.issue_kind 非法: %r" % (tag, issue))
        if tr is not None:
            if not isinstance(tr, dict) or not tr.get("text"):
                errors.append("%s.translation 缺 text" % tag)
            elif tr.get("term_kind") not in TERM_KINDS:
                warnings.append("%s.translation.term_kind 非法: %r" % (tag, tr.get("term_kind")))

        if not ev.get("locator") or not ev.get("quote"):
            errors.append("%s.evidence 缺 locator 或 quote" % tag)
        elif kind == "svg" and ev.get("basis", "text") == "text":
            inv_item = inv_by_eid.get(eid)
            if inv_item is None:
                errors.append("%s.eid 未在清单中: %r（引用不可解析）" % (tag, eid))
            elif _norm(ev.get("quote")) != _norm(inv_item.get("original_text", "")):
                errors.append("%s.quote 与源文字不一致（源: %r，quote: %r）"
                              % (tag, inv_item.get("original_text"), ev.get("quote")))
        elif kind in ("raster", "pdf") and not eid:
            # 位图/无文本层输入：无 eid，必须有显式几何坐标
            if ed.get("x") is None or ed.get("y") is None:
                errors.append("%s 位图输入缺显式坐标 x/y" % tag)

        if issue != "none" and corr == orig and not (ed.get("segments")):
            warnings.append("%s 声明修正但 corrected 未变" % tag)

        if tr and tr.get("protected"):
            token = _norm(orig)
            if token and token not in _norm(tr.get("text", "")):
                errors.append("%s 保护符号未在译文中保留: %r" % (tag, orig))
        if eid:
            if eid in seen_ids:
                warnings.append("%s eid 重复: %r" % (tag, eid))
            seen_ids.add(eid)
    return errors, warnings


# --------------------------------------------------------------------------- #
# 渲染（build）：中间表示 → 修正 + 双语可编辑 SVG
# --------------------------------------------------------------------------- #
def _segments_of(ed, default_text):
    segs = ed.get("segments")
    if not segs:
        return [{"text": default_text, "style": "normal"}]
    return [dict(s) for s in segs]


def _emit_segments(el, segs, base_x, base_y):
    for i, seg in enumerate(segs):
        t = ET.SubElement(el, _q("tspan"))
        if base_x is not None:
            t.set("x", str(base_x))
        if i == 0 and base_y is not None:
            t.set("y", str(base_y))
        style = seg.get("style", "normal")
        if style not in SEGMENT_STYLES:
            style = "normal"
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
        t.text = seg.get("text") or ""


def _emit_translation(el, ed, model, base_x):
    tr = ed.get("translation")
    mode = ed.get("bilingual_mode", "line_below")
    if not tr or not tr.get("text") or mode in ("none",):
        return
    layout = model.get("layout") or {}
    ratio = ed.get("font_size_ratio", layout.get("font_size_ratio", 0.78))
    if mode in ("inline", "bracket"):
        # 同一行内并列/括注：作为最后一个 tspan 追加
        t = ET.SubElement(el, _q("tspan"))
        if base_x is not None:
            t.set("x", str(base_x))
        prefix = " / " if mode == "inline" else " ("
        suffix = "" if mode == "inline" else ")"
        t.set("font-size", "%gem" % ratio)
        t.set("fill", layout.get("translation_fill", "#444444"))
        t.text = prefix + (tr.get("text") or "") + suffix
    else:
        t = ET.SubElement(el, _q("tspan"))
        if base_x is not None:
            t.set("x", str(base_x))
        t.set("dy", "-1.15em" if mode == "line_above" else "1.15em")
        t.set("font-size", "%gem" % ratio)
        t.set("fill", layout.get("translation_fill", "#444444"))
        if tr.get("lang") == "zh":
            t.set("font-family", layout.get("zh_font_family", ZH_FONT))
        else:
            t.set("font-family", layout.get("en_font_family", EN_FONT))
        t.text = tr.get("text") or ""


def _apply_edit(el, ed, model):
    orig = ed.get("original_text", "")
    corr = ed.get("corrected_text")
    issue = ed.get("issue_kind", "none")
    has_correction = (corr is not None and corr != orig) or bool(ed.get("segments"))
    base_x = el.get("x")
    base_y = el.get("y")

    if has_correction:
        default_text = corr if corr is not None else orig
        segs = _segments_of(ed, default_text)
        for c in list(el):
            el.remove(c)
        el.text = None  # 清除直接文本节点，避免「原文 + 修正」双重残留
        _emit_segments(el, segs, base_x, base_y)
    # 仅翻译不修正时，保留原 tspan（原下标/斜体不被破坏），只追加译文行
    _emit_translation(el, ed, model, base_x)

    el.set("data-evidence-id", str((ed.get("evidence") or {}).get("id", "")))
    el.set("data-source-ref", str(model.get("source_ref", "")))
    el.set("data-original", str(orig))
    el.set("data-issue-kind", str(issue))
    if ed.get("locale"):
        el.set("data-locale", str(ed.get("locale", "")))


def apply_model(svg_path, model, out_path):
    if not os.path.exists(svg_path):
        return [], ["SVG 不存在: %s" % svg_path], {"error": "missing_svg"}
    root, items, info = instrument_svg(svg_path)
    if root is None:
        return [], [info.get("error", "SVG 解析失败")], info
    text_els = [e for e in root.iter() if _local(e.tag) == "text"]
    by_eid = {e.get("data-eid"): e for e in text_els}
    edits = model.get("edits", []) if isinstance(model, dict) else []
    applied, missing = [], []
    for ed in edits:
        eid = ed.get("eid") or ""
        el = by_eid.get(eid)
        if el is None:
            missing.append(eid or ed.get("original_text"))
            continue
        _apply_edit(el, ed, model)
        applied.append(eid or ed.get("original_text"))
    write_svg(root, out_path)
    inv = svg_inventory(out_path)
    return applied, missing, inv


def build_from_raster(raster_path, model, out_svg, output_dir):
    """位图/无文本层输入：生成内嵌位图 + text-overlay 的可编辑 SVG，并复制底图。"""
    os.makedirs(output_dir, exist_ok=True)
    w, h = png_size(raster_path)
    w = w or 1000
    h = h or 700
    base = os.path.basename(raster_path)
    dest = os.path.join(output_dir, base)
    if os.path.abspath(raster_path) != os.path.abspath(dest):
        shutil.copyfile(raster_path, dest)
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="%d" height="%d" viewBox="0 0 %d %d">' % (w, h, w, h),
        '  <g id="layer-source">',
        '    <image xlink:href="%s" x="0" y="0" width="%d" height="%d" '
        'preserveAspectRatio="xMidYMid meet"/>' % (base, w, h),
        '  </g>',
        '  <g id="text-overlay" font-family="%s">' % ZH_FONT,
    ]
    layout = (model or {}).get("layout") or {}
    edits = (model or {}).get("edits", [])
    for ed in edits:
        x = ed.get("x")
        y = ed.get("y")
        if x is None or y is None:
            continue
        text = ed.get("corrected_text") or ed.get("original_text") or ""
        segs = _segments_of(ed, text)
        anchor = ed.get("anchor", "start")
        fill = ed.get("fill") or "#000000"
        lines.append('    <text x="%s" y="%s" text-anchor="%s" fill="%s" '
                     'data-eid="%s" data-evidence-id="%s" data-original="%s">'
                     % (x, y, anchor, fill, ed.get("eid", ""),
                        (ed.get("evidence") or {}).get("id", ""),
                        ed.get("original_text", "")))
        for seg in segs:
            st = seg.get("style", "normal")
            attrs = ""
            if st == "sub":
                attrs = ' baseline-shift="sub" font-size="0.7em"'
            elif st == "sup":
                attrs = ' baseline-shift="super" font-size="0.7em"'
            elif st == "italic":
                attrs = ' font-style="italic"'
            lines.append('      <tspan%s>%s</tspan>' % (attrs, _xml_esc(seg.get("text") or "")))
        tr = ed.get("translation")
        mode = ed.get("bilingual_mode", "line_below")
        if tr and tr.get("text") and mode in ("line_below", "line_above"):
            ratio = ed.get("font_size_ratio", layout.get("font_size_ratio", 0.78))
            dy = "-1.15em" if mode == "line_above" else "1.15em"
            lines.append('      <tspan x="%s" dy="%s" font-size="%gem" fill="%s">%s</tspan>'
                         % (x, dy, ratio, layout.get("translation_fill", "#444444"),
                            _xml_esc(tr.get("text") or "")))
        lines.append('    </text>')
    lines.append('  </g>')
    lines.append('</svg>')
    with open(out_svg, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return out_svg


def _xml_esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# --------------------------------------------------------------------------- #
# 导出（真实 PNG / PDF，缺工具则诚实降级）
# --------------------------------------------------------------------------- #
def _detect_renderers():
    out = []
    for name in ("rsvg-convert", "inkscape"):
        if shutil.which(name):
            out.append(name)
    return out


def _run(cmd, timeout=180):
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


def _artifact_record(path, fmt, ok, engine="", note=""):
    rec = {"path": os.path.basename(path), "format": fmt,
           "status": "ok" if ok else "failed", "engine": engine}
    if ok and os.path.exists(path):
        rec["bytes"] = os.path.getsize(path)
        if fmt == "png":
            w, h = png_size(path)
            rec["width_px"], rec["height_px"] = w, h
    if not ok:
        rec["reason"] = note or "无可用渲染器"
    return rec


def export_artifacts(svg_path, out_dir, work_dir, svg_items=None):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    png_ok = pdf_ok = False
    png_engine = pdf_engine = ""
    for tool in _detect_renderers():
        if tool == "rsvg-convert":
            if not png_ok and _run(["rsvg-convert", "-f", "png", "-o", png_path, svg_path]):
                png_ok, png_engine = True, "rsvg-convert"
            if not pdf_ok and _run(["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path]):
                pdf_ok, pdf_engine = True, "rsvg-convert"
        elif tool == "inkscape":
            if not png_ok and _run(["inkscape", svg_path, "--export-type=png",
                                    "--export-filename=%s" % png_path]):
                png_ok, png_engine = True, "inkscape"
            if not pdf_ok and _run(["inkscape", svg_path, "--export-type=pdf",
                                    "--export-filename=%s" % pdf_path]):
                pdf_ok, pdf_engine = True, "inkscape"
        if png_ok and pdf_ok:
            break
    if not (png_ok and pdf_ok):
        c_png, c_pdf = _try_cairosvg(svg_path, out_dir, base)
        if c_png and not png_ok:
            png_ok, png_engine = True, "cairosvg"
        if c_pdf and not pdf_ok:
            pdf_ok, pdf_engine = True, "cairosvg"
    records = []
    records.append(_artifact_record(png_path, "png", png_ok, png_engine))
    records.append(_artifact_record(pdf_path, "pdf", pdf_ok, pdf_engine))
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


# --------------------------------------------------------------------------- #
# content_map / evidence_map / compliance_checks 派生（单一事实源）
# --------------------------------------------------------------------------- #
def build_content_map(model):
    edits = (model or {}).get("edits", []) if isinstance(model, dict) else []
    cmap = []
    for i, ed in enumerate(edits):
        eid = ed.get("eid") or ("t%03d" % i)
        src = {
            "source_id": model.get("source_ref", ""),
            "locator": (ed.get("evidence") or {}).get("locator", ""),
            "quote": (ed.get("evidence") or {}).get("quote", ""),
        }
        cmap.append({
            "kind": "text", "id": eid, "label": ed.get("original_text", ""),
            "role": ed.get("role", "annotation"), "source": dict(src),
        })
        issue = ed.get("issue_kind", "none")
        corr = ed.get("corrected_text")
        orig = ed.get("original_text", "")
        if issue not in (None, "none") and corr is not None and corr != orig:
            cmap.append({
                "kind": "correction", "id": "corr-" + eid, "target": eid,
                "original": orig, "corrected": corr, "issue_kind": issue,
                "note": ed.get("correction_note", ""), "source": dict(src),
            })
        tr = ed.get("translation")
        if tr and tr.get("text"):
            cmap.append({
                "kind": "translation", "id": "tr-" + eid, "target": eid,
                "source_text": corr if (corr is not None and corr != orig) else orig,
                "translation": tr.get("text", ""),
                "term_kind": tr.get("term_kind", "standard_term"),
                "protected": bool(tr.get("protected")), "lang": tr.get("lang", "en"),
                "source": dict(src),
            })
    return cmap


def build_evidence_map(model):
    edits = (model or {}).get("edits", []) if isinstance(model, dict) else []
    evs = []
    for ed in edits:
        ev = dict(ed.get("evidence") or {})
        if not ev:
            continue
        ev.setdefault("claim_kind", "text_edit")
        ev.setdefault("status", "confirmed")
        ev.setdefault("maps_to", ["corr-" + ed.get("eid", "")] if
                      ed.get("issue_kind") not in (None, "none") else [ed.get("eid", "")])
        evs.append(ev)
    return evs


def build_provenance(model):
    edits = (model or {}).get("edits", []) if isinstance(model, dict) else []
    prov = []
    for ed in edits:
        eid = ed.get("eid", "")
        orig = ed.get("original_text", "")
        corr = ed.get("corrected_text", "")
        prov.append({
            "element": eid, "kind": "text",
            "evidence_id": (ed.get("evidence") or {}).get("id", ""),
            "source_ref": model.get("source_ref", ""),
            "mapping": "original=%r -> corrected=%r" % (orig, corr if corr else orig),
            "translation": (ed.get("translation") or {}).get("text", "") if ed.get("translation") else "",
            "version": "v1",
            "confirmed": True,
        })
    return prov


# --------------------------------------------------------------------------- #
# 校验（verify）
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
    es = res.get("editable_source") or {}
    if isinstance(es, dict) and es.get("path"):
        full = os.path.join(output_dir, es["path"])
        if not os.path.exists(full):
            issues.append("可编辑源缺失: %s" % es["path"])
        elif es["path"].endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("ok"):
                issues.append("SVG 不可解析: %s" % es["path"])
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


def build_compliance_checks(res, output_dir, svg_name="figure.svg"):
    checks = []
    svg_path = os.path.join(output_dir, svg_name)
    inv = svg_inventory(svg_path) if os.path.exists(svg_path) else {"ok": False, "error": "missing"}
    svg_ok = inv.get("ok", False)
    text_count = inv.get("text_count", 0) if svg_ok else 0
    checks.append({"id": "svg_parse", "required": "true", "measured": "pass" if svg_ok else "fail",
                   "verdict": "pass" if svg_ok else "fail"})
    checks.append({"id": "editable_text", "required": ">=1", "measured": text_count,
                   "verdict": "pass" if svg_ok and text_count >= 1 else "fail"})
    for ex in res.get("export_files") or []:
        fmt = str(ex.get("format", "")).lower()
        full = os.path.join(output_dir, ex.get("path", ""))
        ok = os.path.exists(full) and (is_png(full) if fmt == "png" else is_pdf(full))
        checks.append({"id": "%s_valid" % fmt, "required": "signature",
                       "measured": "pass" if ok else ("absent" if not os.path.exists(full) else "fail"),
                       "verdict": "pass" if ok else "fail"})
    cmap = res.get("content_map") or []
    targets = {c.get("target") for c in cmap if isinstance(c, dict) and c.get("target")}
    eids = set(inv.get("data_eids", [])) if svg_ok else set()
    if targets and eids:
        unresolved = sorted(t for t in targets if t and not t.startswith("t") and t not in eids)
        verdict = "pass" if not unresolved else "fail"
    else:
        verdict = "pass" if not targets else "n/a"
    checks.append({"id": "content_map_matches_svg", "required": "every target eid resolvable",
                   "measured": "targets=%d eids=%d" % (len(targets), len(eids)),
                   "verdict": verdict})
    evs = res.get("evidence_map") or []
    located = all(isinstance(e, dict) and e.get("locator") and e.get("quote") for e in evs)
    checks.append({"id": "evidence_located", "required": "every entry locator+quote",
                   "measured": "entries=%d" % len(evs),
                   "verdict": "pass" if located else "fail"})
    contract_fields = (res.get("runtime") or {}).get("contract_fields") or []
    missing = [f for f in contract_fields if f not in res]
    checks.append({"id": "contract_fields_present", "required": "all contract fields",
                   "measured": "missing=%s" % (missing or "none"),
                   "verdict": "pass" if not missing else "fail"})
    return checks


# --------------------------------------------------------------------------- #
# 收尾（finalize）：回填 result.json 全部契约键 + 信封
# --------------------------------------------------------------------------- #
def finalize_result(result_path, model_path, work_dir, svg_name="figure.svg"):
    res = load_json(result_path) or {}
    model = load_json(model_path) or {}
    recs = load_json(os.path.join(work_dir, "export_records.json")) or {}
    export_files = recs.get("records", [])
    svg_path = os.path.join(os.path.dirname(os.path.abspath(result_path)), svg_name)
    inv = svg_inventory(svg_path) if os.path.exists(svg_path) else {}

    # 主产物与可编辑源（list-7 对象 + 兼容数组双写）
    res["primary_outputs"] = [{"path": svg_name, "kind": "svg"}]
    res["editable_source"] = {
        "path": svg_name, "format": "svg", "editable": bool(inv.get("editable_text")),
        "layers": True, "text_count": inv.get("text_count", 0),
        "sha256": sha256_hex(svg_path),
    }
    res["editable_source_files"] = [
        {"path": svg_name, "kind": "svg", "layers": True,
         "editable_text": bool(inv.get("editable_text")),
         "text_count": inv.get("text_count", 0)}
    ]
    # 导出件（对象 + 数组双写）
    ea = {"png": {}, "pdf": {}}
    for r in export_files:
        fmt = r.get("format")
        if fmt in ("png", "pdf"):
            ea[fmt] = {
                "path": r.get("path"), "format": fmt, "status": r.get("status"),
                "engine": r.get("engine", ""), "bytes": r.get("bytes"),
                "width_px": r.get("width_px"), "height_px": r.get("height_px"),
            }
            if r.get("status") == "failed":
                ea[fmt]["reason"] = r.get("reason", "")
    res["export_artifact"] = ea
    res["export_files"] = export_files

    # 单一事实源派生 content_map / evidence_map / provenance
    res["content_map"] = build_content_map(model)
    res["evidence_map"] = build_evidence_map(model)
    res["provenance"] = build_provenance(model)
    res["compliance_checks"] = build_compliance_checks(res, os.path.dirname(os.path.abspath(result_path)),
                                                      svg_name)

    # 来源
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

    # 状态（诚实）：可编辑 SVG 齐、无 pending_human、导出件齐备才置 complete；
    # 缺导出件/有 pending_human 置 partial，缺 SVG 置 failed。
    has_svg = os.path.exists(svg_path) and inv.get("ok")
    n_edits = len((model or {}).get("edits", []))
    exports_ok = bool(export_files) and all(r.get("status") == "ok" for r in export_files)
    if has_svg and n_edits > 0 and not res.get("pending_human") and exports_ok:
        res["status"] = "complete"
    elif has_svg:
        res["status"] = "partial"
    else:
        res["status"] = "failed"

    # exceptions：解释所有降级（导出失败 / OCR / 无文本层）
    exceptions = [x for x in (res.get("exceptions") or []) if isinstance(x, dict)]
    for r in export_files:
        if r.get("status") == "failed":
            exceptions.append({
                "item": r.get("path", ""), "reason": r.get("reason", "导出失败"),
                "impact": "缺失 %s 导出件，status 置 partial" % r.get("format", ""),
            })
    extraction_report = load_json(os.path.join(work_dir, "extraction_report.json")) or {}
    for m in extraction_report.get("ocr_needed", []):
            exceptions.append({
                "item": os.path.basename(m), "reason": "无文本层，OCR/视觉识读",
                "impact": "文字与坐标需人工复核",
            })
    res["exceptions"] = exceptions

    append_change_log(res, "finalize",
                      "回填 content_map/evidence_map/editable_source/export_artifact，"
                      "置状态 %s" % res["status"])
    save_json(result_path, res)
    return res
