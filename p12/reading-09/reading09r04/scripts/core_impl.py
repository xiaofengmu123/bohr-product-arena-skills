#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core implementation for the literature-knowledge-graph Skill.

Standard library only.  Imported by main.py and selftest.py; not meant to be
run directly.  All path access is explicit; callers pass input/output/work
directories so the module never depends on the process working directory.
"""

import csv
import html
import json
import os
import re
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Controlled vocabularies (kept in one place so SKILL.md / schema.md and the
# validator cannot drift apart).
# ---------------------------------------------------------------------------

ALLOWED_NODE_TYPES = ("researcher", "material", "method", "task", "metric",
                      "conclusion")
ALLOWED_RELATIONS = ("uses", "compares", "outperforms", "supports",
                     "contradicts", "other")
ALLOWED_ALIGN_DECISIONS = ("merge", "keep_separate", "unresolved")
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
ALLOWED_STRENGTH = ("direct", "cited", "inferred")
ALLOWED_SPEAKER = ("author_self", "cited_other", "ambiguous")

# Uncertainty kinds.  A node/edge may carry several; the assembled result also
# collects them globally so reviewers can see what is unknown and why.
UNCERTAINTY_KINDS = (
    "not_reported",          # value/condition absent from the material
    "source_conflict",       # two passages/sources disagree
    "ambiguous_alignment",   # same term, no merge basis
    "generic_term_only",     # shared generic method/material, not same instance
    "linearized_formula",    # inline formula/subscript linearized
    "page_unavailable",      # no PDF page numbers; JATS paragraph ids only
    "image_data_unavailable",  # no pixels/supplementary/underlying data
    "speaker_ambiguous",     # author self vs cited work unclear
    "low_evidence",          # indirect/cited evidence only
)

DEFAULT_CONTRACT_KEYS = ("graph", "queries", "alignments", "summary")
CONTRACT_DEFAULTS = {
    "graph": {"nodes": [], "edges": []},
    "queries": [],
    "alignments": [],
    "summary": {},
}
LISTISH_KEYS = {
    "queries", "alignments", "sources", "uncertainty", "limitations",
    "pending_human", "change_log", "errors", "warnings", "bad_jsonl_lines",
    "artifacts", "degradations", "not_reported",
}

MAX_QUOTE_CHARS = 400
MAX_FILE_BYTES = 8 * 1024 * 1024
PARA_ID_KEYS = ("paragraph_id", "para_id", "pid", "jats_id", "p")
TEXT_KEYS = ("text", "content", "body", "paragraph", "paragraph_text",
             "passage", "value", "txt")
SOURCE_ID_KEYS = ("source_id", "sid", "source", "doi", "paper_id")
MANIFEST_SOURCE_KEYS = ("source_id", "doi", "DOI", "id", "source", "paper_id")
MATERIAL_KINDS = {"manifest", "material_index", "primary", "secondary",
                  "primary_xml", "secondary_xml", "resources", "pdf", "xml",
                  "json"}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


# ---------------------------------------------------------------------------
# Robust JSON / JSONL loading
# ---------------------------------------------------------------------------

def load_json(path):
    """Return the parsed JSON object or None on any failure.  Never raises."""
    if not os.path.isfile(path):
        return None
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    if 0 < size > MAX_FILE_BYTES:
        return None
    try:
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
        return json.loads(text)
    except (ValueError, TypeError, OSError):
        return None


def read_jsonl(path):
    """Return (items, bad_lines).  Bad lines are recorded, never fatal."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return items, bad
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
            bad.append({"line": i, "error": str(exc), "file": os.path.basename(path)})
    return items, bad


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def classify(name):
    n = (name or "").lower()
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
    if n == "primary-publisher.xml":
        return "primary_xml"
    if n == "secondary-publisher.xml":
        return "secondary_xml"
    if n == "resources.yaml" or n.endswith("resources.yaml"):
        return "resources"
    if n.endswith(".pdf"):
        return "pdf"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".xml"):
        return "xml"
    if n.endswith((".md", ".txt")):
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
    """Return (case_id, contract_keys).  Never raises."""
    case_path = os.path.join(input_dir, "case.json")
    case_id = None
    keys = list(DEFAULT_CONTRACT_KEYS)
    case = load_json(case_path)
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
    return case_id, keys


# ---------------------------------------------------------------------------
# Source material loading (manifest + paragraph text index)
# ---------------------------------------------------------------------------

def load_sources(input_dir):
    """Return a normalized list of source dicts (source_id first)."""
    manifest_path = os.path.join(input_dir, "corpus-manifest.json")
    raw = []
    data = load_json(manifest_path)
    if isinstance(data, dict):
        cand = (data.get("sources") or data.get("corpus") or data.get("papers")
                or data.get("documents") or data.get("materials")
                or data.get("items"))
        if isinstance(cand, list):
            raw = cand
        elif isinstance(cand, dict):
            raw = list(cand.values())
    elif isinstance(data, list):
        raw = data
    norm = []
    for s in raw:
        if isinstance(s, str):
            norm.append({"source_id": s, "doi": s, "kind": "manifest"})
        elif isinstance(s, dict):
            sid = _first_str(s, MANIFEST_SOURCE_KEYS)
            if sid:
                d = dict(s)
                d["source_id"] = sid
                d.setdefault("kind", "manifest")
                norm.append(d)
    return norm


def _first_str(obj, keys):
    if not isinstance(obj, dict):
        return None
    for k in keys:
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _looks_like_id(s):
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-:]{0,63}", s or ""))


def _iter_paragraph_items(obj, inherit_sid=None):
    """Yield (paragraph_id, text, source_id) from common JSON shapes.

    Handles: list of paragraph objects, {paragraph_id: text} flat mappings,
    {"paragraphs": [...]} containers, and nested per-source dicts.
    """
    if isinstance(obj, list):
        for item in obj:
            yield from _iter_paragraph_items(item, inherit_sid)
        return
    if not isinstance(obj, dict):
        return
    sid = _first_str(obj, SOURCE_ID_KEYS) or inherit_sid
    pid = _first_str(obj, PARA_ID_KEYS)
    text = _first_str(obj, TEXT_KEYS)
    # A paragraph object may use bare "id" as its paragraph identifier; accept
    # it only when a text field is also present, so a source/manifest "id" is
    # never mistaken for a paragraph id.
    if pid is None and text and isinstance(obj.get("id"), str):
        pid = obj.get("id")
    if pid and text:
        yield (pid, text, sid)
    # flat mapping {paragraph_id: "text"} -- only when the dict has no
    # paragraph/text keys and every value is a string.
    if pid is None and text is None:
        strvals = [(k, v) for k, v in obj.items() if isinstance(v, str)]
        if strvals and len(strvals) == len(obj) and all(_looks_like_id(k) for k, _ in strvals):
            for k, v in strvals:
                yield (k, v, sid)
            return
    for k, v in obj.items():
        if isinstance(v, (list, dict)):
            yield from _iter_paragraph_items(v, sid)


def load_source_texts(input_dir, sources):
    """Build para_text[source_id][paragraph_id] and para_global[paragraph_id].

    Files primary-material.json / secondary-material.json are assigned to the
    first/second manifest source respectively.  material.json items may carry
    their own source_id.  Paragraphs without a clear source go under the
    special key "unknown" for quote fallback.
    """
    primary_sid = sources[0]["source_id"] if sources else "primary"
    secondary_sid = sources[1]["source_id"] if len(sources) > 1 else "secondary"
    para_text = {}
    para_global = {}
    if not os.path.isdir(input_dir):
        return para_text, para_global
    for fn in sorted(os.listdir(input_dir)):
        if not fn.endswith(".json"):
            continue
        path = os.path.join(input_dir, fn)
        data = load_json(path)
        if data is None:
            continue
        hint = None
        if "primary-material" in fn:
            hint = primary_sid
        elif "secondary-material" in fn:
            hint = secondary_sid
        for pid, text, sid in _iter_paragraph_items(data, hint):
            eff_sid = sid or hint or "unknown"
            para_text.setdefault(eff_sid, {})[pid] = text
            para_global.setdefault(pid, []).append((eff_sid, text))
    return para_text, para_global


def inputs_as_sources(found):
    out = []
    for f in found:
        if f["kind"] in MATERIAL_KINDS or f["kind"] == "case" or f["kind"] == "task":
            out.append({"name": f["name"], "kind": f["kind"], "rel": f["rel"],
                        "size": f["size"]})
    return out


def has_material(found):
    return any(f["kind"] in MATERIAL_KINDS for f in found)


# ---------------------------------------------------------------------------
# Text normalization and verbatim quote backtracking
# ---------------------------------------------------------------------------

def collapse_ws(s):
    return re.sub(r"\s+", "", s or "")


def single_space(s):
    return re.sub(r"\s+", " ", s or "").strip()


def quote_match(quote, text):
    """Return (ok, method).  `ok` means the quote can be traced to the text.

    method is one of: exact | ws_collapsed | single_space | no_match | missing.
    """
    if not quote or not text:
        return False, "missing"
    if quote in text:
        return True, "exact"
    if collapse_ws(quote) in collapse_ws(text):
        return True, "ws_collapsed"
    if single_space(quote) in single_space(text):
        return True, "single_space"
    return False, "no_match"


def _find_quote(source_id, paragraph_id, quote, para_text, para_global):
    """Locate the quote in the corpus; return dict with method/paragraph_id."""
    if not quote:
        return {"ok": False, "method": "missing", "paragraph_id": paragraph_id}
    if source_id and paragraph_id:
        text = para_text.get(source_id, {}).get(paragraph_id)
        if text:
            ok, method = quote_match(quote, text)
            if ok:
                return {"ok": True, "method": method, "paragraph_id": paragraph_id}
    # fallback: search the named source, then everything
    if source_id:
        for pid, text in para_text.get(source_id, {}).items():
            ok, method = quote_match(quote, text)
            if ok:
                return {"ok": True, "method": method, "paragraph_id": pid}
    for pid, entries in para_global.items():
        for sid, text in entries:
            ok, method = quote_match(quote, text)
            if ok:
                return {"ok": True, "method": method, "paragraph_id": pid}
    return {"ok": False, "method": "no_match", "paragraph_id": paragraph_id}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _page_like(paragraph_id):
    """Flag ids that look like PDF page numbers rather than JATS paragraph ids.

    `p1` is a valid JATS id and is NOT flagged; `p.1`, `p 1`, `pp. 1`, bare
    integers and page ranges are flagged.
    """
    s = (paragraph_id or "").strip().lower()
    if not s:
        return False
    if "page" in s or "pdf" in s:
        return True
    if re.fullmatch(r"pp[.\s].*", s):
        return True
    if re.fullmatch(r"p[.\s]\d+", s):
        return True
    if re.fullmatch(r"\d+", s):
        return True
    if re.fullmatch(r"\d+[-–—]\d+", s):
        return True
    return False


def validate_node(item, para_text, para_global):
    errors, warnings = [], []
    nid = item.get("id") if isinstance(item, dict) else None
    label = f"node:{nid or '?'}"
    if not isinstance(item, dict):
        return [{"item": label, "field": "item", "message": "not an object"}], []
    if not item.get("id"):
        errors.append({"item": label, "field": "id", "message": "missing id"})
    if not item.get("type"):
        errors.append({"item": label, "field": "type", "message": "missing type"})
    elif item.get("type") not in ALLOWED_NODE_TYPES:
        warnings.append({"item": label, "field": "type",
                         "message": f"type {item.get('type')!r} not in {ALLOWED_NODE_TYPES}"})
    if not item.get("name"):
        errors.append({"item": label, "field": "name", "message": "missing name"})
    for req in ("source_id", "paragraph_id", "quote"):
        if not item.get(req):
            errors.append({"item": label, "field": req,
                           "message": f"missing {req}"})
    pid = item.get("paragraph_id")
    if pid and _page_like(pid):
        errors.append({"item": label, "field": "paragraph_id",
                       "message": f"page-like paragraph_id {pid!r}; use JATS id or 'unknown'"})
    q = item.get("quote") or ""
    if isinstance(q, str) and len(q) > MAX_QUOTE_CHARS:
        warnings.append({"item": label, "field": "quote",
                         "message": f"quote {len(q)} chars exceeds {MAX_QUOTE_CHARS}"})
    if item.get("source_id") and item.get("paragraph_id") and isinstance(q, str) and q:
        loc = _find_quote(item.get("source_id"), item.get("paragraph_id"), q,
                          para_text, para_global)
        if not loc["ok"]:
            errors.append({"item": label, "field": "quote",
                           "message": "quote does not occur in the located source paragraph"})
    for k in ("evidence_strength", "speaker"):
        v = item.get(k)
        if v and v not in (ALLOWED_STRENGTH if k == "evidence_strength" else ALLOWED_SPEAKER):
            warnings.append({"item": label, "field": k, "message": f"unrecognized {k} {v!r}"})
    return errors, warnings


def validate_edge(item, node_ids, para_text, para_global):
    errors, warnings = [], []
    eid = item.get("id") if isinstance(item, dict) else None
    label = f"edge:{eid or '?'}"
    if not isinstance(item, dict):
        return [{"item": label, "field": "item", "message": "not an object"}], []
    if not item.get("id"):
        errors.append({"item": label, "field": "id", "message": "missing id"})
    if not item.get("relation"):
        errors.append({"item": label, "field": "relation", "message": "missing relation"})
    elif item.get("relation") not in ALLOWED_RELATIONS:
        warnings.append({"item": label, "field": "relation",
                         "message": f"relation {item.get('relation')!r} not in {ALLOWED_RELATIONS}"})
    if item.get("relation") == "other" and not item.get("note"):
        warnings.append({"item": label, "field": "note",
                         "message": "relation 'other' should carry a note"})
    for req in ("source", "target"):
        if not item.get(req):
            errors.append({"item": label, "field": req, "message": f"missing {req}"})
        elif item.get(req) not in node_ids:
            errors.append({"item": label, "field": req,
                           "message": f"{req} {item.get(req)!r} not a node id"})
    for req in ("source_id", "paragraph_id", "quote"):
        if not item.get(req):
            errors.append({"item": label, "field": req, "message": f"missing {req}"})
    pid = item.get("paragraph_id")
    if pid and _page_like(pid):
        errors.append({"item": label, "field": "paragraph_id",
                       "message": f"page-like paragraph_id {pid!r}; use JATS id or 'unknown'"})
    q = item.get("quote") or ""
    if isinstance(q, str) and item.get("source_id") and item.get("paragraph_id") and q:
        loc = _find_quote(item.get("source_id"), item.get("paragraph_id"), q,
                          para_text, para_global)
        if not loc["ok"]:
            errors.append({"item": label, "field": "quote",
                           "message": "quote does not occur in the located source paragraph"})
    for k in ("evidence_strength", "speaker"):
        v = item.get(k)
        if v and v not in (ALLOWED_STRENGTH if k == "evidence_strength" else ALLOWED_SPEAKER):
            warnings.append({"item": label, "field": k, "message": f"unrecognized {k} {v!r}"})
    return errors, warnings


def validate_alignment(item, node_ids):
    errors, warnings = [], []
    aid = item.get("id") if isinstance(item, dict) else None
    label = f"alignment:{aid or '?'}"
    if not isinstance(item, dict):
        return [{"item": label, "field": "item", "message": "not an object"}], []
    if not item.get("id"):
        errors.append({"item": label, "field": "id", "message": "missing id"})
    for req in ("node_a", "node_b", "decision"):
        if not item.get(req):
            errors.append({"item": label, "field": req, "message": f"missing {req}"})
    if item.get("node_a") and item.get("node_a") not in node_ids:
        errors.append({"item": label, "field": "node_a",
                       "message": f"node_a {item.get('node_a')!r} not a node id"})
    if item.get("node_b") and item.get("node_b") not in node_ids:
        errors.append({"item": label, "field": "node_b",
                       "message": f"node_b {item.get('node_b')!r} not a node id"})
    if item.get("decision") and item.get("decision") not in ALLOWED_ALIGN_DECISIONS:
        errors.append({"item": label, "field": "decision",
                       "message": f"decision {item.get('decision')!r} not in {ALLOWED_ALIGN_DECISIONS}"})
    if item.get("decision") == "merge" and not item.get("basis"):
        warnings.append({"item": label, "field": "basis",
                         "message": "merge decision should carry an explicit basis"})
    return errors, warnings


def validate_query(item, node_ids, edge_ids):
    errors, warnings = [], []
    qid = item.get("id") if isinstance(item, dict) else None
    label = f"query:{qid or '?'}"
    if not isinstance(item, dict):
        return [{"item": label, "field": "item", "message": "not an object"}], []
    if not item.get("id"):
        errors.append({"item": label, "field": "id", "message": "missing id"})
    if not item.get("question"):
        errors.append({"item": label, "field": "question", "message": "missing question"})
    for ref in item.get("result_nodes") or []:
        if ref not in node_ids:
            errors.append({"item": label, "field": "result_nodes",
                           "message": f"{ref!r} not a node id"})
    for ref in item.get("result_edges") or []:
        if ref not in edge_ids:
            errors.append({"item": label, "field": "result_edges",
                           "message": f"{ref!r} not an edge id"})
    if not item.get("evidence") and not item.get("unknown"):
        warnings.append({"item": label, "field": "evidence",
                         "message": "query has neither evidence nor unknown entries"})
    return errors, warnings


def validate_all(nodes, edges, aligns, queries, para_text, para_global):
    errors, warnings = [], []
    node_ids = {n.get("id") for n in nodes if isinstance(n, dict) and n.get("id")}
    edge_ids = {e.get("id") for e in edges if isinstance(e, dict) and e.get("id")}
    for n in nodes:
        e, w = validate_node(n, para_text, para_global)
        errors += e
        warnings += w
    for ed in edges:
        e, w = validate_edge(ed, node_ids, para_text, para_global)
        errors += e
        warnings += w
    for a in aligns:
        e, w = validate_alignment(a, node_ids)
        errors += e
        warnings += w
    for q in queries:
        e, w = validate_query(q, node_ids, edge_ids)
        errors += e
        warnings += w
    return {"errors": errors, "warnings": warnings,
            "counts": {"nodes": len(nodes), "edges": len(edges),
                       "alignments": len(aligns), "queries": len(queries)}}


# ---------------------------------------------------------------------------
# Status derivation (honest degradation ladder)
# ---------------------------------------------------------------------------

def derive_status(input_dir, meta_status, nodes, report, has_materials):
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        return "input_error"
    if load_json(case_path) is None:
        return "input_error"
    if not has_materials:
        return "insufficient_evidence"
    if not nodes:
        return "partial"
    if report.get("errors"):
        return "partial"
    if meta_status in ALLOWED_STATUS:
        return meta_status
    return "ok"


# ---------------------------------------------------------------------------
# Result assembly
# ---------------------------------------------------------------------------

def make_skeleton(case_id, contract_keys, status="in_progress"):
    skel = {
        "case_id": case_id,
        "status": status,
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "event": "init",
                        "note": "skeleton written before analysis"}],
        "validation": {"errors": [], "warnings": [], "bad_jsonl_lines": []},
        "artifacts": [],
        "runtime": {},
    }
    for k in contract_keys:
        if k in CONTRACT_DEFAULTS:
            skel[k] = json.loads(json.dumps(CONTRACT_DEFAULTS[k]))
        elif k.lower() in LISTISH_KEYS:
            skel[k] = []
        else:
            skel[k] = None
    return skel


def auto_summary(nodes, edges, aligns, queries, report):
    types = {}
    for n in nodes:
        if isinstance(n, dict) and n.get("type"):
            types[n["type"]] = types.get(n["type"], 0) + 1
    rels = {}
    for e in edges:
        if isinstance(e, dict) and e.get("relation"):
            rels[e["relation"]] = rels.get(e["relation"], 0) + 1
    return {
        "objective": "构建带证据绑定、跨篇对齐、可查询的文献知识图谱",
        "entity_type_coverage": types,
        "relation_type_coverage": rels,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "alignment_count": len(aligns),
        "query_count": len(queries),
        "note": "auto-generated; meta.json summary takes precedence when provided",
    }


def collect_uncertainty(meta, nodes, edges, aligns):
    out = []
    if isinstance(meta, dict) and meta.get("uncertainty"):
        out = list(meta.get("uncertainty"))
    seen = set()
    for u in out:
        if isinstance(u, dict) and u.get("id"):
            seen.add(u["id"])
    for kind in ("page_unavailable", "image_data_unavailable"):
        if not any(isinstance(u, dict) and u.get("type") == kind for u in out):
            out.append({"id": f"global-{kind}", "type": kind,
                        "scope": "global",
                        "detail": "JATS paragraph ids only; no PDF page numbers" if kind == "page_unavailable"
                        else "no image pixels / supplementary / underlying data provided",
                        "resolution": "keep_as_unknown"})
    return out


def build_result(case_id, contract_keys, meta, nodes, edges, aligns, queries,
                 sources, report, status, input_dir, output_dir, work_dir):
    result = make_skeleton(case_id, contract_keys, status)
    graph = {"nodes": nodes, "edges": edges}
    for k in contract_keys:
        if k == "graph":
            result[k] = graph
        elif k == "queries":
            result[k] = queries
        elif k == "alignments":
            result[k] = aligns
        elif k == "summary":
            if isinstance(meta, dict) and isinstance(meta.get("summary"), dict):
                result[k] = meta["summary"]
            else:
                result[k] = auto_summary(nodes, edges, aligns, queries, report)
        else:
            if isinstance(meta, dict) and k in meta:
                result[k] = meta[k]
            elif k.lower() in LISTISH_KEYS:
                result[k] = []
            else:
                result[k] = None
    result["sources"] = sources
    result["uncertainty"] = collect_uncertainty(meta, nodes, edges, aligns)
    result["limitations"] = (meta.get("limitations") if isinstance(meta, dict) else None) or []
    result["pending_human"] = (meta.get("pending_human") if isinstance(meta, dict) else None) or []
    change_log = list(result["change_log"])
    if isinstance(meta, dict):
        for ev in meta.get("change_log") or []:
            if isinstance(ev, dict) and ev not in change_log:
                change_log.append(ev)
    change_log.append({"ts": now_iso(), "event": "assemble",
                       "note": "assembled and validated", "status": status})
    result["change_log"] = change_log
    result["validation"] = {
        "errors": report.get("errors", []),
        "warnings": report.get("warnings", []),
        "bad_jsonl_lines": report.get("bad_jsonl_lines", []),
        "counts": report.get("counts", {}),
        "quote_backtracking": "verbatim (whitespace-insensitive fallback)",
    }
    result["runtime"] = {
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "completed_at": now_iso(),
        "vocab_versions": {
            "node_types": list(ALLOWED_NODE_TYPES),
            "relations": list(ALLOWED_RELATIONS),
            "align_decisions": list(ALLOWED_ALIGN_DECISIONS),
        },
    }
    return result


# ---------------------------------------------------------------------------
# Export artifacts
# ---------------------------------------------------------------------------

def export_graph_json(nodes, edges, path):
    write_json(path, {"nodes": nodes, "edges": edges})


def export_graph_csv(nodes, edges, path):
    fields = ["kind", "id", "type", "name", "relation", "source", "target",
              "source_id", "paragraph_id", "evidence_strength", "speaker", "quote"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for n in nodes:
            w.writerow({
                "kind": "node", "id": n.get("id"), "type": n.get("type"),
                "name": n.get("name"), "source_id": n.get("source_id"),
                "paragraph_id": n.get("paragraph_id"),
                "evidence_strength": n.get("evidence_strength"),
                "speaker": n.get("speaker"), "quote": n.get("quote"),
            })
        for e in edges:
            w.writerow({
                "kind": "edge", "id": e.get("id"), "relation": e.get("relation"),
                "source": e.get("source"), "target": e.get("target"),
                "source_id": e.get("source_id"),
                "paragraph_id": e.get("paragraph_id"),
                "evidence_strength": e.get("evidence_strength"),
                "speaker": e.get("speaker"), "quote": e.get("quote"),
            })


def export_graphml(nodes, edges, path):
    esc = html.escape
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
        '  <key id="type" for="node" attr.name="type" attr.type="string"/>',
        '  <key id="name" for="node" attr.name="name" attr.type="string"/>',
        '  <key id="relation" for="edge" attr.name="relation" attr.type="string"/>',
        '  <graph id="G" edgedefault="directed">',
    ]
    for n in nodes:
        lines.append(f'    <node id="{esc(str(n.get("id","")))}">')
        lines.append(f'      <data key="type">{esc(str(n.get("type","")))}</data>')
        lines.append(f'      <data key="name">{esc(str(n.get("name","")))}</data>')
        lines.append('    </node>')
    for e in edges:
        lines.append(f'    <edge source="{esc(str(e.get("source","")))}" '
                     f'target="{esc(str(e.get("target","")))}">')
        lines.append(f'      <data key="relation">{esc(str(e.get("relation","")))}</data>')
        lines.append('    </edge>')
    lines += ['  </graph>', '</graphml>']
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def export_evidence_cards(nodes, edges, path):
    with open(path, "w", encoding="utf-8") as fh:
        for n in nodes:
            fh.write(json.dumps({
                "kind": "node", "id": n.get("id"), "type": n.get("type"),
                "name": n.get("name"), "source_id": n.get("source_id"),
                "paragraph_id": n.get("paragraph_id"), "quote": n.get("quote"),
                "evidence_strength": n.get("evidence_strength"),
                "speaker": n.get("speaker"), "uncertainty": n.get("uncertainty"),
            }, ensure_ascii=False) + "\n")
        for e in edges:
            fh.write(json.dumps({
                "kind": "edge", "id": e.get("id"), "relation": e.get("relation"),
                "source": e.get("source"), "target": e.get("target"),
                "source_id": e.get("source_id"),
                "paragraph_id": e.get("paragraph_id"), "quote": e.get("quote"),
                "evidence_strength": e.get("evidence_strength"),
                "speaker": e.get("speaker"), "condition": e.get("condition"),
                "uncertainty": e.get("uncertainty"),
            }, ensure_ascii=False) + "\n")


def export_report(result, nodes, edges, aligns, queries, path):
    lines = [
        "# 文献知识图谱构建报告",
        "",
        f"- case_id: `{result.get('case_id')}`",
        f"- status: `{result.get('status')}`",
        f"- nodes: {len(nodes)}  edges: {len(edges)}  alignments: {len(aligns)}  queries: {len(queries)}",
        "",
        "## 摘要",
    ]
    summary = result.get("summary") or {}
    if isinstance(summary, dict):
        for k, v in summary.items():
            lines.append(f"- {k}: {json.dumps(v, ensure_ascii=False)}")
    else:
        lines.append(f"{summary}")
    lines += ["", "## 不确定性 (uncertainty)"]
    for u in result.get("uncertainty") or []:
        if isinstance(u, dict):
            lines.append(f"- [{u.get('type')}] {u.get('detail')} (scope={u.get('scope')}, "
                         f"resolution={u.get('resolution')})")
        else:
            lines.append(f"- {u}")
    lines += ["", "## 限制 (limitations)"]
    for lim in result.get("limitations") or []:
        if isinstance(lim, dict):
            lines.append(f"- {lim.get('type') or lim.get('id')}: {lim.get('detail')}")
        else:
            lines.append(f"- {lim}")
    lines += ["", "## 对齐记录 (alignments)"]
    for a in aligns:
        lines.append(f"- {a.get('node_a')} ~ {a.get('node_b')}: {a.get('decision')} "
                     f"(basis: {a.get('basis')})")
    lines += ["", "## 查询 (queries)"]
    for q in queries:
        lines.append(f"- Q: {q.get('question')}")
        lines.append(f"  method: {q.get('method')}  nodes={q.get('result_nodes')} "
                     f"edges={q.get('result_edges')}  unknown={q.get('unknown')}")
    lines += ["", "## 校验", f"errors={len(result.get('validation', {}).get('errors') or [])} "
              f"warnings={len(result.get('validation', {}).get('warnings') or [])}"]
    lines += ["", "## 来源 (sources)"]
    for s in result.get("sources") or []:
        lines.append(f"- {s}")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def export_artifacts(nodes, edges, aligns, queries, result, output_dir):
    ensure_dir(output_dir)
    artifacts = []
    def add(name, writer):
        path = os.path.join(output_dir, name)
        writer(path)
        artifacts.append({"name": name, "path": path})
    add("graph.json", lambda p: export_graph_json(nodes, edges, p))
    add("graph.csv", lambda p: export_graph_csv(nodes, edges, p))
    add("graph.graphml", lambda p: export_graphml(nodes, edges, p))
    add("evidence_cards.jsonl",
        lambda p: export_evidence_cards(nodes, edges, p))
    add("report.md",
        lambda p: export_report(result, nodes, edges, aligns, queries, p))
    return artifacts


# ---------------------------------------------------------------------------
# End-to-end pipeline (used by main.py assemble/finalize and selftest)
# ---------------------------------------------------------------------------

def run_pipeline(input_dir, output_dir, work_dir, write_outputs=True):
    ensure_dir(work_dir)
    if write_outputs:
        ensure_dir(output_dir)
    case_id, contract_keys = load_case(input_dir)
    meta = load_json(os.path.join(work_dir, "meta.json")) or {}
    nodes, bad_n = read_jsonl(os.path.join(work_dir, "nodes.jsonl"))
    edges, bad_e = read_jsonl(os.path.join(work_dir, "edges.jsonl"))
    aligns, bad_a = read_jsonl(os.path.join(work_dir, "alignments.jsonl"))
    queries, bad_q = read_jsonl(os.path.join(work_dir, "queries.jsonl"))
    manifest_sources = load_sources(input_dir)
    found = discover_inputs(input_dir)
    sources = manifest_sources + inputs_as_sources(found)
    para_text, para_global = load_source_texts(input_dir, manifest_sources)
    report = validate_all(nodes, edges, aligns, queries, para_text, para_global)
    report["bad_jsonl_lines"] = bad_n + bad_e + bad_a + bad_q
    has_mat = has_material(found)
    status = derive_status(input_dir, meta.get("status") if isinstance(meta, dict) else None,
                           nodes, report, has_mat)
    result = build_result(case_id, contract_keys, meta, nodes, edges, aligns,
                          queries, sources, report, status, input_dir,
                          output_dir, work_dir)
    if write_outputs:
        artifacts = export_artifacts(nodes, edges, aligns, queries, result, output_dir)
        result["artifacts"] = artifacts
        write_json(os.path.join(output_dir, "result.json"), result)
    return result, report
