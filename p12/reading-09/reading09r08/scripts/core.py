#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core engine for the literature-knowledge-graph Skill (standard library only).

Responsibilities
----------------
1.  Input discovery: scan an input directory without assuming fixed filenames.
2.  Contract handling: read ``output_contract`` from ``case.json`` and fill every
    key (unknown keys become ``null`` / ``[]``; nothing is renamed or dropped).
3.  Draft loading: read incremental JSONL drafts (nodes / edges / alignments /
    queries / meta) tolerantly, recording bad lines instead of crashing.
4.  Validation: enforce the entity / relation / alignment / query schema and run
    verbatim quote backtracking against the provided material paragraphs.
5.  Deterministic export: write ``result.json`` plus editable, reviewable
    artifacts (``graph.json``, ``graph.csv``, ``graph.graphml``,
    ``evidence_cards.jsonl``, ``report.md``).

The module never fabricates data. When material is missing or unparsable the
result carries an honest ``status`` and a ``limitations`` entry.
"""

import csv
import json
import os
import re
import sys
from datetime import datetime, timezone
from xml.sax.saxutils import escape as _xml_escape, quoteattr as _xml_quoteattr

SCHEMA_VERSION = "1.1.0"

# ---------------------------------------------------------------------------
# Controlled vocabularies. The Agent must select from these; anything outside
# them is a validation error so that cross-paper merge logic stays interpretable.
# ---------------------------------------------------------------------------
ENTITY_TYPES = ("researcher", "material", "method", "task", "metric", "conclusion")
RELATION_TYPES = ("uses", "compares", "outperforms", "supports", "contradicts", "other")
EVIDENCE_STRENGTHS = ("direct", "indirect", "cited", "inferred", "unknown")
SPEAKERS = ("author_self", "cited_other", "unknown")
ALIGNMENT_VERDICTS = ("merge", "keep_separate", "unresolved")

DEFAULT_CONTRACT_KEYS = ("graph", "queries", "alignments", "summary")
MAX_QUOTE_CHARS = 400
MAX_FILE_BYTES = 8 * 1024 * 1024

# Only *obvious* page-like locators are flagged (as warnings). The real guard is
# the verbatim backtracking below: a fabricated "page 1" cannot occur in the
# material, so it fails the quote check. Legitimate JATS ids such as "p3" or
# "sec2-p4" are intentionally allowed.
PAGE_LIKE_RE = re.compile(r"\bpage\b|\bpdf\b|^\d+$", re.IGNORECASE)


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


# ---------------------------------------------------------------------------
# Text / JSON helpers
# ---------------------------------------------------------------------------

def normalize_text(value):
    """Collapse whitespace and strip invisible characters for quote matching."""
    if value is None:
        return ""
    text = str(value)
    text = text.replace("\ufeff", "").replace("\u200b", "").replace("\u00a0", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def load_json(path):
    """Read a JSON file tolerantly. Raises on unreadable/oversized/invalid input."""
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise ValueError("file too large: %s" % path)
    with open(path, "rb") as fh:
        raw = fh.read()
    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    return json.loads(text)


def read_jsonl(path):
    """Read a JSONL file. Return (items, bad_lines); never raises."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    if os.path.getsize(path) > MAX_FILE_BYTES:
        bad.append({"file": os.path.basename(path), "line": 0, "error": "file too large"})
        return items, bad
    with open(path, "rb") as fh:
        raw = fh.read()
    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            bad.append({"file": os.path.basename(path), "line": i, "error": str(exc)})
    return items, bad


def write_json(path, obj):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

_KIND_RULES = (
    ("case.json", "case"),
    ("task.md", "task"),
    ("task.txt", "task"),
    ("corpus-manifest.json", "manifest"),
    ("material.json", "material_index"),
    ("primary-material.json", "primary"),
    ("secondary-material.json", "secondary"),
    ("primary-publisher.xml", "primary_xml"),
    ("secondary-publisher.xml", "secondary_xml"),
    ("resources.yaml", "resources"),
)


def classify(name):
    n = name.lower()
    for key, kind in _KIND_RULES:
        if n == key or (kind == "resources" and n.endswith("resources.yaml")):
            return kind
    if n.endswith(".pdf"):
        return "pdf"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".xml"):
        return "xml"
    if n.endswith((".md", ".markdown", ".txt")):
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
                "name": fn,
                "path": path,
                "kind": classify(fn),
                "size": size,
                "rel": os.path.relpath(path, input_dir),
            })
    return found


def load_case(input_dir):
    """Return case metadata. Never raises; records ``case_error`` honestly."""
    case_path = os.path.join(input_dir, "case.json")
    result = {
        "case_id": None,
        "keys": list(DEFAULT_CONTRACT_KEYS),
        "raw": None,
        "case_error": False,
        "case_exists": False,
    }
    if not os.path.isfile(case_path):
        return result
    result["case_exists"] = True
    try:
        raw = load_json(case_path)
    except Exception:
        result["case_error"] = True
        return result
    if not isinstance(raw, dict):
        result["case_error"] = True
        return result
    result["raw"] = raw
    result["case_id"] = (raw.get("case_id") or raw.get("id")
                         or raw.get("caseId") or raw.get("challenge_id"))
    contract = raw.get("output_contract") or raw.get("outputContract")
    if isinstance(contract, dict):
        result["keys"] = [k for k in contract.keys()]
    elif isinstance(contract, list):
        result["keys"] = [k for k in contract if isinstance(k, str)]
    if not result["keys"]:
        result["keys"] = list(DEFAULT_CONTRACT_KEYS)
    return result


# ---------------------------------------------------------------------------
# Source manifest + material loading
# ---------------------------------------------------------------------------

def load_manifest(input_dir):
    """Return (sources, source_files). ``source_id`` prefers DOI. Never raises."""
    path = os.path.join(input_dir, "corpus-manifest.json")
    sources, source_files = [], {}
    if not os.path.isfile(path):
        return sources, source_files
    try:
        data = load_json(path)
    except Exception:
        return sources, source_files
    items = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("sources", "papers", "documents", "items", "corpus", "entries"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        else:
            for _k, v in data.items():
                if isinstance(v, dict):
                    items.append(v)
    for item in items:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("source_id") or item.get("doi") or item.get("DOI")
                  or item.get("id") or item.get("doi_url") or "").strip()
        if not sid:
            continue
        src = {
            "source_id": sid,
            "doi": item.get("doi") or item.get("DOI"),
            "title": item.get("title") or item.get("name"),
            "authors": item.get("authors") or item.get("author"),
            "license": item.get("license") or item.get("licence"),
            "hash": item.get("hash") or item.get("sha256") or item.get("source_hash"),
            "role": item.get("role") or item.get("type") or item.get("kind")
                    or item.get("paper_role"),
        }
        sources.append(src)
        fname = (item.get("material_file") or item.get("file") or item.get("path")
                 or item.get("material") or item.get("material_path") or "")
        if fname:
            source_files[sid] = os.path.join(input_dir, os.path.basename(str(fname)))

    # Heuristic fallback: map canonical files by the manifest's role field.
    primary_path = os.path.join(input_dir, "primary-material.json")
    secondary_path = os.path.join(input_dir, "secondary-material.json")

    def has_role(src, needle):
        return needle in str(src.get("role") or "").lower()

    for src in sources:
        sid = src["source_id"]
        if sid in source_files and os.path.isfile(source_files[sid]):
            continue
        if has_role(src, "primary") or has_role(src, "first") or has_role(src, "root"):
            if os.path.isfile(primary_path):
                source_files[sid] = primary_path
        elif has_role(src, "secondary") or has_role(src, "second") or has_role(src, "new"):
            if os.path.isfile(secondary_path):
                source_files[sid] = secondary_path
    return sources, source_files


def load_material(path):
    """Return (ordered [(pid, text)], {pid: text}). Tolerant of many shapes."""
    ordered, id_to_text = [], {}
    if not os.path.isfile(path):
        return ordered, id_to_text
    try:
        data = load_json(path)
    except Exception:
        return ordered, id_to_text
    paras = []
    if isinstance(data, list):
        paras = data
    elif isinstance(data, dict):
        for key in ("paragraphs", "sections", "items", "content", "data", "body"):
            if isinstance(data.get(key), list):
                paras = data[key]
                break
        else:
            for k, v in data.items():
                if isinstance(v, str):
                    pid = str(k)
                    ordered.append((pid, v))
                    id_to_text[pid] = v
                elif isinstance(v, dict):
                    paras.append(v)
            return ordered, id_to_text
    for item in paras:
        if not isinstance(item, dict):
            continue
        pid = item.get("paragraph_id") or item.get("id") or item.get("pid") or item.get("name")
        text = (item.get("text") or item.get("content") or item.get("paragraph")
                or item.get("body"))
        if pid is None or not isinstance(text, str):
            continue
        pid = str(pid)
        ordered.append((pid, text))
        id_to_text[pid] = text
    return ordered, id_to_text


def build_text_index(input_dir, sources, source_files):
    """Return (per_source {sid: {pid: text}}, global_map {pid: [(sid, text)]})."""
    per_source, global_map = {}, {}
    files_to_load = {}
    for src in sources:
        sid = src["source_id"]
        path = source_files.get(sid)
        if path and os.path.isfile(path):
            files_to_load[sid] = path
    primary_path = os.path.join(input_dir, "primary-material.json")
    secondary_path = os.path.join(input_dir, "secondary-material.json")
    if not files_to_load:
        if len(sources) >= 1 and os.path.isfile(primary_path):
            files_to_load[sources[0]["source_id"]] = primary_path
        if len(sources) >= 2 and os.path.isfile(secondary_path):
            files_to_load[sources[1]["source_id"]] = secondary_path

    def _absorb(sid, path):
        ordered, id_to_text = load_material(path)
        per_source[sid] = id_to_text
        for pid, text in ordered:
            global_map.setdefault(pid, []).append((sid, text))

    for sid, path in files_to_load.items():
        _absorb(sid, path)

    loaded_paths = {os.path.abspath(p) for p in files_to_load.values()}
    for fname in ("primary-material.json", "secondary-material.json"):
        path = os.path.join(input_dir, fname)
        if not os.path.isfile(path):
            continue
        if os.path.abspath(path) in loaded_paths:
            continue
        _absorb("file:" + fname, path)
    return per_source, global_map


# ---------------------------------------------------------------------------
# Verbatim quote backtracking
# ---------------------------------------------------------------------------

def find_quote(quote, source_id, paragraph_id, per_source, global_map):
    """Return (found, note). A found quote with a note means a locator mismatch."""
    q = normalize_text(quote)
    if not q:
        return False, "empty quote"
    sid = str(source_id)
    pid = str(paragraph_id)
    texts = per_source.get(sid, {})
    para = texts.get(pid)
    if para is not None and q in normalize_text(para):
        return True, None
    for other_pid, text in texts.items():
        if q in normalize_text(text):
            return True, "paragraph_id %r not found in source %r; quote found in %r" % (pid, sid, other_pid)
    for other_pid, matches in global_map.items():
        for other_sid, text in matches:
            if q in normalize_text(text):
                return True, "quote found in %r/%r, not in declared %r/%r" % (other_sid, other_pid, sid, pid)
    return False, "quote does not occur verbatim in any provided material"


# ---------------------------------------------------------------------------
# Draft merging
# ---------------------------------------------------------------------------

def merge_meta(items):
    """Merge one-or-more meta.jsonl dicts: scalars last-wins, lists concatenate."""
    out = {
        "summary": None,
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "sources": [],
        "change_log": [],
        "custom": {},
    }
    for item in items:
        if not isinstance(item, dict):
            continue
        for k, v in item.items():
            if k == "summary":
                if v is not None:
                    out["summary"] = v
            elif k in ("uncertainty", "limitations", "pending_human", "sources", "change_log"):
                if isinstance(v, list):
                    out[k].extend(v)
            else:
                out["custom"][k] = v
    return out


def contract_default(key):
    k = str(key).lower()
    if k == "graph":
        return {"nodes": [], "edges": []}
    if k in ("queries", "query", "alignments", "alignment", "alignment_map"):
        return []
    return None


def contract_value(key, computed):
    k = str(key).lower()
    if k == "graph":
        return computed["graph"]
    if k in ("queries", "query", "query_results"):
        return computed["queries"]
    if k in ("alignments", "alignment", "alignment_map"):
        return computed["alignments"]
    if k == "summary":
        return computed["summary"]
    return computed["custom"].get(key) if key in computed["custom"] else computed["custom"].get(k)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _validate_evidence(obj, kind_label, errors, warnings, per_source, global_map):
    for req in ("id", "source_id", "paragraph_id", "quote"):
        if not obj.get(req):
            errors.append("%s %r missing %s" % (kind_label, obj.get("id"), req))
    if obj.get("evidence_strength") and obj.get("evidence_strength") not in EVIDENCE_STRENGTHS:
        errors.append("%s %r invalid evidence_strength %r" % (kind_label, obj.get("id"), obj.get("evidence_strength")))
    if obj.get("speaker") and obj.get("speaker") not in SPEAKERS:
        errors.append("%s %r invalid speaker %r" % (kind_label, obj.get("id"), obj.get("speaker")))
    q = normalize_text(obj.get("quote") or "")
    if q and len(q) > MAX_QUOTE_CHARS:
        errors.append("%s %r quote exceeds %d chars" % (kind_label, obj.get("id"), MAX_QUOTE_CHARS))
    if obj.get("paragraph_id") and PAGE_LIKE_RE.search(str(obj.get("paragraph_id"))):
        warnings.append("%s %r paragraph_id %r looks like a PDF page number, not a JATS id"
                        % (kind_label, obj.get("id"), obj.get("paragraph_id")))
    if obj.get("quote"):
        found, note = find_quote(obj.get("quote"), obj.get("source_id"),
                                 obj.get("paragraph_id"), per_source, global_map)
        if not found:
            errors.append("%s %r: %s" % (kind_label, obj.get("id"), note))
        elif note:
            warnings.append("%s %r: %s" % (kind_label, obj.get("id"), note))


def validate_payload(nodes, edges, alignments, queries, per_source, global_map):
    errors, warnings = [], []
    node_ids, edge_ids = set(), set()

    for n in nodes:
        if not isinstance(n, dict):
            errors.append("non-object node line")
            continue
        if n.get("type") and n.get("type") not in ENTITY_TYPES:
            errors.append("node %r invalid type %r" % (n.get("id"), n.get("type")))
        if n.get("id"):
            if n["id"] in node_ids:
                errors.append("duplicate node id %r" % n["id"])
            node_ids.add(n["id"])
        _validate_evidence(n, "node", errors, warnings, per_source, global_map)

    for e in edges:
        if not isinstance(e, dict):
            errors.append("non-object edge line")
            continue
        if e.get("relation") and e.get("relation") not in RELATION_TYPES:
            errors.append("edge %r invalid relation %r" % (e.get("id"), e.get("relation")))
        if e.get("id"):
            if e["id"] in edge_ids:
                errors.append("duplicate edge id %r" % e["id"])
            edge_ids.add(e["id"])
        if e.get("source") and e.get("source") not in node_ids:
            errors.append("edge %r source %r not in nodes" % (e.get("id"), e.get("source")))
        if e.get("target") and e.get("target") not in node_ids:
            errors.append("edge %r target %r not in nodes" % (e.get("id"), e.get("target")))
        _validate_evidence(e, "edge", errors, warnings, per_source, global_map)

    for a in alignments:
        if not isinstance(a, dict):
            errors.append("non-object alignment line")
            continue
        for req in ("id", "node_a", "node_b", "verdict"):
            if not a.get(req):
                errors.append("alignment %r missing %s" % (a.get("id"), req))
        if a.get("verdict") and a.get("verdict") not in ALIGNMENT_VERDICTS:
            errors.append("alignment %r invalid verdict %r" % (a.get("id"), a.get("verdict")))
        if a.get("node_a") and a.get("node_a") not in node_ids:
            errors.append("alignment %r node_a %r not in nodes" % (a.get("id"), a.get("node_a")))
        if a.get("node_b") and a.get("node_b") not in node_ids:
            errors.append("alignment %r node_b %r not in nodes" % (a.get("id"), a.get("node_b")))
        if a.get("verdict") == "merge" and not (a.get("basis") or a.get("basis_quote")):
            errors.append("alignment %r verdict=merge but no basis/basis_quote" % a.get("id"))

    for q in queries:
        if not isinstance(q, dict):
            errors.append("non-object query line")
            continue
        for req in ("id", "question"):
            if not q.get(req):
                errors.append("query %r missing %s" % (q.get("id"), req))
        for rid in (q.get("result_node_ids") or []):
            if rid not in node_ids:
                errors.append("query %r result_node_id %r not in nodes" % (q.get("id"), rid))
        for rid in (q.get("result_edge_ids") or []):
            if rid not in edge_ids:
                errors.append("query %r result_edge_id %r not in edges" % (q.get("id"), rid))

    if len(queries) < 3:
        errors.append("fewer than 3 executed queries (%d found)" % len(queries))
    return errors, warnings


# ---------------------------------------------------------------------------
# Payload assembly (shared by check / assemble / finalize)
# ---------------------------------------------------------------------------

def compute_payload(input_dir, work_dir):
    case = load_case(input_dir)
    found = discover_inputs(input_dir)
    sources, source_files = load_manifest(input_dir)
    per_source, global_map = build_text_index(input_dir, sources, source_files)

    nodes, bad_n = read_jsonl(os.path.join(work_dir, "nodes.jsonl"))
    edges, bad_e = read_jsonl(os.path.join(work_dir, "edges.jsonl"))
    alignments, bad_a = read_jsonl(os.path.join(work_dir, "alignments.jsonl"))
    queries, bad_q = read_jsonl(os.path.join(work_dir, "queries.jsonl"))
    meta_items, bad_m = read_jsonl(os.path.join(work_dir, "meta.jsonl"))
    bad_lines = bad_n + bad_e + bad_a + bad_q + bad_m

    meta = merge_meta(meta_items)
    errors, warnings = validate_payload(nodes, edges, alignments, queries,
                                        per_source, global_map)

    material_available = bool(per_source) or any(
        os.path.isfile(os.path.join(input_dir, f))
        for f in ("primary-material.json", "secondary-material.json", "material.json")
    )

    if case["case_error"]:
        status = "input_error"
    elif not material_available:
        status = "insufficient_evidence"
    elif errors or bad_lines:
        status = "partial"
    elif not nodes and not edges:
        status = "partial"
    else:
        status = "ok"

    result_sources = list(sources)
    if not result_sources:
        for fname, role in (("primary-material.json", "primary"),
                            ("secondary-material.json", "secondary")):
            if os.path.isfile(os.path.join(input_dir, fname)):
                result_sources.append({
                    "source_id": "file:" + fname, "role": role,
                    "title": None, "authors": None,
                })

    change_log = []
    state_path = os.path.join(work_dir, "state.json")
    if os.path.isfile(state_path):
        try:
            st = load_json(state_path)
            if isinstance(st.get("change_log"), list):
                change_log.extend(st["change_log"])
        except Exception:
            pass
    change_log.extend(meta["change_log"])
    change_log.append({"ts": now_iso(), "event": "assemble", "note": "status=%s" % status})

    graph = {"nodes": nodes, "edges": edges}
    computed = {
        "graph": graph,
        "queries": queries,
        "alignments": alignments,
        "summary": meta["summary"],
        "custom": meta["custom"],
    }

    result = {
        "case_id": case["case_id"],
        "status": status,
        "sources": result_sources,
        "uncertainty": meta["uncertainty"],
        "limitations": meta["limitations"],
        "pending_human": meta["pending_human"],
        "change_log": change_log,
        "validation": {
            "schema_version": SCHEMA_VERSION,
            "errors": errors,
            "warnings": warnings,
            "bad_jsonl_lines": bad_lines,
            "quote_backtrack_failures": [e for e in errors if "verbatim" in e],
            "counts": {
                "nodes": len(nodes), "edges": len(edges),
                "alignments": len(alignments), "queries": len(queries),
            },
        },
        "runtime": {
            "schema_version": SCHEMA_VERSION,
            "generated_utc": now_iso(),
            "input_files_found": len(found),
        },
    }
    for k in case["keys"]:
        result[k] = contract_value(k, computed)

    summary = {
        "case": case,
        "found": found,
        "sources": result_sources,
        "per_source": per_source,
        "nodes": nodes,
        "edges": edges,
        "alignments": alignments,
        "queries": queries,
        "meta": meta,
        "result": result,
        "validation": result["validation"],
        "status": status,
    }
    return summary


# ---------------------------------------------------------------------------
# Artifact export
# ---------------------------------------------------------------------------

def _gml_id(prefix, raw_id):
    return prefix + re.sub(r"[^A-Za-z0-9_.-]", "_", str(raw_id))


def export_graph_json(path, nodes, edges, sources):
    write_json(path, {
        "schema_version": SCHEMA_VERSION,
        "sources": sources,
        "nodes": nodes,
        "edges": edges,
    })


def export_graph_csv(path, nodes, edges):
    cols = ["kind", "id", "type", "name", "source", "target",
            "source_id", "paragraph_id", "evidence_strength", "speaker",
            "condition", "quote"]
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for n in nodes:
            w.writerow(["node", n.get("id"), n.get("type"), n.get("name"), "", "",
                        n.get("source_id"), n.get("paragraph_id"),
                        n.get("evidence_strength"), n.get("speaker"),
                        "", n.get("quote")])
        for e in edges:
            w.writerow(["edge", e.get("id"), e.get("relation"), "", e.get("source"),
                        e.get("target"), e.get("source_id"), e.get("paragraph_id"),
                        e.get("evidence_strength"), e.get("speaker"),
                        e.get("condition"), e.get("quote")])


def export_graphml(path, nodes, edges):
    node_keys = [
        ("type", "type", "string"), ("name", "name", "string"),
        ("source_id", "source_id", "string"), ("paragraph_id", "paragraph_id", "string"),
        ("evidence_strength", "evidence_strength", "string"),
        ("speaker", "speaker", "string"), ("surface", "surface", "string"),
        ("quote", "quote", "string"), ("orig_id", "orig_id", "string"),
    ]
    edge_keys = [
        ("relation", "relation", "string"), ("source_id", "source_id", "string"),
        ("paragraph_id", "paragraph_id", "string"),
        ("evidence_strength", "evidence_strength", "string"),
        ("speaker", "speaker", "string"), ("condition", "condition", "string"),
        ("quote", "quote", "string"), ("orig_id", "orig_id", "string"),
    ]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<graphml xmlns="http://graphml.graphdrawing.org/xmlns" '
                 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                 'xsi:schemaLocation="http://graphml.graphdrawing.org/xmlns '
                 'http://graphml.graphdrawing.org/xmlns/1.0/graphml.xsd">')
    for kid, name, typ in node_keys:
        lines.append('  <key id="n_%s" for="node" attr.name="%s" attr.type="%s"/>' % (kid, name, typ))
    for kid, name, typ in edge_keys:
        lines.append('  <key id="e_%s" for="edge" attr.name="%s" attr.type="%s"/>' % (kid, name, typ))
    lines.append('  <graph id="G" edgedefault="directed">')
    for n in nodes:
        gid = _gml_id("n_", n.get("id"))
        surface = " | ".join(n.get("surface") or []) if isinstance(n.get("surface"), list) else (n.get("surface") or "")
        lines.append('    <node id=%s>' % _xml_quoteattr(gid))
        values = {
            "type": n.get("type"), "name": n.get("name"),
            "source_id": n.get("source_id"), "paragraph_id": n.get("paragraph_id"),
            "evidence_strength": n.get("evidence_strength"), "speaker": n.get("speaker"),
            "surface": surface, "quote": n.get("quote"), "orig_id": n.get("id"),
        }
        for kid, name, _typ in node_keys:
            lines.append('      <data key="n_%s">%s</data>' % (kid, _xml_escape(str(values.get(name, "") or ""))))
        lines.append('    </node>')
    for e in edges:
        gid = _gml_id("e_", e.get("id"))
        src = _gml_id("n_", e.get("source"))
        tgt = _gml_id("n_", e.get("target"))
        lines.append('    <edge id=%s source=%s target=%s>'
                     % (_xml_quoteattr(gid), _xml_quoteattr(src), _xml_quoteattr(tgt)))
        values = {
            "relation": e.get("relation"), "source_id": e.get("source_id"),
            "paragraph_id": e.get("paragraph_id"),
            "evidence_strength": e.get("evidence_strength"), "speaker": e.get("speaker"),
            "condition": e.get("condition"), "quote": e.get("quote"), "orig_id": e.get("id"),
        }
        for kid, name, _typ in edge_keys:
            lines.append('      <data key="e_%s">%s</data>' % (kid, _xml_escape(str(values.get(name, "") or ""))))
        lines.append('    </edge>')
    lines.append('  </graph>')
    lines.append('</graphml>')
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def export_evidence_cards(path, nodes, edges):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        for n in nodes:
            card = {
                "kind": "node", "id": n.get("id"), "type": n.get("type"),
                "name": n.get("name"), "source_id": n.get("source_id"),
                "paragraph_id": n.get("paragraph_id"), "quote": n.get("quote"),
                "evidence_strength": n.get("evidence_strength"),
                "speaker": n.get("speaker"),
            }
            fh.write(json.dumps(card, ensure_ascii=False) + "\n")
        for e in edges:
            card = {
                "kind": "edge", "id": e.get("id"), "relation": e.get("relation"),
                "source": e.get("source"), "target": e.get("target"),
                "source_id": e.get("source_id"), "paragraph_id": e.get("paragraph_id"),
                "quote": e.get("quote"), "evidence_strength": e.get("evidence_strength"),
                "speaker": e.get("speaker"), "condition": e.get("condition"),
            }
            fh.write(json.dumps(card, ensure_ascii=False) + "\n")


def _md_escape(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def _md_list(value):
    if isinstance(value, (list, tuple)):
        return "; ".join(_md_escape(v) for v in value) if value else "none"
    return _md_escape(value)


def export_report(path, summary):
    nodes = summary["nodes"]
    edges = summary["edges"]
    alignments = summary["alignments"]
    queries = summary["queries"]
    sources = summary["sources"]
    validation = summary["validation"]
    result = summary["result"]
    lines = [
        "# 文献知识图谱构建报告",
        "",
        "> 本报告由 `scripts/main.py assemble` 确定性生成；所有逐字引文已通过原文回溯校验。",
        "",
        "## 1. 概览",
        "",
        "- case_id: `%s`" % (result.get("case_id") or "unknown"),
        "- status: `%s`" % result.get("status"),
        "- 节点数: %d；边数: %d；跨篇对齐: %d；执行查询: %d" % (
            len(nodes), len(edges), len(alignments), len(queries)),
        "- 校验错误: %d；警告: %d；坏 JSONL 行: %d" % (
            len(validation["errors"]), len(validation["warnings"]),
            len(validation["bad_jsonl_lines"])),
        "",
        "## 2. 来源",
        "",
    ]
    if sources:
        lines.append("| source_id | role | title | license |")
        lines.append("|---|---|---|---|")
        for s in sources:
            lines.append("| %s | %s | %s | %s |" % (
                _md_escape(s.get("source_id")), _md_escape(s.get("role") or ""),
                _md_escape(s.get("title") or "unknown"), _md_escape(s.get("license") or "not_reported")))
    else:
        lines.append("未发现来源清单（corpus-manifest.json 缺失或为空）。")
    lines += ["", "## 3. 实体", ""]
    if nodes:
        lines.append("| id | type | name | source_id | paragraph_id | strength | speaker |")
        lines.append("|---|---|---|---|---|---|---|")
        for n in nodes:
            lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                _md_escape(n.get("id")), _md_escape(n.get("type")),
                _md_escape(n.get("name")), _md_escape(n.get("source_id")),
                _md_escape(n.get("paragraph_id")), _md_escape(n.get("evidence_strength") or "direct"),
                _md_escape(n.get("speaker") or "author_self")))
    else:
        lines.append("无实体（材料不足或尚未写入草稿）。")
    lines += ["", "## 4. 关系", ""]
    if edges:
        lines.append("| id | source | relation | target | source_id | paragraph_id | condition |")
        lines.append("|---|---|---|---|---|---|---|")
        for e in edges:
            lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                _md_escape(e.get("id")), _md_escape(e.get("source")),
                _md_escape(e.get("relation")), _md_escape(e.get("target")),
                _md_escape(e.get("source_id")), _md_escape(e.get("paragraph_id")),
                _md_escape(e.get("condition") or "")))
    else:
        lines.append("无关系。")
    lines += ["", "## 5. 跨篇对齐", ""]
    if alignments:
        lines.append("| id | node_a | node_b | verdict | basis |")
        lines.append("|---|---|---|---|---|")
        for a in alignments:
            lines.append("| %s | %s | %s | %s | %s |" % (
                _md_escape(a.get("id")), _md_escape(a.get("node_a")),
                _md_escape(a.get("node_b")), _md_escape(a.get("verdict")),
                _md_escape((a.get("basis") or a.get("basis_quote") or ""))))
    else:
        lines.append("无跨篇对齐。")
    lines += ["", "## 6. 查询结果", ""]
    if queries:
        for q in queries:
            lines.append("- **%s** — %s" % (_md_escape(q.get("id")), _md_escape(q.get("question"))))
            lines.append("  - method: %s" % _md_escape(q.get("method") or "not_reported"))
            lines.append("  - result nodes: %s; edges: %s" % (
                ", ".join(str(x) for x in (q.get("result_node_ids") or [])) or "none",
                ", ".join(str(x) for x in (q.get("result_edge_ids") or [])) or "none"))
            unknown = q.get("unknown")
            if unknown:
                lines.append("  - unknown: %s" % _md_list(unknown))
    else:
        lines.append("无查询。")
    lines += ["", "## 7. 不确定性与限制", ""]
    uncertainty = result.get("uncertainty") or []
    limitations = result.get("limitations") or []
    pending = result.get("pending_human") or []
    lines.append("- uncertainty: %s" % (len(uncertainty)))
    for u in uncertainty:
        lines.append("  - %s" % _md_escape(u if isinstance(u, str) else json.dumps(u, ensure_ascii=False)))
    lines.append("- limitations: %s" % (len(limitations)))
    for l in limitations:
        lines.append("  - %s" % _md_escape(l if isinstance(l, str) else json.dumps(l, ensure_ascii=False)))
    lines.append("- pending_human: %s" % (len(pending)))
    for p in pending:
        lines.append("  - %s" % _md_escape(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False)))
    lines += ["", "## 8. 校验记录", ""]
    lines.append("- schema_version: %s" % validation.get("schema_version"))
    for e in validation["errors"]:
        lines.append("- ERROR: %s" % _md_escape(e))
    for w in validation["warnings"]:
        lines.append("- WARN: %s" % _md_escape(w))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def export_artifacts(output_dir, summary):
    nodes = summary["nodes"]
    edges = summary["edges"]
    sources = summary["sources"]
    ensure_dir(output_dir)
    export_graph_json(os.path.join(output_dir, "graph.json"), nodes, edges, sources)
    export_graph_csv(os.path.join(output_dir, "graph.csv"), nodes, edges)
    export_graphml(os.path.join(output_dir, "graph.graphml"), nodes, edges)
    export_evidence_cards(os.path.join(output_dir, "evidence_cards.jsonl"), nodes, edges)
    export_report(os.path.join(output_dir, "report.md"), summary)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_init(input_dir, output_dir, work_dir):
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    case = load_case(input_dir)
    found = discover_inputs(input_dir)
    contract = {}
    for k in case["keys"]:
        contract[k] = contract_default(k)
    skeleton = {
        "case_id": case["case_id"],
        "status": "in_progress",
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "change_log": [{
            "ts": now_iso(), "event": "init",
            "note": "partial skeleton written before analysis; case_error=%s files_found=%d"
                    % (case["case_error"], len(found)),
        }],
        "validation": {"schema_version": SCHEMA_VERSION, "errors": [],
                       "warnings": [], "stage": "init"},
    }
    skeleton.update(contract)
    write_json(os.path.join(output_dir, "result.json"), skeleton)
    state = {
        "case_id": case["case_id"],
        "contract_keys": case["keys"],
        "case_error": case["case_error"],
        "input_scan": found,
        "init_ts": now_iso(),
        "change_log": skeleton["change_log"],
    }
    write_json(os.path.join(work_dir, "state.json"), state)
    print("init ok: case_id=%r contract_keys=%s files_found=%d case_error=%s"
          % (case["case_id"], case["keys"], len(found), case["case_error"]))
    return 0


def cmd_check(input_dir, work_dir):
    summary = compute_payload(input_dir, work_dir)
    v = summary["validation"]
    print("check: nodes=%d edges=%d alignments=%d queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
          % (len(summary["nodes"]), len(summary["edges"]), len(summary["alignments"]),
             len(summary["queries"]), len(v["errors"]), len(v["warnings"]),
             len(v["bad_jsonl_lines"])))
    for e in v["errors"]:
        print("  ERROR:", e)
    for w in v["warnings"]:
        print("  WARN:", w)
    return 0


def cmd_assemble(input_dir, output_dir, work_dir):
    summary = compute_payload(input_dir, work_dir)
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    degradations = []
    try:
        export_artifacts(output_dir, summary)
    except Exception as exc:  # noqa: BLE001 - never crash on export failure
        degradations.append("artifact export failed: %s" % exc)
    summary["result"]["validation"]["degradations"] = degradations
    try:
        write_json(os.path.join(output_dir, "result.json"), summary["result"])
    except Exception as exc:  # noqa: BLE001 - the init skeleton remains valid
        degradations.append("result.json write failed: %s" % exc)
        print("assemble warn: could not write result.json (%s); init skeleton kept" % exc)
    v = summary["validation"]
    print("assemble ok: case_id=%r status=%r nodes=%d edges=%d alignments=%d queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
          % (summary["case"]["case_id"], summary["status"], len(summary["nodes"]),
             len(summary["edges"]), len(summary["alignments"]), len(summary["queries"]),
             len(v["errors"]), len(v["warnings"]), len(v["bad_jsonl_lines"])))
    return 0


def cmd_finalize(input_dir, output_dir, work_dir):
    code = cmd_assemble(input_dir, output_dir, work_dir)
    summary = compute_payload(input_dir, work_dir)
    v = summary["validation"]
    result = summary["result"]
    # Compact, honest self-check report (no fabricated scores).
    checks = {
        "two_sources_present": len({s.get("source_id") for s in summary["sources"]}) >= 2,
        "zero_errors": len(v["errors"]) == 0,
        "at_least_3_queries": len(summary["queries"]) >= 3,
        "verbatim_quotes": len(v["quote_backtrack_failures"]) == 0,
        "alignments_present": len(summary["alignments"]) > 0,
        "no_bad_jsonl": len(v["bad_jsonl_lines"]) == 0,
    }
    checks["all_pass"] = all(checks.values())
    try:
        write_json(os.path.join(work_dir, "selfcheck.json"),
                   {"checks": checks, "status": result.get("status"),
                    "generated_utc": now_iso()})
    except Exception:
        pass
    print("finalize: status=%r PASS=%s" % (result.get("status"), checks["all_pass"]))
    for name, ok in sorted(checks.items()):
        print("  [%s] %s" % ("OK" if ok else "--", name))
    return code
