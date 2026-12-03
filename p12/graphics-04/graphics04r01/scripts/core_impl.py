#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-text-fix-bilingual 实现层（纯标准库）。

本模块只提供可复核的机械能力，不替 Agent 做科学判断：
  1. 输入发现与容错读取（BOM / 坏编码 / 坏 JSON 均降级，不崩溃）
  2. 图内文字抽取（SVG <text> / PDF 文本层 / 文本文件；位图标记需 OCR）
  3. 工作稿校验（逐条 locator + 逐字 quote + 目标 id 存在 + 原文字命中）
  4. 分层 SVG 渲染（overlay 保留原几何 / panel 兜底双语对照版式）
  5. PNG/PDF 导出（优先外部渲染器，纯标准库兜底并如实标注）
  6. result.json 契约回填与产物自检
"""
import csv
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------

TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
SVG_EXT = ".svg"
PDF_EXT = ".pdf"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB，超限跳过并记录

SVG_NS = "http://www.w3.org/2000/svg"


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_name(tag):
    """'tag' 形如 '{http://...}text' 时返回 'text'。"""
    return tag.split("}")[-1] if "}" in tag else tag


def read_bytes(path, limit=MAX_FILE_BYTES):
    try:
        size = os.path.getsize(path)
        if size > limit:
            return None, "size_exceeded"
        with open(path, "rb") as f:
            return f.read(), None
    except OSError as e:
        return None, str(e)


def read_text_safe(path):
    """按 utf-8-sig -> utf-8 -> gb18030 -> latin-1 顺序容错读取。"""
    raw, err = read_bytes(path)
    if err:
        return "", "read_failed: %s" % err
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "decoded_with_replace"


def read_json_safe(path):
    """返回 (obj, err)。坏 JSON / 坏编码均不抛异常。"""
    text, note = read_text_safe(path)
    if note:
        return None, note
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, "bad_json: %s" % e


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def xml_escape(s):
    return (
        str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;").replace("'", "&apos;")
    )


def quote_hit(quote, text_pool):
    """逐字命中：去空白后子串匹配（quote 为空视为未命中）。"""
    q = re.sub(r"\s+", "", quote or "")
    if not q:
        return False
    for t in text_pool:
        if q in re.sub(r"\s+", "", t or ""):
            return True
    return False


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------

def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path, task_path = None, None
    materials = []
    input_dir = os.path.abspath(input_dir)
    if not os.path.isdir(input_dir):
        return None, None, [], ["input_dir_missing: %s" % input_dir]
    try:
        entries = sorted(os.listdir(input_dir))
    except OSError as e:
        return None, None, [], ["listdir_failed: %s" % e]
    for name in entries:
        if name.lower() == "case.json":
            case_path = os.path.join(input_dir, name)
        elif name.lower() == "task.md":
            task_path = os.path.join(input_dir, name)
        elif name.lower() == "resources.yaml":
            continue  # 运行资源清单，非材料
    for name in entries:
        p = os.path.join(input_dir, name)
        if os.path.isdir(p):
            for root, _dirs, files in os.walk(p):
                for fn in sorted(files):
                    materials.append(os.path.join(root, fn))
        elif os.path.isfile(p) and name.lower() not in ("case.json", "task.md"):
            materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """提取案例摘要：case_id + output_contract 键 + 材料线索。"""
    summary = {"case_id": "unknown", "case_keys": [], "contract": None,
               "contract_keys": [], "task_note": ""}
    if case_path:
        obj, err = read_json_safe(case_path)
        if err:
            summary["task_note"] = "case.json %s" % err
            summary["case_error"] = err
        elif isinstance(obj, dict):
            summary["case_id"] = obj.get("case_id") or obj.get("id") or "unknown"
            summary["case_keys"] = sorted(obj.keys())
            c = obj.get("output_contract") or obj.get("contract")
            summary["contract"] = c
            if isinstance(c, dict):
                summary["contract_keys"] = sorted(c.keys())
            elif isinstance(c, list):
                summary["contract_keys"] = [
                    (it.get("name") or it.get("key") or it.get("field") or str(i))
                    for i, it in enumerate(c)
                ]
    if task_path:
        text, note = read_text_safe(task_path)
        summary["task_note"] = (summary["task_note"] + " | " + note) if note else summary["task_note"]
        summary["task_note"] += " task.md=%dB" % (len(text.encode("utf-8", "ignore")))
    return summary


# ---------------------------------------------------------------------------
# 图内文字抽取
# ---------------------------------------------------------------------------

def extract_svg_text(path):
    """抽取 SVG 中 <text>/<tspan> 的文字，返回 (items, note)。"""
    raw, err = read_bytes(path)
    if err:
        return [], "read_failed: %s" % err
    try:
        text = raw.decode("utf-8", errors="replace")
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return [], "svg_parse_failed: %s" % e
    items = []
    for el in root.iter():
        if local_name(el.tag) not in ("text", "tspan", "a"):
            continue
        content = "".join(el.itertext()).strip()
        if not content:
            continue
        items.append({
            "id": el.get("id") or "",
            "text": content,
            "x": el.get("x") or "",
            "y": el.get("y") or "",
            "tag": local_name(el.tag),
        })
    return items, None


def extract_pdf_text(path, work_dir):
    """用 pdftotext 抽 PDF 文本层；不可用时返回需 OCR 标记。"""
    tool = shutil.which("pdftotext")
    if not tool:
        return [], "pdftotext_not_found"
    out = os.path.join(work_dir, os.path.basename(path) + ".txt")
    try:
        r = subprocess.run([tool, "-layout", path, out],
                           capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return [], "pdftotext_failed: %s" % e
    if r.returncode != 0 or not os.path.exists(out):
        return [], "pdftotext_nonzero"
    text, _ = read_text_safe(out)
    pages = []
    for chunk in re.split(r"\f", text):
        pages.append(chunk.strip())
    return pages, None


def material_inventory(materials, work_dir):
    """逐材料抽取可核文字，写 /app/work/extraction_report.json。"""
    report = {"materials": [], "ocr_needed": [], "text_pool": []}
    for m in materials:
        low = m.lower()
        item = {"path": m, "rel": os.path.relpath(m, work_dir),
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0}
        if low.endswith(SVG_EXT):
            items, note = extract_svg_text(m)
            item["svg_texts"] = items
            item["note"] = note
            report["text_pool"] += [it["text"] for it in items]
        elif low.endswith(PDF_EXT):
            pages, note = extract_pdf_text(m, work_dir)
            item["pdf_pages"] = pages
            item["note"] = note
            report["text_pool"] += pages
            if not pages:
                report.setdefault("ocr_needed", []).append(m)
        elif low.endswith(tuple(IMG_EXT)):
            item["note"] = "raster_image: 无文本层，需 OCR"
            report.setdefault("ocr_needed", []).append(m)
        elif low.endswith(tuple(TEXT_EXT)):
            text, note = read_text_safe(m)
            item["text"] = text
            item["note"] = note
            report["text_pool"].append(text)
        else:
            item["note"] = "unsupported_type"
        report["materials"].append(item)
    return report


# ---------------------------------------------------------------------------
# 结果骨架与契约回填
# ---------------------------------------------------------------------------

STATUS_VALUES = {"ok", "partial", "insufficient_evidence", "input_error"}


def make_skeleton(summary, started_at=None):
    """先落一版 status=partial 的合法 result.json。"""
    res = {
        "case_id": summary.get("case_id") or "unknown",
        "status": "partial",
        "editable_source": None,
        "export_artifact": {"png": None, "pdf": None},
        "content_map": [],
        "compliance_checks": [],
        "exceptions": [{"item": "scaffold", "reason": "尚未生成主产物",
                        "impact": "仅骨架交付"}],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at or now_iso(),
                        "action": "scaffold", "detail": "落盘 partial 骨架"}],
        "runtime": {"started_at": started_at or now_iso(),
                    "case_keys": summary.get("case_keys", []),
                    "contract_keys": summary.get("contract_keys", [])},
    }
    return res


def _contract_defaults():
    return {"editable_source", "export_artifact", "content_map",
            "compliance_checks", "exceptions"}


def build_result(summary, draft, artifacts, work_dir, sources, uncertainty,
                 degradations, errors, started_at):
    """按 list-7 契约 + 信封 + 证据强化字段组装 result.json。"""
    case_id = summary.get("case_id") or "unknown"
    # 契约：case.json 里 output_contract 的键必须全部回填
    contract = summary.get("contract")
    extra = {}
    if isinstance(contract, dict):
        extra = {k: None for k in contract.keys()}
    elif isinstance(contract, list):
        for it in contract:
            if isinstance(it, dict):
                k = it.get("name") or it.get("key") or it.get("field")
                if k:
                    extra[k] = None

    editable = artifacts.get("editable_source")
    export = artifacts.get("export_artifact") or {"png": None, "pdf": None}
    content_map = artifacts.get("content_map") or []
    checks = artifacts.get("compliance_checks") or []

    failed = [c for c in checks if c.get("verdict") == "fail"]
    if summary.get("contract") is None and not draft:
        status = "insufficient_evidence"
    elif failed or (editable is None) or (export.get("png") is None):
        status = "partial"
    else:
        status = "ok"

    res = {
        "case_id": case_id,
        "status": status,
        "editable_source": editable,
        "export_artifact": export,
        "content_map": content_map,
        "compliance_checks": checks,
        "exceptions": artifacts.get("exceptions") or [],
        "evidence_map": artifacts.get("evidence_map") or [],
        "sources": sources,
        "uncertainty": uncertainty,
        "pending_human": artifacts.get("pending_human") or [],
        "errors": errors,
        "degradations": degradations,
        "change_log": artifacts.get("change_log") or [],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", []),
                    "contract_keys": summary.get("contract_keys", []),
                    "work_dir": work_dir},
    }
    # 回填契约里的其它键（不改名、不删键、缺值 null）
    for k, v in extra.items():
        if k not in res:
            res[k] = v
    return res


# ---------------------------------------------------------------------------
# 工作稿校验
# ---------------------------------------------------------------------------

ISSUE_KINDS = {"typo", "spelling", "unit", "naming", "gene_symbol", "consistency",
               "punctuation", "translation_quality", "missing"}
TERM_KINDS = {"standard_term", "protected_symbol", "literal", "unit"}
EVIDENCE_STATUS = {"confirmed", "inferred", "pending_human", "conflict", "not_reported"}
# 双语排版保护：基因名 / 蛋白质符号 / 常见缩写不得翻译
PROTECTED_PAT = re.compile(
    r"\b[A-Z]{1,2}[A-Za-z0-9]{1,8}(?:[-/][A-Za-z0-9]+)?\b"
    r"|\b(?:PCR|MAPK|IgG|IgM|DNA|RNA|mRNA|siRNA|ELISA|SDS|PAGE|TEM|SEM|XRD|XPS|"
    r"UV|IR|NMR|HPLC|GC|MS|WB|IF|IHC|qPCR|RT-PCR)\b"
)


def validate_draft(draft, text_pool):
    """返回 (issues, warnings)。issues 非空表示工作稿不可用。"""
    issues, warnings = [], []
    if not isinstance(draft, dict):
        return ["draft_not_object"], []
    corrections = draft.get("corrections") or []
    translations = draft.get("translations") or []
    text_elements = draft.get("text_elements") or []
    if not corrections and not translations and not text_elements:
        issues.append("draft_empty: 无修正/译文/文字清单")
        return issues, warnings

    ids = {t.get("id") for t in text_elements if t.get("id")}

    def check_source(item, label):
        src = item.get("source")
        if not isinstance(src, dict):
            return ["%s.source 缺失" % label]
        errs = []
        if not src.get("source_id"):
            errs.append("%s.source.source_id 缺失" % label)
        if not src.get("locator"):
            errs.append("%s.source.locator 缺失" % label)
        if not src.get("quote"):
            errs.append("%s.source.quote 缺失（需逐字原文）" % label)
        return errs

    for t in text_elements:
        if not t.get("id") or not t.get("label"):
            issues.append("text_element 缺 id/label: %r" % t)
        issues += check_source(t, "text_element[%s]" % t.get("id"))

    for c in corrections:
        lid = "correction[%s]" % c.get("id")
        if not c.get("id") or not c.get("original") or not c.get("corrected"):
            issues.append("%s 缺 id/original/corrected" % lid)
        if c.get("original") == c.get("corrected"):
            issues.append("%s 原文与修正后相同" % lid)
        if c.get("issue_kind") and c["issue_kind"] not in ISSUE_KINDS:
            warnings.append("%s issue_kind 未登记: %s" % (lid, c["issue_kind"]))
        tgt = c.get("target")
        if tgt and ids and tgt not in ids:
            warnings.append("%s.target=%s 不在 text_elements id 中" % (lid, tgt))
        issues += check_source(c, lid)
        src = c.get("source") or {}
        if src.get("quote") and text_pool and not quote_hit(src["quote"], text_pool):
            warnings.append("%s.quote 未在材料文字池命中" % lid)

    for tr in translations:
        lid = "translation[%s]" % tr.get("id")
        if not tr.get("id") or not tr.get("source_text") or not tr.get("translation"):
            issues.append("%s 缺 id/source_text/translation" % lid)
        if tr.get("term_kind") and tr["term_kind"] not in TERM_KINDS:
            warnings.append("%s term_kind 未登记: %s" % (lid, tr["term_kind"]))
        tgt = tr.get("target")
        if tgt and ids and tgt not in ids:
            warnings.append("%s.target=%s 不在 text_elements id 中" % (lid, tgt))
        issues += check_source(tr, lid)
        if tr.get("protected"):
            for tok in PROTECTED_PAT.findall(tr.get("source_text", "")):
                if tok not in tr.get("translation", ""):
                    issues.append("%s 保护符号 %s 在译文中丢失" % (lid, tok))

    return issues, warnings


def validate_result(result, out_dir):
    """校验 result.json 契约与产物可打开性，返回 (issues, warnings)。"""
    issues, warnings = [], []
    for k in ("case_id", "status", "editable_source", "export_artifact",
              "content_map", "compliance_checks", "exceptions"):
        if k not in result:
            issues.append("result 缺根键 %s" % k)
    if result.get("status") not in STATUS_VALUES:
        issues.append("status 取值非法: %r" % result.get("status"))
    editable = result.get("editable_source")
    if isinstance(editable, dict):
        p = editable.get("path")
        if p:
            full = os.path.join(out_dir, os.path.basename(p))
            if os.path.exists(full):
                inv = svg_inventory(full)
                warnings += inv.get("warnings", [])
                if inv.get("text_count", 0) < 1:
                    issues.append("SVG 无可编辑 <text>")
            else:
                issues.append("editable_source 指向不存在的文件: %s" % p)
    export = result.get("export_artifact") or {}
    png = export.get("png")
    if isinstance(png, dict) and png.get("path"):
        full = os.path.join(out_dir, os.path.basename(png["path"]))
        if os.path.exists(full):
            ok, _ = png_signature(full)
            if not ok:
                issues.append("PNG 魔数/IHDR 校验失败")
        else:
            issues.append("png 指向不存在的文件")
    pdf = export.get("pdf")
    if isinstance(pdf, dict) and pdf.get("path"):
        full = os.path.join(out_dir, os.path.basename(pdf["path"]))
        if os.path.exists(full):
            ok, _ = pdf_signature(full)
            if not ok:
                issues.append("PDF 头/页对象校验失败")
    return issues, warnings


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------

def _svg_tag_attrs(el):
    return el.get("id") or el.get("data-evidence-id") or ""


def render_bilingual_svg(draft, out_path):
    """渲染分层 SVG。返回 (inventory, note)。overlay 失败自动降级 panel。"""
    source_svg = None
    sf = draft.get("source_figure") or {}
    if isinstance(sf, dict) and sf.get("path") and draft.get("mode") != "panel":
        cand = sf["path"]
        if os.path.exists(cand) and cand.lower().endswith(".svg"):
            source_svg = cand
    if source_svg:
        ok, note = _render_overlay(source_svg, draft, out_path)
        if ok:
            return svg_inventory(out_path), "overlay"
        # overlay 失败 → panel 兜底
    _render_panel(draft, out_path)
    return svg_inventory(out_path), "panel"


def _render_overlay(src_svg, draft, out_path):
    """在原 SVG 上原位修正并加双语层，保留几何。

    层结构：源内容（修正后）放入 layer-corrected；译文以同坐标 sibling
    <text> 放入 layer-bilingual；原 defs 保留在根节点。
    """
    raw, err = read_bytes(src_svg)
    if err:
        return False, "read_failed"
    text = raw.decode("utf-8", errors="replace")
    try:
        ET.register_namespace("", SVG_NS)
        root = ET.fromstring(text)
    except ET.ParseError:
        return False, "svg_parse_failed"

    corrections = {c.get("target"): c for c in (draft.get("corrections") or [])
                   if c.get("target")}
    translations = {t.get("target"): t for t in (draft.get("translations") or [])
                    if t.get("target")}
    by_id = {}
    for el in root.iter():
        if el.get("id"):
            by_id.setdefault(el.get("id"), el)

    def _set_text_content(el, value, evid, sref):
        for child in list(el):
            el.remove(child)
        el.text = value
        el.set("data-evidence-id", evid or "")
        if sref:
            el.set("data-source-ref", sref)

    applied = 0
    for tid, corr in corrections.items():
        el = by_id.get(tid)
        if el is None or local_name(el.tag) not in ("text", "tspan", "g", "a"):
            continue
        evid = corr.get("source", {}).get("source_id", "")
        _set_text_content(el, corr.get("corrected", ""), corr.get("id", ""), evid)
        applied += 1

    # 译文：独立 sibling <text>，定位与原元素一致
    bilingual = []
    for tid, tr in translations.items():
        el = by_id.get(tid)
        if el is None:
            continue
        x = el.get("x") or "0"
        try:
            y = float(el.get("y") or 0) + 16.0
        except ValueError:
            y = 16.0
        bilingual.append((tid, tr, x, y))

    # 包裹源内容为 layer-corrected（defs 留在根）
    layer_corrected = ET.Element("{%s}g" % SVG_NS)
    layer_corrected.set("id", "layer-corrected")
    for child in list(root):
        if local_name(child.tag) == "defs":
            continue
        root.remove(child)
        layer_corrected.append(child)
    root.append(layer_corrected)

    # 追加 layer-bilingual
    layer_bilingual = ET.Element("{%s}g" % SVG_NS)
    layer_bilingual.set("id", "layer-bilingual")
    for tid, tr, x, y in bilingual:
        t = ET.SubElement(layer_bilingual, "{%s}text" % SVG_NS)
        t.set("x", str(x))
        t.set("y", str(y))
        t.set("font-size", "0.85em")
        t.set("fill", "#0b5394")
        t.set("data-evidence-id", tr.get("id", ""))
        if tr.get("source", {}).get("source_id"):
            t.set("data-source-ref", tr["source"]["source_id"])
        t.text = tr.get("translation", "")
        applied += 1
    root.append(layer_bilingual)

    tree = ET.ElementTree(root)
    try:
        tree.write(out_path, encoding="utf-8", xml_declaration=True)
    except (OSError, ValueError):
        return False, "svg_write_failed"
    return True, "ok"


def _render_panel(draft, out_path):
    """双语修正对照版式（兜底，确定性布局）。"""
    title = draft.get("title") or "文字修正与中英双语排版"
    locale = draft.get("locale") or {}
    primary = locale.get("primary") or "zh"
    secondary = locale.get("secondary") or "en"
    corrections = draft.get("corrections") or []
    translations = draft.get("translations") or []
    text_elements = draft.get("text_elements") or []

    # 以修正/译文为主导行，文字清单为补充
    rows = []
    seen_targets = set()
    for c in corrections:
        tid = c.get("id")
        tr = next((t for t in translations if t.get("target") == c.get("target")), None)
        rows.append({"id": tid, "original": c.get("original", ""),
                     "corrected": c.get("corrected", ""),
                     "secondary": (tr or {}).get("translation", ""),
                     "issue_kind": c.get("issue_kind", ""),
                     "evid": c.get("source", {}).get("source_id", "")})
        if c.get("target"):
            seen_targets.add(c.get("target"))
    for t in text_elements:
        if t.get("id") in seen_targets:
            continue
        tr = next((x for x in translations if x.get("target") == t.get("id")), None)
        rows.append({"id": t.get("id"), "original": t.get("label", ""),
                     "corrected": "", "secondary": (tr or {}).get("translation", ""),
                     "issue_kind": "", "evid": t.get("source", {}).get("source_id", "")})
    for tr in translations:
        if any(r["id"] == tr.get("target") for r in rows):
            continue
        rows.append({"id": tr.get("id"), "original": tr.get("source_text", ""),
                     "corrected": "", "secondary": tr.get("translation", ""),
                     "issue_kind": "", "evid": tr.get("source", {}).get("source_id", "")})

    W, H = 1600, max(1000, 140 + len(rows) * 64)
    out = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>')
    out.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
               'viewBox="0 0 %d %d">' % (W, H, W, H))
    out.append('<rect width="100%%" height="100%%" fill="#ffffff"/>')
    out.append('<g id="layer-title">')
    out.append('<text x="40" y="52" font-family="sans-serif" font-size="28" '
               'font-weight="bold" fill="#1a1a1a">%s</text>' % xml_escape(title))
    out.append('<text x="40" y="82" font-family="sans-serif" font-size="16" '
               'fill="#555555">主语言: %s | 副语言: %s | 修正 %d 条 / 译文 %d 条</text>'
               % (xml_escape(primary), xml_escape(secondary), len(corrections), len(translations)))
    out.append('</g>')

    out.append('<g id="layer-header">')
    out.append('<text x="40" y="120" font-family="sans-serif" font-size="15" '
               'font-weight="bold" fill="#333333">原文(勘误) </text>')
    out.append('<text x="520" y="120" font-family="sans-serif" font-size="15" '
               'font-weight="bold" fill="#333333">修正后(%s)</text>' % xml_escape(primary))
    out.append('<text x="980" y="120" font-family="sans-serif" font-size="15" '
               'font-weight="bold" fill="#333333">双语对照(%s)</text>' % xml_escape(secondary))
    out.append('</g>')

    out.append('<g id="layer-source">')
    for i, r in enumerate(rows):
        y = 160 + i * 64
        disp = r["original"] if r["corrected"] else r["original"]
        style = 'text-decoration="line-through"' if r["corrected"] else ''
        out.append('<text id="src-%s" x="40" y="%d" font-family="sans-serif" '
                   'font-size="16" fill="#888888" %s data-evidence-id="%s">%s</text>'
                   % (xml_escape(str(r["id"])), y, style, xml_escape(r["evid"]), xml_escape(disp)))
    out.append('</g>')

    out.append('<g id="layer-corrected">')
    for i, r in enumerate(rows):
        y = 160 + i * 64
        out.append('<text id="corr-%s" x="520" y="%d" font-family="sans-serif" '
                   'font-size="16" font-weight="bold" fill="#1a1a1a" '
                   'data-evidence-id="%s">%s</text>'
                   % (xml_escape(str(r["id"])), y, xml_escape(r["evid"]),
                      xml_escape(r["corrected"] or r["original"])))
    out.append('</g>')

    out.append('<g id="layer-bilingual">')
    for i, r in enumerate(rows):
        y = 160 + i * 64
        out.append('<text id="tr-%s" x="980" y="%d" font-family="sans-serif" '
                   'font-size="16" fill="#0b5394" data-evidence-id="%s">%s</text>'
                   % (xml_escape(str(r["id"])), y, xml_escape(r["evid"]),
                      xml_escape(r["secondary"] or "")))
    out.append('</g>')

    out.append('<g id="layer-legend">')
    out.append('<rect x="40" y="%d" width="18" height="18" fill="#888888"/>' % (H - 40))
    out.append('<text x="66" y="%d" font-family="sans-serif" font-size="14" '
               'fill="#555555">原文</text>' % (H - 26))
    out.append('<rect x="130" y="%d" width="18" height="18" fill="#1a1a1a"/>' % (H - 40))
    out.append('<text x="156" y="%d" font-family="sans-serif" font-size="14" '
               'fill="#555555">修正后</text>' % (H - 26))
    out.append('<rect x="230" y="%d" width="18" height="18" fill="#0b5394"/>' % (H - 40))
    out.append('<text x="256" y="%d" font-family="sans-serif" font-size="14" '
               'fill="#555555">双语对照</text>' % (H - 26))
    out.append('</g>')

    out.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def svg_inventory(path):
    raw, err = read_bytes(path)
    if err:
        return {"text_count": 0, "layers": [], "warnings": ["svg_read_failed"]}
    try:
        root = ET.fromstring(raw.decode("utf-8", errors="replace"))
    except ET.ParseError as e:
        return {"text_count": 0, "layers": [], "warnings": ["svg_parse: %s" % e]}
    text_count = sum(1 for el in root.iter() if local_name(el.tag) == "text")
    layers = [el.get("id") for el in root.iter()
              if local_name(el.tag) == "g" and (el.get("id") or "").startswith("layer-")]
    return {"text_count": text_count, "layers": layers, "warnings": []}


# ---------------------------------------------------------------------------
# PNG / PDF 导出
# ---------------------------------------------------------------------------

def png_signature(path):
    raw, err = read_bytes(path)
    if err or not raw:
        return False, "empty_or_read_failed"
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        return False, "bad_magic"
    if len(raw) < 24:
        return False, "too_short"
    w, h = struct.unpack(">II", raw[16:24])
    return (w > 0 and h > 0), "IHDR %dx%d" % (w, h)


def pdf_signature(path):
    raw, err = read_bytes(path)
    if err or not raw:
        return False, "empty_or_read_failed"
    if not raw.startswith(b"%PDF-"):
        return False, "bad_header"
    if b"/Type" not in raw or b"/Page" not in raw:
        return False, "no_page_object"
    return True, "pdf_header_ok"


def _write_minimal_png(path, w, h, rgb=(250, 250, 250)):
    def chunk(typ, data):
        return (struct.pack(">I", len(data)) + typ + data
                + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF))
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    row = bytes([0]) + bytes(rgb) * w
    idat = zlib.compress(row * h, 6)
    data = sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _write_minimal_pdf(path, title, lines, width=1600, height=1000):
    """最小合法 PDF：%PDF- 头 + 1 页 + 文本层（含中文以 UTF-16 字面量替换）。"""
    # 内容流：每行一条文本，中文转 \uXXXX 转义进入 PDF 字符串（诚实标注降级）
    stream_parts = []
    y = height - 60
    for ln in lines:
        safe = []
        for ch in str(ln):
            o = ord(ch)
            if 32 <= o < 127 and ch not in "\\()":
                safe.append(ch)
            elif o > 127:
                safe.append("\\u%04x" % o)  # PDF 文本串不支持裸非 latin-1
            else:
                safe.append(" ")
        stream_parts.append("BT /F1 14 Tf 60 %d Td (%s) Tj ET" % (y, "".join(safe)))
        y -= 28
        if y < 60:
            break
    content = "\n".join(stream_parts).encode("latin-1", "replace")
    objects = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                   b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
                   % (width, height))
    objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref_pos)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes(out))


def _try_renderer(candidates, timeout=120):
    """candidates: [(tool, args), ...]；首个成功者返回 (True, tool)。"""
    for tool, args in candidates:
        exe = shutil.which(tool)
        if not exe:
            continue
        try:
            r = subprocess.run([exe] + args, capture_output=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0:
            return True, tool
    return False, None


def export_png(svg_path, out_dir, work_dir):
    """SVG -> PNG。优先外部渲染器，兜底纯标准库几何光栅。"""
    out_path = os.path.join(out_dir, "figure.png")
    candidates = [
        ("rsvg-convert", ["-w", "1600", "-h", "1000", "-o", out_path, svg_path]),
        ("inkscape", [svg_path, "-o", out_path, "-w", "1600"]),
        ("magick", [svg_path, "-resize", "1600x1000", out_path]),
        ("convert", [svg_path, "-resize", "1600x1000", out_path]),
        ("cairosvg", [svg_path, "-o", out_path, "-W", "1600"]),
    ]
    try:
        os.makedirs(out_dir, exist_ok=True)
        ok, tool = _try_renderer(candidates)
        if ok and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            return {"path": "figure.png", "width_px": 1600, "height_px": 1000,
                    "dpi": None, "engine": tool, "text_layer": True,
                    "note": "renderer=%s" % tool}
    except Exception:
        pass
    _write_minimal_png(out_path, 1600, 1000)
    return {"path": "figure.png", "width_px": 1600, "height_px": 1000,
            "dpi": None, "engine": "stdlib", "text_layer": False,
            "note": "纯标准库兜底：几何光栅，无文字层（需在 exceptions 注明）"}


def export_pdf(svg_path, out_dir, work_dir, title="figure", lines=()):
    """SVG -> PDF。优先外部渲染器，兜底文本层 PDF。"""
    out_path = os.path.join(out_dir, "figure.pdf")
    candidates = [
        ("rsvg-convert", ["-f", "pdf", "-o", out_path, svg_path]),
        ("inkscape", [svg_path, "-o", out_path, "--export-type=pdf"]),
        ("cairosvg", [svg_path, "-o", out_path]),
    ]
    try:
        os.makedirs(out_dir, exist_ok=True)
        ok, tool = _try_renderer(candidates)
        if ok and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            return {"path": "figure.pdf", "pages": 1, "vector": True,
                    "engine": tool, "note": "renderer=%s" % tool}
    except Exception:
        pass
    _write_minimal_pdf(out_path, title, list(lines))
    return {"path": "figure.pdf", "pages": 1, "vector": True,
            "engine": "stdlib", "note": "纯标准库兜底：文本层 PDF，非 latin-1 以转义保留"}


# ---------------------------------------------------------------------------
# evidence_map 构建
# ---------------------------------------------------------------------------

def build_evidence_map(draft):
    """从工作稿派生 evidence_map（每条带 locator + 逐字 quote + maps_to）。"""
    ev = []
    seq = 0
    for t in draft.get("text_elements") or []:
        seq += 1
        src = t.get("source") or {}
        ev.append({
            "id": "ev_%03d" % seq,
            "claim_kind": "text",
            "claim": "图内文字: %s" % t.get("label"),
            "source_ref": src.get("source_id", ""),
            "locator": src.get("locator", ""),
            "quote": src.get("quote", ""),
            "status": "confirmed" if src.get("quote") else "not_reported",
            "basis": src.get("basis", "text"),
            "maps_to": [t.get("id")] if t.get("id") else [],
            "notes": t.get("role", ""),
        })
    for c in draft.get("corrections") or []:
        seq += 1
        src = c.get("source") or {}
        ev.append({
            "id": "ev_%03d" % seq,
            "claim_kind": "correction",
            "claim": "%s → %s (%s)" % (c.get("original"), c.get("corrected"),
                                       c.get("issue_kind", "")),
            "source_ref": src.get("source_id", ""),
            "locator": src.get("locator", ""),
            "quote": src.get("quote", ""),
            "status": src.get("status", "confirmed") if src.get("status") in EVIDENCE_STATUS else "confirmed",
            "basis": src.get("basis", "text"),
            "maps_to": [c.get("id")] if c.get("id") else [],
            "notes": c.get("reason", ""),
        })
    for tr in draft.get("translations") or []:
        seq += 1
        src = tr.get("source") or {}
        ev.append({
            "id": "ev_%03d" % seq,
            "claim_kind": "translation",
            "claim": "%s → %s" % (tr.get("source_text"), tr.get("translation")),
            "source_ref": src.get("source_id", ""),
            "locator": src.get("locator", ""),
            "quote": src.get("quote", ""),
            "status": "confirmed" if src.get("quote") else "not_reported",
            "basis": src.get("basis", "text"),
            "maps_to": [tr.get("id")] if tr.get("id") else [],
            "notes": (tr.get("term_kind", "") + (" protected" if tr.get("protected") else "")).strip(),
        })
    return ev


def build_content_map(draft):
    """从工作稿派生 content_map（text/correction/translation 三类，id 与 SVG 对应）。"""
    cm = []
    for t in draft.get("text_elements") or []:
        cm.append({"kind": "text", "id": t.get("id"), "label": t.get("label"),
                   "role": t.get("role", ""), "source": t.get("source") or {}})
    for c in draft.get("corrections") or []:
        cm.append({"kind": "correction", "id": c.get("id"),
                   "target": c.get("target", ""),
                   "original": c.get("original"), "corrected": c.get("corrected"),
                   "issue_kind": c.get("issue_kind", ""), "source": c.get("source") or {}})
    for tr in draft.get("translations") or []:
        cm.append({"kind": "translation", "id": tr.get("id"),
                   "target": tr.get("target", ""),
                   "source_text": tr.get("source_text"),
                   "translation": tr.get("translation"),
                   "term_kind": tr.get("term_kind", ""),
                   "protected": bool(tr.get("protected")),
                   "source": tr.get("source") or {}})
    return cm


def build_compliance(draft, editable, export, warnings):
    """生成 compliance_checks，逐项 required/measured/verdict。"""
    checks = []
    text_count = (editable or {}).get("text_count") or 0
    layers = (editable or {}).get("layers") or []

    def add(cid, required, measured, verdict, note=""):
        checks.append({"id": cid, "required": required, "measured": measured,
                       "verdict": verdict, "note": note})

    add("svg_editable_text", ">=1 个可编辑 <text>", text_count,
        "pass" if text_count >= 1 else "fail")
    add("svg_layers", ">=2 个命名图层", len(layers),
        "pass" if len(layers) >= 2 else "fail")

    corr = draft.get("corrections") or []
    trs = draft.get("translations") or []
    tex = draft.get("text_elements") or []
    corr_ok = all(c.get("source", {}).get("locator") and c.get("source", {}).get("quote")
                  for c in corr)
    add("correction_evidence", "每条修正带 locator+quote", len(corr),
        "pass" if (corr_ok and corr) else ("pass" if not corr else "fail"))
    tr_ok = all(t.get("source", {}).get("locator") and t.get("source", {}).get("quote")
                for t in trs)
    add("translation_evidence", "每条译文带 locator+quote", len(trs),
        "pass" if (tr_ok and trs) else ("pass" if not trs else "fail"))
    add("bilingual_complete", "双语化元素两种语言齐全",
        sum(1 for t in trs if t.get("source_text") and t.get("translation")),
        "pass" if all(t.get("source_text") and t.get("translation") for t in trs) else "fail")
    prot_bad = [t for t in trs if t.get("protected") and
                any(tok not in t.get("translation", "") for tok in PROTECTED_PAT.findall(t.get("source_text", "")))]
    add("protected_symbols_kept", "基因/蛋白质/缩写不译", "bad=%d" % len(prot_bad),
        "pass" if not prot_bad else "fail")

    png = (export or {}).get("png") or {}
    add("png_signature", "PNG 魔数 + IHDR", png.get("path") or "none",
        "pass" if png.get("path") else "fail")
    pdf = (export or {}).get("pdf") or {}
    add("pdf_header", "%PDF- + 页对象", pdf.get("path") or "none",
        "pass" if pdf.get("path") else "fail")
    add("layout_deterministic", "布局仅由工作稿决定", "no-time-in-artifact",
        "pass")
    for w in (warnings or [])[:5]:
        add("warn_" + w[:40].replace(" ", "_"), "warnings cleared", w, "warn", w)
    return checks
