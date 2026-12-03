#!/usr/bin/env python3
"""core_impl.py — deterministic runtime helpers for the deep-research skill.

Standard library only. Every function is side-effect-light and returns
(errors, degradations) instead of raising, so the harness process never dies
on malformed input. This module is imported by scripts/main.py and
scripts/selftest.py; it never depends on the current working directory.
"""

import datetime
import json
import os
import re
import time

# --- Status vocabulary (honest, graded) -------------------------------------
STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
VALID_STATUSES = {
    STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR,
}

# --- Text ingestion policy ---------------------------------------------------
MAX_FILE_BYTES = 2 * 1024 * 1024           # per-file cap; larger files truncated
TEXT_ENCODINGS = ("utf-8-sig", "gb18030", "latin-1")

# Contract keys that may carry the required output schema inside case.json.
CONTRACT_KEYS = ("output_contract", "output_schema", "result_schema", "outputContract")

# Top-level result keys that conventionally hold lists.
COLLECTION_FIELDS = {
    "conclusions", "evidence_matrix", "sources", "conflicts", "biases", "gaps",
    "undetermined", "pending_human", "change_log", "limitations", "errors",
    "degradations", "tool_calls", "search_steps", "evidence_cards",
}

TEXT_EXTS = {
    ".md", ".txt", ".csv", ".json", ".jsonl", ".xml", ".html", ".htm",
    ".tex", ".bib", ".tsv", ".yaml", ".yml", ".rst", ".log",
}
OFFICE_EXTS = {".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls", ".odt", ".ods"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".tif", ".tiff", ".bmp"}

# Budget model (also embedded in SKILL.md so the model and the ledger agree).
TOTAL_BUDGET_S = 900
TOTAL_REQUESTS = 64
PHASE_PLAN = [
    {"phase": "P0", "label": "skeleton",   "window_s": 180,  "requests": 4,
     "goal": "drop a valid partial result.json + run_state.json"},
    {"phase": "P1", "label": "decompose",  "window_s": 540,  "requests": 8,
     "goal": "subquestions with dependency edges + ordered search plan"},
    {"phase": "P2", "label": "evidence",   "window_s": 1380, "requests": 32,
     "goal": "search/fetch/parse/tabulate; append locator+quote evidence cards"},
    {"phase": "P3", "label": "synthesize", "window_s": 900,  "requests": 10,
     "goal": "conclusions, conflicts, gaps; merge payload into result.json"},
    {"phase": "P4", "label": "finalize",   "window_s": 600,  "requests": 6,
     "goal": "finalize + selfcheck; repair remaining validation errors"},
]
RESERVE_REQUESTS = TOTAL_REQUESTS - sum(p["requests"] for p in PHASE_PLAN)  # 4


# --- Time --------------------------------------------------------------------
def epoch_now():
    return time.time()


def iso_now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# --- Filesystem helpers ------------------------------------------------------
def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
    return path


def norm_ws(text):
    """Collapse whitespace so quotes match across line-wrapped PDF text."""
    return re.sub(r"\s+", " ", text or "").strip()


def read_text(path):
    """Read a file as text with encoding fallback. Returns (text, errors, degradations)."""
    errors, degradations = [], []
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", ["cannot stat %s: %s" % (path, exc)], []
    if size > MAX_FILE_BYTES:
        degradations.append("truncated >%d bytes: %s" % (MAX_FILE_BYTES, path))
        size = MAX_FILE_BYTES
    with open(path, "rb") as fh:
        raw = fh.read(size)
    for enc in TEXT_ENCODINGS:
        try:
            return raw.decode(enc), errors, degradations
        except (UnicodeDecodeError, LookupError):
            continue
    errors.append("undecodable text: %s" % path)
    return "", errors, degradations


def load_json(path):
    if not os.path.isfile(path):
        return None, ["missing JSON file: %s" % path], []
    text, errors, degradations = read_text(path)
    if not text:
        return None, errors + ["empty/unreadable text: %s" % path], degradations
    try:
        return json.loads(text), errors, degradations
    except (ValueError, TypeError) as exc:
        return None, errors + ["bad JSON %s: %s" % (path, exc)], degradations


def load_jsonl(path):
    """Load newline-delimited JSON objects. Returns (list, errors)."""
    out, errors = [], []
    if not os.path.isfile(path):
        return out, ["missing JSONL: %s" % path]
    text, errs, _ = read_text(path)
    errors.extend(errs)
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError as exc:
            errors.append("line %d bad JSON: %s" % (i, exc))
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out, errors


def write_json(path, obj):
    ensure_dir(os.path.dirname(path) or ".")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        return []
    except (OSError, TypeError, ValueError) as exc:
        return ["write failed %s: %s" % (path, exc)]


def write_text(path, text):
    ensure_dir(os.path.dirname(path) or ".")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return []
    except OSError as exc:
        return ["write failed %s: %s" % (path, exc)]


# --- Input discovery ---------------------------------------------------------
def _kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return "pdf"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in OFFICE_EXTS:
        return "office"
    if ext in TEXT_EXTS:
        return "text"
    return "other"


def discover_input(input_dir):
    """Scan the input tree; never assume fixed filenames or layouts."""
    inv = {
        "exists": False, "total_files": 0, "case_json": None, "task_md": None,
        "materials": [], "text_files": [], "errors": [],
    }
    if not os.path.isdir(input_dir):
        return inv
    inv["exists"] = True
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in sorted(files):
            if name.startswith("."):
                continue
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
            except OSError as exc:
                inv["errors"].append("stat failed %s: %s" % (full, exc))
                continue
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            item = {"path": rel, "kind": _kind(name), "size": size}
            inv["total_files"] += 1
            if name.lower() == "case.json":
                inv["case_json"] = full
            elif name.lower() == "task.md":
                inv["task_md"] = full
            else:
                inv["materials"].append(item)
                if item["kind"] == "text":
                    inv["text_files"].append(item)
    return inv


# --- case.json / contract ----------------------------------------------------
def extract_case_id(obj):
    if not isinstance(obj, dict):
        return ""
    for key in ("case_id", "caseId", "id", "armiId"):
        val = obj.get(key)
        if isinstance(val, (str, int, float)):
            return str(val)
        if isinstance(val, dict) and isinstance(val.get("value"), (str, int, float)):
            return str(val["value"])
    return ""


def _default_for(val):
    """Echo only empty shapes / scalars; never copy example content."""
    if val is None:
        return None
    if val == []:
        return []
    if val == {}:
        return {}
    if isinstance(val, (str, int, float, bool)):
        return val
    return None


def build_contract(case_obj):
    """Collect every top-level field the case asks for, with its default shape."""
    contract = {}
    if not isinstance(case_obj, dict):
        return contract
    for key in CONTRACT_KEYS:
        val = case_obj.get(key)
        if isinstance(val, dict):
            for fk, fv in val.items():
                contract.setdefault(fk, _default_for(fv))
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    contract.setdefault(item, _default_for(None))
                elif isinstance(item, dict):
                    name = item.get("name") or item.get("field") or item.get("key")
                    if isinstance(name, str):
                        contract.setdefault(name, _default_for(item.get("default")))
        elif isinstance(val, str) and val.strip():
            contract.setdefault(val.strip(), _default_for(None))
    return contract


# --- Skeleton & merge --------------------------------------------------------
def new_skeleton(case_id, contract, note=""):
    result = {
        "case_id": case_id or "",
        "status": STATUS_PARTIAL,
        "research_product": {
            "type": "synthesis",
            "question": "",
            "summary": "",
            "conclusions": [],
        },
        "evidence_matrix": [],
        "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
        "sources": [],
        "pending_human": [],
        "change_log": [],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "runtime_seconds": 0,
    }
    for field in sorted(contract or {}):
        if field not in result:
            result[field] = contract.get(field)
    result["change_log"].append({
        "ts": iso_now(), "action": "skeleton", "detail": note or "initial skeleton",
    })
    return result


def deep_merge(dst, src):
    """Recursive merge; lists in src replace lists in dst (payload is authoritative)."""
    for key, val in src.items():
        if isinstance(val, dict) and isinstance(dst.get(key), dict):
            deep_merge(dst[key], val)
        else:
            dst[key] = val
    return dst


# --- Evidence map + quote verification ---------------------------------------
def _resolve_source(source, input_dir, work_dir):
    """Find candidate text paths for a material reference.

    Binary/PDF/office files are never decoded directly (garbage text would
    cause false positives); only their cached extracted text is eligible.
    """
    candidates = []
    if not source:
        return candidates
    ext = os.path.splitext(source)[1].lower()
    if ext in TEXT_EXTS:
        direct = os.path.join(input_dir, source.replace("/", os.sep))
        if os.path.isfile(direct):
            candidates.append(direct)
    if work_dir:
        cache = os.path.join(work_dir, "materials_cache")
        stem = os.path.splitext(os.path.basename(source))[0]
        for name in (stem + ".txt", stem + ".md", os.path.basename(source)):
            cand = os.path.join(cache, name)
            if os.path.isfile(cand):
                candidates.append(cand)
    return candidates


def _quote_status(row, input_dir, work_dir, text_cache):
    quote = norm_ws(row.get("quote") or "")
    if not quote:
        return "unverifiable"  # no quote supplied, nothing to check
    candidates = _resolve_source(row.get("source") or "", input_dir, work_dir)
    if not candidates:
        return "unverifiable"  # no readable text for this source
    any_text = False
    for cand in candidates:
        if cand not in text_cache:
            text, _, _ = read_text(cand)
            text_cache[cand] = norm_ws(text)
        if text_cache[cand]:
            any_text = True
            if quote in text_cache[cand]:
                return "verified"
    # Only a miss against real text is a failure; no text at all is unverifiable.
    return "failed" if any_text else "unverifiable"


def build_evidence_map(result, input_dir, work_dir):
    matrix = result.get("evidence_matrix") or []
    emap = {
        "evidence_count": len(matrix),
        "conclusion_index": {},
        "subquestion_index": {},
        "source_index": {},
        "quote_integrity": {},
        "failed": [],
        "generated_at": iso_now(),
    }
    text_cache = {}
    for row in matrix:
        if not isinstance(row, dict):
            continue
        eid = row.get("id") or "E?"
        sq = row.get("subquestion") or ""
        src = row.get("source") or ""
        for cid in (row.get("conclusion_ids") or []):
            emap["conclusion_index"].setdefault(cid, []).append(eid)
        emap["subquestion_index"].setdefault(sq, []).append(eid)
        emap["source_index"].setdefault(src, []).append(eid)
        status = _quote_status(row, input_dir, work_dir, text_cache)
        emap["quote_integrity"][eid] = status
        if status == "failed":
            emap["failed"].append(eid)
    return emap


# --- Validation --------------------------------------------------------------
GENERIC_GAP_PHRASES = (
    "尚存争议", "需要进一步研究", "有待研究", "未来研究", "需要更多研究",
    "further research", "more research is needed", "unknown",
)


def _looks_generic_gap(text):
    t = norm_ws(text).lower()
    return any(p.lower() in t for p in GENERIC_GAP_PHRASES)


def validate_result(result, input_dir, work_dir):
    """Return {problems, checklist} used by the selfcheck subcommand."""
    problems, checklist = [], {}
    if not isinstance(result, dict):
        return {"problems": ["result.json is not a JSON object"], "checklist": checklist}

    checklist["case_id"] = bool(result.get("case_id"))
    if not checklist["case_id"]:
        problems.append("case_id is empty")

    checklist["status_valid"] = result.get("status") in VALID_STATUSES
    if not checklist["status_valid"]:
        problems.append("invalid status %r" % (result.get("status"),))

    rp = result.get("research_product") or {}
    conclusions = rp.get("conclusions") if isinstance(rp, dict) else []
    matrix = result.get("evidence_matrix") or []
    checklist["conclusions"] = bool(conclusions)
    checklist["evidence_matrix"] = bool(matrix)
    if not checklist["conclusions"]:
        problems.append("research_product.conclusions is empty")
    if not checklist["evidence_matrix"]:
        problems.append("evidence_matrix is empty")

    ev_ids = {r.get("id") for r in matrix if isinstance(r, dict) and r.get("id")}
    checklist["conclusion_backrefs"] = True
    for c in conclusions:
        if not isinstance(c, dict):
            continue
        for eid in (c.get("evidence_ids") or []):
            if eid not in ev_ids:
                checklist["conclusion_backrefs"] = False
                problems.append("conclusion %s references missing evidence %s" % (c.get("id"), eid))

    checklist["evidence_fields"] = True
    for row in matrix:
        if not isinstance(row, dict):
            continue
        loc = row.get("locator")
        loc_ok = isinstance(loc, dict) and loc.get("unit_type") and loc.get("unit_id")
        if not (row.get("id") and row.get("subquestion") and row.get("source")
                and loc_ok and norm_ws(row.get("quote"))):
            checklist["evidence_fields"] = False
            problems.append("evidence %s missing id/subquestion/source/locator/quote" % (row.get("id"),))
            break

    checklist["quote_integrity"] = True
    emap = build_evidence_map(result, input_dir, work_dir)
    unverifiable = []
    for eid, status in emap["quote_integrity"].items():
        if status == "failed":
            checklist["quote_integrity"] = False
            problems.append("quote failed verbatim check: %s" % eid)
        elif status == "unverifiable":
            unverifiable.append(eid)
    checklist["quote_unverifiable"] = unverifiable

    un = result.get("uncertainty") or {}
    conflicts = un.get("conflicts") or []
    checklist["conflicts_structured"] = all(
        isinstance(c, dict) and c.get("source_a") and c.get("source_b") and c.get("issue")
        for c in conflicts
    ) if conflicts else True
    if not checklist["conflicts_structured"]:
        problems.append("one or more conflicts lack source_a/source_b/issue")

    gaps = un.get("gaps") or []
    pending = result.get("pending_human") or []
    checklist["gaps_specific"] = not (
        gaps and all(_looks_generic_gap(g) for g in gaps if isinstance(g, str))
    )
    if not checklist["gaps_specific"]:
        problems.append("gaps are only generic boilerplate")

    contract_fields = []
    state, _, _ = load_json(os.path.join(work_dir, "run_state.json"))
    if isinstance(state, dict) and isinstance(state.get("contract"), dict):
        contract_fields = list(state["contract"].keys())
    checklist["contract_echoed"] = all(f in result for f in contract_fields)
    if not checklist["contract_echoed"]:
        problems.append("contract fields missing from result: %s"
                        % [f for f in contract_fields if f not in result])

    checklist["artifact_files"] = _artifact_checks(work_dir, result.get("case_id") or "")
    return {"problems": problems, "checklist": checklist}


def _artifact_checks(work_dir, case_id):
    out = {}
    for name, label in (("decomposition.md", "decomposition"),
                        ("search_plan.md", "search_plan")):
        path = os.path.join(work_dir, name)
        out[label] = os.path.isfile(path) and os.path.getsize(path) > 0
    return out


# --- Report assembly ----------------------------------------------------------
def build_report(result, emap):
    lines = []
    rp = result.get("research_product") or {}
    lines.append("# Research report: %s" % (result.get("case_id") or "(no case id)"))
    lines.append("")
    lines.append("- status: %s" % result.get("status"))
    lines.append("- product type: %s" % rp.get("type", ""))
    lines.append("- runtime_seconds: %s" % result.get("runtime_seconds"))
    lines.append("")
    lines.append("## Question")
    lines.append("")
    lines.append(str(rp.get("question") or "(not set)"))
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(str(rp.get("summary") or "(not set)"))
    lines.append("")
    lines.append("## Conclusions")
    lines.append("")
    for c in rp.get("conclusions") or []:
        ev = ", ".join(str(x) for x in (c.get("evidence_ids") or []))
        lines.append("- **[%s]** (%s) %s — evidence: %s" % (
            c.get("id", "?"), c.get("strength", "?"), c.get("text", ""), ev))
    lines.append("")
    lines.append("## Uncertainty")
    lines.append("")
    un = result.get("uncertainty") or {}
    for c in un.get("conflicts") or []:
        lines.append("- conflict: %s" % json.dumps(c, ensure_ascii=False))
    for b in un.get("biases") or []:
        lines.append("- bias: %s" % b)
    for g in un.get("gaps") or []:
        lines.append("- gap: %s" % g)
    for u in un.get("undetermined") or []:
        lines.append("- undetermined: %s" % u)
    lines.append("")
    lines.append("## Sources")
    lines.append("")
    for s in result.get("sources") or []:
        lines.append("- %s" % json.dumps(s, ensure_ascii=False))
    lines.append("")
    lines.append("## Pending human / gaps")
    lines.append("")
    for p in result.get("pending_human") or []:
        lines.append("- %s" % p)
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    for l in result.get("limitations") or []:
        lines.append("- %s" % l)
    lines.append("")
    lines.append("## Quote integrity")
    lines.append("")
    for eid, status in (emap.get("quote_integrity") or {}).items():
        lines.append("- %s: %s" % (eid, status))
    return "\n".join(lines) + "\n"


def assemble_matrix_from_cards(result, work_dir):
    """If evidence_matrix is still empty, rebuild it from evidence_cards.jsonl."""
    if result.get("evidence_matrix"):
        return []
    path = os.path.join(work_dir, "evidence_cards.jsonl")
    cards, errors = load_jsonl(path)
    good = [c for c in cards if isinstance(c, dict) and c.get("id") and c.get("quote")]
    if good:
        result["evidence_matrix"] = good
    return errors
