#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 核心实现（纯标准库）。

设计目标：把「论文 → 学术 PPT」拆成三段**可独立复核的中间表示**，而不是
一次性把段落切块贴进页面：

  source_model.json  文档结构与逐字证据清单（章节 / 声明 / 定位 / quote）
  figure_model.json  图、表、公式、示意图的逐字清单（编号 / 图注 / kind / 单位）
  plan.json          页级叙事计划（每页一个主张，引用 figure_model 并挂证据）

三段中间产物之间的引用关系是**可验证的**：plan 引用的每个 figure_ref 必须
能在 figure_model 中解析，claim 中的数值与单位必须逐字命中某条 quote，否则
要求显式 numeric_inference=true。这直接防住「图表编号错位」「示意图当数据」
「数值单位被改写」三类失败。

本模块不负责阅读论文、不替你组织内容；它只负责：契约发现、骨架落盘、结构
校验、纯标准库 PPTX 生成（含 speaker notes）与 PDF 页数核对。
"""

from __future__ import annotations

import json
import re
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
DEFAULT_INPUT = Path("/input")
DEFAULT_OUTPUT = Path("/app/output")
DEFAULT_WORK = Path("/app/work")

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
ROLES = ("title", "problem", "method", "results", "discussion", "limitation",
         "conclusion", "references")
KINDS = ("figure", "table", "data", "schematic", "equation", "photo")
FIDELITIES = ("verbatim", "paraphrase", "numeric_inference", "inference")
SECTION_ROLES = ("abstract", "intro", "methods", "results", "discussion",
                 "conclusion", "other")

# 单文件读取上限；超出跳过并记 degradation。
MAX_FILE_BYTES = 2 * 1024 * 1024

# 数值 + 单位词表（用于 claim 与 quote 的逐字命中校验）。
_UNITS = (r"(?:%|‰|°C|°F|°|Hz|kHz|MHz|GHz|THz|ms|min|h|d|mg|µg|μg|kg|mol|"
          r"mmol|µmol|μmol|nmol|mM|µM|μM|nM|pM|mL|µL|μL|nL|mm|cm|km|nm|µm|"
          r"μm|pm|mV|kW|Da|kDa|eV|keV|MeV|GeV|fold|倍|s|K|M|L|m|g|V|A|W|x|×)")
_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?(?:\s*" + _UNITS + r")?")

# ---------------------------------------------------------------------------
# OOXML 命名空间
# ---------------------------------------------------------------------------
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
_XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_CLRMAP = ('<p:clrMap accent1="accent1" accent2="accent2" accent3="accent3" '
           'accent4="accent4" accent5="accent5" accent6="accent6" bg1="lt1" '
           'bg2="lt2" folHlink="folHlink" hlink="hlink" tx1="dk1" tx2="dk2"/>')


def _esc(s) -> str:
    """XML 转义，保证任意论文文字（含 & < > 引号）安全。"""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


# ---------------------------------------------------------------------------
# 通用 IO（utf-8-sig 优先，坏编码不崩溃）
# ---------------------------------------------------------------------------
def ensure_dir(path) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


def read_json(path):
    """返回 (obj_or_None, err_or_None)。任何解析失败都降级不抛异常。"""
    p = Path(path)
    try:
        if not p.is_file():
            return None, f"not found: {p}"
        raw = p.read_bytes()
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except (UnicodeDecodeError, ValueError):
                continue
        if text is None:
            text = raw.decode("utf-8", errors="replace")
        return json.loads(text), None
    except Exception as e:  # noqa: BLE001
        return None, f"read_json({p}) failed: {e}"


def write_json(path, obj) -> bool:
    try:
        ensure_dir(Path(path).parent)
        Path(path).write_text(
            json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return True
    except Exception:  # noqa: BLE001
        return False


def read_text(path, limit=MAX_FILE_BYTES):
    """返回 (text_or_None, err_or_None, skipped_too_large)。"""
    p = Path(path)
    try:
        if not p.is_file():
            return None, f"not found: {p}", False
        size = p.stat().st_size
        if size > limit:
            return None, f"skipped ({size} bytes > {limit})", True
        raw = p.read_bytes()
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                return raw.decode(enc), None, False
            except (UnicodeDecodeError, ValueError):
                continue
        return raw.decode("utf-8", errors="replace"), None, False
    except Exception as e:  # noqa: BLE001
        return None, f"read_text({p}) failed: {e}", False


# ---------------------------------------------------------------------------
# 输入契约发现与材料清单
# ---------------------------------------------------------------------------
def discover_contract(case):
    """从 case.json 发现 case_id 与 output_contract 键名。"""
    case = case if isinstance(case, dict) else {}
    case_id = case.get("case_id") or case.get("id") or case.get("challenge_id") \
        or "unknown-case"
    degraded = False
    contract = case.get("output_contract")
    keys = []
    if isinstance(contract, dict):
        keys = [str(k) for k in contract.keys()]
    elif isinstance(contract, list):
        keys = [str(k) for k in contract]
    elif contract is None:
        degraded = True
    else:
        keys = [str(contract)]
    return str(case_id), keys, degraded


def _classify(name: str, size: int):
    low = name.lower()
    if low in ("case.json",):
        return "case"
    if low in ("task.md", "task.txt"):
        return "task"
    if low.endswith(".pptx") or low.endswith(".potx"):
        return "template"
    if low.endswith(".pdf"):
        return "paper"
    if low.endswith(".docx") or low.endswith(".md") or low.endswith(".txt") \
            or low.endswith(".doc"):
        return "report"
    if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".tif", ".tiff")):
        return "figure"
    return "other"


def inventory_input(input_root):
    """扫描输入目录，返回材料清单（不假设固定文件名）。"""
    items = []
    root = Path(input_root)
    if not root.is_dir():
        return items
    for p in sorted(root.rglob("*")):
        if p.is_file():
            size = p.stat().st_size
            rel = str(p.relative_to(root)).replace("\\", "/")
            items.append({
                "path": rel,
                "kind": _classify(rel, size),
                "size": size,
                "too_large": size > MAX_FILE_BYTES,
            })
    return items


# ---------------------------------------------------------------------------
# 结果骨架（开跑即落盘，前 3 分钟必须完成）
# ---------------------------------------------------------------------------
def scaffold_result(case, status="partial"):
    """由 case.json 立即生成一份合法的 result.json 骨架。"""
    case_id, keys, degraded = discover_contract(case)
    contract = case.get("output_contract") if isinstance(case, dict) else None
    result = {"case_id": case_id}
    if isinstance(contract, dict):
        for k in contract.keys():
            result.setdefault(str(k), None)
    else:
        # 无 output_contract 时的七字段回退。
        for k in ("case_id", "status", "editable_source", "export_artifact",
                  "content_map", "compliance_checks", "exceptions"):
            result.setdefault(k, None)
    result.update({
        "status": status if status in STATUSES else "partial",
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{
            "step": "scaffold", "at": time.time(), "note":
            "落盘 partial 骨架；材料尚未精读。"}],
        "errors": [],
        "degradations": [],
        "exceptions": [],
        "artifacts": {},
        "intermediates": {},
        "evidence_map": [],
        "compliance_checks": {},
        "runtime": {"started_at": time.time(), "seconds": None},
    })
    return result


def init_models(input_root, work):
    """创建/补全三份结构化中间产物骨架（幂等，保留已有内容）。"""
    ensure_dir(work)
    case = {}
    cf = Path(input_root) / "case.json"
    if cf.is_file():
        case, _ = read_json(cf)
        case = case if isinstance(case, dict) else {}
    case_id, _, _ = discover_contract(case)

    specs = {
        "source_model.json": {
            "case_id": case_id,
            "document": {"source_id": None, "title": None, "pages": None,
                         "format": None},
            "sections": [],
            "claims": [],
        },
        "figure_model.json": {
            "case_id": case_id,
            "items": [],
        },
        "plan.json": {
            "case_id": case_id,
            "audience": None,
            "duration_min": None,
            "max_pages": None,
            "narrative": {"problem": None, "method": None, "results": None,
                          "discussion": None, "conclusion": None},
            "slides": [],
        },
    }
    written = []
    for name, skeleton in specs.items():
        p = Path(work) / name
        if p.is_file():
            written.append({"path": str(p), "created": False})
            continue
        ok = write_json(p, skeleton)
        written.append({"path": str(p), "created": ok})
    return written


# ---------------------------------------------------------------------------
# 证据 / 中间表示校验
# ---------------------------------------------------------------------------
def _numeric_tokens(text):
    return {_norm(t) for t in _NUM_RE.findall(text or "") if _norm(t)}


def validate_evidence(ev):
    """单条 evidence 的硬校验：source_id + locator + 非空逐字 quote。"""
    out = []
    if not isinstance(ev, dict):
        return [{"level": "error", "code": "evidence_not_dict",
                 "message": "evidence 必须是对象"}]
    if not _norm(ev.get("source_id")):
        out.append({"level": "error", "code": "evidence_no_source",
                    "message": "evidence 缺 source_id"})
    if not _norm(ev.get("locator")):
        out.append({"level": "error", "code": "evidence_no_locator",
                    "message": "evidence 缺 locator"})
    if not _norm(ev.get("quote")):
        out.append({"level": "error", "code": "evidence_no_quote",
                    "message": "evidence 缺非空逐字 quote"})
    kind = ev.get("kind")
    if kind and kind not in KINDS:
        out.append({"level": "warning", "code": "unknown_kind",
                    "message": f"kind={kind!r} 不在 {KINDS}"})
    fid = ev.get("fidelity")
    if fid and fid not in FIDELITIES:
        out.append({"level": "warning", "code": "unknown_fidelity",
                    "message": f"fidelity={fid!r} 不在 {FIDELITIES}"})
    return out


def validate_claim_numeric(claim, quotes, numeric_inference):
    """claim 中的数值+单位必须逐字命中 quote，否则要求 numeric_inference=true。"""
    out = []
    ctok = _numeric_tokens(claim)
    if not ctok:
        return out
    qtok = set()
    for q in quotes:
        qtok |= _numeric_tokens(q)
    missing = sorted(t for t in ctok if t not in qtok)
    if missing:
        if numeric_inference:
            out.append({"level": "warning", "code": "numeric_inference_flagged",
                        "message": f"claim 数值未逐字命中 quote（已标记 "
                                   f"numeric_inference）: {missing}"})
        else:
            out.append({"level": "error", "code": "numeric_not_verbatim",
                        "message": f"claim 数值未逐字命中 quote: {missing}；"
                                   f"请改 claim 或设 numeric_inference=true"})
    return out


def validate_figure_item(it):
    out = []
    if not isinstance(it, dict):
        return [{"level": "error", "code": "figure_not_dict",
                 "message": "figure_model 条目必须是对象"}]
    if not _norm(it.get("id")):
        out.append({"level": "error", "code": "figure_no_id",
                    "message": "figure_model 条目缺 id"})
    if not _norm(it.get("number")):
        out.append({"level": "error", "code": "figure_no_number",
                    "message": f"{it.get('id')!r} 缺 number（图/表/公式编号）"})
    kind = it.get("kind")
    if not kind or kind not in KINDS:
        out.append({"level": "error", "code": "figure_bad_kind",
                    "message": f"{it.get('id')!r} 缺合法 kind（{KINDS}）"})
    if not _norm(it.get("locator")):
        out.append({"level": "error", "code": "figure_no_locator",
                    "message": f"{it.get('id')!r} 缺 locator"})
    if not _norm(it.get("quote")):
        out.append({"level": "error", "code": "figure_no_quote",
                    "message": f"{it.get('id')!r} 缺逐字 quote（图注/表头）"})
    return out


def validate_source_model(src):
    out = []
    if not isinstance(src, dict):
        return [{"level": "error", "code": "source_not_dict",
                 "message": "source_model 必须是对象"}]
    for i, s in enumerate(src.get("sections") or []):
        if not _norm(s.get("heading")) and not _norm(s.get("id")):
            out.append({"level": "error", "code": "section_bad",
                        "message": f"sections[{i}] 缺 heading/id"})
        if s.get("role") and s.get("role") not in SECTION_ROLES:
            out.append({"level": "warning", "code": "section_role",
                        "message": f"sections[{i}].role 不在 {SECTION_ROLES}"})
    for i, c in enumerate(src.get("claims") or []):
        if not _norm(c.get("text")):
            out.append({"level": "error", "code": "claim_no_text",
                        "message": f"claims[{i}] 缺 text"})
        if not _norm(c.get("quote")):
            out.append({"level": "warning", "code": "claim_no_quote",
                        "message": f"claims[{i}] 缺逐字 quote"})
    return out


def validate_plan(plan, figure_ids=None):
    """校验页级计划；figure_refs 必须在 figure_model 中解析。"""
    out = []
    if not isinstance(plan, dict):
        return [{"level": "error", "code": "plan_not_dict",
                 "message": "plan 必须是对象"}]
    figure_ids = figure_ids if figure_ids is not None else set()
    slides = plan.get("slides") or []
    if not slides:
        out.append({"level": "error", "code": "plan_no_slides",
                    "message": "plan.slides 为空"})
    seen = set()
    for i, s in enumerate(slides):
        pid = s.get("page_id", i + 1)
        if pid in seen:
            out.append({"level": "error", "code": "duplicate_page_id",
                        "message": f"page_id={pid} 重复"})
        seen.add(pid)
        role = s.get("role")
        if not role or role not in ROLES:
            out.append({"level": "error", "code": "bad_role",
                        "message": f"page {pid} role={role!r} 不在 {ROLES}"})
        if not _norm(s.get("claim")):
            out.append({"level": "error", "code": "slide_no_claim",
                        "message": f"page {pid} 缺 claim（每页一个主张）"})
        evs = s.get("evidence") or []
        if not evs:
            out.append({"level": "error", "code": "slide_no_evidence",
                        "message": f"page {pid} 缺 evidence（≥1 条）"})
        for ev in evs:
            out += validate_evidence(ev)
        quotes = [ev.get("quote") for ev in evs if isinstance(ev, dict)]
        out += validate_claim_numeric(s.get("claim"), quotes,
                                      bool(s.get("numeric_inference")))
        for fr in s.get("figure_refs") or []:
            if figure_ids and fr not in figure_ids:
                out.append({"level": "error", "code": "figure_ref_unresolved",
                            "message": f"page {pid} figure_ref={fr!r} 在 "
                                       f"figure_model 中不存在"})
        note = s.get("speaker_note") or s.get("notes")
        if note and _norm(note) == _norm(s.get("claim")):
            out.append({"level": "warning", "code": "note_duplicates_page",
                        "message": f"page {pid} speaker_note 复读 claim，"
                                   f"应写过渡/强调/补充"})
    return out


def validate_result(result, contract_keys):
    """校验 result.json 回填契约键 + 信封字段。"""
    out = []
    if not isinstance(result, dict):
        return [{"level": "error", "code": "result_not_dict",
                 "message": "result.json 必须是对象"}]
    for k in contract_keys:
        if k not in result:
            out.append({"level": "error", "code": "missing_contract_key",
                        "message": f"result.json 缺契约键 {k!r}"})
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in result:
            out.append({"level": "error", "code": f"missing_{k}",
                        "message": f"result.json 缺信封字段 {k!r}"})
    if result.get("status") not in STATUSES:
        out.append({"level": "error", "code": "bad_status",
                    "message": f"status={result.get('status')!r} 非法"})
    return out


# ---------------------------------------------------------------------------
# 契约字段自动回填（语义启发 + 可由 Agent 显式覆盖）
# ---------------------------------------------------------------------------
def fill_contract_values(result, artifacts, intermediates, evidence_map):
    """按字段名的语义启发，把已产出的信息填回 output_contract 各键。

    Agent 应在 finalize 后逐键核对；无法判定的键保持 null 并记 pending_human。
    """
    def _pick(key, names):
        kl = key.lower()
        for n in names:
            if n in kl:
                return True
        return False

    srcs = [s.get("path") for s in result.get("sources") or [] if s.get("path")]
    for k in list(result.keys()):
        if k in ("case_id", "status", "sources", "uncertainty", "pending_human",
                 "change_log", "errors", "degradations", "exceptions",
                 "artifacts", "intermediates", "evidence_map",
                 "compliance_checks", "runtime"):
            continue
        if result.get(k) is not None:
            continue
        kl = k.lower()
        if _pick(kl, ("editable", "pptx", "deck", "source_file", "presentation")):
            result[k] = artifacts.get("pptx")
        elif _pick(kl, ("export", "pdf", "preview", "render")):
            result[k] = artifacts.get("pdf")
        elif _pick(kl, ("evidence", "trace", "citation", "cite")):
            result[k] = evidence_map
        elif _pick(kl, ("content", "map", "plan", "slides", "outline", "narrative")):
            result[k] = intermediates.get("plan") or evidence_map
        elif _pick(kl, ("figure", "chart", "table_model", "inventory")):
            result[k] = intermediates.get("figure_model")
        elif _pick(kl, ("compliance", "check", "qa")):
            result[k] = result.get("compliance_checks")
        elif _pick(kl, ("exception", "degrad", "limit", "error")):
            result[k] = result.get("exceptions") or result.get("degradations")
        elif _pick(kl, ("note", "speaker", "script", "transcript")):
            result[k] = intermediates.get("notes")
        elif _pick(kl, ("source", "material")):
            result[k] = srcs
        else:
            result[k] = None
    return result


# ---------------------------------------------------------------------------
# 纯标准库 PPTX 生成（含 speaker notes）
# ---------------------------------------------------------------------------
def _tx_run(text, size=1800, bold=False, color=None):
    rpr = f'<a:rPr lang="zh-CN" sz="{size}" b="{1 if bold else 0}" '
    if color:
        rpr += f'><a:solidFill><a:srgbClr val="{color}"/></a:solidFill></a:rPr>'
    else:
        rpr += '/>'
    return (f'<a:r>{rpr}<a:t>{_esc(text)}</a:t></a:r>')


def _tx_para(text, size=1800, bold=False, color=None, bullet=False):
    ppr = ""
    if bullet:
        ppr = ('<a:pPr><a:buFont typeface="Arial"/><a:buChar char="•"/>'
               '</a:pPr>')
    elif not text:
        ppr = "<a:pPr/>"
    return f"<a:p>{ppr}{_tx_run(text, size, bold, color)}</a:p>"


def _body_pr():
    return ('<a:bodyPr wrap="square" rtlCol="0">'
            '<a:normAutofit fontScale="100000" lnSpcReduction="10000"/>'
            '</a:bodyPr><a:lstStyle/>')


def _sp_nv_pr(cid, name, ph_type=None, ph_idx=None):
    attrs = ""
    if ph_type:
        attrs = f' type="{ph_type}"'
        if ph_idx:
            attrs += f' idx="{ph_idx}"'
    ph_xml = f'<p:ph{attrs}/>' if attrs else ""
    return (f'<p:nvSpPr><p:cNvPr id="{cid}" name="{_esc(name)}"/>'
            f'<p:cNvSpPr/><p:nvPr>{ph_xml}</p:nvPr></p:nvSpPr>')


def _sp_pr(x, y, cx, cy):
    return (f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/>'
            f'<a:ext cx="{cx}" cy="{cy}"/></a:xfrm></p:spPr>')


def _grp_sp_pr():
    return ('<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm>'
            '</p:grpSpPr>')


def _nv_grp():
    return ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
            '<p:nvPr/></p:nvGrpSpPr>')


def _slide_xml(i, s):
    title = _norm(s.get("title")) or _norm(s.get("claim")) or f"Slide {i}"
    points = s.get("points") or []
    if not points:
        points = [_norm(s.get("claim"))] if _norm(s.get("claim")) else []
    body = "".join(_tx_para(p, size=1800, bullet=True) for p in points[:6])
    srcs = []
    for ev in (s.get("evidence") or []):
        if isinstance(ev, dict) and (_norm(ev.get("locator")) or _norm(ev.get("source_id"))):
            srcs.append(f"{_norm(ev.get('source_id'))} {_norm(ev.get('locator'))}".strip())
    src_line = " · ".join(dict.fromkeys(srcs))[:180]
    src_para = ""
    if src_line:
        src_para = _tx_para(f"来源: {src_line}", size=1000, color="808080")
    title_xml = (f'<p:sp>{_sp_nv_pr(2, "Title 1", ph_type="title")}'
                 f'{_sp_pr(457200, 274638, 11277600, 1143000)}'
                 f'<p:txBody>{_body_pr()}{_tx_para(title, 2800, True)}'
                 f'</p:txBody></p:sp>')
    body_xml = (f'<p:sp>{_sp_nv_pr(3, "Content Placeholder 2", ph_type="body", ph_idx="1")}'
                f'{_sp_pr(457200, 1600200, 11277600, 4000000)}'
                f'<p:txBody>{_body_pr()}{body}</p:txBody></p:sp>')
    src_xml = ""
    if src_para:
        src_xml = (f'<p:sp>{_sp_nv_pr(4, "SourceFooter")}'
                   f'{_sp_pr(457200, 5870000, 11277600, 500000)}'
                   f'<p:txBody>{_body_pr()}{src_para}</p:txBody></p:sp>')
    return (_XML_DECL +
            f'<p:sld xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}">'
            f'<p:cSld><p:spTree>{_nv_grp()}{_grp_sp_pr()}'
            f'{title_xml}{body_xml}{src_xml}</p:spTree></p:cSld>'
            f'<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def _notes_slide_xml(i, s):
    note = _norm(s.get("speaker_note") or s.get("notes"))
    lines = [ln for ln in (note or "").splitlines() if _norm(ln)]
    if not lines:
        lines = ["（过渡：与前一页衔接，强调本页主张对应的证据定位）"]
    body = "".join(_tx_para(ln, size=1400) for ln in lines)
    return (_XML_DECL +
            f'<p:notes xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}">'
            f'<p:cSld><p:spTree>{_nv_grp()}{_grp_sp_pr()}'
            f'<p:sp>{_sp_nv_pr(2, "Slide Image Placeholder 1", ph_type="sldImg")}'
            f'<p:spPr/></p:sp>'
            f'<p:sp>{_sp_nv_pr(3, "Notes Placeholder 2", ph_type="body", ph_idx="1")}'
            f'<p:spPr/><p:txBody>{_body_pr()}{body}</p:txBody></p:sp>'
            f'</p:spTree></p:cSld>'
            f'<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>')


def _content_types(n):
    ov = [
        f'  <Override PartName="/ppt/presentation.xml" '
        f'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
        '  <Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
        '  <Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
        '  <Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>',
        '  <Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
        '  <Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>',
        '  <Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>',
        '  <Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>',
        '  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
        '  <Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>',
    ]
    for i in range(1, n + 1):
        ov.append(f'  <Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>')
    for i in range(1, n + 1):
        ov.append(f'  <Override PartName="/ppt/notesSlides/notesSlide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>')
    return (_XML_DECL + f'<Types xmlns="{_CT}">\n'
            '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
            '  <Default Extension="xml" ContentType="application/xml"/>\n'
            + "\n".join(ov) + "\n</Types>")


def _root_rels():
    return (_XML_DECL + f'<Relationships xmlns="{_REL}">\n'
            f'  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>\n'
            f'  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>\n'
            f'  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>\n'
            f'</Relationships>')


def _presentation_xml(n):
    sld_ids = "".join(f'<p:sldId id="{256 * i}" r:id="rId{3 + i - 1}"/>'
                      for i in range(1, n + 1))
    return (_XML_DECL +
            f'<p:presentation xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}">'
            f'<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/>'
            f'</p:sldMasterIdLst>'
            f'<p:notesMasterIdLst><p:notesMasterId r:id="rId2"/></p:notesMasterIdLst>'
            f'<p:sldIdLst>{sld_ids}</p:sldIdLst>'
            f'<p:sldSz cx="12192000" cy="6858000" type="wide"/>'
            f'<p:notesSz cx="6858000" cy="9144000"/>'
            f'<p:defaultTextStyle/>'
            f'</p:presentation>')


def _presentation_rels(n):
    rels = [
        '  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
        '  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="notesMasters/notesMaster1.xml"/>',
    ]
    for i in range(1, n + 1):
        rels.append(f'  <Relationship Id="rId{2 + i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>')
    base = 2 + n
    rels.append(f'  <Relationship Id="rId{base + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/>')
    rels.append(f'  <Relationship Id="rId{base + 2}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/>')
    rels.append(f'  <Relationship Id="rId{base + 3}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>')
    return (_XML_DECL + f'<Relationships xmlns="{_REL}">\n' + "\n".join(rels)
            + "\n</Relationships>")


def _pres_props():
    return (_XML_DECL +
            f'<p:presentationPr xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}"/>')


def _view_props():
    return (_XML_DECL +
            f'<p:viewPr xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}">'
            f'<p:normalViewPr><p:restoredLeft sz="15620" auto="25105"/>'
            f'<p:restoredTop sz="94660"><p:normalViewPortion sz="0.285"/></p:restoredTop>'
            f'</p:normalViewPr><p:slideViewPr><p:cSldViewPr>'
            f'<p:cViewPr varScale="1"><p:scale><a:sx n="94" d="100"/>'
            f'<a:sy n="94" d="100"/></p:scale><p:origin x="0" y="0"/></p:cViewPr>'
            f'<p:guideLst/></p:cSldViewPr></p:slideViewPr>'
            f'<p:notesTextViewPr><p:cViewPr><p:scale><a:sx n="100" d="100"/>'
            f'<a:sy n="100" d="100"/></p:scale><p:origin x="0" y="0"/></p:cViewPr>'
            f'</p:notesTextViewPr><p:gridSpacing cx="76200" cy="76200"/>'
            f'</p:viewPr>')


def _table_styles():
    return (_XML_DECL +
            f'<a:tblStyleLst xmlns:a="{_A}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>')


def _core_xml():
    return (_XML_DECL +
            '<cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:creator>slides-01 skill</dc:creator>'
            '<cp:lastModifiedBy>slides-01 skill</cp:lastModifiedBy>'
            '</cp:coreProperties>')


def _app_xml(n):
    return (_XML_DECL +
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
            'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
            f'<Slides>{n}</Slides><Notes>{n}</Notes><HiddenSlides>0</HiddenSlides>'
            '<Application>slides-01</Application>'
            '<PresentationFormat>On-screen Show (16:9)</PresentationFormat>'
            '</Properties>')


def _master_xml():
    return (_XML_DECL +
            f'<p:sldMaster xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}">'
            f'<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/>'
            f'</p:bgRef></p:bg><p:spTree>{_nv_grp()}{_grp_sp_pr()}'
            f'<p:sp>{_sp_nv_pr(2, "Title Placeholder 1", ph_type="title")}'
            f'{_sp_pr(457200, 274638, 11277600, 1143000)}'
            f'<p:txBody>{_body_pr()}<a:p><a:pPr/><a:endParaRPr lang="zh-CN"/>'
            f'</a:p></p:txBody></p:sp>'
            f'<p:sp>{_sp_nv_pr(3, "Text Placeholder 2", ph_type="body", ph_idx="1")}'
            f'{_sp_pr(457200, 1600200, 11277600, 4525964)}'
            f'<p:txBody>{_body_pr()}<a:p><a:pPr/><a:endParaRPr lang="zh-CN"/>'
            f'</a:p></p:txBody></p:sp>'
            f'</p:spTree></p:cSld>'
            f'{_CLRMAP}<p:sldLayoutIdLst>'
            f'<p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
            f'</p:sldMaster>')


def _master_rels():
    return (_XML_DECL + f'<Relationships xmlns="{_REL}">\n'
            f'  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>\n'
            f'  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>\n'
            f'</Relationships>')


def _layout_xml():
    return (_XML_DECL +
            f'<p:sldLayout xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}" '
            f'type="obj" preserve="1"><p:cSld name="Title and Content">'
            f'<p:spTree>{_nv_grp()}{_grp_sp_pr()}'
            f'<p:sp>{_sp_nv_pr(2, "Title 1", ph_type="title")}'
            f'{_sp_pr(457200, 274638, 11277600, 1143000)}'
            f'<p:txBody>{_body_pr()}<a:p><a:pPr/><a:endParaRPr lang="zh-CN"/>'
            f'</a:p></p:txBody></p:sp>'
            f'<p:sp>{_sp_nv_pr(3, "Content Placeholder 2", ph_type="body", ph_idx="1")}'
            f'{_sp_pr(457200, 1600200, 11277600, 4000000)}'
            f'<p:txBody>{_body_pr()}<a:p><a:pPr/><a:endParaRPr lang="zh-CN"/>'
            f'</a:p></p:txBody></p:sp>'
            f'</p:spTree></p:cSld>'
            f'<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>')


def _layout_rels():
    return (_XML_DECL + f'<Relationships xmlns="{_REL}">\n'
            f'  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>\n'
            f'</Relationships>')


def _notes_master_xml():
    return (_XML_DECL +
            f'<p:notesMaster xmlns:a="{_A}" xmlns:r="{_R}" xmlns:p="{_P}">'
            f'<p:cSld><p:spTree>{_nv_grp()}{_grp_sp_pr()}'
            f'<p:sp>{_sp_nv_pr(2, "Body Placeholder 1", ph_type="body", ph_idx="1")}'
            f'<p:spPr/><p:txBody>{_body_pr()}<a:p/></p:txBody></p:sp>'
            f'</p:spTree></p:cSld>{_CLRMAP}</p:notesMaster>')


def _notes_master_rels():
    return (_XML_DECL + f'<Relationships xmlns="{_REL}">\n'
            f'  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>\n'
            f'</Relationships>')


def _slide_rels(i):
    return (_XML_DECL + f'<Relationships xmlns="{_REL}">\n'
            f'  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>\n'
            f'  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide{i}.xml"/>\n'
            f'</Relationships>')


def _notes_slide_rels(i):
    return (_XML_DECL + f'<Relationships xmlns="{_REL}">\n'
            f'  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="../notesMasters/notesMaster1.xml"/>\n'
            f'  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide{i}.xml"/>\n'
            f'</Relationships>')


def _theme_xml(imported=None):
    if imported and _norm(imported):
        return imported
    return (_XML_DECL +
            f'<a:theme xmlns:a="{_A}" name="slides-01">'
            f'<a:themeElements><a:clrScheme name="Office">'
            f'<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
            f'<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
            f'<a:dk2><a:srgbClr val="44546A"/></a:dk2>'
            f'<a:lt2><a:srgbClr val="E7E6E6"/></a:lt2>'
            f'<a:accent1><a:srgbClr val="4472C4"/></a:accent1>'
            f'<a:accent2><a:srgbClr val="ED7D31"/></a:accent2>'
            f'<a:accent3><a:srgbClr val="A5A5A5"/></a:accent3>'
            f'<a:accent4><a:srgbClr val="FFC000"/></a:accent4>'
            f'<a:accent5><a:srgbClr val="5B9BD5"/></a:accent5>'
            f'<a:accent6><a:srgbClr val="70AD47"/></a:accent6>'
            f'<a:hlink><a:srgbClr val="0563C1"/></a:hlink>'
            f'<a:folHlink><a:srgbClr val="954F72"/></a:folHlink>'
            f'</a:clrScheme>'
            f'<a:fontScheme name="Office">'
            f'<a:majorFont><a:latin typeface="Calibri Light"/><a:ea typeface=""/>'
            f'<a:cs typeface=""/></a:majorFont>'
            f'<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/>'
            f'<a:cs typeface=""/></a:minorFont>'
            f'</a:fontScheme>'
            f'<a:fmtScheme name="Office">'
            f'<a:fillStyleLst>'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'</a:fillStyleLst>'
            f'<a:lnStyleLst>'
            f'<a:ln w="6350" cap="flat" cmpd="sng" algn="ctr">'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'<a:prstDash val="solid"/></a:ln>'
            f'<a:ln w="12700" cap="flat" cmpd="sng" algn="ctr">'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'<a:prstDash val="solid"/></a:ln>'
            f'<a:ln w="19050" cap="flat" cmpd="sng" algn="ctr">'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'<a:prstDash val="solid"/></a:ln>'
            f'</a:lnStyleLst>'
            f'<a:effectStyleLst>'
            f'<a:effectStyle><a:effectLst/></a:effectStyle>'
            f'<a:effectStyle><a:effectLst/></a:effectStyle>'
            f'<a:effectStyle><a:effectLst/></a:effectStyle>'
            f'</a:effectStyleLst>'
            f'<a:bgFillStyleLst>'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
            f'</a:bgFillStyleLst>'
            f'</a:fmtScheme></a:themeElements>'
            f'<a:objectDefaults/><a:extraClrSchemeLst/></a:theme>')


def _import_template_theme(template_path):
    """尽力从模板 pptx 抽取 theme1.xml 以继承配色；失败返回 (None, note)。"""
    try:
        tp = Path(template_path)
        if not tp.is_file():
            return None, "template not found"
        with zipfile.ZipFile(tp) as z:
            themes = [n for n in z.namelist()
                      if re.fullmatch(r"ppt/theme/theme\d+\.xml", n)]
            if not themes:
                return None, "template has no ppt/theme/themeN.xml"
            return z.read(themes[0]).decode("utf-8", errors="replace"), \
                f"imported theme {themes[0]}"
    except Exception as e:  # noqa: BLE001
        return None, f"theme import failed: {e}"


def build_pptx(plan, out_path, template_path=None):
    """由 plan.json 生成可编辑 pptx（纯标准库）。返回 (ok, err, info)。"""
    if not isinstance(plan, dict):
        return False, "plan 必须是对象", {}
    slides = plan.get("slides") or []
    if not slides:
        return False, "plan.slides 为空", {}
    n = len(slides)
    theme = None
    theme_note = None
    if template_path:
        theme, theme_note = _import_template_theme(template_path)
    parts = {
        "[Content_Types].xml": _content_types(n),
        "_rels/.rels": _root_rels(),
        "docProps/app.xml": _app_xml(n),
        "docProps/core.xml": _core_xml(),
        "ppt/presentation.xml": _presentation_xml(n),
        "ppt/_rels/presentation.xml.rels": _presentation_rels(n),
        "ppt/presProps.xml": _pres_props(),
        "ppt/viewProps.xml": _view_props(),
        "ppt/tableStyles.xml": _table_styles(),
        "ppt/theme/theme1.xml": _theme_xml(theme),
        "ppt/slideMasters/slideMaster1.xml": _master_xml(),
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": _master_rels(),
        "ppt/slideLayouts/slideLayout1.xml": _layout_xml(),
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": _layout_rels(),
        "ppt/notesMasters/notesMaster1.xml": _notes_master_xml(),
        "ppt/notesMasters/_rels/notesMaster1.xml.rels": _notes_master_rels(),
    }
    for i, s in enumerate(slides, 1):
        parts[f"ppt/slides/slide{i}.xml"] = _slide_xml(i, s)
        parts[f"ppt/slides/_rels/slide{i}.xml.rels"] = _slide_rels(i)
        parts[f"ppt/notesSlides/notesSlide{i}.xml"] = _notes_slide_xml(i, s)
        parts[f"ppt/notesSlides/_rels/notesSlide{i}.xml.rels"] = _notes_slide_rels(i)

    # 每部分先做 XML 良构校验，任何错误都阻断输出。
    for name, content in parts.items():
        if name.endswith(".xml") or name.endswith(".rels"):
            try:
                ET.fromstring(content.encode("utf-8"))
            except ET.ParseError as e:
                return False, f"XML 良构失败 {name}: {e}", {}

    try:
        ensure_dir(Path(out_path).parent)
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, content in parts.items():
                z.writestr(name, content)
    except Exception as e:  # noqa: BLE001
        return False, f"写 pptx 失败: {e}", {}
    info = {"slides": n, "inherited_template": bool(template_path),
            "theme_note": theme_note, "output": str(out_path)}
    return True, None, info


def validate_pptx(path):
    """校验 pptx 是可打开的 zip，且全部 XML 良构。返回 (ok, err)。"""
    p = Path(path)
    if not p.is_file():
        return False, f"not found: {p}"
    try:
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            required = ["ppt/presentation.xml", "ppt/slides/slide1.xml",
                        "[Content_Types].xml", "_rels/.rels"]
            for r in required:
                if r not in names:
                    return False, f"pptx 缺 {r}"
            for name in names:
                if name.endswith(".xml") or name.endswith(".rels"):
                    ET.fromstring(z.read(name))
        return True, None
    except Exception as e:  # noqa: BLE001
        return False, f"pptx 校验失败: {e}"


def pdf_page_count(path):
    """统计 PDF 页数（纯标准库）；无效/缺失返回 -1。"""
    p = Path(path)
    if not p.is_file():
        return -1
    try:
        data = p.read_bytes()
    except Exception:  # noqa: BLE001
        return -1
    if not data.startswith(b"%PDF"):
        return -1
    return len(re.findall(rb"/Type\s*/Page(?!s)", data))


def _make_test_pdf(path, n=2):
    """selftest 用：生成一个含 n 页的极简 PDF（不含真实内容）。"""
    objs = ["1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
            "2 0 obj\n<< /Type /Pages /Kids ["]
    kids = " ".join(f"{3 + i} 0 R" for i in range(n))
    objs[1] += kids + f"] /Count {n} >>\nendobj\n"
    for i in range(n):
        objs.append(f"{3 + i} 0 obj\n<< /Type /Page /Parent 2 0 R "
                    f"/MediaBox [0 0 612 792] >>\nendobj\n")
    body = "".join(objs)
    out = f"%PDF-1.4\n{body}trailer\n<< /Root 1 0 R /Size {n + 3} >>\n%%EOF\n"
    Path(path).write_bytes(out.encode("ascii"))
