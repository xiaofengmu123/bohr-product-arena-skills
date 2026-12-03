#!/usr/bin/env python3
"""selftest.py — smoke tests for the deep-research skill runtime.

Covers the robustness contract without any prepared answers:
  1. empty input directory  -> result.json status=insufficient_evidence, exit 0
  2. bad-JSON case.json     -> errors recorded, process does not crash
  3. normal minimal path    -> skeleton + merge + finalize + selfcheck PASS

Run from the skill root:  python3 -B scripts/selftest.py
Standard library only.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as R
import main as M


def _ns(**kw):
    return argparse.Namespace(**kw)


def _read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _clean(base):
    for name in ("result.json", "report.md", "evidence_map.json",
                 "selfcheck.md", "run_state.json"):
        p = os.path.join(base, name)
        if os.path.isfile(p):
            os.remove(p)


def _write_case(base, case_text):
    with open(os.path.join(base, "case.json"), "w", encoding="utf-8") as fh:
        fh.write(case_text)
    with open(os.path.join(base, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# task\n")


def test_empty(tmp):
    inp = os.path.join(tmp, "empty_in")
    out = os.path.join(tmp, "empty_out")
    work = os.path.join(tmp, "empty_work")
    os.makedirs(inp)
    args = _ns(input=inp, output=out, work=work)
    M.cmd_skeleton(args)
    result = _read_json(os.path.join(out, "result.json"))
    assert result["status"] == R.STATUS_INSUFFICIENT, result["status"]
    assert isinstance(result["case_id"], str)
    print("ok: empty input ->", result["status"])


def test_bad_json(tmp):
    inp = os.path.join(tmp, "bad_in")
    out = os.path.join(tmp, "bad_out")
    work = os.path.join(tmp, "bad_work")
    os.makedirs(inp)
    _write_case(inp, "{ not valid json ")
    args = _ns(input=inp, output=out, work=work)
    M.cmd_skeleton(args)
    result = _read_json(os.path.join(out, "result.json"))
    assert result["status"] == R.STATUS_INPUT_ERROR, result["status"]
    assert result.get("errors"), "errors should be recorded"
    print("ok: bad JSON ->", result["status"], "errors:", len(result["errors"]))


def test_normal(tmp):
    inp = os.path.join(tmp, "norm_in")
    out = os.path.join(tmp, "norm_out")
    work = os.path.join(tmp, "norm_work")
    mat = os.path.join(inp, "materials")
    os.makedirs(mat)
    _write_case(inp, json.dumps({
        "case_id": "smoke-case-1",
        "output_contract": {"findings": [], "methods": None},
        "question": "demo research question",
    }))
    with open(os.path.join(mat, "paper.md"), "w", encoding="utf-8") as fh:
        fh.write("Background. The reported effect size was 0.42 (95% CI 0.30-0.54).\n")
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "decomposition.md"), "w", encoding="utf-8") as fh:
        fh.write("# Decomposition\n\n- SQ1 (depends on none)\n")
    with open(os.path.join(work, "search_plan.md"), "w", encoding="utf-8") as fh:
        fh.write("# Search plan\n\n1. SQ1 first; stop when evidence found.\n")

    args = _ns(input=inp, output=out, work=work)
    M.cmd_skeleton(args)
    M.cmd_phase(_ns(input=inp, output=out, work=work, phase="P1",
                    note="decomposed", requests=5))

    payload = {
        "status": R.STATUS_OK,
        "research_product": {
            "type": "synthesis", "question": "demo research question",
            "summary": "One included study reports a positive effect.",
            "conclusions": [{
                "id": "C1", "text": "The single included study reports effect size 0.42.",
                "evidence_ids": ["E1"], "strength": "established",
            }],
        },
        "evidence_matrix": [{
            "id": "E1", "subquestion": "SQ1", "source": "materials/paper.md",
            "locator": {"unit_type": "para", "unit_id": "p1"},
            "quote": "The reported effect size was 0.42 (95% CI 0.30-0.54).",
            "claim": "effect size 0.42", "judgment": "supports",
            "reason": "verbatim from the material", "conclusion_ids": ["C1"],
        }],
        "uncertainty": {"conflicts": [], "biases": [], "gaps": ["no comparator arm"], "undetermined": []},
        "sources": [{"path": "materials/paper.md", "kind": "md"}],
        "pending_human": [],
    }
    payload_path = os.path.join(work, "payload.json")
    with open(payload_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    M.cmd_merge(_ns(input=inp, output=out, work=work, payload=payload_path))
    M.cmd_finalize(args)
    M.cmd_selfcheck(args)

    result = _read_json(os.path.join(out, "result.json"))
    assert result["case_id"] == "smoke-case-1"
    assert result["findings"] == [] and result["methods"] is None, "contract echoed"
    assert result["status"] == R.STATUS_OK
    assert os.path.isfile(os.path.join(out, "evidence_map.json"))
    assert os.path.isfile(os.path.join(out, "report.md"))
    emap = _read_json(os.path.join(out, "evidence_map.json"))
    assert emap["quote_integrity"].get("E1") == "verified", emap["quote_integrity"]
    print("ok: normal path -> PASS, quote integrity:", emap["quote_integrity"])


def test_repeat(tmp):
    """Re-running skeleton must not clobber prior progress/started_at."""
    inp = os.path.join(tmp, "rep_in")
    out = os.path.join(tmp, "rep_out")
    work = os.path.join(tmp, "rep_work")
    os.makedirs(inp)
    _write_case(inp, json.dumps({"case_id": "rep-1"}))
    args = _ns(input=inp, output=out, work=work)
    M.cmd_skeleton(args)
    first = _read_json(os.path.join(work, "run_state.json"))
    M.cmd_phase(_ns(input=inp, output=out, work=work, phase="P1",
                    note="x", requests=7))
    M.cmd_skeleton(args)  # re-run
    second = _read_json(os.path.join(work, "run_state.json"))
    assert second["started_at"] == first["started_at"], "started_at preserved"
    assert second["requests_used"] == 7, "requests_used preserved"
    print("ok: re-run preserves ledger (requests_used=%s)" % second["requests_used"])


def main():
    tmp = tempfile.mkdtemp(prefix="skill_selftest_")
    try:
        test_empty(tmp)
        test_bad_json(tmp)
        test_normal(tmp)
        test_repeat(tmp)
        print("ALL SELFTESTS PASSED")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
