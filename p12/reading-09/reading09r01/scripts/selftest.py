#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the literature-knowledge-graph Skill.

Runs the orchestrator (main.py) against temporary fixtures and verifies the
robustness contract: empty input, missing paper, bad JSONL and a synthetic
happy path must all finish with exit code 0 and leave a valid result.json.

The fixtures are generated at run time and are explicitly synthetic; they are
not prepared answers and are never shipped as formal case outputs.

Usage:  python3 -B scripts/selftest.py
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run_main(input_dir, output_dir, work_dir, cmd="finalize"):
    return subprocess.run(
        [sys.executable, "-B", MAIN, cmd,
         "--input", input_dir, "--output", output_dir, "--work", work_dir],
        capture_output=True, text=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def check_result(output_dir, expect_status=None):
    path = os.path.join(output_dir, "result.json")
    if not os.path.isfile(path):
        return False, "result.json missing"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
    except (OSError, ValueError) as exc:
        return False, "result.json unreadable: %s" % exc
    if not isinstance(obj, dict) or "status" not in obj or "case_id" not in obj:
        return False, "result.json lacks case_id/status"
    if expect_status and obj["status"] != expect_status:
        return False, "status=%r, expected %r" % (obj["status"], expect_status)
    return True, ""


def scenario_empty(tmp):
    d = os.path.join(tmp, "empty")
    inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                      os.path.join(d, "work"))
    os.makedirs(inp)
    cp = run_main(inp, out, work)
    ok, msg = check_result(out, "input_error")
    return cp.returncode == 0 and ok, "empty input: %s (exit=%d)" % (msg, cp.returncode)


def scenario_missing_paper(tmp):
    d = os.path.join(tmp, "missing")
    inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                      os.path.join(d, "work"))
    os.makedirs(inp)
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "selftest-missing",
        "output_contract": {"graph": None, "queries": None, "summary": None},
    }))
    cp = run_main(inp, out, work)
    ok, msg = check_result(out, "insufficient_evidence")
    return cp.returncode == 0 and ok, "missing paper: %s (exit=%d)" % (msg, cp.returncode)


def scenario_bad_jsonl(tmp):
    d = os.path.join(tmp, "badjson")
    inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                      os.path.join(d, "work"))
    os.makedirs(inp)
    os.makedirs(work)
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "selftest-badjson",
        "output_contract": {"graph": None, "alignments": None, "summary": None},
    }))
    write(os.path.join(inp, "material.json"), json.dumps([
        {"source_id": "10.0/selftest", "paragraph_id": "p1",
         "text": "X-ray diffraction was used."},
    ]))
    write(os.path.join(work, "nodes.jsonl"),
          '{"id":"n1","type":"method","name":"X-ray diffraction",'
          '"source_id":"10.0/selftest","paragraph_id":"p1","quote":"X-ray diffraction was used."}\n'
          '{this line is not valid json}\n')
    cp = run_main(inp, out, work)
    ok, msg = check_result(out, "partial")
    return cp.returncode == 0 and ok, "bad JSONL: %s (exit=%d)" % (msg, cp.returncode)


def scenario_happy(tmp):
    d = os.path.join(tmp, "happy")
    inp, out, work = (os.path.join(d, "input"), os.path.join(d, "output"),
                      os.path.join(d, "work"))
    os.makedirs(inp)
    os.makedirs(work)
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "selftest-happy",
        "output_contract": {"graph": None, "alignments": None, "queries": None,
                            "evidence_map": None, "summary": None},
    }))
    write(os.path.join(inp, "corpus-manifest.json"), json.dumps({
        "sources": [
            {"source_id": "10.0/one", "title": "Paper One", "authors": ["A. One"],
             "license": "CC-BY", "hash": "h1"},
            {"source_id": "10.0/two", "title": "Paper Two", "authors": ["B. Two"],
             "license": "CC-BY", "hash": "h2"},
        ],
    }))
    write(os.path.join(inp, "primary-material.json"), json.dumps({
        "source_id": "10.0/one", "title": "Paper One",
        "paragraphs": [
            {"paragraph_id": "p1", "text": "We synthesized catalyst C1 via sol-gel."},
            {"paragraph_id": "p2", "text": "C1 achieved 92 percent yield."},
        ],
    }))
    write(os.path.join(inp, "secondary-material.json"), json.dumps({
        "source_id": "10.0/two", "title": "Paper Two",
        "paragraphs": [
            {"paragraph_id": "p1", "text": "Catalyst C-1 was prepared by sol-gel route."},
        ],
    }))
    write(os.path.join(work, "nodes.jsonl"), "\n".join([
        json.dumps({"id": "n1", "type": "material", "name": "catalyst C1",
                    "surface": ["C1"], "source_id": "10.0/one", "paragraph_id": "p1",
                    "quote": "catalyst C1 via sol-gel", "speaker": "author_self",
                    "evidence_strength": "direct"}),
        json.dumps({"id": "n2", "type": "method", "name": "sol-gel",
                    "source_id": "10.0/one", "paragraph_id": "p1",
                    "quote": "sol-gel", "speaker": "author_self",
                    "evidence_strength": "direct"}),
        json.dumps({"id": "n3", "type": "metric", "name": "yield",
                    "source_id": "10.0/one", "paragraph_id": "p2",
                    "quote": "92 percent yield", "speaker": "author_self",
                    "evidence_strength": "direct"}),
        json.dumps({"id": "n4", "type": "material", "name": "Catalyst C-1",
                    "surface": ["C-1"], "source_id": "10.0/two", "paragraph_id": "p1",
                    "quote": "Catalyst C-1 was prepared by sol-gel route",
                    "speaker": "author_self", "evidence_strength": "direct"}),
        json.dumps({"id": "n5", "type": "method", "name": "sol-gel route",
                    "source_id": "10.0/two", "paragraph_id": "p1",
                    "quote": "sol-gel route", "speaker": "author_self",
                    "evidence_strength": "direct"}),
    ]))
    write(os.path.join(work, "edges.jsonl"), "\n".join([
        json.dumps({"id": "e1", "source": "n1", "target": "n2", "relation": "uses",
                    "source_id": "10.0/one", "paragraph_id": "p1",
                    "quote": "catalyst C1 via sol-gel", "speaker": "author_self",
                    "evidence_strength": "direct"}),
        json.dumps({"id": "e2", "source": "n4", "target": "n5", "relation": "uses",
                    "source_id": "10.0/two", "paragraph_id": "p1",
                    "quote": "Catalyst C-1 was prepared by sol-gel route",
                    "speaker": "author_self", "evidence_strength": "direct"}),
    ]))
    write(os.path.join(work, "alignments.jsonl"), json.dumps({
        "id": "a1", "node_a": "n2", "node_b": "n5", "decision": "merge",
        "basis": "same method name 'sol-gel' with explicit route equivalence",
        "evidence": [{"source_id": "10.0/one", "paragraph_id": "p1",
                      "quote": "sol-gel"},
                     {"source_id": "10.0/two", "paragraph_id": "p1",
                      "quote": "sol-gel route"}],
    }) + "\n")
    write(os.path.join(work, "queries.jsonl"), json.dumps({
        "id": "q1", "question": "Which catalyst is prepared by sol-gel?",
        "method": "edge traversal over uses relations",
        "result_node_ids": ["n1", "n4"], "result_edge_ids": ["e1", "e2"],
        "evidence": [{"source_id": "10.0/one", "paragraph_id": "p1",
                      "quote": "catalyst C1 via sol-gel"}],
        "unknown": ["whether C1 and C-1 are the same physical sample"],
    }) + "\n")
    write(os.path.join(work, "meta.json"), json.dumps({
        "summary": "Synthetic self-test: two papers, one shared method, cross-paper merge.",
        "uncertainty": ["C1 vs C-1 sample identity unknown"],
        "limitations": ["synthetic fixture only"],
    }))
    cp = run_main(inp, out, work)
    if cp.returncode != 0:
        return False, "happy path exit=%d stderr=%s" % (cp.returncode, cp.stderr[:200])
    ok, msg = check_result(out, "ok")
    if not ok:
        return False, "happy path: %s" % msg
    with open(os.path.join(out, "result.json"), "r", encoding="utf-8") as fh:
        r = json.load(fh)
    if len(r["graph"]["nodes"]) != 5 or len(r["graph"]["edges"]) != 2:
        return False, "happy path: unexpected graph size"
    if r["evidence_map"]["entries"][0]["locators"][0].get("char_offset") is None:
        return False, "happy path: evidence_map missing resolved char_offset"
    return True, "happy path: ok (nodes=%d edges=%d evidence=%d)" % (
        len(r["graph"]["nodes"]), len(r["graph"]["edges"]),
        len(r["evidence_map"]["entries"]))


def main():
    tmp = tempfile.mkdtemp(prefix="skill-selftest-")
    scenarios = [
        ("empty input", scenario_empty),
        ("missing paper", scenario_missing_paper),
        ("bad JSONL", scenario_bad_jsonl),
        ("synthetic happy path", scenario_happy),
    ]
    failures = 0
    print("selftest (synthetic fixtures, temp=%s)" % tmp)
    for name, fn in scenarios:
        try:
            ok, msg = fn(tmp)
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, "exception: %r" % exc
        print("  [%s] %s — %s" % ("PASS" if ok else "FAIL", name, msg))
        if not ok:
            failures += 1
    print("selftest done: %d/%d passed" % (len(scenarios) - failures, len(scenarios)))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
