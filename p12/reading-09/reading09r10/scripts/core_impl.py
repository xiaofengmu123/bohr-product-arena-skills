#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core implementation for the provenance-ledger literature graph Skill.

Architecture (different from a plain "main + export" package):
  1. Append-only ledger  ->  /app/work/ledger.jsonl
     The Agent appends one JSON line per fact (entity / relation / alignment /
     query / meta).  A later record with the same (op, id) supersedes the
     earlier one, so the ledger is both an audit trail and an incremental-update
     log.  Nothing is ever rewritten in place.
  2. Deterministic assembly  ->  reads the ledger, applies supersession, runs a
     three-pass validator, then DERIVES the graph, alignments and queries.
  3. Provenance check  ->  every substantive node/edge quote is traced verbatim
     against the indexed source text (paragraph first, then whole source).
  4. Contract-first skeleton  ->  init writes a valid partial result.json before
     any analysis, reading output_contract from /input/case.json.

Standard library only.  Paths are relative to the current working directory
(Skill root); defaults are /input, /app/output, /app/work.
"""

import json
import os
import re
import sys
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

ENTITY_TYPES = ("researcher", "material", "method", "task", "metric", "conclusion")
RELATION_TYPES = ("uses", "compares", "outperforms", "supports", "contradicts", "other")
EVIDENCE_STRENGTHS = ("direct", "cited", "inferred")
SPEAKERS = ("author_self", "cited_other")
ALIGNMENT_DECISIONS = ("merge", "keep_separate", "unresolved")
OPS = ("entity", "relation", "alignment", "query", "meta")

CONTRACT_LISTISH = {
    "graph", "queries", "alignments", "sources", "uncertainty", "limitations",
    "change_log", "errors", "evidence", "degradations", "pending_human",
    "nodes", "edges", "results", "entities", "relations", "annotations",
}

MAX_QUOTE_CHARS = 400
MAX_FILE_BYTES = 8 * 1024 * 1024

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUS_IN_PROGRESS = "in_progress"


def now_iso():
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Basic IO
# ---------------------------------------------------------------------------

def read_text(path, max_bytes=MAX_FILE_BYTES):
    """Read a UTF-8 file, tolerating BOM and common encodings. Never raises."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    if size > max_bytes:
        return ""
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


def load_json(path, max_bytes=MAX_FILE_BYTES):
    try:
        text = read_text(path, max_bytes)
        if not text:
            return None
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    ensure_dir(os.path.dirname(path))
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
    """Return (case_id, contract_keys, contract_obj). Never raises."""
    case_path = os.path.join(input_dir, "case.json")
    case = load_json(case_path)
    case_id = None
    contract_keys = []
    contract_obj = None
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id")
                   or case.get("caseId") or case.get("challenge_id"))
        contract_obj = case.get("output_contract") or case.get("outputContract")
        if isinstance(contract_obj, dict):
            contract_keys = [k for k in contract_obj.keys()]
        elif isinstance(contract_obj, list):
            contract_keys = [k for k in contract_obj if isinstance(k, str)]
    return case_id, contract_keys, contract_obj


# ---------------------------------------------------------------------------
# Source index (paragraph text keyed by source_id + paragraph_id)
# ---------------------------------------------------------------------------

_ID_KEYS = ("paragraph_id", "id", "pid", "uid", "_id")
_TEXT_KEYS = ("text", "body", "content", "value", "para", "paragraph", "section_text")
_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


def _looks_paragraph_id(key):
    if not isinstance(key, str) or not key:
        return False
    if not _ID_RE.match(key):
        return False
    low = key.lower()
    if low in ("id", "title", "doi", "license", "authors", "author", "source",
               "source_id", "type", "name", "value", "text", "body", "content"):
        return False
    return True


def extract_paragraphs(node, out):
    """Recursively collect {paragraph_id: text} from flexible JSON shapes."""
    if isinstance(node, dict):
        idv = next((node[k] for k in _ID_KEYS if isinstance(node.get(k), str)), None)
        textv = next((node[k] for k in _TEXT_KEYS if isinstance(node.get(k), str)), None)
        if idv and textv and _ID_RE.match(idv):
            out[idv] = textv
            for v in node.values():
                if isinstance(v, (list, dict)):
                    extract_paragraphs(v, out)
            return
        for k, v in node.items():
            if isinstance(v, str) and v.strip() and _looks_paragraph_id(k):
                out[k] = v
            elif isinstance(v, (list, dict)):
                extract_paragraphs(v, out)
    elif isinstance(node, list):
        for item in node:
            extract_paragraphs(item, out)


def _first_text(entry, keys):
    for k in keys:
        v = entry.get(k)
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, list) and v and isinstance(v[0], str):
            return "; ".join(v)
    return None


def read_manifest(input_dir):
    """Return a list of manifest entries (doi, label, authors, license, file)."""
    path = os.path.join(input_dir, "corpus-manifest.json")
    obj = load_json(path)
    entries = []
    if isinstance(obj, list):
        raw = obj
    elif isinstance(obj, dict):
        raw = obj.get("entries") or obj.get("papers") or obj.get("documents") or obj.get("sources") or []
        if isinstance(raw, dict):
            raw = list(raw.values())
    else:
        raw = []
    for i, e in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(e, dict):
            continue
        doi = _first_text(e, ("doi", "DOI", "source_id", "id"))
        entries.append({
            "doi": doi,
            "label": _first_text(e, ("title", "label", "name")) or ("source-%d" % (i + 1)),
            "authors": _first_text(e, ("authors", "author")),
            "license": _first_text(e, ("license", "licence")),
            "file": _first_text(e, ("file", "filename", "path")),
        })
    return entries


def normalize(text):
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


class SourceIndex(object):
    def __init__(self):
        self.sources = {}   # source_id -> {"label", "file", "paragraphs": {pid: text}}
        self.aliases = {}   # alias -> source_id

    def add(self, source_id, paragraphs, label=None, file=None, aliases=()):
        if not source_id:
            return
        sid = str(source_id)
        src = self.sources.setdefault(sid, {"label": label or sid, "file": file,
                                            "paragraphs": {}})
        if label:
            src["label"] = label
        if file:
            src["file"] = file
        for pid, text in (paragraphs or {}).items():
            if isinstance(pid, str) and isinstance(text, str) and text.strip():
                src["paragraphs"][pid] = text
        self.aliases[sid] = sid
        for a in aliases:
            if a:
                self.aliases[str(a)] = sid

    def source_by_id(self, sid):
        if sid is None:
            return None
        key = str(sid)
        if key in self.sources:
            return self.sources[key]
        if key in self.aliases:
            return self.sources.get(self.aliases[key])
        return None

    def paragraph_text(self, sid, pid):
        src = self.source_by_id(sid)
        if src is None:
            return None
        return src["paragraphs"].get(str(pid))

    def full_text(self, sid):
        src = self.source_by_id(sid)
        if src is None:
            return ""
        return " ".join(src["paragraphs"].values())


def build_source_index(input_dir, manifest):
    index = SourceIndex()
    # Primary / secondary material files -> first / second manifest entries.
    primary = manifest[0] if manifest else {"doi": "primary"}
    secondary = manifest[1] if len(manifest) > 1 else {"doi": "secondary"}

    def load_material(fn, entry, fallback_id):
        path = os.path.join(input_dir, fn)
        obj = load_json(path)
        if obj is None:
            return
        paras = {}
        extract_paragraphs(obj, paras)
        # If the file itself declares a source_id / doi, prefer it.
        declared = None
        if isinstance(obj, dict):
            declared = _first_text(obj, ("source_id", "doi", "DOI", "id"))
        sid = declared or entry.get("doi") or fallback_id
        aliases = [fn, os.path.splitext(fn)[0]]
        if declared:
            aliases.append(declared)
        if entry.get("doi"):
            aliases.append(entry["doi"])
        index.add(sid, paras, label=entry.get("label") or fn,
                  file=fn, aliases=aliases)

    load_material("primary-material.json", primary, "primary")
    load_material("secondary-material.json", secondary, "secondary")

    # material.json may itself carry per-source paragraph text; merge it.
    mat = load_json(os.path.join(input_dir, "material.json"))
    if isinstance(mat, (dict, list)):
        paras = {}
        extract_paragraphs(mat, paras)
        if paras:
            # Best effort: attach to primary unless it declares its own ids.
            declared = _first_text(mat, ("source_id", "doi", "DOI", "id")) if isinstance(mat, dict) else None
            sid = declared or primary.get("doi") or "primary"
            index.add(sid, paras, label="material.json", file="material.json",
                      aliases=["material.json", "material"])

    return index


# ---------------------------------------------------------------------------
# Quote tracing
# ---------------------------------------------------------------------------

def trace_quote(index, source_id, paragraph_id, quote):
    q = normalize(quote)
    if not q:
        return ("error", "empty quote")
    src = index.source_by_id(source_id)
    if src is None:
        return ("warning", "source text unavailable for source_id=%s" % source_id)
    if not src["paragraphs"]:
        return ("warning", "no paragraph text indexed for source_id=%s" % source_id)
    para = index.paragraph_text(source_id, paragraph_id)
    if para is not None and q in normalize(para):
        return ("ok", "")
    full = normalize(index.full_text(source_id))
    if q in full:
        return ("warning", "quote found in source but not in claimed paragraph_id=%s" % paragraph_id)
    qc = q.replace(" ", "")
    if qc and qc in full.replace(" ", ""):
        return ("warning", "quote matches only after removing spaces (linearized formula/subscript)")
    return ("error", "quote does not occur verbatim in source_id=%s" % source_id)


def _is_page_like(pid):
    if not isinstance(pid, str) or not pid.strip():
        return True
    low = pid.lower().strip()
    if "page" in low or "pdf" in low:
        return True
    if re.match(r"^\d+$", low):
        return True
    # "p. 1", "p.1", "p 1" are page references; bare "p1" is a valid JATS id.
    if re.match(r"^p[.\s]+\d+$", low):
        return True
    return False


# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------

def read_ledger(work_dir):
    path = os.path.join(work_dir, "ledger.jsonl")
    records, bad = [], []
    if not os.path.isfile(path):
        return records, bad
    text = read_text(path)
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError as exc:
            bad.append({"line": i, "error": str(exc)})
            continue
        if not isinstance(obj, dict) or "op" not in obj:
            bad.append({"line": i, "error": "record missing 'op'"})
            continue
        records.append((i, obj))
    return records, bad


def _required(rec, fields, errors):
    for f in fields:
        v = rec.get(f)
        if v is None or (isinstance(v, str) and not v.strip()):
            errors.append("missing required field '%s'" % f)


def _choice(rec, field, allowed, errors):
    v = rec.get(field)
    if v is not None and v not in allowed:
        errors.append("field '%s'=%r not in %s" % (field, v, list(allowed)))


def validate_record(rec, index, stats=None):
    """Return (errors, warnings) for a single ledger record."""
    errors, warnings = [], []
    op = rec.get("op")
    if op not in OPS:
        errors.append("unknown op=%r" % op)
        return errors, warnings
    _required(rec, ["id"], errors)
    if op == "entity":
        _required(rec, ["type", "name", "source_id", "paragraph_id", "quote"], errors)
        _choice(rec, "type", ENTITY_TYPES, errors)
        _choice(rec, "evidence_strength", EVIDENCE_STRENGTHS, warnings)
        _choice(rec, "speaker", SPEAKERS, warnings)
        if isinstance(rec.get("quote"), str) and len(rec["quote"]) > MAX_QUOTE_CHARS:
            errors.append("quote longer than %d characters" % MAX_QUOTE_CHARS)
    elif op == "relation":
        _required(rec, ["type", "source", "target", "source_id",
                        "paragraph_id", "quote"], errors)
        _choice(rec, "type", RELATION_TYPES, errors)
        _choice(rec, "evidence_strength", EVIDENCE_STRENGTHS, warnings)
        _choice(rec, "speaker", SPEAKERS, warnings)
        if rec.get("type") == "other" and not rec.get("note"):
            warnings.append("relation type 'other' should carry a note")
    elif op == "alignment":
        _required(rec, ["node_a", "node_b", "decision", "basis"], errors)
        _choice(rec, "decision", ALIGNMENT_DECISIONS, errors)
        if rec.get("decision") == "merge" and \
                normalize(rec.get("basis", "")).startswith("generic_term_only"):
            errors.append("merge must not be based on generic_term_only")
    elif op == "query":
        _required(rec, ["question", "method"], errors)
        for key in ("result_node_ids", "result_edge_ids"):
            if rec.get(key) is not None and not isinstance(rec.get(key), list):
                errors.append("field '%s' must be a list" % key)
    elif op == "meta":
        pass  # free-form
    # Common provenance checks for substantive records.
    if op in ("entity", "relation"):
        pid = rec.get("paragraph_id")
        if _is_page_like(pid):
            errors.append("paragraph_id=%r looks like a PDF page, use a JATS paragraph id" % pid)
        if isinstance(rec.get("quote"), str) and rec.get("quote").strip():
            status, detail = trace_quote(index, rec.get("source_id"), pid, rec["quote"])
            if stats is not None:
                stats["traced_" + status] = stats.get("traced_" + status, 0) + 1
            if status == "error":
                errors.append(detail)
            elif status == "warning":
                warnings.append(detail)
    return errors, warnings


def supersede(records):
    """Keep the last record for each (op, id); return (kept, superseded)."""
    latest = {}
    for line_no, rec in records:
        key = (rec.get("op"), rec.get("id"))
        if key in latest:
            prev_line, _ = latest[key]
            yield ("superseded", prev_line, key)
        latest[key] = (line_no, rec)
    for line_no, rec in sorted(latest.values(), key=lambda t: t[0]):
        yield ("kept", line_no, (line_no, rec))


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def _collect(records):
    entities, relations, alignments, queries, metas = {}, {}, {}, {}, None
    for rec in records:
        op = rec.get("op")
        rid = rec.get("id")
        if op == "entity":
            entities[rid] = rec
        elif op == "relation":
            relations[rid] = rec
        elif op == "alignment":
            alignments[rid] = rec
        elif op == "query":
            queries[rid] = rec
        elif op == "meta":
            metas = rec
    return entities, relations, alignments, queries, metas


def assemble(work_dir, input_dir, output_dir, case_id, contract_keys):
    """Derive final result and artifacts from the ledger. Never raises."""
    index = build_source_index(input_dir, read_manifest(input_dir))
    records_raw, bad_lines = read_ledger(work_dir)

    change_log = [{"ts": now_iso(), "event": "assemble",
                   "note": "ledger assembled; %d raw lines" % len(records_raw)}]

    kept_records = []
    for kind, line_no, payload in supersede(records_raw):
        if kind == "superseded":
            _, key = payload
            change_log.append({"ts": now_iso(), "event": "supersede",
                               "note": "op=%s id=%s superseded" % key})
        else:
            kept_records.append(payload[1])

    errors, warnings = [], []
    stats = {"traced_ok": 0, "traced_warning": 0, "traced_error": 0}
    valid_records = []
    for rec in kept_records:
        rerrs, rwarns = validate_record(rec, index, stats)
        if rerrs:
            errors.append({"op": rec.get("op"), "id": rec.get("id"),
                          "errors": rerrs})
        else:
            valid_records.append(rec)
        warnings.extend({"op": rec.get("op"), "id": rec.get("id"),
                         "warning": w} for w in rwarns)

    entities, relations, alignments, queries, metas = _collect(valid_records)

    # Cross-check relation endpoints.
    for rel in relations.values():
        for end in ("source", "target"):
            if rel.get(end) and rel.get(end) not in entities:
                warnings.append({"op": "relation", "id": rel.get("id"),
                                 "warning": "endpoint %r not among entity ids" % rel.get(end)})

    def sorted_by_id(mapping):
        return [mapping[k] for k in sorted(mapping.keys())]

    nodes = []
    for rec in sorted_by_id(entities):
        nodes.append({
            "id": rec.get("id"),
            "type": rec.get("type"),
            "name": rec.get("name"),
            "aliases": rec.get("aliases") if isinstance(rec.get("aliases"), list) else [],
            "source_id": rec.get("source_id"),
            "paragraph_id": rec.get("paragraph_id"),
            "quote": rec.get("quote"),
            "evidence_strength": rec.get("evidence_strength") or "direct",
            "speaker": rec.get("speaker") or "author_self",
            "note": rec.get("note") or "",
        })
    edges = []
    for rec in sorted_by_id(relations):
        edges.append({
            "id": rec.get("id"),
            "type": rec.get("type"),
            "source": rec.get("source"),
            "target": rec.get("target"),
            "condition": rec.get("condition") or "",
            "source_id": rec.get("source_id"),
            "paragraph_id": rec.get("paragraph_id"),
            "quote": rec.get("quote"),
            "evidence_strength": rec.get("evidence_strength") or "direct",
            "speaker": rec.get("speaker") or "author_self",
            "note": rec.get("note") or "",
        })
    align_list = []
    for rec in sorted_by_id(alignments):
        align_list.append({
            "id": rec.get("id"),
            "node_a": rec.get("node_a"),
            "node_b": rec.get("node_b"),
            "decision": rec.get("decision"),
            "basis": rec.get("basis"),
            "evidence": rec.get("evidence"),
            "note": rec.get("note") or "",
        })
    query_list = []
    for rec in sorted_by_id(queries):
        query_list.append({
            "id": rec.get("id"),
            "question": rec.get("question"),
            "method": rec.get("method"),
            "result_node_ids": rec.get("result_node_ids") or [],
            "result_edge_ids": rec.get("result_edge_ids") or [],
            "evidence": rec.get("evidence") if isinstance(rec.get("evidence"), list) else [],
            "unknown": rec.get("unknown") or "",
            "note": rec.get("note") or "",
        })

    meta_data = metas.get("data", {}) if isinstance(metas, dict) and isinstance(metas.get("data"), dict) else {}
    contract_values = meta_data.get("contract_values") if isinstance(meta_data.get("contract_values"), dict) else {}

    manifest = read_manifest(input_dir)
    sources = []
    for i, entry in enumerate(manifest):
        sources.append({
            "source_id": entry.get("doi") or ("source-%d" % (i + 1)),
            "label": entry.get("label"),
            "authors": entry.get("authors"),
            "license": entry.get("license"),
            "file": entry.get("file"),
        })
    if not sources and index.sources:
        for sid, src in index.sources.items():
            sources.append({"source_id": sid, "label": src.get("label"),
                            "file": src.get("file")})

    graph = {"nodes": nodes, "edges": edges}

    # Determine status.
    has_case = os.path.isfile(os.path.join(input_dir, "case.json"))
    if not has_case:
        status = STATUS_INPUT_ERROR
    elif nodes:
        status = STATUS_PARTIAL if errors else STATUS_OK
    elif records_raw:
        # The Agent produced ledger records but none survived validation.
        status = STATUS_PARTIAL
    else:
        status = STATUS_INSUFFICIENT

    uncertainty = []
    for item in meta_data.get("uncertainty") if isinstance(meta_data.get("uncertainty"), list) else []:
        uncertainty.append(item)
    limitations = []
    for item in meta_data.get("limitations") if isinstance(meta_data.get("limitations"), list) else []:
        limitations.append(item)
    pending_human = []
    for item in meta_data.get("pending_human") if isinstance(meta_data.get("pending_human"), list) else []:
        pending_human.append(item)

    validation = {
        "errors": errors,
        "warnings": warnings,
        "bad_jsonl_lines": bad_lines,
        "records_raw": len(records_raw),
        "records_used": len(valid_records),
        "quote_traces": stats,
    }

    # Assemble result.json: contract keys first, then fixed keys.
    result = {"case_id": case_id}
    derived = {"graph": graph, "queries": query_list, "alignments": align_list}
    for key in contract_keys:
        if key in derived:
            result[key] = derived[key]
        elif key in contract_values:
            result[key] = contract_values[key]
        else:
            result[key] = [] if key.lower() in CONTRACT_LISTISH else None
    if "summary" not in result:
        result["summary"] = contract_values.get("summary", meta_data.get("summary"))
    if "status" in result or "status" in contract_values:
        result["status"] = status
    result["status"] = status
    result["sources"] = sources
    result["uncertainty"] = uncertainty
    result["limitations"] = limitations
    result["pending_human"] = pending_human
    result["change_log"] = change_log
    result["validation"] = validation

    return {
        "result": result,
        "graph": graph,
        "alignments": align_list,
        "queries": query_list,
        "sources": sources,
        "errors": errors,
        "warnings": warnings,
        "status": status,
        "index": index,
        "validation": validation,
    }


# ---------------------------------------------------------------------------
# Artifact export
# ---------------------------------------------------------------------------

def _graphml(graph, out_path):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
        '  <key id="k0" for="node" attr.name="type" attr.type="string"/>',
        '  <key id="k1" for="node" attr.name="name" attr.type="string"/>',
        '  <key id="k2" for="node" attr.name="source_id" attr.type="string"/>',
        '  <key id="k3" for="node" attr.name="paragraph_id" attr.type="string"/>',
        '  <key id="k4" for="edge" attr.name="type" attr.type="string"/>',
        '  <key id="k5" for="edge" attr.name="evidence_strength" attr.type="string"/>',
        '  <graph id="G" edgedefault="directed">',
    ]
    for n in graph["nodes"]:
        lines.append('    <node id="%s">' % _xml_escape(n["id"]))
        for kid, val in (("k0", n.get("type")), ("k1", n.get("name")),
                         ("k2", n.get("source_id")), ("k3", n.get("paragraph_id"))):
            lines.append('      <data key="%s">%s</data>' % (kid, _xml_escape(val or "")))
        lines.append('    </node>')
    for e in graph["edges"]:
        lines.append('    <edge source="%s" target="%s">' % (_xml_escape(e["source"]),
                                                              _xml_escape(e["target"])))
        for kid, val in (("k4", e.get("type")), ("k5", e.get("evidence_strength"))):
            lines.append('      <data key="%s">%s</data>' % (kid, _xml_escape(val or "")))
        lines.append('    </edge>')
    lines.append('  </graph>')
    lines.append('</graphml>')
    ensure_dir(os.path.dirname(out_path))
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _csv(path, header, rows):
    import csv
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])


def _evidence_cards(graph, alignments, queries, out_path):
    ensure_dir(os.path.dirname(out_path))
    with open(out_path, "w", encoding="utf-8") as fh:
        for n in graph["nodes"]:
            fh.write(json.dumps({"kind": "entity", **n}, ensure_ascii=False) + "\n")
        for e in graph["edges"]:
            fh.write(json.dumps({"kind": "relation", **e}, ensure_ascii=False) + "\n")
        for a in alignments:
            fh.write(json.dumps({"kind": "alignment", **a}, ensure_ascii=False) + "\n")
        for q in queries:
            fh.write(json.dumps({"kind": "query", **q}, ensure_ascii=False) + "\n")


def _report(payload, out_path):
    g = payload["graph"]
    lines = [
        "# Literature knowledge graph report",
        "",
        "- status: %s" % payload["status"],
        "- nodes: %d" % len(g["nodes"]),
        "- edges: %d" % len(g["edges"]),
        "- alignments: %d" % len(payload["alignments"]),
        "- queries: %d" % len(payload["queries"]),
        "",
        "## Sources",
        "",
    ]
    for s in payload["sources"]:
        lines.append("- %s — %s (authors: %s, license: %s)" % (
            s.get("source_id"), s.get("label") or s.get("file"),
            s.get("authors") or "?", s.get("license") or "?"))
    lines += ["", "## Nodes", ""]
    for n in g["nodes"]:
        lines.append("- `%s` [%s] %s — %s:%s" % (
            n["id"], n["type"], n["name"], n.get("source_id"), n.get("paragraph_id")))
    lines += ["", "## Edges", ""]
    for e in g["edges"]:
        lines.append("- `%s` %s: %s -> %s — %s:%s" % (
            e["id"], e["type"], e["source"], e["target"],
            e.get("source_id"), e.get("paragraph_id")))
    lines += ["", "## Alignments", ""]
    for a in payload["alignments"]:
        lines.append("- `%s` %s: %s <-> %s (%s)" % (
            a["id"], a["decision"], a["node_a"], a["node_b"], a.get("basis")))
    lines += ["", "## Queries", ""]
    for q in payload["queries"]:
        lines.append("- `%s` %s" % (q["id"], q["question"]))
        lines.append("  - result nodes: %s; result edges: %s; unknown: %s" % (
            ", ".join(q.get("result_node_ids") or []) or "-",
            ", ".join(q.get("result_edge_ids") or []) or "-",
            q.get("unknown") or "-"))
    lines.append("")
    ensure_dir(os.path.dirname(out_path))
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def export_artifacts(payload, output_dir):
    graph = payload["graph"]
    write_json(os.path.join(output_dir, "result.json"), payload["result"])
    write_json(os.path.join(output_dir, "graph.json"), graph)
    _graphml(graph, os.path.join(output_dir, "graph.graphml"))
    _csv(os.path.join(output_dir, "graph_nodes.csv"),
         ["id", "type", "name", "aliases", "source_id", "paragraph_id",
          "evidence_strength", "speaker"],
         [[n.get("id"), n.get("type"), n.get("name"),
           ";".join(n.get("aliases") or []), n.get("source_id"),
           n.get("paragraph_id"), n.get("evidence_strength"), n.get("speaker")]
          for n in graph["nodes"]])
    _csv(os.path.join(output_dir, "graph_edges.csv"),
         ["id", "type", "source", "target", "condition", "source_id",
          "paragraph_id", "evidence_strength", "speaker"],
         [[e.get("id"), e.get("type"), e.get("source"), e.get("target"),
           e.get("condition"), e.get("source_id"), e.get("paragraph_id"),
           e.get("evidence_strength"), e.get("speaker")]
          for e in graph["edges"]])
    _evidence_cards(graph, payload["alignments"], payload["queries"],
                    os.path.join(output_dir, "evidence_cards.jsonl"))
    _report(payload, os.path.join(output_dir, "report.md"))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_init(args):
    input_dir, output_dir, work_dir = args.input, args.output, args.work
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    case_id, contract_keys, _ = load_case(input_dir)
    found = discover_inputs(input_dir)

    skeleton = {
        "case_id": case_id,
        "status": STATUS_IN_PROGRESS,
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "event": "init",
                        "note": "partial skeleton written before analysis"}],
    }
    for k in contract_keys:
        skeleton[k] = [] if k.lower() in CONTRACT_LISTISH else None

    write_json(os.path.join(output_dir, "result.json"), skeleton)
    write_json(os.path.join(work_dir, "state.json"), {
        "case_id": case_id,
        "contract_keys": contract_keys,
        "inputs_found": found,
        "init_ts": now_iso(),
    })
    print("init ok: case_id=%r contract_keys=%r inputs=%d"
          % (case_id, contract_keys, len(found)))
    return 0


def cmd_check(args):
    _, contract_keys, _ = load_case(args.input)
    payload = assemble(args.work, args.input, args.output, None, contract_keys)
    print("check: status=%s nodes=%d edges=%d alignments=%d queries=%d errors=%d warnings=%d bad_jsonl=%d"
          % (payload["status"], len(payload["graph"]["nodes"]),
             len(payload["graph"]["edges"]), len(payload["alignments"]),
             len(payload["queries"]), len(payload["errors"]),
             len(payload["warnings"]),
             len(payload["validation"]["bad_jsonl_lines"])))
    return 0


def cmd_assemble(args):
    case_id, contract_keys, _ = load_case(args.input)
    payload = assemble(args.work, args.input, args.output, case_id, contract_keys)
    export_artifacts(payload, args.output)
    print("assemble ok: case_id=%r status=%s nodes=%d edges=%d alignments=%d queries=%d errors=%d warnings=%d bad_jsonl=%d"
          % (case_id, payload["status"], len(payload["graph"]["nodes"]),
             len(payload["graph"]["edges"]), len(payload["alignments"]),
             len(payload["queries"]), len(payload["errors"]),
             len(payload["warnings"]),
             len(payload["validation"]["bad_jsonl_lines"])))
    return 0


def cmd_finalize(args):
    code = cmd_assemble(args)
    # Compact self-check summary.
    result = load_json(os.path.join(args.output, "result.json"))
    checks = {
        "case_id_present": bool(result and result.get("case_id")),
        "graph_nodes": bool(result and isinstance(result.get("graph"), dict)
                             and result["graph"].get("nodes")),
        "queries_3": bool(result and isinstance(result.get("queries"), list)
                          and len(result["queries"]) >= 3),
    }
    print("finalize checks: %s" % json.dumps(checks, ensure_ascii=False))
    return code
