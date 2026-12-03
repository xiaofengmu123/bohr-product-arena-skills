#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic graph validation, assembly and export for the literature
knowledge-graph Skill. Standard library only.

Design rules
------------
* No wall-clock reads, no randomness, no host-specific absolute paths inside
  generated artifacts: the same draft files and inputs always produce the same
  output bytes (byte-for-byte).
* All JSON dumps use ``sort_keys=True`` and fixed Unicode/indent settings.
* Lists that are graph content are sorted by their stable ``id`` before export.
* A SHA-256 ``build_hash`` covers (case_id, contract keys, drafts, meta, input
  file hashes) so determinism is externally checkable.
"""

import csv
import hashlib
import html
import json
import os
import re
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------

ENTITY_TYPES = ("researcher", "material", "method", "task", "metric", "conclusion")
RELATION_TYPES = ("uses", "compares", "outperforms", "supports", "contradicts", "other")
ALIGNMENT_DECISIONS = ("merge", "keep_separate", "unresolved")
SPEAKERS = ("author_self", "cited_other")
EVIDENCE_STRENGTHS = ("direct", "cited", "inferred")

MAX_QUOTE_CHARS = 400
LISTISH_KEYS = {"nodes", "edges", "queries", "alignments", "sources", "uncertainty",
                "change_log", "errors", "limitations", "evidence", "pending_human",
                "degradations", "warnings", "bad_jsonl_lines"}

ID_KEYS = ("paragraph_id", "pid", "para_id", "id", "xml_id", "jats_id", "jatsId", "anchor")
TEXT_KEYS = ("text", "body", "content", "plain_text", "plaintext", "parsed", "value",
             "raw", "full_text", "fulltext", "caption")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def load_json(path, default=None):
    """Tolerant JSON loader (BOM / encoding fallback). Never raises."""
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return default
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except ValueError:
        return default


def read_text_tolerant(path):
    """Read a file as text, tolerating BOM and bad encodings."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def normalize_ws(s):
    """Collapse all whitespace runs to a single space and strip ends."""
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical_bytes(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def write_jsonl(path, items):
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path):
    """Return (items, bad_lines). Bad lines are recorded, never fatal."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    text = read_text_tolerant(path)
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            bad.append({"file": os.path.basename(path), "line": i, "error": str(exc)})
    return items, bad


# ---------------------------------------------------------------------------
# Input discovery and contract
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
                raw = open(path, "rb").read()
                size = len(raw)
                digest = sha256_hex(raw)
            except OSError:
                size = -1
                digest = ""
            found.append({
                "name": fn,
                "path": path,
                "kind": classify(fn),
                "size": size,
                "sha256": digest,
                "rel": os.path.relpath(path, input_dir),
            })
    found.sort(key=lambda x: (x["rel"], x["name"]))
    return found


def load_case(input_dir):
    """Return (case_id, contract_keys). Never raises."""
    case_path = os.path.join(input_dir, "case.json")
    case = load_json(case_path)
    case_id = None
    keys = list(DEFAULT_CONTRACT_KEYS)
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id")
                   or case.get("caseId") or case.get("challenge_id"))
        contract = case.get("output_contract") or case.get("outputContract")
        if isinstance(contract, dict):
            keys = [str(k) for k in contract.keys()]
        elif isinstance(contract, list):
            keys = [str(k) for k in contract if isinstance(k, (str, int))]
        if not keys:
            keys = list(DEFAULT_CONTRACT_KEYS)
    return case_id, keys


DEFAULT_CONTRACT_KEYS = ["graph", "queries", "alignments", "summary"]


# ---------------------------------------------------------------------------
# Material loading (tolerant, structure-agnostic)
# ---------------------------------------------------------------------------

def _collect_text_values(obj, acc):
    if isinstance(obj, str):
        acc.append(obj)
    elif isinstance(obj, list):
        for v in obj:
            _collect_text_values(v, acc)
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_text_values(v, acc)


def _collect_paragraphs(obj, acc):
    if isinstance(obj, list):
        for v in obj:
            _collect_paragraphs(v, acc)
        return
    if not isinstance(obj, dict):
        return
    idv = None
    textv = None
    for k in ID_KEYS:
        if k in obj and isinstance(obj[k], (str, int)):
            idv = str(obj[k])
            break
    for k in TEXT_KEYS:
        if k in obj and isinstance(obj[k], str) and obj[k].strip():
            textv = obj[k]
            break
    if idv is not None and textv is not None:
        acc.append((idv, textv))
    for v in obj.values():
        if isinstance(v, (dict, list)):
            _collect_paragraphs(v, acc)


def _xml_to_text(raw):
    text = re.sub(r"<[^>]+>", " ", raw)
    return html.unescape(text)


def _normalize_manifest(obj):
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if not isinstance(obj, dict):
        return []
    for key in ("sources", "papers", "items", "records"):
        if isinstance(obj.get(key), list):
            return [x for x in obj[key] if isinstance(x, dict)]
    return [obj]


def _source_key(s):
    if s is None:
        return ""
    return str(s).strip().lower()


def _files_for_source(source_id, manifest_sources):
    names = []
    target = _source_key(source_id)
    for s in manifest_sources:
        sid = _source_key(s.get("source_id") or s.get("doi") or s.get("id") or s.get("DOI"))
        if sid and sid == target:
            for k in ("files", "file", "filename", "filenames", "path", "paths"):
                v = s.get(k)
                if isinstance(v, str) and v:
                    names.append(os.path.basename(v))
                elif isinstance(v, list):
                    names.extend([os.path.basename(str(x)) for x in v if x])
            role = _source_key(s.get("role") or s.get("name"))
            if "primary" in role or "first" in role:
                names.append("primary-material.json")
            if "secondary" in role or "second" in role:
                names.append("secondary-material.json")
    return names


def load_materials(input_dir, found):
    """Build searchable text and paragraph-id indexes from material files."""
    manifest_sources = []
    manifest_path = os.path.join(input_dir, "corpus-manifest.json")
    manifest = load_json(manifest_path)
    manifest_sources = _normalize_manifest(manifest)

    source_ids = []
    for s in manifest_sources:
        sid = s.get("source_id") or s.get("doi") or s.get("id") or s.get("DOI")
        if sid:
            source_ids.append(str(sid))

    file_text = {}
    file_pids = {}
    global_parts = []
    global_pids = set()

    for f in found:
        name = f["name"]
        if name == "case.json":
            continue
        if not (name.endswith(".json") or name.endswith(".xml")):
            continue
        # Any JSON/XML in the input dir may carry material text; index it as
        # well as the five explicitly named files, so verification degrades
        # gracefully if the harness uses different file names.
        try:
            raw = open(f["path"], "rb").read()
        except OSError:
            continue
        text = ""
        pids = set()
        if name.endswith(".json"):
            obj = load_json(f["path"])
            if obj is not None:
                vals = []
                _collect_text_values(obj, vals)
                text = " ".join(str(v) for v in vals)
                pairs = []
                _collect_paragraphs(obj, pairs)
                for pid, _t in pairs:
                    pids.add(pid)
        else:
            try:
                text = _xml_to_text(raw.decode("utf-8", errors="replace"))
            except Exception:
                text = ""
        normalized = normalize_ws(text)
        file_text[name] = normalized
        file_pids[name] = pids
        if normalized:
            global_parts.append(normalized)
        global_pids |= pids

    global_text = normalize_ws(" ".join(global_parts))

    files_for_source = {}
    if len(source_ids) == 2:
        files_for_source.setdefault(_source_key(source_ids[0]),
                                    ["primary-material.json", "primary-publisher.xml"])
        files_for_source.setdefault(_source_key(source_ids[1]),
                                    ["secondary-material.json", "secondary-publisher.xml"])
    for s in manifest_sources:
        sid = s.get("source_id") or s.get("doi") or s.get("id") or s.get("DOI")
        if not sid:
            continue
        names = _files_for_source(str(sid), manifest_sources)
        if names:
            files_for_source[_source_key(str(sid))] = list(dict.fromkeys(names))

    return {
        "manifest_sources": manifest_sources,
        "source_ids": source_ids,
        "file_text": file_text,
        "file_pids": file_pids,
        "global_text": global_text,
        "global_pids": global_pids,
        "files_for_source": files_for_source,
        "has_material": bool(global_text),
    }


def materials_source_text(materials, source_id):
    names = materials.get("files_for_source", {}).get(_source_key(source_id), [])
    ftext = materials.get("file_text", {})
    fpids = materials.get("file_pids", {})
    text = ""
    pids = set()
    for n in names:
        if ftext.get(n):
            text += ftext[n] + "\n"
        pids |= fpids.get(n, set())
    return normalize_ws(text), pids


def verify_quote(quote, source_id, materials):
    q = normalize_ws(quote)
    if not q:
        return {"status": "unavailable", "scope": None, "detail": "empty quote"}
    text, _pids = materials_source_text(materials, source_id)
    if text and q in text:
        return {"status": "verified", "scope": "source", "detail": ""}
    gtext = materials.get("global_text", "")
    if not text and not gtext:
        return {"status": "unavailable", "scope": None,
                "detail": "no material text available for verification"}
    if gtext and q in gtext:
        return {"status": "verified", "scope": "index_or_union",
                "detail": "matched in union/index text, not in source-specific body"}
    return {"status": "not_found", "scope": None,
            "detail": "quote does not occur verbatim in source text"}


def is_page_like(pid):
    if pid is None:
        return False
    s = str(pid).strip()
    low = s.lower()
    if re.fullmatch(r"\d+", s):
        return True
    if "页" in s:
        return True
    if re.search(r"\bpage\s*\d+", low):
        return True
    if re.fullmatch(r"p[.．]\s*\d+", low):
        return True
    if re.fullmatch(r"pdf\s*page\s*\d+", low):
        return True
    return False


def check_paragraph_id(pid, source_id, materials):
    if is_page_like(pid):
        return "error", "paragraph_id looks like a PDF page number"
    _text, pids = materials_source_text(materials, source_id)
    gpids = materials.get("global_pids", set())
    gtext = materials.get("global_text", "")
    if pids:
        if pid in pids:
            return "ok", ""
        if pid in gpids:
            return "warning", "paragraph_id not indexed for source but present in union index"
        return "warning", "paragraph_id not found in collected paragraph index"
    if gpids:
        if pid in gpids:
            return "ok", ""
        return "warning", "paragraph_id not found in collected paragraph index"
    if gtext:
        return "warning", "paragraph index unavailable; paragraph_id not verifiable"
    return "warning", "no material text available"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _required(item, field, errors, kind, where):
    v = item.get(field)
    if v is None or (isinstance(v, str) and not v.strip()):
        errors.append({"kind": "missing_field", "item": item.get("id"), "field": field,
                       "where": where})
        return None
    return v


def _validate_provenance(item, errors, warnings, materials, where):
    _required(item, "source_id", errors, "node/edge", where)
    pid = _required(item, "paragraph_id", errors, "node/edge", where)
    quote = _required(item, "quote", errors, "node/edge", where)
    if pid is not None:
        code, detail = check_paragraph_id(pid, item.get("source_id"), materials)
        if code == "error":
            errors.append({"kind": "page_like_paragraph_id", "item": item.get("id"),
                           "paragraph_id": pid, "detail": detail, "where": where})
        elif code == "warning":
            warnings.append({"kind": "paragraph_id_unverified", "item": item.get("id"),
                             "paragraph_id": pid, "detail": detail, "where": where})
    if quote is not None:
        if len(str(quote)) > MAX_QUOTE_CHARS:
            warnings.append({"kind": "quote_too_long", "item": item.get("id"),
                             "detail": "quote exceeds 400 characters", "where": where})
        res = verify_quote(quote, item.get("source_id"), materials)
        if res["status"] == "not_found":
            errors.append({"kind": "quote_not_verbatim", "item": item.get("id"),
                           "detail": res["detail"], "where": where})
        elif res["status"] == "unavailable":
            warnings.append({"kind": "quote_verification_unavailable", "item": item.get("id"),
                             "detail": res["detail"], "where": where})
    sp = item.get("speaker")
    if sp is not None and sp not in SPEAKERS:
        warnings.append({"kind": "invalid_speaker", "item": item.get("id"),
                         "detail": "speaker not in %s" % (SPEAKERS,), "where": where})
    es = item.get("evidence_strength")
    if es is not None and es not in EVIDENCE_STRENGTHS:
        warnings.append({"kind": "invalid_evidence_strength", "item": item.get("id"),
                         "detail": "evidence_strength not in %s" % (EVIDENCE_STRENGTHS,),
                         "where": where})


def validate(nodes, edges, alignments, queries, materials):
    errors, warnings = [], []
    node_ids = set()
    for n in nodes:
        nid = _required(n, "id", errors, "node", "nodes")
        if nid is not None:
            if nid in node_ids:
                errors.append({"kind": "duplicate_id", "item": nid, "where": "nodes"})
            node_ids.add(nid)
        _required(n, "name", errors, "node", "nodes")
        t = _required(n, "type", errors, "node", "nodes")
        if t is not None and t not in ENTITY_TYPES:
            errors.append({"kind": "invalid_entity_type", "item": nid, "value": t,
                           "where": "nodes"})
        _validate_provenance(n, errors, warnings, materials, "nodes")

    edge_ids = set()
    for e in edges:
        eid = _required(e, "id", errors, "edge", "edges")
        if eid is not None:
            if eid in edge_ids:
                errors.append({"kind": "duplicate_id", "item": eid, "where": "edges"})
            edge_ids.add(eid)
        for end in ("source", "target"):
            v = _required(e, end, errors, "edge", "edges")
            if v is not None and v not in node_ids:
                errors.append({"kind": "unknown_node_reference", "item": eid, "field": end,
                               "value": v, "where": "edges"})
        r = _required(e, "relation", errors, "edge", "edges")
        if r is not None and r not in RELATION_TYPES:
            errors.append({"kind": "invalid_relation", "item": eid, "value": r,
                           "where": "edges"})
        if r == "other" and not (e.get("note") or "").strip():
            warnings.append({"kind": "other_relation_without_note", "item": eid,
                             "where": "edges"})
        _validate_provenance(e, errors, warnings, materials, "edges")

    aid_set = set()
    for a in alignments:
        aid = _required(a, "id", errors, "alignment", "alignments")
        if aid is not None:
            if aid in aid_set:
                errors.append({"kind": "duplicate_id", "item": aid, "where": "alignments"})
            aid_set.add(aid)
        for end in ("node_a", "node_b"):
            v = _required(a, end, errors, "alignment", "alignments")
            if v is not None and v not in node_ids:
                errors.append({"kind": "unknown_node_reference", "item": aid, "field": end,
                               "value": v, "where": "alignments"})
        d = _required(a, "decision", errors, "alignment", "alignments")
        if d is not None and d not in ALIGNMENT_DECISIONS:
            errors.append({"kind": "invalid_alignment_decision", "item": aid, "value": d,
                           "where": "alignments"})
        if d == "merge":
            basis = (a.get("basis") or "").strip()
            if "generic_term_only" in basis:
                warnings.append({"kind": "generic_term_only_merge", "item": aid,
                                 "where": "alignments"})
            if not basis:
                errors.append({"kind": "merge_without_basis", "item": aid,
                               "where": "alignments"})

    qid_set = set()
    for q in queries:
        qid = _required(q, "id", errors, "query", "queries")
        if qid is not None:
            if qid in qid_set:
                errors.append({"kind": "duplicate_id", "item": qid, "where": "queries"})
            qid_set.add(qid)
        _required(q, "question", errors, "query", "queries")
        _required(q, "method", errors, "query", "queries")
        for field in ("result_nodes", "result_edges", "evidence", "unknown"):
            v = q.get(field)
            if v is not None and not isinstance(v, list):
                errors.append({"kind": "non_list_field", "item": qid, "field": field,
                               "where": "queries"})
        for rn in q.get("result_nodes", []) or []:
            if rn not in node_ids:
                errors.append({"kind": "unknown_node_reference", "item": qid, "field": "result_nodes",
                               "value": rn, "where": "queries"})
        for re_ in q.get("result_edges", []) or []:
            if re_ not in edge_ids:
                errors.append({"kind": "unknown_edge_reference", "item": qid, "field": "result_edges",
                               "value": re_, "where": "queries"})

    return errors, warnings


# ---------------------------------------------------------------------------
# Status, sources, hash
# ---------------------------------------------------------------------------

def build_sources(materials, found):
    ms = materials.get("manifest_sources", [])
    if ms:
        out = []
        for s in ms:
            sid = s.get("source_id") or s.get("doi") or s.get("id") or s.get("DOI") or ""
            entry = {"source_id": str(sid)}
            for k in ("title", "authors", "license", "hash", "sha256", "year", "url", "journal"):
                if s.get(k) is not None:
                    entry[k] = s[k]
            if "hash" in s and "sha256" not in entry:
                entry["sha256"] = s["hash"]
            out.append(entry)
        return out
    return [{"name": f["name"], "kind": f["kind"], "size": f["size"]}
            for f in sorted(found, key=lambda x: x["name"])]


def compute_status(meta_status, errors, has_case, has_material, node_count, bad_count=0):
    if not has_case:
        return "input_error"
    if not has_material and node_count == 0:
        return "insufficient_evidence"
    base = meta_status
    if base in (None, "", "in_progress"):
        base = "ok" if node_count > 0 else "partial"
    if (errors or bad_count) and base == "ok":
        base = "partial"
    if base not in ("ok", "partial", "insufficient_evidence", "input_error"):
        base = "partial"
    return base


def compute_build_hash(case_id, keys, nodes, edges, alignments, queries, meta, found,
                       draft_hashes=None):
    input_files = [{"name": f["name"], "sha256": f.get("sha256", "")}
                   for f in sorted(found, key=lambda x: x["name"])]
    draft_files = [{"name": d["name"], "sha256": d["sha256"]}
                   for d in sorted(draft_hashes or [], key=lambda x: x["name"])]
    payload = {
        "case_id": case_id,
        "contract_keys": sorted(str(k) for k in keys),
        "nodes": nodes,
        "edges": edges,
        "alignments": alignments,
        "queries": queries,
        "meta": meta,
        "input_files": input_files,
        "draft_files": draft_files,
    }
    return sha256_hex(canonical_bytes(payload))


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def _sort_key(x):
    return str(x.get("id", ""))


def contract_value(key, graph, queries, alignments, meta):
    if key == "graph":
        return graph
    if key == "queries":
        return queries
    if key == "alignments":
        return alignments
    if key == "summary":
        return meta.get("summary")
    contract = meta.get("contract") or {}
    if key in contract:
        return contract[key]
    if key in meta:
        return meta[key]
    return [] if key.lower() in LISTISH_KEYS else None


def assemble_result(case_id, keys, nodes, edges, alignments, queries, meta,
                    materials, found, errors, warnings, bad_lines, draft_hashes=None):
    nodes = sorted(nodes, key=_sort_key)
    edges = sorted(edges, key=_sort_key)
    alignments = sorted(alignments, key=_sort_key)
    queries = sorted(queries, key=_sort_key)
    graph = {"nodes": nodes, "edges": edges}

    meta_status = meta.get("status") if isinstance(meta, dict) else None
    has_case = case_id is not None
    status = compute_status(meta_status, errors, has_case,
                            materials.get("has_material", False), len(nodes),
                            bad_count=len(bad_lines))

    result = {"case_id": case_id}
    for k in keys:
        result[str(k)] = contract_value(str(k), graph, queries, alignments, meta)

    meta_sources = meta.get("sources") if isinstance(meta, dict) else None
    result["status"] = status
    result["sources"] = meta_sources if meta_sources else build_sources(materials, found)
    result["uncertainty"] = meta.get("uncertainty") if isinstance(meta, dict) else []
    result["limitations"] = meta.get("limitations") if isinstance(meta, dict) else []
    result["pending_human"] = meta.get("pending_human") if isinstance(meta, dict) else []
    result["change_log"] = meta.get("change_log") if isinstance(meta, dict) else []

    n_checked = len(nodes) + len(edges)
    n_failed = sum(1 for e in errors if e.get("kind") == "quote_not_verbatim")
    n_skipped = sum(1 for w in warnings if w.get("kind") == "quote_verification_unavailable")
    result.setdefault("validation", {
        "errors": errors,
        "warnings": warnings,
        "bad_jsonl_lines": bad_lines,
        "quote_verification": {"checked": n_checked, "failed": n_failed, "skipped": n_skipped},
        "deterministic": True,
        "build_hash": compute_build_hash(case_id, keys, nodes, edges, alignments, queries,
                                         meta if isinstance(meta, dict) else {}, found,
                                         draft_hashes),
    })
    result.setdefault("runtime", {
        "budget_seconds": 900,
        "budget_model_requests": 64,
        "note": "budget declared by task; actual traces recorded by the platform",
    })
    result.setdefault("artifacts", ["graph.json", "graph.csv", "graph.graphml",
                                    "evidence_cards.jsonl", "report.md"])
    return result


# ---------------------------------------------------------------------------
# Export (deterministic)
# ---------------------------------------------------------------------------

def write_graph_csv(graph, path):
    cols = ["kind", "id", "type_or_relation", "name_or_endpoints", "source_id",
            "paragraph_id", "evidence_strength", "speaker", "quote"]
    rows = []
    for n in graph.get("nodes", []):
        rows.append({
            "kind": "node", "id": n.get("id", ""),
            "type_or_relation": n.get("type", ""), "name_or_endpoints": n.get("name", ""),
            "source_id": n.get("source_id", ""), "paragraph_id": n.get("paragraph_id", ""),
            "evidence_strength": n.get("evidence_strength", ""), "speaker": n.get("speaker", ""),
            "quote": n.get("quote", ""),
        })
    for e in graph.get("edges", []):
        rows.append({
            "kind": "edge", "id": e.get("id", ""),
            "type_or_relation": e.get("relation", ""),
            "name_or_endpoints": "%s->%s" % (e.get("source", ""), e.get("target", "")),
            "source_id": e.get("source_id", ""), "paragraph_id": e.get("paragraph_id", ""),
            "evidence_strength": e.get("evidence_strength", ""), "speaker": e.get("speaker", ""),
            "quote": e.get("quote", ""),
        })
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _add_data(parent, key, value):
    d = ET.SubElement(parent, "data", key=key)
    d.text = "" if value is None else str(value)
    return d


def write_graphml(graph, path):
    ns = "http://graphml.graphdrawing.org/xmlns"
    ET.register_namespace("", ns)
    root = ET.Element("{%s}graphml" % ns)
    for key, for_ in (("label", "node"), ("type", "node"), ("source_id", "node"),
                      ("paragraph_id", "node")):
        k = ET.SubElement(root, "{%s}key" % ns)
        k.set("id", key)
        k.set("for", for_)
        k.set("attr.name", key)
        k.set("attr.type", "string")
    for key in ("relation", "source_id", "paragraph_id"):
        k = ET.SubElement(root, "{%s}key" % ns)
        k.set("id", key)
        k.set("for", "edge")
        k.set("attr.name", key)
        k.set("attr.type", "string")
    g = ET.SubElement(root, "{%s}graph" % ns)
    g.set("id", "G")
    g.set("edgedefault", "directed")

    for n in graph.get("nodes", []):
        node = ET.SubElement(g, "{%s}node" % ns)
        node.set("id", str(n.get("id", "")))
        _add_data(node, "label", n.get("name", ""))
        _add_data(node, "type", n.get("type", ""))
        _add_data(node, "source_id", n.get("source_id", ""))
        _add_data(node, "paragraph_id", n.get("paragraph_id", ""))
    for e in graph.get("edges", []):
        edge = ET.SubElement(g, "{%s}edge" % ns)
        edge.set("source", str(e.get("source", "")))
        edge.set("target", str(e.get("target", "")))
        _add_data(edge, "relation", e.get("relation", ""))
        _add_data(edge, "source_id", e.get("source_id", ""))
        _add_data(edge, "paragraph_id", e.get("paragraph_id", ""))

    tree = ET.ElementTree(root)
    try:
        ET.indent(tree, space="  ")
    except AttributeError:
        pass
    ensure_dir(os.path.dirname(path) or ".")
    tree.write(path, encoding="utf-8", xml_declaration=True)


def write_evidence_cards(graph, path):
    lines = []
    for n in graph.get("nodes", []):
        lines.append(json.dumps({
            "kind": "node", "id": n.get("id", ""), "type": n.get("type", ""),
            "name": n.get("name", ""), "surface": n.get("surface", []),
            "source_id": n.get("source_id", ""), "paragraph_id": n.get("paragraph_id", ""),
            "quote": n.get("quote", ""), "evidence_strength": n.get("evidence_strength", ""),
            "speaker": n.get("speaker", ""), "note": n.get("note", ""),
        }, ensure_ascii=False, sort_keys=True))
    for e in graph.get("edges", []):
        lines.append(json.dumps({
            "kind": "edge", "id": e.get("id", ""), "source": e.get("source", ""),
            "target": e.get("target", ""), "relation": e.get("relation", ""),
            "source_id": e.get("source_id", ""), "paragraph_id": e.get("paragraph_id", ""),
            "quote": e.get("quote", ""), "evidence_strength": e.get("evidence_strength", ""),
            "speaker": e.get("speaker", ""), "condition": e.get("condition", ""),
            "note": e.get("note", ""),
        }, ensure_ascii=False, sort_keys=True))
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + ("\n" if lines else ""))


def _md_quote(s):
    return (s or "").replace("\n", " ")


def write_report(result, path):
    graph = result.get("graph", {"nodes": [], "edges": []})
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    lines = []
    lines.append("# 文献知识图谱报告")
    lines.append("")
    lines.append("- case_id: `%s`" % (result.get("case_id"),))
    lines.append("- status: `%s`" % (result.get("status"),))
    lines.append("- 节点数: %d；边数: %d" % (len(nodes), len(edges)))
    lines.append("- 对齐数: %d；查询数: %d" % (len(result.get("alignments", [])),
                                              len(result.get("queries", []))))
    v = result.get("validation", {})
    lines.append("- 校验错误: %d；警告: %d；坏 JSONL 行: %d" % (len(v.get("errors", [])),
                                                              len(v.get("warnings", [])),
                                                              len(v.get("bad_jsonl_lines", []))))
    lines.append("- 确定性: `%s`；build_hash: `%s`" % (v.get("deterministic", False),
                                                       v.get("build_hash", "")))
    lines.append("")
    if result.get("summary"):
        lines.append("## 摘要")
        lines.append("")
        lines.append(str(result["summary"]))
        lines.append("")
    lines.append("## 节点")
    lines.append("")
    for n in nodes:
        lines.append("- `%s` [%s] %s —— %s / %s" % (n.get("id"), n.get("type", ""),
                                                     n.get("name", ""),
                                                     n.get("source_id", ""),
                                                     n.get("paragraph_id", "")))
        if n.get("quote"):
            lines.append("  > %s" % _md_quote(n.get("quote")))
    lines.append("")
    lines.append("## 边")
    lines.append("")
    for e in edges:
        lines.append("- `%s` %s --[%s]--> %s —— %s / %s" % (e.get("id"),
                                                             e.get("source"),
                                                             e.get("relation"),
                                                             e.get("target"),
                                                             e.get("source_id", ""),
                                                             e.get("paragraph_id", "")))
        if e.get("quote"):
            lines.append("  > %s" % _md_quote(e.get("quote")))
    lines.append("")
    lines.append("## 对齐")
    lines.append("")
    for a in result.get("alignments", []):
        lines.append("- `%s`: %s vs %s -> `%s`（%s）" % (a.get("id"), a.get("node_a"),
                                                          a.get("node_b"), a.get("decision"),
                                                          a.get("basis", "")))
    lines.append("")
    lines.append("## 查询")
    lines.append("")
    for q in result.get("queries", []):
        lines.append("- `%s` %s（%s）" % (q.get("id"), q.get("question", ""), q.get("method", "")))
        if q.get("unknown"):
            lines.append("  - unknown: %s" % ", ".join(str(x) for x in q["unknown"]))
    lines.append("")
    for section in ("limitations", "uncertainty", "pending_human"):
        items = result.get(section, [])
        if items:
            lines.append("## %s" % section)
            lines.append("")
            for x in items:
                lines.append("- %s" % (x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)))
            lines.append("")
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def export_all(result, output_dir):
    ensure_dir(output_dir)
    graph = result.get("graph", {"nodes": [], "edges": []})
    write_json(os.path.join(output_dir, "graph.json"), graph)
    write_graph_csv(graph, os.path.join(output_dir, "graph.csv"))
    write_graphml(graph, os.path.join(output_dir, "graph.graphml"))
    write_evidence_cards(graph, os.path.join(output_dir, "evidence_cards.jsonl"))
    write_report(result, os.path.join(output_dir, "report.md"))
    return ["graph.json", "graph.csv", "graph.graphml", "evidence_cards.jsonl", "report.md"]
