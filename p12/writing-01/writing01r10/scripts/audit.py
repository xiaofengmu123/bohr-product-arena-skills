#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit.py — 台账校验 → 稿件审计 → 结果合并（确定性，纯标准库）。

校验顺序刻意做成「先台账、再文献、后稿件、终章节」，与“写完再补标记”的做法相反：
  1) 台账：每条 claim 有唯一 id + locator + 逐字 quote，引用键格式合法；
  2) 文献：作者/年份/题名齐全，DOI 缺失写 unknown、疑似伪造给出告警；
  3) 稿件：[S:]/[C:] 全部可回溯，无悬空、无装饰性引用（定义未用 / 抽取未用）；
  4) 章节：按 draft-plan 检查必需章节、声明字段、图/表编号连续性；
  5) 一致性：同一 claim 的数值在台账与正文一致，同一 claim 多处理解的数值集合一致。
审计报告合并回 result.json：回填 sources / uncertainty / pending_human / runtime，
并按错误/缺口决定 status（complete | partial）。
"""
from __future__ import annotations

import json
import re
import time

import core

NUM_RE = re.compile(r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:%|‰)?")
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"']+")

DECL_HINTS = {
    "data_availability": ("data availability", "数据可得性", "数据可用性", "data availability statement"),
    "conflict_of_interest": ("conflict of interest", "competing interests", "利益冲突"),
    "author_contributions": ("author contributions", "作者贡献", "author contribution"),
    "funding": ("funding", "acknowledg", "资助"),
    "ethics": ("ethics", "伦理", "institutional review", "irb"),
}


def validate_ledger(ledger):
    errors, warnings = [], []
    claims = ledger.get("claims", []) if isinstance(ledger, dict) else []
    if not isinstance(claims, list) or not claims:
        errors.append("ledger.claims is empty; extract at least one fact before drafting")
        return errors, warnings
    seen = set()
    for i, c in enumerate(claims):
        tag = "claim[%d]" % i
        if not isinstance(c, dict):
            errors.append("%s is not an object" % tag)
            continue
        cid = c.get("id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append("%s missing id" % tag)
            continue
        if cid in seen:
            errors.append("duplicate claim id %r" % cid)
        seen.add(cid)
        if not isinstance(c.get("locator"), str) or not c["locator"].strip():
            errors.append("claim %r missing locator" % cid)
        if not isinstance(c.get("quote"), str) or not c["quote"].strip():
            errors.append("claim %r missing verbatim quote" % cid)
        ctype = c.get("type")
        if ctype not in ("number", "statement", "caption", "method", "sample", "conflict", "citation"):
            warnings.append("claim %r unknown type %r (use number/statement/caption/method/sample/conflict/citation)" % (cid, ctype))
        for ref in (c.get("citations") or []):
            if not isinstance(ref, str) or not ref.strip():
                errors.append("claim %r has empty citation key" % cid)
    return errors, warnings


def validate_bibliography(biblio):
    errors, warnings = [], []
    entries = biblio.get("entries", []) if isinstance(biblio, dict) else []
    if not isinstance(entries, list):
        errors.append("bibliography.entries is not a list")
        return errors, warnings
    keys = set()
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            errors.append("bibliography entry[%d] is not an object" % i)
            continue
        key = e.get("key")
        if not isinstance(key, str) or not key.strip():
            errors.append("bibliography entry[%d] missing key" % i)
            continue
        if key in keys:
            errors.append("duplicate bibliography key %r" % key)
        keys.add(key)
        for f in ("authors", "year", "title"):
            v = e.get(f)
            if not isinstance(v, str) or not v.strip():
                warnings.append("entry %r missing %s (write 'unknown' if not reported, do not invent)" % (key, f))
        doi = e.get("doi")
        if isinstance(doi, str) and doi.strip() and doi.strip().lower() != "unknown":
            if not DOI_RE.match(doi.strip()):
                warnings.append("entry %r has non-DOI value in doi field: %r" % (key, doi))
    return errors, warnings


def resolve_markers(draft, ledger, biblio):
    errors, warnings, notes = [], [], []
    s_ids = set(core.TAG_S.findall(draft))
    c_keys = set(core.TAG_C.findall(draft))
    claims = {c.get("id") for c in ledger.get("claims", []) if isinstance(c, dict) and c.get("id")}
    bib = {e.get("key") for e in biblio.get("entries", []) if isinstance(e, dict) and e.get("key")}
    for sid in sorted(s_ids):
        if sid not in claims:
            errors.append("dangling [S:%s]: no matching claim in ledger" % sid)
    for ck in sorted(c_keys):
        if ck not in bib:
            errors.append("dangling [C:%s]: no matching entry in bibliography" % ck)
    for ck in sorted(bib - c_keys):
        notes.append("bibliography [C:%s] defined but never cited in draft (remove it or cite it where supported)" % ck)
    for sid in sorted(claims - s_ids):
        notes.append("ledger claim [S:%s] not used in draft (confirm it belongs elsewhere or drop it)" % sid)
    stats = {"claims_used": len(s_ids), "citations_used": len(c_keys)}
    return errors, warnings, notes, stats


def section_present(draft, title):
    t = core.norm_ws(title).lower()
    if not t:
        return False
    for line in draft.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            body = stripped.lstrip("#").strip().lower()
            if t and (t in body or body in t):
                return True
    return False


def decl_present(draft, key):
    low = draft.lower()
    hints = DECL_HINTS.get(key, (key,))
    return any(h.lower() in low for h in hints)


def check_structure(draft, plan):
    errors, warnings = [], []
    for s in plan.get("sections", []):
        if not isinstance(s, dict):
            continue
        if not s.get("required", False):
            continue
        title = s.get("title") or s.get("id") or ""
        if not section_present(draft, title):
            errors.append("required section missing: %s" % (title or s.get("id")))
    for d in plan.get("declarations", []):
        if isinstance(d, str):
            name = d
        elif isinstance(d, dict):
            name = d.get("id") or d.get("name") or d.get("title")
        else:
            continue
        if name and not decl_present(draft, name):
            warnings.append("declaration field missing or not marked: %s (add it, or write [缺失] explicitly)" % name)
    return errors, warnings


def check_numbering(draft):
    errors, warnings = [], []
    figs = sorted({int(x) for x in re.findall(r"(?:figure|fig\.?|图)\s*(\d+)", draft, re.I)})
    tabs = sorted({int(x) for x in re.findall(r"(?:table|tab\.?|表)\s*(\d+)", draft, re.I)})
    for label, nums in (("figure", figs), ("table", tabs)):
        if not nums:
            continue
        missing = [n for n in range(1, max(nums) + 1) if n not in nums]
        if missing:
            warnings.append("%s numbering gap: referenced %s, missing %s" % (label, nums, missing))
    return errors, warnings


def check_claim_values(draft, ledger):
    warnings = []
    claims = {c.get("id"): c for c in ledger.get("claims", []) if isinstance(c, dict) and c.get("id")}
    for sid in sorted(set(core.TAG_S.findall(draft))):
        claim = claims.get(sid)
        if not claim:
            continue
        cnums = set(NUM_RE.findall(claim.get("text") or ""))
        if not cnums:
            continue
        rendered = set()
        for m in core.TAG_S.finditer(draft):
            if m.group(1) != sid:
                continue
            a = max(0, m.start() - 120)
            b = min(len(draft), m.end() + 120)
            rendered |= set(NUM_RE.findall(draft[a:b]))
        missing = cnums - rendered
        if missing:
            warnings.append("claim [S:%s] value(s) %s not found near its marker in draft; check the number was transcribed" % (sid, sorted(missing)))
    return warnings


def check_claim_consistency(draft):
    warnings = []
    occ = {}
    for m in core.TAG_S.finditer(draft):
        sid = m.group(1)
        a = max(0, m.start() - 80)
        b = min(len(draft), m.end() + 80)
        occ.setdefault(sid, []).append(tuple(NUM_RE.findall(draft[a:b])))
    for sid, num_sets in occ.items():
        if len(num_sets) > 1:
            base = set(num_sets[0])
            for ns in num_sets[1:]:
                if set(ns) != base:
                    warnings.append("claim [S:%s] renders different numeric tokens across sections (%s vs %s); reconcile abstract/results/methods" % (sid, " ".join(base), " ".join(ns)))
                    break
    return warnings


def collect_flags(draft):
    out = []
    for mk in core.FLAG_MARKERS:
        idx = draft.find(mk)
        while idx >= 0:
            ls = draft.rfind("\n", 0, idx) + 1
            le = draft.find("\n", idx)
            if le < 0:
                le = len(draft)
            out.append({"marker": mk, "context": core.norm_ws(draft[ls:le])[:220]})
            idx = draft.find(mk, idx + 1)
    return out


def run_audit(draft, ledger, biblio, plan):
    errors, warnings, notes = [], [], []
    e, w = validate_ledger(ledger)
    errors += e
    warnings += w
    e, w = validate_bibliography(biblio)
    errors += e
    warnings += w
    e, w, n, stats = resolve_markers(draft, ledger, biblio)
    errors += e
    warnings += w
    notes += n
    e, w = check_structure(draft, plan)
    errors += e
    warnings += w
    e, w = check_numbering(draft)
    errors += e
    warnings += w
    warnings += check_claim_values(draft, ledger)
    warnings += check_claim_consistency(draft)
    return {
        "errors": errors,
        "warnings": warnings,
        "notes": notes,
        "flags": collect_flags(draft),
        "stats": stats,
    }


def build_sources(ledger, biblio):
    out = []
    for c in ledger.get("claims", []):
        if not isinstance(c, dict):
            continue
        out.append({
            "claim_id": c.get("id"),
            "type": c.get("type"),
            "locator": c.get("locator"),
            "quote": c.get("quote"),
            "citations": c.get("citations", []),
            "section": c.get("section"),
            "status": c.get("status", "confirmed"),
        })
    for e in biblio.get("entries", []):
        if not isinstance(e, dict):
            continue
        out.append({
            "ref_id": e.get("key"),
            "source_locator": e.get("source_locator"),
            "authors": e.get("authors"),
            "year": e.get("year"),
            "title": e.get("title"),
            "journal": e.get("journal"),
            "volume": e.get("volume"),
            "issue": e.get("issue"),
            "pages": e.get("pages"),
            "doi": e.get("doi"),
        })
    return out


def unresolved(items):
    for it in items or []:
        if isinstance(it, dict):
            if not (it.get("resolved") or it.get("resolution") or it.get("handled")):
                return True
        else:
            return True
    return False


def compute_status(report, ledger, result):
    if report.get("errors"):
        return "partial"
    if not result.get("deliverable"):
        return "partial"
    if unresolved(ledger.get("gaps")) or unresolved(ledger.get("conflicts")):
        return "partial"
    return "complete"


def _dedup(items):
    seen, out = set(), []
    for it in items:
        key = json.dumps(it, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out


def merge_report(result, ledger, biblio, plan, report, started):
    result["sources"] = build_sources(ledger, biblio)
    unc = []
    for w in report.get("warnings", []):
        unc.append({"kind": "warning", "detail": w})
    for f in report.get("flags", []):
        unc.append({"kind": "flag", "marker": f["marker"], "context": f["context"]})
    for g in ledger.get("gaps", []):
        detail = g.get("note") or g.get("item") if isinstance(g, dict) else g
        unc.append({"kind": "gap", "detail": detail})
    for cf in ledger.get("conflicts", []):
        detail = cf.get("note") or cf.get("item") if isinstance(cf, dict) else cf
        unc.append({"kind": "conflict", "detail": detail})
    result["uncertainty"] = _dedup(unc)

    ph = list(result.get("pending_human", []))
    for n in report.get("notes", []):
        ph.append({"kind": "review", "detail": n})
    result["pending_human"] = _dedup(ph)

    result["status"] = compute_status(report, ledger, result)
    result["runtime"]["finished_at"] = core.now_iso()
    result["runtime"]["seconds"] = round(time.time() - started, 1)

    if result.get("fact_source_map") in (None, []):
        result["fact_source_map"] = build_sources(ledger, biblio)
    if result.get("version_limits") in (None, {}):
        result["version_limits"] = {
            "schemas": core.SCHEMA,
            "budget": {"model_requests": 64, "wall_seconds": 900, "tokens_per_response": 16384},
        }
    core.log_change(result, "audit", "merged audit; errors=%d warnings=%d notes=%d" % (
        len(report.get("errors", [])), len(report.get("warnings", [])), len(report.get("notes", []))))
    return result
