#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the provenance-ledger literature graph Skill.

Generates its own temporary fixtures at runtime (no shipped test answers),
then exercises the three required degradation scenarios plus one minimal
happy path.  Exit code 0 means all checks passed.

Run from the Skill root:  python3 -B scripts/selftest.py
"""

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import main as M  # noqa: E402


def run(argv):
    try:
        code = M.main(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    return code


def make_dir(parent, name):
    d = os.path.join(parent, name)
    os.makedirs(d, exist_ok=True)
    return d


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def check(ok, msg):
    if not ok:
        raise AssertionError(msg)


def scenario_empty(tmp):
    inp = make_dir(tmp, "empty-in")
    out = make_dir(tmp, "empty-out")
    work = make_dir(tmp, "empty-work")
    check(run(["init", "--input", inp, "--output", out, "--work", work]) == 0,
          "empty: init exit 0")
    check(run(["assemble", "--input", inp, "--output", out, "--work", work]) == 0,
          "empty: assemble exit 0")
    r = read_json(os.path.join(out, "result.json"))
    check("case_id" in r and "status" in r, "empty: result has case_id+status")
    check(r["status"] in ("insufficient_evidence", "input_error"),
          "empty: status honest (%s)" % r["status"])
    return "empty input -> %s" % r["status"]


def scenario_bad_json(tmp):
    inp = make_dir(tmp, "bad-in")
    out = make_dir(tmp, "bad-out")
    work = make_dir(tmp, "bad-work")
    write(os.path.join(inp, "case.json"),
          json.dumps({"case_id": "c-bad",
                      "output_contract": {"graph": [], "queries": [], "summary": None}}))
    write(os.path.join(inp, "task.md"), "# task\n")
    # Valid material plus a corrupt ledger line.
    write(os.path.join(inp, "corpus-manifest.json"),
          json.dumps([{"doi": "doi:1", "title": "Primary", "authors": "A", "license": "CC-BY"}]))
    write(os.path.join(inp, "primary-material.json"),
          json.dumps({"paragraphs": [{"id": "p1", "text": "X-ray diffraction was used."}]}))
    write(os.path.join(work, "ledger.jsonl"),
          '{"op":"entity","id":"n1","type":"method","name":"X-ray diffraction","source_id":"doi:1","paragraph_id":"p1","quote":"X-ray diffraction was used."}\n'
          '{"op":"entity", broken json\n'
          '{"op":"entity","id":"n2","type":"material","name":"salt","source_id":"doi:1","paragraph_id":"p1","quote":"salt"}\n')
    check(run(["init", "--input", inp, "--output", out, "--work", work]) == 0,
          "badjson: init exit 0")
    check(run(["assemble", "--input", inp, "--output", out, "--work", work]) == 0,
          "badjson: assemble exit 0")
    r = read_json(os.path.join(out, "result.json"))
    check(len(r["validation"]["bad_jsonl_lines"]) == 1,
          "badjson: bad line recorded")
    check(r["status"] in ("partial", "ok"), "badjson: status (%s)" % r["status"])
    return "bad ledger line -> recorded, status=%s" % r["status"]


def scenario_missing_paper(tmp):
    inp = make_dir(tmp, "nopaper-in")
    out = make_dir(tmp, "nopaper-out")
    work = make_dir(tmp, "nopaper-work")
    write(os.path.join(inp, "case.json"),
          json.dumps({"case_id": "c-nopaper",
                      "output_contract": {"graph": [], "queries": [], "alignments": []}}))
    write(os.path.join(inp, "task.md"), "# task\n")
    check(run(["init", "--input", inp, "--output", out, "--work", work]) == 0,
          "nopaper: init exit 0")
    check(run(["assemble", "--input", inp, "--output", out, "--work", work]) == 0,
          "nopaper: assemble exit 0")
    r = read_json(os.path.join(out, "result.json"))
    check(r["status"] == "insufficient_evidence", "nopaper: status")
    check(isinstance(r.get("graph"), dict) and r["graph"]["nodes"] == [],
          "nopaper: empty graph")
    return "missing paper -> insufficient_evidence, empty graph"


def scenario_happy(tmp):
    inp = make_dir(tmp, "happy-in")
    out = make_dir(tmp, "happy-out")
    work = make_dir(tmp, "happy-work")
    p1 = "We used X-ray diffraction to characterize the perovskite film."
    p2 = "The device achieved a power conversion efficiency of 20.1 percent."
    s1 = "We compared perovskite with silicon tandem cells."
    s2 = "The perovskite tandem cell outperformed the single-junction silicon cell."
    write(os.path.join(inp, "case.json"),
          json.dumps({"case_id": "c-happy",
                      "output_contract": {"graph": [], "queries": [],
                                          "alignments": [], "summary": None}}))
    write(os.path.join(inp, "task.md"), "# task\n")
    write(os.path.join(inp, "corpus-manifest.json"),
          json.dumps([
              {"doi": "10.1000/primary", "title": "Primary paper",
               "authors": "A. Author", "license": "CC-BY"},
              {"doi": "10.1000/secondary", "title": "Secondary paper",
               "authors": "B. Author", "license": "CC-BY"},
          ]))
    write(os.path.join(inp, "primary-material.json"),
          json.dumps({"source_id": "10.1000/primary",
                      "paragraphs": [{"id": "p1", "text": p1},
                                     {"id": "p2", "text": p2}]}))
    write(os.path.join(inp, "secondary-material.json"),
          json.dumps({"source_id": "10.1000/secondary",
                      "paragraphs": [{"id": "s1", "text": s1},
                                     {"id": "s2", "text": s2}]}))
    lines = [
        {"op": "entity", "id": "n1", "type": "method", "name": "X-ray diffraction",
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "X-ray diffraction", "evidence_strength": "direct",
         "speaker": "author_self"},
        {"op": "entity", "id": "n2", "type": "material", "name": "perovskite film",
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "perovskite film", "evidence_strength": "direct",
         "speaker": "author_self"},
        {"op": "entity", "id": "n3", "type": "metric", "name": "power conversion efficiency",
         "source_id": "10.1000/primary", "paragraph_id": "p2",
         "quote": "power conversion efficiency", "evidence_strength": "direct",
         "speaker": "author_self"},
        {"op": "entity", "id": "n4", "type": "material", "name": "silicon cell",
         "source_id": "10.1000/secondary", "paragraph_id": "s1",
         "quote": "silicon tandem cells", "evidence_strength": "direct",
         "speaker": "author_self"},
        {"op": "relation", "id": "e1", "type": "uses", "source": "n1", "target": "n2",
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "We used X-ray diffraction to characterize the perovskite film.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"op": "relation", "id": "e2", "type": "outperforms", "source": "n2", "target": "n4",
         "source_id": "10.1000/secondary", "paragraph_id": "s2",
         "quote": "The perovskite tandem cell outperformed the single-junction silicon cell.",
         "evidence_strength": "direct", "speaker": "author_self"},
        {"op": "alignment", "id": "a1", "node_a": "n2", "node_b": "n4",
         "decision": "keep_separate",
         "basis": "different materials in different papers; generic term only",
         "note": "same family term does not imply same physical sample"},
        {"op": "query", "id": "q1", "question": "Which method was used on the perovskite film?",
         "method": "traverse uses edges out of the perovskite-film node",
         "result_node_ids": ["n1"], "result_edge_ids": ["e1"],
         "evidence": [{"source_id": "10.1000/primary", "paragraph_id": "p1",
                       "quote": "We used X-ray diffraction to characterize the perovskite film."}],
         "unknown": ""},
        {"op": "query", "id": "q2", "question": "What metric is reported for the device?",
         "method": "collect metric nodes reachable from the device context",
         "result_node_ids": ["n3"], "result_edge_ids": [],
         "evidence": [{"source_id": "10.1000/primary", "paragraph_id": "p2",
                       "quote": "power conversion efficiency"}],
         "unknown": ""},
        {"op": "query", "id": "q3", "question": "Is silicon merged with perovskite?",
         "method": "check alignment records",
         "result_node_ids": ["n2", "n4"], "result_edge_ids": [],
         "evidence": [{"source_id": "10.1000/secondary", "paragraph_id": "s1",
                       "quote": "silicon tandem cells"}],
         "unknown": ""},
        {"op": "meta", "id": "meta", "data": {
            "contract_values": {"summary": "Two papers linked with evidence."},
            "uncertainty": ["numeric value 20.1 percent belongs to primary paper only"],
            "limitations": ["no pixel data used"]}},
    ]
    with open(os.path.join(work, "ledger.jsonl"), "w", encoding="utf-8") as fh:
        for rec in lines:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    check(run(["init", "--input", inp, "--output", out, "--work", work]) == 0,
          "happy: init exit 0")
    check(run(["assemble", "--input", inp, "--output", out, "--work", work]) == 0,
          "happy: assemble exit 0")
    r = read_json(os.path.join(out, "result.json"))
    check(r["status"] == "ok", "happy: status ok, got %r" % r["status"])
    check(len(r["graph"]["nodes"]) == 4, "happy: 4 nodes")
    check(len(r["graph"]["edges"]) == 2, "happy: 2 edges")
    check(len(r["queries"]) >= 3, "happy: >=3 queries")
    check("summary" in r and r["summary"] == "Two papers linked with evidence.",
          "happy: summary present")
    for f in ("graph.json", "graph.graphml", "graph_nodes.csv", "graph_edges.csv",
              "evidence_cards.jsonl", "report.md"):
        check(os.path.isfile(os.path.join(out, f)), "happy: artifact %s" % f)
    # Determinism: second assemble changes only timestamps / change_log.
    check(run(["assemble", "--input", inp, "--output", out, "--work", work]) == 0,
          "happy: second assemble exit 0")
    r2 = read_json(os.path.join(out, "result.json"))
    check(r2["graph"] == r["graph"] and r2["alignments"] == r["alignments"]
          and r2["queries"] == r["queries"],
          "happy: deterministic graph content")
    return "happy path -> ok, 4 nodes, 2 edges, 3 queries, deterministic"


def main():
    tmp = tempfile.mkdtemp(prefix="kg-selftest-")
    results = []
    try:
        check(run(["--help"]) == 0, "help exit 0")
        results.append("--help exit 0")
        results.append(scenario_empty(tmp))
        results.append(scenario_bad_json(tmp))
        results.append(scenario_missing_paper(tmp))
        results.append(scenario_happy(tmp))
    except AssertionError as exc:
        print("SELFTEST FAIL: %s" % exc)
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("SELFTEST PASS")
    for r in results:
        print("  - %s" % r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
