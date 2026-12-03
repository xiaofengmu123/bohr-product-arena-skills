#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — smoke tests for the bounded deep-research skill.

Runs the CLI against three scenarios (empty input, bad JSON, normal input)
inside a temporary directory and asserts that every run exits 0 and leaves a
parsable result.json. Exit code 0 on success, 1 on any failure.
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

BAD_JSON_CASE = '{"case_id": "c1", "output_contract": {"notes": {"type": "array"}, '
GOOD_CASE = json.dumps({
    "case_id": "case-selftest",
    "output_contract": {
        "title": {"type": "string"},
        "keywords": {"type": "array"},
        "appendix": {"type": "object"},
    },
}, ensure_ascii=False)


def run(cwd, *args):
    proc = subprocess.run(
        [sys.executable, "-B", MAIN, *args],
        cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, proc.stdout, proc.stderr


def load(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def scenario_empty(tmp):
    inp = os.path.join(tmp, "in_empty")
    os.makedirs(inp)
    out = os.path.join(tmp, "out_empty")
    work = os.path.join(tmp, "work_empty")
    os.makedirs(out)
    os.makedirs(work)
    rc, _, err = run(tmp, "skeleton", "--input", inp, "--output", out, "--work", work)
    assert rc == 0, "skeleton exit %d: %s" % (rc, err)
    res = load(os.path.join(out, "result.json"))
    assert res["status"] == "insufficient_evidence", res["status"]
    assert res["limitations"], "empty input must record a limitation"
    rc, _, err = run(tmp, "finalize", "--input", inp, "--output", out, "--work", work)
    assert rc == 0, "finalize exit %d: %s" % (rc, err)
    rc, stdout, _ = run(tmp, "selfcheck", "--input", inp, "--output", out, "--work", work)
    assert rc == 0, "selfcheck exit %d" % rc
    assert os.path.isfile(os.path.join(out, "report.md"))
    assert os.path.isfile(os.path.join(out, "evidence_map.json"))
    assert os.path.isfile(os.path.join(out, "selfcheck.md"))
    return res["status"]


def scenario_bad_json(tmp):
    inp = os.path.join(tmp, "in_bad")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        fh.write(BAD_JSON_CASE)  # truncated, invalid JSON
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# broken input\n")
    out = os.path.join(tmp, "out_bad")
    work = os.path.join(tmp, "work_bad")
    os.makedirs(out)
    os.makedirs(work)
    rc, _, err = run(tmp, "skeleton", "--input", inp, "--output", out, "--work", work)
    assert rc == 0, "skeleton exit %d: %s" % (rc, err)
    res = load(os.path.join(out, "result.json"))
    assert res["status"] == "input_error", res["status"]
    assert res["errors"] or res["degradations"], "bad JSON must be recorded"
    return res["status"]


def scenario_normal(tmp):
    inp = os.path.join(tmp, "in_ok")
    os.makedirs(inp)
    os.makedirs(os.path.join(inp, "materials"))
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        fh.write(GOOD_CASE)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# Question\n\nDoes treatment A reduce outcome X?\n")
    with open(os.path.join(inp, "materials", "paper.txt"), "w", encoding="utf-8") as fh:
        fh.write("Abstract: treatment A reduced outcome X by 30 percent in a trial.\n")
    out = os.path.join(tmp, "out_ok")
    work = os.path.join(tmp, "work_ok")
    os.makedirs(out)
    os.makedirs(work)

    rc, _, err = run(tmp, "skeleton", "--input", inp, "--output", out, "--work", work)
    assert rc == 0, "skeleton exit %d: %s" % (rc, err)
    res = load(os.path.join(out, "result.json"))
    assert res["status"] == "partial", res["status"]
    assert "title" in res and res["title"] is None, "contract field title must be pre-filled"
    assert "keywords" in res and res["keywords"] == [], "contract field keywords must be pre-filled"

    cards = os.path.join(work, "evidence_cards.jsonl")
    with open(cards, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "id": "E1", "subquestion": "SQ1", "source": "materials/paper.txt",
            "locator": {"unit_type": "para", "unit_id": "p1"},
            "quote": "treatment A reduced outcome X by 30 percent",
            "claim": "A reduces X by 30%", "judgment": "supports",
            "reason": "verbatim in abstract", "conclusion_ids": ["C1"],
        }, ensure_ascii=False) + "\n")
    rc, _, err = run(tmp, "ingest-cards", "--input", inp, "--output", out,
                     "--work", work, "--cards", cards)
    assert rc == 0, "ingest-cards exit %d: %s" % (rc, err)

    payload = os.path.join(work, "payload.json")
    with open(payload, "w", encoding="utf-8") as fh:
        json.dump({
            "research_product": {
                "type": "synthesis", "question": "Does treatment A reduce outcome X?",
                "summary": "A reduced X by 30% in the provided trial abstract.",
                "conclusions": [{
                    "id": "C1", "text": "Treatment A reduced outcome X by 30% in the abstract.",
                    "evidence_ids": ["E1"], "strength": "established",
                }],
            },
            "uncertainty": {
                "gaps": [{
                    "id": "G1", "subquestion": "SQ1", "gap_type": "evidence_gap",
                    "description": "no full-text effect size, confidence interval, or comparator arm",
                    "needed_for": "estimating effect precision",
                }],
            },
        }, fh, ensure_ascii=False, indent=2)
    rc, _, err = run(tmp, "merge", "--input", inp, "--output", out,
                     "--work", work, "--payload", payload)
    assert rc == 0, "merge exit %d: %s" % (rc, err)

    rc, _, err = run(tmp, "finalize", "--input", inp, "--output", out, "--work", work)
    assert rc == 0, "finalize exit %d: %s" % (rc, err)
    rc, stdout, _ = run(tmp, "selfcheck", "--input", inp, "--output", out, "--work", work)
    assert rc == 0, "selfcheck exit %d" % rc
    assert "PASS" in stdout, "selfcheck should PASS: %s" % stdout
    emap = load(os.path.join(out, "evidence_map.json"))
    assert emap["quote_integrity"]["verified"] == 1, emap["quote_integrity"]
    return "ok"


def main():
    tmp = tempfile.mkdtemp(prefix="skill_selftest_")
    results = []
    try:
        for name, fn in (("empty", scenario_empty), ("bad_json", scenario_bad_json),
                         ("normal", scenario_normal)):
            try:
                status = fn(tmp)
                results.append((name, True, status))
                print("PASS  %s -> status=%s" % (name, status))
            except AssertionError as exc:
                results.append((name, False, str(exc)))
                print("FAIL  %s -> %s" % (name, exc))
    finally:
        # best-effort cleanup
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [r for r in results if not r[1]]
    print("-" * 60)
    print("selftest: %d passed, %d failed" % (len(results) - len(failed), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
