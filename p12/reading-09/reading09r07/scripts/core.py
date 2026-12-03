#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core utilities for the literature-knowledge-graph skill.

Pure standard library. This module holds input discovery, tolerant JSON/JSONL
reading, source-text indexing, schema validation and status computation so that
``main.py`` stays a thin CLI and the same logic is reusable by ``selftest.py``.

Design goals (robustness variant):
  * every read is size-capped and encoding-tolerant; failures degrade, never crash
  * every write goes through :func:`write_json`, which never raises to the caller
  * verbatim quote checks are lenient (Unicode NFKC + whitespace normalisation)
    and distinguish "missing" (real mismatch) from "unverifiable" (material absent)
"""

import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ALLOWED_NODE_TYPES = ("researcher", "material", "method", "task", "metric", "conclusion")
ALLOWED_EDGE_TYPES = ("uses", "compares", "outperforms", "supports", "contradicts", "other")
ALLOWED_DECISIONS = ("merge", "keep_separate", "unresolved")
ALLOWED_SPEAKERS = ("author_self", "cited_other", "unknown")
ALLOWED_STRENGTHS = ("direct", "cited", "inferred", "unknown")

DEFAULT_CONTRACT_KEYS = ("graph", "queries", "alignments", "summary")
LISTISH_KEYS = {
    "nodes", "edges", "queries", "alignments", "sources", "uncertainty",
    "change_log", "errors", "limitations", "evidence", "pending_human",
    "degradations", "warnings", "bad_jsonl_lines",
}

MAX_INPUT_FILE_BYTES = 4 * 1024 * 1024   # skip and flag any input over 4 MiB
MAX_QUOTE_CHARS = 400                    # verbatim quote upper bound
MIN_QUERIES = 3                          # task requires >= 3 executed queries
MIN_SOURCES = 2                          # task supplies two independent papers

# Paragraph IDs are organisation-provided JATS ids, never PDF page labels.
PAGE_LIKE_RE = re.compile(
    r"(page\s*\d+|pp?\.\s*\d+|p\.\s*\d+|第\s*\d+\s*页|pdf\s*page\s*\d+|\d+\s*页)",
    re.IGNORECASE,
)

_PY_VERSION = "{}.{}.{}".format(*sys.version_info[:3])


def now_iso():
    """UTC ISO-8601 timestamp with timezone offset."""
    return datetime.now(timezone.utc).isoformat()


def python_version():
    return _PY_VERSION


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def classify(name):
    """Map a filename to a coarse input kind. Lowercased, order matters."""
    n = (name or "").lower()
    exact = {
        "case.json": "case",
        "task.md": "task",
        "task.txt": "task",
        "corpus-manifest.json": "manifest",
        "material.json": "material_index",
        "primary-material.json": "primary",
        "secondary-material.json": "secondary",
        "primary-publisher.xml": "primary_xml",
        "secondary-publisher.xml": "secondary_xml",
    }
    if n in exact:
        return exact[n]
    if n == "resources.yaml" or n.endswith("resources.yaml"):
        return "resources"
    if n.endswith(".pdf"):
        return "pdf"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".xml"):
        return "xml"
    if n.endswith(".md") or n.endswith(".txt"):
        return "markdown"
    return "other"


def discover_inputs(input_dir):
    """Walk ``input_dir`` and return file records without reading contents.

    Never raises: a missing directory simply yields an empty list.
    """
    found = []
    if not input_dir or not os.path.isdir(input_dir):
        return found
    try:
        entries = os.walk(input_dir)
    except OSError:
        return found
    for root, _dirs, files in entries:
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
                "oversized": size > MAX_INPUT_FILE_BYTES,
            })
    return found


# ---------------------------------------------------------------------------
# Tolerant reading
# ---------------------------------------------------------------------------

def read_text(path, max_bytes=MAX_INPUT_FILE_BYTES):
    """Read a text file robustly. Returns ``(text, error)`` where ``error`` is
    an empty string on success and a short reason otherwise."""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", "stat_failed:" + str(exc)
    if max_bytes and size > max_bytes:
        return "", "oversized_file:{:d}_bytes".format(size)
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return "", "read_failed:" + str(exc)
    if max_bytes and len(raw) > max_bytes:
        return "", "oversized_file"
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), ""
        except (UnicodeDecodeError, ValueError):
            continue
    return raw.decode("utf-8", errors="replace"), "replaced_encoding"


def load_json(path, max_bytes=MAX_INPUT_FILE_BYTES):
    """Strict JSON load: raises ``ValueError`` on any problem."""
    text, err = read_text(path, max_bytes)
    if err:
        raise ValueError(err)
    return json.loads(text)


def load_json_quiet(path, max_bytes=MAX_INPUT_FILE_BYTES):
    """JSON load that returns ``(obj, error)`` and never raises."""
    try:
        return load_json(path, max_bytes), ""
    except Exception as exc:  # noqa: BLE001 - degradation path
        return None, str(exc)


def read_jsonl(path, max_bytes=MAX_INPUT_FILE_BYTES):
    """Read a JSONL draft. Returns ``(items, bad_lines)``.

    Malformed lines are collected (with 1-based line numbers) and skipped so the
    remaining draft is still usable.
    """
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    text, err = read_text(path, max_bytes)
    if err:
        bad.append({"line": 0, "file": os.path.basename(path), "error": err})
        return items, bad
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            bad.append({"line": i, "file": os.path.basename(path), "error": str(exc)})
    return items, bad


# ---------------------------------------------------------------------------
# Case contract
# ---------------------------------------------------------------------------

def load_case(input_dir):
    """Read ``/input/case.json``. Returns a dict with ``case_id``, ``contract_keys``,
    ``raw`` and ``ok``. Never raises."""
    path = os.path.join(input_dir, "case.json") if input_dir else "case.json"
    case_id, keys, raw, ok = None, list(DEFAULT_CONTRACT_KEYS), None, False
    if os.path.isfile(path):
        obj, err = load_json_quiet(path)
        if obj is None:
            raw, ok = None, False
        else:
            raw, ok = obj, True
        if isinstance(obj, dict):
            case_id = _first(obj, ("case_id", "id", "caseId", "challenge_id"))
            contract = obj.get("output_contract") or obj.get("outputContract")
            if isinstance(contract, dict):
                keys = [k for k in contract.keys() if isinstance(k, str)]
            elif isinstance(contract, list):
                keys = [k for k in contract if isinstance(k, str)]
            if not keys:
                keys = list(DEFAULT_CONTRACT_KEYS)
    return {"case_id": case_id, "contract_keys": keys, "raw": raw, "ok": ok}


def _first(obj, keys):
    """First non-empty value among ``keys`` of a dict, else ``None``."""
    if not isinstance(obj, dict):
        return None
    for k in keys:
        v = obj.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


# ---------------------------------------------------------------------------
# Source text indexing (for verbatim quote checks and source inventory)
# ---------------------------------------------------------------------------

def iter_paragraphs(obj):
    """Yield ``(paragraph_id, text)`` from common paragraph JSON shapes.

    Handles both flat ``{"id": ..., "text": ...}`` records and nested containers
    such as ``{"paragraphs": [...]}``. Never raises.
    """
    if isinstance(obj, dict):
        pid = _first(obj, ("paragraph_id", "para_id", "pid", "id"))
        text = _first(obj, ("text", "body", "content", "paragraph"))
        if isinstance(text, list):
            text = " ".join(str(x) for x in text)
        if pid is not None and isinstance(text, str) and text.strip():
            yield str(pid), text
            return
        for value in obj.values():
            for item in iter_paragraphs(value):
                yield item
    elif isinstance(obj, list):
        for value in obj:
            for item in iter_paragraphs(value):
                yield item


def parse_manifest(input_dir):
    """Best-effort parse of ``corpus-manifest.json`` keyed by source id (DOI first)."""
    path = os.path.join(input_dir, "corpus-manifest.json") if input_dir else "corpus-manifest.json"
    if not os.path.isfile(path):
        return {}
    obj, _err = load_json_quiet(path)
    if obj is None:
        return {}
    entries = []
    if isinstance(obj, list):
        entries = obj
    elif isinstance(obj, dict):
        for key in ("sources", "items", "papers", "documents", "entries", "materials"):
            if isinstance(obj.get(key), list):
                entries = obj[key]
                break
        if not entries and all(isinstance(v, dict) for v in obj.values()):
            entries = list(obj.values())
    manifest = {}
    for it in entries:
        if not isinstance(it, dict):
            continue
        sid = _first(it, ("source_id", "doi", "DOI", "id", "key"))
        if sid is None:
            continue
        manifest[str(sid)] = it
    return manifest


def _manifest_sid_for_file(manifest, filename):
    """Guess which manifest source id a material file belongs to."""
    low = (filename or "").lower()
    for sid, info in manifest.items():
        if not isinstance(info, dict):
            continue
        for key in ("filename", "path", "file", "name", "material"):
            v = info.get(key)
            if isinstance(v, str) and v and v.lower() in low:
                return sid
    if "primary" in low:
        for sid, info in manifest.items():
            blob = (sid + " " + json.dumps(info, ensure_ascii=False, default=str)).lower()
            if "primary" in blob or "paper_1" in blob or "paper1" in blob:
                return sid
    if "secondary" in low:
        for sid, info in manifest.items():
            blob = (sid + " " + json.dumps(info, ensure_ascii=False, default=str)).lower()
            if "secondary" in blob or "paper_2" in blob or "paper2" in blob:
                return sid
    items = list(manifest.keys())
    if "primary" in low and items:
        return items[0]
    if "secondary" in low and len(items) > 1:
        return items[1]
    return None


def build_source_map(input_dir):
    """Index material text by source id.

    Returns ``{source_id: {"files": [...], "text": ..., "paragraph_ids": set,
    "readable": bool, "error": ...}}``. Unreadable and oversized files appear as
    ``readable=False`` entries so downstream can degrade without crashing.
    """
    found = discover_inputs(input_dir)
    manifest = parse_manifest(input_dir)
    source_map = {}
    for f in found:
        if f["kind"] not in ("primary", "secondary", "material_index", "json"):
            continue
        key = "file:" + f["name"]
        if f["oversized"]:
            source_map.setdefault(key, _empty_source([f["path"]], "oversized_file", False))
            continue
        obj, err = load_json_quiet(f["path"])
        if obj is None:
            source_map.setdefault(key, _empty_source([f["path"]], err or "unreadable_json", False))
            continue
        sid = _first(obj, ("source_id", "doi", "DOI", "source", "paper_id"))
        if sid is None:
            sid = _manifest_sid_for_file(manifest, f["name"])
        if sid is None:
            sid = key
        sid = str(sid)
        paras = list(iter_paragraphs(obj))
        text = " ".join(t for _pid, t in paras)
        pids = set(p for p, _t in paras)
        entry = source_map.setdefault(sid, _empty_source([], None, True))
        entry["files"].append(f["path"])
        if text:
            entry["text"] = (entry["text"] + " " + text) if entry["text"] else text
        entry["paragraph_ids"] |= pids
        if sid.startswith("file:"):
            entry["attributed"] = False
    return source_map


def _empty_source(files, error, readable):
    return {
        "files": list(files),
        "text": "",
        "paragraph_ids": set(),
        "readable": readable,
        "error": error,
        "attributed": True,
    }


# ---------------------------------------------------------------------------
# Text normalisation and verbatim matching
# ---------------------------------------------------------------------------

def normalize_ws(s):
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = s.replace("\u00a0", " ").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()


def quote_occurs(quote, text):
    """Lenient verbatim containment: normalised first, then whitespace-stripped."""
    q = normalize_ws(quote)
    t = normalize_ws(text)
    if not q:
        return False
    if q in t:
        return True
    qs = re.sub(r"\s+", "", q)
    ts = re.sub(r"\s+", "", t)
    return bool(qs) and qs in ts


def _check_quote(sid, quote, source_map):
    """Return one of ``ok``, ``missing``, ``unverifiable``, ``elsewhere``."""
    if not source_map:
        return "unverifiable"
    if sid in source_map:
        entry = source_map[sid]
        if not entry.get("readable") or not entry.get("text"):
            return "unverifiable"
        return "ok" if quote_occurs(quote, entry["text"]) else "missing"
    for entry in source_map.values():
        if entry.get("readable") and entry.get("text") and quote_occurs(quote, entry["text"]):
            return "elsewhere"
    return "unverifiable"


# ---------------------------------------------------------------------------
# Draft validation
# ---------------------------------------------------------------------------

def validate_drafts(drafts, source_map, min_queries=MIN_QUERIES, min_sources=MIN_SOURCES):
    """Validate nodes/edges/alignments/queries against the schema.

    Returns ``{"errors": [...], "warnings": [...], "bad_jsonl_lines": [...],
    "counts": {...}}``. Errors flag content the Agent must fix; warnings record
    verifiability or completeness gaps that do not block export.
    """
    errors, warnings = [], []
    for label, raw in (("nodes", drafts.get("nodes", [])), ("edges", drafts.get("edges", [])),
                       ("alignments", drafts.get("alignments", [])), ("queries", drafts.get("queries", []))):
        non_dict = sum(1 for x in raw if not isinstance(x, dict))
        if non_dict:
            warnings.append("%s: %d non-object line(s) ignored" % (label, non_dict))
    nodes = [n for n in drafts.get("nodes", []) if isinstance(n, dict)]
    edges = [e for e in drafts.get("edges", []) if isinstance(e, dict)]
    alignments = [a for a in drafts.get("alignments", []) if isinstance(a, dict)]
    queries = [q for q in drafts.get("queries", []) if isinstance(q, dict)]
    bad = list(drafts.get("bad_jsonl_lines", []))

    node_ids, seen_nodes = set(), set()
    for n in nodes:
        nid = n.get("id")
        if not nid:
            errors.append("node missing id")
            continue
        nid = str(nid)
        if nid in seen_nodes:
            errors.append("duplicate node id: " + nid)
        seen_nodes.add(nid)
        node_ids.add(nid)
        if n.get("type") not in ALLOWED_NODE_TYPES:
            errors.append("node %s has invalid type %r" % (nid, n.get("type")))
        for field in ("name", "source_id", "paragraph_id", "quote"):
            if not n.get(field):
                errors.append("node %s missing %s" % (nid, field))
        _check_evidence(errors, warnings, "node", nid, n, source_map)

    seen_edges = set()
    for e in edges:
        eid = e.get("id")
        if not eid:
            errors.append("edge missing id")
            continue
        eid = str(eid)
        if eid in seen_edges:
            errors.append("duplicate edge id: " + eid)
        seen_edges.add(eid)
        etype = e.get("type")
        if etype not in ALLOWED_EDGE_TYPES:
            errors.append("edge %s has invalid type %r" % (eid, etype))
        if etype == "other" and not e.get("note"):
            warnings.append("edge %s type 'other' lacks a note" % eid)
        for field in ("source", "target", "source_id", "paragraph_id", "quote"):
            if not e.get(field):
                errors.append("edge %s missing %s" % (eid, field))
        for endpoint in ("source", "target"):
            if e.get(endpoint) and str(e.get(endpoint)) not in node_ids:
                warnings.append("edge %s %s %r not found in nodes" % (eid, endpoint, e.get(endpoint)))
        _check_evidence(errors, warnings, "edge", eid, e, source_map)

    seen_align = set()
    for a in alignments:
        aid = a.get("id")
        if not aid:
            errors.append("alignment missing id")
            continue
        aid = str(aid)
        if aid in seen_align:
            errors.append("duplicate alignment id: " + aid)
        seen_align.add(aid)
        if a.get("decision") not in ALLOWED_DECISIONS:
            errors.append("alignment %s has invalid decision %r" % (aid, a.get("decision")))
        for field in ("node_a", "node_b", "basis"):
            if not a.get(field):
                warnings.append("alignment %s missing %s" % (aid, field))
        if a.get("decision") == "merge" and not a.get("basis"):
            errors.append("alignment %s merge lacks a basis" % aid)

    seen_queries = set()
    for q in queries:
        qid = q.get("id") or q.get("question")
        if qid in seen_queries:
            warnings.append("duplicate query id: %r" % qid)
        seen_queries.add(qid)
        for field in ("question", "method"):
            if not q.get(field):
                errors.append("query %r missing %s" % (qid, field))
        if not (q.get("evidence") or q.get("result_nodes") or q.get("result_edges")):
            warnings.append("query %r has no evidence or result subgraph" % qid)
        if "unknown" not in q:
            warnings.append("query %r lacks an 'unknown' field" % qid)

    distinct_sources = {str(n.get("source_id")) for n in nodes if n.get("source_id")}
    if len(distinct_sources) < min_sources:
        warnings.append(
            "only %d distinct source_id(s) among nodes; cross-paper coverage incomplete (expect >= %d)"
            % (len(distinct_sources), min_sources)
        )
    if len(queries) < min_queries:
        warnings.append("only %d queries; at least %d required" % (len(queries), min_queries))

    return {
        "errors": errors,
        "warnings": warnings,
        "bad_jsonl_lines": bad,
        "counts": {
            "nodes": len(nodes),
            "edges": len(edges),
            "alignments": len(alignments),
            "queries": len(queries),
            "distinct_sources": len(distinct_sources),
        },
    }


def _check_evidence(errors, warnings, kind, ident, item, source_map):
    quote = item.get("quote")
    pid = item.get("paragraph_id")
    sid = item.get("source_id")
    if isinstance(quote, str) and len(quote) > MAX_QUOTE_CHARS:
        warnings.append("%s %s quote exceeds %d chars" % (kind, ident, MAX_QUOTE_CHARS))
    if isinstance(pid, str) and PAGE_LIKE_RE.search(pid):
        errors.append("%s %s paragraph_id looks like a PDF page: %r" % (kind, ident, pid))
    if isinstance(quote, str) and quote.strip():
        verdict = _check_quote(sid, quote, source_map)
        if verdict == "missing":
            errors.append("%s %s quote does not occur verbatim in %r" % (kind, ident, sid))
        elif verdict == "unverifiable":
            warnings.append("%s %s quote unverifiable (%r not readable)" % (kind, ident, sid))
        elif verdict == "elsewhere":
            warnings.append(
                "%s %s source_id %r not attributed; quote found in available material" % (kind, ident, sid)
            )
    if isinstance(pid, str) and pid and sid in source_map:
        entry = source_map[sid]
        if entry.get("readable") and entry.get("paragraph_ids") and pid not in entry["paragraph_ids"]:
            warnings.append("%s %s paragraph_id %r not present in indexed paragraphs of %r" % (kind, ident, pid, sid))


# ---------------------------------------------------------------------------
# Status computation
# ---------------------------------------------------------------------------

def compute_status(case_ok, has_material, has_any_input, validation, counts):
    """Pick an honest status: ``ok | partial | insufficient_evidence | input_error``."""
    if not has_any_input:
        return "insufficient_evidence"
    if not case_ok and not has_material:
        return "input_error"
    if not has_material:
        return "insufficient_evidence"
    if validation["errors"] or validation.get("bad_jsonl_lines"):
        return "partial"
    if not case_ok:
        return "partial"
    if counts["queries"] < MIN_QUERIES or counts["distinct_sources"] < MIN_SOURCES:
        return "partial"
    return "ok"


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------

def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    """Write JSON with a trailing newline; swallow OSError and report it instead.

    Returns ``(ok, error)`` so callers can degrade without crashing.
    """
    try:
        ensure_dir(os.path.dirname(path) or ".")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return True, ""
    except OSError as exc:
        return False, str(exc)


def write_text(path, text):
    try:
        ensure_dir(os.path.dirname(path) or ".")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return True, ""
    except OSError as exc:
        return False, str(exc)
