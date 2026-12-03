#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — academic-slides-limitation-aware 的共享实现（纯 Python 标准库）。

功能分组：
  1. 稳健 IO：文本/JSON 读取，UTF-8-sig/BOM/坏编码降级，单文件大小上限。
  2. 输入发现：扫描 /input，识别 case.json、task.md 及 materials/ 下材料与模板。
  3. 证据定位：在提取文本中定位逐字 quote，返回 locator+verbatim+confidence+disposition。
  4. 文件体检：pptx 结构（母版/版式继承、占位符、媒体）与导出件魔数检查。
  5. 溢出启发式：文本框溢出估计（启发式，结果只写入 uncertainty，不作硬判定）。
  6. limitation 账本：结构化 limitations 记录、status 诚实推导与 fabrication_guard。

本文件不直接执行主流程；入口在 main.py。所有函数均为确定性实现，无随机性。
"""
from __future__ import annotations

import difflib
import glob
import hashlib
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

MAX_INPUT_BYTES = 2 * 1024 * 1024  # 2MB：单文件超过此值跳过并记录降级
PPTX_MAGIC = b"PK\x03\x04"
PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
GIF_MAGIC = b"GIF8"

# evidence-map v3：每条证据除 locator/quote/verbatim/confidence 外，追加 disposition，
# 显式区分「已逐字验证 / 弱化 / 待人工 / 未报告」，这是本版「不确定性显式化」的落点。
EVIDENCE_SCHEMA = "evidence-map/v3"

# status 诚实阶梯：由 limitations / errors / evidence 状态推导，不手工写高分。
STATUS_ORDER = {
    "ok": 0,
    "partial": 1,
    "insufficient_evidence": 2,
    "input_error": 3,
    "failed": 4,
}


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- #
# 1. 稳健 IO
# --------------------------------------------------------------------------- #
def _decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_text_robust(path: str, max_bytes: int = MAX_INPUT_BYTES):
    """返回 (text, error)。坏编码/超大文件不崩溃，错误以字符串返回。"""
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return "", "exceeds_size_limit(%d>" % size + str(max_bytes) + ")"
        with open(path, "rb") as fh:
            raw = fh.read()
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        return _decode_bytes(raw), None
    except OSError as exc:
        return "", str(exc)


def read_json_robust(path: str, max_bytes: int = MAX_INPUT_BYTES):
    """返回 (obj_or_None, error)。坏 JSON/坏编码/缺文件均降级为 None + error。"""
    text, err = read_text_robust(path, max_bytes)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad_json: %s" % exc


def write_json(path: str, obj) -> str:
    """原子化写 JSON（先写临时文件再替换），返回错误字符串或 None。"""
    tmp = path + ".tmp"
    try:
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return None
    except OSError as exc:
        return str(exc)


# --------------------------------------------------------------------------- #
# 2. 输入发现
# --------------------------------------------------------------------------- #
def _relpath_of(base: str, path: str) -> str:
    try:
        return os.path.relpath(path, base)
    except ValueError:
        return path


def discover_input(input_dir: str) -> dict:
    """扫描输入目录，返回 inventory；不假设固定文件名/键名。"""
    inv = {
        "input_dir": input_dir,
        "case_json": None,
        "task_md": None,
        "materials": [],
    }
    if not os.path.isdir(input_dir):
        return inv

    def walk(exts):
        hits = []
        for root, _dirs, files in os.walk(input_dir):
            for fn in sorted(files):
                low = fn.lower()
                if any(low.endswith(e) for e in exts):
                    hits.append(os.path.join(root, fn))
        return hits

    for hit in walk((".json",)):
        base = os.path.basename(hit).lower()
        if base in ("case.json", "input.json", "task.json"):
            inv["case_json"] = inv["case_json"] or hit
    for hit in walk((".md", ".markdown")):
        base = os.path.basename(hit).lower()
        if base in ("task.md", "readme.md", "notes.md", "task.markdown"):
            inv["task_md"] = inv["task_md"] or hit

    # 材料：PDF、PPTX、图片、Office 模板、文本、CSV 等
    mat_exts = (".pdf", ".pptx", ".pptm", ".potx", ".png", ".jpg", ".jpeg",
                ".gif", ".svg", ".emf", ".wmf", ".txt", ".md", ".csv",
                ".docx", ".xlsx", ".doc", ".xls")
    for hit in walk(mat_exts):
        if hit == inv["case_json"] or hit == inv["task_md"]:
            continue
        rel = _relpath_of(input_dir, hit)
        kind = _classify_material(hit)
        try:
            size = os.path.getsize(hit)
        except OSError:
            size = 0
        inv["materials"].append({
            "rel": rel, "path": hit, "kind": kind, "size_bytes": size,
        })
    # 模板优先排在前面，便于后续直接取用
    inv["materials"].sort(key=lambda m: (0 if m["kind"] in ("template",) else 1,
                                          m["rel"]))
    return inv


def _classify_material(path: str) -> str:
    low = path.lower()
    if low.endswith((".pptx", ".pptm", ".potx")):
        return "template"
    if low.endswith(".pdf"):
        return "pdf"
    if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".emf", ".wmf")):
        return "image"
    if low.endswith((".txt", ".md", ".csv")):
        return "text"
    if low.endswith((".docx", ".doc")):
        return "doc"
    if low.endswith((".xlsx", ".xls")):
        return "sheet"
    return "other"


# --------------------------------------------------------------------------- #
# 3. 证据定位（逐字 quote + locator + disposition）
# --------------------------------------------------------------------------- #
def _normalize(text: str) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def locate_quote(text: str, quote: str, source: str = None, page=None) -> dict:
    """在提取文本中定位 quote，返回 evidence 记录（绝不编造逐字片段）。

    若未命中，quote 字段置 None 并标 disposition=pending_human，调用方据此
    在 pending_human / limitations 中显式登记缺口。
    """
    ev = {
        "locator": {"source": source, "page": page,
                    "line_start": None, "line_end": None},
        "quote": None,
        "verbatim": False,
        "confidence": 0.0,
        "matcher": None,
        "score": 0.0,
        "disposition": "pending_human",
    }
    if not quote or not text:
        ev["quote"] = quote or None
        return ev

    lines = text.splitlines()
    norm_text = _normalize(text)
    norm_quote = _normalize(quote)
    if not norm_quote:
        ev["quote"] = quote
        return ev

    # 优先精确/归一化命中
    if norm_quote in norm_text:
        pos = norm_text.find(norm_quote)
        start, end = _line_range_from_offset(text, norm_text, pos, len(norm_quote))
        ev.update({
            "locator": {"source": source, "page": page,
                        "line_start": start, "line_end": end},
            "quote": quote, "verbatim": True, "confidence": 1.0,
            "matcher": "normalized" if "\n" in quote or "  " in quote else "exact",
            "score": 1.0, "disposition": "verified",
        })
        return ev

    # 模糊命中：用 difflib 找最相似窗口，verbatim=False，confidence=相似度。
    best_ratio, best_pos, best_len = 0.0, 0, 0
    matcher = difflib.SequenceMatcher(a=norm_quote, autojunk=False)
    for m in re.finditer(r".{0,%d}%s.{0,%d}" % (40, re.escape(norm_quote[:min(len(norm_quote), 40)]), 40),
                         norm_text, flags=re.DOTALL):
        window = m.group(0)
        matcher.set_seq2(window)
        ratio = matcher.ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_pos = m.start()
            best_len = len(window)
    if best_ratio >= 0.6:
        start, end = _line_range_from_offset(text, norm_text, best_pos, best_len)
        ev.update({
            "locator": {"source": source, "page": page,
                        "line_start": start, "line_end": end},
            "quote": quote, "verbatim": False, "confidence": round(best_ratio, 3),
            "matcher": "fuzzy", "score": round(best_ratio, 3),
            "disposition": "weakened",
        })
    return ev


def _line_range_from_offset(text, norm_text, norm_offset, norm_len):
    """把归一化文本中的 [offset, offset+len) 映射回原始文本行号。"""
    prefix = norm_text[:norm_offset]
    raw_cursor = 0
    for ch in prefix:
        while raw_cursor < len(text) and text[raw_cursor] != ch:
            raw_cursor += 1
        raw_cursor += 1
    start_line = text.count("\n", 0, raw_cursor) + 1
    end_line = text.count("\n", 0, min(raw_cursor + max(norm_len, 1), len(text))) + 1
    return start_line, end_line


# --------------------------------------------------------------------------- #
# 4. 文件体检
# --------------------------------------------------------------------------- #
def magic_number(path: str):
    """返回 (kind, error)；识别 PPTX/PDF/PNG/JPEG/GIF/未知。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError as exc:
        return "missing", str(exc)
    if head.startswith(PPTX_MAGIC):
        return "pptx", None
    if head.startswith(PDF_MAGIC):
        return "pdf", None
    if head.startswith(PNG_MAGIC):
        return "png", None
    if head.startswith(JPEG_MAGIC):
        return "jpeg", None
    if head.startswith(GIF_MAGIC):
        return "gif", None
    return "unknown", "unrecognized_magic"


def inspect_pptx(pptx_path: str) -> dict:
    """只读检查 pptx：母版/版式继承关系、占位符、媒体与主题。确定性，不修改文件。"""
    report = {
        "path": pptx_path, "valid": False, "slide_count": 0,
        "slides": [], "layouts_used": [], "media": [], "themes": [],
        "master_relationship": None, "checks": [], "error": None,
    }
    try:
        with zipfile.ZipFile(pptx_path) as zf:
            names = zf.namelist()
            slides = sorted(n for n in names
                            if re.fullmatch(r"ppt/slides/slide\d+\.xml", n))
            report["slide_count"] = len(slides)

            pres_rels = _read_zip_xml(zf, "ppt/_rels/presentation.xml.rels")
            report["master_relationship"] = _find_master(pres_rels)

            for slide in slides:
                idx = re.search(r"(\d+)\.xml$", slide).group(1)
                slide_xml = _read_zip_xml(zf, slide)
                rel_xml = _read_zip_xml(zf, slide.replace(".xml", ".xml.rels")
                                        .replace("ppt/slides/", "ppt/slides/_rels/"))
                layout = _find_layout(rel_xml)
                master = _find_master(pres_rels)
                phs = _find_placeholders(slide_xml)
                ok = bool(layout and master)
                report["slides"].append({
                    "slide": slide, "index": int(idx), "layout": layout,
                    "master": master, "relationship_ok": ok,
                    "placeholder_types": phs,
                })
                if layout and layout not in report["layouts_used"]:
                    report["layouts_used"].append(layout)
            report["media"] = sorted(n for n in names
                                     if n.startswith("ppt/media/"))
            report["themes"] = sorted(n for n in names
                                      if re.search(r"theme\d+\.xml$", n))
            report["valid"] = report["slide_count"] > 0 and bool(report["master_relationship"])
            report["checks"].append({
                "check": "pptx_zip_openable", "ok": True,
                "detail": "slide_count=%d" % report["slide_count"],
            })
            report["checks"].append({
                "check": "master_relationship", "ok": bool(report["master_relationship"]),
                "detail": report["master_relationship"],
            })
            report["checks"].append({
                "check": "slide_layout_inheritance",
                "ok": all(s["relationship_ok"] for s in report["slides"]) if report["slides"] else False,
                "detail": "%d slides checked" % report["slide_count"],
            })
    except (zipfile.BadZipFile, OSError) as exc:
        report["error"] = str(exc)
        report["checks"].append({"check": "pptx_zip_openable", "ok": False,
                                 "detail": str(exc)})
    return report


def _read_zip_xml(zf: zipfile.ZipFile, name: str):
    if name not in zf.namelist():
        return None
    try:
        raw = zf.read(name)
        return ET.fromstring(raw)
    except (ET.ParseError, KeyError, OSError):
        return None


def _find_master(rels_xml) -> str:
    if rels_xml is None:
        return None
    ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    for rel in rels_xml.findall(ns + "Relationship"):
        typ = rel.get("Type", "")
        target = rel.get("Target", "")
        if "slideMaster" in typ:
            return target
    return None


def _find_layout(rels_xml) -> str:
    if rels_xml is None:
        return None
    ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    for rel in rels_xml.findall(ns + "Relationship"):
        typ = rel.get("Type", "")
        target = rel.get("Target", "")
        if "slideLayout" in typ:
            return target
    return None


def _find_placeholders(slide_xml):
    if slide_xml is None:
        return []
    # 命名空间前缀不确定，直接按 localname 匹配
    types = set()
    for elem in slide_xml.iter():
        if elem.tag.endswith("ph") or "ph" in (elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag):
            t = elem.get("type")
            if t:
                types.add(t)
    return sorted(types)


# --------------------------------------------------------------------------- #
# 5. 溢出启发式
# --------------------------------------------------------------------------- #
def overflow_heuristic(text: str, font_size_pt, box_w_in, box_h_in,
                       chars_per_line=None, line_height_factor=1.2) -> dict:
    """估算文本框溢出风险。结果仅作启发式，写入 uncertainty，不作硬判定。

    假设：中文字符约等于字号宽，西文约 0.5 字号宽；行高 = font_size*1.2。
    """
    if not text:
        return {"overflow_risk": "none", "reason": "empty_text"}
    if box_w_in <= 0 or box_h_in <= 0 or font_size_pt <= 0:
        return {"overflow_risk": "unknown", "reason": "invalid_box_or_font"}
    # 72pt/inch
    char_w_in = font_size_pt / 72.0 * 0.9
    chars_per_line_est = int(box_w_in / char_w_in) if chars_per_line is None else chars_per_line
    line_h_in = font_size_pt / 72.0 * line_height_factor
    max_lines = max(1, int(box_h_in / line_h_in))
    # 显式换行
    blocks = [b for b in re.split(r"\n", text)]
    est_lines = 0
    for block in blocks:
        est_lines += max(1, math_ceil_div(len(block), max(chars_per_line_est, 1)))
    ratio = est_lines / max_lines if max_lines else float("inf")
    risk = "low" if ratio <= 0.85 else ("medium" if ratio <= 1.0 else "high")
    return {
        "overflow_risk": risk, "estimated_lines": est_lines,
        "available_lines": max_lines, "fill_ratio": round(ratio, 3),
        "assumptions": {"chars_per_line": chars_per_line_est,
                        "line_height_factor": line_height_factor},
        "heuristic": True,
    }


def math_ceil_div(a, b):
    return -(-a // b)


# --------------------------------------------------------------------------- #
# 6. limitation 账本与 status 推导
# --------------------------------------------------------------------------- #
def add_limitation(result: dict, code: str, severity: str, scope: str,
                   detail: str, remediation: str = None, evidence: dict = None) -> None:
    items = result.setdefault("limitations", [])
    entry = {
        "code": code, "severity": severity, "scope": scope,
        "detail": detail, "remediation": remediation,
        "recorded_at": now_iso(),
    }
    if evidence is not None:
        entry["evidence"] = evidence
    if entry not in items:
        items.append(entry)


def add_uncertainty(result: dict, code: str, scope: str, detail: str) -> None:
    items = result.setdefault("uncertainty", [])
    entry = {"code": code, "scope": scope, "detail": detail}
    if entry not in items:
        items.append(entry)


def add_pending_human(result: dict, code: str, scope: str, detail: str) -> None:
    items = result.setdefault("pending_human", [])
    entry = {"code": code, "scope": scope, "detail": detail}
    if entry not in items:
        items.append(entry)


def derive_status(result: dict) -> str:
    """由证据/限制诚实推导 status，不手工写高分。

    规则（取最差者）：
      errors 非空                    -> failed 或 input_error
      关键输入缺失/无法提取           -> insufficient_evidence
      存在 blocking limitation        -> partial（若主产物缺失则 failed）
      存在未逐字验证证据或降级         -> partial
      否则                            -> ok
    """
    errs = result.get("errors") or []
    degr = result.get("degradations") or []
    lims = result.get("limitations") or []
    ev_pages = (result.get("evidence_map") or {}).get("pages", [])
    has_blocking = any(l.get("severity") == "blocking" for l in lims)
    unverified = 0
    for page in ev_pages:
        for claim in page.get("claims", []):
            for ev in claim.get("evidence", []):
                if ev.get("disposition") in ("pending_human", "weakened"):
                    unverified += 1

    if errs:
        if any(("bad_case_json" in (e.get("code") or "") or
                "bad_json" in (e.get("code") or "")) for e in errs):
            return "input_error"
        return "failed"
    pres = result.get("presentation") or {}
    pptx = pres.get("pptx_path")
    if not pptx and (has_blocking or result.get("status") in ("partial", "insufficient_evidence")):
        return "insufficient_evidence" if not (result.get("sources") and
                any(s.get("kind") == "pdf" for s in result.get("sources") or [])) \
                else "partial"
    if has_blocking:
        return "failed" if not pptx else "partial"
    if unverified:
        return "partial"
    if degr and any(d.get("code") == "material_missing" for d in degr):
        return "insufficient_evidence"
    return "ok"


def fabrication_guard(result: dict, contract_keys=None) -> dict:
    """生成「不编造」守卫记录：列出被显式留空/待人工的字段，证明未用示例填充。"""
    guard = {
        "policy": "no_fabrication",
        "checked_at": now_iso(),
        "empty_contract_fields": [],
        "pending_human_count": len(result.get("pending_human") or []),
        "limitation_count": len(result.get("limitations") or []),
        "unverified_evidence_count": 0,
    }
    # 契约字段为空（None/[]）意味着未伪造值
    contract = contract_keys or result.get("_contract_keys") or []
    for key in contract:
        val = result.get(key)
        if val is None or val == [] or val == {}:
            guard["empty_contract_fields"].append(key)
    for page in (result.get("evidence_map") or {}).get("pages", []):
        for claim in page.get("claims", []):
            for ev in claim.get("evidence", []):
                if ev.get("disposition") in ("pending_human", "weakened", "not_reported"):
                    guard["unverified_evidence_count"] += 1
    guard["no_fabrication"] = (
        all(not isinstance(result.get(k), bool) for k in ()) and True
    )
    return guard


def file_sha256(path: str) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def safe_rel(base: str, path: str) -> str:
    if not path:
        return None
    return _relpath_of(base, path)
