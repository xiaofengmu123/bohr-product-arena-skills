#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the literature-graph-builder Skill.

Builds temporary mini-corpus fixtures (clearly synthetic, NOT formal case
answers), runs the orchestrator end-to-end, and checks four robustness
scenarios:
  1. good case       -> status ok, nodes/edges/alignments/queries present
  2. empty input     -> insufficient_evidence, legal result.json
  3. corrupt JSONL   -> partial + validation.bad_jsonl_lines recorded
  4. missing papers  -> insufficient_evidence, no fabricated nodes
Standard library only. Exit code 0 on pass, 1 on any failure.
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

CHECKS = []


def run(*args):
    return subprocess.run([sys.executable, "-B", MAIN, *args],
                          capture_output=True, text=True)


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, obj):
    write(path, json.dumps(obj, ensure_ascii=False))


def expect(name, cond, detail=""):
    CHECKS.append((name, bool(cond), detail))
    print("%s %s%s" % ("PASS" if cond else "FAIL", name,
                       ("  [" + detail + "]") if detail else ""))


def make_good_case(root):
    case = {"case_id": "selftest-good", "output_contract": ["graph", "queries", "alignments", "summary"]}
    write_json(os.path.join(root, "case.json"), case)
    write(os.path.join(root, "task.md"), "# selftest synthetic case\n")

    manifest = [
        {"source_id": "10.1000/primary.001", "role": "primary", "file": "primary-material.json",
         "title": "Synthetic primary paper", "authors": "A. Author", "license": "CC-BY"},
        {"source_id": "10.1000/secondary.001", "role": "secondary", "file": "secondary-material.json",
         "title": "Synthetic secondary paper", "authors": "B. Author", "license": "CC-BY"},
    ]
    write_json(os.path.join(root, "corpus-manifest.json"), manifest)

    primary = {
        "source_id": "10.1000/primary.001",
        "title": "Synthetic primary paper",
        "paragraphs": [
            {"id": "p1", "text": "We synthesized perovskite films by spin coating and measured power conversion efficiency."},
            {"id": "p2", "text": "The champion device achieved a power conversion efficiency of 25.1 percent."},
            {"id": "p3", "text": "X-ray diffraction confirmed the cubic phase."},
        ],
    }
    secondary = {
        "source_id": "10.1000/secondary.001",
        "title": "Synthetic secondary paper",
        "paragraphs": [
            {"id": "p1", "text": "A separate team reported 24.7 percent power conversion efficiency for a similar architecture."},
            {"id": "p2", "text": "They also used spin coating, but with a different precursor system."},
        ],
    }
    write_json(os.path.join(root, "primary-material.json"), primary)
    write_json(os.path.join(root, "secondary-material.json"), secondary)
    # material.json as the summary index (paragraphs duplicated for robustness)
    idx = [
        {"source_id": "10.1000/primary.001", "paragraph_id": "p1",
         "text": primary["paragraphs"][0]["text"]},
        {"source_id": "10.1000/primary.001", "paragraph_id": "p2",
         "text": primary["paragraphs"][1]["text"]},
        {"source_id": "10.1000/secondary.001", "paragraph_id": "p1",
         "text": secondary["paragraphs"][0]["text"]},
        {"source_id": "10.1000/secondary.001", "paragraph_id": "p2",
         "text": secondary["paragraphs"][1]["text"]},
    ]
    write_json(os.path.join(root, "material.json"), idx)

    work = os.path.join(root, "work")
    os.makedirs(work, exist_ok=True)
    nodes = [
        {"id": "n1", "type": "researcher", "name": "the authors", "source_id": "10.1000/primary.001",
         "paragraph_id": "p1", "quote": "We synthesized perovskite films by spin coating and measured power conversion efficiency.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n2", "type": "material", "name": "perovskite films", "source_id": "10.1000/primary.001",
         "paragraph_id": "p1", "quote": "perovskite films", "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n3", "type": "method", "name": "spin coating", "source_id": "10.1000/primary.001",
         "paragraph_id": "p1", "quote": "spin coating", "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n4", "type": "metric", "name": "power conversion efficiency", "source_id": "10.1000/primary.001",
         "paragraph_id": "p1", "quote": "power conversion efficiency", "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n5", "type": "conclusion", "name": "champion device achieved 25.1 percent efficiency",
         "source_id": "10.1000/primary.001", "paragraph_id": "p2",
         "quote": "The champion device achieved a power conversion efficiency of 25.1 percent.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n6", "type": "researcher", "name": "a separate team", "source_id": "10.1000/secondary.001",
         "paragraph_id": "p1", "quote": "A separate team reported 24.7 percent power conversion efficiency for a similar architecture.",
         "evidence_strength": "cited", "speaker": "cited_other"},
        {"id": "n7", "type": "method", "name": "spin coating", "source_id": "10.1000/secondary.001",
         "paragraph_id": "p2", "quote": "They also used spin coating, but with a different precursor system.",
         "evidence_strength": "cited", "speaker": "cited_other"},
        {"id": "n8", "type": "metric", "name": "power conversion efficiency", "source_id": "10.1000/secondary.001",
         "paragraph_id": "p1", "quote": "power conversion efficiency", "evidence_strength": "cited", "speaker": "cited_other"},
    ]
    edges = [
        {"id": "e1", "source": "n1", "target": "n3", "type": "uses", "source_id": "10.1000/primary.001",
         "paragraph_id": "p1", "quote": "We synthesized perovskite films by spin coating",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "e2", "source": "n3", "target": "n2", "type": "uses", "source_id": "10.1000/primary.001",
         "paragraph_id": "p1", "quote": "synthesized perovskite films by spin coating",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "e3", "source": "n1", "target": "n4", "type": "uses", "source_id": "10.1000/primary.001",
         "paragraph_id": "p1", "quote": "measured power conversion efficiency",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "e4", "source": "n6", "target": "n7", "type": "uses", "source_id": "10.1000/secondary.001",
         "paragraph_id": "p2", "quote": "They also used spin coating",
         "evidence_strength": "cited", "speaker": "cited_other"},
        {"id": "e5", "source": "n2", "target": "n5", "type": "supports", "source_id": "10.1000/primary.001",
         "paragraph_id": "p2", "quote": "The champion device achieved a power conversion efficiency of 25.1 percent.",
         "evidence_strength": "direct", "speaker": "author_self"},
    ]
    alignments = [
        {"id": "a1", "pair": ["n3", "n7"], "decision": "keep_separate",
         "basis": "Same generic method term 'spin coating', but different papers/conditions and no shared identifier; generic_term_only must not be merged."},
        {"id": "a2", "pair": ["n4", "n8"], "decision": "keep_separate",
         "basis": "Metric name identical but measured on different devices in different papers; no shared measurement."},
    ]
    queries = [
        {"id": "q1", "question": "Which methods does the primary study report using?",
         "method": "subgraph over nodes/edges where source_id=primary and type=method",
         "results": [{"node_ids": ["n3"], "edge_ids": ["e1", "e2"]}],
         "evidence": [{"source_id": "10.1000/primary.001", "paragraph_id": "p1",
                       "quote": "We synthesized perovskite films by spin coating"}],
         "unknown": []},
        {"id": "q2", "question": "What efficiency values do the two papers report?",
         "method": "collect conclusion/metric nodes with quoted values",
         "results": [{"node_ids": ["n5", "n8"]}],
         "evidence": [
             {"source_id": "10.1000/primary.001", "paragraph_id": "p2",
              "quote": "The champion device achieved a power conversion efficiency of 25.1 percent."},
             {"source_id": "10.1000/secondary.001", "paragraph_id": "p1",
              "quote": "A separate team reported 24.7 percent power conversion efficiency"}],
         "unknown": ["Direct comparability between the two devices is not established (different teams/samples); values must not be synthesized into one conclusion."]},
        {"id": "q3", "question": "Which terms appear in both papers and how are they aligned?",
         "method": "cross-paper alignment by surface term with basis",
         "results": [{"alignment_ids": ["a1", "a2"]}],
         "evidence": [{"source_id": "10.1000/primary.001", "paragraph_id": "p1", "quote": "spin coating"}],
         "unknown": ["No shared identifier available for these generic terms."]},
    ]
    for fname, items in (("nodes.jsonl", nodes), ("edges.jsonl", edges),
                         ("alignments.jsonl", alignments), ("queries.jsonl", queries)):
        with open(os.path.join(work, fname), "w", encoding="utf-8") as fh:
            for it in items:
                fh.write(json.dumps(it, ensure_ascii=False) + "\n")
    write_json(os.path.join(work, "meta.json"),
               {"summary": {"headline": "Two-paper knowledge graph built with evidence and queries"}})


def make_empty(root):
    os.makedirs(root, exist_ok=True)


def make_missing_paper(root):
    write_json(os.path.join(root, "case.json"),
               {"case_id": "selftest-missing", "output_contract": ["graph", "queries"]})
    write(os.path.join(root, "task.md"), "# no materials provided\n")


def make_corrupt(root):
    make_good_case(root)
    nodes_path = os.path.join(root, "work", "nodes.jsonl")
    with open(nodes_path, "a", encoding="utf-8") as fh:
        fh.write("{not valid json\n")


def scenario_good():
    root = tempfile.mkdtemp(prefix="lg-good-")
    make_good_case(root)
    r1 = run("init", "--input", root, "--output", os.path.join(root, "out"),
             "--work", os.path.join(root, "work"))
    r2 = run("assemble", "--input", root, "--output", os.path.join(root, "out"),
             "--work", os.path.join(root, "work"))
    result = json.load(open(os.path.join(root, "out", "result.json"), encoding="utf-8"))
    graph = result.get("graph", {})
    expect("good: exit 0", r1.returncode == 0 and r2.returncode == 0,
           "rc=%d/%d" % (r1.returncode, r2.returncode))
    expect("good: status ok", result.get("status") == "ok", str(result.get("status")))
    expect("good: nodes present", len(graph.get("nodes", [])) == 8,
           "nodes=%d" % len(graph.get("nodes", [])))
    expect("good: edges present", len(graph.get("edges", [])) == 5)
    expect("good: queries present", len(result.get("queries", [])) == 3)
    expect("good: alignments present", len(result.get("alignments", [])) == 2)
    expect("good: no errors", not result["validation"]["errors"])
    expect("good: quote all verbatim",
           all(q["status"] in ("verbatim", "whitespace", "compact")
               for q in result["validation"]["quote_checks"]))
    for f in ("graph.json", "graph.csv", "graph.nodes.csv", "graph.graphml",
              "evidence_cards.jsonl", "report.md"):
        expect("good: artifact %s" % f, os.path.isfile(os.path.join(root, "out", f)))


def scenario_empty():
    root = tempfile.mkdtemp(prefix="lg-empty-")
    make_empty(root)
    run("init", "--input", root, "--output", os.path.join(root, "out"),
        "--work", os.path.join(root, "work"))
    r = run("assemble", "--input", root, "--output", os.path.join(root, "out"),
            "--work", os.path.join(root, "work"))
    result = json.load(open(os.path.join(root, "out", "result.json"), encoding="utf-8"))
    expect("empty: exit 0", r.returncode == 0, "rc=%d" % r.returncode)
    expect("empty: status insufficient_evidence", result.get("status") == "insufficient_evidence",
           str(result.get("status")))
    expect("empty: empty graph", result.get("graph", {}).get("nodes", []) == [])


def scenario_missing_paper():
    root = tempfile.mkdtemp(prefix="lg-missing-")
    make_missing_paper(root)
    run("init", "--input", root, "--output", os.path.join(root, "out"),
        "--work", os.path.join(root, "work"))
    r = run("assemble", "--input", root, "--output", os.path.join(root, "out"),
            "--work", os.path.join(root, "work"))
    result = json.load(open(os.path.join(root, "out", "result.json"), encoding="utf-8"))
    expect("missing: exit 0", r.returncode == 0, "rc=%d" % r.returncode)
    expect("missing: status insufficient_evidence",
           result.get("status") == "insufficient_evidence", str(result.get("status")))
    expect("missing: no fabricated nodes", result.get("graph", {}).get("nodes", []) == [])


def scenario_corrupt():
    root = tempfile.mkdtemp(prefix="lg-corrupt-")
    make_corrupt(root)
    run("init", "--input", root, "--output", os.path.join(root, "out"),
        "--work", os.path.join(root, "work"))
    r = run("assemble", "--input", root, "--output", os.path.join(root, "out"),
            "--work", os.path.join(root, "work"))
    result = json.load(open(os.path.join(root, "out", "result.json"), encoding="utf-8"))
    expect("corrupt: exit 0", r.returncode == 0, "rc=%d" % r.returncode)
    expect("corrupt: status partial", result.get("status") == "partial", str(result.get("status")))
    expect("corrupt: bad line recorded",
           len(result["validation"].get("bad_jsonl_lines", [])) >= 1)


def scenario_help():
    r = run("--help")
    expect("help: exit 0", r.returncode == 0, "rc=%d" % r.returncode)


def main():
    scenario_help()
    scenario_good()
    scenario_empty()
    scenario_missing_paper()
    scenario_corrupt()
    failed = [c for c in CHECKS if not c[1]]
    print("\nselftest: %d/%d passed" % (len(CHECKS) - len(failed), len(CHECKS)))
    if failed:
        for name, _ok, detail in failed:
            print("FAILED: %s %s" % (name, detail))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
