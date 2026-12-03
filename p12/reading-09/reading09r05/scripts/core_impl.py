#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Implementation core for the ``evidence-bound-literature-graph`` Skill.

Standard library only. This module holds the deterministic machinery that the
agent does *not* re-derive by hand: input discovery, generic output-contract
expansion, draft validation, verbatim-quote backtracking, deterministic export
and final assembly of ``result.json``.

It is imported by ``main.py`` (CLI front-end) and ``selftest.py`` (self-test)
and is not meant to be executed directly.
"""

import copy
import csv
import json
import os
import re
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

FINAL_STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

ENTITY_TYPES = frozenset((
    "researcher", "material", "method", "task", "metric", "conclusion",
))
RELATION_TYPES = frozenset((
    "uses", "compares", "outperforms", "supports", "contradicts", "other",
))
SPEAKERS = frozenset(("author_self", "cited_other"))
EVIDENCE_STRENGTHS = frozenset(("direct", "cited", "inferred", "unknown"))

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_QUOTE_CHARS = 400

# Keys conventionally holding a list in a result payload; used to give a
# sensible default ([] rather than null) when the contract carries no type.
LISTISH_TOKENS = frozenset((
    "nodes", "edges", "queries", "alignments", "sources", "uncertainty",
    "pending_human", "change_log", "errors", "warnings", "limitations",
    "evidence", "degradations", "bad_jsonl_lines", "quote_mismatches",
    "contract_missing", "missing_keys", "paragraphs", "materials", "papers",
    "results", "conflicts", "aliases", "authors", "metrics", "tasks",
    "methods", "conclusions", "researchers", "mentions", "unknown", "items",
))

# Draft files the agent appends to, one JSONL record per line.
DRAFT_FILES = ("nodes", "edges", "alignments", "queries")

# Material-ish file kinds that participate in quote backtracking.
MATERIAL_KINDS = frozenset((
    "manifest", "material_index", "primary", "secondary",
    "publisher_xml", "json", "xml", "text", "resources",
))

# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def load_json(path):
    """Return ``(obj, error)``; never raises."""
    if not os.path.isfile(path):
        return None, "missing file"
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None, "file exceeds %d bytes" % MAX_FILE_BYTES
    except OSError:
        pass
    text, err = read_text(path)
    if err and not text:
        return None, err
    try:
        return json.loads(text), None
    except ValueError as exc:
        return None, "json: %s" % exc


def read_text(path):
    """Return ``(text, error)``; tolerant of BOM and bad encoding."""
    if not os.path.isfile(path):
        return "", "missing file"
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return "", "file exceeds %d bytes" % MAX_FILE_BYTES
    except OSError:
        pass
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return "", str(exc)
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "fallback replace decoding"


def write_json(path, obj):
    ensure_dir(os.path.dirname(path) or ".")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def write_text(path, text):
    ensure_dir(os.path.dirname(path) or ".")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def read_jsonl(path):
    """Return ``(items, bad_lines)``; never raises."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            bad.append({"line": 0, "error": "file exceeds %d bytes" % MAX_FILE_BYTES})
            return items, bad
    except OSError:
        pass
    text, err = read_text(path)
    if err and not text:
        bad.append({"line": 0, "error": err})
        return items, bad
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            bad.append({"line": i, "error": str(exc)})
    return items, bad


# --------------------------------------------------------------------------- #
# Input discovery
# --------------------------------------------------------------------------- #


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
    if n == "resources.yaml" or n.endswith(".yaml") or n.endswith(".yml"):
        return "resources"
    if n.endswith(".pdf"):
        return "pdf"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".xml"):
        return "xml"
    if n.endswith(".md") or n.endswith(".txt"):
        return "text"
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


# --------------------------------------------------------------------------- #
# Output-contract handling (the core upgrade: generic, lossless, typed)
# --------------------------------------------------------------------------- #


def _type_default(type_name):
    t = (type_name or "").strip().lower()
    if t in ("array", "list", "sequence"):
        return []
    if t in ("object", "dict", "map", "record"):
        return {}
    if t in ("string", "str", "text"):
        return ""
    return None


def _looks_listish(key):
    k = str(key).strip().lower()
    base = re.sub(r"s$", "", k)
    return k in LISTISH_TOKENS or base in LISTISH_TOKENS


def contract_default(value, key=None):
    """Deep default that mirrors the shape of one contract value."""
    if isinstance(value, dict):
        if "default" in value:
            return copy.deepcopy(value["default"])
        if isinstance(value.get("type"), str) and "default" not in value:
            return _type_default(value["type"])
        out = {}
        for k, v in value.items():
            out[k] = contract_default(v, k)
        return out
    if isinstance(value, list):
        # A list of field names -> the field itself is an empty list.
        if value and all(isinstance(x, str) for x in value):
            return []
        # A single-element schema for array items -> empty list.
        if len(value) == 1 and isinstance(value[0], dict):
            return []
        return []
    if isinstance(value, str):
        return _type_default(value)
    return None


def expand_contract(contract):
    """Return ``{key: default}`` for a contract, preserving every key.

    Accepts a dict (field map or schema), a list of field names, or None.
    Unknown keys are defaulted, never renamed or dropped.
    """
    expanded = {}
    if isinstance(contract, dict):
        for k, v in contract.items():
            if not isinstance(k, str):
                continue
            expanded[k] = [] if _looks_listish(k) else contract_default(v, k)
    elif isinstance(contract, list):
        for k in contract:
            if isinstance(k, str):
                expanded[k] = [] if _looks_listish(k) else None
    return expanded


def load_case(input_dir):
    """Return ``(case_id, contract, error)``; never raises."""
    obj, err = load_json(os.path.join(input_dir, "case.json"))
    if err or not isinstance(obj, dict):
        return None, None, err or "case.json is not a JSON object"
    case_id = (obj.get("case_id") or obj.get("id") or obj.get("caseId")
               or obj.get("challenge_id") or obj.get("challengeId"))
    contract = (obj.get("output_contract") or obj.get("outputContract")
                or obj.get("contract"))
    return case_id, contract, None


# --------------------------------------------------------------------------- #
# Material text index for verbatim-quote backtracking
# --------------------------------------------------------------------------- #


def _extract_source_id(obj):
    if isinstance(obj, dict):
        for k in ("source_id", "doi", "DOI", "id"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def _walk_strings(node, out):
    """Collect ``{paragraph_id, text}`` records plus long string leaves."""
    if isinstance(node, dict):
        text = None
        pid = None
        for k in ("text", "content", "body", "passage", "paragraph"):
            v = node.get(k)
            if isinstance(v, str) and v.strip():
                text = v
                break
        for k in ("id", "paragraph_id", "para_id", "pid", "p_id"):
            v = node.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                pid = str(v)
                break
        if text is not None:
            out.append({"paragraph_id": pid, "text": text})
        for v in node.values():
            _walk_strings(v, out)
    elif isinstance(node, list):
        for item in node:
            _walk_strings(item, out)
    elif isinstance(node, str) and len(node) >= 24:
        out.append({"paragraph_id": None, "text": node})


def build_text_index(input_dir):
    """Index material text so quotes can be verified verbatim.

    Returns a dict with ``paragraphs``, ``all_texts``, ``errors``,
    ``file_source_ids`` (filename -> inner source id) and ``by_source_id``
    (inner source id -> list of filenames).
    """
    paragraphs, all_texts, errors = [], [], []
    file_source_ids = {}
    for rec in discover_inputs(input_dir):
        if rec["kind"] not in MATERIAL_KINDS:
            continue
        source_key = rec["name"]
        text, err = read_text(rec["path"])
        if err and not text:
            errors.append({"file": rec["name"], "error": err})
            continue
        if rec["kind"] in ("manifest", "material_index", "primary",
                           "secondary", "json"):
            try:
                obj = json.loads(text)
            except ValueError as exc:
                errors.append({"file": rec["name"], "error": "json: %s" % exc})
                continue
            file_source_ids[source_key] = _extract_source_id(obj)
            collected = []
            _walk_strings(obj, collected)
            for item in collected:
                paragraphs.append({
                    "source_key": source_key,
                    "paragraph_id": item["paragraph_id"],
                    "text": item["text"],
                })
                all_texts.append({"source_key": source_key, "text": item["text"]})
        else:
            paragraphs.append({
                "source_key": source_key, "paragraph_id": None, "text": text,
            })
            all_texts.append({"source_key": source_key, "text": text})

    by_source_id = {}
    for sk, sid in file_source_ids.items():
        if sid:
            by_source_id.setdefault(str(sid), []).append(sk)
    return {
        "paragraphs": paragraphs,
        "all_texts": all_texts,
        "errors": errors,
        "file_source_ids": file_source_ids,
        "by_source_id": by_source_id,
    }


def _norm_ws(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


_PAGE_LIKE = re.compile(r"^\s*(page\s*)?p?\.?\s*\d+\s*$", re.IGNORECASE)


def locate_quote(quote, source_key, source_id, paragraph_id, index):
    """Verify a quote and return ``(status, note)``.

    status in ``exact | normalized | missing | page_like | empty``.
    A paragraph id that looks like a bare page number is rejected unless it is
    actually present in the indexed material (so genuine numeric JATS ids pass).
    """
    q = (quote or "").strip()
    if not q:
        return "empty", "empty quote"
    if source_key is None and source_id:
        hits = index.get("by_source_id", {}).get(str(source_id)) or []
        if len(hits) == 1:
            source_key = hits[0]
    if paragraph_id and _PAGE_LIKE.match(str(paragraph_id)):
        known = any(
            p.get("paragraph_id") is not None
            and str(p["paragraph_id"]) == str(paragraph_id)
            for p in index["paragraphs"]
        )
        if not known:
            return "page_like", (
                "paragraph_id looks like a PDF page number and is not a known "
                "JATS id: %r" % (paragraph_id,)
            )
    qn = _norm_ws(q)
    candidates = []
    for p in index["paragraphs"]:
        if source_key and p.get("source_key") != source_key:
            continue
        if paragraph_id and p.get("paragraph_id") is not None \
                and str(p["paragraph_id"]) != str(paragraph_id):
            continue
        candidates.append(p["text"])
    if not candidates:
        candidates = [p["text"] for p in index["paragraphs"]]
    for text in candidates:
        if q in text:
            return "exact", None
    for text in candidates:
        if qn and qn in _norm_ws(text):
            return "normalized", "quote matched after whitespace normalisation"
    return "missing", "quote does not occur verbatim in indexed material"


# --------------------------------------------------------------------------- #
# Draft validation
# --------------------------------------------------------------------------- #


def _validate_one(rec, kind, index, ctx):
    if not isinstance(rec, dict):
        ctx["errors"].append("malformed %s record (not an object): %r" % (kind, rec))
        return
    rid = rec.get("id")
    source_key = rec.get("source_key") or rec.get("source_file")
    source_id = rec.get("source_id")
    paragraph_id = rec.get("paragraph_id")
    quote = rec.get("quote")

    if kind == "node":
        if not rec.get("name"):
            ctx["errors"].append("node %r missing name" % (rid,))
        if rec.get("type") not in ENTITY_TYPES:
            ctx["errors"].append(
                "node %r has unknown type %r (allowed: %s)"
                % (rid, rec.get("type"), ",".join(sorted(ENTITY_TYPES)))
            )
    elif kind == "edge":
        if not rec.get("source") or not rec.get("target"):
            ctx["errors"].append("edge %r missing source or target" % (rid,))
        if rec.get("relation") not in RELATION_TYPES:
            ctx["errors"].append(
                "edge %r has unknown relation %r (allowed: %s)"
                % (rid, rec.get("relation"), ",".join(sorted(RELATION_TYPES)))
            )
    elif kind == "alignment":
        if rec.get("decision") not in ("merge", "keep_separate", "unresolved"):
            ctx["errors"].append("alignment %r has invalid decision" % (rid,))
        if not rec.get("basis"):
            ctx["errors"].append("alignment %r missing basis" % (rid,))
    elif kind == "query":
        if not rec.get("question"):
            ctx["errors"].append("query %r missing question" % (rid,))
        if not (rec.get("evidence") or rec.get("unknown")
                or rec.get("result_subgraph")):
            ctx["errors"].append(
                "query %r has no result_subgraph/evidence/unknown" % (rid,)
            )

    # Substantive records (nodes and edges) must carry a locator and a quote.
    if kind in ("node", "edge"):
        if not source_id and not source_key:
            ctx["errors"].append("%s %r missing source_id" % (kind, rid))
        if not paragraph_id:
            ctx["errors"].append("%s %r missing paragraph_id" % (kind, rid))
        qstatus, qnote = locate_quote(quote, source_key, source_id,
                                      paragraph_id, index)
        if qstatus in ("missing", "page_like"):
            ctx["errors"].append("%s %r: %s" % (kind, rid, qnote or qstatus))
            ctx["quote_mismatches"].append({
                "kind": kind, "id": rid, "paragraph_id": paragraph_id,
                "quote": (quote or "")[:MAX_QUOTE_CHARS], "note": qnote or qstatus,
            })
        elif qstatus == "normalized":
            ctx["warnings"].append("%s %r: %s" % (kind, rid, qnote))


def validate_drafts(work_dir, index):
    ctx = {
        "errors": [],
        "warnings": [],
        "bad_jsonl_lines": [],
        "quote_mismatches": [],
        "records": {},
    }
    for kind in DRAFT_FILES:
        items, bad = read_jsonl(os.path.join(work_dir, kind + ".jsonl"))
        ctx["records"][kind] = items
        for b in bad:
            ctx["bad_jsonl_lines"].append({"file": kind + ".jsonl", **b})
            ctx["errors"].append(
                "bad JSONL in %s.jsonl line %s: %s"
                % (kind, b.get("line"), b.get("error"))
            )
        for rec in items:
            _validate_one(rec, kind, index, ctx)
    return ctx


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #


def default_sources(inputs):
    srcs = []
    for r in inputs:
        if r["kind"] in ("case",):
            continue
        srcs.append({
            "file": r["name"],
            "kind": r["kind"],
            "size": r["size"],
            "rel": r["rel"],
        })
    return srcs


def extract_manifest_dois(input_dir):
    obj, _err = load_json(os.path.join(input_dir, "corpus-manifest.json"))
    if not isinstance(obj, dict):
        return {}
    papers = obj.get("papers") or obj.get("documents") or obj.get("items") \
        or obj.get("corpus")
    if not isinstance(papers, list):
        papers = [obj] if any(k in obj for k in ("doi", "DOI", "source_id")) else []
    out = {}
    for p in papers:
        if not isinstance(p, dict):
            continue
        doi = p.get("doi") or p.get("DOI") or p.get("source_id")
        if doi:
            out[str(doi)] = {
                "doi": doi,
                "title": p.get("title"),
                "authors": p.get("authors") or p.get("author"),
            }
    return out


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #


def _md_esc(s):
    return str(s or "").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def write_graph_json(output_dir, nodes, edges):
    write_json(os.path.join(output_dir, "graph.json"), {
        "nodes": nodes, "edges": edges,
    })


def write_graph_csv(output_dir, nodes, edges):
    path = os.path.join(output_dir, "graph.csv")
    ensure_dir(output_dir)
    cols = ["kind", "id", "label", "type", "relation", "source", "target",
            "source_id", "paragraph_id", "evidence_strength", "speaker", "quote"]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for n in nodes:
            w.writerow([
                "node", n.get("id", ""), n.get("name", ""), n.get("type", ""),
                "", "", "", n.get("source_id", ""), n.get("paragraph_id", ""),
                n.get("evidence_strength", ""), n.get("speaker", ""),
                (n.get("quote") or "")[:MAX_QUOTE_CHARS],
            ])
        for e in edges:
            w.writerow([
                "edge", e.get("id", ""), e.get("relation", ""), "",
                e.get("relation", ""), e.get("source", ""), e.get("target", ""),
                e.get("source_id", ""), e.get("paragraph_id", ""),
                e.get("evidence_strength", ""), e.get("speaker", ""),
                (e.get("quote") or "")[:MAX_QUOTE_CHARS],
            ])


def _xmlesc(s):
    return (str(s or "")
            .replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def write_graph_graphml(output_dir, nodes, edges):
    path = os.path.join(output_dir, "graph.graphml")
    ensure_dir(output_dir)
    L = []
    L.append('<?xml version="1.0" encoding="UTF-8"?>')
    L.append('<graphml xmlns="http://graphml.graphdrawing.org/xmlns" '
             'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
             'xsi:schemaLocation="http://graphml.graphdrawing.org/xmlns '
             'http://graphml.graphdrawing.org/xmlns/1.0/graphml.xsd">')
    for kid, for_, an in (
        ("label", "node", "label"), ("type", "node", "type"),
        ("source_id", "node", "source_id"), ("paragraph_id", "node", "paragraph_id"),
        ("evidence_strength", "node", "evidence_strength"),
        ("speaker", "node", "speaker"), ("quote", "node", "quote"),
        ("relation", "edge", "relation"), ("e_source_id", "edge", "source_id"),
        ("e_paragraph_id", "edge", "paragraph_id"), ("e_quote", "edge", "quote"),
    ):
        L.append('  <key id="%s" for="%s" attr.name="%s" attr.type="string"/>'
                 % (kid, for_, an))
    L.append('  <graph id="literature_graph" edgedefault="directed">')
    for n in sorted(nodes, key=lambda x: str(x.get("id", ""))):
        L.append('    <node id="%s">' % _xmlesc(n.get("id", "")))
        for kid, val in (
            ("label", n.get("name")), ("type", n.get("type")),
            ("source_id", n.get("source_id")),
            ("paragraph_id", n.get("paragraph_id")),
            ("evidence_strength", n.get("evidence_strength")),
            ("speaker", n.get("speaker")),
            ("quote", (n.get("quote") or "")[:MAX_QUOTE_CHARS]),
        ):
            L.append('      <data key="%s">%s</data>' % (kid, _xmlesc(val)))
        L.append('    </node>')
    for e in sorted(edges, key=lambda x: str(x.get("id", ""))):
        L.append('    <edge id="%s" source="%s" target="%s">'
                 % (_xmlesc(e.get("id")), _xmlesc(e.get("source")),
                    _xmlesc(e.get("target"))))
        for kid, val in (
            ("relation", e.get("relation")),
            ("e_source_id", e.get("source_id")),
            ("e_paragraph_id", e.get("paragraph_id")),
            ("e_quote", (e.get("quote") or "")[:MAX_QUOTE_CHARS]),
        ):
            L.append('      <data key="%s">%s</data>' % (kid, _xmlesc(val)))
        L.append('    </edge>')
    L.append('  </graph>')
    L.append('</graphml>')
    write_text(path, "\n".join(L) + "\n")


def write_evidence_cards(output_dir, nodes, edges):
    path = os.path.join(output_dir, "evidence_cards.jsonl")
    ensure_dir(output_dir)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for kind, records in (("node", nodes), ("edge", edges)):
            for rec in records:
                fh.write(json.dumps({
                    "kind": kind,
                    "id": rec.get("id"),
                    "source_id": rec.get("source_id"),
                    "paragraph_id": rec.get("paragraph_id"),
                    "quote": rec.get("quote"),
                    "evidence_strength": rec.get("evidence_strength"),
                    "speaker": rec.get("speaker"),
                }, ensure_ascii=False) + "\n")


def write_report(output_dir, result, nodes, edges, alignments, queries):
    path = os.path.join(output_dir, "report.md")
    L = []
    L.append("# 文献知识图谱构建报告")
    L.append("")
    L.append("- case_id: %s" % (result.get("case_id") or "(unknown)"))
    L.append("- status: %s" % result.get("status"))
    L.append("- nodes: %d, edges: %d, alignments: %d, queries: %d"
             % (len(nodes), len(edges), len(alignments), len(queries)))
    L.append("")
    L.append("## 节点")
    L.append("")
    if nodes:
        L.append("| id | type | name | source_id | paragraph_id |")
        L.append("|---|---|---|---|---|")
        for n in nodes:
            L.append("| %s | %s | %s | %s | %s |" % (
                _md_esc(n.get("id")), _md_esc(n.get("type")),
                _md_esc(n.get("name")), _md_esc(n.get("source_id")),
                _md_esc(n.get("paragraph_id")),
            ))
    else:
        L.append("（无节点）")
    L.append("")
    L.append("## 边")
    L.append("")
    if edges:
        L.append("| id | relation | source | target | source_id | paragraph_id |")
        L.append("|---|---|---|---|---|---|")
        for e in edges:
            L.append("| %s | %s | %s | %s | %s | %s |" % (
                _md_esc(e.get("id")), _md_esc(e.get("relation")),
                _md_esc(e.get("source")), _md_esc(e.get("target")),
                _md_esc(e.get("source_id")), _md_esc(e.get("paragraph_id")),
            ))
    else:
        L.append("（无边）")
    L.append("")
    L.append("## 跨篇对齐")
    L.append("")
    for a in alignments:
        L.append("- %s: %s <-> %s [%s] basis: %s" % (
            _md_esc(a.get("id")), _md_esc(a.get("entity_a")),
            _md_esc(a.get("entity_b")), _md_esc(a.get("decision")),
            _md_esc(a.get("basis")),
        ))
    if not alignments:
        L.append("（无对齐记录）")
    L.append("")
    L.append("## 查询")
    L.append("")
    for q in queries:
        L.append("### %s" % _md_esc(q.get("question")))
        L.append("")
        L.append("- method: %s" % _md_esc(q.get("method")))
        L.append("- result_subgraph: %s" % _md_esc(q.get("result_subgraph")))
        L.append("- evidence: %s" % _md_esc(q.get("evidence")))
        L.append("- unknown: %s" % _md_esc(q.get("unknown")))
        L.append("")
    if not queries:
        L.append("（无查询）")
    L.append("## 不确定 / 未报告")
    L.append("")
    for u in result.get("uncertainty") or []:
        L.append("- %s" % _md_esc(u))
    L.append("")
    L.append("## 局限")
    L.append("")
    for u in result.get("limitations") or []:
        L.append("- %s" % _md_esc(u))
    L.append("")
    L.append("## 变更记录")
    L.append("")
    for c in result.get("change_log") or []:
        L.append("- %s %s: %s"
                 % (_md_esc(c.get("ts")), _md_esc(c.get("event")),
                    _md_esc(c.get("note"))))
    L.append("")
    write_text(path, "\n".join(L))


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def cmd_init(args):
    input_dir = args.input or DEFAULT_INPUT
    output_dir = args.output or DEFAULT_OUTPUT
    work_dir = args.work or DEFAULT_WORK
    ensure_dir(output_dir)
    ensure_dir(work_dir)

    case_id, contract, case_err = load_case(input_dir)
    inputs = discover_inputs(input_dir)
    expanded = expand_contract(contract)

    skeleton = {
        "case_id": case_id,
        "status": "in_progress",
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "limitations": [],
        "change_log": [{
            "ts": now_iso(), "event": "init",
            "note": "partial skeleton written before analysis",
        }],
        "validation": {
            "errors": [], "warnings": [], "bad_jsonl_lines": [],
            "quote_mismatches": [], "contract_missing": [],
            "updated": now_iso(),
        },
    }
    skeleton.update(expanded)
    write_json(os.path.join(output_dir, "result.json"), skeleton)

    state = {
        "case_id": case_id,
        "contract": contract,
        "contract_keys": list(expanded.keys()),
        "inputs": inputs,
        "case_error": case_err,
        "created": now_iso(),
    }
    write_json(os.path.join(work_dir, "state.json"), state)

    for kind in DRAFT_FILES:
        path = os.path.join(work_dir, kind + ".jsonl")
        if not os.path.exists(path):
            with open(path, "a", encoding="utf-8") as fh:
                pass

    print("init ok: case_id=%r status=in_progress contract_keys=%s inputs=%d"
          % (case_id, list(expanded.keys()), len(inputs)))
    return 0


def cmd_inspect(args):
    input_dir = args.input or DEFAULT_INPUT
    case_id, contract, case_err = load_case(input_dir)
    inputs = discover_inputs(input_dir)
    expanded = expand_contract(contract)
    print("case_id:", case_id)
    print("case_error:", case_err or "none")
    print("inputs (%d):" % len(inputs))
    for r in inputs:
        print("  - %s [%s] %d bytes" % (r["rel"], r["kind"], r["size"]))
    print("output_contract (%d keys):" % len(expanded))
    for k in sorted(expanded):
        print("  - %s -> %r" % (k, expanded[k]))
    return 0


def cmd_check(args):
    input_dir = args.input or DEFAULT_INPUT
    work_dir = args.work or DEFAULT_WORK
    index = build_text_index(input_dir)
    ctx = validate_drafts(work_dir, index)
    print("check: errors=%d warnings=%d bad_jsonl=%d quote_mismatches=%d"
          % (len(ctx["errors"]), len(ctx["warnings"]),
             len(ctx["bad_jsonl_lines"]), len(ctx["quote_mismatches"])))
    for e in ctx["errors"]:
        print("  ERROR: " + e)
    for w in ctx["warnings"]:
        print("  WARN: " + w)
    return 0


def _deep_equal(a, b):
    return json.dumps(a, sort_keys=True, ensure_ascii=False) \
        == json.dumps(b, sort_keys=True, ensure_ascii=False)


def cmd_assemble(args):
    input_dir = args.input or DEFAULT_INPUT
    output_dir = args.output or DEFAULT_OUTPUT
    work_dir = args.work or DEFAULT_WORK
    ensure_dir(output_dir)
    ensure_dir(work_dir)

    case_id, contract, case_err = load_case(input_dir)
    state, _ = load_json(os.path.join(work_dir, "state.json"))
    state = state if isinstance(state, dict) else {}
    if case_id is None:
        case_id = state.get("case_id")
    if contract is None:
        contract = state.get("contract")
    expanded = expand_contract(contract)
    keys = list(expanded.keys())

    inputs = discover_inputs(input_dir)
    index = build_text_index(input_dir)
    ctx = validate_drafts(work_dir, index)

    meta, _ = load_json(os.path.join(work_dir, "meta.json"))
    meta = meta if isinstance(meta, dict) else {}

    nodes = ctx["records"]["nodes"]
    edges = ctx["records"]["edges"]
    alignments = ctx["records"]["alignments"]
    queries = ctx["records"]["queries"]

    has_materials = any(r["kind"] in MATERIAL_KINDS | {"pdf"} for r in inputs)

    if case_err:
        status = "input_error"
    elif not has_materials:
        status = "insufficient_evidence"
    elif not nodes:
        status = "insufficient_evidence"
    elif ctx["errors"]:
        status = "partial"
    else:
        status = "ok"

    # Build contract fields; fixed fields win on name collisions.
    result = {}
    for k in keys:
        if k == "graph":
            result[k] = {"nodes": nodes, "edges": edges}
        elif k == "nodes":
            result[k] = nodes
        elif k == "edges":
            result[k] = edges
        elif k == "alignments":
            result[k] = alignments
        elif k == "queries":
            result[k] = queries
        elif k in meta:
            result[k] = meta[k]
        else:
            result[k] = expanded.get(k)

    contract_missing = [
        k for k in keys
        if k in result and _deep_equal(result[k], expanded.get(k))
    ]

    sources = meta.get("sources") or default_sources(inputs)
    manifest_dois = extract_manifest_dois(input_dir)
    if manifest_dois:
        sources = sources + [
            {"source_id": d["doi"], "title": d.get("title"),
             "authors": d.get("authors")}
            for d in manifest_dois.values()
        ]

    prev, _ = load_json(os.path.join(output_dir, "result.json"))
    prev_log = prev.get("change_log") if isinstance(prev, dict) \
        and isinstance(prev.get("change_log"), list) else []
    change_log = prev_log + [{
        "ts": now_iso(), "event": "assemble",
        "note": ("assembled: nodes=%d edges=%d alignments=%d queries=%d "
                 "errors=%d") % (len(nodes), len(edges), len(alignments),
                                 len(queries), len(ctx["errors"])),
    }]

    result["case_id"] = case_id
    result["status"] = status
    result["sources"] = sources
    result["uncertainty"] = meta.get("uncertainty") or []
    result["pending_human"] = meta.get("pending_human") or []
    result["limitations"] = meta.get("limitations") or []
    result["change_log"] = change_log
    result["validation"] = {
        "errors": ctx["errors"],
        "warnings": ctx["warnings"],
        "bad_jsonl_lines": ctx["bad_jsonl_lines"],
        "quote_mismatches": ctx["quote_mismatches"],
        "contract_missing": contract_missing,
        "text_index_errors": index["errors"],
        "updated": now_iso(),
    }

    write_json(os.path.join(output_dir, "result.json"), result)
    write_graph_json(output_dir, nodes, edges)
    write_graph_csv(output_dir, nodes, edges)
    write_graph_graphml(output_dir, nodes, edges)
    write_evidence_cards(output_dir, nodes, edges)
    write_report(output_dir, result, nodes, edges, alignments, queries)

    print("assemble ok: case_id=%r status=%s nodes=%d edges=%d alignments=%d "
          "queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
          % (case_id, status, len(nodes), len(edges), len(alignments),
             len(queries), len(ctx["errors"]), len(ctx["warnings"]),
             len(ctx["bad_jsonl_lines"])))
    return 0


def compute_selfcheck(args):
    output_dir = args.output or DEFAULT_OUTPUT
    input_dir = args.input or DEFAULT_INPUT
    work_dir = args.work or DEFAULT_WORK

    result, _ = load_json(os.path.join(output_dir, "result.json"))
    result = result if isinstance(result, dict) else {}
    state, _ = load_json(os.path.join(work_dir, "state.json"))
    state = state if isinstance(state, dict) else {}

    graph = result.get("graph") or {}
    nodes = graph.get("nodes") or result.get("nodes") or []
    edges = graph.get("edges") or result.get("edges") or []
    alignments = result.get("alignments") or []
    queries = result.get("queries") or []
    validation = result.get("validation") or {}

    checks = []

    def add(label, ok, detail=""):
        checks.append({"label": label, "ok": bool(ok), "detail": detail})

    add("case_id present", result.get("case_id") is not None,
        "case_id=%r" % (result.get("case_id"),))
    add("status is a final status", result.get("status") in FINAL_STATUSES,
        "status=%r" % (result.get("status"),))

    node_ok = all(
        isinstance(n, dict) and n.get("source_id") and n.get("paragraph_id")
        and (n.get("quote") or "").strip() for n in nodes
    )
    add("every node has source_id + paragraph_id + quote",
        node_ok, "%d nodes" % len(nodes))

    edge_ok = all(
        isinstance(e, dict) and e.get("source") and e.get("target")
        and e.get("source_id") and e.get("paragraph_id")
        and (e.get("quote") or "").strip() for e in edges
    )
    add("every edge has source/target + source_id + paragraph_id + quote",
        edge_ok, "%d edges" % len(edges))

    add("entity types within the six allowed",
        all(n.get("type") in ENTITY_TYPES for n in nodes),
        ",".join(sorted({str(n.get("type")) for n in nodes})))
    add("relation types within the allowed set",
        all(e.get("relation") in RELATION_TYPES for e in edges),
        ",".join(sorted({str(e.get("relation")) for e in edges})))
    add("at least 3 queries", len(queries) >= 3, "%d queries" % len(queries))
    add("alignments have decision + basis",
        all(a.get("decision") in ("merge", "keep_separate", "unresolved")
            and a.get("basis") for a in alignments),
        "%d alignments" % len(alignments))
    add("no validation errors", not validation.get("errors"),
        "errors=%s" % len(validation.get("errors") or []))
    add("no quote mismatches", not validation.get("quote_mismatches"),
        "mismatches=%s" % len(validation.get("quote_mismatches") or []))

    contract_keys = state.get("contract_keys") or list(
        expand_contract(state.get("contract")).keys()
    )
    if not contract_keys:
        _cid, _contract, _err = load_case(input_dir)
        contract_keys = list(expand_contract(_contract).keys())
    add("all contract fields present in result.json",
        all(k in result for k in contract_keys),
        "keys=%s" % (contract_keys or []))
    add("change_log non-empty", bool(result.get("change_log")),
        "%d entries" % len(result.get("change_log") or []))

    artifacts = ("graph.json", "graph.csv", "graph.graphml",
                 "evidence_cards.jsonl", "report.md")
    exist_ok = all(os.path.isfile(os.path.join(output_dir, f)) for f in artifacts)
    add("exported artifacts exist", exist_ok, ",".join(artifacts))

    graphml_ok = False
    try:
        import xml.etree.ElementTree as ET
        ET.parse(os.path.join(output_dir, "graph.graphml"))
        graphml_ok = True
    except Exception:
        graphml_ok = False
    add("graph.graphml parses as XML", graphml_ok, "graph.graphml")

    # Sanity: two distinct source ids expected for the two-paper cases, but a
    # single source is not an error (degraded single-paper input).
    src_ids = {n.get("source_id") for n in nodes if n.get("source_id")}
    add("at least one distinct source_id", len(src_ids) >= 1,
        "source_ids=%s" % sorted(str(x) for x in src_ids))

    _ = input_dir  # reserved for future checks
    return checks


def cmd_finalize(args):
    rc = cmd_assemble(args)
    checks = compute_selfcheck(args)
    failed = [c["label"] for c in checks if not c["ok"]]
    output_dir = args.output or DEFAULT_OUTPUT

    # Persist unmet checklist items as honest limitations, then keep report.md
    # consistent with the final result.json.
    result, _ = load_json(os.path.join(output_dir, "result.json"))
    if isinstance(result, dict):
        existing = set(result.get("limitations") or [])
        for label in failed:
            entry = "self-check unmet: %s" % label
            if entry not in existing:
                result.setdefault("limitations", []).append(entry)
        log = result.get("change_log") or []
        log.append({
            "ts": now_iso(), "event": "finalize",
            "note": "self-check %d/%d passed; %d unmet written to limitations"
                    % (len(checks) - len(failed), len(checks), len(failed)),
        })
        result["change_log"] = log
        write_json(os.path.join(output_dir, "result.json"), result)
        graph = result.get("graph") or {}
        write_report(output_dir, result,
                     graph.get("nodes") or [], graph.get("edges") or [],
                     result.get("alignments") or [],
                     result.get("queries") or [])

    print("")
    print("self-check:")
    for c in checks:
        mark = "[x]" if c["ok"] else "[ ]"
        line = "%s %s" % (mark, c["label"])
        if c["detail"]:
            line += "  (%s)" % c["detail"]
        print(line)
    passed = sum(1 for c in checks if c["ok"])
    print("")
    print("self-check: %d/%d passed" % (passed, len(checks)))
    return rc
