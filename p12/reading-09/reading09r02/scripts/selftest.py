#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic end-to-end robustness self-test for the literature KG Skill.

This script builds a clearly synthetic demo input under a temporary directory,
drives ``scripts/main.py`` through ``init`` -> draft writing -> ``assemble``,
and asserts the contract. It then exercises three degradation scenarios
(empty input, missing secondary paper, bad JSONL line). Nothing here is a
real scientific result; all content is labelled synthetic.

Exit code 0 means all checks passed.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

SYNTH_CASE = {
    "case_id": "selftest-synthetic-case",
    "output_contract": {
        "graph": "knowledge graph with nodes and edges",
        "alignments": "list of cross-paper alignment decisions",
        "queries": "list of executed queries",
        "summary": "short human-readable summary",
    },
}

SYNTH_MANIFEST = {
    "sources": [
        {"doi": "10.1000/selftest-primary", "title": "Synthetic Primary Paper",
         "authors": ["A. Alpha", "B. Beta"], "license": "CC-BY",
         "hash": "deadbeef0001"},
        {"doi": "10.1000/selftest-secondary", "title": "Synthetic Secondary Paper",
         "authors": ["C. Gamma"], "license": "CC-BY", "hash": "deadbeef0002"},
    ],
}

SYNTH_PRIMARY = {
    "doi": "10.1000/selftest-primary",
    "paragraphs": [
        {"id": "p1", "text": "We used X-ray diffraction to characterise the "
                            "synthetic perovskite film."},
        {"id": "p2", "text": "The synthetic perovskite film achieved a "
                            "power conversion efficiency of 22.1 percent."},
    ],
}

SYNTH_SECONDARY = {
    "doi": "10.1000/selftest-secondary",
    "paragraphs": [
        {"id": "p1", "text": "XRD measurements confirmed the same perovskite "
                            "phase in our independent samples."},
        {"id": "p2", "text": "Our independent film reached 20.8 percent "
                            "efficiency under identical illumination."},
    ],
}


def run(args, cwd=HERE):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          cwd=cwd, capture_output=True, text=True)


def write(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False)


def write_jsonl(path, items):
    with open(path, "w", encoding="utf-8") as fh:
        for obj in items:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def append_line(path, text):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(text + "\n")


def build_demo(root):
    in_dir = os.path.join(root, "input")
    work = os.path.join(root, "work")
    out = os.path.join(root, "output")
    os.makedirs(in_dir)
    write(os.path.join(in_dir, "case.json"), SYNTH_CASE)
    write(os.path.join(in_dir, "corpus-manifest.json"), SYNTH_MANIFEST)
    write(os.path.join(in_dir, "primary-material.json"), SYNTH_PRIMARY)
    write(os.path.join(in_dir, "secondary-material.json"), SYNTH_SECONDARY)
    return in_dir, work, out


def check(name, condition, details=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}"
          + (f"  ({details})" if details and not condition else ""))
    return bool(condition)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=int, default=900)
    parser.add_argument("--max-requests", type=int, default=64)
    args = parser.parse_args()

    root = tempfile.mkdtemp(prefix="litkg-selftest-")
    passed = 0
    total = 0
    print(f"selftest working dir: {root}")

    # ---- happy path -------------------------------------------------------
    in_dir, work, out = build_demo(root)
    r = run(["init", "--input", in_dir, "--output", out, "--work", work])
    print("init exit:", r.returncode)
    total += 1
    passed += check("init writes partial result.json",
                    os.path.isfile(os.path.join(out, "result.json")))

    os.makedirs(work, exist_ok=True)
    write_jsonl(os.path.join(work, "nodes.jsonl"), [
        {"id": "n1", "type": "method", "name": "X-ray diffraction",
         "surface": ["XRD"], "source_id": "10.1000/selftest-primary",
         "paragraph_id": "p1", "quote": "X-ray diffraction",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n2", "type": "material", "name": "synthetic perovskite film",
         "surface": ["perovskite film"], "source_id": "10.1000/selftest-primary",
         "paragraph_id": "p1", "quote": "synthetic perovskite film",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n3", "type": "method", "name": "XRD",
         "surface": ["X-ray diffraction"],
         "source_id": "10.1000/selftest-secondary",
         "paragraph_id": "p1", "quote": "XRD measurements",
         "evidence_strength": "direct", "speaker": "author_self"},
    ])
    write_jsonl(os.path.join(work, "edges.jsonl"), [
        {"id": "e1", "type": "uses", "source": "n2", "target": "n1",
         "source_id": "10.1000/selftest-primary", "paragraph_id": "p1",
         "quote": "used X-ray diffraction", "evidence_strength": "direct",
         "speaker": "author_self"},
    ])
    write_jsonl(os.path.join(work, "alignments.jsonl"), [
        {"id": "a1", "node_a": "n1", "node_b": "n3", "decision": "merge",
         "basis": "identical method with explicit cross-paper equivalence quote",
         "evidence": [{"quote": "X-ray diffraction"}]},
    ])
    write_jsonl(os.path.join(work, "queries.jsonl"), [
        {"id": "q1", "question": "Which methods are used on the perovskite film?",
         "method": "subgraph extraction", "result": {"nodes": ["n1"], "edges": ["e1"]},
         "evidence": [{"source_id": "10.1000/selftest-primary",
                       "paragraph_id": "p1", "quote": "X-ray diffraction"}],
         "unknown": []},
    ])
    write(os.path.join(work, "meta.json"), {
        "summary": "Synthetic demo graph linking method and material evidence.",
        "uncertainty": [], "limitations": [], "pending_human": [],
    })

    r = run(["assemble", "--input", in_dir, "--output", out, "--work", work,
             "--budget", str(args.budget), "--max-requests", str(args.max_requests)])
    total += 1
    passed += check("assemble exit 0", r.returncode == 0, r.stderr[-200:])

    result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    total += 1
    passed += check("case_id preserved", result.get("case_id") == "selftest-synthetic-case")
    total += 1
    passed += check("contract keys present",
                    all(k in result for k in SYNTH_CASE["output_contract"]))
    total += 1
    passed += check("status ok", result.get("status") == "ok", result.get("status"))
    total += 1
    passed += check("graph has nodes+canonical", "nodes" in result["graph"]
                    and "canonical_nodes" in result["graph"])
    total += 1
    passed += check("merge produces 2 canonical nodes",
                    len(result["graph"]["canonical_nodes"]) == 2,
                    str(len(result["graph"].get("canonical_nodes", []))))

    for artifact, kind in [("graph.json", "json"), ("graph.csv", "csv"),
                           ("nodes.csv", "csv"), ("graph.graphml", "graphml"),
                           ("evidence_cards.jsonl", "jsonl"), ("report.md", "md")]:
        total += 1
        p = os.path.join(out, artifact)
        passed += check(f"artifact {artifact} exists", os.path.isfile(p))
    ET.parse(os.path.join(out, "graph.graphml"))

    # determinism: run assemble again, compare graph content
    g1 = json.dumps(result["graph"], sort_keys=True)
    q1 = json.dumps(result["queries"], sort_keys=True)
    run(["assemble", "--input", in_dir, "--output", out, "--work", work])
    result2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    total += 1
    passed += check("deterministic graph content",
                    g1 == json.dumps(result2["graph"], sort_keys=True)
                    and q1 == json.dumps(result2["queries"], sort_keys=True))

    # ---- degradation 1: empty input --------------------------------------
    root2 = tempfile.mkdtemp(prefix="litkg-empty-")
    empty_in = os.path.join(root2, "input")
    os.makedirs(empty_in)
    r = run(["assemble", "--input", empty_in, "--output", os.path.join(root2, "out"),
             "--work", os.path.join(root2, "work")])
    r2 = json.load(open(os.path.join(root2, "out", "result.json"), encoding="utf-8"))
    total += 1
    passed += check("empty input -> exit 0 + insufficient_evidence",
                    r.returncode == 0 and r2.get("status") == "insufficient_evidence",
                    r2.get("status"))

    # ---- degradation 2: missing secondary paper --------------------------
    root3 = tempfile.mkdtemp(prefix="litkg-missing-")
    in3 = os.path.join(root3, "input")
    os.makedirs(in3)
    write(os.path.join(in3, "case.json"), SYNTH_CASE)
    write(os.path.join(in3, "corpus-manifest.json"), SYNTH_MANIFEST)
    write(os.path.join(in3, "primary-material.json"), SYNTH_PRIMARY)
    w3 = os.path.join(root3, "work")
    os.makedirs(w3)
    write_jsonl(os.path.join(w3, "nodes.jsonl"), [
        {"id": "n1", "type": "method", "name": "X-ray diffraction",
         "surface": ["XRD"], "source_id": "10.1000/selftest-primary",
         "paragraph_id": "p1", "quote": "X-ray diffraction",
         "evidence_strength": "direct", "speaker": "author_self"},
    ])
    r = run(["assemble", "--input", in3, "--output", os.path.join(root3, "out"),
             "--work", w3])
    r3 = json.load(open(os.path.join(root3, "out", "result.json"), encoding="utf-8"))
    total += 1
    passed += check("missing secondary -> exit 0 + valid result",
                    r.returncode == 0 and isinstance(r3.get("graph"), dict),
                    r3.get("status"))

    # ---- degradation 3: bad JSONL line -----------------------------------
    root4 = tempfile.mkdtemp(prefix="litkg-badjson-")
    in4, w4, out4 = build_demo(root4)
    run(["init", "--input", in4, "--output", out4, "--work", w4])
    os.makedirs(w4, exist_ok=True)
    write_jsonl(os.path.join(w4, "nodes.jsonl"), [
        {"id": "n1", "type": "method", "name": "X-ray diffraction",
         "surface": ["XRD"], "source_id": "10.1000/selftest-primary",
         "paragraph_id": "p1", "quote": "X-ray diffraction",
         "evidence_strength": "direct", "speaker": "author_self"},
    ])
    append_line(os.path.join(w4, "nodes.jsonl"), "{this is not valid json")
    r = run(["assemble", "--input", in4, "--output", out4, "--work", w4])
    r4 = json.load(open(os.path.join(out4, "result.json"), encoding="utf-8"))
    total += 1
    passed += check("bad JSONL -> exit 0 + partial + recorded",
                    r.returncode == 0 and r4.get("status") == "partial"
                    and len(r4.get("validation", {}).get("bad_jsonl_lines", [])) == 1,
                    r4.get("status"))

    print(f"\nselftest summary: {passed}/{total} passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
