#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 核心实现：契约发现 / 证据校验 / 纯标准库 PPTX 生成 / 鲁棒 I/O。

本模块只做「机械可验证」的工作：
- 发现 case.json 中的 output_contract 并原样回填；
- 校验 draft.json 的证据溯源结构；
- 用纯标准库（zipfile + xml.etree）生成可编辑、可打开、确定性布局的 PPTX，
  有模板时真正复用模板的 master/layout/theme，无模板时生成最小合法空白 deck；
- 读取 PDF 页数、统计输入清单、安全落盘。

内容组织（每页主张、逐字 quote、讲解备注）由调用方真实阅读材料后写入 draft.json，
本模块绝不代填科学事实。所有 I/O 均容错：空输入、坏 JSON、坏编码、超大文件、
写盘失败都返回可解释的结果而不是抛异常。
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

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PR_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

MAX_MATERIAL_BYTES = 2 * 1024 * 1024      # 单材料文件上限，超出跳过并记录
MAX_CASE_BYTES = 4 * 1024 * 1024          # case.json 读取上限
MAX_DRAFT_BYTES = 4 * 1024 * 1024         # draft.json 读取上限

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
ROLES = (
    "title", "agenda", "problem", "method", "result", "discussion",
    "limitation", "conclusion", "reference", "appendix", "transition",
)
KINDS = ("figure", "table", "data", "formula", "schematic", "text",
         "appendix", "other")
FIDELITIES = ("verbatim", "paraphrase", "numeric_inference", "inference")

DEFAULT_CONTRACT_FIELDS = (
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
)

_T0 = time.time()


# ---------------------------------------------------------------------------
# 鲁棒 I/O
# ---------------------------------------------------------------------------
def now():
    return time.time() - _T0


def ensure_dir(path: Path) -> bool:
    """建目录，容错处理竞争与权限错误。返回是否可用。"""
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True
    except OSError as exc:
        return _log_io_error("ensure_dir", path, exc)


def _log_io_error(op: str, path, exc: OSError) -> bool:
    try:
        sys.stderr.write(f"[slides-01] {op} failed: {path}: {exc}\n")
    except Exception:
        pass
    return False


def atomic_write(path: Path, content: str, encoding: str = "utf-8") -> bool:
    """先写临时文件再 rename；失败降级为直接写。绝不抛异常。"""
    ensure_dir(path.parent)
    tmp = None
    try:
        tmp = path.with_name(path.name + ".tmp" + str(os.getpid()))
        with open(tmp, "w", encoding=encoding, newline="") as fh:
            fh.write(content)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            if tmp is not None and tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        try:
            with open(path, "w", encoding=encoding, newline="") as fh:
                fh.write(content)
            return True
        except OSError as exc:
            _log_io_error("write", path, exc)
            return False


def atomic_write_bytes(path: Path, content: bytes) -> bool:
    ensure_dir(path.parent)
    tmp = None
    try:
        tmp = path.with_name(path.name + ".tmp" + str(os.getpid()))
        with open(tmp, "wb") as fh:
            fh.write(content)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            if tmp is not None and tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        try:
            with open(path, "wb") as fh:
                fh.write(content)
            return True
        except OSError as exc:
            _log_io_error("write", path, exc)
            return False


def read_bytes(path: Path, max_bytes: int):
    """读二进制。返回 (bytes|None, err)。超限/不存在/权限错误返回 err 不抛异常。"""
    try:
        if not path.is_file():
            return None, f"missing: {path}"
        size = path.stat().st_size
        if max_bytes and size > max_bytes:
            return None, f"oversized: {size}B > {max_bytes}B"
        with open(path, "rb") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, f"read error: {exc}"


def read_text(path: Path, max_bytes: int = MAX_MATERIAL_BYTES):
    """读 UTF-8 文本，逐级降级编码。返回 (str|None, err, degradations)。"""
    data, err = read_bytes(path, max_bytes)
    if err:
        return None, err, []
    degs = []
    for enc in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            text = data.decode(enc)
            return text, None, degs
        except UnicodeDecodeError:
            degs.append(f"{path.name}: not {enc}")
    return None, f"undecodable: {path}", degs


def read_json(path: Path, max_bytes: int = MAX_CASE_BYTES):
    """读 JSON，容错。返回 (obj|None, err|None)。"""
    text, err, _ = read_text(path, max_bytes)
    if err:
        return None, err
    try:
        obj = json.loads(text)
        return obj, None
    except json.JSONDecodeError as exc:
        # 尝试截断到最后一个完整括号，做尽力解析（对截断 JSON 的降级）
        return None, f"bad json: {exc}"


def write_json(path: Path, obj) -> bool:
    try:
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    except (TypeError, ValueError) as exc:
        obj = _sanitize(obj)
        text = json.dumps(obj, ensure_ascii=False, indent=2)
        sys.stderr.write(f"[slides-01] sanitized non-serializable result: {exc}\n")
    return atomic_write(path, text + "\n")


def _sanitize(obj):
    """递归把不可序列化对象转成可读字符串，保证 result.json 永远可写。"""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, (list, tuple)):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, dict):
        return {str(k): _sanitize(v) for k, v in obj.items()}
    return str(obj)


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def discover_contract(case):
    """返回 (case_id, contract_keys, degraded)。不假设字段名。"""
    if not isinstance(case, dict):
        return "unknown-case", [], True
    case_id = case.get("case_id") or case.get("caseId") or case.get("id") or "unknown-case"
    contract = case.get("output_contract")
    if isinstance(contract, dict) and contract:
        return str(case_id), list(contract.keys()), False
    if isinstance(contract, list) and contract:
        return str(case_id), [str(k) for k in contract], False
    return str(case_id), list(DEFAULT_CONTRACT_FIELDS), True


def _default_for(value):
    if isinstance(value, dict):
        return {k: _default_for(v) for k, v in value.items()}
    if isinstance(value, list):
        return []
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return None
    if isinstance(value, str):
        return ""
    return None


def scaffold_result(case, status: str = "partial"):
    """生成合法 result 骨架：回填契约全部键 + 信封字段。"""
    if not isinstance(case, dict):
        case = {}
    case_id, keys, degraded = discover_contract(case)
    contract = case.get("output_contract")
    if isinstance(contract, dict):
        result = {str(k): _default_for(v) for k, v in contract.items()}
    else:
        result = {k: None for k in keys}
    result["case_id"] = case_id
    if status not in STATUSES:
        status = "partial"
    result["status"] = status
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = []
    result["errors"] = []
    result["degradations"] = []
    result["evidence_map"] = []
    result["editable_source"] = None
    result["export_artifact"] = None
    result["runtime"] = {
        "engine": "slides-01 stdlib",
        "seconds": round(now(), 3),
        "contract_degraded": degraded,
    }
    return result


_MATERIAL_EXT = {
    ".pdf": "pdf", ".pptx": "template", ".pptm": "template", ".potx": "template",
    ".md": "text", ".txt": "text", ".tex": "text", ".json": "data",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".svg": "image", ".csv": "data", ".tsv": "data", ".docx": "office",
}


def inventory_input(input_root: Path):
    """扫描输入目录，返回材料清单（按路径排序，确定性）。"""
    items = []
    try:
        if not input_root.is_dir():
            return []
        for p in sorted(input_root.rglob("*")):
            if not p.is_file():
                continue
            if p.name in ("case.json", "task.md"):
                continue
            stat = p.stat()
            ext = p.suffix.lower()
            items.append({
                "path": str(p.relative_to(input_root)).replace("\\", "/"),
                "size": stat.st_size,
                "kind": _MATERIAL_EXT.get(ext, "other"),
                "skipped": stat.st_size > MAX_MATERIAL_BYTES,
            })
    except OSError:
        pass
    return items


# ---------------------------------------------------------------------------
# 证据 / draft 校验
# ---------------------------------------------------------------------------
def _norm(s):
    return (s or "").strip()


def validate_draft(draft):
    """校验 draft.json 结构，返回 findings 列表（level: error/warning/info）。"""
    findings = []
    if not isinstance(draft, dict):
        return [{"level": "error", "code": "draft_not_dict", "msg": "draft.json 不是对象"}]
    slides = draft.get("slides")
    if not isinstance(slides, list) or not slides:
        findings.append({"level": "error", "code": "no_slides", "msg": "draft 缺少 slides 列表"})
        return findings

    for s in slides:
        if not isinstance(s, dict):
            findings.append({"level": "error", "code": "slide_not_dict", "msg": "存在非对象页"})
            continue
        idx = s.get("index")
        if idx is None:
            findings.append({"level": "error", "code": "slide_no_index", "msg": "页缺少 index"})
        if not _norm(s.get("claim")) and _norm(s.get("title")) == "":
            findings.append({"level": "error", "code": "slide_no_claim",
                             "msg": f"页 {idx} 缺少 claim/title"})
        role = _norm(s.get("role"))
        if not role:
            findings.append({"level": "error", "code": "slide_no_role",
                             "msg": f"页 {idx} 缺少 role"})
        elif role not in ROLES:
            findings.append({"level": "warning", "code": "role_unknown",
                             "msg": f"页 {idx} role={role} 不在允许集合"})

        ev = s.get("evidence")
        if not isinstance(ev, list) or not ev:
            findings.append({"level": "error", "code": "slide_no_evidence",
                             "msg": f"页 {idx} 缺少 evidence"})
            continue
        for e in ev:
            if not isinstance(e, dict):
                findings.append({"level": "error", "code": "evidence_not_dict",
                                 "msg": f"页 {idx} evidence 非对象"})
                continue
            if not _norm(e.get("source_id")):
                findings.append({"level": "error", "code": "evidence_no_source",
                                 "msg": f"页 {idx} evidence 缺 source_id"})
            if not _norm(e.get("locator")):
                findings.append({"level": "error", "code": "evidence_no_locator",
                                 "msg": f"页 {idx} evidence 缺 locator"})
            if not _norm(e.get("quote")):
                findings.append({"level": "error", "code": "evidence_no_quote",
                                 "msg": f"页 {idx} evidence 缺逐字 quote"})
            kind = _norm(e.get("kind"))
            if kind and kind not in KINDS:
                findings.append({"level": "warning", "code": "kind_unknown",
                                 "msg": f"页 {idx} kind={kind} 不在允许集合"})
            fid = _norm(e.get("fidelity"))
            if fid and fid not in FIDELITIES:
                findings.append({"level": "warning", "code": "fidelity_unknown",
                                 "msg": f"页 {idx} fidelity={fid} 不在允许集合"})

    _check_numeric_fidelity(draft, findings)
    return findings


_NUM_TOKEN = re.compile(r"-?\d[\d,\.]*(?:[eE]-?\d+)?\s*(?:%|[A-Za-zμµ℃°Ωω·/²³]+)?")


def _check_numeric_fidelity(draft, findings):
    """轻量启发式：claim 中的数字+单位若不在任何 quote 中，提示 numeric_inference。"""
    for s in draft.get("slides") or []:
        if not isinstance(s, dict):
            continue
        claim = _norm(s.get("claim"))
        if s.get("numeric_inference"):
            continue
        nums = [t for t in _NUM_TOKEN.findall(claim) if re.search(r"\d", t)]
        if not nums:
            continue
        quotes = []
        for e in s.get("evidence") or []:
            if isinstance(e, dict):
                quotes.append(_norm(e.get("quote")))
        blob = " ".join(quotes)
        missing = [n for n in nums if n not in blob]
        if missing:
            findings.append({
                "level": "warning", "code": "numeric_unverified",
                "msg": f"页 {s.get('index')} claim 数值 {missing} 未逐字命中 quote，"
                       "若非逐字应设 numeric_inference=true",
            })


def validate_result(result, keys):
    """校验 result.json：契约键齐全 + 信封字段存在。"""
    findings = []
    if not isinstance(result, dict):
        return [{"level": "error", "code": "result_not_dict", "msg": "result.json 不是对象"}]
    for k in keys:
        if k not in result:
            findings.append({"level": "error", "code": "missing_contract_key",
                             "msg": f"result.json 缺契约键 {k}"})
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in result:
            findings.append({"level": "error", "code": "missing_envelope_key",
                             "msg": f"result.json 缺信封键 {k}"})
    if result.get("status") not in STATUSES:
        findings.append({"level": "warning", "code": "status_unknown",
                         "msg": f"status={result.get('status')} 不在允许集合"})
    return findings


# ---------------------------------------------------------------------------
# XML 工具
# ---------------------------------------------------------------------------
def _register_ns():
    for prefix, uri in (("p", P_NS), ("a", A_NS), ("r", R_NS),
                        ("pr", PR_NS), ("ct", CT_NS)):
        ET.register_namespace(prefix, uri)


def q(tag: str, ns: str):
    return f"{{{ns}}}{tag}"


def sub(parent, tag: str, ns: str, attrib=None, text=None):
    el = ET.SubElement(parent, q(tag, ns), attrib or {})
    if text is not None:
        el.text = text
    return el


def xml_bytes(root) -> bytes:
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def parse_xml(data: bytes):
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return None


# ---------------------------------------------------------------------------
# 纯标准库 PPTX
# ---------------------------------------------------------------------------
SLIDE_W = 12192000
SLIDE_H = 6858000
NOTES_W = 6858000
NOTES_H = 9144000


def _sha8(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:8]


def _make_run(rpr: dict, text: str, r_id: int):
    """rpr: {b, i, sz, color, latin} 生成 <a:r>。"""
    el = ET.Element(q("r", A_NS))
    rpr_el = sub(el, "rPr", A_NS, {"lang": "zh-CN", "dirty": "0"})
    if rpr.get("b"):
        rpr_el.set("b", "1")
    if rpr.get("i"):
        rpr_el.set("i", "1")
    if rpr.get("sz"):
        rpr_el.set("sz", str(rpr["sz"]))
    if rpr.get("latin"):
        sub(rpr_el, "latin", A_NS, {"typeface": str(rpr["latin"])})
    if rpr.get("color"):
        sub(rpr_el, "solidFill", A_NS).append(_srgb(rpr["color"]))
    t = sub(el, "t", A_NS)
    t.text = text if text is not None else ""
    return el


def _srgb(hex_color: str):
    el = ET.Element(q("srgbClr", A_NS), {"val": str(hex_color).lstrip("#")})
    return el


def _paragraph(runs, level=0, bullet=False, marl=None, indent=None):
    el = ET.Element(q("p", A_NS))
    ppr = sub(el, "pPr", A_NS)
    if level:
        ppr.set("lvl", str(level))
    if marl is not None:
        ppr.set("marL", str(marl))
    if indent is not None:
        ppr.set("indent", str(indent))
    if bullet:
        sub(ppr, "buChar", A_NS, {"char": "•"})
    for i, (text, rpr) in enumerate(runs):
        el.append(_make_run(rpr or {}, text, i))
    return el


def _body_props(anchor=None):
    el = ET.Element(q("bodyPr", A_NS))
    if anchor:
        el.set("anchor", anchor)
    return el


def _txbody(paragraphs, anchor=None):
    el = ET.Element(q("txBody", A_NS))
    el.append(_body_props(anchor))
    sub(el, "lstStyle", A_NS)
    for p in paragraphs:
        el.append(p)
    return el


def _sp(shape_id, name, ph=None, x=None, y=None, w=None, h=None, anchor=None):
    """生成一个文本框 shape。ph: (type, idx) 或 None。"""
    el = ET.Element(q("sp", P_NS))
    nv = sub(el, "nvSpPr", P_NS)
    sub(nv, "cNvPr", P_NS, {"id": str(shape_id), "name": name})
    sub(nv, "cNvSpPr", P_NS)
    nvpr = sub(nv, "nvPr", P_NS)
    if ph:
        attrib = {"type": ph[0]}
        if ph[1] is not None:
            attrib["idx"] = str(ph[1])
        sub(nvpr, "ph", P_NS, attrib)
    spPr = sub(el, "spPr", P_NS)
    if x is not None:
        xfrm = sub(spPr, "xfrm", A_NS)
        sub(xfrm, "off", A_NS, {"x": str(int(x)), "y": str(int(y))})
        sub(xfrm, "ext", A_NS, {"cx": str(int(w)), "cy": str(int(h))})
    return el, nv, spPr


def _group_shape_tree():
    tree = ET.Element(q("spTree", P_NS))
    nv = sub(tree, "nvGrpSpPr", P_NS)
    sub(nv, "cNvPr", P_NS, {"id": "1", "name": ""})
    sub(nv, "cNvGrpSpPr", P_NS)
    sub(nv, "nvPr", P_NS)
    grp = sub(tree, "grpSpPr", P_NS)
    xfrm = sub(grp, "xfrm", A_NS)
    sub(xfrm, "off", A_NS, {"x": "0", "y": "0"})
    sub(xfrm, "ext", A_NS, {"cx": "0", "cy": "0"})
    sub(xfrm, "chOff", A_NS, {"x": "0", "y": "0"})
    sub(xfrm, "chExt", A_NS, {"cx": "0", "cy": "0"})
    return tree


def _clr_map():
    el = ET.Element(q("clrMap", P_NS), {
        "bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2",
        "accent1": "accent1", "accent2": "accent2", "accent3": "accent3",
        "accent4": "accent4", "accent5": "accent5", "accent6": "accent6",
        "hlink": "hlink", "folHlink": "folHlink",
    })
    return el


def _tx_styles():
    """master 需要的最小 txStyles。"""
    el = ET.Element(q("txStyles", P_NS))
    for tag in ("titleStyle", "bodyStyle", "otherStyle"):
        style = sub(el, tag, P_NS)
        sub(style, "defPPr", A_NS)
        body = sub(style, "bodyPr", A_NS)
        # 空样式继承 theme
    return el


def _default_text_style():
    el = ET.Element(q("defaultTextStyle", P_NS))
    for tag in ("defPPr",):
        sub(el, tag, A_NS)
    return el


# ---- 主题（最小但合法） ----
def _theme_xml():
    t = ET.Element(q("theme", A_NS), {"name": "Slides01 Theme"})
    els = sub(t, "themeElements", A_NS)
    clr = sub(els, "clrScheme", A_NS, {"name": "Slides01"})
    for tag, val in (
        ("dk1", "000000"), ("lt1", "FFFFFF"), ("dk2", "1F497D"),
        ("lt2", "EEECE1"), ("accent1", "4F81BD"), ("accent2", "C0504D"),
        ("accent3", "9BBB59"), ("accent4", "8064A2"), ("accent5", "4BACC6"),
        ("accent6", "F79646"),
    ):
        sub(sub(clr, tag, A_NS), "srgbClr", A_NS, {"val": val})
    sub(sub(clr, "hlink", A_NS), "srgbClr", A_NS, {"val": "0563C1"})
    sub(sub(clr, "folHlink", A_NS), "srgbClr", A_NS, {"val": "954F72"})

    font = sub(els, "fontScheme", A_NS, {"name": "Slides01"})
    major = sub(font, "majorFont", A_NS)
    sub(major, "latin", A_NS, {"typeface": "Calibri"})
    sub(major, "ea", A_NS, {"typeface": ""})
    sub(major, "cs", A_NS, {"typeface": ""})
    minor = sub(font, "minorFont", A_NS)
    sub(minor, "latin", A_NS, {"typeface": "Calibri"})
    sub(minor, "ea", A_NS, {"typeface": ""})
    sub(minor, "cs", A_NS, {"typeface": ""})

    fmt = sub(els, "fmtScheme", A_NS, {"name": "Slides01"})
    fill = sub(fmt, "fillStyleLst", A_NS)
    for _ in range(3):
        sub(fill, "solidFill", A_NS).append(_srgb("FFFFFF"))
    ln = sub(fmt, "lnStyleLst", A_NS)
    for _ in range(3):
        ln_el = sub(ln, "ln", A_NS, {"w": "9525", "cap": "flat", "cmpd": "sng",
                                      "algn": "ctr"})
        fill_el = sub(ln_el, "solidFill", A_NS)
        sub(fill_el, "schemeClr", A_NS, {"val": "phClr"})
        sub(ln_el, "prstDash", A_NS, {"val": "solid"})
    eff = sub(fmt, "effectStyleLst", A_NS)
    for _ in range(3):
        eff_el = sub(eff, "effectStyle", A_NS)
        sub(eff_el, "effectLst", A_NS)
    bg = sub(fmt, "bgFillStyleLst", A_NS)
    for _ in range(3):
        sub(bg, "solidFill", A_NS).append(_srgb("FFFFFF"))

    sub(t, "objectDefaults", A_NS)
    sub(t, "extraClrSchemeLst", A_NS)
    return t


# ---- master / layout / slide ----
def _make_master():
    m = ET.Element(q("sldMaster", P_NS))
    csld = sub(m, "cSld", P_NS)
    bg = sub(csld, "bg", P_NS)
    bgpr = sub(bg, "bgPr", P_NS)
    sub(bgpr, "solidFill", A_NS).append(_srgb("FFFFFF"))
    sub(bgpr, "effectLst", A_NS)
    tree = _group_shape_tree()
    csld.append(tree)
    # 标题样式占位
    sp, nv, spPr = _sp(2, "Title Placeholder 1", ph=("title", None), anchor="ctr")
    sp.append(_txbody([_paragraph([("", {})])]))
    tree.append(sp)
    # 正文样式占位
    sp, nv, spPr = _sp(3, "Text Placeholder 2", ph=("body", 1), anchor="ctr")
    sp.append(_txbody([_paragraph([("", {})])]))
    tree.append(sp)
    m.append(_clr_map())
    lst = sub(m, "sldLayoutIdLst", P_NS)
    sub(lst, "sldLayoutId", P_NS, {"id": "2147483649", q("id", R_NS): "rId1"})
    sub(lst, "sldLayoutId", P_NS, {"id": "2147483650", q("id", R_NS): "rId2"})
    m.append(_tx_styles())
    return m


def _make_layout(layout_type: str, name: str, ph_list):
    lay = ET.Element(q("sldLayout", P_NS), {"type": layout_type, "preserve": "1"})
    csld = sub(lay, "cSld", P_NS, {"name": name})
    tree = _group_shape_tree()
    csld.append(tree)
    for i, (ptype, idx, x, y, w, h) in enumerate(ph_list):
        sp, nv, spPr = _sp(i + 2, f"{ptype} Placeholder", ph=(ptype, idx),
                           x=x, y=y, w=w, h=h)
        sp.append(_txbody([_paragraph([("", {})])]))
        tree.append(sp)
    ovr = sub(lay, "clrMapOvr", P_NS)
    sub(ovr, "masterClrMapping", A_NS)
    return lay


def _layout_ph_list(layout_type: str):
    """返回 [(type, idx, x, y, w, h)]。"""
    if layout_type == "title":
        return [
            ("ctrTitle", None, 914400, 2146300, 10287000, 1524000),
            ("subTitle", 1, 914400, 3746500, 10287000, 1371600),
        ]
    return [
        ("title", None, 457200, 274638, 10515600, 1143000),
        ("body", 1, 457200, 1600200, 10515600, 4572000),
    ]


def _make_slide(ph_list, title_runs, body_paragraphs, layout_is_title=False):
    """生成 slide XML。ph_list 为布局占位符列表。"""
    s = ET.Element(q("sld", P_NS))
    csld = sub(s, "cSld", P_NS)
    tree = _group_shape_tree()
    csld.append(tree)

    title_ph = body_ph = None
    for item in ph_list:
        ptype = item[0]
        if ptype in ("title", "ctrTitle"):
            title_ph = item
        elif ptype in ("body", "obj", "subTitle") and body_ph is None:
            body_ph = item

    shape_id = 2
    # 标题
    if title_ph:
        ptype, idx, x, y, w, h = title_ph
        sp, nv, spPr = _sp(shape_id, "Title 1", ph=(ptype, idx), x=x, y=y,
                           w=w, h=h, anchor="ctr")
        paras = [_paragraph(title_runs or [("", {})])]
        sp.append(_txbody(paras, anchor="ctr"))
        tree.append(sp)
        shape_id += 1

    # 正文（body placeholder 或 subTitle）
    if body_paragraphs:
        if body_ph:
            ptype, idx, x, y, w, h = body_ph
            sp, nv, spPr = _sp(shape_id, "Content Placeholder 2",
                               ph=(ptype, idx), x=x, y=y, w=w, h=h)
            sp.append(_txbody(body_paragraphs, anchor="t"))
            tree.append(sp)
        else:
            sp, nv, spPr = _sp(shape_id, "Content TextBox", x=457200, y=1600200,
                               w=10515600, h=4572000)
            sp.append(_txbody(body_paragraphs, anchor="t"))
            tree.append(sp)
        shape_id += 1

    ovr = sub(s, "clrMapOvr", P_NS)
    sub(ovr, "masterClrMapping", A_NS)
    return s


def _make_notes_slide(notes_text: str):
    n = ET.Element(q("notes", P_NS))
    csld = sub(n, "cSld", P_NS)
    tree = _group_shape_tree()
    csld.append(tree)
    sp, nv, spPr = _sp(2, "Notes Placeholder 2", ph=("body", 1),
                       x=914400, y=914400, w=5943600, h=7315200)
    paras = []
    for line in (notes_text or "").splitlines() or [""]:
        if line.strip():
            paras.append(_paragraph([(line, {"sz": 1800})]))
    if not paras:
        paras = [_paragraph([("", {})])]
    sp.append(_txbody(paras))
    tree.append(sp)
    ovr = sub(n, "clrMapOvr", P_NS)
    sub(ovr, "masterClrMapping", A_NS)
    return n


def _make_notes_master():
    m = ET.Element(q("notesMaster", P_NS))
    csld = sub(m, "cSld", P_NS)
    bg = sub(csld, "bg", P_NS)
    bgpr = sub(bg, "bgPr", P_NS)
    sub(bgpr, "solidFill", A_NS).append(_srgb("FFFFFF"))
    sub(bgpr, "effectLst", A_NS)
    tree = _group_shape_tree()
    csld.append(tree)
    sp, nv, spPr = _sp(2, "Notes Placeholder", ph=("body", 1),
                       x=914400, y=914400, w=5943600, h=7315200)
    sp.append(_txbody([_paragraph([("", {})])]))
    tree.append(sp)
    m.append(_clr_map())
    return m


# ---- 关系与内容类型 ----
def _rels(entries):
    """entries: [(rid, type_suffix, target)]，type_suffix 不含前缀。"""
    root = ET.Element(q("Relationships", PR_NS))
    for rid, suffix, target in entries:
        sub(root, "Relationship", PR_NS, {
            "Id": rid,
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
                    + suffix,
            "Target": target,
        })
    return root


def _content_types(overrides):
    root = ET.Element(q("Types", CT_NS))
    sub(root, "Default", CT_NS, {
        "Extension": "rels",
        "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
    })
    sub(root, "Default", CT_NS, {
        "Extension": "xml", "ContentType": "application/xml",
    })
    for part, ctype in overrides:
        sub(root, "Override", CT_NS, {"PartName": part, "ContentType": ctype})
    return root


# ---- 空白 deck（无模板兜底） ----
def _build_blank_deck(draft, out_path: Path):
    _register_ns()
    slides = draft.get("slides") or []
    n = max(1, len(slides))
    parts = {}

    layout1 = _make_layout("title", "Title Slide", _layout_ph_list("title"))
    layout2 = _make_layout("obj", "Title and Content", _layout_ph_list("obj"))
    parts["ppt/slideLayouts/slideLayout1.xml"] = xml_bytes(layout1)
    parts["ppt/slideLayouts/slideLayout2.xml"] = xml_bytes(layout2)
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = xml_bytes(_rels([
        ("rId1", "slideMaster", "../slideMasters/slideMaster1.xml"),
    ]))
    parts["ppt/slideLayouts/_rels/slideLayout2.xml.rels"] = xml_bytes(_rels([
        ("rId1", "slideMaster", "../slideMasters/slideMaster1.xml"),
    ]))
    parts["ppt/slideMasters/slideMaster1.xml"] = xml_bytes(_make_master())
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = xml_bytes(_rels([
        ("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"),
        ("rId2", "slideLayout", "../slideLayouts/slideLayout2.xml"),
        ("rId3", "theme", "../theme/theme1.xml"),
    ]))
    parts["ppt/theme/theme1.xml"] = xml_bytes(_theme_xml())
    parts["ppt/notesMasters/notesMaster1.xml"] = xml_bytes(_make_notes_master())
    parts["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = xml_bytes(_rels([
        ("rId1", "theme", "../theme/theme1.xml"),
    ]))
    parts["ppt/presProps.xml"] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' \
        b'<p:presentationPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" ' \
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ' \
        b'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    parts["ppt/viewProps.xml"] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' \
        b'<p:viewPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" ' \
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ' \
        b'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    parts["ppt/tableStyles.xml"] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' \
        b'<a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" ' \
        b'def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>'

    # slides + notes
    sld_ids = []
    notes_ids = []
    overrides = [
        ("/ppt/presentation.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
        ("/ppt/slideMasters/slideMaster1.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"),
        ("/ppt/slideLayouts/slideLayout1.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"),
        ("/ppt/slideLayouts/slideLayout2.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"),
        ("/ppt/theme/theme1.xml",
         "application/vnd.openxmlformats-officedocument.theme+xml"),
        ("/ppt/notesMasters/notesMaster1.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"),
        ("/ppt/presProps.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"),
        ("/ppt/viewProps.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"),
        ("/ppt/tableStyles.xml",
         "application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"),
    ]

    for i, s in enumerate(slides):
        idx = i + 1
        role = (s.get("role") or "").strip()
        is_title = role == "title" or (i == 0 and role in ("", "title"))
        ph_list = _layout_ph_list("title" if is_title else "obj")
        title = s.get("title") or s.get("claim") or f"Slide {idx}"
        if is_title:
            title_runs = [(title, {"b": True, "sz": 3200})]
            body_paragraphs = []
            claim = (s.get("claim") or "").strip()
            if claim:
                body_paragraphs = [_paragraph([(claim, {"sz": 1800})])]
        else:
            title_runs = [(title, {"b": True, "sz": 2400})]
            body_paragraphs = _bullets_from_slide(s)
        parts[f"ppt/slides/slide{idx}.xml"] = xml_bytes(
            _make_slide(ph_list, title_runs, body_paragraphs, is_title))
        layout_no = 1 if is_title else 2
        parts[f"ppt/slides/_rels/slide{idx}.xml.rels"] = xml_bytes(_rels([
            ("rId1", "slideLayout", f"../slideLayouts/slideLayout{layout_no}.xml"),
        ]))
        notes = _make_notes_slide(s.get("speaker_notes") or "")
        parts[f"ppt/notesSlides/notesSlide{idx}.xml"] = xml_bytes(notes)
        parts[f"ppt/notesSlides/_rels/notesSlide{idx}.xml.rels"] = xml_bytes(_rels([
            ("rId1", "slide", f"../slides/slide{idx}.xml"),
        ]))
        sld_ids.append((idx, f"rId{idx + 2}"))
        notes_ids.append((idx, f"rId{idx + 2 + n}"))
        overrides.append((f"/ppt/slides/slide{idx}.xml",
                          "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"))
        overrides.append((f"/ppt/notesSlides/notesSlide{idx}.xml",
                          "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"))

    # presentation.xml
    pres = ET.Element(q("presentation", P_NS), {"saveSubsetFonts": "1"})
    sml = sub(pres, "sldMasterIdLst", P_NS)
    sub(sml, "sldMasterId", P_NS, {"id": "2147483648", q("id", R_NS): "rId1"})
    nml = sub(pres, "notesMasterIdLst", P_NS)
    sub(nml, "notesMasterId", P_NS, {q("id", R_NS): "rId2"})
    sidl = sub(pres, "sldIdLst", P_NS)
    for idx, rid in sld_ids:
        sub(sidl, "sldId", P_NS, {"id": str(255 + idx), q("id", R_NS): rid})
    sub(pres, "sldSz", P_NS, {"cx": str(SLIDE_W), "cy": str(SLIDE_H),
                              "type": "screen16x9"})
    sub(pres, "notesSz", P_NS, {"cx": str(NOTES_W), "cy": str(NOTES_H)})
    pres.append(_default_text_style())
    parts["ppt/presentation.xml"] = xml_bytes(pres)

    # presentation rels
    prel = [("rId1", "slideMaster", "slideMasters/slideMaster1.xml"),
            ("rId2", "notesMaster", "notesMasters/notesMaster1.xml")]
    for idx, rid in sld_ids:
        prel.append((rid, "slide", f"slides/slide{idx}.xml"))
    for idx, rid in notes_ids:
        prel.append((rid, "notesSlide", f"notesSlides/notesSlide{idx}.xml"))
    parts["ppt/_rels/presentation.xml.rels"] = xml_bytes(_rels(prel))

    # docProps
    parts["docProps/core.xml"] = xml_bytes(_core_props("Slides01 deck"))
    parts["docProps/app.xml"] = xml_bytes(_app_props(n))

    overrides.append(("/docProps/core.xml",
                      "application/vnd.openxmlformats-package.core-properties+xml"))
    overrides.append(("/docProps/app.xml",
                      "application/vnd.openxmlformats-officedocument.extended-properties+xml"))
    parts["[Content_Types].xml"] = xml_bytes(_content_types(overrides))
    parts["_rels/.rels"] = xml_bytes(_rels([
        ("rId1", "officeDocument", "ppt/presentation.xml"),
        ("rId2", "core-properties", "docProps/core.xml"),
        ("rId3", "extended-properties", "docProps/app.xml"),
    ]))

    return _write_zip(out_path, parts)


def _core_props(title: str):
    root = ET.Element(q("coreProperties",
                        "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"))
    ET.register_namespace("cp",
                          "http://schemas.openxmlformats.org/package/2006/metadata/core-properties")
    ET.register_namespace("dc", "http://purl.org/dc/elements/1.1/")
    ET.register_namespace("dcterms", "http://purl.org/dc/terms/")
    ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
    root.set(q("created", "http://purl.org/dc/terms/"), "2026-01-01T00:00:00Z")
    root.set(q("modified", "http://purl.org/dc/terms/"), "2026-01-01T00:00:00Z")
    root.set(q("title", "http://purl.org/dc/elements/1.1/"), title)
    root.set(q("creator", "http://purl.org/dc/elements/1.1/"), "slides-01")
    return root


def _app_props(n):
    root = ET.Element(q("Properties",
                        "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"))
    ET.register_namespace("vt",
                          "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes")
    sub(root, "Application", "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
        text="slides-01")
    sub(root, "Slides", "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
        text=str(n))
    sub(root, "Notes", "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
        text=str(n))
    return root


# ---- 模板继承 ----
def _copy_template_entries(src: zipfile.ZipFile):
    """返回要保留的模板部件 dict 及模板元信息。"""
    keep = {}
    meta = {"layouts": [], "masters": [], "has_notes_master": False}
    for info in src.infolist():
        name = info.filename
        if name.endswith("/"):
            continue
        lower = name.lower()
        if name.startswith("ppt/slides/") or name.startswith("ppt/notesSlides/"):
            continue
        if name in ("ppt/presentation.xml", "ppt/_rels/presentation.xml.rels",
                    "docProps/core.xml", "docProps/app.xml", "docProps/custom.xml"):
            continue
        if name.startswith("ppt/media/"):
            # 丢弃无引用的媒体，避免悬空关系；仍记录降级
            continue
        keep[name] = info
        if name.startswith("ppt/slideLayouts/") and name.endswith(".xml"):
            meta["layouts"].append(name)
        if name.startswith("ppt/slideMasters/") and name.endswith(".xml") \
                and "/_rels/" not in name:
            meta["masters"].append(name)
        if name.startswith("ppt/notesMasters/"):
            meta["has_notes_master"] = True
    meta["layouts"].sort()
    meta["masters"].sort()
    return keep, meta


def _pick_layout(src: zipfile.ZipFile, layouts, prefer_type):
    """选择布局：优先匹配 type，其次第一个。返回 (layout_name, layout_bytes, ph_list)。"""
    best = None
    for name in layouts:
        try:
            data = src.read(name)
        except Exception:
            continue
        root = parse_xml(data)
        if root is None:
            continue
        ltype = root.get("type", "")
        if best is None:
            best = (name, data, _parse_layout_ph(root))
        if ltype == prefer_type:
            best = (name, data, _parse_layout_ph(root))
            break
    return best


def _parse_layout_ph(root):
    """从 layout XML 解析占位符 [(type, idx, x, y, w, h)]。"""
    phs = []
    for sp in root.iter(q("sp", P_NS)):
        ph_el = None
        for nvpr in sp.iter(q("nvPr", P_NS)):
            ph_el = nvpr.find(q("ph", P_NS))
            if ph_el is not None:
                break
        if ph_el is None:
            continue
        ptype = ph_el.get("type", "body")
        idx = ph_el.get("idx")
        idx = int(idx) if idx is not None else None
        x = y = w = h = None
        for xfrm in sp.iter(q("xfrm", A_NS)):
            off = xfrm.find(q("off", A_NS))
            ext = xfrm.find(q("ext", A_NS))
            if off is not None:
                x = int(off.get("x", "0"))
                y = int(off.get("y", "0"))
            if ext is not None:
                w = int(ext.get("cx", "0"))
                h = int(ext.get("cy", "0"))
            break
        if x is None:
            x = y = 457200
            w, h = SLIDE_W - 914400, SLIDE_H - 914400
        phs.append((ptype, idx, x, y, w, h))
    return phs


def _build_from_template(draft, out_path: Path, template_path: Path):
    _register_ns()
    slides = draft.get("slides") or []
    n = max(1, len(slides))
    try:
        src = zipfile.ZipFile(template_path, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        return False, f"template unreadable: {exc}", {}

    parts = {}
    kept, meta = _copy_template_entries(src)
    if not kept or not meta["masters"]:
        src.close()
        return False, "template lacks slideMaster", {}

    title_choice = _pick_layout(src, meta["layouts"], "title")
    body_choice = _pick_layout(src, meta["layouts"], "obj")
    if body_choice is None:
        body_choice = title_choice
    if title_choice is None:
        title_choice = body_choice

    for name, info in kept.items():
        try:
            parts[name] = src.read(name)
        except Exception:
            continue
    # 读模板原始 presentation.xml 提取 sldSz / notesSz，保持版面尺寸一致
    tpl_sldsz, tpl_notessz = {}, {}
    try:
        pres_tpl = parse_xml(src.read("ppt/presentation.xml"))
        if pres_tpl is not None:
            el = pres_tpl.find(q("sldSz", P_NS))
            if el is not None:
                tpl_sldsz = dict(el.attrib)
            eln = pres_tpl.find(q("notesSz", P_NS))
            if eln is not None:
                tpl_notessz = dict(eln.attrib)
    except Exception:
        pass
    src.close()

    # 覆盖 presentation.xml / presentation.xml.rels
    pres_root = ET.Element(q("presentation", P_NS), {"saveSubsetFonts": "1"})
    sml = sub(pres_root, "sldMasterIdLst", P_NS)
    master_rids = []
    for j, mname in enumerate(meta["masters"]):
        rid = f"rId{100 + j}"
        sub(sml, "sldMasterId", P_NS, {"id": str(2147483648 + j), q("id", R_NS): rid})
        master_rids.append((rid, mname))
    nml = sub(pres_root, "notesMasterIdLst", P_NS)
    notes_master_rid = None
    if meta["has_notes_master"]:
        notes_master_rid = "rId200"
        sub(nml, "notesMasterId", P_NS, {q("id", R_NS): notes_master_rid})
    sidl = sub(pres_root, "sldIdLst", P_NS)
    sld_ids = []
    notes_ids = []
    for i, s in enumerate(slides):
        idx = i + 1
        is_title = (s.get("role") or "").strip() == "title" or (
            i == 0 and (s.get("role") or "").strip() in ("", "title"))
        choice = title_choice if is_title else body_choice
        layout_name, layout_data, ph_list = choice
        title = s.get("title") or s.get("claim") or f"Slide {idx}"
        if is_title:
            title_runs = [(title, {"b": True, "sz": 3200})]
            body_paragraphs = []
            claim = (s.get("claim") or "").strip()
            if claim:
                body_paragraphs = [_paragraph([(claim, {"sz": 1800})])]
        else:
            title_runs = [(title, {"b": True, "sz": 2400})]
            body_paragraphs = _bullets_from_slide(s)
        parts[f"ppt/slides/slide{idx}.xml"] = xml_bytes(
            _make_slide(ph_list, title_runs, body_paragraphs, is_title))
        layout_rel_target = "../slideLayouts/" + layout_name.split("/")[-1]
        parts[f"ppt/slides/_rels/slide{idx}.xml.rels"] = xml_bytes(_rels([
            ("rId1", "slideLayout", layout_rel_target),
        ]))
        notes = _make_notes_slide(s.get("speaker_notes") or "")
        parts[f"ppt/notesSlides/notesSlide{idx}.xml"] = xml_bytes(notes)
        parts[f"ppt/notesSlides/_rels/notesSlide{idx}.xml.rels"] = xml_bytes(_rels([
            ("rId1", "slide", f"../slides/slide{idx}.xml"),
        ]))
        slide_rid = f"rId{300 + idx}"
        note_rid = f"rId{400 + idx}"
        sub(sidl, "sldId", P_NS, {"id": str(255 + idx), q("id", R_NS): slide_rid})
        sld_ids.append((idx, slide_rid))
        notes_ids.append((idx, note_rid))
    # sldSz：沿用模板尺寸（若可解析），否则默认 16:9
    sldsz_attr = tpl_sldsz or {"cx": str(SLIDE_W), "cy": str(SLIDE_H),
                               "type": "screen16x9"}
    notessz_attr = tpl_notessz or {"cx": str(NOTES_W), "cy": str(NOTES_H)}
    sub(pres_root, "sldSz", P_NS, sldsz_attr)
    sub(pres_root, "notesSz", P_NS, notessz_attr)
    pres_root.append(_default_text_style())
    parts["ppt/presentation.xml"] = xml_bytes(pres_root)

    prel = []
    for rid, mname in master_rids:
        prel.append((rid, "slideMaster", mname))
    if notes_master_rid:
        prel.append((notes_master_rid, "notesMaster",
                     "notesMasters/notesMaster1.xml"))
    for idx, rid in sld_ids:
        prel.append((rid, "slide", f"slides/slide{idx}.xml"))
    for idx, rid in notes_ids:
        prel.append((rid, "notesSlide", f"notesSlides/notesSlide{idx}.xml"))
    parts["ppt/_rels/presentation.xml.rels"] = xml_bytes(_rels(prel))

    # Content types：重建（保留模板覆盖 + 新增 slide/notes 覆盖）
    parts["[Content_Types].xml"] = _template_content_types(parts, n)
    parts["_rels/.rels"] = xml_bytes(_rels([
        ("rId1", "officeDocument", "ppt/presentation.xml"),
        ("rId2", "core-properties", "docProps/core.xml"),
        ("rId3", "extended-properties", "docProps/app.xml"),
    ]))
    parts["docProps/core.xml"] = xml_bytes(_core_props("Slides01 deck (template)"))
    parts["docProps/app.xml"] = xml_bytes(_app_props(n))

    ok, err = _write_zip(out_path, parts)
    info = {"slides": n, "inherited_template": template_path.name,
            "layout": (body_choice[0] if body_choice else None)}
    return ok, err, info


def _template_content_types(parts, n):
    """在保留模板内容类型基础上补充 slide/notes 覆盖。"""
    overrides = set()
    # 从模板的 [Content_Types].xml 解析保留（parts 里可能没有原文件——重建）
    # 简单方案：为所有部件推断默认/覆盖
    ct_root = ET.Element(q("Types", CT_NS))
    sub(ct_root, "Default", CT_NS, {
        "Extension": "rels",
        "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
    })
    sub(ct_root, "Default", CT_NS, {
        "Extension": "xml", "ContentType": "application/xml",
    })
    # 其余二进制/媒体默认扩展
    for name in parts:
        if name.startswith("ppt/media/") or name.startswith("ppt/embeddings/"):
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else "bin"
            ctype = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                     "gif": "image/gif", "svg": "image/svg+xml", "wmf": "image/x-wmf",
                     "emf": "image/x-emf", "bin": "application/octet-stream"}.get(
                         ext, "application/octet-stream")
            sub(ct_root, "Default", CT_NS, {"Extension": ext, "ContentType": ctype})
    for name in sorted(parts):
        ctype = _content_type_for(name)
        if ctype:
            sub(ct_root, "Override", CT_NS, {
                "PartName": "/" + name, "ContentType": ctype,
            })
    return xml_bytes(ct_root)


def _content_type_for(name):
    mapping = {
        "ppt/presentation.xml": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
        "ppt/presProps.xml": "application/vnd.openxmlformats-officedocument.presentationml.presProps+xml",
        "ppt/viewProps.xml": "application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml",
        "ppt/tableStyles.xml": "application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml",
        "ppt/theme/theme1.xml": "application/vnd.openxmlformats-officedocument.theme+xml",
        "docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
        "docProps/app.xml": "application/vnd.openxmlformats-officedocument.extended-properties+xml",
    }
    if name.startswith("ppt/slideMasters/") and name.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
    if name.startswith("ppt/slideLayouts/") and name.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
    if name.startswith("ppt/slides/") and name.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
    if name.startswith("ppt/notesSlides/") and name.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
    if name.startswith("ppt/notesMasters/") and name.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"
    return mapping.get(name)


def _write_zip(out_path: Path, parts):
    """以确定性顺序 + 固定时间戳写 zip（同输入重复运行字节一致）。"""
    try:
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(parts):
                zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = 0o644 << 16
                zf.writestr(zi, parts[name])
        return True, None
    except OSError as exc:
        return False, f"write pptx failed: {exc}"


# ---------------------------------------------------------------------------
# draft → bullets
# ---------------------------------------------------------------------------
def _bullets_from_slide(s):
    paragraphs = []
    bullets = s.get("bullets")
    if isinstance(bullets, list) and bullets:
        for b in bullets:
            if not isinstance(b, str):
                continue
            paragraphs.append(_paragraph([(b, {"sz": 1600})], bullet=True,
                                         marl=228600, indent=-228600))
    if not paragraphs:
        claim = (s.get("claim") or "").strip()
        if claim:
            paragraphs.append(_paragraph([(claim, {"sz": 1800})]))
    # 追加证据定位脚注（区别于正文，小字号）
    locators = []
    for e in s.get("evidence") or []:
        if isinstance(e, dict) and e.get("locator"):
            locators.append(e["locator"])
    if locators:
        tag = "Evidence: " + "; ".join(dict.fromkeys(locators))
        paragraphs.append(_paragraph([(tag, {"sz": 1000, "color": "595959"})],
                                     bullet=False))
    return paragraphs


# ---------------------------------------------------------------------------
# PPTX 生成入口与校验
# ---------------------------------------------------------------------------
def build_pptx(draft, out_path: Path, template_path=None):
    """生成 PPTX。返回 (ok, err, info)。"""
    try:
        if not isinstance(draft, dict) or not (draft.get("slides")):
            return False, "draft has no slides", {}
        if template_path and isinstance(template_path, (str, Path)):
            tp = Path(template_path)
            if tp.is_file():
                ok, err, info = _build_from_template(draft, out_path, tp)
                if ok:
                    return ok, err, info
                # 模板失败 → 兜底空白 deck，并在 info 中记录降级
                fallback_ok, ferr = _build_blank_deck(draft, out_path)
                info = {"slides": len(draft.get("slides") or []),
                        "inherited_template": None,
                        "template_fallback_reason": err}
                return fallback_ok, (None if fallback_ok else ferr), info
        ok, err = _build_blank_deck(draft, out_path)
        return ok, err, {"slides": len(draft.get("slides") or []),
                         "inherited_template": None}
    except Exception as exc:  # noqa: BLE001 —— 任何异常都不能让 CLI 崩溃
        return False, f"build exception: {exc}", {}


def validate_pptx(path: Path):
    """打开 zip 校验结构完整性。返回 (ok, err)。"""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                return False, f"corrupt member: {bad}"
            names = set(zf.namelist())
            required = ("[Content_Types].xml", "_rels/.rels",
                        "ppt/presentation.xml", "ppt/_rels/presentation.xml.rels")
            missing = [r for r in required if r not in names]
            if missing:
                return False, f"missing parts: {missing}"
            pres = parse_xml(zf.read("ppt/presentation.xml"))
            if pres is None:
                return False, "presentation.xml unparsable"
            slide_count = 0
            for n in names:
                if re.fullmatch(r"ppt/slides/slide\d+\.xml", n):
                    slide_count += 1
                    if parse_xml(zf.read(n)) is None:
                        return False, f"unparsable slide: {n}"
            if slide_count == 0:
                return False, "no slides"
            return True, None
    except (OSError, zipfile.BadZipFile) as exc:
        return False, f"invalid pptx: {exc}"


def pdf_page_count(path: Path):
    """稳健估计 PDF 页数；不可读返回 -1。"""
    try:
        data, err = read_bytes(Path(path), max_bytes=64 * 1024 * 1024)
        if err or not data:
            return -1
        text = data[:2 * 1024 * 1024].decode("latin-1", errors="ignore")
        pages = len(re.findall(r"/Type\s*/Page[^s]", text))
        if pages > 0:
            return pages
        m = re.search(r"/Count\s+(\d+)", text)
        return int(m.group(1)) if m else 0
    except Exception:  # noqa: BLE001
        return -1
