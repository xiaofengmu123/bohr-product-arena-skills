#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core implementation for the literature-knowledge-graph Skill.

Pure Python standard library. Imported by `main.py` (CLI) and `selftest.py`.
The module owns: tolerant input discovery, JSON/JSONL reading with encoding
fallbacks, draft validation, verbatim evidence trace-back, artifact export,
and final `result.json` assembly. It never raises on bad input; problems are
returned as structured errors/warnings so the orchestrator can always write a
valid partial result.

Design note (evidence-first variant): every node, edge, alignment and query is
treated as a *claim*. During `assemble`, each claim is resolved against the
paragraph text and an `evidence_map` entry is emitted with
`locator + verbatim quote + resolved char offset + role + strength`. This is
the single source of truth used to check "查得到、回得去".
"""

import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

# ---------------------------------------------------------------------------
# Constants / controlled vocabularies
# ---------------------------------------------------------------------------

ENTITY_TYPES = {"researcher", "material", "method", "task", "metric", "conclusion"}
RELATIONS = {"uses", "compares", "outperforms", "supports", "contradicts", "other"}
ALIGNMENT_DECISIONS = {"merge", "keep_separate", "unresolved"}
FINAL_STATUSES = {"ok", "partial", "insufficient_evidence", "input_error"}
EVIDENCE_STRENGTHS = {"direct", "cited", "inferred"}
SPEAKERS = {"author_self", "cited_other"}
EVIDENCE_ROLES = {"direct", "context", "definition"}

DEFAULT_CONTRACT_KEYS = ["graph", "alignments", "queries", "evidence_map", "summary"]
LISTISH_KEYS = {
    "nodes", "edges", "queries", "alignments", "sources", "uncertainty",
    "change_log", "errors", "limitations", "evidence", "pending_human",
    "degradations", "conflicts", "unknown",
}
MAX_QUOTE_CHARS = 400
PAGE_LIKE_RE = re.compile(
    r"page\s*\d+|^pp?\.\s*\d+\s*$|^p\s+\d+\s*$|^\d{1,4}\s*$",
    re.IGNORECASE,
)
ELLIPSIS_RE = re.compile(r"\.{3,}|…")

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"


def now_iso():
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Filesystem / JSON helpers (never raise on content problems)
# ---------------------------------------------------------------------------

def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def load_json(path):
    """Read a JSON file tolerantly; return None on any failure."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            return json.loads(text)
        except (UnicodeDecodeError, ValueError):
            continue
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None


def write_json(path, obj):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def read_jsonl(path):
    """Return (items, bad_lines). Never raises; bad lines are reported."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return items, [{"line": 0, "error": str(exc)}]
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            bad.append({"line": i, "error": str(exc)})
    return items, bad


def write_jsonl(path, items):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def classify(name):
    n = name.lower()
    if n == "case.json":
        return "case"
    if n in ("task.md", "task.txt"):
        return "task"
    if n == "corpus-manifest.json":
        return "manifest"
    if n == "material.json":
        return "material_index"
    if n == "primary-material.json":
        return "primary"
    if n == "secondary-material.json":
        return "secondary"
    if n in ("primary-publisher.xml", "secondary-publisher.xml"):
        return "publisher_xml"
    if n.endswith(".xml"):
        return "xml"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".md"):
        return "markdown"
    if n.endswith(".pdf"):
        return "pdf"
    return "other"


def discover_inputs(input_dir):
    found = []
    if not os.path.isdir(input_dir):
        return found
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            path = os.path.join(root, fn)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            found.append({
                "name": fn,
                "path": path,
                "kind": classify(fn),
                "size": size,
                "rel": os.path.relpath(path, input_dir),
            })
    return found


def load_case(input_dir):
    """Return (case_id, contract_keys, contract_value). Never raises."""
    case_path = os.path.join(input_dir, "case.json")
    case = load_json(case_path)
    case_id = None
    keys = list(DEFAULT_CONTRACT_KEYS)
    contract = None
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id")
                   or case.get("caseId") or case.get("challenge_id"))
        contract = case.get("output_contract") or case.get("outputContract")
        if isinstance(contract, dict):
            keys = [k for k in contract.keys()]
        elif isinstance(contract, list):
            keys = [k for k in contract if isinstance(k, str)]
        if not keys:
            keys = list(DEFAULT_CONTRACT_KEYS)
    return case_id, keys, contract


# ---------------------------------------------------------------------------
# Material / paragraph extraction (tolerant of multiple layouts)
# ---------------------------------------------------------------------------

def _first_str(d, keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return None


def _walk(obj, src, key_hint, out):
    """Recursively collect {source_id, paragraph_id, text} records."""
    if isinstance(obj, list):
        for item in obj:
            _walk(item, src, key_hint, out)
        return
    if isinstance(obj, str):
        if obj.strip():
            pid = key_hint or ("p%d" % (len(out) + 1))
            out.append({"source_id": str(src or "unknown"),
                        "paragraph_id": str(pid), "text": obj})
        return
    if not isinstance(obj, dict):
        return

    src2 = (_first_str(obj, ("source_id", "sourceId", "doi", "DOI")) or src or "unknown")
    text = _first_str(obj, ("text", "content", "body", "paragraph", "para", "summary"))
    if text:
        pid = (_first_str(obj, ("paragraph_id", "paragraphId", "pid", "para_id", "id", "p_id"))
               or key_hint or ("p%d" % (len(out) + 1)))
        out.append({"source_id": str(src2), "paragraph_id": str(pid), "text": text})
        return

    skip = {"source_id", "sourceId", "doi", "DOI", "title", "authors", "author",
            "license", "hash", "sha256", "url", "kind", "type", "name"}
    for key, val in obj.items():
        if key in skip:
            continue
        if isinstance(val, (dict, list, str)):
            _walk(val, src2, key, out)


def load_paragraph_index(found):
    """Build {(source_id, paragraph_id): text} from material JSON files."""
    records = []
    for f in found:
        if f["kind"] in ("primary", "secondary", "material_index"):
            obj = load_json(f["path"])
            if obj is None:
                continue
            hint = "primary" if f["kind"] == "primary" else (
                "secondary" if f["kind"] == "secondary" else None)
            _walk(obj, hint, None, records)
    index = {}
    for r in records:
        index[(r["source_id"], r["paragraph_id"])] = r["text"]
        index.setdefault((None, r["paragraph_id"]), r["text"])
    return index, records


def load_source_records(found):
    """Collect source metadata for the `sources` field (no fabrication)."""
    records = []
    for f in found:
        if f["kind"] not in ("manifest", "primary", "secondary"):
            continue
        obj = load_json(f["path"])
        if not isinstance(obj, dict):
            continue
        if f["kind"] == "manifest":
            items = obj.get("sources") or obj.get("papers") or obj.get("corpus")
            if isinstance(items, list):
                records.extend([x for x in items if isinstance(x, dict)])
            elif isinstance(obj, list):
                records.extend([x for x in obj if isinstance(x, dict)])
            else:
                records.append(obj)
        else:
            records.append(obj)

    merged = {}
    for r in records:
        sid = str(_first_str(r, ("source_id", "sourceId", "doi", "DOI")) or "").strip()
        if not sid:
            continue
        slot = merged.setdefault(sid, {})
        for k in ("source_id", "title", "authors", "author", "license", "hash", "sha256"):
            v = r.get(k)
            if v not in (None, "", [], {}):
                if k in ("authors", "author") and isinstance(v, str):
                    v = [v]
                slot[k] = v
    out = []
    for sid, slot in merged.items():
        rec = {"source_id": sid}
        rec["title"] = slot.get("title")
        authors = slot.get("authors") or (slot.get("author") or [])
        rec["authors"] = authors if isinstance(authors, list) else [authors]
        rec["license"] = slot.get("license")
        rec["hash"] = slot.get("hash") or slot.get("sha256")
        out.append(rec)
    out.sort(key=lambda r: r["source_id"])
    return out


# ---------------------------------------------------------------------------
# Text normalisation / quote trace-back
# ---------------------------------------------------------------------------

def norm_text(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


def page_like(pid):
    return bool(PAGE_LIKE_RE.search(str(pid or "")))


def resolve_quote(quote, text):
    """Return (status, offset). status in {ok, ellipsis, mismatch, missing}."""
    q = norm_text(quote)
    t = norm_text(text)
    if not q:
        return "mismatch", -1
    if t:
        idx = t.find(q)
        if idx >= 0:
            return "ok", idx
        if ELLIPSIS_RE.search(q):
            parts = [p.strip() for p in ELLIPSIS_RE.split(q) if p.strip()]
            if parts:
                cursor = 0
                offsets = []
                for p in parts:
                    idx = t.find(p, cursor)
                    if idx < 0:
                        return "mismatch", -1
                    offsets.append(idx)
                    cursor = idx + len(p)
                if offsets:
                    return "ok", offsets[0]
        return "mismatch", -1
    return "missing", -1


# ---------------------------------------------------------------------------
# Draft validation
# ---------------------------------------------------------------------------

def _err(errors, warnings, item_id, msg):
    errors.append({"id": item_id, "error": msg})


def _warn(warnings, item_id, msg):
    warnings.append({"id": item_id, "warning": msg})


def validate_locator(loc, errors, warnings, item_id, index):
    src = str(loc.get("source_id") or "")
    pid = str(loc.get("paragraph_id") or "")
    quote = loc.get("quote") or ""
    if not src:
        _err(errors, warnings, item_id, "locator.source_id missing")
    if not pid:
        _err(errors, warnings, item_id, "locator.paragraph_id missing")
    elif page_like(pid):
        _err(errors, warnings, item_id, "paragraph_id looks like a PDF page: %r" % pid)
    if len(quote) > MAX_QUOTE_CHARS:
        _err(errors, warnings, item_id, "quote exceeds %d chars" % MAX_QUOTE_CHARS)
    text = index.get((src, pid)) or index.get((None, pid))
    status, offset = resolve_quote(quote, text)
    return status, offset


def validate_node(node, index, errors, warnings, bad):
    nid = node.get("id")
    if not isinstance(node, dict):
        bad.append({"error": "node not an object"})
        return
    if not nid:
        _err(errors, warnings, "?", "node.id missing")
        return
    if node.get("type") not in ENTITY_TYPES:
        _err(errors, warnings, nid, "node.type invalid: %r" % node.get("type"))
    if not (node.get("name") or "").strip():
        _err(errors, warnings, nid, "node.name missing")
    for key, vocab in (("speaker", SPEAKERS), ("evidence_strength", EVIDENCE_STRENGTHS)):
        if key in node and node[key] not in vocab:
            _warn(warnings, nid, "node.%s=%r not in %s" % (key, node[key], sorted(vocab)))
    status, offset = validate_locator(node, errors, warnings, nid, index)
    node["_trace_status"] = status
    if offset >= 0:
        node["_trace_offset"] = offset


def validate_edge(edge, index, node_ids, errors, warnings, bad):
    eid = edge.get("id")
    if not isinstance(edge, dict):
        bad.append({"error": "edge not an object"})
        return
    if not eid:
        _err(errors, warnings, "?", "edge.id missing")
        return
    for end in ("source", "target"):
        if not edge.get(end):
            _err(errors, warnings, eid, "edge.%s missing" % end)
        elif edge.get(end) not in node_ids:
            _err(errors, warnings, eid, "edge.%s=%r not a known node id" % (end, edge.get(end)))
    if edge.get("relation") not in RELATIONS:
        _err(errors, warnings, eid, "edge.relation invalid: %r" % edge.get("relation"))
    if edge.get("relation") == "other" and not (edge.get("note") or "").strip():
        _warn(warnings, eid, "edge.relation='other' should carry a note")
    status, offset = validate_locator(edge, errors, warnings, eid, index)
    edge["_trace_status"] = status
    if offset >= 0:
        edge["_trace_offset"] = offset


def validate_alignment(al, node_ids, errors, warnings, bad):
    aid = al.get("id")
    if not isinstance(al, dict):
        bad.append({"error": "alignment not an object"})
        return
    if not aid:
        _err(errors, warnings, "?", "alignment.id missing")
        return
    if al.get("decision") not in ALIGNMENT_DECISIONS:
        _err(errors, warnings, aid, "alignment.decision invalid: %r" % al.get("decision"))
    for end in ("node_a", "node_b"):
        if al.get(end) not in node_ids:
            _err(errors, warnings, aid, "alignment.%s=%r not a known node id" % (end, al.get(end)))
    if not (al.get("basis") or "").strip():
        _err(errors, warnings, aid, "alignment.basis missing")
    if al.get("decision") == "merge" and not (al.get("evidence") or []):
        _warn(warnings, aid, "merge should carry locator evidence")


def validate_query(q, node_ids, errors, warnings, bad):
    qid = q.get("id")
    if not isinstance(q, dict):
        bad.append({"error": "query not an object"})
        return
    if not qid:
        _err(errors, warnings, "?", "query.id missing")
        return
    if not (q.get("question") or "").strip():
        _err(errors, warnings, qid, "query.question missing")
    if not (q.get("method") or "").strip():
        _warn(warnings, qid, "query.method missing")
    for nid in (q.get("result_node_ids") or []):
        if nid not in node_ids:
            _warn(warnings, qid, "query result_node_ids=%r unknown node" % nid)
    unknown = q.get("unknown")
    if unknown is None:
        q["unknown"] = []
    elif not isinstance(unknown, list):
        _err(errors, warnings, qid, "query.unknown must be a list")


def validate_evidence(ev, index, errors, warnings, bad):
    cid = ev.get("claim_id")
    if not isinstance(ev, dict):
        bad.append({"error": "evidence entry not an object"})
        return
    if not cid:
        _err(errors, warnings, "?", "evidence.claim_id missing")
        return
    if not (ev.get("claim") or "").strip():
        _warn(warnings, cid, "evidence.claim missing")
    locs = ev.get("locators") or ev.get("evidence") or []
    if not isinstance(locs, list) or not locs:
        _err(errors, warnings, cid, "evidence entry needs locators")
        return
    for loc in locs:
        validate_locator(loc, errors, warnings, cid, index)


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def read_drafts(work_dir):
    """Read all draft files. Returns dict of lists + bad_jsonl_lines."""
    paths = {
        "nodes": os.path.join(work_dir, "nodes.jsonl"),
        "edges": os.path.join(work_dir, "edges.jsonl"),
        "alignments": os.path.join(work_dir, "alignments.jsonl"),
        "queries": os.path.join(work_dir, "queries.jsonl"),
        "evidence": os.path.join(work_dir, "evidence.jsonl"),
    }
    drafts = {}
    bad_lines = []
    for key, path in paths.items():
        items, bad = read_jsonl(path)
        drafts[key] = items
        for b in bad:
            bad_lines.append({"file": os.path.basename(path), "line": b["line"],
                              "error": b["error"]})
    meta = load_json(os.path.join(work_dir, "meta.json"))
    if meta is None:
        meta = {}
    change_log = []
    cl_items, cl_bad = read_jsonl(os.path.join(work_dir, "change_log.jsonl"))
    if cl_items:
        change_log.extend(cl_items)
    for b in cl_bad:
        bad_lines.append({"file": "change_log.jsonl", "line": b["line"],
                          "error": b["error"]})
    drafts["meta"] = meta
    drafts["change_log"] = change_log
    return drafts, bad_lines


def strip_trace(obj):
    obj = dict(obj)
    for k in ("_trace_status", "_trace_offset"):
        obj.pop(k, None)
    return obj


def enrich_locator(loc, index):
    """Return a locator copy with char_offset/status resolved against the text."""
    if not isinstance(loc, dict):
        return loc
    out = dict(loc)
    src = str(loc.get("source_id") or "")
    pid = str(loc.get("paragraph_id") or "")
    quote = loc.get("quote") or ""
    text = index.get((src, pid)) or index.get((None, pid))
    status, offset = resolve_quote(quote, text)
    if offset >= 0:
        out["char_offset"] = offset
    out["trace_status"] = status
    return out


def entry_status(locators):
    statuses = {l.get("trace_status") for l in locators if isinstance(l, dict)}
    if "ok" in statuses:
        return "verified"
    if statuses and statuses <= {"missing"}:
        return "unverified"
    if "mismatch" in statuses:
        return "mismatch"
    return "verified" if locators else "unverified"


def build_evidence_map(nodes, edges, alignments, queries, extra_evidence, index):
    entries = []

    def loc_from(src, pid, quote, strength):
        return enrich_locator({"source_id": src, "paragraph_id": pid,
                               "quote": quote or "", "role": "direct",
                               "strength": strength or "direct"}, index)

    for n in nodes:
        loc = loc_from(n.get("source_id"), n.get("paragraph_id"),
                       n.get("quote"), n.get("evidence_strength"))
        entries.append({
            "claim_id": n.get("id"),
            "kind": "node",
            "target_ref": n.get("id"),
            "claim": "%s: %s" % (n.get("type"), n.get("name")),
            "locators": [loc],
            "unknown": n.get("unknown") or [],
            "conflicts": n.get("conflicts") or [],
            "status": _status_from_trace(n.get("_trace_status")),
        })
    for e in edges:
        loc = loc_from(e.get("source_id"), e.get("paragraph_id"),
                       e.get("quote"), e.get("evidence_strength"))
        entries.append({
            "claim_id": e.get("id"),
            "kind": "edge",
            "target_ref": e.get("id"),
            "claim": "%s -[%s]-> %s" % (e.get("source"), e.get("relation"), e.get("target")),
            "locators": [loc],
            "unknown": e.get("unknown") or [],
            "conflicts": e.get("conflicts") or [],
            "status": _status_from_trace(e.get("_trace_status")),
        })
    for a in alignments:
        locs = [enrich_locator(l, index) for l in (a.get("evidence") or [])]
        entries.append({
            "claim_id": a.get("id"),
            "kind": "alignment",
            "target_ref": a.get("id"),
            "claim": "%s %s %s: %s" % (a.get("node_a"), a.get("decision"),
                                       a.get("node_b"), a.get("basis")),
            "locators": locs,
            "unknown": a.get("unknown") or [],
            "conflicts": a.get("conflicts") or [],
            "status": entry_status(locs),
        })
    for q in queries:
        locs = [enrich_locator(l, index) for l in (q.get("evidence") or [])]
        entries.append({
            "claim_id": q.get("id"),
            "kind": "query",
            "target_ref": q.get("id"),
            "claim": q.get("question"),
            "locators": locs,
            "unknown": q.get("unknown") or [],
            "conflicts": q.get("conflicts") or [],
            "status": entry_status(locs),
        })
    seen = {e["claim_id"] for e in entries}
    for ev in extra_evidence:
        if ev.get("claim_id") and ev["claim_id"] not in seen:
            if isinstance(ev, dict):
                locs = ev.get("locators") or ev.get("evidence") or []
                ev = dict(ev)
                ev["locators"] = [enrich_locator(l, index) for l in locs]
                if "status" not in ev:
                    ev["status"] = entry_status(ev["locators"])
            entries.append(ev)
    return {"version": "1.0", "entries": entries}


def _status_from_trace(status):
    if status == "ok":
        return "verified"
    if status == "missing":
        return "unverified"
    return "mismatch"


def assemble(input_dir, output_dir, work_dir, started_at=None, export=True):
    """Validate drafts and export everything. Returns result dict."""
    case_id, contract_keys, contract = load_case(input_dir)
    found = discover_inputs(input_dir)
    paragraph_index, _ = load_paragraph_index(found)
    sources = load_source_records(found)
    material_kinds = {f["kind"] for f in found}
    has_material = bool({"primary", "secondary", "material_index"} & material_kinds)

    drafts, bad_lines = read_drafts(work_dir)
    meta = drafts["meta"] or {}

    errors, warnings, bad = [], [], []
    nodes = [dict(x) for x in drafts["nodes"] if isinstance(x, dict)]
    edges = [dict(x) for x in drafts["edges"] if isinstance(x, dict)]
    alignments = [dict(x) for x in drafts["alignments"] if isinstance(x, dict)]
    queries = [dict(x) for x in drafts["queries"] if isinstance(x, dict)]
    evidence = [dict(x) for x in drafts["evidence"] if isinstance(x, dict)]

    node_ids = set()
    for n in nodes:
        validate_node(n, paragraph_index, errors, warnings, bad)
        if n.get("id"):
            node_ids.add(n["id"])
    for e in edges:
        validate_edge(e, paragraph_index, node_ids, errors, warnings, bad)
    for a in alignments:
        validate_alignment(a, node_ids, errors, warnings, bad)
    for q in queries:
        validate_query(q, node_ids, errors, warnings, bad)
    for ev in evidence:
        validate_evidence(ev, paragraph_index, errors, warnings, bad)

    graph = {
        "nodes": [strip_trace(n) for n in nodes],
        "edges": [strip_trace(e) for e in edges],
    }
    evidence_map = build_evidence_map(nodes, edges, alignments, queries,
                                      evidence, paragraph_index)

    # Deterministic ordering
    graph["nodes"].sort(key=lambda n: str(n.get("id", "")))
    graph["edges"].sort(key=lambda e: str(e.get("id", "")))
    alignments.sort(key=lambda a: str(a.get("id", "")))
    queries.sort(key=lambda q: str(q.get("id", "")))
    evidence_map["entries"].sort(key=lambda e: str(e.get("claim_id", "")))

    if case_id is None:
        status = "input_error"
    elif not has_material and not nodes and not edges:
        status = "insufficient_evidence"
    elif errors or bad_lines or bad:
        status = "partial"
    else:
        status = "ok"

    computed = {
        "graph": graph,
        "alignments": alignments,
        "queries": queries,
        "evidence_map": evidence_map,
        "summary": None,
    }

    result = {
        "case_id": case_id,
        "status": status,
    }
    # Backfill every output_contract key, preserving unknown keys from meta.
    contract_payload = meta.get("output_contract")
    if not isinstance(contract_payload, dict):
        contract_payload = {}
    for key in contract_keys:
        if key in contract_payload and contract_payload[key] is not None:
            result[key] = contract_payload[key]
        elif key in meta and meta[key] is not None:
            result[key] = meta[key]
        elif key in computed:
            result[key] = computed[key]
        else:
            result[key] = [] if key.lower() in LISTISH_KEYS else None

    result["sources"] = meta.get("sources") or sources or []
    result["uncertainty"] = meta.get("uncertainty") or []
    result["limitations"] = meta.get("limitations") or []
    result["pending_human"] = meta.get("pending_human") or []

    change_log = list(drafts["change_log"])
    if not any(e.get("event") == "init" for e in change_log if isinstance(e, dict)):
        change_log.insert(0, {"ts": now_iso(), "event": "init",
                              "note": "skeleton recovered during assemble"})
    change_log.append({
        "ts": now_iso(), "event": "assemble",
        "note": "nodes=%d edges=%d alignments=%d queries=%d evidence=%d"
                % (len(nodes), len(edges), len(alignments), len(queries),
                   len(evidence_map["entries"])),
    })
    result["change_log"] = change_log

    result["validation"] = {
        "errors": errors,
        "warnings": warnings,
        "bad_jsonl_lines": bad_lines,
        "unverifiable_quotes": [
            {"id": n.get("id"), "source_id": n.get("source_id"),
             "paragraph_id": n.get("paragraph_id")}
            for n in nodes if n.get("_trace_status") in ("missing", "mismatch")
        ],
    }
    result["runtime"] = {
        "started_at": started_at or meta.get("started_at"),
        "finished_at": now_iso(),
    }

    if export:
        export_artifacts(output_dir, result, graph, evidence_map)
    return result


def export_artifacts(output_dir, result, graph, evidence_map):
    ensure_dir(output_dir)
    write_json(os.path.join(output_dir, "graph.json"), graph)
    write_json(os.path.join(output_dir, "evidence_map.json"), evidence_map)
    _write_graph_csv(output_dir, graph)
    _write_graphml(output_dir, graph)
    _write_evidence_cards(output_dir, graph, evidence_map)
    _write_report(output_dir, result, graph, evidence_map)


def _csv_cell(value):
    if value is None:
        return ""
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    return re.sub(r"[\r\n\t]+", " ", str(value))


def _write_graph_csv(output_dir, graph):
    path = os.path.join(output_dir, "graph.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["kind", "id", "type", "name", "source", "target", "relation",
                    "source_id", "paragraph_id", "quote", "speaker",
                    "evidence_strength", "surface"])
        for n in graph["nodes"]:
            w.writerow(["node", n.get("id"), n.get("type"), n.get("name"), "", "",
                        "", n.get("source_id"), n.get("paragraph_id"),
                        _csv_cell(n.get("quote")), n.get("speaker"),
                        n.get("evidence_strength"), _csv_cell(n.get("surface"))])
        for e in graph["edges"]:
            w.writerow(["edge", e.get("id"), "", "", e.get("source"), e.get("target"),
                        e.get("relation"), e.get("source_id"), e.get("paragraph_id"),
                        _csv_cell(e.get("quote")), e.get("speaker"),
                        e.get("evidence_strength"), ""])


def _write_graphml(output_dir, graph):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
        '  <key id="d_type" for="node" attr.name="type" attr.type="string"/>',
        '  <key id="d_name" for="node" attr.name="name" attr.type="string"/>',
        '  <key id="d_source" for="node" attr.name="source_id" attr.type="string"/>',
        '  <key id="d_para" for="node" attr.name="paragraph_id" attr.type="string"/>',
        '  <key id="d_rel" for="edge" attr.name="relation" attr.type="string"/>',
        '  <key id="d_source_e" for="edge" attr.name="source_id" attr.type="string"/>',
        '  <key id="d_para_e" for="edge" attr.name="paragraph_id" attr.type="string"/>',
        '  <graph id="G" edgedefault="directed">',
    ]
    for n in graph["nodes"]:
        nid = xml_escape(str(n.get("id", "")))
        lines.append('    <node id="%s">' % nid)
        for key, val in (("d_type", n.get("type")), ("d_name", n.get("name")),
                         ("d_source", n.get("source_id")),
                         ("d_para", n.get("paragraph_id"))):
            if val:
                lines.append('      <data key="%s">%s</data>' % (key, xml_escape(str(val))))
        lines.append('    </node>')
    for e in graph["edges"]:
        eid = xml_escape(str(e.get("id", "")))
        src = xml_escape(str(e.get("source", "")))
        tgt = xml_escape(str(e.get("target", "")))
        lines.append('    <edge id="%s" source="%s" target="%s">' % (eid, src, tgt))
        for key, val in (("d_rel", e.get("relation")),
                         ("d_source_e", e.get("source_id")),
                         ("d_para_e", e.get("paragraph_id"))):
            if val:
                lines.append('      <data key="%s">%s</data>' % (key, xml_escape(str(val))))
        lines.append('    </edge>')
    lines.append('  </graph>')
    lines.append('</graphml>')
    with open(os.path.join(output_dir, "graph.graphml"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _write_evidence_cards(output_dir, graph, evidence_map):
    cards = []
    emap = {e.get("claim_id"): e for e in evidence_map["entries"]}
    for n in graph["nodes"]:
        ev = emap.get(n.get("id"), {})
        cards.append({
            "claim_id": n.get("id"), "kind": "node", "type": n.get("type"),
            "name": n.get("name"), "surface": n.get("surface"),
            "source_id": n.get("source_id"), "paragraph_id": n.get("paragraph_id"),
            "quote": n.get("quote"), "speaker": n.get("speaker"),
            "evidence_strength": n.get("evidence_strength"),
            "trace_status": ev.get("status"),
        })
    for e in graph["edges"]:
        ev = emap.get(e.get("id"), {})
        cards.append({
            "claim_id": e.get("id"), "kind": "edge", "source": e.get("source"),
            "target": e.get("target"), "relation": e.get("relation"),
            "source_id": e.get("source_id"), "paragraph_id": e.get("paragraph_id"),
            "quote": e.get("quote"), "condition": e.get("condition"),
            "trace_status": ev.get("status"),
        })
    cards.sort(key=lambda c: str(c.get("claim_id", "")))
    write_jsonl(os.path.join(output_dir, "evidence_cards.jsonl"), cards)


def _write_report(output_dir, result, graph, evidence_map):
    lines = []
    lines.append("# 文献知识图谱构建报告")
    lines.append("")
    lines.append("- case_id: `%s`" % (result.get("case_id") or "unknown"))
    lines.append("- status: `%s`" % result.get("status"))
    lines.append("- 节点数: %d；边数: %d；对齐: %d；查询: %d"
                 % (len(graph["nodes"]), len(graph["edges"]),
                    len(result.get("alignments") or []),
                    len(result.get("queries") or [])))
    lines.append("")
    lines.append("## 实体（nodes）")
    for n in graph["nodes"]:
        lines.append("- `%s` [%s] %s — %s#%s" % (
            n.get("id"), n.get("type"), n.get("name"),
            n.get("source_id"), n.get("paragraph_id")))
    lines.append("")
    lines.append("## 关系（edges）")
    for e in graph["edges"]:
        lines.append("- `%s` %s -[%s]-> %s — %s#%s" % (
            e.get("id"), e.get("source"), e.get("relation"), e.get("target"),
            e.get("source_id"), e.get("paragraph_id")))
    lines.append("")
    lines.append("## 跨篇对齐")
    for a in (result.get("alignments") or []):
        lines.append("- `%s` %s vs %s → %s：%s" % (
            a.get("id"), a.get("node_a"), a.get("node_b"),
            a.get("decision"), a.get("basis")))
    lines.append("")
    lines.append("## 查询")
    for q in (result.get("queries") or []):
        lines.append("- `%s` %s（方法：%s）" % (q.get("id"), q.get("question"), q.get("method")))
    lines.append("")
    lines.append("## 证据映射（evidence_map）")
    for ev in evidence_map["entries"]:
        lines.append("- `%s`[%s] %s → %s" % (
            ev.get("claim_id"), ev.get("kind"), ev.get("claim"), ev.get("status")))
    lines.append("")
    if result.get("uncertainty"):
        lines.append("## 不确定性")
        for u in result["uncertainty"]:
            lines.append("- %s" % u)
        lines.append("")
    if result.get("limitations"):
        lines.append("## 限制")
        for u in result["limitations"]:
            lines.append("- %s" % u)
        lines.append("")
    if (result.get("validation") or {}).get("errors"):
        lines.append("## 校验错误")
        for e in result["validation"]["errors"]:
            lines.append("- `%s`: %s" % (e.get("id"), e.get("error")))
        lines.append("")
    with open(os.path.join(output_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Skeleton (init) — always safe, writes a valid partial result immediately
# ---------------------------------------------------------------------------

def init_skeleton(input_dir, output_dir, work_dir):
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    case_id, contract_keys, _contract = load_case(input_dir)
    found = discover_inputs(input_dir)

    skeleton = {
        "case_id": case_id,
        "status": "in_progress",
        "sources": load_source_records(found),
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "event": "init",
                        "note": "skeleton written before analysis"}],
        "validation": {"errors": [], "warnings": [], "bad_jsonl_lines": []},
        "runtime": {"started_at": now_iso(), "finished_at": None},
    }
    for key in contract_keys:
        if key == "graph":
            skeleton[key] = {"nodes": [], "edges": []}
        elif key == "evidence_map":
            skeleton[key] = {"version": "1.0", "entries": []}
        else:
            skeleton[key] = [] if key.lower() in LISTISH_KEYS else None

    write_json(os.path.join(output_dir, "result.json"), skeleton)
    state = {
        "case_id": case_id,
        "contract_keys": contract_keys,
        "input_files": [{"name": f["name"], "kind": f["kind"], "size": f["size"]}
                        for f in found],
        "started_at": skeleton["runtime"]["started_at"],
        "work_dir": work_dir,
    }
    write_json(os.path.join(work_dir, "state.json"), state)
    return skeleton, state


def finalize(input_dir, output_dir, work_dir, label="finalize"):
    """assemble + write final result.json, then return (result, summary)."""
    state = load_json(os.path.join(work_dir, "state.json")) or {}
    result = assemble(input_dir, output_dir, work_dir,
                      started_at=state.get("started_at"))
    write_json(os.path.join(output_dir, "result.json"), result)
    summary = (
        "%s %s: case_id=%r status=%r nodes=%d edges=%d alignments=%d "
        "queries=%d evidence=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
        % (label,
           "ok" if result["status"] in ("ok", "partial") else result["status"],
           result.get("case_id"), result.get("status"),
           len(result.get("graph", {}).get("nodes", [])),
           len(result.get("graph", {}).get("edges", [])),
           len(result.get("alignments") or []),
           len(result.get("queries") or []),
           len((result.get("evidence_map") or {}).get("entries", [])),
           len((result.get("validation") or {}).get("errors", [])),
           len((result.get("validation") or {}).get("warnings", [])),
           len((result.get("validation") or {}).get("bad_jsonl_lines", [])))
    )
    return result, summary
