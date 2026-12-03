#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test for the formula-reading skill package.

Run from the skill root:
    python3 -B scripts/selftest.py

Covers: empty input, bad JSON, valid MathML extraction, structural checks,
numeric replay, and result validation.  Exit code 0 only if all pass.
Pure standard library; no network, no external files.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

import formulas
import main as skill_main

SAMPLE_CASE = {
    "case_id": "case-demo-1",
    "output_contract": {
        "answer": None,
        "formulas": None,
        "variable_table": None,
        "derivation_steps": None,
        "numeric_check": None,
    },
}

SAMPLE_MATHML = """<?xml version="1.0" encoding="UTF-8"?>
<formulas>
  <disp-formula id="e1">
    <math xmlns="http://www.w3.org/1998/Math/MathML">
      <mrow>
        <mi>E</mi><mo>=</mo>
        <mfrac><mn>1</mn><mn>2</mn></mfrac>
        <mi>m</mi><msup><mi>v</mi><mn>2</mn></msup>
        <mo>+</mo><mi>&alpha;</mi>
      </mrow>
    </math>
  </disp-formula>
  <inline-formula id="e2">
    <math><mrow><mi>x</mi><msub><mi>i</mi><mi>j</mi></msub></mrow></math>
  </inline-formula>
</formulas>
"""

PUBLISHER_XML = """<?xml version="1.0"?>
<article><body>
<p>where <italic>m</italic> is the mass in kg and <italic>v</italic> velocity.</p>
<disp-formula id="e1"><math><mrow><mi>E</mi><mo>=</mo>
<mfrac><mn>1</mn><mn>2</mn></mfrac><mi>m</mi><msup><mi>v</mi><mn>2</mn></msup>
</mrow></math></disp-formula>
</body></article>
"""


def _mkinput(root, case=None, mathml=None, publisher=None):
    os.makedirs(root, exist_ok=True)
    if case is not None:
        with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f)
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8") as f:
        f.write("# demo task\n")
    if mathml is not None:
        art = os.path.join(root, "artifacts")
        os.makedirs(art, exist_ok=True)
        with open(os.path.join(art, "source-formulas.xml"), "w", encoding="utf-8") as f:
            f.write(mathml)
    if publisher is not None:
        art = os.path.join(root, "artifacts")
        os.makedirs(art, exist_ok=True)
        with open(os.path.join(art, "publisher-source.xml"), "w", encoding="utf-8") as f:
            f.write(publisher)


def _run(input_dir, out_dir, work_dir, *extra):
    return skill_main.main(["--input", input_dir, "--output", out_dir,
                            "--work", work_dir] + list(extra))


def _load(out_dir):
    with open(os.path.join(out_dir, "result.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def check(name, cond, detail=""):
    if cond:
        print("PASS  %s" % name)
    else:
        print("FAIL  %s %s" % (name, detail))
        raise SystemExit(1)


def test_empty():
    base = tempfile.mkdtemp(prefix="skill-selftest-empty-")
    try:
        inp, out, work = [os.path.join(base, d) for d in ("in", "out", "work")]
        os.makedirs(inp)
        rc = _run(inp, out, work)
        check("empty-exit-0", rc == 0, "rc=%s" % rc)
        r = _load(out)
        check("empty-status", r["status"] == "insufficient_evidence", r["status"])
        check("empty-has-case-id", isinstance(r.get("case_id"), str))
        check("empty-valid-json", "change_log" in r and "sources" in r)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_bad_json():
    base = tempfile.mkdtemp(prefix="skill-selftest-badjson-")
    try:
        inp, out, work = [os.path.join(base, d) for d in ("in", "out", "work")]
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not json")
        rc = _run(inp, out, work)
        check("badjson-exit-0", rc == 0, "rc=%s" % rc)
        r = _load(out)
        check("badjson-status", r["status"] == "input_error", r["status"])
        check("badjson-records-error", bool(r.get("errors")))
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_mathml_extraction():
    base = tempfile.mkdtemp(prefix="skill-selftest-mathml-")
    try:
        inp, out, work = [os.path.join(base, d) for d in ("in", "out", "work")]
        _mkinput(inp, SAMPLE_CASE, SAMPLE_MATHML, PUBLISHER_XML)
        rc = _run(inp, out, work)
        check("mathml-exit-0", rc == 0, "rc=%s" % rc)
        r = _load(out)
        check("mathml-status", r["status"] in ("ok", "partial"), r["status"])
        check("mathml-two-formulas", len(r["formulas"]) == 2,
              "got %d" % len(r["formulas"]))
        latex1 = next((f["latex"] for f in r["formulas"] if f["source_id"] == "e1"), "")
        check("mathml-frac", "\\frac" in latex1, latex1)
        check("mathml-sup", "^{2}" in latex1, latex1)
        check("mathml-greek", "\\alpha" in latex1, latex1)
        check("mathml-braces", not formulas.brace_balance(latex1), str(formulas.brace_balance(latex1)))
        check("mathml-variables", len(r["variables"]) >= 3, str(len(r["variables"])))
        # contract fields must be present at top level
        for k in SAMPLE_CASE["output_contract"]:
            check("contract-%s" % k, k in r, "missing %s" % k)
        check("mathml-publisher-text",
              os.path.exists(os.path.join(out, "publisher_text.txt")))
        check("mathml-artifacts",
              os.path.exists(os.path.join(out, "formulas.json")))
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_skeleton_only():
    base = tempfile.mkdtemp(prefix="skill-selftest-skel-")
    try:
        inp, out, work = [os.path.join(base, d) for d in ("in", "out", "work")]
        _mkinput(inp, SAMPLE_CASE, SAMPLE_MATHML)
        rc = _run(inp, out, work, "--skeleton-only")
        check("skeleton-exit-0", rc == 0, "rc=%s" % rc)
        r = _load(out)
        check("skeleton-no-formulas", r["formulas"] == [])
        check("skeleton-has-contract", "variable_table" in r)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_numeric_eval():
    ev = formulas.eval_math("0.5 * 2 * (3**2)", {})
    check("numeric-value", ev["ok"] and abs(ev["value"] - 9.0) < 1e-9, str(ev))
    ev2 = formulas.eval_math("sqrt(2)", {})
    check("numeric-sqrt", ev2["ok"] and abs(ev2["value"] - math_sqrt2()) < 1e-9, str(ev2))
    ev3 = formulas.eval_math("undefined_var + 1", {})
    check("numeric-undefined-reported", not ev3["ok"] and "undefined" in ev3["error"], str(ev3))
    ev4 = formulas.eval_math("__import__('os').system('x')", {})
    check("numeric-no-eval", not ev4["ok"], str(ev4))


def math_sqrt2():
    import math
    return math.sqrt(2)


def test_verify():
    problems = formulas.verify_result({"case_id": "x", "status": "ok",
                                       "sources": [], "uncertainty": {},
                                       "change_log": []})
    check("verify-flags-missing-uncertainty", any("uncertainty" in p for p in problems),
          str(problems))
    good = {"case_id": "x", "status": "ok", "sources": [],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "change_log": [], "formulas": [{"source_id": "e1",
                                            "latex": "a^{2}"}]}
    check("verify-clean-passes", formulas.verify_result(good) == [])


def test_repeat_determinism():
    base = tempfile.mkdtemp(prefix="skill-selftest-det-")
    try:
        inp = os.path.join(base, "in")
        out1, out2 = os.path.join(base, "o1"), os.path.join(base, "o2")
        work1, work2 = os.path.join(base, "w1"), os.path.join(base, "w2")
        _mkinput(inp, SAMPLE_CASE, SAMPLE_MATHML)
        _run(inp, out1, work1)
        _run(inp, out2, work2)
        r1, r2 = _load(out1), _load(out2)
        latex1 = [f["latex"] for f in r1["formulas"]]
        latex2 = [f["latex"] for f in r2["formulas"]]
        check("deterministic-latex", latex1 == latex2, "%r vs %r" % (latex1, latex2))
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main():
    test_empty()
    test_bad_json()
    test_mathml_extraction()
    test_skeleton_only()
    test_numeric_eval()
    test_verify()
    test_repeat_determinism()
    print("ALL SELFTESTS PASSED")


if __name__ == "__main__":
    sys.exit(main())
