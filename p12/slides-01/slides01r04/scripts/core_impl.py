#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 核心实现（纯 Python 标准库）。

设计立场（变体 #降级与不确定性）：
  1. 每条页级结论同时携带「证据溯源」（locator + 逐字 quote）与「置信度/保真度」标签；
     数值与单位无法逐字命中原文时，必须显式 numeric_inference=true，禁止静默改写。
  2. 缺失、无法核验、来源冲突的事实进入一等公民的 uncertainty / pending_human /
     limitations 台账；finalize 从台账推导诚实的 status，绝不把证据不足升级为 ok。
  3. PPTX 生成器用 zipfile + xml.etree 直接写 OOXML：提供模板时**保留**其
     master/layout/theme/notesMaster/docProps，新页面引用模板 layout 的 title/body
     占位符几何与字号层级，从而真正继承版式；无模板时生成最小合法 16:9 空白 deck。
  4. 提供确定性的 stdlib 文本 PDF 预览（仅作 office-renderer 不可用时的降级预览），
     页数与幻灯片数一致；权威导出由平台 office-renderer 完成。
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_OPC = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS_XML = "http://www.w3.org/XML/1998/namespace"
REL_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
REL_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
REL_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
REL_NOTES_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"
REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
REL_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"

UTF = "utf-8"
MAX_TEXT_BYTES = 2 * 1024 * 1024
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

ALLOWED_ROLES = {"title", "problem", "method", "result", "discussion", "conclusion",
                 "transition", "limitations"}
ALLOWED_FIDELITY = {"verbatim", "paraphrase", "numeric_inference", "inference"}
ALLOWED_KIND = {"figure", "table", "data", "equation", "schematic", "text", "method", "quote"}
ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
MAINLINE_ROLES = {"problem", "method", "result", "conclusion"}
FALLBACK_CONTRACT = ["case_id", "status", "editable_source", "export_artifact",
                     "content_map", "compliance_checks", "exceptions"]

SLIDE_16x9 = (12192000, 6858000)
MARGIN = 838200
DEFAULT_TITLE = (838200, 365125, 10515600, 1098550)
DEFAULT_BODY = (838200, 1647000, 10515600, 4935000)
NOTES_GEO = (685800, 685800, 5486400, 7772400)

_TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tex"}
_DOC_EXT = {".pdf", ".docx", ".pptx", ".xlsx"}
_IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}

_NUM_TOKEN = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|×10\^?-?\d+|[A-Za-zµμΩ°Å\u00b0]+\s*(?:/\s*[A-Za-zµμΩ°Å]+)?)?")

for _pref, _uri in (("a", NS_A), ("p", NS_P), ("r", NS_R)):
    ET.register_namespace(_pref, _uri)


# --------------------------------------------------------------------------- #
# 基础 IO / 容错
# --------------------------------------------------------------------------- #
def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def ensure_dir(path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def read_bytes(path, limit=MAX_TEXT_BYTES):
    p = Path(path)
    if not p.is_file():
        return None, f"not found: {p}"
    try:
        size = p.stat().st_size
    except OSError as e:
        return None, str(e)
    if size > limit:
        return None, f"oversize {size} bytes (limit {limit})"
    try:
        return p.read_bytes(), None
    except OSError as e:
        return None, str(e)


def _decode(data: bytes) -> str:
    for enc in (UTF, "utf-8-sig", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode(UTF, errors="replace")


def read_text(path, limit=MAX_TEXT_BYTES):
    data, err = read_bytes(path, limit)
    if err:
        return None, err
    return _decode(data), None


def read_json(path):
    data, err = read_bytes(path)
    if err:
        return None, err
    try:
        return json.loads(_decode(data)), None
    except json.JSONDecodeError as e:
        return None, f"bad json: {e}"


def write_json(path, obj) -> bool:
    try:
        ensure_dir(Path(path).parent)
        Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding=UTF)
        return True
    except OSError as e:
        print(f"[write_json] failed: {e}", file=sys.stderr)
        return False


def write_text(path, text) -> bool:
    try:
        ensure_dir(Path(path).parent)
        Path(path).write_text(text, encoding=UTF)
        return True
    except OSError as e:
        print(f"[write_text] failed: {e}", file=sys.stderr)
        return False


# --------------------------------------------------------------------------- #
# 契约发现 / 输入盘点
# --------------------------------------------------------------------------- #
def discover_contract(case):
    case = case if isinstance(case, dict) else {}
    case_id = (case.get("case_id") or case.get("caseId") or case.get("id")
               or case.get("armiId") or "unknown-case")
    oc = case.get("output_contract")
    degraded = False
    if isinstance(oc, dict):
        keys = [k for k in oc.keys() if isinstance(k, str)]
        if not keys:
            degraded = True
            keys = list(FALLBACK_CONTRACT)
    else:
        degraded = True
        keys = list(FALLBACK_CONTRACT)
    return str(case_id), keys, degraded


def inventory_input(root):
    root = Path(root)
    items = []
    if not root.is_dir():
        return items
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        ext = p.suffix.lower()
        if ext in _TEXT_EXT:
            kind = "text"
        elif ext in _DOC_EXT:
            kind = "document"
        elif ext in _IMG_EXT:
            kind = "image"
        else:
            kind = "other"
        items.append({"path": p.relative_to(root).as_posix(), "size": size,
                      "kind": kind, "ext": ext})
    return items


def scaffold_result(case, status="partial"):
    case_id, keys, degraded = discover_contract(case)
    result = {
        "case_id": case_id,
        "status": status,
        "editable_source": "presentation.pptx",
        "export_artifact": "presentation.pdf",
        "preview_artifact": "presentation_preview.pdf",
        "content_map": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {"started_at": _utc_now(), "finished_at": None, "seconds": None},
        "contract": {"keys": keys, "degraded": degraded},
    }
    for k in keys:
        if k not in result:
            result[k] = None
        else:
            result.setdefault("degradations", []).append(
                f"output_contract key '{k}' collides with envelope field; envelope value kept")
    return result


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def _finding(level, code, msg, where=None):
    f = {"level": level, "code": code, "message": msg}
    if where is not None:
        f["where"] = where
    return f


def _norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def _claim_numeric_verbatim(claim, quotes):
    """返回 claim 中未被任何 quote 逐字覆盖的数字 token 列表（启发式）。"""
    claim = _norm(claim)
    quotes_norm = [_norm(q) for q in quotes]
    missing = []
    for m in _NUM_TOKEN.finditer(claim):
        tok = re.sub(r"\s+", "", m.group(0))
        if tok and not any(tok in q.replace(" ", "") for q in quotes_norm):
            missing.append(tok)
    return missing


def _bullets_of(slide):
    raw = slide.get("bullet_points") or slide.get("bullets") or []
    out = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                out.append((str(item.get("text", "")), int(item.get("level", 0))))
            else:
                text = str(item)
                lvl = 1 if text.startswith("  - ") or text.startswith("  * ") else 0
                out.append((text.lstrip("-* ").strip(), lvl))
    return out


def validate_draft(draft):
    findings = []
    if not isinstance(draft, dict):
        return [_finding("error", "draft.not_object", "draft 必须是 JSON 对象")]
    slides = draft.get("slides")
    if not isinstance(slides, list) or not slides:
        findings.append(_finding("error", "draft.empty_slides", "slides 必须是非空列表"))
        return findings

    for i, s in enumerate(slides):
        where = f"slides[{i}]"
        if not isinstance(s, dict):
            findings.append(_finding("error", "slide.not_object", "slide 必须是对象", where))
            continue
        idx = s.get("index", i + 1)
        role = s.get("role")
        if role not in ALLOWED_ROLES:
            findings.append(_finding("error", "slide.bad_role",
                                     f"role 必须是 {sorted(ALLOWED_ROLES)} 之一，得到 {role!r}", where))
        claim = s.get("claim")
        if not isinstance(claim, str) or not claim.strip():
            findings.append(_finding("error", "slide.no_claim", "claim 必须是非空字符串", where))
        bullets = _bullets_of(s)
        if not bullets and not s.get("figure_refs"):
            findings.append(_finding("warn", "slide.no_body",
                                     "无要点且无图表引用，页面可能过空", where))
        if len(bullets) > 5:
            findings.append(_finding("warn", "slide.too_many_bullets",
                                     f"要点数 {len(bullets)} > 5，信息密度过高", where))
        if isinstance(claim, str) and len(claim) > 60:
            findings.append(_finding("warn", "slide.long_claim",
                                     f"claim 长度 {len(claim)} 字，建议 ≤ 60", where))

        evs = s.get("evidence")
        if not isinstance(evs, list) or not evs:
            if role in MAINLINE_ROLES or role in {"discussion", "limitations"}:
                findings.append(_finding("error", "slide.no_evidence",
                                         "主线/讨论/局限页必须至少有 1 条 evidence", where))
            else:
                findings.append(_finding("warn", "slide.no_evidence",
                                         "该页无 evidence（title/transition 可容忍）", where))
            evs = []

        quotes = []
        for j, e in enumerate(evs):
            w2 = f"{where}.evidence[{j}]"
            if not isinstance(e, dict):
                findings.append(_finding("error", "ev.not_object", "evidence 必须是对象", w2))
                continue
            for key in ("source_id", "locator", "quote"):
                if not isinstance(e.get(key), str) or not e[key].strip():
                    findings.append(_finding("error", f"ev.no_{key}",
                                             f"evidence.{key} 必须是非空字符串", w2))
            if e.get("kind") not in ALLOWED_KIND:
                findings.append(_finding("error", "ev.bad_kind",
                                         f"kind 必须是 {sorted(ALLOWED_KIND)} 之一，得到 {e.get('kind')!r}", w2))
            if e.get("fidelity") not in ALLOWED_FIDELITY:
                findings.append(_finding("error", "ev.bad_fidelity",
                                         f"fidelity 必须是 {sorted(ALLOWED_FIDELITY)} 之一", w2))
            if e.get("quote"):
                quotes.append(e["quote"])
            if e.get("kind") == "schematic" and e.get("fidelity") not in ("paraphrase", "inference"):
                findings.append(_finding("warn", "ev.schematic_as_data",
                                         "schematic 不应以 verbatim 充当实验数据，建议改 fidelity=paraphrase", w2))

        if isinstance(claim, str) and quotes:
            missing = _claim_numeric_verbatim(claim, quotes)
            if missing and not s.get("numeric_inference"):
                findings.append(_finding("warn", "slide.numeric_not_verbatim",
                                         f"claim 中数字 {missing} 未逐字出现在 quote，建议 numeric_inference=true", where))

        notes = s.get("speaker_notes")
        if notes and isinstance(claim, str) and _norm(notes) in (_norm(claim), _norm(" ".join(b[0] for b in bullets))):
            findings.append(_finding("warn", "slide.notes_duplicate",
                                     "speaker_notes 与页面文字逐字重复", where))

    cf = draft.get("contract_fill")
    if cf is not None and not isinstance(cf, dict):
        findings.append(_finding("error", "draft.bad_contract_fill", "contract_fill 必须是对象"))
    for name in ("uncertainty", "pending_human", "limitations", "sources"):
        v = draft.get(name)
        if v is not None and not isinstance(v, list):
            findings.append(_finding("warn", f"draft.{name}_not_list", f"{name} 应为列表"))
    return findings


def validate_result(result, contract_keys):
    findings = []
    if not isinstance(result, dict):
        return [_finding("error", "result.not_object", "result.json 必须是对象")]
    if result.get("case_id") in (None, ""):
        findings.append(_finding("error", "result.no_case_id", "缺少 case_id"))
    if result.get("status") not in ALLOWED_STATUS:
        findings.append(_finding("error", "result.bad_status",
                                 f"status 必须是 {sorted(ALLOWED_STATUS)} 之一"))
    for k in contract_keys:
        if k not in result:
            findings.append(_finding("error", "result.missing_contract_key",
                                     f"缺少 output_contract 键 {k!r}"))
        elif result.get(k) in (None, ""):
            findings.append(_finding("warn", "result.empty_contract_key",
                                     f"output_contract 键 {k!r} 未填充"))
    for k in ("sources", "uncertainty", "change_log"):
        if not isinstance(result.get(k), list):
            findings.append(_finding("warn", f"result.{k}_not_list", f"{k} 应为列表"))
    return findings


# --------------------------------------------------------------------------- #
# 状态推导（不编造：由证据台账决定）
# --------------------------------------------------------------------------- #
def compute_status(draft, contract_complete, artifacts_ok, errors=None):
    slides = draft.get("slides") or []
    if errors:
        return "input_error"
    if not slides:
        return "insufficient_evidence"
    mainline = [s for s in slides if s.get("role") in MAINLINE_ROLES]
    evidenced = sum(1 for s in mainline
                    if any((e.get("quote") for e in (s.get("evidence") or []))))
    has_result = any(s.get("role") == "result" for s in mainline)
    if len(mainline) < 3 or evidenced < 2 or not has_result:
        return "insufficient_evidence"
    blocking = [g for g in (draft.get("uncertainty") or [])
                if str(g.get("severity", "")).lower() == "blocking"]
    low_mainline = [s for s in mainline
                    if (s.get("evidence") and
                        all(e.get("confidence") == "low" for e in s["evidence"]))]
    if blocking or not contract_complete or not artifacts_ok or low_mainline:
        return "partial"
    return "ok"


# --------------------------------------------------------------------------- #
# XML 构造工具
# --------------------------------------------------------------------------- #
def _el(tag, parent=None, attrib=None, text=None):
    e = ET.Element(tag, attrib or {})
    if text is not None:
        e.text = text
    if parent is not None:
        parent.append(e)
    return e


def _sub(parent, tag, attrib=None, text=None):
    return _el(tag, parent, attrib, text)


def _xml_bytes(root):
    return (XML_DECL + ET.tostring(root, encoding="unicode")).encode(UTF)


def _group_prs(spTree):
    nv = _sub(spTree, f"{{{NS_P}}}nvGrpSpPr")
    _sub(nv, f"{{{NS_P}}}cNvPr", {"id": "1", "name": ""})
    _sub(nv, f"{{{NS_P}}}cNvGrpSpPr")
    _sub(nv, f"{{{NS_P}}}nvPr")
    grp = _sub(spTree, f"{{{NS_P}}}grpSpPr")
    xfrm = _sub(grp, f"{{{NS_A}}}xfrm")
    _sub(xfrm, f"{{{NS_A}}}off", {"x": "0", "y": "0"})
    _sub(xfrm, f"{{{NS_A}}}ext", {"cx": "0", "cy": "0"})
    _sub(xfrm, f"{{{NS_A}}}chOff", {"x": "0", "y": "0"})
    _sub(xfrm, f"{{{NS_A}}}chExt", {"cx": "0", "cy": "0"})


def _geometry(parent, geo):
    xfrm = _sub(parent, f"{{{NS_A}}}xfrm")
    _sub(xfrm, f"{{{NS_A}}}off", {"x": str(geo[0]), "y": str(geo[1])})
    _sub(xfrm, f"{{{NS_A}}}ext", {"cx": str(geo[2]), "cy": str(geo[3])})


def _rect(parent):
    g = _sub(parent, f"{{{NS_A}}}prstGeom", {"prst": "rect"})
    _sub(g, f"{{{NS_A}}}avLst")


def _run_text(parent, text):
    r = _sub(parent, f"{{{NS_A}}}r")
    _sub(r, f"{{{NS_A}}}rPr", {"lang": "en-US"})
    _sub(r, f"{{{NS_A}}}t", {f"{{{NS_XML}}}space": "preserve"}, text)


def _placeholder_shape(spTree, sid, name, ph_type, ph_idx, geo, paras):
    sp = _sub(spTree, f"{{{NS_P}}}sp")
    nv = _sub(sp, f"{{{NS_P}}}nvSpPr")
    _sub(nv, f"{{{NS_P}}}cNvPr", {"id": str(sid), "name": name})
    _sub(nv, f"{{{NS_P}}}cNvSpPr", {"txBox": "1"})
    nvPr = _sub(nv, f"{{{NS_P}}}nvPr")
    phattr = {"type": ph_type}
    if ph_idx is not None:
        phattr["idx"] = str(ph_idx)
    _sub(nvPr, f"{{{NS_P}}}ph", phattr)
    spPr = _sub(sp, f"{{{NS_P}}}spPr")
    _geometry(spPr, geo)
    _rect(spPr)
    txBody = _sub(sp, f"{{{NS_P}}}txBody")
    _sub(txBody, f"{{{NS_A}}}bodyPr")
    for text, lvl in paras:
        p = _sub(txBody, f"{{{NS_A}}}p")
        _sub(p, f"{{{NS_A}}}pPr", {"lvl": str(lvl)})
        if text:
            _run_text(p, text)


def _picture(spTree, sid, rel_id, geo):
    pic = _sub(spTree, f"{{{NS_P}}}pic")
    nv = _sub(pic, f"{{{NS_P}}}nvPicPr")
    _sub(nv, f"{{{NS_P}}}cNvPr", {"id": str(sid), "name": "Figure"})
    cNvPic = _sub(nv, f"{{{NS_P}}}cNvPicPr")
    _sub(cNvPic, f"{{{NS_A}}}picLocks", {"noChangeAspect": "1"})
    _sub(nv, f"{{{NS_P}}}nvPr")
    bf = _sub(pic, f"{{{NS_P}}}blipFill")
    _sub(bf, f"{{{NS_A}}}blip", {f"{{{NS_R}}}embed": rel_id})
    st = _sub(bf, f"{{{NS_A}}}stretch")
    _sub(st, f"{{{NS_A}}}fillRect")
    spPr = _sub(pic, f"{{{NS_P}}}spPr")
    _geometry(spPr, geo)
    _rect(spPr)


def _slide_xml(slide, layout_geoms, slide_size, image_rel_id):
    has_image = bool(image_rel_id)
    title_g, body_g, img_g = _resolve_geoms(layout_geoms, slide_size, has_image)
    sld = ET.Element(f"{{{NS_P}}}sld")
    cSld = _sub(sld, f"{{{NS_P}}}cSld")
    spTree = _sub(cSld, f"{{{NS_P}}}spTree")
    _group_prs(spTree)

    title = str(slide.get("title") or "").strip() or (slide.get("claim") or "")
    _placeholder_shape(spTree, 2, "Title", "title", None, title_g, [(title, 0)])

    bullets = _bullets_of(slide)
    if not bullets:
        bullets = [(str(slide.get("claim") or ""), 0)]
    _placeholder_shape(spTree, 3, "Content Placeholder", "body", 1, body_g, bullets)

    if image_rel_id:
        _picture(spTree, 4, image_rel_id, img_g)

    ovr = _sub(sld, f"{{{NS_P}}}clrMapOvr")
    _sub(ovr, f"{{{NS_A}}}masterClrMapping")
    return sld


def _notes_xml(slide):
    notes = ET.Element(f"{{{NS_P}}}notes")
    cSld = _sub(notes, f"{{{NS_P}}}cSld")
    spTree = _sub(cSld, f"{{{NS_P}}}spTree")
    _group_prs(spTree)
    txt = str(slide.get("speaker_notes") or "").strip()
    paras = [(txt, 0)] if txt else []
    _placeholder_shape(spTree, 2, "Notes Placeholder", "body", 1, NOTES_GEO, paras)
    ovr = _sub(notes, f"{{{NS_P}}}clrMapOvr")
    _sub(ovr, f"{{{NS_A}}}masterClrMapping")
    return notes


def _resolve_geoms(layout_geoms, slide_size, has_image):
    title = layout_geoms.get("title") or DEFAULT_TITLE
    body = list(layout_geoms.get("body") or DEFAULT_BODY)
    if not has_image:
        return title, tuple(body), None
    w, _h = slide_size
    inner = w - 2 * MARGIN
    body[2] = int(inner * 0.56)
    bx, by, bw, bh = body
    gap = int(inner * 0.06)
    img = (bx + bw + gap, by, inner - bw - gap, int(bh * 0.78))
    return title, tuple(body), img


# --------------------------------------------------------------------------- #
# 最小空白 deck（无模板时的兜底，16:9）
# --------------------------------------------------------------------------- #
def _minimal_parts():
    return {
        "[Content_Types].xml": _CT_BASE.encode(UTF),
        "_rels/.rels": _RELS_BASE.encode(UTF),
        "docProps/core.xml": _CORE_XML.encode(UTF),
        "docProps/app.xml": _APP_XML.encode(UTF),
        "ppt/presentation.xml": _presentation_xml(["rId1"], [("rId1", "256")],
                                                  *SLIDE_16x9).encode(UTF),
        "ppt/_rels/presentation.xml.rels": _presentation_rels(["rId1"], []).encode(UTF),
        "ppt/slideMasters/slideMaster1.xml": _MASTER_XML.encode(UTF),
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": _MASTER_RELS.encode(UTF),
        "ppt/slideLayouts/slideLayout1.xml": _LAYOUT_XML.encode(UTF),
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": _LAYOUT_RELS.encode(UTF),
        "ppt/theme/theme1.xml": _THEME_XML.encode(UTF),
        "ppt/notesMasters/notesMaster1.xml": _NOTES_MASTER_XML.encode(UTF),
        "ppt/notesMasters/_rels/notesMaster1.xml.rels": _NOTES_MASTER_RELS.encode(UTF),
        "ppt/presProps.xml": _PRES_PROPS.encode(UTF),
        "ppt/viewProps.xml": _VIEW_PROPS.encode(UTF),
        "ppt/tableStyles.xml": _TABLE_STYLES.encode(UTF),
    }


def _presentation_xml(master_rids, slides, cx, cy):
    masters = "".join(
        f'<p:sldMasterId id="{2147483648 + i}" r:id="{rid}"/>'
        for i, rid in enumerate(master_rids))
    entries = "".join(f'<p:sldId id="{sid}" r:id="{rid}"/>' for rid, sid in slides)
    return XML_DECL + (
        f'<p:presentation xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        f'<p:sldMasterIdLst>{masters}</p:sldMasterIdLst>'
        f'<p:sldIdLst>{entries}</p:sldIdLst>'
        f'<p:sldSz cx="{cx}" cy="{cy}"/>'
        f'<p:notesSz cx="6858000" cy="9144000"/>'
        f'</p:presentation>')


def _presentation_rels(master_rids, slide_rids, extra=()):
    rels = []
    rels.append(f'<Relationship Id="rIdTheme" Type="{REL_THEME}" Target="theme/theme1.xml"/>')
    rels.append(f'<Relationship Id="rIdPresProps" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/>')
    rels.append(f'<Relationship Id="rIdViewProps" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/>')
    rels.append(f'<Relationship Id="rIdTableStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>')
    rels.append(f'<Relationship Id="rIdNotesMaster" Type="{REL_NOTES_MASTER}" Target="notesMasters/notesMaster1.xml"/>')
    for rid in master_rids:
        rels.append(f'<Relationship Id="{rid}" Type="{REL_MASTER}" Target="slideMasters/slideMaster1.xml"/>')
    for rid in slide_rids:
        rels.append(f'<Relationship Id="{rid}" Type="{REL_SLIDE}" Target="slides/{rid}.xml"/>')
    for t in extra:
        rels.append(t)
    return XML_DECL + (
        f'<Relationships xmlns="{NS_OPC}">' + "".join(rels) + "</Relationships>")


_CT_BASE = XML_DECL + f'''<Types xmlns="{NS_CT}">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Default Extension="png" ContentType="image/png"/>
<Default Extension="jpeg" ContentType="image/jpeg"/>
<Default Extension="jpg" ContentType="image/jpeg"/>
<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>
<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>
<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>
<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>
<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>
<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>
<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>'''

_RELS_BASE = XML_DECL + f'''<Relationships xmlns="{NS_OPC}">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>'''

_CORE_XML = XML_DECL + '''<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>Academic Presentation</dc:title><dc:creator>slides-01</dc:creator></cp:coreProperties>'''

_APP_XML = XML_DECL + '''<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"><Application>slides-01</Application></Properties>'''

_MASTER_RELS = XML_DECL + f'''<Relationships xmlns="{NS_OPC}">
<Relationship Id="rId1" Type="{REL_LAYOUT}" Target="../slideLayouts/slideLayout1.xml"/>
<Relationship Id="rId2" Type="{REL_THEME}" Target="../theme/theme1.xml"/>
</Relationships>'''

_LAYOUT_RELS = XML_DECL + f'''<Relationships xmlns="{NS_OPC}">
<Relationship Id="rId1" Type="{REL_MASTER}" Target="../slideMasters/slideMaster1.xml"/>
</Relationships>'''

_NOTES_MASTER_RELS = XML_DECL + f'''<Relationships xmlns="{NS_OPC}">
<Relationship Id="rId1" Type="{REL_THEME}" Target="../theme/theme1.xml"/>
</Relationships>'''

_PRES_PROPS = XML_DECL + '<p:presentationPr xmlns:a="' + NS_A + '" xmlns:r="' + NS_R + '" xmlns:p="' + NS_P + '"/>'

_VIEW_PROPS = XML_DECL + '''<p:viewPr xmlns:a="''' + NS_A + '''" xmlns:r="''' + NS_R + '''" xmlns:p="''' + NS_P + '''">
<p:normalViewPr><p:restoredLeft sz="15620"/><p:restoredTop sz="94660"/></p:normalViewPr>
<p:slideViewPr><p:cSldViewPr><p:cViewPr varScale="1"><p:scale><a:sx n="100" d="100"/><a:sy n="100" d="100"/></p:scale><p:origin x="0" y="0"/></p:cViewPr><p:guideLst/></p:cSldViewPr></p:slideViewPr>
<p:notesTextViewPr><p:cViewPr><p:scale><a:sx n="100" d="100"/><a:sy n="100" d="100"/></p:scale><p:origin x="0" y="0"/></p:cViewPr></p:notesTextViewPr>
</p:viewPr>'''

_TABLE_STYLES = XML_DECL + '<a:tblStyleLst xmlns:a="' + NS_A + '" def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>'

# master / layout / notesMaster 的 body 占位符列表样式
_BODY_LSTSTYLE = '''<a:lstStyle>
<a:lvl1pPr marL="342900" indent="-342900"><a:buFont typeface="Arial"/><a:buChar char="&#8226;"/></a:lvl1pPr>
<a:lvl2pPr marL="742950" indent="-285750"><a:buFont typeface="Arial"/><a:buChar char="&#8211;"/></a:lvl2pPr>
<a:lvl3pPr marL="1143000" indent="-285750"><a:buFont typeface="Arial"/><a:buChar char="&#8226;"/></a:lvl3pPr>
</a:lstStyle>'''

_MASTER_XML = XML_DECL + f'''<p:sldMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">
<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>
<p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title Placeholder 1"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="838200" y="365125"/><a:ext cx="10515600" cy="1098550"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:pPr algn="l"/><a:r><a:rPr lang="en-US" sz="3200" b="1"/><a:t>Master title</a:t></a:r></a:p></p:txBody></p:sp>
<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body Placeholder 2"/><p:cNvSpPr/><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="838200" y="1647000"/><a:ext cx="10515600" cy="4935000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
<p:txBody><a:bodyPr/>{_BODY_LSTSTYLE}<a:p><a:pPr lvl="0"/><a:r><a:rPr lang="en-US" sz="2000"/><a:t>Body level 1</a:t></a:r></a:p></p:txBody></p:sp>
</p:spTree></p:cSld>
<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>
</p:sldMaster>'''

_LAYOUT_XML = XML_DECL + f'''<p:sldLayout xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}" type="obj">
<p:cSld name="Title and Content"><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="838200" y="365125"/><a:ext cx="10515600" cy="1098550"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US" sz="3200" b="1"/><a:t>Click to edit title</a:t></a:r></a:p></p:txBody></p:sp>
<p:sp><p:nvSpPr><p:cNvPr id="3" name="Content"/><p:cNvSpPr/><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="838200" y="1647000"/><a:ext cx="10515600" cy="4935000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
<p:txBody><a:bodyPr/>{_BODY_LSTSTYLE}<a:p><a:pPr lvl="0"/><a:r><a:rPr lang="en-US" sz="2000"/><a:t>Click to edit body</a:t></a:r></a:p></p:txBody></p:sp>
</p:spTree></p:cSld>
<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sldLayout>'''

_NOTES_MASTER_XML = XML_DECL + f'''<p:notesMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">
<p:cSld><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder"/><p:cNvSpPr/><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="685800" y="685800"/><a:ext cx="5486400" cy="7772400"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US" sz="1400"/><a:t>Notes</a:t></a:r></a:p></p:txBody></p:sp>
</p:spTree></p:cSld>
<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
</p:notesMaster>'''

_THEME_XML = XML_DECL + f'''<a:theme xmlns:a="{NS_A}" name="slides-01">
<a:themeElements>
<a:clrScheme name="Office">
<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>
<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>
<a:dk2><a:srgbClr val="1F497D"/></a:dk2>
<a:lt2><a:srgbClr val="EEECE1"/></a:lt2>
<a:accent1><a:srgbClr val="4F81BD"/></a:accent1>
<a:accent2><a:srgbClr val="C0504D"/></a:accent2>
<a:accent3><a:srgbClr val="9BBB59"/></a:accent3>
<a:accent4><a:srgbClr val="8064A2"/></a:accent4>
<a:accent5><a:srgbClr val="4BACC6"/></a:accent5>
<a:accent6><a:srgbClr val="F79646"/></a:accent6>
<a:hlink><a:srgbClr val="0000FF"/></a:hlink>
<a:folHlink><a:srgbClr val="800080"/></a:folHlink>
</a:clrScheme>
<a:fontScheme name="Office">
<a:majorFont><a:latin typeface="Calibri Light"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>
<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>
</a:fontScheme>
<a:fmtScheme name="Office">
<a:fillStyleLst>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr"><a:tint val="50000"/><a:satMod val="300000"/></a:schemeClr></a:gs><a:gs pos="100000"><a:schemeClr val="phClr"><a:shade val="100000"/><a:satMod val="200000"/></a:schemeClr></a:gs></a:gsLst><a:lin ang="16200000" scaled="1"/></a:gradFill>
<a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr"><a:shade val="100000"/><a:satMod val="130000"/></a:schemeClr></a:gs><a:gs pos="100000"><a:schemeClr val="phClr"><a:tint val="60000"/><a:satMod val="35000"/></a:schemeClr></a:gs></a:gsLst><a:lin ang="16200000" scaled="0"/></a:gradFill>
</a:fillStyleLst>
<a:lnStyleLst>
<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"><a:shade val="95000"/><a:satMod val="105000"/></a:schemeClr></a:solidFill><a:prstDash val="solid"/></a:ln>
<a:ln w="25400" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>
<a:ln w="38100" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>
</a:lnStyleLst>
<a:effectStyleLst>
<a:effectStyle><a:effectLst/></a:effectStyle>
<a:effectStyle><a:effectLst/></a:effectStyle>
<a:effectStyle><a:effectLst/></a:effectStyle>
</a:effectStyleLst>
<a:bgFillStyleLst>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr"><a:tint val="40000"/><a:satMod val="350000"/></a:schemeClr></a:gs><a:gs pos="100000"><a:schemeClr val="phClr"><a:shade val="80000"/><a:satMod val="200000"/></a:schemeClr></a:gs></a:gsLst><a:lin ang="16200000" scaled="1"/></a:gradFill>
<a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:schemeClr val="phClr"><a:tint val="80000"/><a:satMod val="300000"/></a:schemeClr></a:gs><a:gs pos="100000"><a:schemeClr val="phClr"><a:shade val="100000"/><a:satMod val="200000"/></a:schemeClr></a:gs></a:gsLst><a:lin ang="16200000" scaled="0"/></a:gradFill>
</a:bgFillStyleLst>
</a:fmtScheme>
</a:themeElements>
<a:objectDefaults/>
<a:extraClrSchemeLst/>
</a:theme>'''


# --------------------------------------------------------------------------- #
# 模板解析与复用
# --------------------------------------------------------------------------- #
def _is_pptx(parts):
    ct = parts.get("[Content_Types].xml", b"")
    return b"presentationml.presentation.main" in ct


def _read_part(parts, name, default=b""):
    return parts.get(name, default)


def _parse_rel_entries(rel_bytes):
    try:
        root = ET.fromstring(rel_bytes)
    except ET.ParseError:
        return []
    out = []
    for rel in root:
        out.append((rel.get("Id"), rel.get("Type"), rel.get("Target")))
    return out


def _master_info(parts):
    """返回 (presentation_rels 的 master 关系列表, sldSz)。"""
    pres = _read_part(parts, "ppt/presentation.xml")
    rels = _read_part(parts, "ppt/_rels/presentation.xml.rels")
    try:
        root = ET.fromstring(pres)
    except ET.ParseError:
        root = None
    sz = list(SLIDE_16x9)
    master_relids = []
    if root is not None:
        lst = root.find(f"{{{NS_P}}}sldMasterIdLst")
        if lst is not None:
            for m in lst:
                rid = m.get(f"{{{NS_R}}}id")
                if rid:
                    master_relids.append(rid)
        szel = root.find(f"{{{NS_P}}}sldSz")
        if szel is not None and szel.get("cx") and szel.get("cy"):
            sz = [int(szel.get("cx")), int(szel.get("cy"))]
    return master_relids, tuple(sz)


def _choose_layout(parts):
    """返回 (layout_target, layout_geoms)。layout_target 为相对 slide 的路径。"""
    master_names = sorted(n for n in parts
                          if re.fullmatch(r"ppt/slideMasters/slideMaster\d+\.xml", n))
    if not master_names:
        return "slideLayout1.xml", {}
    mname = master_names[0]
    rel_name = "ppt/slideMasters/_rels/" + mname.split("/")[-1].replace(".xml", ".xml.rels")
    rels = _parse_rel_entries(_read_part(parts, rel_name))
    layout_targets = [t for _i, ty, t in rels if ty == REL_LAYOUT and t]
    # 相对 slide 目录的布局路径
    candidates = []
    for t in layout_targets:
        name = "ppt/slideLayouts/" + t.split("/")[-1]
        if name in parts:
            candidates.append(name)
    if not candidates:
        candidates = sorted(n for n in parts
                            if re.fullmatch(r"ppt/slideLayouts/slideLayout\d+\.xml", n))
    # 评分标准：优先含 title+body 占位符的「Title and Content」版式
    best, best_geoms, best_score = None, {}, -1
    for name in candidates:
        geoms = _layout_placeholders(_read_part(parts, name))
        score = 0
        if geoms.get("title"):
            score += 2
        if geoms.get("body"):
            score += 2
        if geoms.get("body") and geoms.get("title"):
            score += 1
        if score > best_score:
            best, best_geoms, best_score = name, geoms, score
    if best is None:
        return "slideLayout1.xml", {}
    return best.split("/")[-1], best_geoms


def _layout_placeholders(xml_bytes):
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return {}
    tree = root.find(f".//{{{NS_P}}}spTree")
    out = {}
    if tree is None:
        return out
    for child in list(tree):
        if child.tag not in (f"{{{NS_P}}}sp", f"{{{NS_P}}}pic"):
            continue
        ph = child.find(f".//{{{NS_P}}}ph")
        if ph is None:
            continue
        ptype = ph.get("type") or ("idx" + (ph.get("idx") or ""))
        geo = None
        xfrm = child.find(f".//{{{NS_A}}}xfrm")
        if xfrm is not None:
            off = xfrm.find(f"{{{NS_A}}}off")
            ext = xfrm.find(f"{{{NS_A}}}ext")
            if off is not None and ext is not None and all(
                    x is not None for x in (off.get("x"), off.get("y"),
                                            ext.get("cx"), ext.get("cy"))):
                geo = (int(off.get("x")), int(off.get("y")),
                       int(ext.get("cx")), int(ext.get("cy")))
        out[str(ptype)] = geo
    return out


def _ensure_notes_master(parts):
    """返回 notesMaster 文件名；模板缺失时注入一个最小 notesMaster。"""
    rels = _parse_rel_entries(_read_part(parts, "ppt/_rels/presentation.xml.rels"))
    for _rid, ty, tgt in rels:
        if ty == REL_NOTES_MASTER and tgt:
            name = "ppt/notesMasters/" + tgt.split("/")[-1]
            if name in parts:
                return tgt.split("/")[-1]
    # 注入最小 notesMaster，主题指向包内实际 theme
    theme_target = None
    for n in sorted(parts):
        m = re.match(r"ppt/theme/theme\d+\.xml$", n)
        if m:
            theme_target = "../theme/" + n.split("/")[-1]
            break
    if not theme_target:
        parts["ppt/theme/theme1.xml"] = _THEME_XML.encode(UTF)
        theme_target = "../theme/theme1.xml"
    parts["ppt/notesMasters/notesMaster1.xml"] = _NOTES_MASTER_XML.encode(UTF)
    parts["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = (XML_DECL +
        f'<Relationships xmlns="{NS_OPC}"><Relationship Id="rId1" Type="{REL_THEME}" '
        f'Target="{theme_target}"/></Relationships>').encode(UTF)
    ct = parts.get("[Content_Types].xml", _CT_BASE).decode(UTF)
    if "notesMaster1.xml" not in ct:
        ct = ct.replace("</Types>",
            '<Override PartName="/ppt/notesMasters/notesMaster1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>'
            "</Types>")
        parts["[Content_Types].xml"] = ct.encode(UTF)
    return "notesMaster1.xml"


# --------------------------------------------------------------------------- #
# PPTX 构建
# --------------------------------------------------------------------------- #
def build_pptx(draft, out_path, template_path=None):
    out_path = Path(out_path)
    slides = draft.get("slides") or []
    warnings = []

    inherited = False
    parts = {}
    layout_target = "slideLayout1.xml"
    layout_geoms = {}
    master_rids = ["rId1"]
    slide_size = SLIDE_16x9
    notes_master_rel_id = "rIdNotesMaster"

    if template_path and Path(template_path).is_file():
        tdata, terr = read_bytes(template_path, limit=64 * 1024 * 1024)
        if terr is None:
            try:
                with zipfile.ZipFile(Path(template_path)) as z:
                    for n in z.namelist():
                        if not n.endswith("/"):
                            parts[n] = z.read(n)
            except (zipfile.BadZipFile, OSError) as e:
                warnings.append(f"template unreadable ({e}); fallback to blank deck")
                parts = {}
            if parts and _is_pptx(parts):
                inherited = True
                master_rids, slide_size = _master_info(parts)
                if not master_rids:
                    master_rids = ["rId1"]
                layout_target, layout_geoms = _choose_layout(parts)
                # 清理旧 slide/notesSlide，但保留 master/layout/theme/notesMaster
                drop = set()
                for n in parts:
                    if re.match(r"ppt/slides/slide\d+\.xml$", n) or \
                       re.match(r"ppt/slides/_rels/slide\d+\.xml\.rels$", n) or \
                       re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n) or \
                       re.match(r"ppt/notesSlides/_rels/notesSlide\d+\.xml\.rels$", n):
                        drop.add(n)
                for n in drop:
                    del parts[n]
            else:
                warnings.append("template is not a valid pptx; fallback to blank deck")
    if not parts:
        parts = _minimal_parts()

    notes_target = _ensure_notes_master(parts)

    # 相对 slide 的布局路径
    if not layout_target.startswith("slideLayout"):
        layout_target = layout_target.split("/")[-1]
    layout_rel_target = "../slideLayouts/" + layout_target

    n = len(slides)
    slide_rids = [f"slide{i + 1}" for i in range(n)]
    new_slide_names = []
    new_ct_overrides = []

    for i, s in enumerate(slides):
        base = f"slide{i + 1}"
        image_rel_id = None
        media_target = None
        img_path = s.get("image")
        if img_path:
            ip = Path(img_path)
            if ip.is_file():
                ib, ierr = read_bytes(ip, limit=20 * 1024 * 1024)
                if ierr is None:
                    ext = ip.suffix.lower().lstrip(".") or "png"
                    if ext == "jpg":
                        ext = "jpeg"
                    if ext not in ("png", "jpeg"):
                        warnings.append(
                            f"image not embedded (slide {i + 1}): unsupported ext .{ext}; "
                            f"only png/jpeg supported")
                    else:
                        media_name = f"ppt/media/{base}.{ext}"
                        parts[media_name] = ib
                        image_rel_id = "rId3"
                        media_target = "../media/" + media_name.split("/")[-1]
                        ct_text = parts.get("[Content_Types].xml", b"").decode(UTF)
                        if f'Extension="{ext}"' not in ct_text:
                            ct_text = ct_text.replace("</Types>",
                                f'<Default Extension="{ext}" ContentType="image/{ext}"/></Types>')
                            parts["[Content_Types].xml"] = ct_text.encode(UTF)
                else:
                    warnings.append(f"image not embedded (slide {i + 1}): {ierr}")
            else:
                warnings.append(f"image not found (slide {i + 1}): {img_path}")

        slide_xml = _slide_xml(s, layout_geoms, slide_size, image_rel_id)
        parts[f"ppt/slides/{base}.xml"] = _xml_bytes(slide_xml)
        rels = [(f'<Relationship Id="rId1" Type="{REL_LAYOUT}" Target="{layout_rel_target}"/>'),
                (f'<Relationship Id="rId2" Type="{REL_NOTES}" Target="../notesSlides/notes{base}.xml"/>')]
        if image_rel_id and media_target:
            rels.append(f'<Relationship Id="rId3" Type="{REL_IMAGE}" Target="{media_target}"/>')
        parts[f"ppt/slides/_rels/{base}.xml.rels"] = (XML_DECL +
            f'<Relationships xmlns="{NS_OPC}">' + "".join(rels) + "</Relationships>").encode(UTF)

        parts[f"ppt/notesSlides/notes{base}.xml"] = _xml_bytes(_notes_xml(s))
        parts[f"ppt/notesSlides/_rels/notes{base}.xml.rels"] = (XML_DECL +
            f'<Relationships xmlns="{NS_OPC}"><Relationship Id="rId1" Type="{REL_NOTES_MASTER}" Target="../notesMasters/{notes_target}"/></Relationships>').encode(UTF)

        new_slide_names.append(f"ppt/slides/{base}.xml")
        new_ct_overrides.append(f'<Override PartName="/ppt/slides/{base}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>')
        new_ct_overrides.append(f'<Override PartName="/ppt/notesSlides/notes{base}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>')

    # 重建 presentation.xml（保留模板的 master 引用与 sldSz）
    parts["ppt/presentation.xml"] = _presentation_xml(
        master_rids, [(r, str(256 + i)) for i, r in enumerate(slide_rids)],
        slide_size[0], slide_size[1]).encode(UTF)

    # 重建 presentation rels：保留模板非 slide 关系，追加新 slide 关系
    keep_rels = []
    if inherited:
        for rid, ty, tgt in _parse_rel_entries(_read_part(parts, "ppt/_rels/presentation.xml.rels")):
            if ty == REL_SLIDE:
                continue
            keep_rels.append(f'<Relationship Id="{rid}" Type="{ty}" Target="{tgt}"/>')
    extra = [f'<Relationship Id="{r}" Type="{REL_SLIDE}" Target="slides/{r}.xml"/>'
             for r in slide_rids]
    parts["ppt/_rels/presentation.xml.rels"] = (XML_DECL +
        f'<Relationships xmlns="{NS_OPC}">' + "".join(keep_rels + extra) +
        "</Relationships>").encode(UTF)

    # 重建 [Content_Types].xml
    ct_text = parts.get("[Content_Types].xml", _CT_BASE).decode(UTF)
    ct_text = re.sub(r'<Override PartName="/ppt/slides/slide\d+\.xml"[^/]*/>', "", ct_text)
    ct_text = re.sub(r'<Override PartName="/ppt/notesSlides/notesSlide\d+\.xml"[^/]*/>', "", ct_text)
    ct_text = ct_text.replace("</Types>", "".join(new_ct_overrides) + "</Types>")
    parts["[Content_Types].xml"] = ct_text.encode(UTF)

    try:
        ensure_dir(out_path.parent)
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(parts):
                z.writestr(name, parts[name])
    except OSError as e:
        return False, str(e), {"inherited_template": inherited,
                               "layout": layout_target, "warnings": warnings}

    return True, None, {"slides": n, "inherited_template": inherited,
                        "layout": layout_target, "warnings": warnings}


def validate_pptx(path):
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "[Content_Types].xml" not in names:
                return False, "missing [Content_Types].xml"
            pres = z.read("ppt/presentation.xml")
        root = ET.fromstring(pres)
        lst = root.find(f"{{{NS_P}}}sldIdLst")
        count = 0 if lst is None else len(list(lst))
        return True, f"{count} slides"
    except (zipfile.BadZipFile, OSError, ET.ParseError) as e:
        return False, str(e)


# --------------------------------------------------------------------------- #
# PDF 工具（stdlib，仅预览与页数校验）
# --------------------------------------------------------------------------- #
def _pdf_escape(s):
    return (s or "").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _latin1_or_blank(s):
    try:
        s.encode("latin-1")
        return s
    except UnicodeEncodeError:
        return ""


def pdf_page_count(path):
    p = Path(path)
    if not p.is_file():
        return -1
    try:
        data = p.read_bytes()
    except OSError:
        return -1
    if not data.startswith(b"%PDF"):
        return -1
    n = len(re.findall(rb"/Type\s*/Page[^s]", data))
    if n == 0:
        counts = [int(x) for x in re.findall(rb"/Count\s+(\d+)", data)]
        n = max(counts) if counts else 0
    return n


def build_pdf_preview(draft, out_path):
    """确定性文本预览（仅作 office-renderer 不可用时的降级）；页数 == 幻灯片数。"""
    slides = draft.get("slides") or []
    objects = []
    pages = []
    font_obj = 3

    for i, s in enumerate(slides):
        title = _latin1_or_blank(str(s.get("title") or s.get("claim") or ""))
        bullets = _bullets_of(s)
        body = _latin1_or_blank(" | ".join(b[0] for b in bullets[:5]))
        notes = _latin1_or_blank(str(s.get("speaker_notes") or ""))
        loc = _latin1_or_blank("; ".join(
            f"{e.get('source_id','?')} {e.get('locator','')}"
            for e in (s.get("evidence") or [])[:3]))
        lines = []
        lines.append(f"Slide {i + 1}: {title}")
        if body:
            lines.append(body)
        if loc:
            lines.append("Evidence: " + loc)
        if notes:
            lines.append("Notes: " + notes[:160])

        stream_parts = ["BT", "/F1 12 Tf", "50 780 Td"]
        for ln in lines:
            stream_parts.append(f"({_pdf_escape(ln)}) Tj")
            stream_parts.append("0 -18 Td")
        stream_parts.append("ET")
        content = "\n".join(stream_parts)

        content_obj = 4 + i * 2
        page_obj = 5 + i * 2
        objects.append((content_obj, f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}\nendstream"))
        objects.append((page_obj,
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_obj} 0 R >> >> /Contents {content_obj} 0 R >>"))
        pages.append(page_obj)

    page_tree = " ".join(f"{p} 0 R" for p in pages)
    objects.append((2, f"<< /Type /Pages /Kids [{page_tree}] /Count {len(pages)} >>"))
    objects.append((1, "<< /Type /Catalog /Pages 2 0 R >>"))
    objects.append((font_obj, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"))

    objects.sort(key=lambda t: t[0])
    body_lines = []
    offset_map = {}
    offset = 0
    for obj_id, content in objects:
        offset_map[obj_id] = offset
        body_lines.append(f"{obj_id} 0 obj\n{content}\nendobj\n")
        offset += len(body_lines[-1])
    body = "".join(body_lines)
    xref_pos = offset
    xref = [f"xref\n0 {len(objects) + 1}\n",
            "0000000000 65535 f \n"]
    for obj_id, _ in objects:
        xref.append(f"{offset_map[obj_id]:010d} 00000 n \n")
    trailer = (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
               f"startxref\n{xref_pos}\n%%EOF\n")

    try:
        ensure_dir(Path(out_path).parent)
        Path(out_path).write_bytes(("%PDF-1.4\n" + body + "".join(xref) + trailer).encode("latin-1"))
        return True, None
    except OSError as e:
        return False, str(e)


# --------------------------------------------------------------------------- #
# finalize：合并骨架 + draft + 产物信息
# --------------------------------------------------------------------------- #
def finalize(result, draft, contract_keys, pptx_path=None, pdf_path=None,
             preview_path=None, case_id=None):
    slides = draft.get("slides") or []
    result["case_id"] = case_id or result.get("case_id") or draft.get("case_id") or "unknown-case"

    # 回填 output_contract
    cf = draft.get("contract_fill") or {}
    for k in contract_keys:
        if k in cf:
            result[k] = cf[k]
    result["contract"]["keys"] = contract_keys

    result["content_map"] = [
        {"page": s.get("index", i + 1), "role": s.get("role"), "claim": s.get("claim"),
         "title": s.get("title"), "figure_refs": s.get("figure_refs") or [],
         "numeric_inference": bool(s.get("numeric_inference"))}
        for i, s in enumerate(slides)
    ]
    result["evidence_map"] = [
        {"page_id": s.get("index", i + 1), "role": s.get("role"), "claim": s.get("claim"),
         "numeric_inference": bool(s.get("numeric_inference")),
         "evidence": s.get("evidence") or []}
        for i, s in enumerate(slides)
    ]

    result["sources"] = draft.get("sources") or []
    result["uncertainty"] = draft.get("uncertainty") or []
    result["pending_human"] = draft.get("pending_human") or []
    result["limitations"] = draft.get("limitations") or []
    result["degradations"] = (draft.get("degradations") or []) + (result.get("degradations") or [])

    # 产物存在性与页数一致性
    checks = []
    artifacts_ok = True
    for key, path in (("editable_source", pptx_path), ("export_artifact", pdf_path),
                      ("preview_artifact", preview_path)):
        if path and Path(path).is_file():
            checks.append({"check": key, "ok": True, "detail": str(path)})
        else:
            checks.append({"check": key, "ok": False, "detail": "missing"})
            artifacts_ok = False
    if pptx_path and pdf_path and Path(pptx_path).is_file() and Path(pdf_path).is_file():
        pp = pdf_page_count(pdf_path)
        sp = len(slides)
        match = (pp == sp)
        checks.append({"check": "page_count_match", "ok": match,
                       "detail": f"pdf={pp} slides={sp}"})
        artifacts_ok = artifacts_ok and match
    result["compliance_checks"] = checks

    # 状态推导（诚实）
    contract_complete = all(result.get(k) not in (None, "") for k in contract_keys)
    derived = compute_status(draft, contract_complete, artifacts_ok, errors=result.get("errors"))
    override = draft.get("status_override")
    if isinstance(override, str) and override in ALLOWED_STATUS:
        result["status"] = override
        result.setdefault("change_log", []).append(
            {"at": _utc_now(), "event": "status_override", "value": override,
             "derived": derived, "reason": draft.get("status_reason") or "manual override"})
    else:
        result["status"] = derived

    result["runtime"]["finished_at"] = _utc_now()
    if result["runtime"].get("started_at"):
        try:
            t0 = _dt.datetime.fromisoformat(result["runtime"]["started_at"])
            result["runtime"]["seconds"] = max(0, int((_dt.datetime.now(_dt.timezone.utc) - t0).total_seconds()))
        except ValueError:
            result["runtime"]["seconds"] = None

    result["change_log"] = (result.get("change_log") or []) + (draft.get("change_log") or [])
    if not any(c.get("event") == "finalize" for c in result["change_log"]):
        result["change_log"].append({"at": _utc_now(), "event": "finalize",
                                     "status": result["status"]})
    return result


def render_report(result, draft, out_path):
    slides = draft.get("slides") or []
    lines = [
        "# slides-01 运行报告",
        "",
        f"- case_id: `{result.get('case_id')}`",
        f"- status: `{result.get('status')}`",
        f"- 幻灯片页数: {len(slides)}",
        f"- 运行时长: {result.get('runtime', {}).get('seconds')} s",
        "",
        "## 主线页序",
    ]
    for s in slides:
        lines.append(f"- p{s.get('index', '?')} [{s.get('role')}] {s.get('claim') or s.get('title')}")
    lines += ["", "## 证据映射摘要"]
    for s in slides:
        for e in (s.get("evidence") or []):
            fid = e.get("fidelity", "?")
            lines.append(f"- p{s.get('index','?')} {e.get('locator','')} ({fid}) "
                         f"quote={e.get('quote','')[:120]}")
    lines += ["", "## 不确定性与缺口"]
    for u in (result.get("uncertainty") or []):
        lines.append(f"- [U] {u}")
    for p in (result.get("pending_human") or []):
        lines.append(f"- [pending] {p}")
    for l in (result.get("limitations") or []):
        lines.append(f"- [limit] {l}")
    if result.get("degradations"):
        lines += ["", "## 降级记录"]
        for d in result["degradations"]:
            lines.append(f"- {d}")
    lines += ["", "## 产物", ]
    for k, v in [("editable_source", result.get("editable_source")),
                 ("export_artifact", result.get("export_artifact")),
                 ("preview_artifact", result.get("preview_artifact"))]:
        lines.append(f"- {k}: {v}")
    lines += ["", "## 复跑步骤",
              "1. `python3 -B scripts/main.py scaffold --input /input --output /app/output`",
              "2. 读材料写 `work/draft.json`（每页 claim/role/evidence + quote + 置信度）",
              "3. `python3 -B scripts/main.py build-pptx --draft work/draft.json --out /app/output/presentation.pptx [--template 模板]`",
              "4. 平台 office-renderer 导出 PDF，`pdf-pages` 校验页数一致",
              "5. `python3 -B scripts/main.py finalize ...` 合并并推导 status"]
    return write_text(out_path, "\n".join(lines) + "\n")
