#!/usr/bin/env python3
"""core_impl.py — deterministic runtime core for the rubric-aligned deep-research skill.

Standard library only. This module contains no research content and no case-specific
answers; it discovers inputs, builds the result skeleton, merges the agent's payloads
deterministically, and validates that every rubric-critical field is present and
consistent. The model agent writes substantive content to /app/work and calls the
CLI in scripts/main.py; this module assembles and checks it.

Determinism contract: for identical files on disk and identical payloads, every
function here returns byte-identical outputs. No random seed is used, directories are
walked in sorted order, and JSON is written with ensure_ascii=False + indent=2.
"""

import json
import os
import re
import time

# ---------------------------------------------------------------------------
# Vocabulary and constants
# ---------------------------------------------------------------------------

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
ALLOWED_STATUS = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

JUDGMENTS = ("supports", "partial", "unsupported", "conflicts", "extraction_failed")
STRENGTHS = ("established", "inferred", "conjectural")
TASK_TYPES = ("synthesis", "screening", "trend", "proposal", "other")

# Contract keys under which the case may declare the fields result.json must echo.
CONTRACT_KEYS = ("output_contract", "output_schema", "result_schema", "outputContract")

TEXT_EXT = {
    ".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".xml", ".html",
    ".htm", ".tex", ".bib", ".yaml", ".yml", ".rst", ".log", ".ini", ".cfg",
    ".ipynb", ".nq", ".ttl",
}
BINARY_EXT = {
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp",
    ".svg", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".odt", ".ods",
    ".odp", ".zip", ".gz", ".tar", ".epub",
}
MAX_TEXT_BYTES = 2 * 1024 * 1024

BASE_KEYS = (
    "case_id", "status", "task_type", "research_question", "research_product",
    "decomposition", "search_plan", "tool_trace", "evidence_matrix", "uncertainty",
    "rubric_coverage", "sources", "change_log", "limitations", "errors",
    "degradations", "pending_human", "runtime_seconds",
)

SIX_POINTS = ("problem_decomposition", "search_coverage", "evidence_linkage",
              "conflict_evidence", "synthesis", "research_gap")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def epoch_now():
    return time.time()


def iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def ensure_dir(path):
    if path and not os.path.isdir(path):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass


def _norm(text):
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Input discovery and reading
# ---------------------------------------------------------------------------

def discover_input(input_dir):
    inv = {
        "exists": False,
        "input_dir": input_dir,
        "total_files": 0,
        "case_json": None,
        "task_md": None,
        "materials": [],
        "text_files": [],
        "binary_files": [],
        "unknown": [],
    }
    if not os.path.isdir(input_dir):
        return inv
    inv["exists"] = True
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        files.sort()
        for name in files:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, input_dir).replace(os.sep, "/")
            inv["total_files"] += 1
            base = name.lower()
            if base == "case.json":
                inv["case_json"] = path
            elif base == "task.md":
                inv["task_md"] = path
            ext = os.path.splitext(name)[1].lower()
            entry = {"rel": rel, "path": path, "ext": ext}
            if ext in TEXT_EXT:
                inv["text_files"].append(entry)
            elif ext in BINARY_EXT:
                inv["binary_files"].append(entry)
            else:
                inv["unknown"].append(entry)
            if base not in ("case.json", "task.md"):
                inv["materials"].append(entry)
    return inv


def load_text(path, limit=MAX_TEXT_BYTES):
    """Read a text file with encoding fallback. Returns (text, errors, degradations)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, ["cannot read %s: %s" % (path, exc)], []
    degradations = []
    if len(raw) > limit:
        raw = raw[:limit]
        degradations.append("file %s truncated at %d bytes" % (path, limit))
    text, used = None, None
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            used = enc
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("latin-1")
        used = "latin-1"
    if used != "utf-8-sig":
        degradations.append("file %s decoded with fallback encoding %s" % (path, used))
    return text, [], degradations


def load_json(path):
    text, errs, degs = load_text(path)
    if text is None:
        return None, errs, degs
    try:
        return json.loads(text), errs, degs
    except ValueError as exc:
        return None, errs + ["bad JSON in %s: %s" % (path, exc)], degs


def extract_case_id(obj):
    if not isinstance(obj, dict):
        return ""
    for key in ("case_id", "caseId", "id", "armiId"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if val is not None and not isinstance(val, (dict, list)):
            return str(val)
    return ""


# ---------------------------------------------------------------------------
# Output contract handling
# ---------------------------------------------------------------------------

def _default_for_type(type_name):
    t = str(type_name).lower()
    if t in ("list", "array", "[]"):
        return []
    if t in ("object", "dict", "map", "record", "{}"):
        return {}
    if t in ("bool", "boolean"):
        return None
    if t in ("int", "integer", "number", "float", "double", "numeric"):
        return None
    return None  # string / unknown -> null


def _default_for_schema(schema):
    if isinstance(schema, dict):
        if "default" in schema:
            return schema["default"]
        if "properties" in schema and isinstance(schema["properties"], dict):
            return {k: _default_for_schema(v) for k, v in schema["properties"].items()}
        if "items" in schema:
            return []
        type_name = schema.get("type")
        if isinstance(type_name, str):
            return _default_for_type(type_name)
        return None
    if isinstance(schema, list):
        return []
    if isinstance(schema, str):
        return _default_for_type(schema)
    return None


def build_contract(case_obj):
    """Return {field: default} for every field the case contract declares.

    Accepts output_contract / output_schema / result_schema / outputContract as a
    dict (field -> type/schema), a list of field names, or a list of {field: schema}.
    Every field is echoed verbatim into result.json; missing values default to
    null/[]/{} and are never renamed or dropped.
    """
    contract = {}
    if not isinstance(case_obj, dict):
        return contract
    for key in CONTRACT_KEYS:
        raw = case_obj.get(key)
        if isinstance(raw, dict):
            for field, schema in raw.items():
                if isinstance(field, str) and field:
                    contract.setdefault(field, _default_for_schema(schema))
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item:
                    contract.setdefault(item, None)
                elif isinstance(item, dict):
                    for field, schema in item.items():
                        if isinstance(field, str) and field:
                            contract.setdefault(field, _default_for_schema(schema))
    return contract


# ---------------------------------------------------------------------------
# Skeleton and merge
# ---------------------------------------------------------------------------

def _empty_research_product():
    return {
        "type": "synthesis",
        "question": None,
        "summary": None,
        "conclusions": [],
    }


def _empty_uncertainty():
    return {"conflicts": [], "biases": [], "gaps": [], "undetermined": []}


def _empty_rubric_coverage():
    return {
        "problem_decomposition": {"covered": False, "count": 0, "artifact": None, "note": ""},
        "search_coverage": {"covered": False, "count": 0, "artifact": None, "note": ""},
        "evidence_linkage": {"covered": False, "linked": 0, "total": 0, "note": ""},
        "conflict_evidence": {"covered": False, "count": 0, "note": ""},
        "synthesis": {"covered": False, "count": 0, "note": ""},
        "research_gap": {"covered": False, "count": 0, "note": ""},
    }


def new_skeleton(case_id, contract, note=""):
    result = {
        "case_id": case_id,
        "status": STATUS_PARTIAL,
        "task_type": "synthesis",
        "research_question": None,
        "research_product": _empty_research_product(),
        "decomposition": [],
        "search_plan": {"phases": [], "stop_rules": [], "dedup_rule": ""},
        "tool_trace": [],
        "evidence_matrix": [],
        "uncertainty": _empty_uncertainty(),
        "rubric_coverage": _empty_rubric_coverage(),
        "sources": [],
        "change_log": [{"ts": iso_now(), "action": "skeleton", "detail": note}],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime_seconds": 0.0,
    }
    for field, default in contract.items():
        result[field] = default
    return result


def _item_key(item):
    """Stable upsert key for a list entity: first present of id/source/item/path/name."""
    if not isinstance(item, dict):
        return None
    for key in ("id", "source", "item", "path", "name"):
        val = item.get(key)
        if isinstance(val, str) and val:
            return key + ":" + val
    return None


def _merge_lists(base, extra):
    """Append extra items; upsert items sharing a stable key (id, else source/item/...)."""
    out = list(base)
    index = {}
    for i, item in enumerate(out):
        key = _item_key(item)
        if key is not None:
            index[key] = i
    for item in extra:
        key = _item_key(item)
        if key is not None and key in index:
            out[index[key]] = item
        else:
            out.append(item)
    return out


def deep_merge(dst, src):
    """Deterministic deep merge: dicts recurse, entity lists upsert by id, scalars replace."""
    for key, value in src.items():
        if key in dst and isinstance(dst[key], dict) and isinstance(value, dict):
            deep_merge(dst[key], value)
        elif key in dst and isinstance(dst[key], list) and isinstance(value, list):
            dst[key] = _merge_lists(dst[key], value)
        else:
            dst[key] = value
    return dst


def write_json(path, obj):
    try:
        ensure_dir(os.path.dirname(path) or ".")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
        return []
    except OSError as exc:
        return ["write failed %s: %s" % (path, exc)]


# ---------------------------------------------------------------------------
# Evidence map and verbatim quote integrity
# ---------------------------------------------------------------------------

def _resolve_source(source, input_dir, work_dir):
    if not source:
        return None
    candidates = []
    for root in (input_dir, work_dir):
        if root and os.path.isdir(root):
            candidates.append(os.path.join(root, source.replace("/", os.sep)))
    base = os.path.basename(source.replace("\\", "/"))
    for root in (input_dir, work_dir):
        if not root or not os.path.isdir(root):
            continue
        for r, _d, files in os.walk(root):
            for name in files:
                if name == base:
                    candidates.append(os.path.join(r, name))
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return None


def _find_extracted(path, work_dir):
    """For a binary source, find extracted text (same stem + .txt/.md) under work_dir."""
    if not path or not work_dir or not os.path.isdir(work_dir):
        return []
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    out = []
    for r, _d, files in os.walk(work_dir):
        for name in files:
            low = name.lower()
            if low == stem + ".txt" or low == stem + ".md" or low.startswith(stem) and low.endswith((".txt", ".md")):
                out.append(os.path.join(r, name))
    out.sort()
    return out


def _quote_status(quote, source, input_dir, work_dir):
    """Check whether quote appears verbatim in the resolved material.

    Returns (status, verified, detail). status in:
      verified | mismatch | empty_quote | missing_source | not_verifiable
    """
    q = _norm(quote)
    if not q:
        return "empty_quote", False, "quote is empty"
    path = _resolve_source(source, input_dir, work_dir)
    if path is None:
        return "missing_source", False, "source %r not found under input/work" % (source,)
    ext = os.path.splitext(path)[1].lower()
    text_paths = []
    if ext in TEXT_EXT:
        text_paths.append(path)
    elif ext in BINARY_EXT:
        text_paths = _find_extracted(path, work_dir)
    if not text_paths:
        return "not_verifiable", False, "binary source %r has no extracted text layer" % (source,)
    for tp in text_paths:
        text, _errs, _degs = load_text(tp)
        if text is None:
            continue
        if q in _norm(text):
            return "verified", True, "quote found verbatim in %s" % (os.path.basename(tp),)
    return "mismatch", False, "quote not found verbatim in any resolved text for %r" % (source,)


def build_evidence_map(result, input_dir, work_dir=None):
    emap = {
        "case_id": result.get("case_id", ""),
        "quote_integrity": {
            "total": 0, "verified": 0, "mismatch": 0, "empty_quote": 0,
            "missing_source": 0, "not_verifiable": 0, "failed": [],
        },
        "evidence_index": [],
        "conclusion_index": [],
        "source_index": [],
    }
    evidence = result.get("evidence_matrix") or []
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        status, verified, detail = _quote_status(
            ev.get("quote"), ev.get("source"), input_dir, work_dir)
        emap["quote_integrity"]["total"] += 1
        emap["quote_integrity"][status] = emap["quote_integrity"].get(status, 0) + 1
        if status != "verified":
            emap["quote_integrity"]["failed"].append(ev.get("id", "<no-id>"))
        emap["evidence_index"].append({
            "id": ev.get("id"),
            "subquestion_ids": ev.get("subquestion_ids", ev.get("subquestion")),
            "source": ev.get("source"),
            "locator": ev.get("locator"),
            "quote": ev.get("quote"),
            "conclusion_ids": ev.get("conclusion_ids"),
            "integrity": status,
            "verified": verified,
            "detail": detail,
        })
    for con in (result.get("research_product") or {}).get("conclusions") or []:
        emap["conclusion_index"].append({
            "id": con.get("id"),
            "text": con.get("text"),
            "evidence_ids": con.get("evidence_ids"),
            "strength": con.get("strength"),
        })
    seen = set()
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        src = ev.get("source")
        if not src or src in seen:
            continue
        seen.add(src)
        path = _resolve_source(src, input_dir, work_dir)
        emap["source_index"].append({
            "source": src,
            "resolved": path,
            "extracted": _find_extracted(path, work_dir) if path else [],
        })
    return emap


# ---------------------------------------------------------------------------
# Validation (selfcheck) — each check maps to a scoring dimension
# ---------------------------------------------------------------------------

def _ok(checks, check_id, label, passed, detail=""):
    checks.append({"id": check_id, "label": label, "pass": bool(passed), "detail": detail})


def validate(result, contract=None, input_dir=None, work_dir=None):
    """Run the rubric-mapped checklist. Returns {passed, failures, warnings, checks,
    rubric_coverage}. Failures block a PASS; warnings do not."""
    checks, failures, warnings = [], [], []
    if not isinstance(result, dict):
        return {
            "passed": False,
            "failures": ["result is not a JSON object"],
            "warnings": [],
            "checks": [{"id": "V0", "label": "result.json parses as object", "pass": False,
                       "detail": "not a dict"}],
            "rubric_coverage": {},
        }

    # V0 parseability (result already loaded by caller)
    _ok(checks, "V0", "result.json parses as object", True)

    # V1 case_id
    cid = result.get("case_id")
    _ok(checks, "V1", "case_id present", isinstance(cid, str), repr(cid))

    # V2 status
    st = result.get("status")
    _ok(checks, "V2", "status in allowed vocabulary", st in ALLOWED_STATUS, repr(st))
    if st not in ALLOWED_STATUS:
        failures.append("invalid status %r" % (st,))

    # V3 contract fields echoed
    missing_contract = []
    for field in (contract or {}):
        if field not in result:
            missing_contract.append(field)
    _ok(checks, "V3", "all output_contract fields echoed",
        not missing_contract,
        ("missing: " + ", ".join(missing_contract)) if missing_contract else "ok")
    if missing_contract:
        failures.append("contract fields missing: %s" % ", ".join(missing_contract))

    # V4 decomposition >= 2 subquestions with resolved dependencies
    decomp = result.get("decomposition") or []
    dep_ok = True
    ids = {d.get("id") for d in decomp if isinstance(d, dict)}
    for d in decomp:
        if not isinstance(d, dict):
            dep_ok = False
            continue
        if not d.get("question"):
            dep_ok = False
        for dep in (d.get("depends_on") or []):
            if dep not in ids:
                dep_ok = False
    _ok(checks, "V4", "decomposition: >=2 subquestions, dependencies resolved",
        len(decomp) >= 2 and dep_ok,
        "%d subquestions" % len(decomp))
    if len(decomp) < 2:
        failures.append("decomposition has <2 subquestions")

    # V5 search_plan: ordered phases, stop conditions, no duplicate scope
    plan = result.get("search_plan") or {}
    phases = plan.get("phases") or []
    orders = []
    scopes = set()
    plan_ok = bool(phases) and all(isinstance(p, dict) and p.get("stop_condition") for p in phases)
    for p in phases:
        if isinstance(p, dict):
            orders.append(p.get("order"))
            scope = (p.get("source_scope"), p.get("query"))
            if scope in scopes:
                plan_ok = False
            scopes.add(scope)
    orders_ok = all(isinstance(o, (int, float)) for o in orders) and orders == sorted(orders)
    _ok(checks, "V5", "search_plan: ordered phases, stop conditions, no duplicate scope",
        plan_ok and orders_ok, "%d phases" % len(phases))
    if not plan_ok or not orders_ok:
        failures.append("search_plan invalid (ordering/stop-condition/dedup)")

    # V6 tool_trace records params + result
    trace = result.get("tool_trace") or []
    trace_ok = all(isinstance(t, dict) and t.get("tool") and "params" in t
                   and "result_summary" in t and t.get("status") for t in trace)
    _ok(checks, "V6", "tool_trace: each step has tool/params/result_summary/status",
        trace_ok, "%d steps" % len(trace))

    # V7 every conclusion links to evidence
    evidence = result.get("evidence_matrix") or []
    ev_ids = {e.get("id") for e in evidence if isinstance(e, dict)}
    conclusions = (result.get("research_product") or {}).get("conclusions") or []
    unlinked = []
    for c in conclusions:
        links = c.get("evidence_ids") or []
        if not links or any(eid not in ev_ids for eid in links):
            unlinked.append(c.get("id", "<no-id>"))
    _ok(checks, "V7", "every conclusion links to evidence matrix",
        not unlinked and bool(conclusions),
        "%d conclusions" % len(conclusions))
    if unlinked:
        failures.append("conclusions with missing/unknown evidence: %s" % ", ".join(map(str, unlinked)))

    # V8 every evidence row has locator + verbatim quote
    bad_ev = []
    for e in evidence:
        if not isinstance(e, dict):
            bad_ev.append("<non-dict>")
            continue
        loc = e.get("locator") or {}
        if not (isinstance(loc, dict) and loc.get("unit_type") and loc.get("unit_id")):
            bad_ev.append(e.get("id", "<no-id>"))
        elif not _norm(e.get("quote")):
            bad_ev.append(e.get("id", "<no-id>"))
    _ok(checks, "V8", "evidence rows have locator + verbatim quote",
        not bad_ev, "%d evidence rows" % len(evidence))
    if bad_ev:
        failures.append("evidence rows missing locator/quote: %s" % ", ".join(map(str, bad_ev)))

    # V9 quote integrity
    emap = build_evidence_map(result, input_dir, work_dir) if (input_dir and work_dir) else None
    qi = emap["quote_integrity"] if emap else {}
    mismatch = (emap or {}).get("quote_integrity", {}).get("mismatch", 0)
    if emap is not None:
        _ok(checks, "V9", "verbatim quote integrity (verified/mismatch honest)",
            mismatch == 0,
            "verified=%d mismatch=%d not_verifiable=%d" % (
                qi.get("verified", 0), mismatch, qi.get("not_verifiable", 0)))
        if mismatch:
            failures.append("quote mismatch for: %s" % ", ".join(map(str, qi.get("failed", []))))
    else:
        _ok(checks, "V9", "verbatim quote integrity", None, "not checked (no input/work dir)")

    # V10 conflicts side-by-side
    conflicts = (result.get("uncertainty") or {}).get("conflicts") or []
    conf_ok = all(isinstance(c, dict) and c.get("source_a") and c.get("source_b")
                  and c.get("issue") and c.get("resolution") for c in conflicts)
    _ok(checks, "V10", "conflicts listed side-by-side with source_a/b/issue/resolution",
        conf_ok, "%d conflicts" % len(conflicts))
    if not conf_ok:
        failures.append("conflict entries incomplete (need source_a/source_b/issue/resolution)")

    # V11 gaps/pending_human are specific (have basis)
    gaps = (result.get("uncertainty") or {}).get("gaps") or []
    ph = result.get("pending_human") or []
    gap_ok = all(isinstance(g, dict) and g.get("description") and g.get("basis") for g in gaps)
    ph_ok = all(isinstance(p, dict) and p.get("item") and p.get("reason") for p in ph)
    _ok(checks, "V11", "gaps/pending_human specific with basis",
        gap_ok and ph_ok, "%d gaps, %d pending" % (len(gaps), len(ph)))
    if not gap_ok or not ph_ok:
        failures.append("gaps or pending_human lack specific basis")

    # V12 bookkeeping fields
    book_ok = ("sources" in result and "change_log" in result
               and isinstance(result.get("runtime_seconds"), (int, float)))
    _ok(checks, "V12", "sources/change_log/runtime_seconds present", book_ok)
    if not book_ok:
        failures.append("bookkeeping fields missing")

    # V13 rubric coverage complete
    rc = result.get("rubric_coverage") or {}
    rc_ok = all(isinstance(rc.get(k), dict) for k in SIX_POINTS)
    _ok(checks, "V13", "rubric_coverage maps all six key points", rc_ok,
        "missing: %s" % ", ".join(k for k in SIX_POINTS if not isinstance(rc.get(k), dict)))
    if not rc_ok:
        failures.append("rubric_coverage incomplete")

    passed = not failures
    return {
        "passed": passed,
        "failures": failures,
        "warnings": warnings,
        "checks": checks,
        "rubric_coverage": _live_rubric_coverage(result),
    }


def _live_rubric_coverage(result):
    """Compute six-key-point coverage directly from result content."""
    decomp = result.get("decomposition") or []
    plan = result.get("search_plan") or {}
    phases = plan.get("phases") or []
    evidence = result.get("evidence_matrix") or []
    ev_ids = {e.get("id") for e in evidence if isinstance(e, dict)}
    conclusions = (result.get("research_product") or {}).get("conclusions") or []
    linked = sum(1 for c in conclusions if c.get("evidence_ids")
                 and all(eid in ev_ids for eid in c["evidence_ids"]))
    conflicts = (result.get("uncertainty") or {}).get("conflicts") or []
    gaps = (result.get("uncertainty") or {}).get("gaps") or []
    ph = result.get("pending_human") or []
    rp = result.get("research_product") or {}
    return {
        "problem_decomposition": {"covered": len(decomp) >= 2, "count": len(decomp)},
        "search_coverage": {"covered": bool(phases), "count": len(phases)},
        "evidence_linkage": {"covered": bool(conclusions) and linked == len(conclusions),
                             "linked": linked, "total": len(conclusions)},
        "conflict_evidence": {"covered": bool(conflicts), "count": len(conflicts)},
        "synthesis": {"covered": bool(rp.get("summary")) and bool(conclusions),
                      "count": len(conclusions)},
        "research_gap": {"covered": bool(gaps) or bool(ph), "count": len(gaps) + len(ph)},
    }
