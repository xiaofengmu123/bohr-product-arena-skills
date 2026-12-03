#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 核心实现（仅 Python 标准库）。

本模块承载：
  1) 契约发现与 result.json 骨架/回填（不假设 output_contract 的字段名）；
  2) 输入目录清点（PDF/模板/文稿/JSON 分类，>2MB 跳过）；
  3) draft.json 与 result.json 的校验（证据溯源硬性项）；
  4) 纯标准库 OOXML PPTX 生成（无模板时自建母版/版式/主题；有模板时复制
     模板包并追加新页，保留其 master/layout/theme）；
  5) PDF 页数近似统计、报告生成、确定性自检所需的小工具。

设计取舍（相对通用生成器）：
  - 本包只解决「科研材料 → 学术 PPT」这一类转换，不做大而全的生成器；
  - 先落盘 partial 骨架，任何阶段都产出合法可交接的 result.json；
  - 确定性：所有布局参数固定，同输入两次运行产物字节一致。
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

# --------------------------------------------------------------------------
# 常量与信封字段
# --------------------------------------------------------------------------
MAX_SOURCE_BYTES = 2 * 1024 * 1024

FALLBACK_CONTRACT_KEYS = [
    "editable_source",
    "export_artifact",
    "content_map",
    "compliance_checks",
    "exceptions",
]

ENVELOPE_KEYS = [
    "status",
    "sources",
    "uncertainty",
    "pending_human",
    "change_log",
    "runtime",
    "errors",
    "degradations",
    "evidence_map",
]

ALLOWED_ROLES = {
    "cover", "outline", "problem", "method", "result", "discussion",
    "limitation", "conclusion", "backup", "transition",
}

EVIDENCE_KINDS = {
    "figure", "table", "data", "equation", "schematic", "text", "quote",
}

_COLLECTION_HINTS = (
    "map", "list", "slides", "pages", "checks", "sources", "evidence",
    "uncertainty", "exceptions", "degradations", "log", "history",
    "figure", "table", "references", "notes",
)

_NS_DECLS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)

_RELS_NS = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'

CT_PRESENTATION = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
CT_SLIDEMASTER = "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
CT_SLIDELAYOUT = "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
CT_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
CT_CORE = "application/vnd.openxmlformats-package.core-properties+xml"
CT_APP = "application/vnd.openxmlformats-officedocument.extended-properties+xml"

REL_SLIDEMASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
REL_SLIDELAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
REL_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
REL_OFFICEDOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
REL_CORE = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
REL_EXT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties"


# --------------------------------------------------------------------------
# 文本/JSON 读写（utf-8-sig 优先，坏编码不崩溃）
# --------------------------------------------------------------------------
def esc(text) -> str:
    """XML 文本转义，并剔除非法控制字符。"""
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text))
    return _xml_escape(s, {'"': "&quot;", "'": "&apos;"})


def read_text(path: Path, size_limit: int = MAX_SOURCE_BYTES) -> tuple:
    """返回 (text, err)。超限/读失败返回 err 说明。"""
    try:
        p = Path(path)
        if p.stat().st_size > size_limit:
            return None, f"file too large (> {size_limit} bytes): {p.name}"
        raw = p.read_bytes()
        return raw.decode("utf-8-sig", errors="replace"), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def read_json(path: Path, size_limit: int = MAX_SOURCE_BYTES) -> tuple:
    """返回 (obj, err)。坏 JSON/坏编码/超限都降级为 err，不抛异常。"""
    text, err = read_text(path, size_limit)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except Exception as e:  # noqa: BLE001
        return None, f"bad JSON: {e}"


def ensure_dir(path: Path) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


def write_json(path: Path, data) -> bool:
    try:
        ensure_dir(path.parent)
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return True
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------
# 契约发现与 result 骨架
# --------------------------------------------------------------------------
def discover_contract(case) -> tuple:
    """返回 (case_id, contract_keys, degraded)。不假设 output_contract 形态。"""
    if not isinstance(case, dict):
        return "unknown-case", list(FALLBACK_CONTRACT_KEYS), True
    case_id = str(case.get("case_id") or case.get("id") or "unknown-case")
    contract = case.get("output_contract")
    keys = []
    degraded = False
    if isinstance(contract, dict):
        keys = [str(k) for k in contract.keys()]
    elif isinstance(contract, list):
        keys = [str(k) for k in contract if isinstance(k, str)]
    if not keys:
        degraded = True
        keys = list(FALLBACK_CONTRACT_KEYS)
    return case_id, keys, degraded


def placeholder_for(key: str):
    kl = str(key).lower()
    if any(h in kl for h in _COLLECTION_HINTS):
        return []
    return None


def scaffold_result(case, status: str = "partial") -> dict:
    case_id, keys, degraded = discover_contract(case)
    result = {"case_id": case_id, "status": status}
    for k in keys:
        result[k] = placeholder_for(k)
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = [{"step": "scaffold", "status": status, "note": "partial skeleton written early"}]
    result["runtime"] = {"seconds": 0, "state": "in_progress"}
    result["errors"] = []
    result["degradations"] = []
    result["evidence_map"] = []
    if degraded:
        result["degradations"].append("output_contract missing or unparseable; fallback keys used")
    return result


def inventory_input(root: Path) -> list:
    items = []
    p = Path(root)
    if not p.exists():
        return items
    for f in sorted(p.rglob("*")):
        if not f.is_file():
            continue
        size = f.stat().st_size
        items.append({
            "path": f.relative_to(p).as_posix(),
            "size": size,
            "kind": classify_kind(f),
            "skipped": size > MAX_SOURCE_BYTES,
        })
    return items


def classify_kind(p: Path) -> str:
    s = p.suffix.lower()
    if s == ".pdf":
        return "pdf"
    if s == ".pptx":
        return "pptx_template"
    if s == ".ppt":
        return "ppt_legacy"
    if s in (".md", ".txt", ".tex"):
        return "text"
    if s == ".json":
        return "json"
    if s in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".tif", ".tiff", ".webp"):
        return "image"
    if s in (".csv", ".tsv", ".xlsx", ".xls", ".ods"):
        return "tabular"
    if s in (".py", ".sh", ".yml", ".yaml", ".cfg", ".toml"):
        return "code_config"
    return "other"


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------
def validate_draft(draft) -> list:
    """返回 findings（list[dict{level,where,msg}]）。error 阻断成稿。"""
    out = []
    if not isinstance(draft, dict):
        return [{"level": "error", "where": "draft", "msg": "draft.json 必须是对象"}]
    slides = draft.get("slides")
    if not isinstance(slides, list) or not slides:
        return [{"level": "error", "where": "draft.slides", "msg": "缺少非空 slides 列表"}]
    for s in slides:
        where = f"slide[{s.get('index')}]"
        if not isinstance(s, dict):
            out.append({"level": "error", "where": where, "msg": "页必须是对象"})
            continue
        role = s.get("role")
        if role not in ALLOWED_ROLES:
            out.append({"level": "error", "where": where, "msg": f"role 非法: {role!r}"})
        if not str(s.get("title") or "").strip() and not str(s.get("claim") or "").strip():
            out.append({"level": "error", "where": where, "msg": "title/claim 至少一个非空"})
        ev = s.get("evidence")
        if not isinstance(ev, list) or not ev:
            out.append({"level": "error", "where": where, "msg": "缺少 evidence（每页至少一条）"})
        else:
            for i, e in enumerate(ev):
                if not isinstance(e, dict):
                    out.append({"level": "error", "where": f"{where}.evidence[{i}]", "msg": "evidence 必须是对象"})
                    continue
                for field in ("source_id", "locator", "quote"):
                    if not str(e.get(field) or "").strip():
                        out.append({"level": "error", "where": f"{where}.evidence[{i}]", "msg": f"{field} 必填非空"})
                if e.get("kind") and e.get("kind") not in EVIDENCE_KINDS:
                    out.append({"level": "warn", "where": f"{where}.evidence[{i}]", "msg": f"kind 不在约定集合: {e.get('kind')!r}"})
        # 数值一致性：claim 含数字但 quote 未逐字命中，则建议标 numeric_inference
        claim = str(s.get("claim") or "")
        if re.search(r"\d", claim) and not s.get("numeric_inference"):
            all_quotes = " ".join(str(e.get("quote") or "") for e in (ev or []))
            if not any(tok in all_quotes for tok in _digit_tokens(claim)):
                out.append({"level": "warn", "where": where, "msg": "claim 含数字但 quote 未逐字命中，建议 numeric_inference=true"})
    return out


def _digit_tokens(text: str) -> list:
    return [m for m in re.findall(r"[-+]?\d+(?:\.\d+)?%?|[A-Za-z]*(?:°C|K|s|ms|h|min|cm|mm|µm|nm|kg|g|mg|µg|mol|M|L|mL|%|W|mW|Hz|kHz|MHz|GHz|Pa|kPa|MPa)", text)]


def _digit_token(text: str) -> str:
    m = re.search(r"[-+]?\d+(?:\.\d+)?%?|[A-Za-z]*(?:°C|K|s|ms|h|min|cm|mm|µm|nm|kg|g|mg|µg|mol|M|L|mL|%|W|mW|Hz|kHz|MHz|GHz|Pa|kPa|MPa)", text)
    return m.group(0) if m else ""


def validate_result(result, contract_keys) -> list:
    out = []
    if not isinstance(result, dict):
        return [{"level": "error", "where": "result", "msg": "result.json 必须是对象"}]
    for k in contract_keys:
        if k not in result:
            out.append({"level": "error", "where": f"result.{k}", "msg": "缺少契约字段"})
        elif _is_placeholder(result[k]):
            out.append({"level": "warn", "where": f"result.{k}", "msg": "契约字段仍为占位值"})
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in result:
            out.append({"level": "error", "where": f"result.{k}", "msg": "缺少信封字段"})
    return out


def _is_placeholder(v) -> bool:
    return v is None or v == [] or v == {}


# --------------------------------------------------------------------------
# PPTX 生成（纯标准库 OOXML）
# --------------------------------------------------------------------------
def build_pptx(draft, out_path: Path, template_path: Path = None) -> tuple:
    """返回 (ok, err, info)。info 含 slides / inherited_template。"""
    slides = (draft or {}).get("slides") or []
    if not slides:
        return False, "draft.slides 为空，无法成稿", {}
    out_path = Path(out_path)
    ensure_dir(out_path.parent)
    if template_path and Path(template_path).exists():
        ok, err, info = _build_with_template(slides, Path(template_path), out_path)
        if ok:
            info["inherited_template"] = True
            return True, None, info
        return False, err, {}
    ok, err, info = _build_from_scratch(slides, out_path)
    info["inherited_template"] = False
    return ok, err, info


def _slide_meta(s):
    title = str(s.get("title") or s.get("claim") or "").strip() or f"Slide {s.get('index')}"
    bullets = [str(b).strip() for b in (s.get("bullets") or []) if str(b).strip()]
    if not bullets and s.get("claim"):
        bullets = [str(s["claim"]).strip()]
    evidence = s.get("evidence") or []
    locs = "; ".join(dict.fromkeys(str(e.get("locator") or "") for e in evidence if str(e.get("locator") or "")))
    footer = f"证据: {locs}" if locs else ""
    notes = s.get("speaker_notes") or []
    if isinstance(notes, str):
        notes = [notes]
    notes = [str(n).strip() for n in notes if str(n).strip()]
    return title, bullets, footer, notes


def _para(text: str, sz: int, bold: bool = False, bullet: bool = False, color: str = None) -> str:
    ppr = ""
    if bullet:
        ppr = '<a:pPr marL="285750" indent="-285750"><a:buFont typeface="Arial" pitchFamily="34" charset="0"/><a:buChar char="•"/></a:pPr>'
    inner = f'lang="en-US" sz="{sz}"' + (' b="1"' if bold else '')
    if color:
        rpr = f'<a:rPr {inner}><a:solidFill><a:srgbClr val="{color}"/></a:solidFill></a:rPr>'
    else:
        rpr = f'<a:rPr {inner}/>'
    return f'<a:p>{ppr}<a:r>{rpr}<a:t>{esc(text)}</a:t></a:r></a:p>'


def _shape(title: str, paras: str, ph_attrs: str, name: str, sp_id: int, x: int, y: int, cx: int, cy: int) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{sp_id}" name="{esc(name)}"/>'
        f'<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        f'<p:nvPr><p:ph {ph_attrs}/></p:nvPr></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm></p:spPr>'
        f'<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>'
    )


def _free_shape(text: str, sp_id: int, x: int, y: int, cx: int, cy: int, sz: int, color: str) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{sp_id}" name="Source {sp_id}"/>'
        f'<p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm></p:spPr>'
        f'<p:txBody><a:bodyPr/><a:lstStyle/>{_para(text, sz, color=color)}</p:txBody></p:sp>'
    )


def make_slide_xml(title: str, bullets: list, footer: str) -> str:
    sps = _shape("", _para(title, 2800, bold=True), 'type="title"', "Title 1", 2, 457200, 274320, 8232300, 1143000)
    body_paras = "".join(_para(b, 1600, bullet=True) for b in bullets)
    sps += _shape("", body_paras, 'type="body" idx="1"', "Content 2", 3, 457200, 1524000, 8232300, 4876800)
    if footer:
        sps += _free_shape(footer, 4, 457200, 6480000, 8232300, 320000, 1000, "7F7F7F")
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<p:sld {_NS_DECLS}><p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        f'{sps}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
    )


def make_notes_xml(lines: list) -> str:
    paras = "".join(_para(l, 1200) for l in lines)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<p:notes {_NS_DECLS}><p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder 2"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="457200" y="274320"/><a:ext cx="8229600" cy="6400800"/></a:xfrm></p:spPr>'
        f'<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>'
        '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>'
    )


def make_slide_rels(layout_target: str, notes_target: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<Relationships {_RELS_NS}>'
        f'<Relationship Id="rId1" Type="{REL_SLIDELAYOUT}" Target="{layout_target}"/>'
        f'<Relationship Id="rId2" Type="{REL_NOTES}" Target="{notes_target}"/>'
        '</Relationships>'
    )


def make_notes_rels(slide_target: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<Relationships {_RELS_NS}>'
        f'<Relationship Id="rId1" Type="{REL_SLIDE}" Target="{slide_target}"/>'
        '</Relationships>'
    )


def _build_from_scratch(slides: list, out_path: Path) -> tuple:
    n = len(slides)
    files = {}

    # [Content_Types].xml
    ct_parts = [
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        f'<Override PartName="/ppt/presentation.xml" ContentType="{CT_PRESENTATION}"/>',
        f'<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="{CT_SLIDEMASTER}"/>',
        f'<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="{CT_SLIDELAYOUT}"/>',
        f'<Override PartName="/ppt/theme/theme1.xml" ContentType="{CT_THEME}"/>',
    ]
    for i in range(1, n + 1):
        ct_parts.append(f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="{CT_SLIDE}"/>')
        ct_parts.append(f'<Override PartName="/ppt/notesSlides/notesSlide{i}.xml" ContentType="{CT_NOTES}"/>')
    ct_parts.append(f'<Override PartName="/docProps/core.xml" ContentType="{CT_CORE}"/>')
    ct_parts.append(f'<Override PartName="/docProps/app.xml" ContentType="{CT_APP}"/>')
    ct_parts.append('</Types>')
    files["[Content_Types].xml"] = "".join(ct_parts)

    files["_rels/.rels"] = (
        f'<Relationships {_RELS_NS}>'
        f'<Relationship Id="rId1" Type="{REL_OFFICEDOC}" Target="ppt/presentation.xml"/>'
        f'<Relationship Id="rId2" Type="{REL_CORE}" Target="docProps/core.xml"/>'
        f'<Relationship Id="rId3" Type="{REL_EXT}" Target="docProps/app.xml"/>'
        '</Relationships>'
    )

    sld_entries = []
    rel_entries = [f'<Relationship Id="rId1" Type="{REL_SLIDEMASTER}" Target="slideMasters/slideMaster1.xml"/>',
                   f'<Relationship Id="rId2" Type="{REL_THEME}" Target="theme/theme1.xml"/>']
    for i in range(1, n + 1):
        rid = 2 + i
        sld_entries.append(f'<p:sldId id="{255 + i}" r:id="rId{rid}"/>')
        rel_entries.append(f'<Relationship Id="rId{rid}" Type="{REL_SLIDE}" Target="slides/slide{i}.xml"/>')

    files["ppt/presentation.xml"] = (
        f'<p:presentation {_NS_DECLS}>'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f'<p:sldIdLst>{"".join(sld_entries)}</p:sldIdLst>'
        '<p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        '</p:presentation>'
    )
    files["ppt/_rels/presentation.xml.rels"] = (
        f'<Relationships {_RELS_NS}>{"".join(rel_entries)}</Relationships>'
    )

    files["ppt/slideMasters/slideMaster1.xml"] = _MASTER_XML
    files["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = (
        f'<Relationships {_RELS_NS}>'
        f'<Relationship Id="rId1" Type="{REL_SLIDELAYOUT}" Target="../slideLayouts/slideLayout1.xml"/>'
        f'<Relationship Id="rId2" Type="{REL_THEME}" Target="../theme/theme1.xml"/>'
        '</Relationships>'
    )
    files["ppt/slideLayouts/slideLayout1.xml"] = _LAYOUT_XML
    files["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = (
        f'<Relationships {_RELS_NS}>'
        f'<Relationship Id="rId1" Type="{REL_SLIDEMASTER}" Target="../slideMasters/slideMaster1.xml"/>'
        '</Relationships>'
    )
    files["ppt/theme/theme1.xml"] = _THEME_XML

    for i, s in enumerate(slides, start=1):
        title, bullets, footer, notes = _slide_meta(s)
        files[f"ppt/slides/slide{i}.xml"] = make_slide_xml(title, bullets, footer)
        files[f"ppt/slides/_rels/slide{i}.xml.rels"] = make_slide_rels(
            "../slideLayouts/slideLayout1.xml", f"../notesSlides/notesSlide{i}.xml"
        )
        files[f"ppt/notesSlides/notesSlide{i}.xml"] = make_notes_xml(notes or ["(无备注)"])
        files[f"ppt/notesSlides/_rels/notesSlide{i}.xml.rels"] = make_notes_rels(f"../slides/slide{i}.xml")

    files["docProps/core.xml"] = _CORE_XML
    files["docProps/app.xml"] = _APP_XML

    try:
        _write_zip(files, out_path)
        return True, None, {"slides": n}
    except Exception as e:  # noqa: BLE001
        return False, f"write pptx failed: {e}", {}


def _build_with_template(slides: list, template_path: Path, out_path: Path) -> tuple:
    try:
        zin = zipfile.ZipFile(template_path)
        files = {name: zin.read(name) for name in zin.namelist()}
        zin.close()
    except Exception as e:  # noqa: BLE001
        return False, f"cannot open template: {e}", {}

    slide_names = sorted(
        [nm for nm in files if re.fullmatch(r"ppt/slides/slide\d+\.xml", nm)],
        key=_num,
    )
    layout_target = None
    if slide_names:
        rel_name = "ppt/slides/_rels/" + Path(slide_names[0]).stem + ".xml.rels"
        layout_target = _extract_rel_target(files.get(rel_name, b""), REL_SLIDELAYOUT)
    if not layout_target:
        master_rel_names = sorted(
            [nm for nm in files if re.fullmatch(r"ppt/slideMasters/_rels/slideMaster\d+\.xml\.rels", nm)]
        )
        for mrn in master_rel_names:
            layout_target = _extract_rel_target(files.get(mrn, b""), REL_SLIDELAYOUT)
            if layout_target:
                break
    if not layout_target:
        return False, "template 无 slideLayout 关系，无法继承版式", {}

    next_num = (max(_num(nm) for nm in slide_names) + 1) if slide_names else 1
    pres_name = "ppt/presentation.xml"
    pres = files.get(pres_name, b"").decode("utf-8", "replace")
    rels_name = "ppt/_rels/presentation.xml.rels"
    rels = files.get(rels_name, b"").decode("utf-8", "replace")
    ct_name = "[Content_Types].xml"
    ct = files.get(ct_name, b"").decode("utf-8", "replace")

    max_rid = _max_rid(rels)
    max_sld_id = _max_sld_id(pres)
    sld_add, rel_add, ct_add = [], [], []

    for i, s in enumerate(slides):
        num = next_num + i
        rid = max_rid + 1 + i
        sld_id = max_sld_id + 1 + i
        title, bullets, footer, notes = _slide_meta(s)
        files[f"ppt/slides/slide{num}.xml"] = make_slide_xml(title, bullets, footer).encode("utf-8")
        files[f"ppt/slides/_rels/slide{num}.xml.rels"] = make_slide_rels(
            layout_target, f"../notesSlides/notesSlide{num}.xml"
        ).encode("utf-8")
        files[f"ppt/notesSlides/notesSlide{num}.xml"] = make_notes_xml(notes or ["(无备注)"]).encode("utf-8")
        files[f"ppt/notesSlides/_rels/notesSlide{num}.xml.rels"] = make_notes_rels(
            f"../slides/slide{num}.xml"
        ).encode("utf-8")
        sld_add.append(f'<p:sldId id="{sld_id}" r:id="rId{rid}"/>')
        rel_add.append(f'<Relationship Id="rId{rid}" Type="{REL_SLIDE}" Target="slides/slide{num}.xml"/>')
        ct_add.append(f'<Override PartName="/ppt/slides/slide{num}.xml" ContentType="{CT_SLIDE}"/>')
        ct_add.append(f'<Override PartName="/ppt/notesSlides/notesSlide{num}.xml" ContentType="{CT_NOTES}"/>')

    pres = _insert_sld_entries(pres, "".join(sld_add))
    rels = _insert_before_close(rels, "".join(rel_add))
    ct = _insert_before_close(ct, "".join(ct_add))
    files[pres_name] = pres.encode("utf-8")
    files[rels_name] = rels.encode("utf-8")
    files[ct_name] = ct.encode("utf-8")

    try:
        _write_zip(files, out_path)
        return True, None, {"slides": len(slides), "template": str(template_path)}
    except Exception as e:  # noqa: BLE001
        return False, f"write pptx failed: {e}", {}


def _extract_rel_target(rel_bytes, rel_type: str) -> str:
    try:
        text = rel_bytes.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""
    for m in re.finditer(r'<Relationship\b[^>]*>', text):
        tag = m.group(0)
        if rel_type in tag and 'Target="' in tag:
            tm = re.search(r'Target="([^"]+)"', tag)
            if tm:
                return tm.group(1)
    return ""


def _num(name: str) -> int:
    m = re.search(r"(\d+)\.xml$", name)
    return int(m.group(1)) if m else 0


def _max_rid(text: str) -> int:
    ids = re.findall(r'Id="rId(\d+)"', text)
    return max(int(x) for x in ids) if ids else 0


def _max_sld_id(text: str) -> int:
    ids = re.findall(r'sldId id="(\d+)"', text)
    return max(int(x) for x in ids) if ids else 255


def _insert_before_close(text: str, content: str) -> str:
    if "</Relationships>" in text:
        return text.replace("</Relationships>", content + "</Relationships>", 1)
    if "</Types>" in text:
        return text.replace("</Types>", content + "</Types>", 1)
    return text + content


def _insert_sld_entries(pres: str, content: str) -> str:
    if "</p:sldIdLst>" in pres:
        return pres.replace("</p:sldIdLst>", content + "</p:sldIdLst>", 1)
    if "<p:sldIdLst/>" in pres:
        return pres.replace("<p:sldIdLst/>", "<p:sldIdLst>" + content + "</p:sldIdLst>", 1)
    if "<p:sldIdLst>" in pres and "</p:sldIdLst>" not in pres:
        return pres.replace("<p:sldIdLst>", "<p:sldIdLst>" + content, 1)
    return pres.replace("</p:presentation>", "<p:sldIdLst>" + content + "</p:sldIdLst></p:presentation>", 1)


def _write_zip(files: dict, out_path: Path) -> None:
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)


def validate_pptx(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "ppt/presentation.xml" not in names:
                return False
            slides = [nm for nm in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", nm)]
            return len(slides) > 0
    except Exception:  # noqa: BLE001
        return False


def pptx_slide_count(path: Path) -> int:
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
        return len([nm for nm in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", nm)])
    except Exception:  # noqa: BLE001
        return -1


def pdf_page_count(path: Path) -> int:
    """近似页数：统计 PDF 页对象声明；无法读取/非 PDF 返回 -1。"""
    try:
        data = Path(path).read_bytes()
    except Exception:  # noqa: BLE001
        return -1
    if not data.startswith(b"%PDF"):
        return -1
    return len(re.findall(rb"/Type\s*/Page[^s]", data))


# --------------------------------------------------------------------------
# 状态计算与报告
# --------------------------------------------------------------------------
def compute_status(slides, errors, missing_material: bool) -> str:
    if missing_material and not slides:
        return "insufficient_evidence"
    if errors and not slides:
        return "input_error"
    if not slides:
        return "insufficient_evidence"
    with_ev = sum(1 for s in slides if s.get("evidence"))
    if with_ev == len(slides) and not errors:
        return "ok"
    return "partial"


def build_report(result, draft, products, out_path: Path) -> bool:
    slides = (draft or {}).get("slides") or []
    lines = [
        "# slides-01 运行报告",
        "",
        f"- case_id: {result.get('case_id')}",
        f"- status: {result.get('status')}",
        f"- 页数: {len(slides)}",
        f"- 产物: {', '.join(str(p) for p in products if p)}",
        "",
        "## 方法与版本",
        "- 主线顺序：问题 → 方法 → 结果 → 讨论/局限 → 结论（每页一个主张）",
        "- 证据溯源：每页 evidence 含 source_id + locator + 逐字 quote；kind 区分 figure/table/data/schematic",
        "- PPTX：纯标准库 OOXML 生成；有模板时复制模板包追加页，保留 master/layout/theme",
        "- 运行方式：`python3 -B scripts/main.py ...`（见 SKILL.md 第 9 节）",
        "",
        "## 限制与缺口",
    ]
    for d in result.get("degradations") or []:
        lines.append(f"- {d}")
    for u in result.get("uncertainty") or []:
        lines.append(f"- uncertainty: {u}")
    for p in result.get("pending_human") or []:
        lines.append(f"- pending_human: {p}")
    if not (result.get("degradations") or result.get("uncertainty") or result.get("pending_human")):
        lines.append("- 未记录缺口。")
    lines += [
        "",
        "## 复跑步骤",
        "1. `python3 -B scripts/main.py scaffold --input /input --output /app/output`",
        "2. 精读材料并填写 `work/draft.json`（页级计划 + evidence）",
        "3. `python3 -B scripts/main.py validate --draft work/draft.json`",
        "4. `python3 -B scripts/main.py build-pptx --draft work/draft.json --out /app/output/presentation.pptx [--template ...]`",
        "5. 渲染 PDF 并用 `pdf-pages` 核对页数一致",
        "6. `python3 -B scripts/main.py finalize --input /input --output /app/output --draft work/draft.json --pptx ... --pdf ...`",
    ]
    try:
        ensure_dir(out_path.parent)
        out_path.write_text("\n".join(lines), encoding="utf-8")
        return True
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------
# 预算台账（时间/请求阶段预算，本版侧重点）
# --------------------------------------------------------------------------
PHASE_DEADLINE = {0: 150, 1: 360, 2: 600, 3: 810, 4: 900}
PHASE_REQUEST_CAP = {0: 6, 1: 18, 2: 20, 3: 14, 4: 6}
TOTAL_SECONDS = 900
TOTAL_REQUESTS = 64


def checkpoint_state(phase: int, seconds_elapsed: int, requests_used: int, result_exists: bool, note: str = "") -> dict:
    state = {
        "phase": phase,
        "seconds_elapsed": seconds_elapsed,
        "requests_used": requests_used,
        "remaining_seconds": max(0, TOTAL_SECONDS - seconds_elapsed),
        "remaining_requests": max(0, TOTAL_REQUESTS - requests_used),
        "scaffold_done": result_exists,
        "next_action": _next_action(phase),
        "warnings": [],
    }
    if phase == 0 and seconds_elapsed > PHASE_DEADLINE[0]:
        state["warnings"].append("超过 150s 仍未完成骨架落盘：立即 scaffold 并进入收尾")
    if seconds_elapsed > PHASE_DEADLINE.get(phase, TOTAL_SECONDS):
        state["warnings"].append("超过本阶段硬停止线：立即 finalize 一版并停止增量")
    if requests_used > PHASE_REQUEST_CAP.get(phase, 0):
        state["warnings"].append("超过本阶段请求预算：转为收尾")
    if seconds_elapsed >= 810:
        state["warnings"].append("剩余不足 90s：必须已落盘最终 result.json")
    if note:
        state["note"] = note
    return state


def _next_action(phase: int) -> str:
    return {
        0: "读 case.json/task.md，scaffold 落盘 result 骨架（<150s）",
        1: "清点材料，抽取问题→方法→结果→讨论→结论主线，写 draft.json 页骨架",
        2: "逐页补 evidence（locator+quote），validate draft",
        3: "build-pptx（有模板必带 --template）+ 渲染 PDF + 核对页数",
        4: "finalize 合并 + report.md + 自检清单核对",
    }.get(phase, "收尾复核")


# --------------------------------------------------------------------------
# 最小 OOXML 模板（from-scratch 母版/版式/主题）
# --------------------------------------------------------------------------
_MASTER_XML = (
    f'<p:sldMaster {_NS_DECLS}><p:cSld><p:bg><p:bgPr>'
    '<a:solidFill><a:schemeClr val="bg1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
    '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
    '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
    '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="457200" y="274320"/><a:ext cx="8232300" cy="1143000"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
    '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="457200" y="1524000"/><a:ext cx="8232300" cy="5181600"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    '</p:spTree></p:cSld>'
    '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
    'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
    '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
    '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>'
)

_LAYOUT_XML = (
    f'<p:sldLayout {_NS_DECLS} type="obj" preserve="1"><p:cSld name="Title and Content">'
    '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
    '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
    '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="457200" y="274320"/><a:ext cx="8232300" cy="1143000"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Content Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
    '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="457200" y="1524000"/><a:ext cx="8232300" cy="5181600"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
)

_THEME_XML = (
    '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="SlidesTheme">'
    '<a:themeElements>'
    '<a:clrScheme name="Slides">'
    '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
    '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
    '<a:dk2><a:srgbClr val="1F497D"/></a:dk2><a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
    '<a:accent1><a:srgbClr val="4F81BD"/></a:accent1><a:accent2><a:srgbClr val="C0504D"/></a:accent2>'
    '<a:accent3><a:srgbClr val="9BBB59"/></a:accent3><a:accent4><a:srgbClr val="8064A2"/></a:accent4>'
    '<a:accent5><a:srgbClr val="4BACC6"/></a:accent5><a:accent6><a:srgbClr val="F79646"/></a:accent6>'
    '<a:hlink><a:srgbClr val="0000FF"/></a:hlink><a:folHlink><a:srgbClr val="800080"/></a:folHlink>'
    '</a:clrScheme>'
    '<a:fontScheme name="Slides">'
    '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
    '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
    '</a:fontScheme>'
    '<a:fmtScheme name="Slides">'
    '<a:fillStyleLst>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '</a:fillStyleLst>'
    '<a:lnStyleLst>'
    '<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
    '<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
    '<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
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
    '</a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>'
)

_CORE_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    '<dc:title>slides-01 deck</dc:title><dc:creator>slides-01 skill</dc:creator>'
    '<cp:lastModifiedBy>slides-01 skill</cp:lastModifiedBy></cp:coreProperties>'
)

_APP_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
    'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
    '<Application>slides-01 skill</Application></Properties>'
)
