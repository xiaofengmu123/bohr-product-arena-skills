#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py -- end-to-end smoke tests for the deep-research skill.

Three scenarios, each in an isolated temp directory:
  1. empty input      -> exit 0, status = insufficient_evidence
  2. bad JSON case    -> exit 0, status = input_error, errors recorded
  3. normal path      -> contract fields, evidence, conclusions -> selfcheck PASS

Run from the skill root:  python3 -B scripts/selftest.py
Exits 0 when all scenarios pass; 1 otherwise.
"""

import json
import os
import subprocess
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(HERE, "cli.py")


def run_cli(args):
    return subprocess.run(
        [sys.executable, "-B", CLI] + args,
        capture_output=True,
        text=True,
    )


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _dirs():
    base = tempfile.mkdtemp(prefix="dr-selftest-")
    return (os.path.join(base, "input"),
            os.path.join(base, "output"),
            os.path.join(base, "work"))


def scenario_empty():
    inp, out, work = _dirs()
    os.makedirs(inp)
    result = run_cli(["init", "--input", inp, "--output", out, "--work", work])
    assert result.returncode == 0, result.stderr
    data = read_json(os.path.join(out, "result.json"))
    assert data["status"] == "insufficient_evidence"
    assert data.get("limitations")
    return "empty-input -> insufficient_evidence, exit 0"


def scenario_bad_json():
    inp, out, work = _dirs()
    os.makedirs(inp)
    write(os.path.join(inp, "case.json"), "{ this is not valid json ")
    result = run_cli(["init", "--input", inp, "--output", out, "--work", work])
    assert result.returncode == 0, result.stderr
    data = read_json(os.path.join(out, "result.json"))
    assert data["status"] == "input_error"
    assert data.get("errors")
    return "bad-json -> input_error, errors recorded, exit 0"


def scenario_normal():
    inp, out, work = _dirs()
    os.makedirs(os.path.join(inp, "materials"))
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "case-selftest-1",
        "output_contract": {"summary": "str", "top_findings": "list"},
    }))
    write(os.path.join(inp, "task.md"), "# Task\n\nReview the evidence.\n")
    quote = "Metformin reduced HbA1c by 1.0 percentage point in the trial cohort."
    write(os.path.join(inp, "materials", "paper.md"),
          "# Paper\n\n" + quote + "\n\nControl arm data are omitted here.\n")

    result = run_cli(["init", "--input", inp, "--output", out, "--work", work])
    assert result.returncode == 0, result.stderr

    records = [
        {"type": "meta", "case_id": "case-selftest-1", "product_type": "synthesis",
         "question": "Does metformin lower HbA1c?", "summary": "It does, per trial cohort."},
        {"type": "subquestion", "id": "SQ1", "text": "efficacy on HbA1c",
         "depends_on": [], "search_query": "metformin HbA1c trial"},
        {"type": "subquestion", "id": "SQ2", "text": "safety and adverse events",
         "depends_on": ["SQ1"], "search_query": "metformin adverse events"},
        {"type": "search", "id": "S1", "subquestion": "SQ1", "action": "parse",
         "params": {"file": "materials/paper.md"}, "result": "extracted one paragraph",
         "status": "ok"},
        {"type": "evidence", "id": "E1", "subquestion": "SQ1",
         "source": "materials/paper.md",
         "locator": {"unit_type": "para", "unit_id": "para 2"},
         "quote": quote, "claim": "HbA1c reduction of 1.0 pp",
         "judgment": "supports", "reason": "verbatim in material",
         "conclusion_ids": ["C1"]},
        {"type": "conclusion", "id": "C1", "text": "Metformin lowers HbA1c.",
         "evidence_ids": ["E1"], "strength": "established"},
        {"type": "conflict", "source_a": "materials/paper.md",
         "source_b": "materials/paper.md (control note)",
         "issue": "whether control arm supports the effect size",
         "resolution": "report both; effect size limited to treatment cohort"},
        {"type": "gap", "what": "long-term cardiovascular outcomes",
         "why": "not reported in provided material",
         "needed": "RCT follow-up data"},
        {"type": "field", "key": "summary", "value": "Summary text"},
        {"type": "field", "key": "top_findings", "value": ["finding A", "finding B"]},
    ]
    for index, rec in enumerate(records):
        path = os.path.join(work, "rec-%02d.json" % index)
        write(path, json.dumps(rec))
        appended = run_cli(["append", "--file", path, "--work", work])
        assert appended.returncode == 0, appended.stderr
        assert "ok" in appended.stdout

    rendered = run_cli(["render", "--input", inp, "--output", out, "--work", work])
    assert rendered.returncode == 0, rendered.stderr
    data = read_json(os.path.join(out, "result.json"))
    assert data["case_id"] == "case-selftest-1"
    assert "summary" in data and "top_findings" in data
    assert data["research_product"]["conclusions"]
    assert data["evidence_matrix"][0]["quote"] == quote

    reported = run_cli(["report", "--input", inp, "--output", out, "--work", work])
    assert reported.returncode == 0, reported.stderr
    assert os.path.isfile(os.path.join(out, "report.md"))
    assert os.path.isfile(os.path.join(out, "evidence_map.json"))

    checked = run_cli(["selfcheck", "--input", inp, "--output", out, "--work", work])
    assert checked.returncode == 0, checked.stderr
    assert "PASS" in checked.stdout, checked.stdout
    return "normal -> contract fields + evidence + conclusions -> selfcheck PASS"


def main():
    scenarios = [scenario_empty, scenario_bad_json, scenario_normal]
    for fn in scenarios:
        message = fn()
        print("PASS", message)
    print("selftest: %d/%d PASS" % (len(scenarios), len(scenarios)))


if __name__ == "__main__":
    try:
        main()
        sys.exit(0)
    except Exception as exc:
        traceback.print_exc()
        print("selftest FAILED:", exc)
        sys.exit(1)
