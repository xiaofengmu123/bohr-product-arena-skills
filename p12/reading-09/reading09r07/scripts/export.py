#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Artifact exporters for the literature-knowledge-graph skill.

Standard library only. Every function writes deterministic, human-readable,
machine-reopenable files and returns ``(ok, error)`` so a write failure is
recorded rather than raised. GraphML and CSV are plain text and require no
third-party graph software to inspect.
"""

import csv
import json
import os
from xml.sax.saxutils import escape as _xml_escape

from core import write_json, write_text


def _esc(value):
    return _xml_escape("" if value is None else str(value))


def _sort_key(item):
    return str(item.get("id", ""))


def export_graph_json(graph, path):
    return write_json(path, graph)


def export_graph_csv(nodes, path):
    """One row per node; ``surface`` aliases joined by '|'."""
    header = ["id", "type", "name", "surface", "source_id", "paragraph_id",
              "quote", "evidence_strength", "speaker"]
    rows = [header]
    for n in sorted(nodes, key=_sort_key):
        surface = n.get("surface")
        if isinstance(surface, (list, tuple)):
            surface = "|".join(str(x) for x in surface)
        rows.append([
            n.get("id", ""), n.get("type", ""), n.get("name", ""), surface or "",
            n.get("source_id", ""), n.get("paragraph_id", ""), n.get("quote", ""),
            n.get("evidence_strength", ""), n.get("speaker", ""),
        ])
    return _write_csv(rows, path)


def export_edges_csv(edges, path):
    header = ["id", "type", "source", "target", "source_id", "paragraph_id",
              "quote", "evidence_strength", "speaker", "condition", "note"]
    rows = [header]
    for e in sorted(edges, key=_sort_key):
        rows.append([
            e.get("id", ""), e.get("type", ""), e.get("source", ""), e.get("target", ""),
            e.get("source_id", ""), e.get("paragraph_id", ""), e.get("quote", ""),
            e.get("evidence_strength", ""), e.get("speaker", ""),
            e.get("condition", ""), e.get("note", ""),
        ])
    return _write_csv(rows, path)


def _write_csv(rows, path):
    try:
        from core import ensure_dir
        ensure_dir(os.path.dirname(path) or ".")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerows(rows)
        return True, ""
    except OSError as exc:
        return False, str(exc)


def export_graphml(nodes, edges, path):
    """Deterministic directed GraphML; ids and evidence fields become attributes."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
        '  <key id="d_type" for="node" attr.name="type" attr.type="string"/>',
        '  <key id="d_name" for="node" attr.name="name" attr.type="string"/>',
        '  <key id="d_source" for="node" attr.name="source_id" attr.type="string"/>',
        '  <key id="d_para" for="node" attr.name="paragraph_id" attr.type="string"/>',
        '  <key id="e_type" for="edge" attr.name="type" attr.type="string"/>',
        '  <key id="e_source" for="edge" attr.name="source_id" attr.type="string"/>',
        '  <key id="e_para" for="edge" attr.name="paragraph_id" attr.type="string"/>',
        '  <graph id="G" edgedefault="directed">',
    ]
    for n in sorted(nodes, key=_sort_key):
        lines.append('    <node id="%s">' % _esc(n.get("id")))
        lines.append('      <data key="d_type">%s</data>' % _esc(n.get("type")))
        lines.append('      <data key="d_name">%s</data>' % _esc(n.get("name")))
        lines.append('      <data key="d_source">%s</data>' % _esc(n.get("source_id")))
        lines.append('      <data key="d_para">%s</data>' % _esc(n.get("paragraph_id")))
        lines.append('    </node>')
    for e in sorted(edges, key=_sort_key):
        lines.append('    <edge source="%s" target="%s">' % (_esc(e.get("source")), _esc(e.get("target"))))
        lines.append('      <data key="e_type">%s</data>' % _esc(e.get("type")))
        lines.append('      <data key="e_source">%s</data>' % _esc(e.get("source_id")))
        lines.append('      <data key="e_para">%s</data>' % _esc(e.get("paragraph_id")))
        lines.append('    </edge>')
    lines.append('  </graph>')
    lines.append('</graphml>')
    return write_text(path, "\n".join(lines) + "\n")


def export_evidence_cards(nodes, edges, alignments, path):
    """One JSONL record per node/edge/alignment, carrying locator + verbatim quote."""
    cards = []
    for n in sorted(nodes, key=_sort_key):
        cards.append({
            "card_type": "node",
            "id": n.get("id"),
            "type": n.get("type"),
            "name": n.get("name"),
            "source_id": n.get("source_id"),
            "paragraph_id": n.get("paragraph_id"),
            "quote": n.get("quote"),
            "evidence_strength": n.get("evidence_strength"),
            "speaker": n.get("speaker"),
            "note": n.get("note"),
        })
    for e in sorted(edges, key=_sort_key):
        cards.append({
            "card_type": "edge",
            "id": e.get("id"),
            "type": e.get("type"),
            "source": e.get("source"),
            "target": e.get("target"),
            "source_id": e.get("source_id"),
            "paragraph_id": e.get("paragraph_id"),
            "quote": e.get("quote"),
            "evidence_strength": e.get("evidence_strength"),
            "speaker": e.get("speaker"),
            "condition": e.get("condition"),
            "note": e.get("note"),
        })
    for a in sorted(alignments, key=_sort_key):
        cards.append({
            "card_type": "alignment",
            "id": a.get("id"),
            "node_a": a.get("node_a"),
            "node_b": a.get("node_b"),
            "decision": a.get("decision"),
            "basis": a.get("basis"),
            "note": a.get("note"),
        })
    return write_text(path, "\n".join(json.dumps(c, ensure_ascii=False) for c in cards) + "\n")


def export_report(result, nodes, edges, alignments, queries, path):
    """Human-readable Markdown report with stats, limitations and change log."""
    counts = (result.get("validation") or {}).get("counts", {})
    lines = [
        "# 文献知识图谱构建结果",
        "",
        "- case_id: `%s`" % (result.get("case_id")),
        "- status: `%s`" % (result.get("status")),
        "- nodes: %d, edges: %d, alignments: %d, queries: %d"
        % (counts.get("nodes", 0), counts.get("edges", 0),
           counts.get("alignments", 0), counts.get("queries", 0)),
        "",
        "## 1. 节点",
        "",
    ]
    for n in sorted(nodes, key=_sort_key):
        lines.append("- `%s` [%s] %s — %s::%s" % (
            n.get("id"), n.get("type"), n.get("name"), n.get("source_id"), n.get("paragraph_id")))
        lines.append("  > %s" % (n.get("quote") or ""))
    lines += ["", "## 2. 关系", ""]
    for e in sorted(edges, key=_sort_key):
        lines.append("- `%s` [%s] %s -> %s — %s::%s" % (
            e.get("id"), e.get("type"), e.get("source"), e.get("target"),
            e.get("source_id"), e.get("paragraph_id")))
        lines.append("  > %s" % (e.get("quote") or ""))
    lines += ["", "## 3. 跨篇对齐", ""]
    for a in sorted(alignments, key=_sort_key):
        lines.append("- `%s` %s: %s <-> %s (%s)" % (
            a.get("id"), a.get("decision"), a.get("node_a"), a.get("node_b"), a.get("basis")))
    lines += ["", "## 4. 查询", ""]
    for q in sorted(queries, key=_sort_key):
        lines.append("- **Q**: %s" % (q.get("question") or ""))
        lines.append("  - method: %s" % (q.get("method") or ""))
        lines.append("  - unknown: %s" % (q.get("unknown") or ""))
    lines += ["", "## 5. 局限与不确定性", ""]
    for item in result.get("limitations", []):
        lines.append("- %s" % item)
    for item in result.get("uncertainty", []):
        lines.append("- %s" % item)
    lines += ["", "## 6. 变更记录", ""]
    for item in result.get("change_log", []):
        lines.append("- %s %s: %s" % (item.get("ts", ""), item.get("event", ""), item.get("note", "")))
    return write_text(path, "\n".join(lines) + "\n")
