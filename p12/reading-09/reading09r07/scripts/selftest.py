#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Robustness self-test for the literature-knowledge-graph skill.

Runs ``main.py`` as a subprocess in throwaway directories and asserts that every
degraded scenario exits 0 and leaves a valid ``result.json``. This mirrors the
submission checklist and must pass before delivery:

    python3 -B scripts/selftest.py

Exit code 0 = all checks passed. Standard library only.
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

PASS, FAIL = [], []


def run(args):
    return subprocess.run(
        [sys.executable, "-B", MAIN] + args,
        capture_output=True, text=True, timeout=60,
    )


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def load_result(root):
    with open(os.path.join(root, "output", "result.json"), encoding="utf-8") as fh:
        return json.load(fh)


def expect(name, condition, detail=""):
    (PASS if condition else FAIL).append(name)
    print("  [%s] %s %s" % ("PASS" if condition else "FAIL", name, detail))


def make_case(root, case_text, material=None):
    """Write case.json (given text), manifest and two material files."""
    os.makedirs(os.path.join(root, "input"), exist_ok=True)
    os.makedirs(os.path.join(root, "work"), exist_ok=True)
    os.makedirs(os.path.join(root, "output"), exist_ok=True)
    write(os.path.join(root, "input", "case.json"), case_text)
    if material is None:
        return
    write(os.path.join(root, "input", "corpus-manifest.json"),
          json.dumps([
              {"source_id": "10.1000/primary", "title": "Primary paper", "license": "CC-BY"},
              {"source_id": "10.2000/secondary", "title": "Secondary paper", "license": "CC-BY"},
          ], ensure_ascii=False))
    write(os.path.join(root, "input", "primary-material.json"),
          json.dumps(material["primary"], ensure_ascii=False))
    write(os.path.join(root, "input", "secondary-material.json"),
          json.dumps(material["secondary"], ensure_ascii=False))


def valid_material():
    return {
        "primary": {
            "source_id": "10.1000/primary",
            "title": "Primary paper",
            "paragraphs": [
                {"id": "p1", "text": "We used X-ray diffraction to characterise the sample."},
                {"id": "p2", "text": "The model reached an accuracy of 0.93 on the held-out set."},
            ],
        },
        "secondary": {
            "source_id": "10.2000/secondary",
            "title": "Secondary paper",
            "paragraphs": [
                {"id": "p3", "text": "The same method achieved an accuracy of 0.91 in our study."},
                {"id": "p4", "text": "XRD confirms the crystalline phase of the material."},
            ],
        },
    }


def valid_drafts():
    nodes = [
        {"id": "n1", "type": "method", "name": "X-ray diffraction",
         "surface": ["X-ray diffraction", "XRD"],
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "X-ray diffraction to characterise the sample",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n2", "type": "metric", "name": "accuracy",
         "source_id": "10.1000/primary", "paragraph_id": "p2",
         "quote": "accuracy of 0.93 on the held-out set",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n3", "type": "method", "name": "XRD",
         "surface": ["XRD", "X-ray diffraction"],
         "source_id": "10.2000/secondary", "paragraph_id": "p4",
         "quote": "XRD confirms the crystalline phase",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n4", "type": "metric", "name": "accuracy",
         "source_id": "10.2000/secondary", "paragraph_id": "p3",
         "quote": "accuracy of 0.91 in our study",
         "evidence_strength": "direct", "speaker": "author_self"},
    ]
    edges = [
        {"id": "e1", "type": "uses", "source": "n2", "target": "n1",
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "X-ray diffraction to characterise the sample",
         "evidence_strength": "direct", "speaker": "author_self"},
    ]
    alignments = [
        {"id": "a1", "node_a": "n1", "node_b": "n3", "decision": "merge",
         "basis": "X-ray diffraction and XRD refer to the same method in both papers",
         "note": "abbreviation equivalence"},
        {"id": "a2", "node_a": "n2", "node_b": "n4", "decision": "keep_separate",
         "basis": "values 0.93 vs 0.91 come from different held-out sets",
         "note": "different measurements, not mergeable"},
    ]
    queries = [
        {"id": "q1", "question": "Which methods appear in both papers?",
         "method": "node type filter + cross-source alignment",
         "result_nodes": ["n1", "n3"], "evidence": ["n1", "n3"],
         "unknown": "Whether both papers used identical instrument settings"},
        {"id": "q2", "question": "What accuracy values are reported?",
         "method": "metric node lookup",
         "result_nodes": ["n2", "n4"], "evidence": ["n2", "n4"],
         "unknown": "Whether the held-out sets are comparable"},
        {"id": "q3", "question": "Which edges connect metrics to methods?",
         "method": "edge traversal",
         "result_edges": ["e1"], "evidence": ["e1"],
         "unknown": "Other papers' method-metric links"},
    ]
    meta = {
        "summary": "Two papers share the XRD method but report different accuracy values.",
        "uncertainty": ["Sample and dataset equivalence between papers is not established."],
        "limitations": ["No image or supplementary data was provided."],
        "pending_human": [],
    }
    return nodes, edges, alignments, queries, meta


def write_drafts(root, nodes, edges, alignments, queries, meta):
    work = os.path.join(root, "work")
    write(os.path.join(work, "nodes.jsonl"),
          "\n".join(json.dumps(x, ensure_ascii=False) for x in nodes) + "\n")
    write(os.path.join(work, "edges.jsonl"),
          "\n".join(json.dumps(x, ensure_ascii=False) for x in edges) + "\n")
    write(os.path.join(work, "alignments.jsonl"),
          "\n".join(json.dumps(x, ensure_ascii=False) for x in alignments) + "\n")
    write(os.path.join(work, "queries.jsonl"),
          "\n".join(json.dumps(x, ensure_ascii=False) for x in queries) + "\n")
    write(os.path.join(work, "meta.json"), json.dumps(meta, ensure_ascii=False))


def run_full(root):
    r1 = run(["init", "--input", os.path.join(root, "input"),
              "--output", os.path.join(root, "output"),
              "--work", os.path.join(root, "work")])
    r2 = run(["assemble", "--input", os.path.join(root, "input"),
              "--output", os.path.join(root, "output"),
              "--work", os.path.join(root, "work")])
    return r1, r2


def main():
    print("robustness self-test")

    # 0. --help exits 0
    r = run(["--help"])
    expect("--help exits 0", r.returncode == 0, "rc=%d" % r.returncode)

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "empty")
        make_case(root, json.dumps({"case_id": "empty-case", "output_contract": {}}))
        r1, r2 = run_full(root)
        res = load_result(root)
        expect("empty input: rc=0", r1.returncode == 0 and r2.returncode == 0,
               "rc=%d/%d" % (r1.returncode, r2.returncode))
        expect("empty input: insufficient_evidence", res["status"] == "insufficient_evidence",
               "status=%s" % res["status"])
        expect("empty input: graph empty", res.get("graph", {}).get("nodes") == [],
               "graph=%r" % res.get("graph"))

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "badcase")
        make_case(root, "{ this is not valid json")
        r1, r2 = run_full(root)
        res = load_result(root)
        expect("bad case.json: rc=0", r1.returncode == 0 and r2.returncode == 0,
               "rc=%d/%d" % (r1.returncode, r2.returncode))
        expect("bad case.json: honest status", res["status"] in ("input_error", "partial", "insufficient_evidence"),
               "status=%s" % res["status"])

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "missing-paper")
        make_case(root, json.dumps({"case_id": "one-paper", "output_contract": {
            "graph": {}, "queries": [], "alignments": [], "summary": ""}}))
        r1, r2 = run_full(root)
        res = load_result(root)
        expect("missing paper: rc=0", r1.returncode == 0 and r2.returncode == 0,
               "rc=%d/%d" % (r1.returncode, r2.returncode))
        expect("missing paper: contract keys present",
               all(k in res for k in ("graph", "queries", "alignments", "summary")),
               "keys=%s" % sorted(k for k in res if k in ("graph", "queries", "alignments", "summary")))

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "badjsonl")
        make_case(root, json.dumps({"case_id": "bad-line", "output_contract": {
            "graph": {}, "queries": [], "alignments": [], "summary": ""}}), valid_material())
        nodes, edges, alignments, queries, meta = valid_drafts()
        nodes.append({"id": "n_broken", "type": "method", "name": "broken"})
        write_drafts(root, nodes, edges, alignments, queries, meta)
        # inject one malformed line
        work_nodes = os.path.join(root, "work", "nodes.jsonl")
        with open(work_nodes, "a", encoding="utf-8") as fh:
            fh.write("{ this is a broken line\n")
        r1, r2 = run_full(root)
        res = load_result(root)
        expect("bad JSONL: rc=0", r1.returncode == 0 and r2.returncode == 0,
               "rc=%d/%d" % (r1.returncode, r2.returncode))
        expect("bad JSONL: recorded", len(res["validation"]["bad_jsonl_lines"]) >= 1,
               "bad=%d" % len(res["validation"]["bad_jsonl_lines"]))

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "oversized")
        make_case(root, json.dumps({"case_id": "big-file", "output_contract": {
            "graph": {}, "queries": [], "alignments": [], "summary": ""}}), valid_material())
        big = os.path.join(root, "input", "secondary-material.json")
        with open(big, "wb") as fh:
            fh.write(b"x" * (5 * 1024 * 1024))
        r1, r2 = run_full(root)
        res = load_result(root)
        expect("oversized file: rc=0", r1.returncode == 0 and r2.returncode == 0,
               "rc=%d/%d" % (r1.returncode, r2.returncode))
        expect("oversized file: degraded honestly", any("超大" in s or "不可读" in s for s in res["limitations"]),
               "limitations=%d" % len(res["limitations"]))

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "deterministic")
        make_case(root, json.dumps({"case_id": "det", "output_contract": {
            "graph": {}, "queries": [], "alignments": [], "summary": ""}}), valid_material())
        nodes, edges, alignments, queries, meta = valid_drafts()
        write_drafts(root, nodes, edges, alignments, queries, meta)
        run_full(root)
        g1 = open(os.path.join(root, "output", "graph.json"), encoding="utf-8").read()
        run(["assemble", "--input", os.path.join(root, "input"),
             "--output", os.path.join(root, "output"),
             "--work", os.path.join(root, "work")])
        g2 = open(os.path.join(root, "output", "graph.json"), encoding="utf-8").read()
        expect("deterministic graph.json", g1 == g2, "bytes=%d/%d" % (len(g1), len(g2)))

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "valid")
        make_case(root, json.dumps({"case_id": "valid", "output_contract": {
            "graph": {}, "queries": [], "alignments": [], "summary": ""}}), valid_material())
        nodes, edges, alignments, queries, meta = valid_drafts()
        write_drafts(root, nodes, edges, alignments, queries, meta)
        r1, r2 = run_full(root)
        res = load_result(root)
        expect("valid fixture: status ok", res["status"] == "ok", "status=%s" % res["status"])
        expect("valid fixture: ERRORS=0", res["validation"]["errors"] == [],
               "errors=%d" % len(res["validation"]["errors"]))
        for artifact in ("graph.json", "graph.csv", "graph_edges.csv", "graph.graphml",
                         "evidence_cards.jsonl", "report.md"):
            expect("artifact exists: " + artifact,
                   os.path.isfile(os.path.join(root, "output", artifact)))

    print("selftest: %d passed, %d failed" % (len(PASS), len(FAIL)))
    if FAIL:
        print("FAILED:")
        for name in FAIL:
            print("  - " + name)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
