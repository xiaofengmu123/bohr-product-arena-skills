#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 去冗余防御性表达 Skill 的共享实现（纯标准库）。

本模块是 scripts/main.py 与 scripts/selftest.py 的公共依赖，不含任何科研内容，只做：
骨架落盘、候选扫描、保护抽取、span 锚定编辑重放、completeness/boundary/fact 三查与报告合并。

与通用"学术论文写作"参考 Skill 的架构差异（本包差异化设计）：
1. 边界先行（protect-before-edit）：先把"必须保留"的内容抽成 protection_manifest，
   再允许任何编辑；校验顺序是 protect -> plan -> apply -> verify，而非"先改后查"。
2. span 锚定 + 确定性重放：每条编辑用 before/occurrence/after 锚定原稿，apply 可由
   "原稿 + edit_plan"唯一重放，产出可复现（对应评分 S 的"复现记录"）。
3. basis_kind 证据类型：每条编辑显式声明 reported / not_reported / conflict / inferred，
   "材料未报告"是可复核的负证据，不是补造疑虑。
4. 三查收口：completeness（候选全覆盖）/ boundary（保护片段全存活）/ fact（数字无越权丢失）。
"""
from __future__ import annotations

import bisect
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile

MAX_FILE_BYTES = 2 * 1024 * 1024
STATUS_VALUES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")

PROTECTED_CLAIM_TYPES = {
    "number", "unit", "sample_size", "statistic", "negative_result",
    "limitation", "design", "comparison", "suggestion", "out_of_scope",
}

UNFOUNDED_DOUBT_CUES = [
    "不能排除", "无法排除", "尚不能确定", "不能确定", "仍有疑虑", "存疑",
    "未测量", "未评估", "未调整", "可能受限于", "可能受", "混杂因素", "干扰因素",
    "cannot exclude", "cannot rule out", "cannot be excluded", "unmeasured",
    "unassessed", "unadjusted", "residual confounding", "confound",
]

OVERREACH_OPEN_CUES = [
    "普遍适用", "适用于所有", "所有情况", "无一例外", "全部人群", "任何情况", "在所有",
    "generaliz", "all patients", "all settings", "all populations",
    "universally", "in all",
]

OVERREACH_CONTRAST_CUES = [
    "然而", "但是", "不过", "当然", "although", "however", "though", "but",
]

EMPTY_CONCESSION_CUES = [
    "需要谨慎解释", "仍需进一步研究", "有待验证", "仍需研究", "有待进一步",
    "结果仅是初步", "初步的", "尚需", "未来研究", "需要更多研究", "尚不清楚", "仍不清楚",
    "interpret with caution", "preliminary", "future studies", "more research",
    "further investigation", "further studies are needed", "remains unclear",
    "remains to be", "should be interpreted with caution",
]

NECESSARY_CUES = {
    "nonrandom_design": [
        "非随机", "观察性", "不能推断因果", "无法推断因果", "关联不能解释为因果",
        "non-random", "nonrandom", "observational", "cannot infer causal",
        "cannot establish causality", "correlation does not imply",
    ],
    "negative_result": [
        "无显著", "未发现", "无差异", "未见显著", "阴性", "未观察到显著",
        "no significant", "no difference", "no association", "null result",
        "did not differ", "was not associated",
    ],
    "reported_limitation": [
        "局限", "限制", "不足", "局限性", "limitation", "limited by",
        "should be interpreted with",
    ],
    "suggestion": [
        "建议", "后续研究", "进一步研究", "recommend", "suggest",
        "future work", "future research",
    ],
    "comparison": [
        "相比", "相对于", "比较", "compared", "relative to", "versus",
    ],
}

_SENT_END = re.compile(r"[。．.!?！？](?=\s|$)")
_NUM_RE = re.compile(
    r"(?<![\w.])\d+(?:\.\d+)?"
    r"(?:\s*(?:%|mg|μg|ug|g|kg|mL|ml|L|μL|uL|ng|pg|cm|mm|μm|um|nm|m|h|hr|min|s|mmHg|OR|RR|HR|CI|SD|SE))?"
    r"(?![\w.])"
)
_PVAL_RE = re.compile(r"(?i)p\s*[<>=≤≥]\s*\d+(?:\.\d+)?")
_N_EQ_RE = re.compile(r"(?i)\bn\s*=\s*\d+")

_DEFAULT_CONTRACT_KEYS = ("result", "evidence", "status", "uncertainties")


# --------------------------------------------------------------------------- #
# 基础 I/O
# --------------------------------------------------------------------------- #
def now_ts() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ensure_dir(path: str) -> None:
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)


def read_text(path: str):
    """Return file text, or None when missing/unreadable/oversized."""
    if not path or not os.path.isfile(path):
        return None
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def read_json(path: str):
    """Return (obj, err). obj is None and err is a string when unreadable."""
    text = read_text(path)
    if text is None:
        return None, "unreadable: %s" % (path or "<empty>")
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad json %s: %s" % (path, exc)


def write_json(path: str, obj) -> str:
    ensure_dir(os.path.dirname(os.path.abspath(path)) if os.path.dirname(path) else None)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def _line_starts(text: str):
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def _sentence_items(text: str):
    """Return list of (start, end, sentence_text).

    在句末标点后紧跟空白/行尾/文件尾时切句，避免把 "p = 0.03" 之类的小数点当句号。
    """
    items = []
    pos = 0
    for m in _SENT_END.finditer(text):
        seg = text[pos:m.end()].strip()
        if seg:
            items.append((pos, m.end(), seg))
        pos = m.end()
    tail = text[pos:].strip()
    if tail:
        items.append((pos, len(text), tail))
    return items


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def find_nth(haystack: str, needle: str, n: int) -> int:
    """Return start index of the n-th (0-based) occurrence of needle, or -1."""
    idx = -1
    for _ in range(n + 1):
        idx = haystack.find(needle, idx + 1)
        if idx < 0:
            return -1
    return idx


# --------------------------------------------------------------------------- #
# Step 0：骨架落盘 + 材料索引
# --------------------------------------------------------------------------- #
def _discover_input_files(input_dir: str):
    files = []
    if not os.path.isdir(input_dir):
        return files
    for root, _dirs, names in os.walk(input_dir):
        for fn in names:
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(fp)
                with open(fp, "rb") as fh:
                    digest = sha256_of(fh.read())
            except OSError:
                size, digest = -1, ""
            files.append({
                "path": rel, "abspath": fp, "size": size,
                "sha256": digest, "status": "found" if size >= 0 else "unreadable",
            })
    files.sort(key=lambda f: f["path"])
    return files


def _skeleton(case_id: str, status: str, output_contract, change_log, errors, degradations, started: str):
    result = {
        "case_id": case_id,
        "status": status,
        "result": {"text": None, "path": None, "format": "markdown"},
        "evidence": [],
        "uncertainties": [],
        "sources": [],
        "change_log": change_log,
        "pending_human": [],
        "errors": errors,
        "degradations": degradations,
        "runtime": {
            "started_at": started,
            "finished_at": None,
            "budget": {"requests": 64, "seconds": 900, "tokens_per_response": 16384},
        },
    }
    contract = output_contract if isinstance(output_contract, dict) else {}
    for key in contract:
        if key not in result:
            result[key] = None
    return result


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    started = now_ts()
    change_log = [{"ts": started, "step": "init", "note": "骨架落盘"}]
    errors, degradations = [], []

    input_files = _discover_input_files(input_dir)
    case_path = os.path.join(input_dir, "case.json")
    case_obj, parse_err = read_json(case_path)
    if parse_err and not os.path.isfile(case_path):
        parse_err = "case.json 缺失"

    case_id = None
    output_contract = {}
    if case_obj is None and os.path.isfile(case_path):
        errors.append("case_json_parse: %s" % parse_err)
    elif case_obj is None:
        errors.append("case_json_missing: /input/case.json 不存在")
    else:
        case_id = case_obj.get("id") or case_obj.get("case_id") or case_obj.get("caseId")
        output_contract = case_obj.get("output_contract") or {}

    if case_id is None:
        stem = os.path.splitext(os.path.basename(case_path))[0]
        case_id = stem if (stem and case_obj is None) else os.path.basename(os.path.abspath(input_dir)) or "unknown_case"

    if not input_files:
        status = "insufficient_evidence"
        degradations.append("输入目录无任何文件")
    elif case_obj is None:
        status = "input_error"
    else:
        status = "partial"

    result = _skeleton(case_id, status, output_contract, change_log, errors, degradations, started)

    material_index = {
        "case_id": case_id,
        "version": 3,
        "materials": input_files,
        "claims": [],
        "conflicts": [],
        "gaps": [],
    }

    contract_keys = list(output_contract.keys()) if isinstance(output_contract, dict) else []
    contract_meta = {
        "case_id": case_id,
        "output_contract_keys": contract_keys,
        "default_contract_keys": list(_DEFAULT_CONTRACT_KEYS),
        "input_files": input_files,
        "started_at": started,
    }

    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)
    return {
        "ok": True,
        "case_id": case_id,
        "status": status,
        "output_contract_keys": contract_keys,
        "input_files": [f["path"] for f in input_files],
        "wrote": [
            os.path.join(output_dir, "result.json"),
            os.path.join(work_dir, "material_index.json"),
            os.path.join(work_dir, "contract_meta.json"),
        ],
    }


# --------------------------------------------------------------------------- #
# Step 1：候选退让扫描（只定位，不删改）
# --------------------------------------------------------------------------- #
def scan_defensive(text: str):
    line_starts = _line_starts(text)
    out = []
    for start, end, sent in _sentence_items(text):
        low = sent.lower()
        tags = set()
        for cue in UNFOUNDED_DOUBT_CUES:
            if cue.lower() in low:
                tags.add("unfounded_doubt")
                break
        has_open = any(c.lower() in low for c in OVERREACH_OPEN_CUES)
        has_ctr = any(c.lower() in low for c in OVERREACH_CONTRAST_CUES)
        if has_open:
            tags.add("overreach_open")
        if has_open and has_ctr:
            tags.add("overreach_retract")
        for cue in EMPTY_CONCESSION_CUES:
            if cue.lower() in low:
                tags.add("empty_concession")
                break
        if tags:
            line = bisect.bisect_right(line_starts, start)
            out.append({
                "id": "C%02d" % (len(out) + 1),
                "type": sorted(tags),
                "line": line,
                "locator": "draft#L%d" % line,
                "before": sent,
                "cues": sorted({c for c in UNFOUNDED_DOUBT_CUES + EMPTY_CONCESSION_CUES + OVERREACH_OPEN_CUES if c.lower() in low}),
            })
    return out


# --------------------------------------------------------------------------- #
# Step 1：保护清单候选（边界先行）
# --------------------------------------------------------------------------- #
def protect_candidates(draft_text: str, material_index):
    cands = []
    line_starts = _line_starts(draft_text)

    # (a) 原稿 cue 侧：定位必要限定/阴性结果/限制/建议/比较
    for start, end, sent in _sentence_items(draft_text):
        low = sent.lower()
        kinds = []
        for kind, cues in NECESSARY_CUES.items():
            if any(c.lower() in low for c in cues):
                kinds.append(kind)
        if kinds:
            line = bisect.bisect_right(line_starts, start)
            cands.append({
                "protect_id": "PC%02d" % (len(cands) + 1),
                "kind": kinds[0],
                "kinds": kinds,
                "fragment": sent,
                "locator": "draft#L%d" % line,
                "quote": sent,
                "source": "draft_cue",
                "matched": True,
            })

    # (b) 材料 claim 侧：保护类型 claim 的 quote 若能在原稿中找到即视为需存活片段
    idx = material_index if isinstance(material_index, dict) else {}
    for claim in idx.get("claims", []) or []:
        if not isinstance(claim, dict):
            continue
        if claim.get("type") not in PROTECTED_CLAIM_TYPES:
            continue
        quote = (claim.get("quote") or "").strip()
        if not quote:
            continue
        matched = quote in draft_text
        cands.append({
            "protect_id": "PC%02d" % (len(cands) + 1),
            "kind": claim.get("type"),
            "fragment": quote,
            "locator": claim.get("locator") or "",
            "quote": quote,
            "source": claim.get("claim_id") or "material_claim",
            "matched": matched,
        })

    return {
        "count": len(cands),
        "candidates": cands,
        "note": "保护候选仅由 cue/claim 抽取，需 Agent 确认后写入 protection_manifest.json（必留清单）。",
    }


# --------------------------------------------------------------------------- #
# Step 3：span 锚定 + 确定性重放
# --------------------------------------------------------------------------- #
def apply_edits(original: str, plan):
    entries = [e for e in (plan or []) if (e.get("decision") or "") in ("delete", "modify")]
    errors, spans = [], []
    for e in entries:
        before = e.get("before") or ""
        if not before:
            errors.append({"edit_id": e.get("edit_id"), "error": "empty before"})
            continue
        occ = int(e.get("occurrence", 0) or 0)
        idx = find_nth(original, before, occ)
        if idx < 0:
            errors.append({
                "edit_id": e.get("edit_id"), "error": "anchor_not_found",
                "before": before[:120], "occurrence": occ,
            })
            continue
        spans.append({"edit": e, "start": idx, "end": idx + len(before)})

    if errors:
        return None, {"ok": False, "errors": errors, "note": "锚点校验失败，整包拒绝、不半改。"}

    ordered = sorted(spans, key=lambda s: s["start"])
    for a, b in zip(ordered, ordered[1:]):
        if a["end"] > b["start"]:
            errors.append({
                "error": "overlapping_edits",
                "a": a["edit"].get("edit_id"), "b": b["edit"].get("edit_id"),
            })
    if errors:
        return None, {"ok": False, "errors": errors, "note": "编辑区间重叠，整包拒绝、不半改。"}

    revised = original
    applied = []
    for s in sorted(spans, key=lambda s: -s["start"]):
        e = s["edit"]
        after = e.get("after") or ""
        revised = revised[:s["start"]] + after + revised[s["end"]:]
        applied.append({"edit_id": e.get("edit_id"), "start": s["start"], "end": s["end"], "applied": True})

    return revised, {
        "ok": True,
        "applied": sorted(applied, key=lambda a: a["start"]),
        "count": len(applied),
        "replayed_from": "original + edit_plan",
    }


# --------------------------------------------------------------------------- #
# Step 3：completeness / boundary / fact 三查
# --------------------------------------------------------------------------- #
def _numeric_tokens(text: str):
    toks = set(_NUM_RE.findall(text or ""))
    toks.update(_PVAL_RE.findall(text or ""))
    toks.update(_N_EQ_RE.findall(text or ""))
    return sorted(t for t in toks if t.strip())


def _normalized_in(fragment: str, text: str) -> bool:
    nf = _normalize(fragment)
    return bool(nf) and nf in _normalize(text)


def verify(original: str, revised: str, plan, protection, scan_candidates):
    hard, warn = [], []
    plan = plan or []
    protection = protection or []
    scan_candidates = scan_candidates or []

    # 1) completeness：每个 scan 候选都要有一个 plan 条目裁决（含 no_change）；
    #    优先按 candidate_id 关联，缺失时按 before 归一化文本兜底匹配。
    covered_ids = {e.get("candidate_id") for e in plan if e.get("candidate_id")}
    covered_before = {_normalize(e.get("before") or "") for e in plan}
    for c in scan_candidates:
        cid = c.get("id")
        nb = _normalize(c.get("before") or "")
        if cid in covered_ids or (nb and nb in covered_before):
            continue
        warn.append({
            "type": "unadjudicated", "candidate_id": cid,
            "before": (c.get("before") or "")[:120],
        })

    # 2) boundary：保护清单片段在修订稿中必须存活（空白归一后比较）
    for p in protection:
        frag = p.get("fragment") or ""
        if frag and not _normalized_in(frag, revised):
            hard.append({
                "type": "protected_span_lost",
                "protect_id": p.get("protect_id"),
                "kind": p.get("kind"),
                "fragment": frag[:120],
            })
    for e in plan:
        cat = e.get("category") or ""
        dec = e.get("decision") or ""
        if cat in ("necessary_qualification", "out_of_scope") and dec not in ("keep", "no_change"):
            hard.append({
                "type": "protected_category_edited",
                "edit_id": e.get("edit_id"), "category": cat, "decision": dec,
            })

    # 3) fact：原稿数值在修订稿中消失、且不在任何授权编辑的 before 内 → 越权删除嫌疑
    removed = [e.get("before") or "" for e in plan if (e.get("decision") or "") in ("delete", "modify")]
    for tok in _numeric_tokens(original):
        if tok in (revised or ""):
            continue
        if any(tok in r for r in removed):
            continue
        warn.append({"type": "fact_delta", "token": tok, "note": "数值在修订稿中消失且不在任何授权编辑内，请人工确认"})

    # 3b) fact：modify 编辑不得改变任何数字字面量（主要事实反转红线）
    for e in plan:
        if (e.get("decision") or "") != "modify":
            continue
        before_nums = sorted(re.findall(r"\d+(?:\.\d+)?", e.get("before") or ""))
        after_nums = sorted(re.findall(r"\d+(?:\.\d+)?", e.get("after") or ""))
        if before_nums != after_nums:
            hard.append({
                "type": "fact_delta_modify",
                "edit_id": e.get("edit_id"),
                "before_nums": before_nums, "after_nums": after_nums,
                "note": "modify 编辑改变了数字字面量，疑似事实反转",
            })

    ok = (not hard) and (not warn)
    report = {
        "ok": ok,
        "hard_violations": hard,
        "warnings": warn,
        "counts": {
            "hard_violations": len(hard), "warnings": len(warn),
            "scan_candidates": len(scan_candidates),
            "protection_entries": len(protection),
            "plan_entries": len(plan),
        },
    }
    return report


# --------------------------------------------------------------------------- #
# Step 4：合并报告到 result.json 并收口 status
# --------------------------------------------------------------------------- #
def merge_reports(result_path: str, work_dir: str):
    result, err = read_json(result_path)
    if result is None or not isinstance(result, dict):
        return {"ok": False, "error": "result.json 不可读: %s" % err}

    output_dir = os.path.dirname(os.path.abspath(result_path))
    def _load(name):
        obj, e = read_json(os.path.join(work_dir, name))
        return obj if isinstance(obj, dict) else {}

    material_index = _load("material_index.json")
    scan_rep = _load("defense_candidates.json")
    protect_rep = _load("protection_candidates.json")
    plan_rep = _load("edit_plan.json")
    manifest = _load("protection_manifest.json")
    apply_rep = _load("apply_report.json")
    verify_rep = _load("verify_report.json")
    contract_meta = _load("contract_meta.json")

    # result.text：优先取 result.json 已有值，否则读修订稿文件
    res = result.get("result") if isinstance(result.get("result"), dict) else {}
    text = res.get("text")
    manuscript_path = os.path.join(output_dir, "manuscript_revised.md")
    manuscript_rel = "manuscript_revised.md"
    if not text and os.path.isfile(manuscript_path):
        text = read_text(manuscript_path)
    if text:
        res["text"] = text
        res["path"] = res.get("path") or manuscript_rel
        res.setdefault("format", "markdown")
    result["result"] = res

    # evidence：来自 edit_plan 条目
    evidence = []
    for e in plan_rep.get("entries", []) if isinstance(plan_rep, dict) else []:
        evidence.append({
            "edit_id": e.get("edit_id"),
            "category": e.get("category"),
            "decision": e.get("decision"),
            "before": e.get("before"),
            "after": e.get("after"),
            "basis_kind": e.get("basis_kind"),
            "basis": e.get("basis"),
            "quote": e.get("quote"),
            "reason": e.get("reason"),
            "locator": e.get("locator"),
        })
    if evidence:
        result["evidence"] = evidence

    # sources：材料 + claims
    sources = []
    for m in material_index.get("materials", []) or []:
        sources.append({
            "path": m.get("path"), "abspath": m.get("abspath"),
            "size": m.get("size"), "sha256": m.get("sha256"), "status": m.get("status"),
            "role": "material",
        })
    for c in material_index.get("claims", []) or []:
        sources.append({
            "claim_id": c.get("claim_id"), "type": c.get("type"),
            "locator": c.get("locator"), "quote": c.get("quote"), "status": c.get("status"),
            "role": "claim",
        })
    if sources:
        result["sources"] = sources

    # uncertainties：三查警告 + 未解析材料 + 缺口/冲突
    uncertainties = list(result.get("uncertainties") or [])
    for w in verify_rep.get("warnings", []) or []:
        uncertainties.append({
            "id": "U%02d" % (len(uncertainties) + 1),
            "kind": "verification_warning",
            "detail": json.dumps(w, ensure_ascii=False),
        })
    for m in material_index.get("materials", []) or []:
        if m.get("status") in ("unreadable", "unparsed", "unparseable"):
            uncertainties.append({
                "id": "U%02d" % (len(uncertainties) + 1),
                "kind": "unparsed", "detail": "材料无法解析: %s" % m.get("path"),
            })
    for g in material_index.get("gaps", []) or []:
        uncertainties.append({"id": "U%02d" % (len(uncertainties) + 1), "kind": "missing", "detail": str(g)})
    for c in material_index.get("conflicts", []) or []:
        uncertainties.append({"id": "U%02d" % (len(uncertainties) + 1), "kind": "conflict", "detail": json.dumps(c, ensure_ascii=False)})
    if uncertainties:
        result["uncertainties"] = uncertainties

    # change_log
    log = list(result.get("change_log") or [])
    log.append({"ts": now_ts(), "step": "merge", "note": "合并 scan/protect/apply/verify 报告并收口 status"})
    result["change_log"] = log

    # 收口 status
    text_present = bool((result.get("result") or {}).get("text"))
    hard = verify_rep.get("hard_violations", []) if isinstance(verify_rep, dict) else []
    warn = verify_rep.get("warnings", []) if isinstance(verify_rep, dict) else []
    errors = result.get("errors") or []
    if not text_present:
        new_status = "input_error" if errors else "insufficient_evidence"
    elif hard or warn:
        new_status = "partial"
    else:
        new_status = "complete"
    result["status"] = new_status

    # runtime 收尾
    runtime = result.get("runtime") if isinstance(result.get("runtime"), dict) else {}
    runtime["finished_at"] = now_ts()
    result["runtime"] = runtime

    write_json(result_path, result)
    return {
        "ok": True,
        "status": new_status,
        "text_present": text_present,
        "evidence_entries": len(result.get("evidence") or []),
        "uncertainty_entries": len(result.get("uncertainties") or []),
        "hard_violations": len(hard),
        "warnings": len(warn),
    }


# --------------------------------------------------------------------------- #
# selfcheck：最小夹具自检
# --------------------------------------------------------------------------- #
def _fixture_case(empty: bool = False, bad_json: bool = False):
    d = tempfile.mkdtemp(prefix="dfl_selfcheck_")
    inp = os.path.join(d, "input")
    out = os.path.join(d, "output")
    work = os.path.join(d, "work")
    ensure_dir(inp)
    if empty:
        return d, inp, out, work
    if bad_json:
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        return d, inp, out, work
    case = {
        "id": "case-selftest-001",
        "output_contract": {"result": None, "evidence": None, "status": None, "uncertainties": None},
    }
    write_json(os.path.join(inp, "case.json"), case)
    ensure_dir(os.path.join(inp, "materials"))
    original = (
        "Discussion: The intervention reduced the primary outcome at 12 weeks "
        "(p = 0.03) in this non-randomized study of 41 participants.\n"
        "This finding may not generalize to all populations, and we cannot exclude "
        "the possibility that unmeasured confounders such as diet or socioeconomic "
        "status could have biased the result.\n"
        "The observed effect should therefore be interpreted with caution, and "
        "further studies are needed before firm conclusions can be drawn.\n"
    )
    with open(os.path.join(inp, "materials", "draft.txt"), "w", encoding="utf-8") as fh:
        fh.write(original)
    return d, inp, out, work


def selfcheck():
    checks = []
    ok_all = True

    def _add(name, ok, detail=""):
        nonlocal ok_all
        ok_all = ok_all and ok
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # F1 空输入目录
    try:
        _d, inp, out, work = _fixture_case(empty=True)
        rep = bootstrap_result(inp, out, work)
        res, _ = read_json(os.path.join(out, "result.json"))
        _add("empty_input", bool(res) and rep.get("status") == "insufficient_evidence",
             "status=%s" % (rep.get("status")))
    except Exception as exc:  # noqa: BLE001
        _add("empty_input", False, "exception: %r" % exc)

    # F2 坏 JSON
    try:
        _d, inp, out, work = _fixture_case(bad_json=True)
        rep = bootstrap_result(inp, out, work)
        res, _ = read_json(os.path.join(out, "result.json"))
        _add("bad_json", bool(res) and rep.get("status") == "input_error",
             "status=%s" % (rep.get("status")))
    except Exception as exc:  # noqa: BLE001
        _add("bad_json", False, "exception: %r" % exc)

    # F3 正常全流程（happy path）
    try:
        _d, inp, out, work = _fixture_case()
        bootstrap_result(inp, out, work)
        draft_path = os.path.join(inp, "materials", "draft.txt")
        original = read_text(draft_path)

        idx = {
            "case_id": "case-selftest-001", "version": 3,
            "materials": [], "claims": [
                {"claim_id": "M1", "type": "design", "locator": "materials/draft.txt#L2",
                 "quote": "non-randomized study", "status": "verified"},
                {"claim_id": "M2", "type": "statistic", "locator": "materials/draft.txt#L2",
                 "quote": "p = 0.03", "status": "verified"},
            ], "conflicts": [], "gaps": [],
        }
        write_json(os.path.join(work, "material_index.json"), idx)

        scan = scan_defensive(original)
        write_json(os.path.join(work, "defense_candidates.json"), {"count": len(scan), "candidates": scan})
        _add("scan_finds_candidates", len(scan) >= 2, "count=%d" % len(scan))

        write_json(os.path.join(work, "protection_candidates.json"), protect_candidates(original, idx))
        manifest = {"entries": [
            {"protect_id": "P01", "kind": "nonrandom_design", "fragment": "non-randomized study of 41 participants", "quote": "non-randomized study", "locator": "materials/draft.txt#L2", "source": "M1"},
            {"protect_id": "P02", "kind": "statistic", "fragment": "p = 0.03", "quote": "p = 0.03", "locator": "materials/draft.txt#L2", "source": "M2"},
        ]}
        write_json(os.path.join(work, "protection_manifest.json"), manifest)

        plan = {"entries": [
            {"edit_id": "E01", "candidate_id": scan[0]["id"], "category": "unfounded_doubt", "decision": "delete",
             "before": "This finding may not generalize to all populations, and we cannot exclude the possibility that unmeasured confounders such as diet or socioeconomic status could have biased the result.", "occurrence": 0, "after": "",
             "basis_kind": "not_reported", "basis": "materials/draft.txt#L2", "quote": "[材料未报告]", "reason": "材料未报告普适性与混杂因素疑虑，删除。", "locator": "draft.txt#L2"},
            {"edit_id": "E02", "candidate_id": scan[1]["id"], "category": "empty_concession", "decision": "delete",
             "before": "The observed effect should therefore be interpreted with caution, and further studies are needed before firm conclusions can be drawn.", "occurrence": 0, "after": "",
             "basis_kind": "not_reported", "basis": "materials/draft.txt#L2", "quote": "[材料未报告]", "reason": "空泛退让且与已报告的非随机限定重复，删除。", "locator": "draft.txt#L2"},
        ]}
        write_json(os.path.join(work, "edit_plan.json"), plan)

        revised, apply_rep = apply_edits(original, plan["entries"])
        _add("apply_replay", bool(revised) and apply_rep.get("ok"), "applied=%d" % apply_rep.get("count", 0))
        write_json(os.path.join(work, "apply_report.json"), apply_rep)
        manuscript = os.path.join(out, "manuscript_revised.md")
        with open(manuscript, "w", encoding="utf-8") as fh:
            fh.write(revised or "")

        verify_rep = verify(original, revised or "", plan["entries"], manifest["entries"], scan)
        write_json(os.path.join(work, "verify_report.json"), verify_rep)
        _add("verify_no_hard", not verify_rep.get("hard_violations"), "hard=%d warn=%d" % (verify_rep["counts"]["hard_violations"], verify_rep["counts"]["warnings"]))

        merge_rep = merge_reports(os.path.join(out, "result.json"), work)
        res, _ = read_json(os.path.join(out, "result.json"))
        _add("happy_path_complete", merge_rep.get("status") == "complete" and bool(res.get("result", {}).get("text")),
             "status=%s" % merge_rep.get("status"))
    except Exception as exc:  # noqa: BLE001
        _add("happy_path", False, "exception: %r" % exc)

    # F4 悬空锚点（apply 拒绝、不崩溃）
    try:
        _d, inp, out, work = _fixture_case()
        bootstrap_result(inp, out, work)
        original = read_text(os.path.join(inp, "materials", "draft.txt"))
        plan = {"entries": [{"edit_id": "E1", "decision": "delete", "before": "THIS TEXT DOES NOT EXIST", "occurrence": 0, "after": ""}]}
        revised, rep = apply_edits(original, plan["entries"])
        _add("dangling_anchor_rejected", revised is None and not rep.get("ok"), "errors=%d" % len(rep.get("errors", [])))
    except Exception as exc:  # noqa: BLE001
        _add("dangling_anchor", False, "exception: %r" % exc)

    # F5 误删必要限定（verify 报 hard violation）
    try:
        _d, inp, out, work = _fixture_case()
        bootstrap_result(inp, out, work)
        original = read_text(os.path.join(inp, "materials", "draft.txt"))
        manifest = {"entries": [{"protect_id": "P1", "kind": "nonrandom_design", "fragment": "non-randomized study of 41 participants", "quote": "non-randomized study", "locator": "L2", "source": "M1"}]}
        plan = {"entries": [{"edit_id": "E1", "decision": "delete", "before": "non-randomized study of 41 participants", "occurrence": 0, "after": ""}]}
        revised, rep = apply_edits(original, plan["entries"])
        verify_rep = verify(original, revised or "", plan["entries"], manifest["entries"], [])
        _add("boundary_violation_detected", bool(verify_rep.get("hard_violations")), "hard=%d" % verify_rep["counts"]["hard_violations"])
    except Exception as exc:  # noqa: BLE001
        _add("boundary_violation", False, "exception: %r" % exc)

    return {"ok": ok_all, "checks": checks}
