#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the literature-knowledge-graph Skill.

Standard library only.  Exercises the degradation ladder (empty input, missing
papers, bad JSON, a good minimal case, and an evidence-backtracking failure)
inside a temporary directory.  Exits 0 when every assertion holds.

Run: python3 -B scripts/selftest.py
"""

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as C  # noqa: E402


def w(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def wjsonl(path, items):
    with open(path, "w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it, ensure_ascii=False) + "\n")


def make_case(output_contract=None):
    return {
        "case_id": "selftest-case-01",
        "output_contract": output_contract or {
            "graph": {"nodes": [], "edges": []},
            "queries": [],
            "alignments": [],
            "summary": {},
        },
    }


def make_manifest():
    return {
        "sources": [
            {"source_id": "10.0001/primary", "doi": "10.0001/primary",
             "authors": ["A. Author"], "source_hash": "h1", "license": "CC-BY"},
            {"source_id": "10.0002/secondary", "doi": "10.0002/secondary",
             "authors": ["B. Author"], "source_hash": "h2", "license": "CC-BY"},
        ]
    }


def make_materials():
    primary = [
        {"paragraph_id": "p1", "text": "We synthesized Co3O4 nanoparticles by sol-gel."},
        {"paragraph_id": "p2", "text": "The catalyst achieved 92% conversion."},
    ]
    secondary = [
        {"paragraph_id": "s1", "text": "NiO films were prepared by sputtering."},
        {"paragraph_id": "s2", "text": "The conversion was 88%."},
    ]
    return primary, secondary


def scenario_empty(base):
    d = os.path.join(base, "empty")
    os.makedirs(os.path.join(d, "input"))
    os.makedirs(os.path.join(d, "output"))
    os.makedirs(os.path.join(d, "work"))
    result, report = C.run_pipeline(os.path.join(d, "input"),
                                    os.path.join(d, "output"),
                                    os.path.join(d, "work"))
    r = C.load_json(os.path.join(d, "output", "result.json"))
    assert r is not None, "empty input must still write result.json"
    assert r.get("status") == "input_error", r.get("status")
    return r


def scenario_no_paper(base):
    d = os.path.join(base, "nopaper")
    os.makedirs(os.path.join(d, "input"))
    os.makedirs(os.path.join(d, "output"))
    os.makedirs(os.path.join(d, "work"))
    w(os.path.join(d, "input", "case.json"), make_case())
    w(os.path.join(d, "input", "task.md"), "# task\n")
    result, report = C.run_pipeline(os.path.join(d, "input"),
                                    os.path.join(d, "output"),
                                    os.path.join(d, "work"))
    r = C.load_json(os.path.join(d, "output", "result.json"))
    assert r.get("status") == "insufficient_evidence", r.get("status")
    assert r.get("graph") == {"nodes": [], "edges": []}
    return r


def scenario_bad_json(base):
    d = os.path.join(base, "badjson")
    os.makedirs(os.path.join(d, "input"))
    os.makedirs(os.path.join(d, "output"))
    os.makedirs(os.path.join(d, "work"))
    with open(os.path.join(d, "input", "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ this is not json")
    result, report = C.run_pipeline(os.path.join(d, "input"),
                                    os.path.join(d, "output"),
                                    os.path.join(d, "work"))
    r = C.load_json(os.path.join(d, "output", "result.json"))
    assert r.get("status") == "input_error", r.get("status")
    return r


def scenario_good(base):
    d = os.path.join(base, "good")
    os.makedirs(os.path.join(d, "input"))
    os.makedirs(os.path.join(d, "output"))
    os.makedirs(os.path.join(d, "work"))
    w(os.path.join(d, "input", "case.json"), make_case())
    w(os.path.join(d, "input", "corpus-manifest.json"), make_manifest())
    primary, secondary = make_materials()
    w(os.path.join(d, "input", "primary-material.json"), primary)
    w(os.path.join(d, "input", "secondary-material.json"), secondary)
    nodes = [
        {"id": "n1", "type": "material", "name": "Co3O4 nanoparticles",
         "surface": ["Co3O4", "Co3O4 NPs"], "source_id": "10.0001/primary",
         "paragraph_id": "p1", "quote": "We synthesized Co3O4 nanoparticles by sol-gel.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n2", "type": "method", "name": "sol-gel",
         "source_id": "10.0001/primary", "paragraph_id": "p1",
         "quote": "We synthesized Co3O4 nanoparticles by sol-gel.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n3", "type": "metric", "name": "92% conversion",
         "source_id": "10.0001/primary", "paragraph_id": "p2",
         "quote": "The catalyst achieved 92% conversion.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n4", "type": "material", "name": "NiO films",
         "source_id": "10.0002/secondary", "paragraph_id": "s1",
         "quote": "NiO films were prepared by sputtering.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n5", "type": "method", "name": "sputtering",
         "source_id": "10.0002/secondary", "paragraph_id": "s1",
         "quote": "NiO films were prepared by sputtering.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"id": "n6", "type": "metric", "name": "88% conversion",
         "source_id": "10.0002/secondary", "paragraph_id": "s2",
         "quote": "The conversion was 88%.",
         "evidence_strength": "direct", "speaker": "author_self"},
    ]
    edges = [
        {"id": "e1", "relation": "uses", "source": "n1", "target": "n2",
         "source_id": "10.0001/primary", "paragraph_id": "p1",
         "quote": "We synthesized Co3O4 nanoparticles by sol-gel.",
         "evidence_strength": "direct", "speaker": "author_self",
         "condition": "primary paper synthesis"},
        {"id": "e2", "relation": "uses", "source": "n4", "target": "n5",
         "source_id": "10.0002/secondary", "paragraph_id": "s1",
         "quote": "NiO films were prepared by sputtering.",
         "evidence_strength": "direct", "speaker": "author_self",
         "condition": "secondary paper synthesis"},
        {"id": "e3", "relation": "compares", "source": "n3", "target": "n6",
         "source_id": "10.0001/primary", "paragraph_id": "p2",
         "quote": "The catalyst achieved 92% conversion.",
         "evidence_strength": "inferred", "speaker": "author_self",
         "condition": "cross-paper numeric comparison is synthetic; noted in limitation"},
    ]
    aligns = [
        {"id": "a1", "node_a": "n3", "node_b": "n6", "decision": "keep_separate",
         "basis": "different papers, different physical samples; generic metric term only",
         "source_id": "10.0001/primary", "paragraph_id": "p2",
         "quote": "The catalyst achieved 92% conversion.",
         "note": "same generic metric, no evidence of same sample/condition"},
    ]
    queries = [
        {"id": "q1", "question": "Which methods were used in each paper?",
         "method": "node lookup by type=method",
         "result_nodes": ["n2", "n5"], "result_edges": [],
         "evidence": [{"node_id": "n2", "quote": "Co3O4 nanoparticles by sol-gel"},
                      {"node_id": "n5", "quote": "NiO films were prepared by sputtering"}],
         "unknown": []},
        {"id": "q2", "question": "Which materials were synthesized?",
         "method": "node lookup by type=material",
         "result_nodes": ["n1", "n4"], "result_edges": [],
         "evidence": [{"node_id": "n1", "quote": "Co3O4 nanoparticles"},
                      {"node_id": "n4", "quote": "NiO films"}],
         "unknown": []},
        {"id": "q3", "question": "Do the two conversion metrics belong to the same sample?",
         "method": "alignment inspection",
         "result_nodes": [], "result_edges": [],
         "evidence": [],
         "unknown": [{"item": "sample identity", "reason": "different papers; no shared sample evidence"}]},
    ]
    meta = {
        "status": "ok",
        "summary": {"objective": "self-test minimal graph",
                    "key_findings": ["two independent papers each use a distinct method"]},
        "uncertainty": [
            {"id": "u1", "type": "generic_term_only", "scope": "a1",
             "detail": "conversion is a shared generic metric; not the same sample",
             "resolution": "keep_separate"},
        ],
        "limitations": [
            {"id": "l1", "type": "cross_paper_numeric_synthesis",
             "detail": "cross-paper numeric comparison e3 is synthetic and flagged, not asserted as fact"},
        ],
        "pending_human": [],
    }
    wjsonl(os.path.join(d, "work", "nodes.jsonl"), [dict(x) for x in nodes])
    wjsonl(os.path.join(d, "work", "edges.jsonl"), edges)
    wjsonl(os.path.join(d, "work", "alignments.jsonl"), aligns)
    wjsonl(os.path.join(d, "work", "queries.jsonl"), queries)
    w(os.path.join(d, "work", "meta.json"), meta)
    result, report = C.run_pipeline(os.path.join(d, "input"),
                                    os.path.join(d, "output"),
                                    os.path.join(d, "work"))
    r = C.load_json(os.path.join(d, "output", "result.json"))
    assert r.get("status") == "ok", r.get("status")
    assert len(r["graph"]["nodes"]) == 6
    assert len(r["graph"]["edges"]) == 3
    assert len(report["errors"]) == 0, report["errors"]
    for artifact in ("graph.json", "graph.csv", "graph.graphml",
                     "evidence_cards.jsonl", "report.md", "result.json"):
        assert os.path.isfile(os.path.join(d, "output", artifact)), artifact
    return r


def scenario_bad_quote(base):
    d = os.path.join(base, "badquote")
    os.makedirs(os.path.join(d, "input"))
    os.makedirs(os.path.join(d, "output"))
    os.makedirs(os.path.join(d, "work"))
    w(os.path.join(d, "input", "case.json"), make_case())
    w(os.path.join(d, "input", "corpus-manifest.json"), make_manifest())
    primary, secondary = make_materials()
    w(os.path.join(d, "input", "primary-material.json"), primary)
    w(os.path.join(d, "input", "secondary-material.json"), secondary)
    nodes = [
        {"id": "n1", "type": "material", "name": "Co3O4",
         "source_id": "10.0001/primary", "paragraph_id": "p1",
         "quote": "this text is not in the paper",
         "evidence_strength": "direct", "speaker": "author_self"},
    ]
    wjsonl(os.path.join(d, "work", "nodes.jsonl"), nodes)
    result, report = C.run_pipeline(os.path.join(d, "input"),
                                    os.path.join(d, "output"),
                                    os.path.join(d, "work"))
    r = C.load_json(os.path.join(d, "output", "result.json"))
    assert r.get("status") == "partial", r.get("status")
    assert len(report["errors"]) >= 1
    return r


def main():
    base = tempfile.mkdtemp(prefix="lkg_selftest_")
    try:
        results = {
            "empty": scenario_empty(base),
            "no_paper": scenario_no_paper(base),
            "bad_json": scenario_bad_json(base),
            "good": scenario_good(base),
            "bad_quote": scenario_bad_quote(base),
        }
        print("selftest ok: 5/5 scenarios passed")
        for name, r in results.items():
            print(f"  - {name}: status={r.get('status')!r} "
                  f"nodes={len((r.get('graph') or {}).get('nodes') or [])} "
                  f"edges={len((r.get('graph') or {}).get('edges') or [])}")
        return 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
