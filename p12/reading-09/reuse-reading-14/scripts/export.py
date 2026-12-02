#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic exporters for the literature knowledge graph.

Standard library only. Functions here turn validated node/edge/alignment/query
lists into editable, machine-checkable artifacts:
  - graph.json     : full graph (nodes + edges) as JSON
  - graph.csv      : edge table (readable in spreadsheets)
  - graph.graphml  : standard GraphML (readable by yEd / Gephi / NetworkX)
  - evidence_cards.jsonl : one evidence card per line
  - report.md      : human-readable summary

No randomness; node/edge order is preserved from the input lists.
"""

import csv
import io
import json
import html


def _esc(s):
    if s is None:
        return ""
    return html.escape(str(s))


def build_graph_payload(nodes, edges):
    return {
        "nodes": nodes,
        "edges": edges,
        "node_count": len(nodes),
        "edge_count": len(edges),
    }


def write_graph_json(path, nodes, edges):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(build_graph_payload(nodes, edges), fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def write_graph_csv(path, nodes, edges):
    node_label = {n.get("id"): n.get("name") for n in nodes if n.get("id")}
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["edge_id", "relation_type", "source_node", "source_label",
                    "target_node", "target_label", "source_id", "paragraph_id",
                    "evidence_strength", "condition", "quote"])
        for e in edges:
            w.writerow([
                e.get("id"), e.get("type"),
                e.get("source"), node_label.get(e.get("source"), ""),
                e.get("target"), node_label.get(e.get("target"), ""),
                e.get("source_id"), e.get("paragraph_id"),
                e.get("evidence_strength"), e.get("condition", ""), e.get("quote"),
            ])


def write_graph_graphml(path, nodes, edges):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns"',
        '         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
        '         xsi:schemaLocation="http://graphml.graphdrawing.org/xmlns '
        'http://graphml.graphdrawing.org/xmlns/1.0/graphml.xsd">',
        '  <key id="d0" for="node" attr.name="label" attr.type="string"/>',
        '  <key id="d1" for="node" attr.name="type" attr.type="string"/>',
        '  <key id="d2" for="node" attr.name="source_id" attr.type="string"/>',
        '  <key id="d3" for="node" attr.name="paragraph_id" attr.type="string"/>',
        '  <key id="d4" for="edge" attr.name="relation_type" attr.type="string"/>',
        '  <key id="d5" for="edge" attr.name="source_id" attr.type="string"/>',
        '  <key id="d6" for="edge" attr.name="paragraph_id" attr.type="string"/>',
        '  <key id="d7" for="edge" attr.name="condition" attr.type="string"/>',
        '  <graph id="G" edgedefault="directed">',
    ]
    for n in nodes:
        nid = _esc(n.get("id"))
        lines.append(
            '    <node id="%s">' % nid)
        lines.append('      <data key="d0">%s</data>' % _esc(n.get("name")))
        lines.append('      <data key="d1">%s</data>' % _esc(n.get("type")))
        lines.append('      <data key="d2">%s</data>' % _esc(n.get("source_id")))
        lines.append('      <data key="d3">%s</data>' % _esc(n.get("paragraph_id")))
        lines.append('    </node>')
    for e in edges:
        lines.append('    <edge id="%s" source="%s" target="%s">'
                     % (_esc(e.get("id")), _esc(e.get("source")), _esc(e.get("target"))))
        lines.append('      <data key="d4">%s</data>' % _esc(e.get("type")))
        lines.append('      <data key="d5">%s</data>' % _esc(e.get("source_id")))
        lines.append('      <data key="d6">%s</data>' % _esc(e.get("paragraph_id")))
        lines.append('      <data key="d7">%s</data>' % _esc(e.get("condition", "")))
        lines.append('    </edge>')
    lines += ['  </graph>', '</graphml>', '']
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def write_evidence_cards(path, nodes, edges, alignments):
    with open(path, "w", encoding="utf-8") as fh:
        for kind, items in (("node", nodes), ("edge", edges), ("alignment", alignments)):
            for item in items:
                card = {
                    "kind": kind,
                    "id": item.get("id"),
                    "source_id": item.get("source_id"),
                    "paragraph_id": item.get("paragraph_id"),
                    "quote": item.get("quote"),
                    "evidence_strength": item.get("evidence_strength"),
                    "speaker": item.get("speaker"),
                    "decision": item.get("decision"),
                    "basis": item.get("basis"),
                    "note": item.get("note"),
                }
                fh.write(json.dumps(card, ensure_ascii=False) + "\n")


def write_report(path, meta, nodes, edges, alignments, queries, issues):
    buf = io.StringIO()
    buf.write("# 文献知识图谱构建报告\n\n")
    buf.write("- case_id: `%s`\n" % (meta.get("case_id") or ""))
    buf.write("- status: `%s`\n" % (meta.get("status") or ""))
    buf.write("- 节点数: %d；关系数: %d；对齐判定: %d；查询: %d\n\n"
              % (len(nodes), len(edges), len(alignments), len(queries)))

    buf.write("## 摘要\n\n%s\n\n" % (meta.get("summary") or "（未填写）"))

    buf.write("## 图谱概览\n\n")
    if nodes:
        buf.write("### 节点\n\n")
        for n in nodes:
            buf.write("- `%s` [%s] `%s` — %s/%s，引文: %r\n"
                      % (n.get("id"), n.get("type"), n.get("name"),
                         n.get("source_id"), n.get("paragraph_id"), n.get("quote")))
    if edges:
        buf.write("\n### 关系\n\n")
        for e in edges:
            buf.write("- `%s` %s: `%s` -> `%s` — %s/%s，引文: %r\n"
                      % (e.get("id"), e.get("type"), e.get("source"), e.get("target"),
                         e.get("source_id"), e.get("paragraph_id"), e.get("quote")))
    if alignments:
        buf.write("\n### 对齐判定\n\n")
        for a in alignments:
            buf.write("- `%s` `%s` =? `%s` → %s（依据 %s，跨篇 %s）\n"
                      % (a.get("id"), a.get("a"), a.get("b"),
                         a.get("decision"), a.get("basis"), a.get("cross_paper")))
    if queries:
        buf.write("\n### 查询\n\n")
        for q in queries:
            buf.write("- Q%s：%s（方法：%s）\n" % (q.get("id"), q.get("question"), q.get("method")))

    buf.write("\n## 验证问题\n\n")
    if issues:
        for i in issues:
            buf.write("- [%s] %s: %s\n" % (i.get("level"), i.get("where"), i.get("message")))
    else:
        buf.write("- 无\n")

    if meta.get("uncertainty"):
        buf.write("\n## 不确定性与边界\n\n")
        for u in meta.get("uncertainty"):
            buf.write("- %s\n" % u)
    if meta.get("limitations"):
        buf.write("\n## 限制\n\n")
        for u in meta.get("limitations"):
            buf.write("- %s\n" % u)

    with open(path, "w", encoding="utf-8") as fh:
        fh.write(buf.getvalue())
