#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the ``evidence-bound-literature-graph`` Skill.

Builds synthetic inputs in a temporary directory and exercises the full
command surface in-process (no external tools, standard library only):

  * ``--help`` exits 0
  * empty input dir          -> exit 0 + valid result.json (insufficient_evidence)
  * case without drafts      -> exit 0 + valid result.json (insufficient_evidence)
  * case with valid drafts   -> exit 0 + status ok + quote check passes
  * case with a bad JSONL    -> exit 0 + status partial + bad line recorded
  * repeated assemble        -> identical graph content (deterministic)

Exit code 0 means every assertion passed; 1 means at least one failed.
The synthetic data is illustrative only and is never shipped as a case answer.
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import main  # noqa: E402

FAILURES = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print("[%s] %s%s" % (status, name, ("  " + detail) if detail else ""))
    if not condition:
        FAILURES.append(name)


def run(args_list):
    return main.main(args_list)


def write(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        if isinstance(obj, str):
            fh.write(obj)
        else:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")


def make_case(input_dir):
    """A two-paper synthetic case; quotes below occur verbatim in the material."""
    write(os.path.join(input_dir, "case.json"), {
        "case_id": "selftest-case-0001",
        "output_contract": {
            "graph": {"type": "object"},
            "queries": {"type": "array"},
            "alignments": {"type": "array"},
            "summary": {"type": "string"},
        },
    })
    write(os.path.join(input_dir, "task.md"),
          "# synthetic task\n\nBuild an evidence-bound graph from two papers.\n")
    write(os.path.join(input_dir, "corpus-manifest.json"), {
        "papers": [
            {"doi": "10.0000/primary", "title": "Primary paper"},
            {"doi": "10.0000/secondary", "title": "Secondary paper"},
        ],
    })
    write(os.path.join(input_dir, "primary-material.json"), {
        "source_id": "10.0000/primary",
        "paragraphs": [
            {"id": "p1", "text": "We measured thermal conductivity of graphene."},
            {"id": "p2", "text": "The method used was Raman spectroscopy."},
        ],
    })
    write(os.path.join(input_dir, "secondary-material.json"), {
        "source_id": "10.0000/secondary",
        "paragraphs": [
            {"id": "s1", "text": "Graphene outperformed copper in thermal transport."},
        ],
    })


def make_drafts(work_dir):
    write(os.path.join(work_dir, "nodes.jsonl"),
          json.dumps({"id": "n1", "type": "material", "name": "graphene",
                      "source_id": "10.0000/primary", "paragraph_id": "p1",
                      "quote": "thermal conductivity of graphene",
                      "evidence_strength": "direct", "speaker": "author_self"})
          + "\n"
          + json.dumps({"id": "n2", "type": "method", "name": "Raman spectroscopy",
                        "source_id": "10.0000/primary", "paragraph_id": "p2",
                        "quote": "Raman spectroscopy",
                        "evidence_strength": "direct", "speaker": "author_self"})
          + "\n")
    write(os.path.join(work_dir, "edges.jsonl"),
          json.dumps({"id": "e1", "source": "n1", "target": "n2",
                      "relation": "uses", "source_id": "10.0000/primary",
                      "paragraph_id": "p2", "quote": "Raman spectroscopy",
                      "evidence_strength": "direct", "speaker": "author_self"})
          + "\n")
    write(os.path.join(work_dir, "alignments.jsonl"),
          json.dumps({"id": "a1", "entity_a": "n1", "entity_b": "graphene",
                      "decision": "keep_separate", "basis": "same generic term, no shared identifier"})
          + "\n")
    write(os.path.join(work_dir, "queries.jsonl"),
          json.dumps({"id": "q1", "question": "Which methods were used on graphene?",
                      "method": "match nodes linked to graphene",
                      "result_subgraph": ["n1", "n2", "e1"],
                      "evidence": ["p1", "p2"], "unknown": []})
          + "\n"
          + json.dumps({"id": "q2", "question": "Any comparison between graphene and copper?",
                        "method": "search edges with relation compares/outperforms",
                        "result_subgraph": [], "evidence": [], "unknown": ["no edge found"]})
          + "\n"
          + json.dumps({"id": "q3", "question": "List all source ids.",
                        "method": "scan nodes", "result_subgraph": ["n1", "n2"],
                        "evidence": ["p1"], "unknown": []})
          + "\n")
    write(os.path.join(work_dir, "meta.json"), {
        "summary": "Synthetic two-paper graph used only for self-test.",
        "uncertainty": ["secondary paper contribution not fully mapped"],
        "pending_human": [],
        "limitations": ["synthetic data, not a formal case"],
    })


def read_result(output_dir):
    with open(os.path.join(output_dir, "result.json"), encoding="utf-8") as fh:
        return json.load(fh)


def main_selftest():
    print("== evidence-bound-literature-graph selftest ==")
    tmp = tempfile.mkdtemp(prefix="evlg-selftest-")

    # 1) --help
    rc = run(["--help"])
    check("main.py --help exits 0", rc == 0, "rc=%d" % rc)

    # 2) empty input dir
    empty_in = os.path.join(tmp, "empty")
    empty_out = os.path.join(tmp, "empty-out")
    empty_work = os.path.join(tmp, "empty-work")
    os.makedirs(empty_in)
    rc = run(["init", "--input", empty_in, "--output", empty_out,
              "--work", empty_work])
    rc2 = run(["assemble", "--input", empty_in, "--output", empty_out,
               "--work", empty_work])
    res = read_result(empty_out)
    check("empty input: init+assemble exit 0", rc == 0 and rc2 == 0,
          "rc=%d,%d" % (rc, rc2))
    check("empty input: valid result.json with case_id key",
          "case_id" in res and "status" in res,
          "status=%r" % res.get("status"))
    check("empty input: status is insufficient_evidence or input_error",
          res.get("status") in ("insufficient_evidence", "input_error"),
          "status=%r" % res.get("status"))

    # 3) case without drafts
    no_draft_in = os.path.join(tmp, "no-draft")
    no_draft_out = os.path.join(tmp, "no-draft-out")
    no_draft_work = os.path.join(tmp, "no-draft-work")
    os.makedirs(no_draft_in)
    make_case(no_draft_in)
    run(["init", "--input", no_draft_in, "--output", no_draft_out,
         "--work", no_draft_work])
    rc = run(["assemble", "--input", no_draft_in, "--output", no_draft_out,
              "--work", no_draft_work])
    res = read_result(no_draft_out)
    check("no-draft: assemble exits 0", rc == 0, "rc=%d" % rc)
    check("no-draft: contract fields all present",
          all(k in res for k in ("graph", "queries", "alignments", "summary")),
          "keys=%s" % sorted(res.keys()))
    check("no-draft: status insufficient_evidence",
          res.get("status") == "insufficient_evidence", "status=%r" % res.get("status"))

    # 4) valid drafts -> ok
    ok_in = os.path.join(tmp, "ok")
    ok_out = os.path.join(tmp, "ok-out")
    ok_work = os.path.join(tmp, "ok-work")
    os.makedirs(ok_in)
    make_case(ok_in)
    run(["init", "--input", ok_in, "--output", ok_out, "--work", ok_work])
    make_drafts(ok_work)
    rc = run(["assemble", "--input", ok_in, "--output", ok_out,
              "--work", ok_work])
    res = read_result(ok_out)
    check("valid drafts: assemble exits 0", rc == 0, "rc=%d" % rc)
    check("valid drafts: status ok", res.get("status") == "ok",
          "status=%r" % res.get("status"))
    check("valid drafts: no validation errors", not res["validation"]["errors"],
          "errors=%s" % res["validation"]["errors"])
    check("valid drafts: graph has 2 nodes and 1 edge",
          len(res["graph"]["nodes"]) == 2 and len(res["graph"]["edges"]) == 1,
          "nodes=%d edges=%d" % (len(res["graph"]["nodes"]),
                                 len(res["graph"]["edges"])))
    check("valid drafts: 3 queries", len(res["queries"]) == 3,
          "queries=%d" % len(res["queries"]))
    graph_json = json.load(open(os.path.join(ok_out, "graph.json"), encoding="utf-8"))
    check("valid drafts: graph.json parses", "nodes" in graph_json and "edges" in graph_json)
    import xml.etree.ElementTree as ET
    try:
        ET.parse(os.path.join(ok_out, "graph.graphml"))
        check("valid drafts: graph.graphml parses", True)
    except Exception as exc:
        check("valid drafts: graph.graphml parses", False, str(exc))

    # 5) bad JSONL line -> partial, line recorded
    bad_work = os.path.join(tmp, "bad-work")
    bad_out = os.path.join(tmp, "bad-out")
    bad_in = os.path.join(tmp, "bad")
    os.makedirs(bad_work)
    os.makedirs(bad_in)
    make_case(bad_in)
    run(["init", "--input", bad_in, "--output", bad_out, "--work", bad_work])
    with open(os.path.join(bad_work, "nodes.jsonl"), "w", encoding="utf-8") as fh:
        fh.write('{"id": "n1", "type": "material", "name": "x", "source_id": "10.0000/primary", "paragraph_id": "p1", "quote": "thermal conductivity of graphene"}\n')
        fh.write('{this is not valid json}\n')
    rc = run(["assemble", "--input", bad_in, "--output", bad_out,
              "--work", bad_work])
    res = read_result(bad_out)
    check("bad JSONL: assemble exits 0", rc == 0, "rc=%d" % rc)
    check("bad JSONL: status partial", res.get("status") == "partial",
          "status=%r" % res.get("status"))
    check("bad JSONL: bad line recorded",
          len(res["validation"].get("bad_jsonl_lines", [])) >= 1,
          "bad=%s" % res["validation"].get("bad_jsonl_lines"))

    # 6) determinism: assemble twice, graph content identical
    first = json.load(open(os.path.join(ok_out, "graph.json"), encoding="utf-8"))
    run(["assemble", "--input", ok_in, "--output", ok_out, "--work", ok_work])
    second = json.load(open(os.path.join(ok_out, "graph.json"), encoding="utf-8"))
    check("repeated assemble: graph content deterministic",
          first == second, "bytes-equal=%s" % (json.dumps(first, sort_keys=True)
                                               == json.dumps(second, sort_keys=True)))

    print("")
    print("selftest result: %d/%d groups ok, %d failure(s)"
          % (6 - (1 if FAILURES else 0), 6, len(FAILURES)))
    print("failed checks: %s" % (", ".join(FAILURES) if FAILURES else "none"))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main_selftest())
