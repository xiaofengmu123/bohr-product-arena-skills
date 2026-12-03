# -*- coding: utf-8 -*-
"""Core implementation for evidence-first-literature-kg.

Pure standard library. Imported by main.py and selftest.py; not run directly.

Design: the graph is never hand-written into result.json. The Agent works on a
three-layer intermediate representation under /app/work --

  plan.json               extraction plan, corpus inventory, budget, checkpoints
  evidence_records.jsonl  verbatim excerpt ledger (the single source of truth)
  kg_model.json           normalized entities, validated relations, alignments

-- and `assemble` deterministically builds nodes/edges from kg_model.json, runs
the declared queries against that graph, then exports editable artifacts.

Every function here is side-effect free unless a path is passed explicitly, so
the same input always produces the same output (deterministic re-runs).
"""

import csv
import io
import json
import os
import re
import unicodedata
from datetime import datetime, timezone


# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------

ENTITY_TYPES = {"researcher", "material", "method", "task", "metric", "conclusion"}
RELATION_TYPES = {"uses", "compares", "outperforms", "supports", "contradicts", "other"}
SPEAKERS = {"author_self", "cited_other"}
STRENGTHS = {"direct", "cited", "inferred", "unknown"}
ALIGN_DECISIONS = {"merge", "keep_separate", "unresolved"}
QUERY_METHODS = {"neighbors", "relation_filter", "label_match"}
STATUSES = {"ok", "partial", "insufficient_evidence", "input_error", "in_progress"}

NODE_REQUIRED = ("id", "type", "name", "source_id", "paragraph_id", "quote")
EDGE_REQUIRED = ("id", "source", "target", "type", "source_id", "paragraph_id", "quote")
EVIDENCE_REQUIRED = ("id", "kind", "source_id", "paragraph_id", "quote")
ALIGN_REQUIRED = ("id", "candidates", "decision", "basis")
QUERY_REQUIRED = ("id", "question", "method")

MAX_QUOTE_CHARS = 400
MAX_FILE_BYTES = 8 * 1024 * 1024


# ---------------------------------------------------------------------------
# Time / text utilities
# ---------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).isoformat()


def normalize_ws(text):
    """Collapse all whitespace for verbatim-substring matching."""
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    return re.sub(r"\s+", " ", text).strip()


def is_page_like(pid):
    """Reject locators that look like PDF page numbers, not JATS paragraph IDs."""
    if pid is None:
        return True
    s = str(pid).strip().lower()
    if not s:
        return True
    if s.isdigit():
        return True
    if re.search(r"\b(page|pdf|pp\.?)\b", s):
        return True
    if re.match(r"^p\.\s*\d", s):
        return True
    return False


def canonical_paragraph_id(pid):
    """Return a JATS-style paragraph id or '' when unusable."""
    s = str(pid or "").strip()
    if is_page_like(s):
        return ""
    return s


# ---------------------------------------------------------------------------
# Tolerant loading
# ---------------------------------------------------------------------------

def load_json(path):
    """Load a JSON file tolerating BOM / UTF-16 / latin-1. Raises on failure."""
    with open(path, "rb") as fh:
        raw = fh.read()
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("file exceeds %d bytes" % MAX_FILE_BYTES)
    for enc in ("utf-8-sig", "utf-16", "utf-8", "latin-1"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return json.loads(raw.decode("utf-8", errors="replace"))


def load_text(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    if len(raw) > MAX_FILE_BYTES:
        raw = raw[:MAX_FILE_BYTES]
    for enc in ("utf-8-sig", "utf-16", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_jsonl(path):
    """Return (items, bad_lines). Never raises."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    text = load_text(path)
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
    n = name.lower()
    exact = {
        "case.json": "case",
        "task.md": "task",
        "task.txt": "task",
        "corpus-manifest.json": "manifest",
        "material.json": "material_index",
        "primary-material.json": "primary",
        "secondary-material.json": "secondary",
    }
    if n in exact:
        return exact[n]
    if n.endswith("publisher.xml"):
        return "publisher_xml"
    if n.endswith("resources.yaml") or n == "resources.yaml":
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
                "name": fn,
                "path": path,
                "kind": classify(fn),
                "size": size,
                "rel": os.path.relpath(path, input_dir),
            })
    return found


def load_case(input_dir):
    """Return (case_id, contract_keys). Never raises."""
    case_path = os.path.join(input_dir, "case.json")
    case_id = None
    keys = []
    if os.path.isfile(case_path):
        try:
            case = load_json(case_path)
        except Exception:
            case = None
        if isinstance(case, dict):
            case_id = (case.get("case_id") or case.get("id")
                       or case.get("caseId") or case.get("challenge_id"))
            contract = case.get("output_contract") or case.get("outputContract")
            if isinstance(contract, dict):
                keys = list(contract.keys())
            elif isinstance(contract, list):
                keys = [k for k in contract if isinstance(k, str)]
    return case_id, keys


def load_manifest(input_dir):
    """Return list of corpus entries: {source_id, title, authors, license, file, path}."""
    out = []
    for f in discover_inputs(input_dir):
        if f["kind"] != "manifest":
            continue
        try:
            obj = load_json(f["path"])
        except Exception:
            continue
        if isinstance(obj, dict):
            obj = obj.get("papers") or obj.get("corpus") or obj.get("sources") or [obj]
        if isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict):
                    out.append(_normalize_manifest_item(item, f))
    # Fall back to per-material files when no manifest is present.
    if not out:
        for f in discover_inputs(input_dir):
            if f["kind"] in ("primary", "secondary"):
                out.append({
                    "source_id": None,
                    "title": None,
                    "authors": None,
                    "license": None,
                    "file": f["name"],
                    "path": f["path"],
                    "role": "primary" if f["kind"] == "primary" else "secondary",
                })
    return out


def _normalize_manifest_item(item, f):
    sid = item.get("doi") or item.get("source_id") or item.get("id") or item.get("DOI")
    if sid and str(sid).startswith(("http://", "https://")):
        sid = str(sid).rstrip("/").split("/")[-1] or sid
    return {
        "source_id": sid,
        "title": item.get("title"),
        "authors": item.get("authors"),
        "license": item.get("license") or item.get("licence"),
        "hash": item.get("hash") or item.get("sha256"),
        "file": item.get("file") or f["name"],
        "path": item.get("path") or f["path"],
        "role": item.get("role"),
    }


# ---------------------------------------------------------------------------
# Paragraph index (for verbatim backtracking)
# ---------------------------------------------------------------------------

_ID_KEYS = ("id", "paragraph_id", "pid", "para_id", "paragraph", "section_id")
_TEXT_KEYS = ("text", "content", "body", "para", "paragraph_text", "fulltext", "section_text")


def _walk_paragraph_like(obj, out, source_id=None):
    """Tolerantly collect objects that carry an id and a text payload."""
    if isinstance(obj, dict):
        pid = next((obj[k] for k in _ID_KEYS if k in obj and obj[k] not in (None, "")), None)
        txt = next((obj[k] for k in _TEXT_KEYS if k in obj and obj[k] not in (None, "")), None)
        sid = obj.get("source_id") or obj.get("doi") or source_id
        if pid is not None and txt is not None and isinstance(pid, (str, int)) and isinstance(txt, str):
            out.append({"source_id": sid, "paragraph_id": str(pid), "text": txt})
        for v in obj.values():
            _walk_paragraph_like(v, out, sid)
    elif isinstance(obj, list):
        for v in obj:
            _walk_paragraph_like(v, out, source_id)


def build_paragraph_index(input_dir, manifest):
    """Index paragraph text by (source_id, paragraph_id) and by paragraph_id alone."""
    by_key, by_pid = {}, {}
    for f in discover_inputs(input_dir):
        if f["kind"] not in ("material_index", "primary", "secondary", "json"):
            continue
        try:
            obj = load_json(f["path"])
        except Exception:
            continue
        rows = []
        _walk_paragraph_like(obj, rows)
        default_sid = None
        for m in manifest:
            if m.get("file") == f["name"]:
                default_sid = m.get("source_id")
        for r in rows:
            sid = r["source_id"] or default_sid
            pid = canonical_paragraph_id(r["paragraph_id"])
            if not pid:
                continue
            key = (str(sid) if sid else None, pid)
            by_key[key] = r["text"]
            by_pid.setdefault(pid, r["text"])
    return by_key, by_pid


def verify_quote(quote, source_id, paragraph_id, by_key, by_pid):
    """Return (status, message): 'ok' | 'missing' | 'mismatch'."""
    q = normalize_ws(quote)
    if not q:
        return "missing", "empty quote"
    pid = canonical_paragraph_id(paragraph_id)
    if not pid:
        return "missing", "invalid paragraph_id"
    key = (str(source_id) if source_id else None, pid)
    text = by_key.get(key) or (by_pid.get(pid) if pid else None)
    if text is None:
        return "missing", "paragraph text not indexed"
    if q in normalize_ws(text):
        return "ok", ""
    return "mismatch", "quote does not occur verbatim in paragraph"


# ---------------------------------------------------------------------------
# Draft validation
# ---------------------------------------------------------------------------

def _missing(record, required):
    return [k for k in required if record.get(k) in (None, "")]


def _bad_refs(nodes, edges):
    node_ids = {n.get("id") for n in nodes}
    bad = [e.get("id") for e in edges
           if e.get("source") not in node_ids or e.get("target") not in node_ids]
    return bad


def validate_graph_model(model, by_key, by_pid):
    """Validate kg_model.json. Returns (errors, warnings)."""
    errors, warnings = [], []
    nodes = model.get("canonical_entities") or model.get("nodes") or []
    edges = model.get("validated_relations") or model.get("relations") or model.get("edges") or []
    if not isinstance(nodes, list) or not isinstance(edges, list):
        errors.append("kg_model canonical_entities/validated_relations must be lists")
        return errors, warnings

    node_ids, edge_ids = set(), set()
    for n in nodes:
        miss = _missing(n, NODE_REQUIRED)
        if miss:
            errors.append("node %r missing %s" % (n.get("id"), ",".join(miss)))
            continue
        if n["type"] not in ENTITY_TYPES:
            errors.append("node %s bad type %r" % (n["id"], n["type"]))
        if n["id"] in node_ids:
            errors.append("duplicate node id %s" % n["id"])
        node_ids.add(n["id"])
        if len(str(n.get("quote", ""))) > MAX_QUOTE_CHARS:
            errors.append("node %s quote too long" % n["id"])
        if is_page_like(n.get("paragraph_id")):
            errors.append("node %s paragraph_id looks like a PDF page: %r" % (n["id"], n["paragraph_id"]))
        st, _ = verify_quote(n.get("quote"), n.get("source_id"), n.get("paragraph_id"), by_key, by_pid)
        if st == "mismatch":
            errors.append("node %s quote not verbatim" % n["id"])
        elif st == "missing":
            warnings.append("node %s quote not auto-verifiable (%s)" % (n["id"], _))

    for e in edges:
        miss = _missing(e, EDGE_REQUIRED)
        if miss:
            errors.append("edge %r missing %s" % (e.get("id"), ",".join(miss)))
            continue
        if e["type"] not in RELATION_TYPES:
            errors.append("edge %s bad type %r" % (e["id"], e["type"]))
        if e["type"] == "other" and not e.get("note"):
            errors.append("edge %s type=other requires note" % e["id"])
        if e["id"] in edge_ids:
            errors.append("duplicate edge id %s" % e["id"])
        edge_ids.add(e["id"])
        if is_page_like(e.get("paragraph_id")):
            errors.append("edge %s paragraph_id looks like a PDF page: %r" % (e["id"], e["paragraph_id"]))
        st, _ = verify_quote(e.get("quote"), e.get("source_id"), e.get("paragraph_id"), by_key, by_pid)
        if st == "mismatch":
            errors.append("edge %s quote not verbatim" % e["id"])
        elif st == "missing":
            warnings.append("edge %s quote not auto-verifiable" % e["id"])

    bad_refs = _bad_refs(nodes, edges)
    for bid in bad_refs:
        errors.append("edge %s references missing node" % bid)

    aligns = model.get("alignment_decisions") or []
    for a in aligns:
        miss = _missing(a, ALIGN_REQUIRED)
        if miss:
            errors.append("alignment %r missing %s" % (a.get("id"), ",".join(miss)))
            continue
        if a["decision"] not in ALIGN_DECISIONS:
            errors.append("alignment %s bad decision %r" % (a["id"], a["decision"]))
        cands = a.get("candidates") or []
        if not isinstance(cands, list) or len(cands) < 2:
            errors.append("alignment %s candidates must list >=2 ids" % a["id"])
        elif any(c not in node_ids for c in cands):
            errors.append("alignment %s references missing node" % a["id"])
        if a["decision"] == "merge" and not (a.get("evidence") or a.get("evidence_ids")):
            errors.append("alignment %s merge requires evidence/basis" % a["id"])
    return errors, warnings


def validate_evidence_records(records, by_key, by_pid):
    errors, warnings = [], []
    ids = set()
    for r in records:
        miss = _missing(r, EVIDENCE_REQUIRED)
        if miss:
            errors.append("evidence %r missing %s" % (r.get("id"), ",".join(miss)))
            continue
        if r["id"] in ids:
            errors.append("duplicate evidence id %s" % r["id"])
        ids.add(r["id"])
        if is_page_like(r.get("paragraph_id")):
            errors.append("evidence %s paragraph_id looks like a PDF page: %r" % (r["id"], r["paragraph_id"]))
        st, _ = verify_quote(r.get("quote"), r.get("source_id"), r.get("paragraph_id"), by_key, by_pid)
        if st == "mismatch":
            errors.append("evidence %s quote not verbatim" % r["id"])
        elif st == "missing":
            warnings.append("evidence %s quote not auto-verifiable" % r["id"])
    return errors, warnings


def validate_queries(queries, nodes, edges):
    errors = []
    node_ids = {n["id"] for n in nodes}
    edge_ids = {e["id"] for e in edges}
    for q in queries:
        miss = _missing(q, QUERY_REQUIRED)
        if miss:
            errors.append("query %r missing %s" % (q.get("id"), ",".join(miss)))
            continue
        if q["method"] not in QUERY_METHODS:
            errors.append("query %s bad method %r" % (q["id"], q["method"]))
    return errors


# ---------------------------------------------------------------------------
# Deterministic graph assembly + query execution
# ---------------------------------------------------------------------------

def assemble_graph(model):
    nodes = [dict(n) for n in (model.get("canonical_entities") or [])]
    edges = [dict(e) for e in (model.get("validated_relations") or [])]
    for n in nodes:
        n.pop("_internal", None)
    for e in edges:
        e.pop("_internal", None)
    return nodes, edges


def execute_queries(queries, nodes, edges):
    """Run declared queries against the assembled graph; return enriched queries."""
    node_by_id = {n["id"]: n for n in nodes}
    edge_by_id = {e["id"]: e for e in edges}
    name_index = {}
    for n in nodes:
        key = normalize_ws(n.get("name", ""))
        name_index.setdefault(key, []).append(n["id"])
        for s in n.get("surface") or []:
            name_index.setdefault(normalize_ws(s), []).append(n["id"])

    def _evidence(ids, kind):
        out = []
        for i in ids:
            rec = node_by_id.get(i) or edge_by_id.get(i)
            if rec:
                out.append({
                    "id": i,
                    "kind": kind,
                    "source_id": rec.get("source_id"),
                    "paragraph_id": rec.get("paragraph_id"),
                    "quote": rec.get("quote"),
                })
        return out

    results = []
    for q in queries:
        q = dict(q)
        method = q.get("method")
        params = q.get("params") or {}
        sub_nodes, sub_edges, unknown = [], [], []
        try:
            if method == "neighbors":
                start = params.get("node") or params.get("id")
                if not start and params.get("name"):
                    start = name_index.get(normalize_ws(params["name"]), [None])[0]
                hops = int(params.get("max_hops", 1))
                frontier = [start] if start in node_by_id else []
                sub_nodes = list(frontier)
                for _ in range(max(0, hops)):
                    new = []
                    for e in edges:
                        if e["source"] in frontier and e["target"] not in sub_nodes:
                            new.append(e["target"])
                        if e["target"] in frontier and e["source"] not in sub_nodes:
                            new.append(e["source"])
                    sub_nodes.extend(new)
                    frontier = new
                    if not frontier:
                        break
                sub_edges = [e["id"] for e in edges
                             if e["source"] in sub_nodes and e["target"] in sub_nodes]
                if start is None or start not in node_by_id:
                    unknown = "seed node not found: %s" % (params.get("node") or params.get("name"))
            elif method == "relation_filter":
                rel = params.get("relation")
                sub_edges = [e["id"] for e in edges if e["type"] == rel]
                if params.get("source_id"):
                    sub_edges = [i for i in sub_edges
                                 if edge_by_id[i].get("source_id") == params["source_id"]]
                sub_nodes = sorted({edge_by_id[i]["source"] for i in sub_edges}
                                   | {edge_by_id[i]["target"] for i in sub_edges})
                if not sub_edges:
                    unknown = "no relation of type %r found" % rel
            elif method == "label_match":
                term = normalize_ws(params.get("term", ""))
                nt = params.get("node_type")
                sub_nodes = []
                if term:
                    for key, ids in name_index.items():
                        if term in key:
                            for i in ids:
                                if (not nt) or node_by_id[i].get("type") == nt:
                                    sub_nodes.append(i)
                sub_nodes = sorted(set(sub_nodes))
                if not sub_nodes:
                    unknown = "no entity matching term %r" % params.get("term")
            else:
                unknown = "unknown query method %r" % method
        except Exception as exc:  # query must never crash assembly
            unknown = "query error: %s" % exc
        q["subgraph"] = {"nodes": sub_nodes, "edges": sub_edges}
        q["evidence"] = _evidence(sub_nodes, "node") + _evidence(sub_edges, "edge")
        q["unknown"] = (q.get("unknown") or "") + ((" | " + unknown) if unknown else "")
        q["result_count"] = {"nodes": len(sub_nodes), "edges": len(sub_edges)}
        results.append(q)
    return results


# ---------------------------------------------------------------------------
# Export helpers (pure standard library, editable artifacts)
# ---------------------------------------------------------------------------

def _graphml(nodes, edges):
    esc = lambda s: (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    buf = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
           '  <key id="kind" for="node" attr.name="kind" attr.type="string"/>',
           '  <key id="type" for="node" attr.name="type" attr.type="string"/>',
           '  <key id="source_id" for="node" attr.name="source_id" attr.type="string"/>',
           '  <key id="paragraph_id" for="node" attr.name="paragraph_id" attr.type="string"/>',
           '  <key id="rel" for="edge" attr.name="relation" attr.type="string"/>',
           '  <key id="src" for="edge" attr.name="source_id" attr.type="string"/>',
           '  <key id="par" for="edge" attr.name="paragraph_id" attr.type="string"/>',
           '  <graph id="kg" edgedefault="directed">']
    for n in nodes:
        buf.append('    <node id="%s">' % esc(n["id"]))
        buf.append('      <data key="kind">node</data>')
        buf.append('      <data key="type">%s</data>' % esc(n.get("type")))
        buf.append('      <data key="source_id">%s</data>' % esc(n.get("source_id")))
        buf.append('      <data key="paragraph_id">%s</data>' % esc(n.get("paragraph_id")))
        buf.append('    </node>')
    for e in edges:
        buf.append('    <edge id="%s" source="%s" target="%s">' % (esc(e["id"]), esc(e["source"]), esc(e["target"])))
        buf.append('      <data key="rel">%s</data>' % esc(e.get("type")))
        buf.append('      <data key="src">%s</data>' % esc(e.get("source_id")))
        buf.append('      <data key="par">%s</data>' % esc(e.get("paragraph_id")))
        buf.append('    </edge>')
    buf.append('  </graph>')
    buf.append('</graphml>')
    return "\n".join(buf)


def export_artifacts(output_dir, nodes, edges, aligns, queries, model, evidence_records, report_lines):
    os.makedirs(output_dir, exist_ok=True)
    _w = lambda name, text: open(os.path.join(output_dir, name), "w", encoding="utf-8").write(text)

    graph_obj = {"nodes": nodes, "edges": edges}
    _w("graph.json", json.dumps(graph_obj, ensure_ascii=False, indent=2) + "\n")

    buf = io.StringIO()
    wcsv = csv.writer(buf, lineterminator="\n")
    wcsv.writerow(["id", "kind", "type", "name", "source", "target", "source_id",
                   "paragraph_id", "quote"])
    for n in nodes:
        wcsv.writerow([n["id"], "node", n.get("type"), n.get("name"), "", "",
                       n.get("source_id"), n.get("paragraph_id"), n.get("quote")])
    for e in edges:
        wcsv.writerow([e["id"], "edge", e.get("type"), "", e.get("source"), e.get("target"),
                       e.get("source_id"), e.get("paragraph_id"), e.get("quote")])
    _w("graph.csv", buf.getvalue())

    _w("graph.graphml", _graphml(nodes, edges))

    ev_lines = [json.dumps(r, ensure_ascii=False) for r in evidence_records]
    _w("evidence_cards.jsonl", "\n".join(ev_lines) + ("\n" if ev_lines else ""))

    _w("kg_model.json", json.dumps(model, ensure_ascii=False, indent=2) + "\n")
    _w("report.md", "\n".join(report_lines) + "\n")
    return graph_obj


def render_report(case_id, status, nodes, edges, aligns, queries, errors, warnings,
                  bad_lines, limitations, runtime, sources):
    L = ["# 文献知识图谱构建报告", ""]
    L.append("- case_id: %s" % (case_id if case_id else "unknown"))
    L.append("- status: %s" % status)
    L.append("- nodes: %d  edges: %d  alignments: %d  queries: %d" %
             (len(nodes), len(edges), len(aligns), len(queries)))
    L.append("- validation: ERRORS=%d WARNINGS=%d bad_jsonl=%d" %
             (len(errors), len(warnings), len(bad_lines)))
    L.append("- runtime: %s" % json.dumps(runtime, ensure_ascii=False))
    L.append("")
    L.append("## 来源")
    for s in sources:
        L.append("- %s: %s" % (s.get("source_id") or s.get("file") or "unknown",
                               s.get("title") or s.get("file") or ""))
    L.append("")
    L.append("## 节点")
    L.append("| id | type | name | source_id | paragraph_id |")
    L.append("|-|-|-|-|-|")
    for n in nodes:
        L.append("| %s | %s | %s | %s | %s |" % (n["id"], n.get("type"), n.get("name"),
                 n.get("source_id"), n.get("paragraph_id")))
    L.append("")
    L.append("## 边")
    L.append("| id | type | source -> target | source_id | paragraph_id |")
    L.append("|-|-|-|-|-|")
    for e in edges:
        L.append("| %s | %s | %s -> %s | %s | %s |" % (e["id"], e.get("type"),
                 e.get("source"), e.get("target"), e.get("source_id"), e.get("paragraph_id")))
    L.append("")
    L.append("## 跨篇对齐")
    for a in aligns:
        L.append("- %s: %s -> %s (%s)" % (a.get("id"), a.get("candidates"),
                                          a.get("decision"), a.get("basis")))
    L.append("")
    L.append("## 查询")
    for q in queries:
        L.append("- %s: %s" % (q.get("id"), q.get("question")))
        sub = q.get("subgraph") or {}
        L.append("  - 结果: %s nodes, %s edges; unknown: %s" %
                 (sub.get("nodes") and len(sub["nodes"]) or 0,
                  sub.get("edges") and len(sub["edges"]) or 0,
                  q.get("unknown") or "-"))
    L.append("")
    L.append("## 限制与不确定性")
    for x in limitations:
        L.append("- %s" % x)
    if not limitations:
        L.append("- （无）")
    return L
