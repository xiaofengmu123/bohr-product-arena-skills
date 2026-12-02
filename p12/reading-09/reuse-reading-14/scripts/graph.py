#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Data model, validation and evidence checks for the literature knowledge graph.

Standard library only. All functions are deterministic: they take explicit
timestamps as arguments and perform no randomness or network access. This file
is imported by scripts/main.py and scripts/export.py; it is not a CLI.
"""

import re
import unicodedata

# ---------------------------------------------------------------------------
# Controlled vocabularies (the taxonomy the Agent must use)
# ---------------------------------------------------------------------------

ENTITY_TYPES = {
    "researcher",   # 研究者/机构/作者
    "material",     # 材料、化合物、样品、数据集、模型实例
    "method",       # 方法、流程、算法、实验方案
    "task",         # 任务、问题设定
    "metric",       # 指标、数值、评分
    "conclusion",   # 结论/论断
    "other",
}

RELATION_TYPES = {
    "uses",         # A 使用 B（方法/材料/数据）
    "compares",     # A 与 B 比较
    "outperforms",  # A 优于 B
    "supports",     # A 支持/佐证 B（结论）
    "contradicts",  # A 与 B 矛盾
    "other",        # 仅当写明 note 时允许
}

EVIDENCE_STRENGTH = {"direct", "cited", "contextual"}
SPEAKER = {"author_self", "cited_other", "mixed"}

ALIGN_DECISION = {"merge", "keep_separate", "unresolved"}
ALIGN_BASIS = {
    "same_identifier",       # 相同 DOI/CAS/登记号/URL/官方标识
    "explicit_equivalence",  # 原文明确声明等价（全称=缩写等）
    "same_physical_instance",# 同一具体样品/数据集/模型实例，且有证据
    "generic_term_only",     # 仅通用术语同名，不足以判定同一对象
    "distinct_instance",     # 原文表明是不同实例/条件
    "ambiguous",             # 证据不足
}

STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}


# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------

def _norm_text(s):
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    return re.sub(r"\s+", " ", s).strip()


def _norm_key(s):
    return _norm_text(s).lower()


# ---------------------------------------------------------------------------
# Generic tolerant readers
# ---------------------------------------------------------------------------

def read_text(path, max_bytes=8 * 1024 * 1024):
    """Read a text file with BOM/encoding fallback. Returns (text, encoding_used)."""
    with open(path, "rb") as fh:
        raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("file exceeds %d bytes: %s" % (max_bytes, path))
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def load_json(path):
    """Load JSON with encoding fallback. Returns parsed object or raises."""
    text, _ = read_text(path)
    try:
        return json_loads(text)
    except ValueError:
        # some producers strip BOM by hand; try a second pass via bytes
        with open(path, "rb") as fh:
            raw = fh.read()
        for enc in ("utf-8", "latin-1"):
            try:
                return json_loads(raw.decode(enc))
            except (UnicodeDecodeError, ValueError):
                continue
        raise


def json_loads(text):
    import json as _json
    return _json.loads(text)


# ---------------------------------------------------------------------------
# Paragraph index (for verbatim-quote verification)
# ---------------------------------------------------------------------------

_ID_KEYS = ("id", "paragraph_id", "pid", "para_id", "section_id")
_TEXT_KEYS = ("text", "content", "body", "paragraph", "value")


def _iter_dicts(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _iter_dicts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _iter_dicts(v)


def build_paragraph_index(doc):
    """Return {normalised_paragraph_id: text} from a tolerant traversal.

    Handles both {paragraphs:[{id,text}]} and flat [{id,text}] structures and
    ignores non-paragraph dicts (those without both an id-like and text-like key).
    """
    out = {}
    for d in _iter_dicts(doc):
        if not isinstance(d, dict):
            continue
        pid = next((d[k] for k in _ID_KEYS if k in d and isinstance(d[k], str)), None)
        txt = next((d[k] for k in _TEXT_KEYS if k in d and isinstance(d[k], str)), None)
        if pid and txt is not None:
            out[_norm_key(pid)] = txt
    return out


def verify_quote(quote, text):
    """True if the normalised quote occurs verbatim in the normalised text."""
    q = _norm_text(quote)
    if not q:
        return False
    return q in _norm_text(text)


# ---------------------------------------------------------------------------
# Field-level validation
# ---------------------------------------------------------------------------

def is_page_like_locator(value):
    """Detect locators that are bare PDF page numbers rather than JATS IDs.

    JATS paragraph IDs such as 'p1', 'sec2.p3' are legitimate and are NOT
    flagged. Only bare integers, 'p. 3' style and 'page N' style are flagged.
    """
    v = _norm_text(value)
    if not v:
        return False
    if re.fullmatch(r"\d+", v):
        return True
    if re.fullmatch(r"[pP]\.\s*\d+", v):
        return True
    if re.fullmatch(r"page[s]?[\s._:\-]*\d+", v, re.IGNORECASE):
        return True
    return False


def validate_node(n, issues):
    for f in ("id", "type", "name", "source_id", "paragraph_id", "quote"):
        if not n.get(f):
            issues.append({"level": "error", "where": "node", "id": n.get("id"),
                           "message": "missing required field: %s" % f})
    if n.get("type") not in ENTITY_TYPES:
        issues.append({"level": "error", "where": "node", "id": n.get("id"),
                       "message": "unknown entity type: %r" % n.get("type")})
    if n.get("evidence_strength") and n["evidence_strength"] not in EVIDENCE_STRENGTH:
        issues.append({"level": "error", "where": "node", "id": n.get("id"),
                       "message": "unknown evidence_strength: %r" % n["evidence_strength"]})
    if n.get("speaker") and n["speaker"] not in SPEAKER:
        issues.append({"level": "error", "where": "node", "id": n.get("id"),
                       "message": "unknown speaker: %r" % n["speaker"]})
    if n.get("paragraph_id") and is_page_like_locator(n["paragraph_id"]):
        issues.append({"level": "error", "where": "node", "id": n.get("id"),
                       "message": "paragraph_id looks like a PDF page, not a JATS paragraph id: %r"
                                  % n["paragraph_id"]})
    if isinstance(n.get("quote"), str) and len(n["quote"]) > 400:
        issues.append({"level": "warning", "where": "node", "id": n.get("id"),
                       "message": "quote longer than 400 chars; use a short verbatim span"})


def validate_edge(e, node_ids, issues):
    for f in ("id", "type", "source", "target", "source_id", "paragraph_id", "quote"):
        if not e.get(f):
            issues.append({"level": "error", "where": "edge", "id": e.get("id"),
                           "message": "missing required field: %s" % f})
    if e.get("type") not in RELATION_TYPES:
        issues.append({"level": "error", "where": "edge", "id": e.get("id"),
                       "message": "unknown relation type: %r" % e.get("type")})
    if e.get("type") == "other" and not e.get("note"):
        issues.append({"level": "error", "where": "edge", "id": e.get("id"),
                       "message": "relation type 'other' requires a note"})
    if node_ids and (e.get("source") not in node_ids or e.get("target") not in node_ids):
        issues.append({"level": "error", "where": "edge", "id": e.get("id"),
                       "message": "edge endpoint not found in node set"})
    if e.get("source") == e.get("target"):
        issues.append({"level": "warning", "where": "edge", "id": e.get("id"),
                       "message": "self-loop edge"})
    if e.get("evidence_strength") == "contextual":
        issues.append({"level": "warning", "where": "edge", "id": e.get("id"),
                       "message": "contextual evidence is not a direct relation; "
                                  "prefer dropping the edge or re-labelling evidence_strength"})
    if e.get("paragraph_id") and is_page_like_locator(e["paragraph_id"]):
        issues.append({"level": "error", "where": "edge", "id": e.get("id"),
                       "message": "paragraph_id looks like a PDF page, not a JATS paragraph id: %r"
                                  % e["paragraph_id"]})


def validate_alignment(a, issues):
    for f in ("id", "a", "b", "decision"):
        if not a.get(f):
            issues.append({"level": "error", "where": "alignment", "id": a.get("id"),
                           "message": "missing required field: %s" % f})
    if a.get("decision") not in ALIGN_DECISION:
        issues.append({"level": "error", "where": "alignment", "id": a.get("id"),
                       "message": "unknown decision: %r" % a.get("decision")})
    if a.get("basis") not in ALIGN_BASIS:
        issues.append({"level": "error", "where": "alignment", "id": a.get("id"),
                       "message": "unknown basis: %r" % a.get("basis")})
    # Cross-paper merge discipline: a generic shared term is NOT proof of the
    # same physical sample / model instance / dataset / condition.
    if (a.get("decision") == "merge" and a.get("cross_paper")
            and a.get("basis") in ("generic_term_only", "ambiguous")):
        issues.append({"level": "error", "where": "alignment", "id": a.get("id"),
                       "message": "cross-paper merge not justified by %r; "
                                  "use keep_separate or unresolved unless a same "
                                  "identifier / explicit equivalence is quoted" % a.get("basis")})
    if (a.get("decision") == "merge" and a.get("basis") == "same_physical_instance"
            and not a.get("quote")):
        issues.append({"level": "error", "where": "alignment", "id": a.get("id"),
                       "message": "same_physical_instance merge requires a verbatim quote"})


def validate_query(q, issues):
    for f in ("id", "question", "method"):
        if not q.get(f):
            issues.append({"level": "error", "where": "query", "id": q.get("id"),
                           "message": "missing required field: %s" % f})
    result_nodes = q.get("result_node_ids") or []
    result_edges = q.get("result_edge_ids") or []
    if not result_nodes and not result_edges and not (q.get("evidence") or q.get("unknown")):
        issues.append({"level": "warning", "where": "query", "id": q.get("id"),
                       "message": "query has no result, evidence, or unknown list"})
    for ev in (q.get("evidence") or []):
        if not ev.get("quote") or not ev.get("paragraph_id"):
            issues.append({"level": "error", "where": "query", "id": q.get("id"),
                           "message": "query evidence entry needs quote + paragraph_id"})


def validate_graph(nodes, edges, alignments, queries):
    issues = []
    node_ids = set()
    seen = set()
    for n in nodes:
        if n.get("id") in seen:
            issues.append({"level": "error", "where": "node", "id": n.get("id"),
                           "message": "duplicate node id"})
        seen.add(n.get("id"))
        node_ids.add(n.get("id"))
        validate_node(n, issues)
    seen_e = set()
    for e in edges:
        if e.get("id") in seen_e:
            issues.append({"level": "error", "where": "edge", "id": e.get("id"),
                           "message": "duplicate edge id"})
        seen_e.add(e.get("id"))
        validate_edge(e, node_ids, issues)
    for a in alignments:
        validate_alignment(a, issues)
    for q in queries:
        validate_query(q, issues)
    return issues


# ---------------------------------------------------------------------------
# Quote verification against the material texts
# ---------------------------------------------------------------------------

def verify_quotes_against_materials(nodes, edges, alignments, paragraph_index):
    """paragraph_index: {source_id: {norm_paragraph_id: text}}. Returns issue list."""
    issues = []
    for kind, items in (("node", nodes), ("edge", edges)):
        for item in items:
            sid = item.get("source_id")
            pid = item.get("paragraph_id")
            quote = item.get("quote")
            if not (sid and pid and quote):
                continue
            doc_index = paragraph_index.get(sid)
            if not doc_index:
                issues.append({"level": "warning", "where": kind, "id": item.get("id"),
                               "message": "no paragraph index for source_id %r; quote not verified"
                                          % sid})
                continue
            text = doc_index.get(_norm_key(pid))
            if text is None:
                issues.append({"level": "warning", "where": kind, "id": item.get("id"),
                               "message": "paragraph_id %r not found in source %r; "
                                          "quote not verified" % (pid, sid)})
                continue
            if not verify_quote(quote, text):
                issues.append({"level": "error", "where": kind, "id": item.get("id"),
                               "message": "quote does not occur verbatim in %s/%s; "
                                          "fix the quote or the locator" % (sid, pid)})
    return issues


def errors_only(issues):
    return [i for i in issues if i.get("level") == "error"]


def warnings_only(issues):
    return [i for i in issues if i.get("level") == "warning"]
