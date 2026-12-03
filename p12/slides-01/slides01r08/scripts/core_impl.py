#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 核心实现：契约发现 / 证据溯源校验 / 纯标准库 PPTX 生成 / PDF 页数统计。

本模块只依赖 Python 标准库。PPTX 以 OOXML（zip + XML）方式直接生成，不依赖
python-pptx；有模板时复制模板包并沿用其 slideMaster / slideLayout / theme，
无模板时生成一份最小合法空白母版。
"""

from __future__ import annotations

import datetime
import json
import posixpath
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

# ----------------------------------------------------------------------------
# 常量与命名空间
# ----------------------------------------------------------------------------

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
for _prefix, _uri in NS.items():
    ET.register_namespace(_prefix, _uri)

XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

CT_PRESENTATION = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
CT_SLIDE_MASTER = "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
CT_SLIDE_LAYOUT = "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
CT_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
CT_CORE = "application/vnd.openxmlformats-package.core-properties+xml"
CT_APP = "application/vnd.openxmlformats-officedocument.extended-properties+xml"

REL_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
REL_SLIDE_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
REL_SLIDE_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
REL_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
REL_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"

INCH = 914400
SLIDE_RID_BASE = 1000  # 新幻灯片在 presentation.xml.rels 中的起始 rId

ALLOWED_ROLES = {
    "title", "problem", "background", "gap", "method", "result",
    "discussion", "limitation", "conclusion", "summary", "appendix",
}
ALLOWED_KINDS = {
    "figure", "table", "data", "schematic", "formula", "text", "quote",
    "appendix", "other",
}
ALLOWED_FIDELITY = {
    "verbatim", "paraphrase", "numeric_inference", "inference",
}

MAX_FILE_BYTES = 2 * 1024 * 1024

DEFAULT_CONTRACT_FIELDS = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]

# 常见「数字 + 单位」模式，用于检测 claim 中的数值是否逐字命中 quote。
NUM_PAT = re.compile(
    r"\d[\d,\.]*(?:\s*[eE×x][+-]?\d+)?\s*(?:%|‰|ppm|ppb|nm|µm|μm|um|mm|cm|m|km|"
    r"mg|µg|μg|ug|g|kg|mL|ml|L|l|mol|mM|µM|μM|uM|nM|pM|M|eV|keV|MeV|GeV|"
    r"V|mV|K|Hz|kHz|MHz|GHz|dB|W|kW|MW|AU|a\.u\.|a\.u|°C|℃|°|min|h|s|ms|ns|ps|"
    r"bit|byte|MB|GB|TB|fps|dpi|n|m/s|km/h)?"
)


def q(prefix: str, tag: str) -> str:
    return "{%s}%s" % (NS[prefix], tag)


def _has_cjk(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in s)


def _timestamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


# ----------------------------------------------------------------------------
# 通用文件 / JSON 工具
# ----------------------------------------------------------------------------

def read_json(path):
    """读 JSON：utf-8-sig 优先，坏编码/坏 JSON/超大文件均降级不抛异常。"""
    p = Path(path)
    if not p.is_file():
        return None, "missing file: %s" % path
    try:
        size = p.stat().st_size
    except OSError as exc:
        return None, "stat error: %s" % exc
    if size > MAX_FILE_BYTES:
        return None, "file too large (%d bytes > 2MB)" % size
    try:
        raw = p.read_bytes()
    except OSError as exc:
        return None, "read error: %s" % exc
    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad JSON: %s" % exc


def write_json(path, obj):
    p = Path(path)
    ensure_dir(p.parent)
    tmp = p.with_suffix(p.suffix + ".tmp")
    try:
        tmp.write_text(
            json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(p)
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def ensure_dir(path):
    try:
        Path(path).mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False


def read_text(path, max_bytes=MAX_FILE_BYTES):
    p = Path(path)
    if not p.is_file():
        return None, "missing file: %s" % path
    try:
        if p.stat().st_size > max_bytes:
            return None, "file too large"
        raw = p.read_bytes()
    except OSError as exc:
        return None, "read error: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), None


# ----------------------------------------------------------------------------
# 输入发现与输出契约
# ----------------------------------------------------------------------------

def discover_contract(case):
    """返回 (case_id, contract_keys, degraded)。字段名以 case 内 output_contract 为准。"""
    if not isinstance(case, dict):
        return "unknown-case", list(DEFAULT_CONTRACT_FIELDS), True
    case_id = case.get("case_id") or case.get("id") or "unknown-case"
    contract = case.get("output_contract")
    if isinstance(contract, dict):
        keys = [k for k in contract.keys()]
        return case_id, keys, False
    if isinstance(contract, list) and contract:
        keys = [str(k) for k in contract]
        return case_id, keys, False
    return case_id, list(DEFAULT_CONTRACT_FIELDS), True


def inventory_input(input_root):
    """扫描 /input，分类材料，返回清单；>2MB 文件跳过并记 degradation。"""
    root = Path(input_root)
    items = []
    degradations = []
    if not root.is_dir():
        return items, degradations
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        if rel.startswith(("work/", "output/")):
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        if size > MAX_FILE_BYTES:
            degradations.append({"path": rel, "reason": ">2MB skipped", "size": size})
            continue
        kind = _classify(rel)
        items.append({"path": rel, "size": size, "kind": kind})
    return items, degradations


def _classify(name: str) -> str:
    low = name.lower()
    if low.endswith(".pdf"):
        return "pdf"
    if low.endswith(".pptx"):
        return "template_pptx"
    if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
        return "image"
    if low.endswith(".svg"):
        return "svg"
    if low.endswith((".md", ".markdown")):
        return "markdown"
    if low.endswith(".json"):
        return "json"
    if low.endswith((".txt", ".text")):
        return "text"
    if low.endswith((".csv", ".tsv")):
        return "table"
    return "other"


def scaffold_result(case, status="partial"):
    """先落盘一版合法 partial 结果：契约字段全占位 + 信封字段。"""
    case_id, keys, degraded = discover_contract(case)
    result = {"case_id": case_id}
    for key in keys:
        if key not in result:
            result[key] = None
    now = _timestamp()
    result.update({
        "status": status,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"t": now, "action": "scaffold", "detail": "partial result skeleton"}],
        "runtime": {"started": now, "seconds": 0},
        "errors": [],
        "degradations": [],
        "exceptions": [],
        "evidence_map": [],
    })
    if degraded:
        result.setdefault("errors", []).append("output_contract missing/unparsable; fallback fields used")
    return result


# ----------------------------------------------------------------------------
# 证据溯源校验
# ----------------------------------------------------------------------------

def _numbers_in(text):
    if not text:
        return []
    return [m.group(0) for m in NUM_PAT.finditer(text)]


def _norm_for_match(s):
    s = re.sub(r"\s+", "", s)
    return s


def validate_draft(draft):
    """校验 draft.json（页级计划 + evidence_map）。返回 findings 列表。"""
    findings = []
    if not isinstance(draft, dict):
        return [{"level": "error", "code": "draft_not_dict", "message": "draft must be a JSON object", "page_id": None}]
    slides = draft.get("slides")
    if not isinstance(slides, list) or not slides:
        return [{"level": "error", "code": "no_slides", "message": "draft.slides must be a non-empty list", "page_id": None}]

    meta = draft.get("meta") if isinstance(draft.get("meta"), dict) else {}
    if not meta.get("title"):
        findings.append({"level": "warning", "code": "meta_title_missing", "message": "draft.meta.title missing", "page_id": None})

    seen_idx = set()
    for idx, s in enumerate(slides, start=1):
        page = s.get("index", idx)
        pid = page if isinstance(page, int) else idx
        if not isinstance(s, dict):
            findings.append({"level": "error", "code": "slide_not_dict", "message": "slide %d not an object" % idx, "page_id": pid})
            continue
        if pid in seen_idx:
            findings.append({"level": "error", "code": "duplicate_index", "message": "duplicate slide index %s" % pid, "page_id": pid})
        seen_idx.add(pid)

        role = s.get("role")
        if role not in ALLOWED_ROLES:
            findings.append({"level": "error", "code": "bad_role", "message": "role %r not in allowed set" % role, "page_id": pid})
        claim = s.get("claim") or ""
        title = s.get("title") or ""
        if not claim.strip():
            findings.append({"level": "error", "code": "claim_missing", "message": "slide claim missing", "page_id": pid})
        if not title.strip():
            findings.append({"level": "error", "code": "title_missing", "message": "slide title missing", "page_id": pid})
        if len(title.strip()) > 12:
            findings.append({"level": "warning", "code": "title_too_long", "message": "title length %d > 12 chars" % len(title.strip()), "page_id": pid})

        bullets = s.get("bullets") or []
        if len(bullets) > 5:
            findings.append({"level": "warning", "code": "too_many_bullets", "message": "%d bullets > 5" % len(bullets), "page_id": pid})

        evidence = s.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            findings.append({"level": "error", "code": "evidence_missing", "message": "slide evidence must be non-empty list", "page_id": pid})
            evidence = []
        for ei, ev in enumerate(evidence):
            if not isinstance(ev, dict):
                findings.append({"level": "error", "code": "evidence_not_dict", "message": "evidence %d not object" % ei, "page_id": pid})
                continue
            if not (ev.get("source_id") or "").strip():
                findings.append({"level": "error", "code": "evidence_source_id", "message": "evidence %d source_id missing" % ei, "page_id": pid})
            if not (ev.get("locator") or "").strip():
                findings.append({"level": "error", "code": "evidence_locator", "message": "evidence %d locator missing" % ei, "page_id": pid})
            if not (ev.get("quote") or "").strip():
                findings.append({"level": "error", "code": "evidence_quote", "message": "evidence %d quote empty" % ei, "page_id": pid})
            if ev.get("kind") not in ALLOWED_KINDS:
                findings.append({"level": "warning", "code": "bad_kind", "message": "evidence %d kind %r" % (ei, ev.get("kind")), "page_id": pid})
            if ev.get("fidelity") not in ALLOWED_FIDELITY:
                findings.append({"level": "warning", "code": "bad_fidelity", "message": "evidence %d fidelity %r" % (ei, ev.get("fidelity")), "page_id": pid})

        # 数值 + 单位逐字命中检查
        nums = _numbers_in(claim)
        quotes_norm = [_norm_for_match((e.get("quote") or "")) if isinstance(e, dict) else "" for e in evidence]
        for n in nums:
            nn = _norm_for_match(n)
            if not any(nn in qn for qn in quotes_norm):
                flagged = bool(s.get("numeric_inference"))
                lvl = "warning" if flagged else "error"
                msg = ("claim number %r not verbatim in any quote (explicitly marked numeric_inference)"
                       % n) if flagged else ("claim number %r not verbatim in any quote; add a verbatim quote or set numeric_inference=true" % n)
                findings.append({
                    "level": lvl, "code": "numeric_not_in_quote",
                    "message": msg,
                    "page_id": pid,
                })

        notes = s.get("speaker_notes") or ""
        if not notes.strip():
            findings.append({"level": "warning", "code": "notes_missing", "message": "speaker_notes missing", "page_id": pid})
        else:
            body = "\n".join([title] + [str(b) for b in bullets]).strip()
            if notes.strip() == body:
                findings.append({"level": "warning", "code": "notes_repeat_body", "message": "speaker_notes verbatim repeats body", "page_id": pid})

    # 主线顺序粗检：不允许出现 result 之后又出现 problem（允许 discussion/limitation 在 result 后）。
    order_rank = {"title": 0, "problem": 1, "background": 1, "gap": 1, "method": 2, "result": 3,
                  "discussion": 3, "limitation": 3, "conclusion": 4, "summary": 4, "appendix": 5}
    last_rank = 0
    for s in slides:
        r = order_rank.get((s or {}).get("role"), 0)
        if r < last_rank and (s or {}).get("role") in ("problem", "background", "gap", "method"):
            findings.append({"level": "warning", "code": "narrative_order", "message": "page %s appears after later-stage pages; check narrative order" % (s or {}).get("index"), "page_id": (s or {}).get("index")})
        last_rank = max(last_rank, r)

    return findings


def validate_result(result, contract_keys):
    findings = []
    if not isinstance(result, dict):
        return [{"level": "error", "code": "result_not_dict", "message": "result.json must be object", "page_id": None}]
    for key in contract_keys:
        if key not in result:
            findings.append({"level": "error", "code": "contract_key_missing", "message": "contract key %r missing" % key, "page_id": None})
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in result:
            findings.append({"level": "error", "code": "envelope_key_missing", "message": "envelope key %r missing" % key, "page_id": None})
    if result.get("status") not in ("ok", "partial", "insufficient_evidence", "input_error"):
        findings.append({"level": "error", "code": "bad_status", "message": "status %r invalid" % result.get("status"), "page_id": None})
    return findings


# ----------------------------------------------------------------------------
# PPTX 生成（纯标准库）
# ----------------------------------------------------------------------------

def _read_zip(path):
    try:
        with zipfile.ZipFile(path) as z:
            return {i.filename: z.read(i.filename) for i in z.infolist() if not i.is_dir()}
    except Exception:
        return None


def _write_zip(path, parts):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


def _rels_part_of(part):
    d = posixpath.dirname(part)
    b = posixpath.basename(part)
    return "%s/_rels/%s.rels" % (d, b)


def _resolve(base_dir, target):
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _parse_rels(data):
    try:
        root = ET.fromstring(data)
    except Exception:
        return []
    out = []
    for rel in root:
        out.append({"id": rel.get("Id"), "type": rel.get("Type"), "target": rel.get("Target")})
    return out


def _rels_of(parts, part):
    rp = _rels_part_of(part)
    if rp not in parts:
        return []
    return _parse_rels(parts[rp])


def _layout_ph_types(parts, part):
    try:
        root = ET.fromstring(parts[part])
    except Exception:
        return None
    types = []
    for el in root.iter():
        if el.tag == q("p", "ph"):
            types.append(el.get("type") or "body")
    return types


def _pick_layout(parts, pres_rels):
    """从模板发现并选择版式：优先空白版式，其次含 body 占位符的版式。"""
    candidates = []
    seen = set()

    def add(target, base):
        part = _resolve(base, target)
        if part in parts and part not in seen and part.startswith("ppt/slideLayouts/"):
            seen.add(part)
            phs = _layout_ph_types(parts, part)
            candidates.append((part, phs))

    for rel in pres_rels:
        t = rel["type"] or ""
        if t.endswith("/slideLayout"):
            add(rel["target"], "ppt")
        elif t.endswith("/slideMaster"):
            mpart = _resolve("ppt", rel["target"])
            if mpart in parts:
                for mrel in _rels_of(parts, mpart):
                    if (mrel["type"] or "").endswith("/slideLayout"):
                        add(mrel["target"], posixpath.dirname(mpart))

    if not candidates:
        return None
    def score(item):
        part, phs = item
        if phs is None:
            return 9
        if not phs:
            return 0  # 空白版式最优，避免布局占位符提示文字
        if "body" in phs:
            return 1
        if "title" in phs or "ctrTitle" in phs:
            return 2
        return 3
    candidates.sort(key=score)
    return candidates[0][0]


def _et_bytes(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def build_pptx(draft, out_path, template_path=None, media_root="/input"):
    slides = draft.get("slides") or []
    meta = draft.get("meta") if isinstance(draft.get("meta"), dict) else {}
    notes_by = {s.get("index", i + 1): s.get("speaker_notes") or "" for i, s in enumerate(slides)}
    figures = {s.get("index", i + 1): s.get("figure") for i, s in enumerate(slides)}

    if template_path:
        tpl = Path(template_path)
        if tpl.is_file():
            parts = _read_zip(tpl)
            if parts and "ppt/presentation.xml" in parts:
                ok, err, info = _build_with_template(parts, slides, meta, out_path, notes_by, figures, media_root)
                if ok:
                    return ok, err, info
                # 模板失败 → 回退空白 deck 并记录
                ok2, err2, info2 = _build_scratch(slides, meta, out_path, notes_by, figures, media_root)
                if ok2:
                    info2.setdefault("degradations", []).append("template inherit failed: %s; fell back to blank deck" % (err or "unknown"))
                    return ok2, err2, info2
                return ok2, err2, info2
    return _build_scratch(slides, meta, out_path, notes_by, figures, media_root)


def _figure_bytes(figure, media_root):
    if not isinstance(figure, dict):
        return None, None
    file = figure.get("file")
    if not file:
        return None, None
    p = Path(file)
    if not p.is_absolute():
        p = Path(media_root) / file
    if not p.is_file():
        return None, None
    ext = p.suffix.lower().lstrip(".")
    if ext not in ("png", "jpg", "jpeg"):
        return None, None
    try:
        return p.read_bytes(), ("jpeg" if ext in ("jpg", "jpeg") else "png")
    except OSError:
        return None, None


def _run_xml(text, size_pt, bold=False, color="tx1", typeface="+mn-lt"):
    lang = "zh-CN" if _has_cjk(text) else "en-US"
    ea = "+mn-ea" if typeface == "+mn-lt" else "+mj-ea"
    attr = ' lang="%s" sz="%d" dirty="0"' % (lang, int(size_pt * 100))
    if bold:
        attr += ' b="1"'
    rpr = ('<a:rPr%s><a:solidFill><a:schemeClr val="%s"/></a:solidFill>'
           '<a:latin typeface="%s"/><a:ea typeface="%s"/></a:rPr>') % (attr, color, typeface, ea)
    return "<a:r>%s<a:t>%s</a:t></a:r>" % (rpr, escape(text))


def _bullet_para(text, size_pt=18, level=0):
    indent = 228600 * (level + 1)
    ppr = ('<a:pPr marL="%d" indent="-%d"><a:buFont typeface="Arial" pitchFamily="34" charset="0"/>'
           '<a:buChar char="\u2022"/></a:pPr>') % (indent, 228600)
    return "<a:p>%s%s</a:p>" % (ppr, _run_xml(text, size_pt))


def _plain_para(text, size_pt=18, align=None, color="tx1", bold=False):
    ppr = "<a:pPr"
    if align:
        ppr += ' algn="%s"' % align
    ppr += "></a:pPr>"
    return "<a:p>%s%s</a:p>" % (ppr, _run_xml(text, size_pt, bold=bold, color=color))


def _pic_xml(rid, x, y, w, h):
    return (
        '<p:pic>'
        '<p:nvPicPr><p:cNvPr id="9" name="EvidenceFigure"/>'
        '<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        '<p:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '</p:pic>' % (rid, x, y, w, h)
    )


def _sp_xml(name, x, y, w, h, paragraphs, ph_type=None, ph_idx=None):
    ph = ""
    if ph_type:
        ph = '<p:nvPr><p:ph type="%s"%s/></p:nvPr>' % (ph_type, (' idx="%s"' % ph_idx) if ph_idx else "")
    else:
        ph = "<p:nvPr/>"
    body = "".join(paragraphs)
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="%s"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>%s</p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '<p:txBody><a:bodyPr wrap="square" rtlCol="0"><a:normAutofit/></a:bodyPr><a:lstStyle/>%s</p:txBody></p:sp>'
    ) % (name, ph, x, y, w, h, body)


def _slide_xml(slide, cx, cy, figure_rid=None, caption=None):
    """构造一张幻灯片：标题 + 要点（+ 可选证据图 + 图注）。确定性布局。"""
    role = slide.get("role") or "result"
    title = slide.get("title") or ""
    bullets = slide.get("bullets") or []
    if role == "title":
        paras = [_plain_para(title, 34, align="ctr", bold=True, color="tx1")]
        subtitle = bullets[0] if bullets else ""
        if subtitle:
            paras.append(_plain_para(subtitle, 20, align="ctr", color="tx2"))
        title_box = _sp_xml("TitleBox", 457200, int(cy * 0.32), cx - 914400, int(cy * 0.22), paras)
        return _slide_wrap(title_box, cx, cy)

    has_fig = figure_rid is not None
    margin = 457200
    title_box = _sp_xml("TitleBox", margin, 274320, cx - 2 * margin, 822960,
                        [_plain_para(title, 26, bold=True, color="tx1")])
    body_w = cx - 2 * margin
    body_x = margin
    fig_sp = ""
    if has_fig:
        fig_w = int(cx * 0.34)
        gap = 274320
        body_w = cx - 2 * margin - fig_w - gap
        fig_x = cx - margin - fig_w
        fig_y = 1234440
        fig_h = int(cy * 0.52)
        fig_sp = _pic_xml(figure_rid, fig_x, fig_y, fig_w, fig_h)
        if caption:
            fig_sp += _sp_xml("CaptionBox", fig_x, fig_y + fig_h + 91440, fig_w, 502920,
                              [_plain_para(caption, 12, color="tx2")])
    paras = [_bullet_para(str(b), 18) for b in bullets] or [_plain_para("", 18)]
    body_box = _sp_xml("BodyBox", body_x, 1234440, body_w, cy - 1234440 - 320040, paras)
    return _slide_wrap(title_box + body_box + fig_sp, cx, cy)


def _slide_wrap(inner_shapes, cx, cy):
    return (
        XML_DECL
        + '<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
          '<p:cSld><p:spTree>'
          '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
          '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/>'
          '<a:chOff x="0" y="0"/><a:chExt cx="%d" cy="%d"/></a:xfrm></p:grpSpPr>'
          '%s'
          '</p:spTree></p:cSld><p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
          'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
          'accent6="accent6" hlink="hlink" folHlink="folHlink"/></p:clrMapOvr></p:sld>'
    ) % (NS["a"], NS["r"], NS["p"], cx, cy, cx, cy, inner_shapes)


def _notes_xml(text):
    paras = [_plain_para(p, 14) for p in text.split("\n")] if text else [_plain_para("", 14)]
    body = "".join(paras)
    return (
        XML_DECL
        + '<p:notes xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
          '<p:cSld><p:spTree>'
          '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
          '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="6858000" cy="9144000"/>'
          '<a:chOff x="0" y="0"/><a:chExt cx="6858000" cy="9144000"/></a:xfrm></p:grpSpPr>'
          '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
          '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
          '<p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp>'
          '</p:spTree></p:cSld><p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
          'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
          'accent6="accent6" hlink="hlink" folHlink="folHlink"/></p:clrMapOvr></p:notes>'
    ) % (NS["a"], NS["r"], NS["p"], body)


def _rels_xml(relationships):
    """relationships: list of (Id, Type, Target)"""
    rows = "".join(
        '<Relationship Id="%s" Type="%s" Target="%s"/>' % (rid, typ, escape(target))
        for rid, typ, target in relationships
    )
    return XML_DECL + '<Relationships xmlns="%s">%s</Relationships>' % (NS["pr"], rows)


def _content_types_xml(overrides, defaults=None):
    ov = "".join(
        '<Override PartName="%s" ContentType="%s"/>' % (escape(pn), ct)
        for pn, ct in overrides
    )
    df = "".join(
        '<Default Extension="%s" ContentType="%s"/>' % (ext, ct)
        for ext, ct in (defaults or [])
    )
    return XML_DECL + ('<Types xmlns="%s">%s%s</Types>' % (NS["ct"], df, ov))


# --- 最小空白母版模板（无模板时的兜底 deck）--------------------------------

_THEME_XML = XML_DECL + (
    '<a:theme xmlns:a="%(a)s" name="Office">'
    '<a:themeElements>'
    '<a:clrScheme name="Office">'
    '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
    '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
    '<a:dk2><a:srgbClr val="1F497D"/></a:dk2>'
    '<a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
    '<a:accent1><a:srgbClr val="4F81BD"/></a:accent1>'
    '<a:accent2><a:srgbClr val="C0504D"/></a:accent2>'
    '<a:accent3><a:srgbClr val="9BBB59"/></a:accent3>'
    '<a:accent4><a:srgbClr val="8064A2"/></a:accent4>'
    '<a:accent5><a:srgbClr val="4BACC6"/></a:accent5>'
    '<a:accent6><a:srgbClr val="F79646"/></a:accent6>'
    '<a:hlink><a:srgbClr val="0000FF"/></a:hlink>'
    '<a:folHlink><a:srgbClr val="800080"/></a:folHlink>'
    '</a:clrScheme>'
    '<a:fontScheme name="Office">'
    '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
    '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
    '</a:fontScheme>'
    '<a:fmtScheme name="Office">'
    '<a:fillStyleLst>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '</a:fillStyleLst>'
    '<a:lnStyleLst>'
    '<a:ln w="6350" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
    '<a:ln w="12700" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
    '<a:ln w="19050" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
    '</a:lnStyleLst>'
    '<a:effectStyleLst>'
    '<a:effectStyle><a:effectLst/></a:effectStyle>'
    '<a:effectStyle><a:effectLst/></a:effectStyle>'
    '<a:effectStyle><a:effectLst/></a:effectStyle>'
    '</a:effectStyleLst>'
    '<a:bgFillStyleLst>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '</a:bgFillStyleLst>'
    '</a:fmtScheme>'
    '</a:themeElements>'
    '<a:objectDefaults/><a:extraClrSchemeLst/>'
    '</a:theme>'
) % {"a": NS["a"]}


_MASTER_XML = XML_DECL + (
    '<p:sldMaster xmlns:a="%(a)s" xmlns:r="%(r)s" xmlns:p="%(p)s">'
    '<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree>'
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    '</p:spTree></p:cSld>'
    '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" '
    'accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
    '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
    '</p:sldMaster>'
) % {"a": NS["a"], "r": NS["r"], "p": NS["p"]}


_LAYOUT_XML = XML_DECL + (
    '<p:sldLayout xmlns:a="%(a)s" xmlns:r="%(r)s" xmlns:p="%(p)s" type="blank" preserve="1">'
    '<p:cSld name="Blank"><p:spTree>'
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    '</p:spTree></p:cSld>'
    '<p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
    'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/></p:clrMapOvr>'
    '</p:sldLayout>'
) % {"a": NS["a"], "r": NS["r"], "p": NS["p"]}


def _presentation_xml(n_slides, cx, cy):
    ids = "".join(
        '<p:sldId id="%d" r:id="rId%d"/>' % (256 + i, SLIDE_RID_BASE + i)
        for i in range(n_slides)
    )
    return XML_DECL + (
        '<p:presentation xmlns:a="%(a)s" xmlns:r="%(r)s" xmlns:p="%(p)s">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:sldIdLst>%(ids)s</p:sldIdLst>'
        '<p:sldSz cx="%(cx)d" cy="%(cy)d" type="screen16x9"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        '</p:presentation>'
    ) % {"a": NS["a"], "r": NS["r"], "p": NS["p"], "ids": ids, "cx": cx, "cy": cy}


def _core_props_xml(title):
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    return XML_DECL + (
        '<cp:coreProperties xmlns:cp="%(cp)s" xmlns:dc="%(dc)s" xmlns:dcterms="%(dcterms)s" '
        'xmlns:xsi="%(xsi)s"><dc:title>%(title)s</dc:title>'
        '<cp:lastModifiedBy>slides-01</cp:lastModifiedBy>'
        '<dcterms:created xsi:type="dcterms:W3CDTF">%(now)s</dcterms:created>'
        '<dcterms:modified xsi:type="dcterms:W3CDTF">%(now)s</dcterms:modified>'
        '</cp:coreProperties>'
    ) % {"cp": NS["cp"], "dc": NS["dc"], "dcterms": NS["dcterms"], "xsi": NS["xsi"],
         "title": escape(title or ""), "now": now}


def _build_scratch(slides, meta, out_path, notes_by, figures, media_root):
    n = len(slides)
    cx = int(meta.get("cx") or 12192000)
    cy = int(meta.get("cy") or 6858000)
    parts = {}
    parts["_rels/.rels"] = _rels_xml([("rId1", REL_OFFICE, "ppt/presentation.xml"),
                                      ("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml")])
    parts["docProps/core.xml"] = _core_props_xml(meta.get("title"))
    parts["ppt/theme/theme1.xml"] = _THEME_XML
    parts["ppt/slideMasters/slideMaster1.xml"] = _MASTER_XML
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _rels_xml([
        ("rId1", REL_SLIDE_LAYOUT, "../slideLayouts/slideLayout1.xml"),
        ("rId2", REL_THEME, "../theme/theme1.xml"),
    ])
    parts["ppt/slideLayouts/slideLayout1.xml"] = _LAYOUT_XML
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _rels_xml([
        ("rId1", REL_SLIDE_MASTER, "../slideMasters/slideMaster1.xml"),
    ])
    parts["ppt/presentation.xml"] = _presentation_xml(n, cx, cy)
    pres_rels = [("rId1", REL_SLIDE_MASTER, "slideMasters/slideMaster1.xml")]
    media_exts = set()
    for i, slide in enumerate(slides):
        idx = i + 1
        fig_data, fig_ext = _figure_bytes(figures.get(slide.get("index", idx)), media_root)
        fig_rid = None
        caption = (figures.get(slide.get("index", idx)) or {}).get("caption")
        if fig_data is not None:
            media_exts.add(fig_ext)
            parts["ppt/media/image%d.%s" % (idx, fig_ext)] = fig_data
            fig_rid = "rId3"
        slide_rel = [("rId1", REL_SLIDE_LAYOUT, "../slideLayouts/slideLayout1.xml"),
                     ("rId2", REL_NOTES, "../notesSlides/notesSlide%d.xml" % idx)]
        if fig_rid:
            slide_rel.append((fig_rid, REL_IMAGE, "../media/image%d.%s" % (idx, fig_ext)))
        parts["ppt/slides/slide%d.xml" % idx] = _slide_xml(slide, cx, cy, fig_rid, caption)
        parts["ppt/slides/_rels/slide%d.xml.rels" % idx] = _rels_xml(slide_rel)
        parts["ppt/notesSlides/notesSlide%d.xml" % idx] = _notes_xml(notes_by.get(slide.get("index", idx)))
        parts["ppt/notesSlides/_rels/notesSlide%d.xml.rels" % idx] = _rels_xml([
            ("rId1", REL_SLIDE, "../slides/slide%d.xml" % idx)])
        pres_rels.append(("rId%d" % (SLIDE_RID_BASE + i), REL_SLIDE, "slides/slide%d.xml" % idx))
    parts["ppt/_rels/presentation.xml.rels"] = _rels_xml(pres_rels)

    overrides = [
        ("/docProps/core.xml", CT_CORE),
        ("/ppt/presentation.xml", CT_PRESENTATION),
        ("/ppt/slideMasters/slideMaster1.xml", CT_SLIDE_MASTER),
        ("/ppt/slideLayouts/slideLayout1.xml", CT_SLIDE_LAYOUT),
        ("/ppt/theme/theme1.xml", CT_THEME),
    ]
    for i in range(n):
        overrides.append(("/ppt/slides/slide%d.xml" % (i + 1), CT_SLIDE))
        overrides.append(("/ppt/notesSlides/notesSlide%d.xml" % (i + 1), CT_NOTES))
    defaults = [("rels", "application/vnd.openxmlformats-package.relationships+xml"),
                ("xml", "application/xml")]
    for ext in sorted(media_exts):
        defaults.append((ext, "image/png" if ext == "png" else "image/jpeg"))
    parts["[Content_Types].xml"] = _content_types_xml(overrides, defaults)
    try:
        _write_zip(out_path, parts)
    except OSError as exc:
        return False, "write pptx failed: %s" % exc, {"slides": n, "inherited_template": False}
    return True, None, {"slides": n, "inherited_template": False, "media": len(media_exts)}


def _ns_prefix(text, uri, default):
    m = re.search(r'xmlns:([A-Za-z_][A-Za-z0-9_.-]*)=["\']%s["\']' % re.escape(uri), text)
    return m.group(1) if m else default


def _slide_size(text, ppref):
    m = (re.search(r"<%s:sldSz\b([^>]*)/>" % ppref, text)
         or re.search(r"<%s:sldSz\b([^>]*)></%s:sldSz>" % (ppref, ppref), text))
    if not m:
        return 12192000, 6858000
    attrs = m.group(1)
    cxm = re.search(r'\bcx="(\d+)"', attrs)
    cym = re.search(r'\bcy="(\d+)"', attrs)
    return int(cxm.group(1)) if cxm else 12192000, int(cym.group(1)) if cym else 6858000


def _build_with_template(parts, slides, meta, out_path, notes_by, figures, media_root):
    pres_part = "ppt/presentation.xml"
    try:
        pres_text = parts[pres_part].decode("utf-8", errors="replace")
    except Exception as exc:
        return False, "template presentation.xml unreadable: %s" % exc, {}
    # 取模板实际使用的命名空间前缀，避免 ET 重排导致 mc:Ignorable 等前缀失效
    ppref = _ns_prefix(pres_text, NS["p"], "p")
    rpref = _ns_prefix(pres_text, NS["r"], "r")
    cx, cy = _slide_size(pres_text, ppref)

    rels_part = "ppt/_rels/presentation.xml.rels"
    pres_rels = _parse_rels(parts.get(rels_part, b"")) if rels_part in parts else []
    layout_part = _pick_layout(parts, pres_rels)
    if not layout_part:
        return False, "no usable slideLayout in template", {}

    n = len(slides)
    new_parts = {k: v for k, v in parts.items()
                 if not (k.startswith("ppt/slides/") or k.startswith("ppt/notesSlides/"))}

    # 字符串级替换 sldIdLst，保留模板其余内容与命名空间声明原样
    new_ids = "".join('<%s:sldId id="%d" %s:id="rId%d"/>' % (ppref, 256 + i, rpref, SLIDE_RID_BASE + i)
                      for i in range(n))
    new_lst = "<%s:sldIdLst>%s</%s:sldIdLst>" % (ppref, new_ids, ppref)
    pat = re.compile(r"<%s:sldIdLst\b.*?</%s:sldIdLst>" % (ppref, ppref), re.S)
    if pat.search(pres_text):
        pres_text = pat.sub(new_lst, pres_text)
    else:
        anchor = re.search(r"<%s:notesSz\b[^>]*/>" % ppref, pres_text)
        if anchor:
            pres_text = pres_text[:anchor.end()] + new_lst + pres_text[anchor.end():]
        else:
            pres_text = pres_text.replace("</%s:presentation>" % ppref, new_lst + "</%s:presentation>" % ppref)
    new_parts[pres_part] = pres_text.encode("utf-8")

    # 重建 presentation.xml.rels：移除旧 slide/notesSlide 关系，加入我们的 slide 关系
    rels_root = ET.fromstring(parts.get(rels_part, _rels_xml([]).encode("utf-8"))) if rels_part in parts \
        else ET.fromstring(_rels_xml([]).encode("utf-8"))
    for rel in list(rels_root):
        typ = rel.get("Type") or ""
        if typ.endswith("/slide") or typ.endswith("/notesSlide"):
            rels_root.remove(rel)
    for i in range(n):
        rel = ET.SubElement(rels_root, q("pr", "Relationship"))
        rel.set("Id", "rId%d" % (SLIDE_RID_BASE + i))
        rel.set("Type", REL_SLIDE)
        rel.set("Target", "slides/slide%d.xml" % (i + 1))
    new_parts[rels_part] = _et_bytes(rels_root)

    # 重建 [Content_Types].xml：移除旧 slide/notesSlide override，加入新 override 与 media default
    ct_part = "[Content_Types].xml"
    ct_root = ET.fromstring(parts.get(ct_part, _content_types_xml([]).encode("utf-8")))
    for ov in list(ct_root):
        if ov.tag == q("ct", "Override"):
            pn = ov.get("PartName") or ""
            if "/ppt/slides/" in pn or "/ppt/notesSlides/" in pn:
                ct_root.remove(ov)
    for i in range(n):
        ov = ET.SubElement(ct_root, q("ct", "Override"))
        ov.set("PartName", "/ppt/slides/slide%d.xml" % (i + 1))
        ov.set("ContentType", CT_SLIDE)
        ovn = ET.SubElement(ct_root, q("ct", "Override"))
        ovn.set("PartName", "/ppt/notesSlides/notesSlide%d.xml" % (i + 1))
        ovn.set("ContentType", CT_NOTES)
    existing_defaults = {el.get("Extension") for el in ct_root if el.tag == q("ct", "Default")}
    media_exts = set()
    for i, slide in enumerate(slides):
        idx = i + 1
        fig_data, fig_ext = _figure_bytes(figures.get(slide.get("index", idx)), media_root)
        if fig_data is not None:
            media_exts.add(fig_ext)
    for ext in media_exts:
        if ext not in existing_defaults:
            df = ET.SubElement(ct_root, q("ct", "Default"))
            df.set("Extension", ext)
            df.set("ContentType", "image/png" if ext == "png" else "image/jpeg")
    new_parts[ct_part] = _et_bytes(ct_root)

    # 写入新 slide / notes / media / rels
    layout_target_rel = posixpath.relpath(layout_part, "ppt/slides").replace("\\", "/")
    for i, slide in enumerate(slides):
        idx = i + 1
        fig_data, fig_ext = _figure_bytes(figures.get(slide.get("index", idx)), media_root)
        fig_rid = None
        caption = (figures.get(slide.get("index", idx)) or {}).get("caption")
        if fig_data is not None:
            new_parts["ppt/media/image%d.%s" % (idx, fig_ext)] = fig_data
            fig_rid = "rId3"
        slide_rel = [("rId1", REL_SLIDE_LAYOUT, layout_target_rel),
                     ("rId2", REL_NOTES, "../notesSlides/notesSlide%d.xml" % idx)]
        if fig_rid:
            slide_rel.append((fig_rid, REL_IMAGE, "../media/image%d.%s" % (idx, fig_ext)))
        new_parts["ppt/slides/slide%d.xml" % idx] = _slide_xml(slide, cx, cy, fig_rid, caption)
        new_parts["ppt/slides/_rels/slide%d.xml.rels" % idx] = _rels_xml(slide_rel)
        new_parts["ppt/notesSlides/notesSlide%d.xml" % idx] = _notes_xml(notes_by.get(slide.get("index", idx)))
        new_parts["ppt/notesSlides/_rels/notesSlide%d.xml.rels" % idx] = _rels_xml([
            ("rId1", REL_SLIDE, "../slides/slide%d.xml" % idx)])

    try:
        _write_zip(out_path, new_parts)
    except OSError as exc:
        return False, "write pptx failed: %s" % exc, {"slides": n, "inherited_template": True}
    return True, None, {"slides": n, "inherited_template": True,
                        "layout": layout_part, "media": len(media_exts)}


# ----------------------------------------------------------------------------
# PPTX / PDF 校验
# ----------------------------------------------------------------------------

def validate_pptx(path):
    p = Path(path)
    if not p.is_file():
        return False, "missing pptx: %s" % path
    try:
        with zipfile.ZipFile(p) as z:
            names = set(z.namelist())
            if "[Content_Types].xml" not in names or "ppt/presentation.xml" not in names:
                return False, "pptx missing required parts"
            slide_parts = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
            if not slide_parts:
                return False, "pptx has no slides"
            pres = z.read("ppt/presentation.xml").decode("utf-8", errors="replace")
    except Exception as exc:
        return False, "pptx not a valid zip: %s" % exc
    count = len(re.findall(r"<[A-Za-z0-9_]+:sldId\b", pres))
    return True, "ok: %d slide parts, %d sldId entries" % (len(slide_parts), count)


def pdf_page_count(path):
    p = Path(path)
    if not p.is_file():
        return -1
    try:
        data = p.read_bytes()
    except OSError:
        return -1
    head = data[:1024].decode("latin-1", errors="replace")
    if not head.lstrip().startswith("%PDF"):
        return -1
    text = data.decode("latin-1", errors="replace")
    # 统计页对象：/Type /Page；\b 天然排除 /Pages（Page 与 s 之间无词边界）
    pages = re.findall(r"/Type\s*/Page\b", text)
    if pages:
        return len(pages)
    # 回退：/Count N
    m = re.search(r"/Type\s*/Pages[^>]*?/Count\s+(\d+)", text)
    if m:
        return int(m.group(1))
    return 0

