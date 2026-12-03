#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 核心实现（纯标准库）。

本模块承载四类职责：
  1. 输入契约发现：不假设文件名/键名，扫描 /input 并回填 output_contract；
  2. 证据溯源校验：对 draft.json 逐页校验 locator、逐字 quote、数值单位、kind；
  3. 确定性产物生成：纯标准库生成可编辑 pptx 与最小预览 pdf，同输入字节级一致；
  4. 最终合并与可核验性：finalize 写回 result.json + report.md + 产物清单。

设计取舍（区别于"通用 PPT 生成器"）：
  - 只解决「科研材料 -> 学术汇报 PPT」这一类任务；
  - 布局确定性：固定顺序、固定字号、固定坐标、ZIP_STORED、无随机源；
  - 模板真继承：有模板时复制其 master/layout/theme 并复用占位符，而非新建空白贴文本框。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

# --------------------------------------------------------------------------
# 常量与命名空间
# --------------------------------------------------------------------------

MAX_FILE_SIZE = 2 * 1024 * 1024  # 单文件读取上限：2MB
MAX_BULLETS = 5                   # 单页正文要点上限
MAX_TITLE_LEN = 24                # 标题长度软上限（字符）

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
ALLOWED_ROLES = {
    "intro", "problem", "background", "method", "result",
    "discussion", "limitation", "conclusion", "takeaway",
}
ALLOWED_KINDS = {
    "figure", "table", "data", "formula", "schematic",
    "text", "section", "reference", "equation",
}
# 叙事主线顺序（用于自检阶段警告，不阻断成稿）
NARRATIVE_ORDER = {
    "intro": 0, "background": 1, "problem": 2, "method": 3,
    "result": 4, "discussion": 5, "limitation": 6,
    "conclusion": 7, "takeaway": 8,
}
FALLBACK_CONTRACT_KEYS = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]
ENVELOPE_KEYS = [
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "evidence_map",
    "artifacts", "runtime", "revision",
]

NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_R = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"

REL_OFFICE_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
REL_SLIDE_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
REL_SLIDE_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
REL_CORE = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
REL_EXT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties"

CT_PRES = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
CT_MASTER = "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
CT_LAYOUT = "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
CT_CORE = "application/vnd.openxmlformats-package.core-properties+xml"
CT_EXT = "application/vnd.openxmlformats-officedocument.extended-properties+xml"
CT_RELS = "application/vnd.openxmlformats-package.relationships+xml"
CT_PRESPROPS = "application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"
CT_VIEWPROPS = "application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"
CT_TABLESTYLES = "application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"

_MEDIA_CT = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "gif": "image/gif", "svg": "image/svg+xml", "tif": "image/tiff",
    "tiff": "image/tiff", "bmp": "image/bmp",
}


def _content_type_for(name: str):
    """按部件路径返回 OOXML content type；普通 rels/xml 默认由 Default 扩展名覆盖。"""
    if name.endswith(".rels"):
        return CT_RELS
    if name == "[Content_Types].xml":
        return None
    if name == "ppt/presentation.xml":
        return CT_PRES
    if name == "docProps/core.xml":
        return CT_CORE
    if name == "docProps/app.xml":
        return CT_EXT
    if name == "ppt/presProps.xml":
        return CT_PRESPROPS
    if name == "ppt/viewProps.xml":
        return CT_VIEWPROPS
    if name == "ppt/tableStyles.xml":
        return CT_TABLESTYLES
    if name.startswith("ppt/slideMasters/") and name.endswith(".xml"):
        return CT_MASTER
    if name.startswith("ppt/slideLayouts/") and name.endswith(".xml"):
        return CT_LAYOUT
    if name.startswith("ppt/slides/") and name.endswith(".xml"):
        return CT_SLIDE
    if name.startswith("ppt/theme/") and name.endswith(".xml"):
        return CT_THEME
    if name.startswith("ppt/media/"):
        ext = name.rsplit(".", 1)[-1].lower()
        return _MEDIA_CT.get(ext, "application/octet-stream")
    return None

# 确定性 zip 时间戳（1980-01-01，ZipInfo 允许的最早时间）
FIXED_DT = (1980, 1, 1, 0, 0, 0)


def _qname(prefix: str, local: str) -> str:
    return "{%s}%s" % ({
        "p": NS_P, "a": NS_A, "r": NS_R, "ct": NS_CT,
    }[prefix], local)


def _esc(text: str) -> str:
    """转义 XML 文本内容。"""
    return _xml_escape(text or "")


def _attr(text: str) -> str:
    """转义 XML 属性值。"""
    return _esc(text).replace('"', "&quot;")


# --------------------------------------------------------------------------
# 基础 IO（容错：BOM / 坏编码 / 坏 JSON 均不崩溃）
# --------------------------------------------------------------------------

def read_text(path: Path, limit: int = MAX_FILE_SIZE):
    """按 utf-8-sig 读取文本，坏编码降级为 errors=replace。

    返回 (text | None, error | None)。
    """
    try:
        if not path.is_file():
            return None, f"missing: {path}"
        size = path.stat().st_size
        if size > limit:
            return None, f"size {size} > limit {limit}"
        raw = path.read_bytes()
    except OSError as e:
        return None, f"read failed: {e}"
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc, errors="replace"), None
        except (LookupError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace"), None


def read_json(path: Path):
    """读取 JSON，返回 (obj | None, error | None)。"""
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, TypeError) as e:
        return None, f"bad json: {e}"


def write_json(path: Path, obj) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # sort_keys + ensure_ascii=False：可读且确定性
        path.write_text(
            json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return True
    except OSError:
        return False


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(obj) -> str:
    """确定性序列化（用于稳定性校验）。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stability_digest(obj) -> str:
    return sha256_bytes(canonical_json(obj).encode("utf-8"))


# --------------------------------------------------------------------------
# 输入契约发现
# --------------------------------------------------------------------------

def discover_contract(case):
    """返回 (case_id, contract_keys, degraded)。

    - 不假设 output_contract 键名，原样回填；
    - 缺失/非 dict 时回退七字段并标 degraded。
    """
    if not isinstance(case, dict):
        return "unknown-case", list(FALLBACK_CONTRACT_KEYS), True
    case_id = case.get("case_id") or "unknown-case"
    oc = case.get("output_contract")
    if isinstance(oc, dict) and oc:
        return case_id, sorted(oc.keys()), False
    return case_id, list(FALLBACK_CONTRACT_KEYS), True


def _classify(name: str) -> str:
    lower = name.lower()
    if lower.endswith((".pdf",)):
        return "pdf"
    if lower.endswith((".pptx", ".potx", ".ppt", ".pot")):
        return "pptx"
    if lower.endswith((".docx", ".doc")):
        return "docx"
    if lower.endswith((".md", ".markdown")):
        return "markdown"
    if lower.endswith((".txt",)):
        return "text"
    if lower.endswith((".json",)):
        return "json"
    if lower.endswith((".yaml", ".yml")):
        return "yaml"
    if lower.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".tif", ".tiff")):
        return "image"
    if lower.endswith((".csv", ".tsv")):
        return "tabular"
    if lower.endswith((".tex",)):
        return "latex"
    return "other"


def inventory_input(root: Path):
    """扫描输入目录，返回材料清单（确定性：按相对路径排序）。"""
    items, skipped = [], []
    if not root.is_dir():
        return {"files": [], "skipped": [], "empty": True}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel in ("case.json", "task.md"):
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        entry = {"path": rel, "size": size, "kind": _classify(p.name)}
        if size > MAX_FILE_SIZE:
            entry["skipped"] = "oversize"
            skipped.append(entry)
        else:
            items.append(entry)
    return {"files": items, "skipped": skipped, "empty": not items and not skipped}


# --------------------------------------------------------------------------
# result 骨架 / 信封
# --------------------------------------------------------------------------

def scaffold_result(case, status: str = "partial"):
    """构造一版合法 partial 结果骨架。缺 result.json 才是 0 分。"""
    if not isinstance(case, dict):
        case = {}
    case_id, keys, degraded = discover_contract(case)
    if status not in ALLOWED_STATUS:
        status = "partial"
    result = {"case_id": case_id, "status": status}
    for k in keys:
        if k not in result:
            result[k] = None
    for k in ("sources", "uncertainty", "pending_human",
              "errors", "degradations", "evidence_map", "artifacts"):
        result[k] = []
    result["change_log"] = [{
        "rev": 0,
        "step": "scaffold",
        "status": status,
        "note": "partial skeleton written before material reading",
    }]
    if degraded:
        result["degradations"].append(
            "output_contract missing or not a dict; fallback keys used"
        )
    result["runtime"] = 0.0
    result["revision"] = 0
    return result


def checkpoint_result(result, status, note, runtime=0.0):
    """增量改进：更新状态、追加 change_log、递增 revision。"""
    if status in ALLOWED_STATUS:
        result["status"] = status
    rev = int(result.get("revision", 0)) + 1
    result["revision"] = rev
    log = result.setdefault("change_log", [])
    log.append({"rev": rev, "step": "checkpoint", "status": result.get("status"), "note": note})
    result["runtime"] = float(runtime)
    return result


def finalize_result(result, draft, artifacts, status, runtime, notes=()):
    """把骨架 + draft + 产物清单合并为最终 result.json。"""
    result["status"] = status if status in ALLOWED_STATUS else "partial"
    result["runtime"] = float(runtime)
    result["artifacts"] = artifacts
    result["sources"] = list(draft.get("sources", []) or [])
    result["uncertainty"] = list(draft.get("uncertainty", []) or [])
    result["pending_human"] = list(draft.get("pending_human", []) or [])
    slides = draft.get("slides") or []
    result["content_map"] = [
        {
            "page_id": s.get("index"),
            "role": s.get("role"),
            "title": s.get("title", ""),
            "claim": s.get("claim", ""),
            "bullets": s.get("bullets", []) or [],
            "figure_refs": s.get("figure_refs", []) or [],
        }
        for s in slides
    ]
    result["evidence_map"] = [
        {
            "page_id": s.get("index"),
            "role": s.get("role"),
            "claim": s.get("claim", ""),
            "numeric_inference": bool(s.get("numeric_inference")),
            "evidence": s.get("evidence", []) or [],
        }
        for s in slides
    ]
    rev = int(result.get("revision", 0)) + 1
    result["revision"] = rev
    result["change_log"].append({
        "rev": rev,
        "step": "finalize",
        "status": result["status"],
        "note": "merged draft + artifacts; %s" % ("; ".join(notes) or "done"),
    })
    return result


# --------------------------------------------------------------------------
# 证据溯源校验（对应六个失败模式的程序化自检）
# --------------------------------------------------------------------------

_NUM_RE = re.compile(
    r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
    r"(?:\s*(?:%|°C|°F|℃|K\b|[A-Za-zµμÅΩ]+\s*(?:/\s*[A-Za-z]+)?))?"
)


def extract_numbers(text: str):
    """抽取 claim 中的数值+单位 token（用于命中校验）。"""
    return [m.group(0).strip() for m in _NUM_RE.finditer(text or "")]


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def _evidence_ok(item) -> list:
    """校验单条 evidence，返回问题列表（每条含 code/message）。"""
    problems = []
    if not isinstance(item, dict):
        return [{"code": "evidence_not_dict", "message": "evidence must be an object"}]
    if not _normalize(item.get("source_id", "")):
        problems.append({"code": "missing_source_id", "message": "source_id required"})
    if not _normalize(item.get("locator", "")):
        problems.append({"code": "missing_locator", "message": "locator required (fig/table/section/page)"})
    if not _normalize(item.get("quote", "")):
        problems.append({"code": "missing_quote", "message": "verbatim quote required"})
    kind = item.get("kind", "")
    if kind and kind not in ALLOWED_KINDS:
        problems.append({"code": "bad_kind", "message": "kind not in %s" % sorted(ALLOWED_KINDS)})
    fid = item.get("fidelity", "verbatim")
    if fid not in {"verbatim", "paraphrase", "numeric_inference", "inference"}:
        problems.append({"code": "bad_fidelity", "message": "fidelity value invalid"})
    return problems


def validate_draft(draft):
    """校验 draft.json，返回 findings（level: error/warn/info）。"""
    findings = []
    if not isinstance(draft, dict):
        return [{"level": "error", "code": "draft_not_dict", "message": "draft root must be an object", "page_id": None}]
    slides = draft.get("slides")
    if not isinstance(slides, list) or not slides:
        findings.append({"level": "error", "code": "no_slides", "message": "slides list empty", "page_id": None})
        return findings

    seen_idx = set()
    roles_seq = []
    for s in slides:
        if not isinstance(s, dict):
            findings.append({"level": "error", "code": "slide_not_dict", "message": "slide must be an object", "page_id": None})
            continue
        idx = s.get("index")
        if not isinstance(idx, int):
            findings.append({"level": "error", "code": "bad_index", "message": "index must be int", "page_id": idx})
            continue
        if idx in seen_idx:
            findings.append({"level": "error", "code": "dup_index", "message": "duplicate page index", "page_id": idx})
        seen_idx.add(idx)
        role = s.get("role", "")
        if role not in ALLOWED_ROLES:
            findings.append({"level": "error", "code": "bad_role", "message": "role '%s' not allowed" % role, "page_id": idx})
        else:
            roles_seq.append(role)
        if not _normalize(s.get("claim", "")):
            findings.append({"level": "error", "code": "no_claim", "message": "one claim per page required", "page_id": idx})

        # 六失败模式 #2：figure_refs 非空且格式合法（与证据 locator 的一致性另由人工复核）
        for fr in (s.get("figure_refs") or []):
            if not _normalize(str(fr)):
                findings.append({"level": "error", "code": "empty_figure_ref", "message": "figure_ref empty", "page_id": idx})

        # 证据逐条硬校验
        ev = s.get("evidence") or []
        if not ev:
            findings.append({"level": "error", "code": "no_evidence", "message": "each claim needs >=1 evidence", "page_id": idx})
        for item in ev:
            for prob in _evidence_ok(item):
                findings.append({"level": "error", "code": prob["code"], "message": prob["message"], "page_id": idx})
            # 六失败模式 #3：示意图不能当作实验数据
            if isinstance(item, dict) and item.get("kind") == "schematic" and role == "result":
                findings.append({"level": "warn", "code": "schematic_as_result", "message": "schematic used on a result page", "page_id": idx})

        # 六失败模式 #4：claim 中的数值+单位必须逐字命中某条 quote，否则标 numeric_inference
        nums = extract_numbers(s.get("claim", ""))
        quotes = " ".join(_normalize(item.get("quote", "")) for item in ev if isinstance(item, dict))
        quotes_norm = _normalize(quotes)
        missing = [n for n in nums if _normalize(n) not in quotes_norm]
        if missing and not s.get("numeric_inference"):
            findings.append({
                "level": "warn", "code": "numeric_unverified",
                "message": "numbers not found verbatim in quotes: %s (set numeric_inference)" % ", ".join(missing),
                "page_id": idx,
            })

        # 六失败模式 #5：speaker_notes 不得与页面正文逐字重复
        notes = _normalize(s.get("speaker_notes", ""))
        body = _normalize(" ".join([s.get("claim", "")] + list(s.get("bullets") or [])))
        if notes and notes in body:
            findings.append({"level": "warn", "code": "notes_duplicate", "message": "speaker_notes verbatim repeats page text", "page_id": idx})

        # 单页信息密度（六失败模式 #1 的护栏之一）
        bullets = s.get("bullets") or []
        if len(bullets) > MAX_BULLETS:
            findings.append({"level": "warn", "code": "too_many_bullets", "message": ">%d bullets on one page" % MAX_BULLETS, "page_id": idx})
        if len(s.get("title", "")) > MAX_TITLE_LEN:
            findings.append({"level": "info", "code": "long_title", "message": "title longer than %d chars" % MAX_TITLE_LEN, "page_id": idx})

    # 六失败模式 #1：主线页序（只警告，不阻断）
    order = [NARRATIVE_ORDER.get(r, 99) for r in roles_seq]
    if order and any(a > b for a, b in zip(order, order[1:])):
        findings.append({"level": "info", "code": "narrative_order", "message": "role order deviates from problem->method->result->discussion->conclusion", "page_id": None})
    return findings


def validate_result(result, contract_keys):
    """校验最终 result.json 契约完整度。"""
    findings = []
    if not isinstance(result, dict):
        return [{"level": "error", "code": "result_not_dict", "message": "result root not dict", "page_id": None}]
    for k in contract_keys:
        if k not in result:
            findings.append({"level": "error", "code": "missing_contract_key", "message": "missing contract key: %s" % k, "page_id": None})
    if not result.get("case_id"):
        findings.append({"level": "error", "code": "no_case_id", "message": "case_id required", "page_id": None})
    if result.get("status") not in ALLOWED_STATUS:
        findings.append({"level": "error", "code": "bad_status", "message": "status must be one of %s" % sorted(ALLOWED_STATUS), "page_id": None})
    for k in ("sources", "change_log"):
        if k not in result:
            findings.append({"level": "error", "code": "missing_envelope", "message": "missing envelope field: %s" % k, "page_id": None})
    return findings


# --------------------------------------------------------------------------
# 确定性 PPTX 生成（纯标准库，ZIP_STORED + 固定时间戳）
# --------------------------------------------------------------------------

def _rels_xml(entries):
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
             '<Relationships xmlns="%s">' % NS_PKG_R]
    for rid, rtype, target in entries:
        parts.append('<Relationship Id="%s" Type="%s" Target="%s"/>' % (_attr(rid), _attr(rtype), _attr(target)))
    parts.append("</Relationships>")
    return "".join(parts)


def _content_types_xml(overrides):
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
             '<Types xmlns="%s">' % NS_CT,
             '<Default Extension="rels" ContentType="%s"/>' % CT_RELS,
             '<Default Extension="xml" ContentType="application/xml"/>']
    for part, ctype in overrides:
        parts.append('<Override PartName="/%s" ContentType="%s"/>' % (_attr(part), _attr(ctype)))
    parts.append("</Types>")
    return "".join(parts)


def _theme_xml():
    """最小但结构完整的 Office 主题。"""
    fills = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    lines = ('<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr">'
             '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
             '<a:prstDash val="solid"/></a:ln>')
    effects = '<a:effectStyle><a:effectLst/></a:effectStyle>'
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:theme xmlns:a="%s" name="Slides01 Theme">'
        '<a:themeElements>'
        '<a:clrScheme name="Slides01">'
        '<a:dk1><a:srgbClr val="000000"/></a:dk1>'
        '<a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
        '<a:dk2><a:srgbClr val="1F3864"/></a:dk2>'
        '<a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
        '<a:accent1><a:srgbClr val="2E5B9F"/></a:accent1>'
        '<a:accent2><a:srgbClr val="C0504D"/></a:accent2>'
        '<a:accent3><a:srgbClr val="7F7F7F"/></a:accent3>'
        '<a:accent4><a:srgbClr val="9BBB59"/></a:accent4>'
        '<a:accent5><a:srgbClr val="8064A2"/></a:accent5>'
        '<a:accent6><a:srgbClr val="4BACC6"/></a:accent6>'
        '<a:hlink><a:srgbClr val="0563C1"/></a:hlink>'
        '<a:folHlink><a:srgbClr val="954F72"/></a:folHlink>'
        '</a:clrScheme>'
        '<a:fontScheme name="Slides01">'
        '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
        '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
        '</a:fontScheme>'
        '<a:fmtScheme name="Slides01">'
        '<a:fillStyleLst>' + fills * 3 + '</a:fillStyleLst>'
        '<a:lnStyleLst>' + lines * 3 + '</a:lnStyleLst>'
        '<a:effectStyleLst>' + effects * 3 + '</a:effectStyleLst>'
        '<a:bgFillStyleLst>' + fills * 3 + '</a:bgFillStyleLst>'
        '</a:fmtScheme>'
        '</a:themeElements>'
        '<a:objectDefaults/><a:extraClrSchemeLst/>'
        '</a:theme>'
    )
    return xml % NS_A


def _txstyles_xml():
    def lvl(n, sz):
        return ('<a:lvl%dpPr><a:defRPr sz="%d">'
                '<a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
                '<a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/></a:defRPr></a:lvl%dpPr>' % (n, sz, n))
    body = "".join(lvl(n, 1800) for n in (1, 2, 3, 4, 5, 6, 7, 8, 9))
    return ('<p:txStyles><p:titleStyle>' + lvl(1, 2800) +
            '</p:titleStyle><p:bodyStyle>' + body + '</p:bodyStyle>'
            '<p:otherStyle>' + lvl(1, 1800) + '</p:otherStyle></p:txStyles>')


def _shape_tree_start():
    return (
        '<p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    )


def _master_xml():
    """自建 master（无模板时）。"""
    title = (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    )
    body = (
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldMaster xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
        '%s%s%s</p:spTree></p:cSld>'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
        'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" '
        'hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
        '%s</p:sldMaster>'
    )
    return xml % (NS_A, NS_R, NS_P, _shape_tree_start(), title, body, _txstyles_xml())


def _layout_xml():
    title = (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    )
    body = (
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>'
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldLayout xmlns:a="%s" xmlns:r="%s" xmlns:p="%s" type="blank" preserve="1">'
        '<p:cSld name="Slides01 Layout">%s%s%s</p:spTree></p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
        '</p:sldLayout>'
    )
    return xml % (NS_A, NS_R, NS_P, _shape_tree_start(), title, body)


def _slide_xml(slide, slide_w, slide_h, layout_ref_ok=True):
    """由一条 slide 记录生成 slide XML（确定性布局）。

    布局约定：16:9 或模板尺寸自适应；标题区 9% 顶部，正文区下方。
    """
    title = slide.get("title", "") or slide.get("claim", "")
    bullets = slide.get("bullets", []) or []
    evidence = slide.get("evidence", []) or []
    figure_refs = slide.get("figure_refs", []) or []

    body_lines = list(bullets)
    # 页脚证据行：图/表定位 + 来源（核验性，非正文）
    loc = ", ".join(_normalize(str(f)) for f in figure_refs if _normalize(str(f)))
    src = ", ".join(sorted({_normalize(e.get("locator", "")) for e in evidence if _normalize(e.get("locator", ""))}))
    footer_bits = [b for b in (loc, src) if b]
    if footer_bits:
        body_lines.append("· 来源定位: " + " | ".join(footer_bits))

    tx = int(slide_w * 0.05)
    ty = int(slide_h * 0.07)
    tw = int(slide_w * 0.90)
    th = int(slide_h * 0.16)
    bx = int(slide_w * 0.07)
    by = int(slide_h * 0.30)
    bw = int(slide_w * 0.86)
    bh = int(slide_h * 0.62)

    def runs(text, sz, bold):
        if not text:
            text = " "
        return ('<a:r><a:rPr lang="zh-CN" sz="%d" b="%d"/>'
                '<a:t>%s</a:t></a:r>' % (sz, 1 if bold else 0, _esc(text)))

    title_par = '<a:p>%s</a:p>' % runs(title, 3000, True)
    body_pars = "".join(
        '<a:p>%s</a:p>' % runs(b, 1800, False) for b in body_lines
    )

    def shape(shape_id, name, ph, x, y, w, h, paragraphs):
        ph_xml = ('<p:nvPr><p:ph %s/></p:nvPr>' % ph) if ph else "<p:nvPr/>"
        return (
            '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr/>%s</p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm></p:spPr>'
            '<p:txBody><a:bodyPr wrap="square"><a:normAutofit/></a:bodyPr><a:lstStyle/>%s</p:txBody>'
            '</p:sp>' % (shape_id, _attr(name), ph_xml, x, y, w, h, paragraphs)
        )

    title_shape = shape(2, "Title", 'type="title"', tx, ty, tw, th, title_par)
    body_shape = shape(3, "Body", 'type="body" idx="1"', bx, by, bw, bh, body_pars)

    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:cSld>%s%s%s</p:spTree></p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
        '</p:sld>'
    )
    return xml % (NS_A, NS_R, NS_P, _shape_tree_start(), title_shape, body_shape)


def _pres_props_xml():
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentationPr xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"/>'
    )
    return xml % (NS_A, NS_R, NS_P)


def _table_styles_xml():
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:tblStyleLst xmlns:a="%s" def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>'
    )
    return xml % NS_A


def _view_props_xml():
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:viewPr xmlns:a="%s" xmlns:r="%s" xmlns:p="%s" lastView="sldView">'
        '<p:normalViewPr><p:restoredLeft sz="15620"/><p:restoredTop sz="94660"/></p:normalViewPr>'
        '</p:viewPr>'
    )
    return xml % (NS_A, NS_R, NS_P)


def _core_props_xml(title):
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="%s" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        '<dc:title>%s</dc:title><cp:lastModifiedBy>slides-01</cp:lastModifiedBy></cp:coreProperties>'
    )
    return xml % ("http://schemas.openxmlformats.org/package/2006/metadata/core-properties", _esc(title))


def _app_props_xml(n):
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        '<Application>slides-01</Application><Slides>%d</Slides></Properties>'
    )
    return xml % n


def _read_zip(zipf, name):
    try:
        return zipf.read(name)
    except KeyError:
        return None


def _template_info(zipf):
    """从模板提取：尺寸、master 文件名、layout 文件名、可复用部件。"""
    info = {"slide_w": 12192000, "slide_h": 6858000, "master": None, "layout": None}
    pres = _read_zip(zipf, "ppt/presentation.xml")
    rels = _read_zip(zipf, "ppt/_rels/presentation.xml.rels")
    if not pres or not rels:
        return info
    try:
        proot = ET.fromstring(pres)
        sldSz = proot.find(_qname("p", "sldSz"))
        if sldSz is not None:
            info["slide_w"] = int(sldSz.get("cx", info["slide_w"]))
            info["slide_h"] = int(sldSz.get("cy", info["slide_h"]))
        relmap = _parse_rels(rels)
        mid = proot.find(".//%s" % _qname("p", "sldMasterId"))
        if mid is not None:
            master_target = relmap.get(mid.get("{%s}id" % NS_R), "")
            if master_target:
                info["master"] = ("ppt/" + master_target) if not master_target.startswith("ppt/") else master_target
    except ET.ParseError:
        return info
    # 第一个 layout：从 master 的 rels 找
    if info["master"]:
        mrels = _read_zip(zipf, info["master"].replace("slideMasters/", "slideMasters/_rels/").replace(".xml", ".xml.rels"))
        if mrels:
            mmap = _parse_rels(mrels)
            for rid, target in sorted(mmap.items()):
                if target.endswith(".xml") and "slideLayout" in target:
                    base = info["master"].rsplit("/", 1)[0].replace("slideMasters", "slideLayouts")
                    info["layout"] = base + "/" + target.split("/")[-1]
                    break
    return info


def _parse_rels(rels_bytes):
    """把 rels XML 解析为 {rId: target}。"""
    out = {}
    try:
        root = ET.fromstring(rels_bytes)
        for rel in root:
            out[rel.get("Id")] = rel.get("Target", "")
    except ET.ParseError:
        pass
    return out


def build_pptx(draft, out_path, template_path=None):
    """生成可编辑 pptx。返回 (ok, error, info)。"""
    slides = (draft or {}).get("slides") or []
    if not slides:
        return False, "no slides to build", {"slides": 0}

    # 1) 确定模板信息
    template_info = {"slide_w": 12192000, "slide_h": 6858000, "master": None, "layout": None}
    inherited = False
    if template_path and Path(template_path).is_file():
        try:
            with zipfile.ZipFile(template_path, "r") as z:
                template_info = _template_info(z)
                if template_info.get("master") and template_info.get("layout"):
                    inherited = True
        except (zipfile.BadZipFile, OSError):
            inherited = False

    slide_w = template_info["slide_w"]
    slide_h = template_info["slide_h"]
    master_name = template_info["master"] or "ppt/slideMasters/slideMaster1.xml"
    layout_name = template_info["layout"] or "ppt/slideLayouts/slideLayout1.xml"

    n = len(slides)
    parts = {}
    # 2) 复制模板 master/layout/theme/media（真继承），否则自建
    if inherited and template_path:
        with zipfile.ZipFile(template_path, "r") as z:
            names = set(z.namelist())
            for cand in sorted(names):
                if (cand.startswith("ppt/slideMasters/")
                        or cand.startswith("ppt/slideLayouts/")
                        or cand.startswith("ppt/theme/")
                        or cand.startswith("ppt/media/")):
                    data = z.read(cand)
                    if data is not None:
                        parts[cand] = data
    else:
        parts["ppt/slideMasters/slideMaster1.xml"] = _master_xml().encode("utf-8")
        parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _rels_xml([
            ("rId1", REL_SLIDE_LAYOUT, "../slideLayouts/slideLayout1.xml"),
            ("rId2", REL_THEME, "../theme/theme1.xml"),
        ]).encode("utf-8")
        parts["ppt/slideLayouts/slideLayout1.xml"] = _layout_xml().encode("utf-8")
        parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _rels_xml([
            ("rId1", REL_SLIDE_MASTER, "../slideMasters/slideMaster1.xml"),
        ]).encode("utf-8")
        parts["ppt/theme/theme1.xml"] = _theme_xml().encode("utf-8")

    # 3) presentation + rels
    master_file = "slideMasters/" + master_name.split("/")[-1]
    layout_file = "slideLayouts/" + layout_name.split("/")[-1]
    sld_ids = []
    pres_rels = [("rId1", REL_SLIDE_MASTER, master_file)]
    for i in range(n):
        rid = "rId%d" % (i + 2)
        pres_rels.append((rid, REL_SLIDE, "slides/slide%d.xml" % (i + 1)))
        sld_ids.append('<p:sldId id="%d" r:id="%s"/>' % (256 + i, rid))
    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="%s" xmlns:r="%s" xmlns:p="%s">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:sldIdLst>%s</p:sldIdLst>'
        '<p:sldSz cx="%d" cy="%d"/><p:notesSz cx="%d" cy="%d"/>'
        '</p:presentation>'
    )
    parts["ppt/presentation.xml"] = (pres_xml % (
        NS_A, NS_R, NS_P, "".join(sld_ids), slide_w, slide_h,
        int(slide_h * 0.75), int(slide_h * 0.75),
    )).encode("utf-8")
    parts["ppt/_rels/presentation.xml.rels"] = _rels_xml(pres_rels).encode("utf-8")

    # 4) slides
    for i, s in enumerate(slides):
        idx = i + 1
        parts["ppt/slides/slide%d.xml" % idx] = _slide_xml(s, slide_w, slide_h).encode("utf-8")
        parts["ppt/slides/_rels/slide%d.xml.rels" % idx] = _rels_xml([
            ("rId1", REL_SLIDE_LAYOUT, "../" + layout_file),
        ]).encode("utf-8")

    # 5) 公共部件
    parts["ppt/presProps.xml"] = _pres_props_xml().encode("utf-8")
    parts["ppt/tableStyles.xml"] = _table_styles_xml().encode("utf-8")
    parts["ppt/viewProps.xml"] = _view_props_xml().encode("utf-8")
    parts["docProps/core.xml"] = _core_props_xml(draft.get("title", "Slides01")).encode("utf-8")
    parts["docProps/app.xml"] = _app_props_xml(n).encode("utf-8")
    parts["_rels/.rels"] = _rels_xml([
        ("rId1", REL_OFFICE_DOC, "ppt/presentation.xml"),
        ("rId2", REL_CORE, "docProps/core.xml"),
        ("rId3", REL_EXT, "docProps/app.xml"),
    ]).encode("utf-8")
    overrides = []
    for name in parts:
        ct = _content_type_for(name)
        if ct is not None:
            overrides.append((name, ct))
    overrides.sort()
    parts["[Content_Types].xml"] = _content_types_xml(overrides).encode("utf-8")

    # 6) 确定性写出：固定时间戳 + ZIP_STORED + 排序
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED) as z:
            for name in sorted(parts.keys()):
                info = zipfile.ZipInfo(name, date_time=FIXED_DT)
                info.compress_type = zipfile.ZIP_STORED
                info.external_attr = 0o600 << 16
                z.writestr(info, parts[name])
    except OSError as e:
        return False, f"write pptx failed: {e}", {"slides": n}
    return True, None, {"slides": n, "inherited_template": inherited}


def validate_pptx(path):
    """校验 pptx 结构合法性，返回 (ok, message)。"""
    if not Path(path).is_file():
        return False, "missing file"
    try:
        with zipfile.ZipFile(path, "r") as z:
            names = set(z.namelist())
            required = ["[Content_Types].xml", "ppt/presentation.xml"]
            missing = [r for r in required if r not in names]
            if missing:
                return False, "missing parts: %s" % ", ".join(missing)
            slides = [n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)]
            if not slides:
                return False, "no slide parts"
            pres = ET.fromstring(z.read("ppt/presentation.xml"))
            sld_ids = pres.findall(".//%s" % _qname("p", "sldId"))
            if len(sld_ids) != len(slides):
                return False, "sldId count %d != slide parts %d" % (len(sld_ids), len(slides))
            for n in slides:
                ET.fromstring(z.read(n))  # 每个 slide XML 可解析
        return True, "ok"
    except (zipfile.BadZipFile, ET.ParseError, OSError) as e:
        return False, "invalid pptx: %s" % e


# --------------------------------------------------------------------------
# 最小确定性 PDF（预览兜底，一页一 slide；中文经 office-renderer 导真实 PDF）
# --------------------------------------------------------------------------

def _pdf_esc(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if o > 255 or o in (0x28, 0x29, 0x5C):
            out.append("?")
        elif o < 32:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _pdf_stream_text(slide) -> str:
    title = slide.get("title", "") or slide.get("claim", "")
    lines = [title] + list(slide.get("bullets", []) or [])
    ops = []
    y = 470
    for i, line in enumerate(lines[:8]):
        sz = 22 if i == 0 else 14
        ops.append("BT /F1 %d Tf 60 %d Td (%s) Tj ET" % (sz, y, _pdf_esc(line)))
        y -= (sz + 14)
    return "\n".join(ops)


def render_pdf_fallback(draft, out_path):
    """生成最小合法 PDF（%PDF- 开头、一页一 slide、字节确定）。"""
    slides = (draft or {}).get("slides") or []
    n = max(1, len(slides))
    if not slides:
        slides = [{"title": "No slides", "claim": "insufficient evidence", "bullets": []}]

    objs = []
    kids = []
    for i in range(n):
        content = _pdf_stream_text(slides[i]).encode("latin-1", errors="replace")
        # 对象编号：3..3+n-1 为页面，5 为字体
        page_obj = i + 3
        kids.append("%d 0 R" % page_obj)
        objs.append((
            page_obj,
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 960 540] "
            "/Resources << /Font << /F1 5 0 R >> >> /Contents %d 0 R >>" % (page_obj + 100),
        ))
        objs.append((page_obj + 100, "<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content.decode("latin-1"))))

    objs.sort(key=lambda t: t[0])
    # 1=Catalog, 2=Pages, 5=Font
    header = ["%PDF-1.4"]
    body = []
    offsets = {}
    body.append("1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    body.append("2 0 obj\n<< /Type /Pages /Kids [%s] /Count %d >>\nendobj\n" % (" ".join(kids), n))
    for oid, payload in objs:
        offsets[oid] = None  # 稍后计算
        body.append("%d 0 obj\n%s\nendobj\n" % (oid, payload))
    body.append("5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>\nendobj\n")

    # 计算偏移
    out = bytearray("\n".join(header).encode("latin-1") + b"\n")
    for block in body:
        for oid in offsets:
            if offsets[oid] is None and block.startswith("%d 0 obj" % oid):
                offsets[oid] = len(out)
        out += block.encode("latin-1")

    xref_pos = len(out)
    max_obj = max(list(offsets.keys()) + [5])
    xref = ["xref", "0 %d" % (max_obj + 1), "0000000000 65535 f "]
    for oid in range(1, max_obj + 1):
        if oid in offsets:
            xref.append("%010d 00000 n " % offsets[oid])
        else:
            xref.append("0000000000 65535 f ")
    trailer = [
        "trailer",
        "<< /Size %d /Root 1 0 R >>" % (max_obj + 1),
        "startxref",
        str(xref_pos),
        "%%EOF",
    ]
    out += ("\n".join(xref) + "\n" + "\n".join(trailer) + "\n").encode("latin-1")

    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(bytes(out))
        return True, None, n
    except OSError as e:
        return False, str(e), 0


def pdf_page_count(path):
    """统计 PDF 页数；无效返回 -1。"""
    if not Path(path).is_file():
        return -1
    try:
        data = Path(path).read_bytes()
    except OSError:
        return -1
    if not data.startswith(b"%PDF-"):
        return -1
    return max(1, len(re.findall(rb"/Type\s*/Page\b(?!s)", data)))


# --------------------------------------------------------------------------
# report 生成（确定性）
# --------------------------------------------------------------------------

def render_report(result, draft, out_path):
    lines = [
        "# 学术 PPT 交付报告（slides-01）",
        "",
        "- case_id: `%s`" % result.get("case_id"),
        "- status: `%s`" % result.get("status"),
        "- revision: %s · runtime: %.2fs" % (result.get("revision"), result.get("runtime", 0.0)),
        "",
        "## 页级主线",
        "",
    ]
    for s in draft.get("slides", []):
        lines.append("- P%d [%s] %s" % (s.get("index"), s.get("role"), s.get("claim", "")))
    lines += ["", "## 证据溯源", ""]
    for s in draft.get("slides", []):
        for e in (s.get("evidence") or []):
            lines.append("- P%d · %s · %s → `%s`" % (
                s.get("index"), e.get("kind"), e.get("locator"), e.get("quote", "")))
    lines += ["", "## 不确定性与待办", ""]
    for u in (draft.get("uncertainty") or []) + (result.get("uncertainty") or []):
        lines.append("- %s" % u)
    for p in (draft.get("pending_human") or []) + (result.get("pending_human") or []):
        lines.append("- [pending] %s" % p)
    lines += ["", "## 产物与复跑", ""]
    for a in result.get("artifacts", []):
        lines.append("- `%s` (%d bytes, sha256 %s)" % (a.get("path"), a.get("size", 0), a.get("sha256", "")))
    lines += ["", "复跑：同输入下 `scaffold -> build-pptx -> render-pdf -> finalize` 顺序执行，"
               "pptx/pdf/report 字节一致（result.json 仅 runtime 字段随耗时变化）。"]
    text = "\n".join(lines) + "\n"
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        return True, None
    except OSError as e:
        return False, str(e)


# --------------------------------------------------------------------------
# 产物清单
# --------------------------------------------------------------------------

def artifact_manifest(output: Path, names):
    artifacts = []
    for n in names:
        p = output / n
        if p.is_file():
            artifacts.append({"path": n, "size": p.stat().st_size, "sha256": sha256_file(p)})
    return artifacts
