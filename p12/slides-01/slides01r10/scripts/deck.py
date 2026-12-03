#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deck.py — Deck IR, 契约发现, 证据校验, 版面预检（纯标准库）。

设计取舍（与「可选单次子命令工具」明显不同）：
1. 单一声明式中间表示 deck.json（schema=slides01.deck.v1）是渲染的唯一内容源；
   spine（叙事骨架）与 slides（页级展开）分离，先定主线再分页。
2. 版面预检在渲染 *之前* 完成，给出可执行的修版建议，而不是等溢出后补救。
3. 证据校验是数据驱动的：数字+单位逐字命中 quote，否则强制 numeric_inference，
   kind 区分「实验证据(figure/table/data/equation)」与「示意图(schematic)」。

本模块只读/写 JSON 与文本，不产生二进制产物；渲染在 render.py。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = "slides01.deck.v1"

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")
ROLE_VALUES = (
    "title", "agenda", "problem", "method", "result",
    "discussion", "conclusion", "acknowledgement",
)
EVIDENCE_KIND_VALUES = (
    "figure", "table", "data", "equation", "schematic", "text", "unknown",
)
FIDELITY_VALUES = ("verbatim", "paraphrase", "numeric_inference", "inference")
# 能直接支撑「结果」主张的证据类型；schematic/text 只能作辅助解释，不能冒充数据。
DATA_KINDS = frozenset({"figure", "table", "data", "equation"})
ROLE_ORDER = {r: i for i, r in enumerate(ROLE_VALUES)}

# 缺 output_contract 时的回退字段（与题面实际契约一致的最可能字段名）。
FALLBACK_CONTRACT = (
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
)

_SIZE_LIMIT_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限

_NUM_RE = re.compile(
    r"\d[\d,]*(?:\.\d+)?"
    r"(?:\s*(?:%|‰|°C|°F|K|ms|s|min|h|day|kg|g|mg|µg|ng|L|mL|µL|"
    r"nM|µM|mM|M|mol|Hz|kHz|MHz|GHz|V|mV|A|mA|W|J|N|Pa|kDa|Da|aa|bp|kb|Mb|Gb)\b)?",
    re.IGNORECASE,
)
_DIGIT_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


# --------------------------------------------------------------------------- #
# 文件读取 / 契约发现
# --------------------------------------------------------------------------- #

def read_json(path: Path) -> Tuple[Any, Optional[str]]:
    """utf-8-sig 优先、坏编码容错；返回 (obj, err)。"""
    try:
        raw = path.read_bytes()
    except OSError as e:
        return None, str(e)
    if len(raw) > _SIZE_LIMIT_BYTES:
        return None, f"file exceeds {_SIZE_LIMIT_BYTES} bytes"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, f"bad JSON: {e}"


def read_text(path: Path, limit: int = _SIZE_LIMIT_BYTES) -> Tuple[str, Optional[str]]:
    try:
        raw = path.read_bytes()
    except OSError as e:
        return "", str(e)
    if len(raw) > limit:
        return "", f"file exceeds {limit} bytes"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), None


def discover_contract(case: Any) -> Tuple[str, List[str], bool]:
    """返回 (case_id, contract_keys, degraded)。不假设字段名。"""
    if not isinstance(case, dict):
        return "unknown-case", list(FALLBACK_CONTRACT), True
    case_id = case.get("case_id") or case.get("caseId") or case.get("id") or "unknown-case"
    oc = case.get("output_contract")
    if isinstance(oc, dict):
        return str(case_id), list(oc.keys()), False
    if isinstance(oc, list):
        return str(case_id), [str(k) for k in oc], False
    return str(case_id), list(FALLBACK_CONTRACT), True


def _placeholder_for(spec: Any) -> Any:
    if isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        if "list" in t or "array" in t:
            return []
        if "object" in t or "dict" in t or "map" in t:
            return {}
        if "bool" in t:
            return False
        if "number" in t or "float" in t or "int" in t:
            return None
        if "string" in t or "text" in t or "path" in t:
            return ""
    return None


_KNOWN_INIT = {
    "case_id": lambda ctx: ctx["case_id"],
    "status": lambda ctx: ctx["status"],
    "editable_source": lambda ctx: "",
    "export_artifact": lambda ctx: "",
    "content_map": lambda ctx: [],
    "compliance_checks": lambda ctx: [],
    "exceptions": lambda ctx: [],
    "sources": lambda ctx: [],
}


def _set_envelope(result: Dict[str, Any], key: str, value: Any,
                  contract_keys: Optional[set] = None) -> None:
    """信封字段写入：契约键优先占据顶层，冲突时信封值进入 _envelope。"""
    reserved = set(contract_keys) if contract_keys is not None else set(result.keys())
    if key in reserved:
        result.setdefault("_envelope", {})[key] = value
    else:
        result[key] = value


def scaffold_result(case: Any, status: str = "partial") -> Dict[str, Any]:
    """立即落盘的一版合法 result 骨架：契约键全部占位 + 信封字段。"""
    if status not in STATUS_VALUES:
        status = "partial"
    case_id, keys, degraded = discover_contract(case)
    ctx = {"case_id": case_id, "status": status}
    result: Dict[str, Any] = {}
    for k in keys:
        if k in _KNOWN_INIT:
            result[k] = _KNOWN_INIT[k](ctx)
        else:
            spec = None
            oc = case.get("output_contract") if isinstance(case, dict) else None
            if isinstance(oc, dict) and k in oc:
                spec = oc[k]
            result[k] = _placeholder_for(spec)
    if "case_id" not in result:
        result["case_id"] = case_id
    contract_key_set = set(keys)
    for k, v in (
        ("status", status),
        ("sources", []),
        ("uncertainty", []),
        ("pending_human", []),
        ("change_log", []),
        ("errors", []),
        ("degradations", []),
        ("evidence_map", []),
        ("runtime", {"python": "stdlib", "schema": SCHEMA_VERSION, "seconds": None}),
        ("artifacts", {"editable_source": None, "export_artifact": None, "report": None}),
    ):
        _set_envelope(result, k, v, contract_keys=contract_key_set)
    if degraded:
        result.setdefault("degradations", []).append(
            "output_contract 缺失，使用回退字段名（editable_source/export_artifact/content_map/…）"
        )
    return result


def inventory_input(root: Path) -> List[Dict[str, Any]]:
    """扫描材料清单：分类、大小、可读性；超限/坏编码记 degradations 而非崩溃。"""
    items: List[Dict[str, Any]] = []
    if not root.is_dir():
        return items
    skip_dirs = {"output", "work"}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if any(seg in skip_dirs for seg in p.parts):
            continue
        rel = p.relative_to(root).as_posix()
        suffix = p.suffix.lower()
        size = p.stat().st_size
        kind = "other"
        if suffix == ".pdf":
            kind = "pdf"
        elif suffix in (".txt", ".md", ".json", ".csv"):
            kind = "text"
        elif suffix in (".pptx", ".ppt", ".key", ".odp"):
            kind = "template" if suffix in (".pptx", ".ppt", ".odp") else "template"
        elif suffix in (".png", ".jpg", ".jpeg", ".svg", ".tif", ".tiff"):
            kind = "image"
        item = {
            "path": rel, "kind": kind, "size": size,
            "oversize": size > _SIZE_LIMIT_BYTES, "degraded": "",
        }
        if kind in ("text", "json") and not item["oversize"]:
            text, err = read_text(p)
            if err:
                item["degraded"] = err
            else:
                item["preview"] = text[:400]
        items.append(item)
    return items


# --------------------------------------------------------------------------- #
# 证据溯源：数字/单位逐字命中
# --------------------------------------------------------------------------- #

def extract_number_tokens(text: str) -> List[Dict[str, str]]:
    """抽出 claim 中的「数字 + 紧随单位」片段，用于逐字命中检查。

    跳过无单位、无小数、单数位的裸数字（如 T1、Fig. 3、slide 2 中的标识号），
    避免把编号误判为测量值；测量值通常带单位、小数或 ≥2 位数。
    """
    toks = []
    for m in _NUM_RE.finditer(text or ""):
        span = m.group(0)
        dm = _DIGIT_RE.search(span)
        digits = dm.group(0) if dm else span
        unit = span[span.index(digits) + len(digits):].strip()
        if not unit and "." not in digits and len(digits) == 1:
            continue
        toks.append({"digits": digits, "unit": unit, "span": span})
    return toks


def _collapse(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def numeric_claim_supported(claim: str, quotes: List[str]) -> Tuple[bool, List[str]]:
    """claim 中每个数字必须逐字出现在至少一条 quote（空白折叠后）。"""
    claim_c = _collapse(claim)
    quote_c = [_collapse(q) for q in (quotes or []) if q]
    missing = []
    for tok in extract_number_tokens(claim):
        digits = tok["digits"]
        hit = any(digits in q for q in quote_c)
        if not hit:
            missing.append(tok["span"])
        elif tok["unit"] and not any(tok["unit"] in q for q in quote_c):
            # 数字命中但单位未命中 → 记录为需要复核的单位，不直接判死。
            missing.append(tok["span"] + " (unit unconfirmed)")
    return (not missing), missing


# --------------------------------------------------------------------------- #
# 校验：deck IR 与 result.json
# --------------------------------------------------------------------------- #

def _f(level: str, code: str, path: str, message: str) -> Dict[str, str]:
    return {"level": level, "code": code, "path": path, "message": message}


def validate_deck(deck: Any) -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []
    if not isinstance(deck, dict):
        return [_f("error", "deck.not_dict", "$", "deck.json 必须是对象")]
    if deck.get("schema") != SCHEMA_VERSION:
        findings.append(_f("error", "deck.schema", "$.schema",
                           f"schema 必须为 {SCHEMA_VERSION}"))
    slides = deck.get("slides")
    if not isinstance(slides, list):
        findings.append(_f("error", "deck.slides", "$.slides", "slides 必须是列表"))
        return findings
    if not slides:
        findings.append(_f("error", "deck.slides_empty", "$.slides", "slides 为空，无法成稿"))
        return findings

    # 全局证据扁平表：供 evidence_id 引用。
    flat = deck.get("evidence_flat")
    flat_by_id: Dict[str, Dict[str, Any]] = {}
    if isinstance(flat, list):
        for e in flat:
            if isinstance(e, dict) and e.get("id"):
                flat_by_id[str(e["id"])] = e

    seen_index: Dict[int, int] = {}
    roles_seen: List[str] = []
    for si, s in enumerate(slides):
        base = f"$.slides[{si}]"
        if not isinstance(s, dict):
            findings.append(_f("error", "slide.not_dict", base, "slide 必须是对象"))
            continue
        idx = s.get("index")
        if not isinstance(idx, int):
            findings.append(_f("error", "slide.index", base + ".index", "index 必须是整数"))
        elif idx in seen_index:
            findings.append(_f("error", "slide.dup_index", base + ".index",
                               f"index 重复：{idx}（第 {seen_index[idx]} 个与第 {si} 个）"))
        else:
            seen_index[idx] = si

        role = s.get("role", "")
        if role not in ROLE_VALUES:
            findings.append(_f("error", "slide.role", base + ".role",
                               f"role 必须在 {ROLE_VALUES} 内"))
        else:
            roles_seen.append(role)

        claim = s.get("claim")
        if not isinstance(claim, str) or not claim.strip():
            findings.append(_f("error", "slide.claim", base + ".claim", "claim 必须是非空字符串"))

        points = s.get("points")
        if points is not None and not isinstance(points, list):
            findings.append(_f("error", "slide.points", base + ".points", "points 必须是列表"))
        elif isinstance(points, list):
            if len(points) > 5:
                findings.append(_f("warning", "slide.too_many_points", base + ".points",
                                   f"要点 {len(points)} 条，超过 5 条上限，建议拆分页面"))

        title = s.get("title") or claim
        if isinstance(title, str) and len(title) > 40:
            findings.append(_f("warning", "slide.long_title", base + ".title",
                               f"标题 {len(title)} 字，可能换行/溢出"))

        evs = s.get("evidence")
        if not isinstance(evs, list) or not evs:
            findings.append(_f("error", "slide.no_evidence", base + ".evidence",
                               "每页至少一条 evidence"))
            evs = []
        has_data_kind = False
        all_quotes: List[str] = []
        for ei, ev in enumerate(evs):
            epath = f"{base}.evidence[{ei}]"
            if isinstance(ev, str):
                ref = flat_by_id.get(ev)
                if ref is None:
                    findings.append(_f("error", "evidence.bad_ref", epath,
                                       f"evidence_id {ev!r} 未在 evidence_flat 中定义"))
                    continue
                ev = ref
            if not isinstance(ev, dict):
                findings.append(_f("error", "evidence.not_dict", epath, "evidence 必须是对象"))
                continue
            for field in ("source_id", "locator", "quote"):
                v = ev.get(field)
                if not isinstance(v, str) or not v.strip():
                    findings.append(_f("error", "evidence.missing", epath + f".{field}",
                                       f"evidence 缺少非空 {field}"))
            kind = ev.get("kind", "unknown")
            if kind not in EVIDENCE_KIND_VALUES:
                findings.append(_f("error", "evidence.kind", epath + ".kind",
                                   f"kind 必须在 {EVIDENCE_KIND_VALUES} 内"))
            if kind in DATA_KINDS:
                has_data_kind = True
            fid = ev.get("fidelity", "inference")
            if fid not in FIDELITY_VALUES:
                findings.append(_f("error", "evidence.fidelity", epath + ".fidelity",
                                   f"fidelity 必须在 {FIDELITY_VALUES} 内"))
            if ev.get("source_conflict") and not ev.get("conflict_note"):
                findings.append(_f("warning", "evidence.conflict", epath,
                                   "source_conflict=true 但缺少 conflict_note，应说明冲突双方"))
            q = ev.get("quote")
            if isinstance(q, str):
                all_quotes.append(q)

        if role == "result" and not has_data_kind and evs:
            findings.append(_f("warning", "slide.result_no_data_kind", base,
                               "result 页证据无 figure/table/data/equation，疑似把示意图当数据"))

        numeric_inference = bool(s.get("numeric_inference"))
        if isinstance(claim, str) and all_quotes:
            ok, missing = numeric_claim_supported(claim, all_quotes)
            if not ok and not numeric_inference:
                findings.append(_f("error", "slide.numeric_unbacked", base + ".claim",
                                   f"claim 数字未逐字命中 quote：{missing}；如为推理请标 numeric_inference=true"))
            elif not ok:
                findings.append(_f("warning", "slide.numeric_inference", base + ".claim",
                                  f"数字标为推理：{missing}"))

    # spine 顺序：problem→method→result→discussion→conclusion，允许跳过，反向打 warning。
    spine = deck.get("spine")
    if isinstance(spine, list) and spine:
        order = [ROLE_ORDER.get(x.get("role"), -1) for x in spine if isinstance(x, dict)]
        order = [o for o in order if o >= 0]
        for a, b in zip(order, order[1:]):
            if b < a:
                findings.append(_f("warning", "spine.out_of_order", "$.spine",
                                   "叙事骨架角色顺序回退（如 result 出现在 method 前），请确认主线"))
                break

    # 页数预算（若有）。
    budget = deck.get("meta", {}).get("page_budget") if isinstance(deck.get("meta"), dict) else None
    if isinstance(budget, int) and budget > 0 and len(slides) > budget:
        findings.append(_f("warning", "deck.over_budget", "$.slides",
                           f"页数 {len(slides)} 超过预算 {budget}"))
    return findings


def validate_result(result: Dict[str, Any], contract_keys: List[str]) -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []
    missing = [k for k in contract_keys if k not in result]
    if missing:
        findings.append(_f("error", "result.missing_contract_keys", "$",
                           f"缺失契约键：{missing}"))
    if not result.get("case_id"):
        findings.append(_f("error", "result.case_id", "$.case_id", "case_id 缺失"))
    st = result.get("status")
    if st not in STATUS_VALUES:
        findings.append(_f("error", "result.status", "$.status",
                           f"status 必须在 {STATUS_VALUES} 内"))
    for k in ("sources", "uncertainty", "pending_human", "change_log"):
        if k in result and not isinstance(result.get(k), list):
            findings.append(_f("error", "result.envelope", f"$.{k}", f"{k} 必须是列表"))
    return findings


# --------------------------------------------------------------------------- #
# 版面预检（渲染前，估算并给可执行建议）
# --------------------------------------------------------------------------- #

def _text_width(s: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in s or "")


def preflight(deck: Dict[str, Any]) -> List[Dict[str, Any]]:
    """对每页做容量估算。容量参数是显式假设，输出标注为 estimate。"""
    out: List[Dict[str, Any]] = []
    for s in deck.get("slides") or []:
        warns: List[str] = []
        title = s.get("title") or s.get("claim") or ""
        if _text_width(title) > 76:
            warns.append("标题等效宽度 >76，预计换行；建议 ≤40 字或缩短标题")
        points = s.get("points") or []
        body_lines = 0
        for pt in points:
            if not isinstance(pt, str):
                continue
            if _text_width(pt) > 150:
                warns.append(f"要点过长（等效宽 {_text_width(pt)}）：{pt[:24]}…建议拆句")
            body_lines += max(1, -(-_text_width(pt) // 58))
        if body_lines > 7:
            warns.append(f"正文估算 {body_lines} 行，超过单页舒适区 7 行；建议分页或删点")
        out.append({
            "index": s.get("index"),
            "estimate": True,
            "assumptions": "16:9、正文 18pt、每行约 58 个拉丁字符宽度（CJK 按 2 计）",
            "estimated_lines": body_lines,
            "warnings": warns,
        })
    return out
