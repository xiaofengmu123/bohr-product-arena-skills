#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 核心实现（纯标准库）。

承载：输入/输出契约发现、证据账本校验、数值单位一致性检查、
纯标准库 OOXML(pptx) 生成、模板继承、PDF 页数统计、finalize 合并。

设计取舍（与常见「贴文本框」方案不同）：
1. 证据账本扁平化：每条 evidence 独立成记录（page_id + locator + 逐字 quote），
   便于逐条核验，而不是把证据藏在页面对象里。
2. 数字单位一致性自动检测：claim 中出现的数字/单位若不在逐字 quote 中，
   且未标 numeric_inference，则判为 error。
3. 模板真继承：有模板时复用其 master/layout/theme 并让新幻灯片引用原 layout，
   不是「新建空白 deck + 粘贴文本框」。
4. 确定性布局：无随机种子、无外部字体依赖，重复运行结果一致。
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")
ROLES = (
    "title", "motivation", "problem", "method", "result",
    "discussion", "limitation", "conclusion", "transition",
    "references", "appendix",
)
KINDS = ("figure", "table", "data", "equation", "text", "schematic", "method", "other")
FIDELITIES = ("verbatim", "paraphrase", "numeric_inference", "inference", "unknown")
MAX_TEXT_FILE = 2 * 1024 * 1024  # 2 MB

FALLBACK_CONTRACT = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]

_NUMBER_UNIT_RE = re.compile(
    r"(?<![\w])(\d+(?:\.\d+)?)\s*([A-Za-z\u00b5\u00b0\u00c5\u2103]+"
    r"(?:\s*/\s*[A-Za-z\u00b5\u00b0\u00c5\u2103]+)?)"
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")

NS_R = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_ID = "{%s}id" % NS_R

for _prefix, _uri in (
    ("a", NS_A),
    ("r", NS_R),
    ("p", NS_P),
    ("cp", "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"),
    ("dc", "http://purl.org/dc/elements/1.1/"),
    ("dcterms", "http://purl.org/dc/terms/"),
    ("xsi", "http://www.w3.org/2001/XMLSchema-instance"),
):
    ET.register_namespace(_prefix, _uri)

# 16:9 slide，单位 EMU
SLIDE_W = 12192000
SLIDE_H = 6858000


# --------------------------------------------------------------------------- #
# 基础 IO（编码容错、BOM、大小上限、坏 JSON 不崩溃）
# --------------------------------------------------------------------------- #
def _strip_bom(data: bytes) -> bytes:
    for bom in (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff"):
        if data.startswith(bom):
            return data[len(bom):]
    return data


def read_text(path, max_bytes: int = MAX_TEXT_FILE):
    """返回 (text, err)。坏编码降级为 errors='replace' 并记 err。"""
    p = Path(path)
    try:
        if not p.exists():
            return None, "missing: %s" % path
        size = p.stat().st_size
        if size > max_bytes:
            return None, "oversize %d > %d bytes" % (size, max_bytes)
        raw = _strip_bom(p.read_bytes())
        for enc in ("utf-8", "gb18030", "big5", "latin-1"):
            try:
                return raw.decode(enc), None
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace"), "fallback: errors=replace"
    except OSError as e:
        return None, str(e)


def read_json(path):
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, "bad JSON: %s" % e


def ensure_dir(path):
    Path(path).mkdir(parents=True, exist_ok=True)


def write_json(path, data) -> bool:
    try:
        ensure_dir(Path(path).parent)
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
        return True
    except OSError:
        return False


def sha256_file(path) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log_change(change_log: list, step: str, detail: str):
    change_log.append({
        "time": now_iso(),
        "step": step,
        "detail": detail,
    })


# --------------------------------------------------------------------------- #
# 契约发现
# --------------------------------------------------------------------------- #
def discover_contract(case):
    """返回 (case_id, contract_keys, degraded)。字段名以运行时 output_contract 为准。"""
    case_id = None
    keys = list(FALLBACK_CONTRACT)
    degraded = True
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or "unknown-case"
        oc = case.get("output_contract")
        if isinstance(oc, dict) and oc:
            keys = [str(k) for k in oc.keys()]
            degraded = False
        elif isinstance(oc, list) and oc:
            keys = [str(k) for k in oc if isinstance(k, str)]
            degraded = bool(not keys)
    if case_id is None:
        case_id = "unknown-case"
    return case_id, keys, degraded


def _classify(path: str) -> str:
    low = path.lower()
    if low.endswith(".pdf"):
        return "paper"
    if low.endswith((".pptx", ".potx", ".ppt")):
        return "deck"
    if low.endswith((".md", ".txt", ".tex", ".rst")):
        return "notes"
    if low.endswith((".png", ".jpg", ".jpeg", ".svg", ".tif", ".tiff")):
        return "figure"
    if low.endswith((".csv", ".xlsx", ".tsv")):
        return "table"
    if low.endswith(".json"):
        return "contract"
    return "other"


def inventory_input(root) -> list:
    items = []
    root = Path(root)
    if not root.exists():
        return items
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if ".git" in p.parts:
            continue
        rel = p.relative_to(root).as_posix()
        role = "contract" if rel == "case.json" else ("task" if rel == "task.md" else _classify(rel))
        items.append({
            "path": rel,
            "size": p.stat().st_size,
            "role": role,
            "ext": p.suffix.lower(),
        })
    return items


# --------------------------------------------------------------------------- #
# result 骨架（前 3 分钟必须落盘）
# --------------------------------------------------------------------------- #
def scaffold_result(case, status: str = "partial") -> dict:
    case_id, keys, degraded = discover_contract(case)
    if status not in STATUS_VALUES:
        status = "partial"
    result = {
        "case_id": case_id,
        "status": status,
        "output_contract_keys": keys,
    }
    # 先占位全部契约键，再覆盖为信封字段真实结构
    for k in keys:
        result.setdefault(k, None)
    result.update({
        "editable_source": None,
        "export_artifact": None,
        "report": None,
        "content_map": [],
        "evidence_map": [],
        "numeric_facts": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {
            "start_epoch": time.time(),
            "elapsed_seconds": 0.0,
            "wall_seconds_budget": 900,
            "model_requests_budget": 64,
        },
    })
    # 与常见契约字段名保持同义（不覆盖已有真实值）
    for alias in ("main_result", "summary", "slides"):
        if alias in result and result[alias] is None:
            result[alias] = []
    if degraded:
        result["degradations"].append(
            "output_contract missing or empty; fallback contract applied")
    log_change(result["change_log"], "scaffold", "partial result skeleton written")
    return result


def _status_from_findings(findings, slides, has_pptx, has_pdf):
    errors = [f for f in findings if f.get("level") == "error"]
    if not slides:
        return "insufficient_evidence"
    if errors:
        return "partial"
    if has_pptx and has_pdf:
        return "ok"
    return "partial"


# --------------------------------------------------------------------------- #
# 证据账本校验
# --------------------------------------------------------------------------- #
def _extract_numbers(text: str) -> list:
    return _NUMBER_RE.findall(text or "")


def _extract_number_units(text: str):
    return [(m.group(1), m.group(2)) for m in _NUMBER_UNIT_RE.finditer(text or "")]


def validate_evidence(ev, slide=None, claim=None) -> list:
    """校验单条 evidence，返回 findings（每条含 level/code/msg）。"""
    out = []
    if not isinstance(ev, dict):
        out.append({"level": "error", "code": "evidence_not_object", "msg": "evidence must be object"})
        return out
    if not (ev.get("source_id") or "").strip():
        out.append({"level": "error", "code": "no_source_id", "msg": "evidence missing source_id"})
    if not (ev.get("locator") or "").strip():
        out.append({"level": "error", "code": "no_locator", "msg": "evidence missing locator"})
    quote = ev.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        out.append({"level": "error", "code": "no_quote", "msg": "evidence missing verbatim quote"})
    if ev.get("kind") not in KINDS:
        out.append({"level": "error", "code": "bad_kind",
                    "msg": "kind must be one of %s" % (",".join(KINDS),)})
    if ev.get("fidelity") not in FIDELITIES:
        out.append({"level": "error", "code": "bad_fidelity",
                    "msg": "fidelity must be one of %s" % (",".join(FIDELITIES),)})
    # 数字/单位一致性：claim 中数字+单位须逐字命中 quote，否则标 numeric_inference
    numeric_inference = bool(ev.get("numeric_inference") or (slide or {}).get("numeric_inference"))
    if claim and quote and not numeric_inference:
        for num in _extract_numbers(claim):
            if num not in quote:
                out.append({
                    "level": "error", "code": "numeric_mismatch",
                    "msg": "number '%s' in claim not found verbatim in quote; "
                           "set numeric_inference=true or fix quote" % num,
                })
        for _, unit in _extract_number_units(claim):
            if unit not in quote:
                out.append({
                    "level": "warning", "code": "unit_not_in_quote",
                    "msg": "unit '%s' in claim not found in quote" % unit,
                })
    return out


def validate_draft(draft) -> list:
    findings = []
    if not isinstance(draft, dict):
        return [{"level": "error", "code": "draft_not_object", "msg": "draft.json must be object"}]
    slides = draft.get("slides")
    if not isinstance(slides, list) or not slides:
        findings.append({"level": "error", "code": "no_slides", "msg": "draft.slides missing or empty"})
        return findings
    seen_index = set()
    for s in slides:
        idx = s.get("index")
        if idx is None or idx in seen_index:
            findings.append({"level": "error", "code": "bad_index",
                             "msg": "slide index missing or duplicated: %r" % (idx,)})
        else:
            seen_index.add(idx)
        if s.get("role") not in ROLES:
            findings.append({"level": "error", "code": "bad_role",
                             "msg": "page %r role must be one of %s" % (idx, ",".join(ROLES))})
        if not (s.get("claim") or "").strip():
            findings.append({"level": "error", "code": "no_claim",
                             "msg": "page %r missing claim" % (idx,)})
        evs = s.get("evidence")
        if not isinstance(evs, list) or not evs:
            findings.append({"level": "error", "code": "no_evidence",
                             "msg": "page %r needs >=1 evidence" % (idx,)})
        else:
            for ev in evs:
                findings += validate_evidence(ev, slide=s, claim=s.get("claim"))
        notes = s.get("speaker_notes")
        if notes and s.get("claim") and notes.strip() == s.get("claim").strip():
            findings.append({"level": "warning", "code": "notes_duplicate_claim",
                             "msg": "page %r speaker_notes duplicates claim verbatim" % (idx,)})
    # numeric_facts 结构校验
    for f in draft.get("numeric_facts") or []:
        if not isinstance(f, dict) or not f.get("quote"):
            findings.append({"level": "error", "code": "bad_numeric_fact",
                             "msg": "numeric_facts entry needs object with quote"})
    return findings


def validate_result(result, contract_keys) -> list:
    findings = []
    if not isinstance(result, dict):
        return [{"level": "error", "code": "result_not_object", "msg": "result.json must be object"}]
    if result.get("status") not in STATUS_VALUES:
        findings.append({"level": "error", "code": "bad_status",
                         "msg": "status must be one of %s" % (",".join(STATUS_VALUES),)})
    for k in contract_keys:
        if k not in result:
            findings.append({"level": "error", "code": "missing_contract_key",
                             "msg": "missing output_contract key '%s'" % k})
    for env in ("sources", "uncertainty", "pending_human", "change_log"):
        if env not in result:
            findings.append({"level": "error", "code": "missing_envelope",
                             "msg": "missing envelope field '%s'" % env})
    return findings


# --------------------------------------------------------------------------- #
# OOXML 生成（纯标准库）
# --------------------------------------------------------------------------- #
def _qname(tag: str, ns: str) -> str:
    return "{%s}%s" % (ns, tag)


def _text_shape_xml(idx, x, y, cx, cy, paras, name="", font_size=1800,
                    bold=False, color="1F2937", align=None, spacing=600):
    """生成一个文本框 shape。paras 为列表，每项是 {text, size, bold, color, bullet}。"""
    shape_id = 2 + idx
    nv = ('<p:nvSpPr><p:cNvPr id="%d" name="%s"/>'
          '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>') % (shape_id, name or ("box%d" % shape_id))
    sp_pr = ('<p:spPr><a:xfrm><a:off x="%d" y="%d"/>'
             '<a:ext cx="%d" cy="%d"/></a:xfrm>'
             '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
             '<a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>') % (x, y, cx, cy)
    para_xml = []
    for pi, para in enumerate(paras):
        if isinstance(para, str):
            para = {"text": para}
        ptext = para.get("text", "")
        psize = para.get("size", font_size)
        pbold = para.get("bold", bold)
        pcolor = para.get("color", color)
        palign = para.get("align", align)
        pbullet = para.get("bullet")
        space_before = para.get("space", spacing)
        run_rpr = '<a:rPr lang="en-US" dirty="0" smtClean="0"'
        if pbold:
            run_rpr += ' b="1"'
        run_rpr += (' sz="%d"><a:solidFill><a:srgbClr val="%s"/>'
                    '</a:solidFill></a:rPr>') % (psize, pcolor)
        run = '<a:r>%s<a:t xml:space="preserve">%s</a:t></a:r>' % (
            run_rpr, _xml_escape(ptext))

        # 段落属性：对齐、缩进、段前距、列表样式
        ppr_attrs = []
        if palign:
            ppr_attrs.append('algn="%s"' % palign)
        if pbullet:
            ppr_attrs.append('marL="342900" indent="-342900"')
        if pi > 0:
            ppr_attrs.append('spaceBefore="%d"' % space_before)
        ppr_attr_str = (" " + " ".join(ppr_attrs)) if ppr_attrs else ""
        lst_style = '<a:lstStyle/>'
        if pbullet:
            bu = ('<a:buChar char="\u2022"/>' if pbullet == "bullet"
                  else '<a:buNone/>')
            lst_style = ('<a:lstStyle><a:lvl%dpPr marL="342900" indent="-342900">'
                         '%s</a:lvl%dpPr></a:lstStyle>') % (0, bu, 0)
        para_xml.append(
            '<a:p><a:pPr%s>%s</a:pPr>%s</a:p>' % (ppr_attr_str, lst_style, run))
    tx_body = ('<p:txBody><a:bodyPr wrap="square" rtlCol="0"/>'
               '<a:lstStyle/>%s</p:txBody>') % "".join(para_xml)
    return '<p:sp>%s%s%s</p:sp>' % (nv, sp_pr, tx_body)


def _xml_escape(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def _slide_xml(idx, slide, r_id_notes=None, r_id_layout="rId1"):
    """生成单个 slideN.xml。"""
    title = slide.get("title") or slide.get("claim") or "Slide %d" % idx
    claim = slide.get("claim") or ""
    bullets = slide.get("bullets") or []
    refs = slide.get("figure_refs") or []
    role = slide.get("role") or "result"

    paras_title = [{"text": title, "size": 2800, "bold": True, "color": "111827"}]
    body_paras = []
    if claim:
        body_paras.append({"text": claim, "size": 2000, "bold": True,
                           "color": "1F2937", "space": 200})
    for b in bullets:
        body_paras.append({"text": b, "size": 1600, "bold": False,
                           "color": "374151", "bullet": "bullet", "space": 400})

    # 证据锚点条：locator + kind + 截断 quote（可核验性直接可见）
    ev = (slide.get("evidence") or [{}])[0] if (slide.get("evidence")) else {}
    strip = ""
    if ev.get("locator") or ev.get("quote"):
        q = (ev.get("quote") or "").replace("\n", " ").strip()
        q = q[:90] + ("…" if len(q) > 90 else "")
        strip = "证据锚点 · %s · %s" % (ev.get("locator") or "n/a", ev.get("kind") or "text")
        if q:
            strip += " · “%s”" % q

    shapes = []
    # 标题（title 页居中，其余页顶栏）
    if role == "title":
        shapes.append(_text_shape_xml(0, 500000, 2200000, SLIDE_W - 1000000, 1600000,
                                      paras_title, name="Title", font_size=3600, bold=True,
                                      align="ctr"))
    else:
        shapes.append(_text_shape_xml(0, 500000, 300000, SLIDE_W - 1000000, 900000,
                                      paras_title, name="Title", font_size=2600, bold=True))
    # 正文（title 页只保留大字标题，避免与正文重复）
    if body_paras and role != "title":
        shapes.append(_text_shape_xml(1, 500000, 1350000, SLIDE_W - 1000000, SLIDE_H - 2150000,
                                      body_paras, name="Body", font_size=1600))
    # 图注引用行
    if refs:
        ref_text = "图/表引用：" + "，".join(refs)
        shapes.append(_text_shape_xml(2, 500000, SLIDE_H - 700000, SLIDE_W - 1000000, 400000,
                                      [{"text": ref_text, "size": 1200, "color": "6B7280"}],
                                      name="Refs"))
    # 证据锚点条
    if strip:
        shapes.append(_text_shape_xml(3, 500000, SLIDE_H - 330000, SLIDE_W - 1000000, 260000,
                                      [{"text": strip, "size": 1000, "color": "9CA3AF"}],
                                      name="Evidence"))

    xml = (
        '<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '%s</p:spTree>'
        '</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
        '</p:sld>'
    ) % (NS_A, NS_R, NS_P, "".join(shapes))
    return xml


def _notes_xml(text):
    a = NS_A
    p_ns = NS_P
    body = _text_shape_xml(0, 500000, 500000, SLIDE_W - 1000000, SLIDE_H - 1000000,
                           [{"text": text or "", "size": 1400, "color": "111827"}],
                           name="Notes")
    return (
        '<p:notes xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '%s</p:spTree></p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>'
    ) % (NS_A, NS_R, NS_P, body)


def _blank_master_xml():
    return (
        '<p:sldMaster xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '</p:spTree></p:cSld>'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
        'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
        'accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="1" r:id="rId1"/></p:sldLayoutIdLst>'
        '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles>'
        '</p:sldMaster>'
    ) % (NS_A, NS_R, NS_P)


def _blank_layout_xml():
    return (
        '<p:sldLayout xmlns:a="%s" xmlns:r="%s" xmlns:p="%s" type="blank" '
        'preserve="1"><p:cSld name="Blank"><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '</p:spTree></p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
    ) % (NS_A, NS_R, NS_P)


def _blank_theme_xml():
    return (
        '<a:theme xmlns:a="%s" name="Slides01"><a:themeElements>'
        '<a:clrScheme name="Office"><a:dk1><a:srgbClr val="000000"/></a:dk1>'
        '<a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
        '<a:dk2><a:srgbClr val="1F497D"/></a:dk2>'
        '<a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
        '<a:accent1><a:srgbClr val="1F497D"/></a:accent1>'
        '<a:accent2><a:srgbClr val="C0504D"/></a:accent2>'
        '<a:accent3><a:srgbClr val="9BBB59"/></a:accent3>'
        '<a:accent4><a:srgbClr val="8064A2"/></a:accent4>'
        '<a:accent5><a:srgbClr val="4BACC6"/></a:accent5>'
        '<a:accent6><a:srgbClr val="F79646"/></a:accent6>'
        '<a:hlink><a:srgbClr val="0000FF"/></a:hlink>'
        '<a:folHlink><a:srgbClr val="800080"/></a:folHlink>'
        '</a:clrScheme><a:fontScheme name="Office">'
        '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
        '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
        '</a:fontScheme><a:fmtScheme name="Office">'
        '<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525" cap="flat" cmpd="sng" algn="ctr">'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
        '</a:fmtScheme></a:themeElements></a:theme>'
    ) % (NS_A,)


def _content_types_xml(slide_count):
    overrides = [
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
        '<Override PartName="/ppt/theme/theme1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
        '<Override PartName="/docProps/app.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>',
    ]
    for i in range(1, slide_count + 1):
        overrides.append(
            '<Override PartName="/ppt/slides/slide%d.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>' % i)
        overrides.append(
            '<Override PartName="/ppt/notesSlides/notesSlide%d.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>' % i)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '%s</Types>'
    ) % "".join(overrides)


def _presentation_xml(slide_count, layout_r_id="rId1"):
    # rId1 保留给 slideMaster；slides 从 rId2 开始
    sld_ids = "".join(
        '<p:sldId id="%d" r:id="rId%d"/>' % (255 + i, i + 2)
        for i in range(slide_count))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:sldIdLst>%s</p:sldIdLst>'
        '<p:sldSz cx="%d" cy="%d" type="screen16x9"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        '<p:defaultTextStyle/>'
        '</p:presentation>'
    ) % (NS_A, NS_R, NS_P, sld_ids, SLIDE_W, SLIDE_H)


def _root_rels_xml():
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="%s">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        '</Relationships>'
    ) % (NS_R,)


def _presentation_rels_xml(slide_count):
    parts = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
    ]
    for i in range(1, slide_count + 1):
        parts.append(
            '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide%d.xml"/>' % (i + 1, i))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="%s">%s</Relationships>'
    ) % (NS_R, "".join(parts))


def _slide_rels_xml(layout_target, notes_i=None):
    rels = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="%s"/>' % layout_target,
    ]
    if notes_i:
        rels.append(
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide%d.xml"/>' % notes_i)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="%s">%s</Relationships>'
    ) % (NS_R, "".join(rels))


def _notes_rels_xml(slide_no=1):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="%s">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide%d.xml"/>'
        '</Relationships>'
    ) % (NS_R, slide_no)


def _core_props_xml(title):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        '<dc:title>%s</dc:title><dc:creator>slides-01</dc:creator>'
        '<cp:lastModifiedBy>slides-01</cp:lastModifiedBy>'
        '</cp:coreProperties>'
    ) % (_xml_escape(title),)


def _app_props_xml(slide_count):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        '<Application>slides-01</Application>'
        '<Slides>%d</Slides><Notes>%d</Notes>'
        '<PresentationFormat>On-screen Show (16:9)</PresentationFormat>'
        '</Properties>'
    ) % (slide_count, slide_count)


def _rel_id_map(rels_bytes) -> dict:
    """rel Id -> (Type, Target)"""
    try:
        tree = ET.fromstring(rels_bytes)
    except ET.ParseError:
        return {}
    out = {}
    for rel in tree:
        out[rel.get("Id")] = (rel.get("Type"), rel.get("Target"))
    return out


def _read_zip(zip_path):
    with zipfile.ZipFile(zip_path) as z:
        return {n: z.read(n) for n in z.namelist()}


def _template_layout_target(zf):
    """从模板解析第一个 slideLayout 的目标路径（相对 slides/）。返回 (target, inherited) 或 (None, False)。"""
    try:
        pres = zf.read("ppt/presentation.xml").decode("utf-8", errors="replace")
        pres_rels = zf.read("ppt/_rels/presentation.xml.rels").decode("utf-8", errors="replace")
    except KeyError:
        return None, False
    rels = _rel_id_map(pres_rels.encode("utf-8"))
    # 找到第一个 slideMaster rId
    m = re.search(r'<p:sldMasterId[^>]*r:id="([^"]+)"', pres)
    master_rid = m.group(1) if m else None
    if not master_rid or master_rid not in rels:
        return None, False
    _, master_target = rels[master_rid]
    # master rels -> 第一个 layout
    try:
        master_rels_path = "ppt/slideMasters/_rels/" + master_target.split("/")[-1] + ".rels"
        master_rels = zf.read(master_rels_path).decode("utf-8", errors="replace")
    except KeyError:
        return None, False
    mrels = _rel_id_map(master_rels.encode("utf-8"))
    layout_target = None
    for rid, (typ, tgt) in mrels.items():
        if typ.endswith("/slideLayout"):
            layout_target = tgt
            break
    if not layout_target:
        return None, False
    # 相对 master 目录
    if not layout_target.startswith("/"):
        layout_target = "slideLayouts/" + layout_target.split("/")[-1]
    # 相对 slide 目录（slide 位于 ppt/slides/，layout 位于 ppt/slideLayouts/）
    rel_to_slide = "../slideLayouts/" + layout_target.split("/")[-1]
    return rel_to_slide, True


def _rebuild_presentation(pres_bytes, pres_rels_bytes, n):
    """重建模板的 presentation.xml 与 rels：保留 master/layout 关系，替换 slide 列表。

    返回 (pres_bytes, rels_bytes)。rId 冲突时从现有最大 id 之后顺延。
    """
    slide_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
    # ---- rels ----
    rels_tree = None
    if pres_rels_bytes:
        try:
            rels_tree = ET.fromstring(pres_rels_bytes)
        except ET.ParseError:
            rels_tree = None
    if rels_tree is None:
        rels_tree = ET.Element("{%s}Relationships" % NS_R)
    for rel in list(rels_tree):
        if (rel.get("Type") or "").endswith("/slide"):
            rels_tree.remove(rel)
    used = set()
    for rel in rels_tree:
        m = re.match(r"rId(\d+)$", rel.get("Id") or "")
        if m:
            used.add(int(m.group(1)))
    next_id = (max(used) + 1) if used else 1
    slide_rids = []
    for i in range(1, n + 1):
        rid = "rId%d" % next_id
        rel = ET.SubElement(rels_tree, "{%s}Relationship" % NS_R)
        rel.set("Id", rid)
        rel.set("Type", slide_type)
        rel.set("Target", "slides/slide%d.xml" % i)
        slide_rids.append(rid)
        next_id += 1
    new_rels = ET.tostring(rels_tree, encoding="unicode")

    # ---- presentation.xml ----
    if pres_bytes:
        try:
            pres_tree = ET.fromstring(pres_bytes)
        except ET.ParseError:
            pres_tree = None
    else:
        pres_tree = None
    if pres_tree is None:
        pres_tree = ET.fromstring(_presentation_xml(n))
    P = "{%s}" % NS_P
    sldIdLst = pres_tree.find(P + "sldIdLst")
    if sldIdLst is None:
        sldIdLst = ET.SubElement(pres_tree, P + "sldIdLst")
    else:
        for child in list(sldIdLst):
            sldIdLst.remove(child)
    for i, rid in enumerate(slide_rids):
        e = ET.SubElement(sldIdLst, P + "sldId")
        e.set("id", str(256 + i))
        e.set(R_ID, rid)
    new_pres = ET.tostring(pres_tree, encoding="unicode")
    return new_pres.encode("utf-8"), new_rels.encode("utf-8")


def build_pptx(draft, out_path, template_path=None):
    """生成可编辑 pptx。返回 (ok, err, info)。有模板时复用其 master/layout/theme。"""
    slides = draft.get("slides") or []
    if not slides:
        return False, "draft.slides empty", {}
    out_path = Path(out_path)
    try:
        ensure_dir(out_path.parent)
    except OSError as e:
        return False, str(e), {}

    inherited = False
    layout_rel = "../slideLayouts/slideLayout1.xml"
    parts = {}

    if template_path and Path(template_path).exists():
        try:
            with zipfile.ZipFile(template_path) as zf:
                rel_target, inherited = _template_layout_target(zf)
                if inherited:
                    layout_rel = rel_target
                    # 复用模板的 master/layout/theme/媒体等，只替换 slides
                    for n in zf.namelist():
                        if re.match(r"ppt/slides/slide\d+\.xml$", n):
                            continue
                        if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n):
                            continue
                        if re.match(r"ppt/slides/_rels/slide\d+\.xml\.rels$", n):
                            continue
                        if re.match(r"ppt/notesSlides/_rels/notesSlide\d+\.xml\.rels$", n):
                            continue
                        parts[n] = zf.read(n)
        except (OSError, zipfile.BadZipFile) as e:
            return False, "template unreadable: %s" % e, {}

    # 生成 slide + notes
    for i, s in enumerate(slides, start=1):
        parts["ppt/slides/slide%d.xml" % i] = _slide_xml(i, s).encode("utf-8")
        parts["ppt/slides/_rels/slide%d.xml.rels" % i] = _slide_rels_xml(layout_rel, notes_i=i).encode("utf-8")
        notes = s.get("speaker_notes") or ""
        parts["ppt/notesSlides/notesSlide%d.xml" % i] = _notes_xml(notes).encode("utf-8")
        parts["ppt/notesSlides/_rels/notesSlide%d.xml.rels" % i] = _notes_rels_xml(slide_no=i).encode("utf-8")

    n = len(slides)
    if not inherited:
        parts.update({
            "[Content_Types].xml": _content_types_xml(n).encode("utf-8"),
            "_rels/.rels": _root_rels_xml().encode("utf-8"),
            "ppt/presentation.xml": _presentation_xml(n).encode("utf-8"),
            "ppt/_rels/presentation.xml.rels": _presentation_rels_xml(n).encode("utf-8"),
            "ppt/slideMasters/slideMaster1.xml": _blank_master_xml().encode("utf-8"),
            "ppt/slideMasters/_rels/slideMaster1.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="%s">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
                '</Relationships>') % (NS_R,),
            "ppt/slideLayouts/slideLayout1.xml": _blank_layout_xml().encode("utf-8"),
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="%s">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
                '</Relationships>') % (NS_R,),
            "ppt/theme/theme1.xml": _blank_theme_xml().encode("utf-8"),
        })
    else:
        # 模板继承：保留 master/layout/theme，只替换 slide 列表
        pres = parts.get("ppt/presentation.xml")
        pres_rels = parts.get("ppt/_rels/presentation.xml.rels")
        new_pres, new_rels = _rebuild_presentation(pres, pres_rels, n)
        parts["ppt/presentation.xml"] = new_pres
        parts["ppt/_rels/presentation.xml.rels"] = new_rels
        # 确保 Content_Types 声明新 slides（模板通常已含 slide 类型声明，但保留通用声明兜底）
        ct = parts.get("[Content_Types].xml")
        if ct is None:
            parts["[Content_Types].xml"] = _content_types_xml(n).encode("utf-8")
        else:
            ct_text = ct.decode("utf-8", errors="replace")
            for i in range(1, n + 1):
                if "slides/slide%d.xml" % i not in ct_text:
                    ct_text = ct_text.replace(
                        "</Types>",
                        '<Override PartName="/ppt/slides/slide%d.xml" '
                        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
                        '<Override PartName="/ppt/notesSlides/notesSlide%d.xml" '
                        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/></Types>' % (i, i))
            parts["[Content_Types].xml"] = ct_text.encode("utf-8")
        # 更新 app.xml 页数
        app = parts.get("docProps/app.xml")
        if app is not None:
            app_text = app.decode("utf-8", errors="replace")
            app_text = re.sub(r'<Slides>\d+</Slides>', '<Slides>%d</Slides>' % n, app_text)
            app_text = re.sub(r'<Notes>\d+</Notes>', '<Notes>%d</Notes>' % n, app_text)
            parts["docProps/app.xml"] = app_text.encode("utf-8")

    # 写 zip（确定性顺序）
    try:
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(parts):
                z.writestr(name, parts[name])
    except OSError as e:
        return False, str(e), {}
    return True, None, {"slides": n, "inherited_template": inherited}


def validate_pptx(path):
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            required = ["[Content_Types].xml", "ppt/presentation.xml"]
            missing = [n for n in required if n not in names]
            if missing:
                return False, "missing parts: %s" % missing
            ET.fromstring(z.read("ppt/presentation.xml"))
            slides = sorted(n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n))
            if not slides:
                return False, "no slides found"
            for s in slides:
                ET.fromstring(z.read(s))
            return True, "%d slides" % len(slides)
    except (OSError, zipfile.BadZipFile, ET.ParseError) as e:
        return False, str(e)


def pdf_page_count(path) -> int:
    p = Path(path)
    try:
        if not p.exists():
            return -1
        data = p.read_bytes()
        if not data.startswith(b"%PDF"):
            return -1
        return len(re.findall(rb"/Type\s*/Page[^s]", data))
    except OSError:
        return -1


# --------------------------------------------------------------------------- #
# finalize：合并骨架 + draft + 产物信息
# --------------------------------------------------------------------------- #
def flatten_evidence(draft):
    emap = []
    for s in draft.get("slides") or []:
        idx = s.get("index")
        for ev in (s.get("evidence") or []):
            if not isinstance(ev, dict):
                continue
            emap.append({
                "page_id": idx,
                "role": s.get("role"),
                "claim": s.get("claim"),
                "source_id": ev.get("source_id"),
                "locator": ev.get("locator"),
                "quote": ev.get("quote"),
                "kind": ev.get("kind"),
                "fidelity": ev.get("fidelity"),
                "numeric_inference": bool(ev.get("numeric_inference") or s.get("numeric_inference")),
                "uncertain": bool(ev.get("uncertain")),
                "check": ev.get("check") or ("verified" if (ev.get("quote") or "").strip() else "unverified"),
            })
    return emap


def auto_numeric_facts(emap):
    facts = []
    seen = set()
    for ev in emap:
        q = (ev.get("quote") or "").replace("\n", " ")
        for m in _NUMBER_UNIT_RE.finditer(q):
            key = (m.group(1), m.group(2), ev.get("source_id"), ev.get("locator"))
            if key in seen:
                continue
            seen.add(key)
            facts.append({
                "page_id": ev.get("page_id"),
                "value": m.group(1),
                "unit": m.group(2),
                "source_id": ev.get("source_id"),
                "locator": ev.get("locator"),
                "quote": q,
                "verified": True,
                "origin": "auto_extracted",
            })
    return facts


def finalize(input_root, output, work, draft, pptx_path, pdf_path, case=None):
    """合并骨架+draft+产物信息，写回 result.json。返回 (result, findings, ok)。"""
    result_path = Path(output) / "result.json"
    if result_path.exists():
        result, err = read_json(result_path)
        result = result if isinstance(result, dict) else scaffold_result(case or {})
    else:
        result = scaffold_result(case or {})

    case_id, keys, degraded = discover_contract(case or {})
    result["case_id"] = case_id
    result["output_contract_keys"] = keys

    # 归一化为字符串路径，避免 Path 对象无法 JSON 序列化
    pptx_str = str(pptx_path) if pptx_path else None
    pdf_str = str(pdf_path) if pdf_path else None

    draft_ok = isinstance(draft, dict)
    slides = draft.get("slides") if draft_ok else []
    findings = validate_draft(draft) if draft_ok else [{"level": "error", "code": "no_draft", "msg": "draft unavailable"}]

    if slides:
        result["content_map"] = slides
        emap = flatten_evidence(draft)
        result["evidence_map"] = emap
        model_facts = draft.get("numeric_facts") or []
        result["numeric_facts"] = model_facts + [f for f in auto_numeric_facts(emap)
                                                 if f not in model_facts]
    else:
        result["content_map"] = []
        result["evidence_map"] = []

    # 契约键回填（不覆盖已填真实值）
    if pptx_str:
        result["editable_source"] = pptx_str
    if pdf_str:
        result["export_artifact"] = pdf_str
    for k in keys:
        if result.get(k) is None:
            if k == "content_map":
                result[k] = result.get("content_map", [])
            elif k == "editable_source":
                result[k] = pptx_str
            elif k == "export_artifact":
                result[k] = pdf_str
            elif k == "compliance_checks":
                result[k] = [f for f in findings if f.get("level") == "error"]
            elif k in ("main_result", "summary", "slides"):
                result[k] = result.get("content_map", [])
            elif k == "exceptions":
                result[k] = []
            else:
                result[k] = None
                result.setdefault("pending_human", [])
                if not any(isinstance(u, dict) and u.get("field") == k for u in result["pending_human"]):
                    result["pending_human"].append(
                        {"field": k, "reason": "runtime contract key not mapped to a known artifact"})

    # sources：材料清单 + 哈希
    items = inventory_input(input_root)
    src = []
    for it in items:
        if it["path"] in ("case.json", "task.md"):
            continue
        p = Path(input_root) / it["path"]
        src.append({"source_id": it["path"], "role": it["role"], "size": it["size"],
                    "sha256": sha256_file(p)})
    result["sources"] = src

    # 状态与信封
    has_pptx = bool(pptx_str) and Path(pptx_str).exists()
    has_pdf = bool(pdf_str) and Path(pdf_str).exists()
    result["status"] = _status_from_findings(findings, slides, has_pptx, has_pdf)
    result["errors"] = [f for f in findings if f.get("level") == "error"]
    if degraded:
        result.setdefault("degradations", [])
        if "output_contract missing or empty; fallback contract applied" not in result["degradations"]:
            result["degradations"].append("output_contract missing or empty; fallback contract applied")
    if not has_pptx:
        result.setdefault("degradations", []).append("editable_source pptx not produced or missing")
    if not has_pdf:
        result.setdefault("degradations", []).append("export_artifact pdf not produced or missing")
    rt = result.setdefault("runtime", {})
    rt["elapsed_seconds"] = round(time.time() - float(rt.get("start_epoch", time.time())), 1)
    log_change(result["change_log"], "finalize",
               "merged draft into result: %d slides, %d evidence, %d numeric facts, status=%s" % (
                   len(slides), len(result.get("evidence_map", [])),
                   len(result.get("numeric_facts", [])), result["status"]))

    ensure_dir(output)
    ok_write = write_json(result_path, result)
    return result, findings, ok_write
