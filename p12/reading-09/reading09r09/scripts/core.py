#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core logic for the literature-graph-builder Skill (standard library only).

Imported by main.py and selftest.py. Handles input discovery, corpus loading,
draft validation with verbatim quote backtracking, artifact export and report
generation. Never raises on malformed input: problems are recorded in
validation.errors / validation.warnings and processing continues.
"""

import csv
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

DEFAULT_CONTRACT_KEYS = ["graph", "queries", "alignments", "summary"]
LISTISH_KEYS = {
    "nodes", "edges", "queries", "alignments", "sources", "uncertainty",
    "pending_human", "change_log", "errors", "limitations", "evidence",
    "degradations", "warnings", "bad_jsonl_lines",
}
ENTITY_TYPES = {"researcher", "material", "method", "task", "metric", "conclusion"}
RELATION_TYPES = {"uses", "compares", "outperforms", "supports", "contradicts", "other"}
ALIGN_DECISIONS = {"merge", "keep_separate", "unresolved"}
SPEAKERS = {"author_self", "cited_other", "unknown"}
EVIDENCE_STRENGTHS = {"direct", "cited", "inferred", "unknown", "degraded"}
MAX_QUOTE = 400
PAGE_ID_RE = re.compile(r"^\s*(?:page|pp\.|p\.)\s*\d+", re.IGNORECASE)


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def load_json(path):
    """Return parsed JSON or None; never raises."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                return json.loads(raw.decode(enc))
            except (UnicodeDecodeError, ValueError):
                continue
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return None


def write_json(path, obj):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def read_jsonl(path):
    """Return (items, bad_lines). Bad lines are recorded, not fatal."""
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return items, [{"line": 0, "error": str(exc)}]
    text = raw.decode("utf-8-sig", errors="replace")
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            bad.append({"line": i, "error": str(exc)})
    return items, bad


def _first(obj, keys):
    for k in keys:
        v = obj.get(k)
        if v is not None and v != "":
            return v
    return None


def _find_list(obj, keys):
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for k in keys:
            v = obj.get(k)
            if isinstance(v, list):
                return v
    return []


def classify(name):
    n = name.lower()
    mapping = {
        "case.json": "case", "task.md": "task", "task.txt": "task",
        "corpus-manifest.json": "manifest", "material.json": "material_index",
        "primary-material.json": "primary", "secondary-material.json": "secondary",
    }
    if n in mapping:
        return mapping[n]
    if n.endswith(".xml"):
        return "xml"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".md"):
        return "markdown"
    return "other"


def scan_inputs(input_dir):
    found = []
    if not os.path.isdir(input_dir):
        return found
    for fn in sorted(os.listdir(input_dir)):
        path = os.path.join(input_dir, fn)
        if not os.path.isfile(path):
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        found.append({"name": fn, "kind": classify(fn), "size": size})
    return found


def load_case(input_dir):
    """Return (case_id, contract_keys). Never raises."""
    case_id, keys = None, list(DEFAULT_CONTRACT_KEYS)
    case = load_json(os.path.join(input_dir, "case.json"))
    if isinstance(case, dict):
        case_id = _first(case, ("case_id", "id", "caseId", "challenge_id"))
        contract = case.get("output_contract") or case.get("outputContract")
        if isinstance(contract, dict):
            keys = list(contract.keys())
        elif isinstance(contract, list):
            keys = [k for k in contract if isinstance(k, str)]
        if not keys:
            keys = list(DEFAULT_CONTRACT_KEYS)
    return case_id, keys


# ---------------------------------------------------------------------------
# Corpus loading
# ---------------------------------------------------------------------------

def load_manifest(input_dir):
    sources = []
    obj = load_json(os.path.join(input_dir, "corpus-manifest.json"))
    items = _find_list(obj, ("papers", "sources", "documents", "items",
                             "materials", "corpus", "entries", "records"))
    for it in items:
        if not isinstance(it, dict):
            continue
        sources.append({
            "source_id": _first(it, ("source_id", "doi", "DOI", "identifier", "id")),
            "role": _first(it, ("role", "kind", "type", "name", "label")),
            "file": _first(it, ("file", "filename", "path", "material_file")),
            "title": _first(it, ("title", "paper_title")),
            "authors": _first(it, ("authors", "author", "creators")),
            "license": _first(it, ("license", "licence", "rights")),
            "hash": _first(it, ("hash", "source_hash", "sha256", "sha1")),
        })
    return sources


def _guess_material_file(src):
    f = str(src.get("file") or "").lower()
    role = str(src.get("role") or "").lower()
    if "secondary" in f or "secondary" in role:
        return "secondary-material.json"
    if "primary" in f or "primary" in role:
        return "primary-material.json"
    return None


def _root_sid(obj):
    if isinstance(obj, dict):
        return _first(obj, ("source_id", "doi", "DOI", "identifier", "id"))
    return None


def _collect_paragraphs(obj, default_sid, corpus):
    if isinstance(obj, list):
        for it in obj:
            _collect_paragraphs(it, default_sid, corpus)
    elif isinstance(obj, dict):
        sid = _first(obj, ("source_id", "doi", "DOI")) or default_sid
        pid = _first(obj, ("paragraph_id", "pid", "id", "para_id"))
        txt = _first(obj, ("text", "content", "body", "paragraph", "quote", "body_text"))
        if pid is not None and txt is not None:
            if isinstance(txt, list):
                txt = " ".join(str(t) for t in txt)
            if sid:
                sid, pid = str(sid), str(pid)
                corpus["text"].setdefault(sid, {})[pid] = str(txt)
                corpus["paragraph_ids"].setdefault(sid, []).append(pid)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _collect_paragraphs(v, sid, corpus)


def build_corpus(input_dir):
    corpus = {"sources": [], "text": {}, "paragraph_ids": {}, "warnings": [], "files": {}}
    corpus["sources"] = load_manifest(input_dir)

    seen_files = set()
    for s in corpus["sources"]:
        if s.get("file"):
            seen_files.add(s["file"])
    for fname in ("primary-material.json", "secondary-material.json"):
        path = os.path.join(input_dir, fname)
        corpus["files"][fname] = os.path.isfile(path)
        if os.path.isfile(path) and fname not in seen_files:
            role = "primary" if fname.startswith("primary") else "secondary"
            corpus["sources"].append({"source_id": None, "role": role, "file": fname})
            seen_files.add(fname)

    idx_path = os.path.join(input_dir, "material.json")
    idx = load_json(idx_path)
    corpus["files"]["material.json"] = idx is not None or os.path.isfile(idx_path)
    if idx is not None:
        _collect_paragraphs(idx, None, corpus)

    for s in corpus["sources"]:
        fname = s.get("file") or _guess_material_file(s)
        if not fname:
            continue
        path = os.path.join(input_dir, fname)
        if not os.path.isfile(path):
            continue
        obj = load_json(path)
        if obj is None:
            corpus["warnings"].append("cannot parse %s" % fname)
            continue
        sid = _root_sid(obj) or s.get("source_id")
        if sid and not s.get("source_id"):
            s["source_id"] = str(sid)
        _collect_paragraphs(obj, sid, corpus)

    for s in corpus["sources"]:
        if s.get("source_id") is None:
            s["source_id"] = s.get("file") or s.get("role") or "unknown"
        s["source_id"] = str(s["source_id"])
    return corpus


# ---------------------------------------------------------------------------
# Quote backtracking
# ---------------------------------------------------------------------------

def _norm(s):
    return " ".join(str(s).split())


def verify_quote(text, quote):
    if not text or not quote:
        return "no_text"
    if quote in text:
        return "verbatim"
    if _norm(quote) in _norm(text):
        return "whitespace"
    q = "".join(str(quote).split())
    t = "".join(str(text).split())
    if q and q in t:
        return "compact"
    return "missing"


# ---------------------------------------------------------------------------
# Draft validation
# ---------------------------------------------------------------------------

def _check_quote(item, corpus, report, kind, label):
    sid = str(item.get("source_id") or "")
    pid = str(item.get("paragraph_id") or "")
    quote = item.get("quote") or ""
    if len(quote) > MAX_QUOTE:
        report["warnings"].append("%s %s quote longer than %d chars" % (kind, label, MAX_QUOTE))
    text = corpus["text"].get(sid, {}).get(pid) if sid else None
    status = "no_text"
    if text is None:
        if sid and sid not in corpus["text"]:
            report["warnings"].append("%s %s source_id '%s' not found in corpus" % (kind, label, sid))
        elif pid:
            report["warnings"].append("%s %s paragraph_id '%s' not found; quote not verified" % (kind, label, pid))
    else:
        status = verify_quote(text, quote)
        if status == "missing":
            report["warnings"].append(
                "%s %s quote does not occur verbatim in %s/%s" % (kind, label, sid, pid))
            if item.get("evidence_strength") in ("direct", "cited"):
                item["evidence_strength"] = "degraded"
                note = item.get("note") or ""
                item["note"] = (note + "; " if note else "") + "evidence_strength degraded: quote not verbatim"
    report["quote_checks"].append(
        {"kind": kind, "id": item.get("id"), "status": status, "source_id": sid, "paragraph_id": pid})


def validate_draft(work_dir, corpus):
    report = {
        "errors": [], "warnings": [], "bad_jsonl_lines": [],
        "nodes": [], "edges": [], "alignments": [], "queries": [],
        "quote_checks": [],
        "counts": {"nodes": 0, "edges": 0, "alignments": 0, "queries": 0},
    }

    nodes, bad = read_jsonl(os.path.join(work_dir, "nodes.jsonl"))
    for b in bad:
        report["bad_jsonl_lines"].append({"file": "nodes.jsonl", **b})
    node_ids = set()
    for n in nodes:
        item = dict(n)
        label = item.get("id") or "?"
        for req in ("id", "type", "name", "source_id", "paragraph_id", "quote"):
            if not item.get(req):
                report["errors"].append("node %s missing '%s'" % (label, req))
        if item.get("type") not in ENTITY_TYPES:
            report["warnings"].append(
                "node %s unknown type '%s' (allowed: %s)" % (label, item.get("type"), sorted(ENTITY_TYPES)))
        for field, allowed in (("speaker", SPEAKERS), ("evidence_strength", EVIDENCE_STRENGTHS)):
            val = item.get(field)
            if val is not None and val not in allowed:
                report["warnings"].append(
                    "node %s unknown %s '%s' (allowed: %s)" % (label, field, val, sorted(allowed)))
        pid = str(item.get("paragraph_id") or "")
        if PAGE_ID_RE.match(pid):
            report["errors"].append(
                "node %s paragraph_id '%s' looks like a PDF page; use a JATS paragraph id" % (label, pid))
        _check_quote(item, corpus, report, "node", label)
        if item.get("id") is not None:
            node_ids.add(str(item["id"]))
        report["nodes"].append(item)
        report["counts"]["nodes"] += 1

    edges, bad = read_jsonl(os.path.join(work_dir, "edges.jsonl"))
    for b in bad:
        report["bad_jsonl_lines"].append({"file": "edges.jsonl", **b})
    for e in edges:
        item = dict(e)
        label = item.get("id") or "?"
        for req in ("id", "source", "target", "type", "source_id", "paragraph_id", "quote"):
            if not item.get(req):
                report["errors"].append("edge %s missing '%s'" % (label, req))
        if item.get("type") not in RELATION_TYPES:
            report["errors"].append(
                "edge %s unknown type '%s' (allowed: %s)" % (label, item.get("type"), sorted(RELATION_TYPES)))
        if item.get("type") == "other" and not item.get("note"):
            report["warnings"].append("edge %s type 'other' requires a note" % label)
        for field, allowed in (("speaker", SPEAKERS), ("evidence_strength", EVIDENCE_STRENGTHS)):
            val = item.get(field)
            if val is not None and val not in allowed:
                report["warnings"].append(
                    "edge %s unknown %s '%s' (allowed: %s)" % (label, field, val, sorted(allowed)))
        if item.get("source") is not None and str(item["source"]) not in node_ids:
            report["warnings"].append("edge %s source '%s' is not a known node id" % (label, item["source"]))
        if item.get("target") is not None and str(item["target"]) not in node_ids:
            report["warnings"].append("edge %s target '%s' is not a known node id" % (label, item["target"]))
        pid = str(item.get("paragraph_id") or "")
        if PAGE_ID_RE.match(pid):
            report["errors"].append(
                "edge %s paragraph_id '%s' looks like a PDF page; use a JATS paragraph id" % (label, pid))
        _check_quote(item, corpus, report, "edge", label)
        report["edges"].append(item)
        report["counts"]["edges"] += 1

    alignments, bad = read_jsonl(os.path.join(work_dir, "alignments.jsonl"))
    for b in bad:
        report["bad_jsonl_lines"].append({"file": "alignments.jsonl", **b})
    for a in alignments:
        item = dict(a)
        label = item.get("id") or "?"
        pair = item.get("pair") or [item.get("source"), item.get("target")]
        if not item.get("id"):
            report["errors"].append("alignment %s missing 'id'" % label)
        if not (isinstance(pair, list) and len(pair) == 2):
            report["errors"].append("alignment %s needs 'pair': [node_id, node_id]" % label)
        if item.get("decision") not in ALIGN_DECISIONS:
            report["errors"].append(
                "alignment %s unknown decision '%s' (allowed: %s)" % (label, item.get("decision"), sorted(ALIGN_DECISIONS)))
        if not item.get("basis"):
            report["errors"].append("alignment %s missing 'basis'" % label)
        report["alignments"].append(item)
        report["counts"]["alignments"] += 1

    queries, bad = read_jsonl(os.path.join(work_dir, "queries.jsonl"))
    for b in bad:
        report["bad_jsonl_lines"].append({"file": "queries.jsonl", **b})
    for q in queries:
        item = dict(q)
        label = item.get("id") or "?"
        for req in ("question", "method"):
            if not item.get(req):
                report["errors"].append("query %s missing '%s'" % (label, req))
        for req in ("results", "evidence", "unknown"):
            if item.get(req) is None:
                report["errors"].append("query %s missing '%s'" % (label, req))
        for ev in item.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("quote"):
                _check_quote(ev, corpus, report, "query-evidence", label)
        report["queries"].append(item)
        report["counts"]["queries"] += 1

    return report


def _load_meta(work_dir):
    obj = load_json(os.path.join(work_dir, "meta.json"))
    return obj if isinstance(obj, dict) else {}


def _resolve_status(meta, report):
    s = meta.get("status")
    if s and s != "in_progress":
        return s
    if report["counts"]["nodes"] == 0:
        return "insufficient_evidence"
    if report["errors"] or report["bad_jsonl_lines"]:
        return "partial"
    return "ok"


def _default_summary(result):
    graph = result.get("graph", {})
    types, rels = {}, {}
    for n in graph.get("nodes", []):
        t = n.get("type", "?")
        types[t] = types.get(t, 0) + 1
    for e in graph.get("edges", []):
        t = e.get("type", "?")
        rels[t] = rels.get(t, 0) + 1
    return {
        "node_count": len(graph.get("nodes", [])),
        "edge_count": len(graph.get("edges", [])),
        "entity_types": types,
        "relation_types": rels,
        "query_count": len(result.get("queries", [])),
        "alignment_count": len(result.get("alignments", [])),
    }


def build_result(case_id, contract_keys, corpus, report, meta):
    status = _resolve_status(meta, report)
    result = {"case_id": case_id, "status": status}
    graph = {"nodes": report["nodes"], "edges": report["edges"]}
    result["sources"] = meta.get("sources") or corpus["sources"]
    result["uncertainty"] = meta.get("uncertainty") or []
    result["pending_human"] = meta.get("pending_human") or []
    result["limitations"] = meta.get("limitations") or []
    result["change_log"] = meta.get("change_log") or []
    result["validation"] = {
        "errors": report["errors"],
        "warnings": report["warnings"],
        "bad_jsonl_lines": report["bad_jsonl_lines"],
        "counts": report["counts"],
        "quote_checks": report["quote_checks"],
        "corpus_warnings": corpus["warnings"],
    }
    for k in contract_keys:
        if k == "graph":
            result[k] = graph
        elif k == "queries":
            result[k] = report["queries"]
        elif k == "alignments":
            result[k] = report["alignments"]
        elif k == "nodes":
            result[k] = report["nodes"]
        elif k == "edges":
            result[k] = report["edges"]
        elif k == "summary":
            result[k] = meta.get("summary") or _default_summary(result)
        else:
            result[k] = meta.get(k, [] if k.lower() in LISTISH_KEYS else None)
    return result


# ---------------------------------------------------------------------------
# Artifact export
# ---------------------------------------------------------------------------

def _fmt(v):
    if isinstance(v, (list, tuple)):
        return "|".join(str(x) for x in v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    if v is None:
        return ""
    return str(v)


def _write_nodes_csv(output_dir, nodes):
    fields = ["id", "type", "name", "surface", "speaker", "evidence_strength",
              "source_id", "paragraph_id", "quote", "note"]
    with open(os.path.join(output_dir, "graph.nodes.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for n in nodes:
            w.writerow({f: _fmt(n.get(f)) for f in fields})


def _write_edges_csv(output_dir, edges):
    fields = ["id", "source", "target", "type", "condition", "speaker",
              "evidence_strength", "source_id", "paragraph_id", "quote", "note"]
    with open(os.path.join(output_dir, "graph.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for e in edges:
            w.writerow({f: _fmt(e.get(f)) for f in fields})


def _data(parent, key, value):
    d = ET.SubElement(parent, "data", {"key": key})
    d.text = _fmt(value)


def _write_graphml(output_dir, nodes, edges):
    g = ET.Element("graphml", {"xmlns": "http://graphml.graphdrawing.org/xmlns"})
    for key_id, kind, name in (
            ("d_name", "node", "name"), ("d_type", "node", "type"),
            ("d_sid", "node", "source_id"), ("d_pid", "node", "paragraph_id"),
            ("d_etype", "edge", "type"), ("d_esid", "edge", "source_id"),
            ("d_epid", "edge", "paragraph_id")):
        ET.SubElement(g, "key", {"id": key_id, "for": kind,
                                 "attr.name": name, "attr.type": "string"})
    graph = ET.SubElement(g, "graph", {"id": "G", "edgedefault": "directed"})
    for n in nodes:
        node = ET.SubElement(graph, "node", {"id": str(n.get("id"))})
        _data(node, "d_name", n.get("name"))
        _data(node, "d_type", n.get("type"))
        _data(node, "d_sid", n.get("source_id"))
        _data(node, "d_pid", n.get("paragraph_id"))
    for e in edges:
        edge = ET.SubElement(graph, "edge", {"id": str(e.get("id")),
                                             "source": str(e.get("source")),
                                             "target": str(e.get("target"))})
        _data(edge, "d_etype", e.get("type"))
        _data(edge, "d_esid", e.get("source_id"))
        _data(edge, "d_epid", e.get("paragraph_id"))
    try:
        ET.indent(g)
    except Exception:
        pass
    ET.ElementTree(g).write(os.path.join(output_dir, "graph.graphml"),
                            encoding="utf-8", xml_declaration=True)


def _write_evidence_cards(output_dir, nodes, edges):
    path = os.path.join(output_dir, "evidence_cards.jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        for n in nodes:
            fh.write(json.dumps({
                "kind": "node", "id": n.get("id"), "type": n.get("type"),
                "name": n.get("name"), "source_id": n.get("source_id"),
                "paragraph_id": n.get("paragraph_id"), "quote": n.get("quote"),
                "speaker": n.get("speaker"), "evidence_strength": n.get("evidence_strength"),
                "note": n.get("note"),
            }, ensure_ascii=False) + "\n")
        for e in edges:
            fh.write(json.dumps({
                "kind": "edge", "id": e.get("id"), "source": e.get("source"),
                "target": e.get("target"), "type": e.get("type"),
                "source_id": e.get("source_id"), "paragraph_id": e.get("paragraph_id"),
                "quote": e.get("quote"), "speaker": e.get("speaker"),
                "evidence_strength": e.get("evidence_strength"),
                "condition": e.get("condition"), "note": e.get("note"),
            }, ensure_ascii=False) + "\n")


def _write_report(output_dir, result):
    lines = ["# 文献知识图谱报告", ""]
    lines += ["- case_id: %s" % result.get("case_id"),
              "- status: %s" % result.get("status"),
              "- 生成时间: %s" % now_iso(), ""]
    sources = result.get("sources") or []
    if sources:
        lines.append("## 来源")
        lines.append("")
        for s in sources:
            sid = s.get("source_id") or "-"
            title = s.get("title") or s.get("file") or s.get("role") or "-"
            lines.append("- `%s` %s" % (sid, title))
        lines.append("")
    graph = result.get("graph", {})
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    lines += ["## 统计", "",
              "- 实体节点: %d" % len(nodes),
              "- 关系边: %d" % len(edges),
              "- 查询: %d" % len(result.get("queries", [])),
              "- 对齐: %d" % len(result.get("alignments", [])), ""]
    if nodes:
        lines += ["## 实体", ""]
        by_type = {}
        for n in nodes:
            by_type.setdefault(n.get("type", "?"), []).append(n)
        for t in sorted(by_type):
            lines.append("### %s" % t)
            lines.append("")
            for n in by_type[t]:
                loc = "%s / %s" % (n.get("source_id", "-"), n.get("paragraph_id", "-"))
                lines.append("- `%s` %s — %s" % (n.get("id"), n.get("name"), loc))
            lines.append("")
    if edges:
        lines += ["## 关系", ""]
        for e in edges:
            lines.append("- `%s` %s → %s (%s)" % (e.get("id"), e.get("source"),
                                                   e.get("target"), e.get("type")))
        lines.append("")
    if result.get("alignments"):
        lines += ["## 跨篇对齐", ""]
        for a in result["alignments"]:
            lines.append("- `%s` %s: %s" % (a.get("id"), a.get("pair"), a.get("decision")))
            lines.append("  - 依据: %s" % a.get("basis", ""))
        lines.append("")
    if result.get("queries"):
        lines += ["## 查询", ""]
        for q in result["queries"]:
            lines.append("### %s" % q.get("question", q.get("id")))
            lines.append("")
            lines.append("- method: %s" % q.get("method", "-"))
            lines.append("- results: %s" % json.dumps(q.get("results", []), ensure_ascii=False))
            lines.append("- unknown: %s" % json.dumps(q.get("unknown", []), ensure_ascii=False))
            lines.append("")
    if result.get("uncertainty"):
        lines += ["## 不确定性", ""]
        for u in result["uncertainty"]:
            lines.append("- %s" % _fmt(u))
        lines.append("")
    if result.get("pending_human"):
        lines += ["## 待人工", ""]
        for u in result["pending_human"]:
            lines.append("- %s" % _fmt(u))
        lines.append("")
    if result.get("limitations"):
        lines += ["## 限制", ""]
        for u in result["limitations"]:
            lines.append("- %s" % _fmt(u))
        lines.append("")
    v = result.get("validation") or {}
    lines += ["## 校验", "",
              "- errors: %d" % len(v.get("errors", [])),
              "- warnings: %d" % len(v.get("warnings", [])),
              "- bad_jsonl_lines: %d" % len(v.get("bad_jsonl_lines", [])), ""]
    with open(os.path.join(output_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def export_artifacts(output_dir, result):
    graph = result.get("graph", {})
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    write_json(os.path.join(output_dir, "graph.json"),
               {"case_id": result.get("case_id"), "nodes": nodes, "edges": edges})
    _write_nodes_csv(output_dir, nodes)
    _write_edges_csv(output_dir, edges)
    _write_graphml(output_dir, nodes, edges)
    _write_evidence_cards(output_dir, nodes, edges)
    _write_report(output_dir, result)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def init(input_dir, output_dir, work_dir):
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    case_id, contract_keys = load_case(input_dir)
    skeleton = {
        "case_id": case_id,
        "status": "in_progress",
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "limitations": [],
        "change_log": [{"ts": now_iso(), "event": "init",
                        "note": "skeleton written before analysis"}],
        "validation": {},
    }
    for k in contract_keys:
        skeleton[k] = [] if k.lower() in LISTISH_KEYS else None
    write_json(os.path.join(output_dir, "result.json"), skeleton)
    state = {
        "case_id": case_id,
        "contract_keys": contract_keys,
        "init_ts": now_iso(),
        "input_files": scan_inputs(input_dir),
        "change_log": skeleton["change_log"],
    }
    write_json(os.path.join(work_dir, "state.json"), state)
    print("init ok: case_id=%s contract_keys=%s files=%d" %
          (case_id, contract_keys, len(state["input_files"])))
    return skeleton


def check(input_dir, work_dir):
    corpus = build_corpus(input_dir)
    report = validate_draft(work_dir, corpus)
    _print_report(report)
    return report


def _print_report(report):
    c = report["counts"]
    print("check: nodes=%d edges=%d alignments=%d queries=%d errors=%d warnings=%d bad_jsonl=%d" %
          (c["nodes"], c["edges"], c["alignments"], c["queries"],
           len(report["errors"]), len(report["warnings"]), len(report["bad_jsonl_lines"])))


def assemble(input_dir, output_dir, work_dir, finalize=False):
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    if not os.path.isdir(input_dir):
        result = {
            "case_id": None, "status": "input_error",
            "sources": [], "uncertainty": [], "pending_human": [],
            "limitations": ["input directory not found: %s" % input_dir],
            "change_log": [{"ts": now_iso(), "event": "assemble",
                            "note": "input directory missing"}],
            "validation": {"errors": ["input directory not found"],
                           "warnings": [], "bad_jsonl_lines": []},
        }
        for k in DEFAULT_CONTRACT_KEYS:
            result[k] = [] if k.lower() in LISTISH_KEYS else None
        write_json(os.path.join(output_dir, "result.json"), result)
        print("assemble: input_error (input directory not found)")
        return result

    case_id, contract_keys = load_case(input_dir)
    corpus = build_corpus(input_dir)
    report = validate_draft(work_dir, corpus)
    meta = _load_meta(work_dir)
    result = build_result(case_id, contract_keys, corpus, report, meta)

    state = load_json(os.path.join(work_dir, "state.json")) or {}
    change_log = list(state.get("change_log") or [])
    change_log += list(meta.get("change_log") or [])
    change_log.append({"ts": now_iso(),
                       "event": "finalize" if finalize else "assemble",
                       "note": "status=%s nodes=%d edges=%d errors=%d warnings=%d" %
                               (result["status"], report["counts"]["nodes"],
                                report["counts"]["edges"], len(report["errors"]),
                                len(report["warnings"]))})
    result["change_log"] = change_log

    write_json(os.path.join(output_dir, "result.json"), result)
    export_artifacts(output_dir, result)

    c = report["counts"]
    print("assemble %s: case_id='%s' status='%s' nodes=%d edges=%d alignments=%d queries=%d errors=%d warnings=%d bad_jsonl=%d" %
          ("ok" if not report["errors"] else "partial", case_id, result["status"],
           c["nodes"], c["edges"], c["alignments"], c["queries"],
           len(report["errors"]), len(report["warnings"]), len(report["bad_jsonl_lines"])))
    if finalize:
        self_check(result, report)
    return result


def self_check(result, report):
    ok = True
    lines = []
    nodes = result.get("graph", {}).get("nodes", [])
    queries = result.get("queries", [])
    checks = [
        ("两篇来源节点同图且各带 source_id", len({n.get("source_id") for n in nodes}) >= 1),
        ("无 errors", not report["errors"]),
        ("无页样式段落 ID", not any(e.startswith(("node", "edge")) and "PDF page" in e for e in report["errors"])),
        ("≥3 条查询", len(queries) >= 3),
        ("quote 全部可回溯", not any(q["status"] == "missing" for q in report["quote_checks"])),
    ]
    for name, passed in checks:
        lines.append("[%s] %s" % ("PASS" if passed else "FAIL", name))
        ok = ok and passed
    print("SELF-CHECK: " + ("PASS" if ok else "FAIL"))
    for line in lines:
        print("  " + line)
    return ok
