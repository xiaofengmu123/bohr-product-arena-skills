#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the literature-knowledge-graph Skill.

Runs entirely on locally constructed fixtures under a temporary directory. It
never reads /input or writes /app/output, and it produces no formal-case
artifacts. Standard library only.

Checks
------
1. `--help` exits 0.
2. init + assemble twice on identical fixtures -> byte-identical outputs.
3. Empty input directory -> exit 0 and valid result.json (input_error).
4. Case present but no material -> insufficient_evidence.
5. Bad JSONL line -> partial + bad_jsonl_lines recorded.
"""

import csv
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as CI  # noqa: E402
import main as M  # noqa: E402


def write(path, obj):
    CI.ensure_dir(os.path.dirname(path))
    if isinstance(obj, str):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(obj)
    else:
        CI.write_json(path, obj)


def make_case(root, with_materials=True, with_case=True):
    in_dir = os.path.join(root, "input")
    work_dir = os.path.join(root, "work")
    CI.ensure_dir(in_dir)
    CI.ensure_dir(work_dir)
    if with_case:
        write(os.path.join(in_dir, "case.json"), {
            "case_id": "selftest-case",
            "output_contract": ["graph", "queries", "alignments", "summary"],
        })
    write(os.path.join(in_dir, "task.md"), "# selftest task\n")
    if with_materials:
        write(os.path.join(in_dir, "corpus-manifest.json"), {
            "sources": [
                {"source_id": "10.1000/primary", "title": "Primary Paper",
                 "authors": ["A. Author"], "license": "CC-BY", "hash": "abc"},
                {"source_id": "10.2000/secondary", "title": "Secondary Paper",
                 "authors": ["B. Author"], "license": "CC-BY", "hash": "def"},
            ],
        })
        write(os.path.join(in_dir, "primary-material.json"), {
            "source_id": "10.1000/primary", "title": "Primary Paper",
            "paragraphs": [
                {"paragraph_id": "p1", "text": "We used X-ray diffraction (XRD) to characterize the perovskite films."},
                {"paragraph_id": "p2", "text": "Our model outperforms the baseline on CIFAR-10."},
                {"paragraph_id": "p3", "text": "The author reports that the annealed sample improves stability."},
            ],
        })
        write(os.path.join(in_dir, "secondary-material.json"), {
            "source_id": "10.2000/secondary", "title": "Secondary Paper",
            "paragraphs": [
                {"paragraph_id": "s1", "text": "We compare our method with XRD-based characterization."},
                {"paragraph_id": "s2", "text": "The results support the earlier claim but use a different dataset."},
            ],
        })
        write(os.path.join(in_dir, "material.json"), {
            "index": [
                {"source_id": "10.1000/primary", "paragraph_id": "p1",
                 "text": "We used X-ray diffraction (XRD) to characterize the perovskite films."},
                {"source_id": "10.1000/primary", "paragraph_id": "p2",
                 "text": "Our model outperforms the baseline on CIFAR-10."},
                {"source_id": "10.2000/secondary", "paragraph_id": "s1",
                 "text": "We compare our method with XRD-based characterization."},
            ],
        })
        write(os.path.join(in_dir, "secondary-publisher.xml"),
              "<article><body><p id=\"s1\">We compare our method with XRD-based characterization.</p></body></article>\n")
    return in_dir, work_dir


def make_drafts(work_dir):
    nodes = [
        {"id": "n1", "type": "method", "name": "X-ray diffraction", "surface": ["XRD"],
         "source_id": "10.1000/primary", "paragraph_id": "p1",
         "quote": "We used X-ray diffraction (XRD) to characterize the perovskite films.",
         "evidence_strength": "direct", "speaker": "author_self", "note": ""},
        {"id": "n2", "type": "metric", "name": "CIFAR-10", "surface": [],
         "source_id": "10.1000/primary", "paragraph_id": "p2",
         "quote": "outperforms the baseline on CIFAR-10",
         "evidence_strength": "direct", "speaker": "author_self", "note": ""},
        {"id": "n3", "type": "method", "name": "XRD-based characterization", "surface": [],
         "source_id": "10.2000/secondary", "paragraph_id": "s1",
         "quote": "XRD-based characterization",
         "evidence_strength": "direct", "speaker": "author_self", "note": ""},
    ]
    edges = [
        {"id": "e1", "source": "n1", "target": "n3", "relation": "compares",
         "source_id": "10.2000/secondary", "paragraph_id": "s1",
         "quote": "We compare our method with XRD-based characterization.",
         "evidence_strength": "direct", "speaker": "author_self",
         "condition": "cross-paper comparison", "note": ""},
    ]
    alignments = [
        {"id": "a1", "node_a": "n1", "node_b": "n3", "decision": "keep_separate",
         "basis": "generic method term, no shared identifier or explicit equivalence",
         "evidence": [
             {"source_id": "10.1000/primary", "paragraph_id": "p1",
              "quote": "We used X-ray diffraction (XRD) to characterize the perovskite films."},
             {"source_id": "10.2000/secondary", "paragraph_id": "s1",
              "quote": "We compare our method with XRD-based characterization."},
         ], "note": ""},
    ]
    queries = [
        {"id": "q1", "question": "Which nodes belong to the primary source?",
         "method": "node_filter",
         "result_nodes": ["n1", "n2"], "result_edges": [],
         "evidence": [{"source_id": "10.1000/primary", "paragraph_id": "p1",
                       "quote": "We used X-ray diffraction (XRD) to characterize the perovskite films."}],
         "unknown": []},
        {"id": "q2", "question": "Which nodes are connected to n1?",
         "method": "neighbor_traversal",
         "result_nodes": ["n1", "n3"], "result_edges": ["e1"],
         "evidence": [{"source_id": "10.2000/secondary", "paragraph_id": "s1",
                       "quote": "We compare our method with XRD-based characterization."}],
         "unknown": []},
        {"id": "q3", "question": "Are there conclusion-type entities?",
         "method": "type_lookup",
         "result_nodes": [], "result_edges": [],
         "evidence": [], "unknown": ["no conclusion-type entities in fixture"]},
    ]
    meta = {
        "case_id": "selftest-case", "status": "ok",
        "summary": "selftest fixture: two-source graph with evidence binding",
        "uncertainty": [], "limitations": [], "pending_human": [], "sources": [],
        "change_log": [{"seq": 0, "event": "init", "note": "skeleton"},
                       {"seq": 1, "event": "drafted", "note": "fixture drafts"}],
        "contract": {"summary": "selftest fixture: two-source graph with evidence binding"},
    }
    CI.write_jsonl(os.path.join(work_dir, "nodes.jsonl"), nodes)
    CI.write_jsonl(os.path.join(work_dir, "edges.jsonl"), edges)
    CI.write_jsonl(os.path.join(work_dir, "alignments.jsonl"), alignments)
    CI.write_jsonl(os.path.join(work_dir, "queries.jsonl"), queries)
    CI.write_json(os.path.join(work_dir, "meta.json"), meta)


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def dir_snapshot(out_dir, names):
    snap = {}
    for n in names:
        p = os.path.join(out_dir, n)
        snap[n] = read_bytes(p) if os.path.isfile(p) else None
    return snap


def valid_result(out_dir):
    r = CI.load_json(os.path.join(out_dir, "result.json"))
    return isinstance(r, dict) and "status" in r and "case_id" in r


def run(argv):
    try:
        code = M.main(argv)
        return code if code is not None else 0
    except SystemExit as exc:
        return exc.code if exc.code is not None else 0


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                           (" -- " + detail) if detail else ""))


def main():
    print("selftest: literature-knowledge-graph Skill")
    root = tempfile.mkdtemp(prefix="litkg-selftest-")
    try:
        # 1) --help
        code = run(["--help"])
        check("help exits 0", code == 0, "exit=%s" % code)

        # 2) determinism
        in_dir, work_dir = make_case(root)
        out1 = os.path.join(root, "out1")
        out2 = os.path.join(root, "out2")
        CI.ensure_dir(out1)
        CI.ensure_dir(out2)
        run(["init", "--input", in_dir, "--output", out1, "--work", work_dir])
        make_drafts(work_dir)
        c1 = run(["assemble", "--input", in_dir, "--output", out1, "--work", work_dir])
        c2 = run(["assemble", "--input", in_dir, "--output", out2, "--work", work_dir])
        names = ["result.json", "graph.json", "graph.csv", "graph.graphml",
                 "evidence_cards.jsonl", "report.md"]
        snap1 = dir_snapshot(out1, names)
        snap2 = dir_snapshot(out2, names)
        identical = all(snap1[n] is not None and snap1[n] == snap2[n] for n in names)
        check("assemble exits 0", c1 == 0 and c2 == 0, "c1=%s c2=%s" % (c1, c2))
        check("byte-identical outputs across two assemble runs", identical)

        r = CI.load_json(os.path.join(out1, "result.json"))
        check("result has status/case_id", valid_result(out1))
        check("validation deterministic + build_hash",
              r.get("validation", {}).get("deterministic") is True
              and bool(r.get("validation", {}).get("build_hash")))
        check("graph nodes/edges non-empty",
              len(r.get("graph", {}).get("nodes", [])) == 3
              and len(r.get("graph", {}).get("edges", [])) == 1)
        check("three queries and one alignment",
              len(r.get("queries", [])) == 3 and len(r.get("alignments", [])) == 1)
        check("zero validation errors", len(r.get("validation", {}).get("errors", [])) == 0)

        graphml_ok = True
        try:
            ET.parse(os.path.join(out1, "graph.graphml"))
        except Exception as exc:
            graphml_ok = False
        check("graph.graphml is parseable XML", graphml_ok)
        csv_ok = False
        try:
            with open(os.path.join(out1, "graph.csv"), encoding="utf-8", newline="") as fh:
                rows = list(csv.reader(fh))
            csv_ok = len(rows) >= 5 and all(len(row) == 9 for row in rows)
        except Exception:
            csv_ok = False
        check("graph.csv opens with 9 columns and header+rows", csv_ok)

        # 3) empty input directory
        empty_root = os.path.join(root, "empty")
        empty_in = os.path.join(empty_root, "input")
        empty_work = os.path.join(empty_root, "work")
        empty_out = os.path.join(empty_root, "out")
        CI.ensure_dir(empty_in)
        c = run(["init", "--input", empty_in, "--output", empty_out, "--work", empty_work])
        c2 = run(["assemble", "--input", empty_in, "--output", empty_out, "--work", empty_work])
        re_ = CI.load_json(os.path.join(empty_out, "result.json"))
        check("empty input exits 0 and valid result", c == 0 and c2 == 0 and valid_result(empty_out),
              "status=%s" % (re_.get("status") if re_ else None))

        # 4) case present, no material
        nc_root = os.path.join(root, "nocase-material")
        nc_in, nc_work = make_case(nc_root, with_materials=False, with_case=True)
        nc_out = os.path.join(nc_root, "out")
        CI.ensure_dir(nc_out)
        run(["init", "--input", nc_in, "--output", nc_out, "--work", nc_work])
        c = run(["assemble", "--input", nc_in, "--output", nc_out, "--work", nc_work])
        r4 = CI.load_json(os.path.join(nc_out, "result.json"))
        check("missing material -> insufficient_evidence",
              c == 0 and r4.get("status") == "insufficient_evidence",
              "status=%s" % (r4.get("status") if r4 else None))

        # 5) bad JSONL line
        bj_root = os.path.join(root, "badjson")
        bj_in, bj_work = make_case(bj_root)
        bj_out = os.path.join(bj_root, "out")
        CI.ensure_dir(bj_out)
        run(["init", "--input", bj_in, "--output", bj_out, "--work", bj_work])
        make_drafts(bj_work)
        with open(os.path.join(bj_work, "nodes.jsonl"), "a", encoding="utf-8") as fh:
            fh.write("{this is not valid json}\n")
        c = run(["assemble", "--input", bj_in, "--output", bj_out, "--work", bj_work])
        r5 = CI.load_json(os.path.join(bj_out, "result.json"))
        check("bad JSONL -> partial + bad_jsonl_lines recorded",
              c == 0 and r5.get("status") == "partial"
              and len(r5.get("validation", {}).get("bad_jsonl_lines", [])) >= 1,
              "status=%s bad=%d" % (r5.get("status"),
                                    len(r5.get("validation", {}).get("bad_jsonl_lines", []))))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    failed = [x for x in RESULTS if not x[1]]
    print("selftest summary: %d passed, %d failed" % (len(RESULTS) - len(failed), len(failed)))
    for name, ok, detail in RESULTS:
        if not ok:
            print("  FAILED: %s %s" % (name, detail))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
