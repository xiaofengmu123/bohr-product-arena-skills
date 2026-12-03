#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the literature-knowledge-graph Skill.

Covers the robustness contract and the artifact contract:

1.  ``--help`` exits 0.
2.  Empty input directory -> exit 0, ``result.json`` with
    ``status=insufficient_evidence``.
3.  Broken ``case.json`` -> exit 0, ``status=input_error``.
4.  Valid case + material but no secondary paper -> exit 0, partial result,
    no crash.
5.  Full happy path (synthetic demo, NOT an official case answer) -> exit 0,
    ``status=ok``, artifacts exist, ``graph.graphml`` parses as XML,
    ``graph.csv`` parses, every ``evidence_cards.jsonl`` line is valid JSON.

Standard library only; deterministic; no network. Exit 0 iff every check
passes. All demo material is explicitly synthetic.
"""

import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import main as M  # noqa: E402


def _run(argv):
    try:
        code = M.main(argv)
        return (code if code is not None else 0)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _case(d, case_text=None):
    text = case_text if case_text is not None else json.dumps({
        "case_id": "selftest-case",
        "output_contract": {"graph": {}, "queries": [], "alignments": [], "summary": None},
    })
    _write(os.path.join(d, "case.json"), text)


def _manifest(d):
    _write(os.path.join(d, "corpus-manifest.json"), json.dumps({
        "sources": [
            {"source_id": "10.1000/primary", "doi": "10.1000/primary", "role": "primary",
             "title": "Synthetic primary demo", "authors": ["A. Demo"],
             "license": "CC-BY-4.0"},
            {"source_id": "10.2000/secondary", "doi": "10.2000/secondary", "role": "secondary",
             "title": "Synthetic secondary demo", "authors": ["B. Demo"],
             "license": "CC-BY-4.0"},
        ],
    }))


def _materials(d, include_secondary=True):
    _write(os.path.join(d, "primary-material.json"), json.dumps([
        {"paragraph_id": "p1", "text": "X-ray diffraction (XRD) was performed on powder samples."},
        {"paragraph_id": "p2", "text": "We used XRD to characterise the lattice parameter."},
    ]))
    if include_secondary:
        _write(os.path.join(d, "secondary-material.json"), json.dumps([
            {"paragraph_id": "p1", "text": "The XRD peak positions were indexed to a cubic cell."},
        ]))


def _drafts(work):
    nodes = [
        {"id": "n1", "type": "method", "name": "X-ray diffraction", "surface": ["XRD"],
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "X-ray diffraction (XRD) was performed", "evidence_strength": "direct",
         "speaker": "author_self"},
        {"id": "n2", "type": "material", "name": "powder samples",
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "powder samples", "evidence_strength": "direct",
         "speaker": "author_self"},
        {"id": "n3", "type": "method", "name": "XRD", "surface": ["X-ray diffraction"],
         "source_id": "10.2000/secondary", "paragraph_id": "p1",
         "quote": "The XRD peak positions", "evidence_strength": "direct",
         "speaker": "author_self"},
    ]
    edges = [
        {"id": "e1", "source": "n1", "target": "n2", "relation": "uses",
         "source_id": "10.1000/primary", "paragraph_id": "p2",
         "quote": "We used XRD to characterise", "evidence_strength": "direct",
         "speaker": "author_self", "condition": "primary paper only"},
    ]
    alignments = [
        {"id": "a1", "node_a": "n1", "node_b": "n3", "verdict": "merge",
         "basis": "same explicit abbreviation 'XRD' for 'X-ray diffraction' in both papers",
         "basis_quote": "XRD"},
    ]
    queries = [
        {"id": "q1", "question": "Which methods appear in the primary paper?",
         "method": "filter nodes by source_id=10.1000/primary and type=method",
         "result_node_ids": ["n1"], "result_edge_ids": [],
         "unknown": [], "status": "answered"},
        {"id": "q2", "question": "What does the primary paper apply XRD to?",
         "method": "follow uses edges from node n1",
         "result_node_ids": ["n2"], "result_edge_ids": ["e1"],
         "unknown": [], "status": "answered"},
        {"id": "q3", "question": "Is XRD aligned across the two papers?",
         "method": "look up alignments touching n1 or n3",
         "result_node_ids": ["n1", "n3"], "result_edge_ids": [],
         "unknown": ["no numeric comparison across papers attempted"], "status": "answered"},
    ]
    meta = [
        {"summary": "Synthetic demo graph: two papers, XRD alignment."},
        {"uncertainty": ["synthetic demo only, not an official case answer"]},
        {"limitations": ["demo data fabricated for self-test"]},
    ]
    _write(os.path.join(work, "nodes.jsonl"),
           "\n".join(json.dumps(x, ensure_ascii=False) for x in nodes) + "\n")
    _write(os.path.join(work, "edges.jsonl"),
           "\n".join(json.dumps(x, ensure_ascii=False) for x in edges) + "\n")
    _write(os.path.join(work, "alignments.jsonl"),
           "\n".join(json.dumps(x, ensure_ascii=False) for x in alignments) + "\n")
    _write(os.path.join(work, "queries.jsonl"),
           "\n".join(json.dumps(x, ensure_ascii=False) for x in queries) + "\n")
    _write(os.path.join(work, "meta.jsonl"),
           "\n".join(json.dumps(x, ensure_ascii=False) for x in meta) + "\n")


def _load_result(output):
    with open(os.path.join(output, "result.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def _check_artifacts(output):
    paths = ["result.json", "graph.json", "graph.csv", "graph.graphml",
             "evidence_cards.jsonl", "report.md"]
    for p in paths:
        if not os.path.isfile(os.path.join(output, p)):
            return False, "missing artifact %s" % p
    ET.parse(os.path.join(output, "graph.graphml"))
    with open(os.path.join(output, "graph.csv"), "r", encoding="utf-8-sig") as fh:
        if len(fh.readlines()) < 2:
            return False, "graph.csv has no data rows"
    with open(os.path.join(output, "evidence_cards.jsonl"), "r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                json.loads(line)
    return True, None


def run():
    results = []

    # 1. help exits 0
    code = _run(["--help"])
    results.append(("help exits 0", code == 0))

    base = tempfile.mkdtemp(prefix="kg-selftest-")
    try:
        # 2. empty input
        d = os.path.join(base, "empty")
        inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                          os.path.join(d, "work"))
        os.makedirs(inp)
        code1 = _run(["init", "--input", inp, "--output", out, "--work", work])
        code2 = _run(["assemble", "--input", inp, "--output", out, "--work", work])
        r = _load_result(out)
        results.append(("empty input exit 0", code1 == 0 and code2 == 0))
        results.append(("empty input insufficient_evidence",
                        r.get("status") == "insufficient_evidence"))

        # 3. broken case.json
        d = os.path.join(base, "badcase")
        inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                          os.path.join(d, "work"))
        os.makedirs(inp)
        _case(inp, case_text="{not valid json")
        code1 = _run(["init", "--input", inp, "--output", out, "--work", work])
        code2 = _run(["assemble", "--input", inp, "--output", out, "--work", work])
        r = _load_result(out)
        results.append(("broken case.json exit 0", code1 == 0 and code2 == 0))
        results.append(("broken case.json input_error", r.get("status") == "input_error"))

        # 4. valid case + primary material, no secondary
        d = os.path.join(base, "missing-secondary")
        inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                          os.path.join(d, "work"))
        os.makedirs(inp)
        _case(inp)
        _manifest(inp)
        _materials(inp, include_secondary=False)
        code1 = _run(["init", "--input", inp, "--output", out, "--work", work])
        code2 = _run(["assemble", "--input", inp, "--output", out, "--work", work])
        r = _load_result(out)
        results.append(("missing secondary exit 0", code1 == 0 and code2 == 0))
        results.append(("missing secondary partial",
                        r.get("status") in ("partial", "insufficient_evidence")))

        # 5. full happy path
        d = os.path.join(base, "happy")
        inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                          os.path.join(d, "work"))
        os.makedirs(inp)
        os.makedirs(work)
        _case(inp)
        _manifest(inp)
        _materials(inp)
        _drafts(work)
        code1 = _run(["init", "--input", inp, "--output", out, "--work", work])
        code2 = _run(["assemble", "--input", inp, "--output", out, "--work", work])
        r = _load_result(out)
        results.append(("happy path exit 0", code1 == 0 and code2 == 0))
        results.append(("happy path ok", r.get("status") == "ok"))
        ok, msg = _check_artifacts(out)
        results.append(("happy path artifacts valid", ok))
        if not ok:
            print("  artifact check:", msg)

        # determinism: re-assemble gives same graph content
        _run(["assemble", "--input", inp, "--output", out, "--work", work])
        r2 = _load_result(out)
        results.append(("re-assemble graph deterministic",
                        r["graph"] == r2["graph"] and r["queries"] == r2["queries"]))
    finally:
        shutil.rmtree(base, ignore_errors=True)

    all_ok = True
    for name, ok in results:
        print("[%s] %s" % ("PASS" if ok else "FAIL", name))
        all_ok = all_ok and ok
    print("selftest:", "ALL PASS" if all_ok else "FAILURES PRESENT")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(run())
