#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression self-test for evidence-first-literature-kg.

Runs the four reliability scenarios required by the task plus a golden
end-to-end case. Pure standard library; imports main.py and core_impl.py
directly so it works without spawning subprocesses.

Usage:
    python3 -B scripts/selftest.py
Exit code 0 means all checks passed.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as C  # noqa: E402
import main as M  # noqa: E402


PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  PASS  %s" % name)
    else:
        FAIL.append((name, detail))
        print("  FAIL  %s  %s" % (name, detail))


def ns(**kw):
    return argparse.Namespace(**kw)


def run_case(name, inputs, work_files=None):
    root = tempfile.mkdtemp(prefix="selftest_")
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(inp)
    for rel, content in inputs.items():
        p = os.path.join(inp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
    M.cmd_init(ns(input=inp, output=out, work=work))
    if work_files:
        for rel, content in work_files.items():
            p = os.path.join(work, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(content)
    M.cmd_assemble(ns(input=inp, output=out, work=work))
    return root, out, work


def read_result(out):
    with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
        return json.load(fh)


def help_exits_zero():
    try:
        M.build_parser().parse_args(["--help"])
    except SystemExit as e:
        check("help exits zero", e.code == 0)
    else:
        check("help exits zero", False, "no SystemExit")


def empty_input():
    root, out, _ = run_case("empty", {})
    r = read_result(out)
    check("empty input -> insufficient_evidence", r["status"] == "insufficient_evidence",
          r["status"])
    check("empty input -> empty graph", (r.get("graph") or {}).get("nodes") == [],
          json.dumps(r.get("graph"))[:120])
    check("empty input -> result.json valid", "case_id" in r and "status" in r)
    shutil.rmtree(root, ignore_errors=True)


def missing_paper():
    case = json.dumps({
        "case_id": "case-x", "output_contract": {"graph": None, "queries": [], "summary": None},
    })
    root, out, _ = run_case("missing_paper", {"case.json": case})
    r = read_result(out)
    check("missing paper -> insufficient_evidence", r["status"] == "insufficient_evidence",
          r["status"])
    check("contract keys backfilled", "graph" in r and "queries" in r and "summary" in r)
    check("case_id preserved", r["case_id"] == "case-x", str(r["case_id"]))
    shutil.rmtree(root, ignore_errors=True)


def bad_jsonl():
    case = json.dumps({"case_id": "case-bad", "output_contract": {"graph": None}})
    manifest = json.dumps([{"doi": "10.1/x", "title": "P", "file": "primary-material.json"}])
    material = json.dumps({"paragraphs": [{"id": "p1", "source_id": "10.1/x",
                                           "text": "We used XRD."}]})
    root, out, work = run_case("bad_jsonl",
                               {"case.json": case, "corpus-manifest.json": manifest,
                                "material.json": material},
                               {"evidence_records.jsonl": '{"broken\n'})
    r = read_result(out)
    bad = (r.get("validation") or {}).get("bad_jsonl_lines") or []
    check("bad JSONL recorded", len(bad) >= 1, json.dumps(bad)[:120])
    check("bad JSONL -> exit path ok (status partial)", r["status"] == "partial", r["status"])
    shutil.rmtree(root, ignore_errors=True)


def golden_case_files():
    # Synthetic self-test fixture only; NOT real scientific data and NOT a
    # pre-written answer for the three fixed evaluation cases.
    case = json.dumps({
        "case_id": "case-gold",
        "output_contract": {"graph": None, "queries": [], "alignments": [], "summary": None},
    })
    manifest = json.dumps([
        {"doi": "10.1000/paper-a", "title": "Paper A", "authors": ["Alice"], "license": "CC-BY",
         "file": "primary-material.json", "role": "primary"},
        {"doi": "10.1000/paper-b", "title": "Paper B", "authors": ["Bob"], "license": "CC-BY",
         "file": "secondary-material.json", "role": "secondary"},
    ])
    material = json.dumps({
        "papers": [
            {"source_id": "10.1000/paper-a", "paragraphs": [
                {"id": "p1", "text": "We used X-ray diffraction to characterize the film."},
                {"id": "p2", "text": "The XRD method outperforms Raman spectroscopy."},
            ]},
            {"source_id": "10.1000/paper-b", "paragraphs": [
                {"id": "p1", "text": "X-ray diffraction confirmed the crystal phase."},
                {"id": "p2", "text": "Our task is battery capacity prediction."},
            ]},
        ]
    })
    primary = json.dumps({"source_id": "10.1000/paper-a", "paragraphs": [
        {"id": "p1", "text": "We used X-ray diffraction to characterize the film."},
        {"id": "p2", "text": "The XRD method outperforms Raman spectroscopy."}]})
    secondary = json.dumps({"source_id": "10.1000/paper-b", "paragraphs": [
        {"id": "p1", "text": "X-ray diffraction confirmed the crystal phase."},
        {"id": "p2", "text": "Our task is battery capacity prediction."}]})
    evidence = "\n".join([
        json.dumps({"id": "ev1", "kind": "entity", "source_id": "10.1000/paper-a",
                    "paragraph_id": "p1", "quote": "X-ray diffraction", "speaker": "author_self",
                    "strength": "direct"}),
        json.dumps({"id": "ev2", "kind": "entity", "source_id": "10.1000/paper-a",
                    "paragraph_id": "p1", "quote": "characterize the film", "speaker": "author_self",
                    "strength": "direct"}),
        json.dumps({"id": "ev3", "kind": "entity", "source_id": "10.1000/paper-a",
                    "paragraph_id": "p2", "quote": "Raman spectroscopy", "speaker": "author_self",
                    "strength": "direct"}),
        json.dumps({"id": "ev4", "kind": "entity", "source_id": "10.1000/paper-b",
                    "paragraph_id": "p1", "quote": "X-ray diffraction", "speaker": "author_self",
                    "strength": "direct"}),
        json.dumps({"id": "ev5", "kind": "entity", "source_id": "10.1000/paper-b",
                    "paragraph_id": "p2", "quote": "battery capacity prediction", "speaker": "author_self",
                    "strength": "direct"}),
    ])
    model = json.dumps({
        "canonical_entities": [
            {"id": "n_a_xrd", "type": "method", "name": "X-ray diffraction",
             "surface": ["XRD", "X-ray diffraction"], "source_id": "10.1000/paper-a",
             "paragraph_id": "p1", "quote": "X-ray diffraction", "speaker": "author_self",
             "evidence_strength": "direct", "evidence_ids": ["ev1"]},
            {"id": "n_a_film", "type": "material", "name": "the film",
             "surface": ["the film"], "source_id": "10.1000/paper-a",
             "paragraph_id": "p1", "quote": "characterize the film", "speaker": "author_self",
             "evidence_strength": "direct", "evidence_ids": ["ev2"]},
            {"id": "n_a_raman", "type": "method", "name": "Raman spectroscopy",
             "surface": ["Raman spectroscopy"], "source_id": "10.1000/paper-a",
             "paragraph_id": "p2", "quote": "Raman spectroscopy", "speaker": "author_self",
             "evidence_strength": "direct", "evidence_ids": ["ev3"]},
            {"id": "n_b_xrd", "type": "method", "name": "X-ray diffraction",
             "surface": ["X-ray diffraction"], "source_id": "10.1000/paper-b",
             "paragraph_id": "p1", "quote": "X-ray diffraction", "speaker": "author_self",
             "evidence_strength": "direct", "evidence_ids": ["ev4"]},
            {"id": "n_b_task", "type": "task", "name": "battery capacity prediction",
             "surface": ["battery capacity prediction"], "source_id": "10.1000/paper-b",
             "paragraph_id": "p2", "quote": "battery capacity prediction", "speaker": "author_self",
             "evidence_strength": "direct", "evidence_ids": ["ev5"]},
        ],
        "validated_relations": [
            {"id": "e_use", "source": "n_a_xrd", "target": "n_a_film", "type": "uses",
             "source_id": "10.1000/paper-a", "paragraph_id": "p1",
             "quote": "We used X-ray diffraction to characterize the film.",
             "speaker": "author_self", "evidence_strength": "direct"},
            {"id": "e_beat", "source": "n_a_xrd", "target": "n_a_raman", "type": "outperforms",
             "source_id": "10.1000/paper-a", "paragraph_id": "p2",
             "quote": "The XRD method outperforms Raman spectroscopy.",
             "speaker": "author_self", "evidence_strength": "direct"},
        ],
        "alignment_decisions": [
            {"id": "al1", "candidates": ["n_a_xrd", "n_b_xrd"], "decision": "keep_separate",
             "basis": "same generic method name 'X-ray diffraction' appears in both papers, "
                     "but no shared identifier, sample or experimental-equivalence quote; "
                     "generic_term_only must not be merged",
             "note": "same generic term across papers is not evidence of the same physical "
                     "sample, model instance or experimental condition"},
        ],
        "conflicts": [],
        "unresolved": [],
    })
    queries = "\n".join([
        json.dumps({"id": "q1", "question": "Which methods does paper A use?",
                    "method": "relation_filter", "params": {"relation": "uses",
                                                            "source_id": "10.1000/paper-a"}}),
        json.dumps({"id": "q2", "question": "What neighbors does n_a_xrd have?",
                    "method": "neighbors", "params": {"node": "n_a_xrd", "max_hops": 1}}),
        json.dumps({"id": "q3", "question": "Which entities mention diffraction?",
                    "method": "label_match", "params": {"term": "diffraction"}}),
    ])
    return {
        "case.json": case, "corpus-manifest.json": manifest, "material.json": material,
        "primary-material.json": primary, "secondary-material.json": secondary,
    }, {
        "evidence_records.jsonl": evidence, "kg_model.json": model, "queries.jsonl": queries,
    }


def golden_end_to_end():
    inputs, work_files = golden_case_files()
    root, out, _ = run_case("golden", inputs, work_files)
    r = read_result(out)
    g = r.get("graph") or {}
    check("golden -> status ok", r["status"] == "ok", r["status"])
    check("golden -> 5 nodes", len(g.get("nodes") or []) == 5, str(len(g.get("nodes") or [])))
    check("golden -> 2 edges", len(g.get("edges") or []) == 2, str(len(g.get("edges") or [])))
    check("golden -> 3 queries executed",
          len(r.get("queries") or []) == 3 and all((q.get("subgraph") is not None) for q in r["queries"]))
    check("golden -> alignment recorded", len(r.get("alignments") or []) == 1)
    check("golden -> zero validation errors", len((r.get("validation") or {}).get("errors") or []) == 0)

    # Artifacts open / parse.
    def exists(rel):
        return os.path.isfile(os.path.join(out, rel))
    check("graph.json exists", exists("graph.json"))
    check("graph.csv exists", exists("graph.csv"))
    check("graph.graphml exists", exists("graph.graphml"))
    check("evidence_cards.jsonl exists", exists("evidence_cards.jsonl"))
    check("report.md exists", exists("report.md"))
    check("kg_model.json exists", exists("kg_model.json"))
    check("plan.json exists", exists("plan.json"))
    try:
        ET.parse(os.path.join(out, "graph.graphml"))
        check("graph.graphml parses", True)
    except Exception as e:
        check("graph.graphml parses", False, str(e))
    try:
        with open(os.path.join(out, "graph.csv"), encoding="utf-8") as fh:
            rows = list(__import__("csv").reader(fh))
        check("graph.csv parses (header+6)", len(rows) == 8, str(len(rows)))
    except Exception as e:
        check("graph.csv parses", False, str(e))

    # Determinism: assemble again into a fresh output dir, compare graph content.
    root2, out2, work2 = run_case("golden2", inputs, work_files)
    g2 = read_result(out2).get("graph") or {}
    check("deterministic graph content", g == g2)
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(root2, ignore_errors=True)


def main():
    print("evidence-first-literature-kg selftest")
    help_exits_zero()
    empty_input()
    missing_paper()
    bad_jsonl()
    golden_end_to_end()
    print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
    for name, detail in FAIL:
        print("FAILED: %s -> %s" % (name, detail))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
