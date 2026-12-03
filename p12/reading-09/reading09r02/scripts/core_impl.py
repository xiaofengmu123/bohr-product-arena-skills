#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core implementation for the literature knowledge-graph Skill.

Pure Python 3 standard library. This module is imported by ``scripts/main.py``
and ``scripts/selftest.py``; it is not meant to be invoked directly.

Design goals
------------
1.  Discover, never assume: any JSON file whose shape looks like a paper body
    or a paragraph index is read through a generic recursive walker, so the
    package keeps working when the organiser changes exact filenames or keys.
2.  Fail closed on evidence: every substantive node/edge must carry
    ``source_id`` + ``paragraph_id`` + a verbatim ``quote`` (<= 400 chars).
    ``assemble`` verifies each quote against the discovered corpus and records
    an error on any mismatch; when the corpus cannot be parsed it says so
    explicitly instead of silently trusting the draft.
3.  Explicit cross-paper alignment: alignments are
    ``merge | keep_separate | unresolved``; ``merge`` is resolved with
    union-find so the exported graph exposes deduplicated canonical nodes and
    rewritten edge endpoints while still keeping every original evidence card.
4.  Deterministic output: natural-sorted ids; graph content never changes
    between repeated ``assemble`` runs (only ``change_log``/timestamps move).
"""

import csv
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------

NODE_TYPES = ("researcher", "material", "method", "task", "metric", "conclusion")
EDGE_TYPES = ("uses", "compares", "outperforms", "supports", "contradicts", "other")
EVIDENCE_STRENGTHS = ("direct", "inferred", "cited")
SPEAKERS = ("author_self", "cited_other")
ALIGN_DECISIONS = ("merge", "keep_separate", "unresolved")
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

MAX_QUOTE_CHARS = 400
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_WALK_DEPTH = 14

LISTISH_KEYS = {
    "nodes", "edges", "queries", "alignments", "sources", "uncertainty",
    "change_log", "errors", "limitations", "evidence", "pending_human",
    "degradations", "warnings",
}

DEFAULT_CONTRACT_KEYS = ["graph", "queries", "alignments", "summary"]

TEXT_KEYS = ("text", "content", "body", "paragraph", "txt", "value", "caption")
ID_KEYS = ("id", "paragraph_id", "pid", "para_id", "@id", "key", "name")
SOURCE_ID_KEYS = ("source_id", "doi", "DOI", "source", "paper_id", "article_id")
MATERIAL_NAME_HINTS = ("material", "paper", "article", "fulltext", "full-text")

NODE_ATTRS = (
    ("id", "string"), ("type", "string"), ("name", "string"),
    ("surface", "string"), ("canonical_id", "string"),
    ("source_id", "string"), ("paragraph_id", "string"), ("locator", "string"),
    ("evidence_strength", "string"), ("speaker", "string"), ("note", "string"),
)
EDGE_ATTRS = (
    ("id", "string"), ("type", "string"), ("source", "string"),
    ("target", "string"), ("source_canonical", "string"),
    ("target_canonical", "string"), ("source_id", "string"),
    ("paragraph_id", "string"), ("locator", "string"),
    ("evidence_strength", "string"), ("speaker", "string"),
    ("condition", "string"), ("note", "string"),
)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).isoformat()


def load_json(path):
    """Load a JSON file tolerantly. Returns the object or None; never raises."""
    if not os.path.isfile(path):
        return None
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    if size > MAX_FILE_BYTES:
        return None
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, ValueError):
            continue
    return json.loads(raw.decode("utf-8", errors="replace"))


def read_jsonl(path):
    """Read JSONL; return (items, bad_lines). Never raises."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    with open(path, "rb") as fh:
        raw = fh.read()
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


def normalize_text(s):
    """Collapse all whitespace runs to a single space for verbatim matching."""
    if not isinstance(s, str):
        return ""
    return re.sub(r"\s+", " ", s).strip()


def _segments(quote):
    parts = re.split(r"\.\.\.|…", quote)
    return [normalize_text(p) for p in parts if normalize_text(p)]


def quote_occurs(text, quote):
    t, q = normalize_text(text), normalize_text(quote)
    if not q:
        return False
    if q in t:
        return True
    segs = _segments(q)
    if len(segs) > 1:
        pos = 0
        for seg in segs:
            idx = t.find(seg, pos)
            if idx < 0:
                return False
            pos = idx + len(seg)
        return True
    return False


def natural_key(value):
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r"(\d+)", str(value))]


def natural_sorted(items, key="id"):
    return sorted(items, key=lambda x: natural_key(x.get(key) or ""))


def looks_like_page(pid):
    s = str(pid or "").strip().lower()
    return bool(re.search(r"\bpage\b|\bpdf\b|\bp\.\s*\d|\bpp\.\s*\d", s))


def is_pure_integer(pid):
    return bool(re.fullmatch(r"\d+", str(pid or "").strip()))


def as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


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
    if n.endswith("publisher.xml"):
        return "publisher_xml"
    if n == "resources.yaml" or n.endswith("resources.yaml"):
        return "resources"
    if n.endswith(".pdf"):
        return "pdf"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".xml"):
        return "xml"
    if n.endswith(".md"):
        return "markdown"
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
                "name": fn, "path": path, "kind": classify(fn), "size": size,
                "rel": os.path.relpath(path, input_dir),
            })
    return found


def load_case(input_dir):
    """Return (case_id, contract_keys, case_present, case_ok). Never raises."""
    case_path = os.path.join(input_dir, "case.json")
    present = os.path.isfile(case_path)
    case_id, keys, ok = None, list(DEFAULT_CONTRACT_KEYS), False
    case = load_json(case_path)
    if isinstance(case, dict):
        ok = True
        case_id = (case.get("case_id") or case.get("id") or case.get("caseId")
                   or case.get("challenge_id") or case.get("challengeId"))
        contract = case.get("output_contract") or case.get("outputContract")
        if isinstance(contract, dict):
            keys = list(contract.keys()) or list(DEFAULT_CONTRACT_KEYS)
        elif isinstance(contract, list):
            keys = [k for k in contract if isinstance(k, str)]
        if not keys:
            keys = list(DEFAULT_CONTRACT_KEYS)
    return case_id, keys, present, ok


def _first_key(d, keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v).strip()
    return None


def load_sources(input_dir):
    """Extract source records (prefer DOI as source_id) from the manifest.

    Tolerant of several plausible manifest shapes; returns a list of dicts.
    """
    manifest_path = os.path.join(input_dir, "corpus-manifest.json")
    manifest = load_json(manifest_path)
    records = []
    if isinstance(manifest, dict):
        for key in ("sources", "papers", "corpus", "documents", "publications"):
            v = manifest.get(key)
            if isinstance(v, list):
                records = [x for x in v if isinstance(x, dict)]
                break
        if not records:
            records = [manifest]
    elif isinstance(manifest, list):
        records = [x for x in manifest if isinstance(x, dict)]

    sources = []
    for i, rec in enumerate(records, 1):
        source_id = _first_key(rec, SOURCE_ID_KEYS) or f"src{i}"
        sources.append({
            "source_id": source_id,
            "doi": _first_key(rec, ("doi", "DOI")) or source_id,
            "title": rec.get("title") or rec.get("name"),
            "authors": rec.get("authors") or rec.get("author") or rec.get("creators"),
            "license": rec.get("license") or rec.get("licence"),
            "file": rec.get("file") or rec.get("files") or rec.get("material"),
            "hash": rec.get("hash") or rec.get("sha256") or rec.get("source_hash"),
        })
    if not sources:
        sources = [{"source_id": "primary", "title": None, "authors": None},
                   {"source_id": "secondary", "title": None, "authors": None}]
    return sources


def _file_default_source(name, sources):
    n = name.lower()
    if "secondary" in n:
        return sources[1]["source_id"] if len(sources) > 1 else "secondary"
    if "primary" in n:
        return sources[0]["source_id"] if sources else "primary"
    return None


def _walk_paragraphs(obj, default_source_id, out, depth=0):
    """Recursively collect paragraph records {paragraph_id, text, source_id}."""
    if depth > MAX_WALK_DEPTH or out is None:
        return
    if isinstance(obj, list):
        for item in obj:
            _walk_paragraphs(item, default_source_id, out, depth + 1)
        return
    if not isinstance(obj, dict):
        return

    for tk in TEXT_KEYS:
        if tk in obj and isinstance(obj[tk], str) and obj[tk].strip():
            pid = _first_key(obj, ID_KEYS)
            sid = _first_key(obj, SOURCE_ID_KEYS) or default_source_id
            out.append({
                "paragraph_id": pid,
                "text": obj[tk],
                "source_id": sid,
            })
            return  # do not recurse into a text-bearing leaf

    for value in obj.values():
        _walk_paragraphs(value, default_source_id, out, depth + 1)


def _is_material_file(rec):
    if rec["kind"] in ("primary", "secondary", "material_index"):
        return True
    if rec["kind"] == "json":
        return any(h in rec["name"].lower() for h in MATERIAL_NAME_HINTS)
    return False


def load_corpus(input_dir, sources):
    """Walk material files into a paragraph index keyed by source_id::pid."""
    paragraphs = {}
    files = []
    for rec in discover_inputs(input_dir):
        if not _is_material_file(rec):
            continue
        obj = load_json(rec["path"])
        if obj is None:
            files.append({"file": rec["name"], "status": "unreadable"})
            continue
        default_sid = _file_default_source(rec["name"], sources)
        top_sid = _first_key(obj, SOURCE_ID_KEYS) if isinstance(obj, dict) else None
        effective_default = default_sid or top_sid
        raw = []
        _walk_paragraphs(obj, effective_default, raw)
        files.append({"file": rec["name"], "status": "ok",
                      "paragraphs": len(raw), "default_source_id": effective_default})
        for para in raw:
            sid = para["source_id"] or default_sid or os.path.splitext(rec["name"])[0]
            pid = para["paragraph_id"] or f"auto-{len(paragraphs) + 1}"
            key = f"{sid}::{pid}"
            paragraphs[key] = {
                "source_id": sid, "paragraph_id": pid, "text": para["text"],
                "file": rec["name"],
            }
    return {"paragraphs": paragraphs, "files": files,
            "source_ids": [s["source_id"] for s in sources]}


def verify_quote(corpus, source_id, paragraph_id, quote):
    """Return (verbatim_ok, matched_paragraph_id, detail)."""
    norm = normalize_text(quote)
    if not norm:
        return False, None, "empty quote"
    paras = corpus.get("paragraphs", {})
    if not paras:
        return False, None, "corpus unavailable; quote not verified"
    key = f"{source_id}::{paragraph_id}"
    rec = paras.get(key)
    if rec is not None and quote_occurs(rec["text"], norm):
        return True, paragraph_id, "verbatim in target paragraph"
    prefix = f"{source_id}::"
    same_source = [k.split("::", 1)[1] for k in paras
                   if k.startswith(prefix) and quote_occurs(paras[k]["text"], norm)]
    if same_source:
        return False, same_source[0], "found in different paragraph: " + ",".join(same_source[:5])
    anywhere = [paras[k]["paragraph_id"] for k in paras
                if quote_occurs(paras[k]["text"], norm)]
    if anywhere:
        return False, anywhere[0], "found in another source: " + ",".join(anywhere[:5])
    return False, None, "quote does not occur verbatim"


# ---------------------------------------------------------------------------
# Draft validation
# ---------------------------------------------------------------------------

def _require(d, field, errors, label):
    v = d.get(field)
    if not isinstance(v, str) or not v.strip():
        errors.append(f"{label}: missing {field}")
    return v


def _validate_evidence(d, label, errors, warnings):
    sid = _require(d, "source_id", errors, label)
    pid = _require(d, "paragraph_id", errors, label)
    quote = _require(d, "quote", errors, label)
    if pid and looks_like_page(pid):
        errors.append(f"{label}: paragraph_id '{pid}' looks like a PDF page; use JATS id")
    elif pid and is_pure_integer(pid):
        warnings.append(f"{label}: paragraph_id '{pid}' is a bare integer; confirm it is a JATS id")
    if isinstance(quote, str) and len(quote) > MAX_QUOTE_CHARS:
        errors.append(f"{label}: quote exceeds {MAX_QUOTE_CHARS} chars")
    if sid and pid and isinstance(quote, str) and quote.strip():
        global _quote_passed
        ok, matched, detail = verify_quote(
            {"paragraphs": validation_corpus.get("paragraphs", {})}, sid, pid, quote)
        if ok:
            _quote_passed += 1
        else:
            errors.append(f"{label}: quote check failed - {detail}")
    if d.get("evidence_strength") not in EVIDENCE_STRENGTHS:
        errors.append(f"{label}: bad evidence_strength")
    if d.get("speaker") not in SPEAKERS:
        errors.append(f"{label}: bad speaker")
    return sid, pid, quote


validation_corpus = {"paragraphs": {}}  # set by assemble before validation
_quote_passed = 0  # count of quote checks that passed verbatim


def _reset_quote_counter():
    global _quote_passed
    _quote_passed = 0


def validate_node(n, idx):
    errors, warnings = [], []
    label = f"node[{idx}]"
    if not isinstance(n, dict):
        return [f"{label}: not an object"], []
    if not isinstance(n.get("id"), str) or not n["id"].strip():
        errors.append(f"{label}: missing id")
    if n.get("type") not in NODE_TYPES:
        errors.append(f"{label}: bad type '{n.get('type')}'")
    if not isinstance(n.get("name"), str) or not n["name"].strip():
        errors.append(f"{label}: missing name")
    _validate_evidence(n, label, errors, warnings)
    surf = n.get("surface")
    if surf is not None and not isinstance(surf, (list, str)):
        errors.append(f"{label}: surface must be list or string")
    return errors, warnings


def validate_edge(e, idx, node_ids):
    errors, warnings = [], []
    label = f"edge[{idx}]"
    if not isinstance(e, dict):
        return [f"{label}: not an object"], []
    if not isinstance(e.get("id"), str) or not e["id"].strip():
        errors.append(f"{label}: missing id")
    if e.get("type") not in EDGE_TYPES:
        errors.append(f"{label}: bad type '{e.get('type')}'")
    for ep in ("source", "target"):
        if e.get(ep) not in node_ids:
            errors.append(f"{label}: {ep} '{e.get(ep)}' not among node ids")
    if e.get("source") == e.get("target"):
        errors.append(f"{label}: self-loop not allowed")
    _validate_evidence(e, label, errors, warnings)
    return errors, warnings


def validate_alignment(a, idx, node_ids):
    errors, warnings = [], []
    label = f"alignment[{idx}]"
    if not isinstance(a, dict):
        return [f"{label}: not an object"], []
    if not isinstance(a.get("id"), str) or not a["id"].strip():
        errors.append(f"{label}: missing id")
    for field in ("node_a", "node_b"):
        if a.get(field) not in node_ids:
            errors.append(f"{label}: {field} '{a.get(field)}' not among node ids")
    if a.get("decision") not in ALIGN_DECISIONS:
        errors.append(f"{label}: bad decision '{a.get('decision')}'")
    if not isinstance(a.get("basis"), str) or not a["basis"].strip():
        errors.append(f"{label}: missing basis")
    if a.get("decision") == "merge" and a.get("basis", "").strip().lower() == "generic_term_only":
        errors.append(f"{label}: generic_term_only must not be merged")
    return errors, warnings


def validate_query(q, idx, node_ids):
    errors, warnings = [], []
    label = f"query[{idx}]"
    if not isinstance(q, dict):
        return [f"{label}: not an object"], []
    if not isinstance(q.get("id"), str) or not q["id"].strip():
        errors.append(f"{label}: missing id")
    if not isinstance(q.get("question"), str) or not q["question"].strip():
        errors.append(f"{label}: missing question")
    result = q.get("result")
    if not isinstance(result, dict):
        errors.append(f"{label}: result must be an object with nodes/edges")
    else:
        for sub in result.get("nodes", []):
            nid = sub.get("id") if isinstance(sub, dict) else None
            if nid not in node_ids:
                warnings.append(f"{label}: result node '{nid}' not in graph")
        for sub in result.get("edges", []):
            eid = sub.get("id") if isinstance(sub, dict) else None
            if eid not in node_ids and eid is not None:
                warnings.append(f"{label}: result edge '{eid}' not resolved")
    if not isinstance(q.get("evidence"), list):
        errors.append(f"{label}: evidence must be a list")
    if not isinstance(q.get("unknown"), list):
        errors.append(f"{label}: unknown must be a list (empty list is valid)")
    return errors, warnings


# ---------------------------------------------------------------------------
# Canonicalisation (union-find over merge alignments)
# ---------------------------------------------------------------------------

def compute_canonical(node_ids, alignments):
    parent = {nid: nid for nid in node_ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            if natural_key(ra) <= natural_key(rb):
                parent[rb] = ra
            else:
                parent[ra] = rb

    for a in alignments:
        if a.get("decision") == "merge" and a.get("node_a") in parent \
                and a.get("node_b") in parent:
            union(a["node_a"], a["node_b"])
    return parent, find


def build_canonical_nodes(nodes, find):
    by_root = {}
    order = {}
    for n in nodes:
        root = find(n["id"])
        by_root.setdefault(root, []).append(n)
        order.setdefault(root, len(order))
    canonical = []
    for root in sorted(by_root, key=lambda r: natural_key(r)):
        members = natural_sorted(by_root[root], "id")
        merged_from = [m["id"] for m in members if m["id"] != root]
        surfaces = []
        for m in members:
            surfaces.extend(as_list(m.get("surface")))
        surfaces = list(dict.fromkeys(surfaces))
        head = next(m for m in members if m["id"] == root)
        c = dict(head)
        c["canonical_id"] = root
        c["merged_from"] = merged_from
        c["surface"] = surfaces if surfaces else c.get("surface", [])
        canonical.append(c)
    return canonical


# ---------------------------------------------------------------------------
# Assemble pipeline
# ---------------------------------------------------------------------------

def load_meta(work_dir):
    for name in ("meta.json", "meta.jsonl"):
        path = os.path.join(work_dir, name)
        if os.path.isfile(path):
            if name.endswith(".jsonl"):
                items, bad = read_jsonl(path)
                return (items[0] if items else {}), bad
            obj = load_json(path)
            return (obj if isinstance(obj, dict) else {}), []
    return {}, []


def resolve_status(case_present, case_ok, node_count, corpus_paragraphs, errors,
                   bad_jsonl=0):
    if case_present and not case_ok:
        return "input_error"
    if corpus_paragraphs == 0 and node_count == 0:
        return "insufficient_evidence"
    if errors or bad_jsonl:
        return "partial"
    return "ok"


def run_validation(input_dir, work_dir):
    """Read and validate drafts without writing. Returns a summary dict."""
    global validation_corpus
    _reset_quote_counter()
    errors, warnings = [], []
    case_id, contract_keys, case_present, case_ok = load_case(input_dir)
    sources = load_sources(input_dir)
    corpus = load_corpus(input_dir, sources)
    validation_corpus = corpus

    nodes, bad_n = read_jsonl(os.path.join(work_dir, "nodes.jsonl"))
    edges, bad_e = read_jsonl(os.path.join(work_dir, "edges.jsonl"))
    alignments, bad_a = read_jsonl(os.path.join(work_dir, "alignments.jsonl"))
    queries, bad_q = read_jsonl(os.path.join(work_dir, "queries.jsonl"))
    meta, bad_m = load_meta(work_dir)
    bad_jsonl = bad_n + bad_e + bad_a + bad_q + bad_m

    if not corpus["paragraphs"] and (nodes or edges):
        warnings.append("corpus could not be parsed; quotes were not verified verbatim")

    node_ids = {n.get("id") for n in nodes if isinstance(n, dict) and n.get("id")}
    for i, n in enumerate(nodes, 1):
        e, w = validate_node(n, i)
        errors.extend(e)
        warnings.extend(w)
    for i, e in enumerate(edges, 1):
        er, w = validate_edge(e, i, node_ids)
        errors.extend(er)
        warnings.extend(w)
    for i, a in enumerate(alignments, 1):
        er, w = validate_alignment(a, i, node_ids)
        errors.extend(er)
        warnings.extend(w)
    for i, q in enumerate(queries, 1):
        er, w = validate_query(q, i, node_ids)
        errors.extend(er)
        warnings.extend(w)

    return {
        "case_id": case_id, "contract_keys": contract_keys,
        "case_present": case_present, "case_ok": case_ok,
        "sources": sources, "corpus": corpus, "nodes": nodes, "edges": edges,
        "alignments": alignments, "queries": queries, "meta": meta,
        "errors": errors, "warnings": warnings, "bad_jsonl": bad_jsonl,
        "node_ids": node_ids,
    }


def assemble(input_dir, output_dir, work_dir, budget_seconds=900,
             max_requests=64, started_at=None):
    """Validate drafts, apply merges, export artifacts, write result.json."""
    started_at = started_at or now_iso()
    v = run_validation(input_dir, work_dir)
    case_id, contract_keys = v["case_id"], v["contract_keys"]
    sources, corpus = v["sources"], v["corpus"]
    nodes, edges = v["nodes"], v["edges"]
    alignments, queries, meta = v["alignments"], v["queries"], v["meta"]
    errors, warnings, bad_jsonl = v["errors"], v["warnings"], v["bad_jsonl"]
    node_ids = v["node_ids"]

    parent, find = compute_canonical(node_ids, alignments)
    canonical_nodes = build_canonical_nodes(nodes, find)

    for n in nodes:
        n.setdefault("canonical_id", find(n["id"]))
        n.setdefault("locator", f"{n.get('source_id')}#{n.get('paragraph_id')}")
    for e in edges:
        e.setdefault("source_canonical", find(e.get("source")))
        e.setdefault("target_canonical", find(e.get("target")))
        e.setdefault("locator", f"{e.get('source_id')}#{e.get('paragraph_id')}")

    graph = {
        "nodes": natural_sorted(nodes, "id"),
        "edges": natural_sorted(edges, "id"),
        "canonical_nodes": canonical_nodes,
    }
    alignments = natural_sorted(alignments, "id")
    queries = natural_sorted(queries, "id")

    status = resolve_status(v["case_present"], v["case_ok"], len(nodes),
                            len(corpus["paragraphs"]), errors, len(bad_jsonl))

    # Build the full result document, honouring every output_contract key.
    result = {"case_id": case_id, "status": status}
    draft_values = {
        "graph": graph, "nodes": graph["nodes"], "edges": graph["edges"],
        "alignments": alignments, "queries": queries,
    }
    for key in contract_keys:
        if key in draft_values:
            result[key] = draft_values[key]
        elif key in meta:
            result[key] = meta[key]
        else:
            result[key] = [] if key.lower() in LISTISH_KEYS else None

    # Fixed extra fields.
    result["sources"] = meta.get("sources") if isinstance(meta.get("sources"), list) \
        else sources
    result["uncertainty"] = meta.get("uncertainty") if isinstance(meta.get("uncertainty"), list) \
        else []
    result["limitations"] = meta.get("limitations") if isinstance(meta.get("limitations"), list) \
        else []
    auto_limits = []
    if not corpus["paragraphs"]:
        auto_limits.append("corpus paragraph index unavailable; quotes unverified")
    if bad_jsonl:
        auto_limits.append(f"{len(bad_jsonl)} bad JSONL line(s) skipped")
    if warnings:
        auto_limits.append(f"{len(warnings)} validation warning(s); see validation.warnings")
    for item in auto_limits:
        if item not in result["limitations"]:
            result["limitations"].append(item)
    result["pending_human"] = meta.get("pending_human") if isinstance(meta.get("pending_human"), list) \
        else []

    state = load_json(os.path.join(work_dir, "state.json")) or {}
    change_log = list(state.get("log", [])) if isinstance(state.get("log"), list) else []
    if isinstance(meta.get("change_log"), list):
        change_log.extend(meta["change_log"])
    change_log.append({
        "ts": now_iso(), "event": "assemble", "status": status,
        "note": (f"nodes={len(nodes)} edges={len(edges)} alignments={len(alignments)} "
                 f"queries={len(queries)} errors={len(errors)} warnings={len(warnings)} "
                 f"bad_jsonl={len(bad_jsonl)}"),
    })
    result["change_log"] = change_log

    result["validation"] = {
        "errors": errors, "warnings": warnings, "bad_jsonl_lines": bad_jsonl,
        "corpus_paragraphs": len(corpus["paragraphs"]),
        "corpus_files": corpus["files"],
        "quote_checks": {
            "passed": _quote_passed,
            "total": len(nodes) + len(edges),
        },
    }
    result["runtime"] = {
        "started_at": started_at,
        "finished_at": now_iso(),
        "budget_seconds": budget_seconds,
        "max_requests": max_requests,
    }

    ensure_dir(output_dir)
    write_json(os.path.join(output_dir, "result.json"), result)
    export_artifacts(graph, alignments, queries, sources, output_dir, status,
                      errors, warnings, case_id)

    return {
        "case_id": case_id, "status": status, "nodes": len(nodes),
        "edges": len(edges), "alignments": len(alignments), "queries": len(queries),
        "errors": len(errors), "warnings": len(warnings),
        "bad_jsonl": len(bad_jsonl),
    }


# ---------------------------------------------------------------------------
# Artifact exporters
# ---------------------------------------------------------------------------

def _surface(n):
    s = n.get("surface")
    if isinstance(s, list):
        return "; ".join(str(x) for x in s)
    return s or ""


def export_graph_json(graph, path):
    write_json(path, graph)


def export_graph_csv(graph, path):
    """Edges table; node-level evidence goes to nodes.csv."""
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["edge_id", "edge_type", "source_id", "target_id",
                    "source_canonical", "target_canonical", "source_doc",
                    "paragraph_id", "evidence_strength", "speaker",
                    "condition", "quote"])
        for e in graph["edges"]:
            w.writerow([e.get("id"), e.get("type"), e.get("source"),
                        e.get("target"), e.get("source_canonical"),
                        e.get("target_canonical"), e.get("source_id"),
                        e.get("paragraph_id"), e.get("evidence_strength"),
                        e.get("speaker"), e.get("condition"), e.get("quote")])


def export_nodes_csv(graph, path):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["node_id", "type", "name", "surface", "canonical_id",
                    "source_id", "paragraph_id", "evidence_strength",
                    "speaker", "quote"])
        for n in graph["nodes"]:
            w.writerow([n.get("id"), n.get("type"), n.get("name"), _surface(n),
                        n.get("canonical_id"), n.get("source_id"),
                        n.get("paragraph_id"), n.get("evidence_strength"),
                        n.get("speaker"), n.get("quote")])


def export_graphml(graph, path):
    ns = "http://graphml.graphdrawing.org/xmlns"
    root = ET.Element("graphml", xmlns=ns)
    for kid, ktype, kind in [("n_type", "string", "node"), ("n_name", "string", "node"),
                             ("n_source", "string", "node"), ("n_para", "string", "node"),
                             ("n_locator", "string", "node"), ("n_strength", "string", "node"),
                             ("n_speaker", "string", "node"), ("n_surface", "string", "node"),
                             ("e_type", "string", "edge"), ("e_source_doc", "string", "edge"),
                             ("e_para", "string", "edge"), ("e_strength", "string", "edge"),
                             ("e_condition", "string", "edge"), ("e_note", "string", "edge")]:
        ET.SubElement(root, "key", id=kid, **{"for": kind,
                      "attr.name": kid[2:], "attr.type": ktype})
    g = ET.SubElement(root, "graph", id="G", edgedefault="directed")
    for n in graph["nodes"]:
        node = ET.SubElement(g, "node", id=str(n["id"]))
        for attr, val in [("n_type", n.get("type")), ("n_name", n.get("name")),
                          ("n_source", n.get("source_id")), ("n_para", n.get("paragraph_id")),
                          ("n_locator", n.get("locator")),
                          ("n_strength", n.get("evidence_strength")),
                          ("n_speaker", n.get("speaker")), ("n_surface", _surface(n))]:
            if val:
                ET.SubElement(node, "data", key=attr).text = str(val)
    for e in graph["edges"]:
        edge = ET.SubElement(g, "edge", id=str(e["id"]),
                             source=str(e["source"]), target=str(e["target"]))
        for attr, val in [("e_type", e.get("type")),
                          ("e_source_doc", e.get("source_id")),
                          ("e_para", e.get("paragraph_id")),
                          ("e_strength", e.get("evidence_strength")),
                          ("e_condition", e.get("condition")),
                          ("e_note", e.get("note"))]:
            if val:
                ET.SubElement(edge, "data", key=attr).text = str(val)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def export_evidence_cards(graph, alignments, path):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        for n in graph["nodes"]:
            fh.write(json.dumps({
                "kind": "node", "id": n.get("id"), "type": n.get("type"),
                "name": n.get("name"), "canonical_id": n.get("canonical_id"),
                "source_id": n.get("source_id"), "paragraph_id": n.get("paragraph_id"),
                "locator": n.get("locator"), "quote": n.get("quote"),
                "evidence_strength": n.get("evidence_strength"),
                "speaker": n.get("speaker"), "note": n.get("note"),
            }, ensure_ascii=False) + "\n")
        for e in graph["edges"]:
            fh.write(json.dumps({
                "kind": "edge", "id": e.get("id"), "type": e.get("type"),
                "source": e.get("source"), "target": e.get("target"),
                "source_id": e.get("source_id"), "paragraph_id": e.get("paragraph_id"),
                "locator": e.get("locator"), "quote": e.get("quote"),
                "evidence_strength": e.get("evidence_strength"),
                "speaker": e.get("speaker"), "note": e.get("note"),
            }, ensure_ascii=False) + "\n")
        for a in alignments:
            fh.write(json.dumps({
                "kind": "alignment", "id": a.get("id"), "node_a": a.get("node_a"),
                "node_b": a.get("node_b"), "decision": a.get("decision"),
                "basis": a.get("basis"), "evidence": a.get("evidence"),
            }, ensure_ascii=False) + "\n")


def _type_counts(nodes):
    counts = {}
    for n in nodes:
        counts[n.get("type")] = counts.get(n.get("type"), 0) + 1
    return counts


def export_report(graph, alignments, queries, sources, status, errors, warnings,
                  path, case_id=None):
    lines = ["# 文献知识图谱构建报告", "", "> 本文件由脚本自动生成，内容确定，仅时间戳变化。",
             "", f"- case_id: `{case_id or '未提供'}`",
             f"- status: `{status}`",
             f"- nodes: {len(graph['nodes'])}  edges: {len(graph['edges'])}  "
             f"alignments: {len(alignments)}  queries: {len(queries)}",
             f"- errors: {len(errors)}  warnings: {len(warnings)}",
             "", "## 节点类型分布", ""]
    for t, c in sorted(_type_counts(graph["nodes"]).items(), key=lambda kv: kv[0]):
        lines.append(f"- {t}: {c}")
    lines += ["", "## 节点清单", ""]
    for n in graph["nodes"]:
        lines.append(f"- [{n.get('type')}] `{n.get('id')}` {n.get('name')} "
                     f"({n.get('source_id')}#{n.get('paragraph_id')})")
    lines += ["", "## 边清单", ""]
    for e in graph["edges"]:
        lines.append(f"- `{e.get('id')}` {e.get('type')}: {e.get('source')} -> {e.get('target')}"
                     f" [{e.get('evidence_strength')}/{e.get('speaker')}]")
    lines += ["", "## 跨篇对齐", ""]
    for a in alignments:
        lines.append(f"- `{a.get('id')}` {a.get('node_a')} <-> {a.get('node_b')}: "
                     f"{a.get('decision')} — {a.get('basis')}")
    lines += ["", "## 查询", ""]
    for q in queries:
        lines.append(f"- `{q.get('id')}` {q.get('question')} "
                     f"(unknown={len(q.get('unknown', []))})")
    lines += ["", "## 校验", ""]
    if errors:
        lines.append("- 错误:")
        for x in errors:
            lines.append(f"  - {x}")
    if warnings:
        lines.append("- 警告:")
        for x in warnings:
            lines.append(f"  - {x}")
    if not errors and not warnings:
        lines.append("- 无错误、无警告")
    lines.append("")
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def export_artifacts(graph, alignments, queries, sources, output_dir, status,
                     errors, warnings, case_id=None):
    export_graph_json(graph, os.path.join(output_dir, "graph.json"))
    export_graph_csv(graph, os.path.join(output_dir, "graph.csv"))
    export_nodes_csv(graph, os.path.join(output_dir, "nodes.csv"))
    export_graphml(graph, os.path.join(output_dir, "graph.graphml"))
    export_evidence_cards(graph, alignments,
                          os.path.join(output_dir, "evidence_cards.jsonl"))
    export_report(graph, alignments, queries, sources, status, errors, warnings,
                  os.path.join(output_dir, "report.md"), case_id)
