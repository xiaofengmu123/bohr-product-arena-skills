#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — package self-check for sci-formula-math.

Verifies, in order:
  1. SKILL.md frontmatter (name/description/version).
  2. All scripts compile and --help exits 0.
  3. Degradation paths: empty input, bad JSON, missing input -> legal result, exit 0.
  4. MathML parsing (fractions, superscripts, greek, entities) -> LaTeX/structure.
  5. Safe numeric evaluator + verify subcommand.
  6. Determinism (parse twice -> identical formula model).
  7. Optional: validate --output result.json + artifacts.

Exit 0 only if every check passes. Pure standard library.
"""
import argparse
import contextlib
import io
import json
import os
import py_compile
import shutil
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import bootstrap  # noqa: E402
import formula_parse  # noqa: E402

CHECKS = []


def check(name, cond, detail=""):
    CHECKS.append((name, bool(cond), detail))
    return bool(cond)


def run_help(mod):
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            mod.main(["--help"])
    except SystemExit as exc:
        return exc.code in (None, 0)
    except Exception:
        return False
    return True


def synthetic_mathml():
    return """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE article SYSTEM "jats.dtd">
<article xmlns="http://jats.nlm.nih.gov"
        xmlns:mml="http://www.w3.org/1998/Math/MathML">
  <disp-formula id="eq1">
    <mml:math>
      <mml:mfrac>
        <mml:mrow><mml:mi>&alpha;</mml:mi><mml:mo>+</mml:mo><mml:mi>&beta;</mml:mi></mml:mrow>
        <mml:mrow><mml:mn>2</mml:mn><mml:mi>&pi;</mml:mi></mml:mrow>
      </mml:mfrac>
    </mml:math>
  </disp-formula>
  <disp-formula id="eq2">
    <mml:math>
      <mml:msup><mml:mi>x</mml:mi><mml:mn>2</mml:mn></mml:msup>
    </mml:math>
  </disp-formula>
</article>
"""


def _read(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def test_frontmatter():
    sk = os.path.join(ROOT, "SKILL.md")
    if not os.path.isfile(sk):
        return check("frontmatter", False, "SKILL.md missing")
    text = open(sk, "r", encoding="utf-8").read()
    ok = text.startswith("---")
    for key in ("name:", "description:", "version:"):
        ok = ok and (key in text[:2000])
    return check("frontmatter", ok, "SKILL.md YAML name/description/version")


def test_scripts_compile():
    ok = True
    for name in ("bootstrap.py", "formula_parse.py", "selftest.py"):
        path = os.path.join(SCRIPTS, name)
        try:
            py_compile.compile(path, doraise=True)
        except Exception as exc:
            ok = False
            CHECKS.append(("compile:%s" % name, False, str(exc)))
    check("scripts_compile", ok, "py_compile all scripts")
    return ok


def test_help():
    check("help:bootstrap", run_help(bootstrap), "bootstrap.py --help exit 0")
    check("help:formula_parse", run_help(formula_parse), "formula_parse.py --help exit 0")


def _run_bootstrap(input_dir, work_dir, out_dir):
    code = bootstrap.main(["--input", input_dir, "--output", out_dir, "--work", work_dir])
    result_path = os.path.join(out_dir, "result.json")
    return code, result_path


def test_degradation():
    base = tempfile.mkdtemp(prefix="sci-fm-degrade-")
    try:
        # (a) empty input
        empty_in = os.path.join(base, "empty_in")
        os.makedirs(empty_in)
        o1 = os.path.join(base, "o1")
        code, rp = _run_bootstrap(empty_in, os.path.join(base, "w1"), o1)
        r = _read(rp)
        check("degrade:empty_input",
              code == 0 and r.get("status") in ("insufficient_evidence", "input_error"),
              "empty input -> legal result, exit 0")
        declared = ["result.json", "plan.json", "formula_model.json", "symbol_table.json",
                    "derivation_model.json", "verification_model.json", "report.md"]
        check("degrade:scaffolds_complete",
              all(os.path.isfile(os.path.join(o1, name)) for name in declared),
              "all declared artifacts exist after Phase 0")

        # (b) bad JSON
        bad_in = os.path.join(base, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not valid json ")
        code, rp = _run_bootstrap(bad_in, os.path.join(base, "w2"), os.path.join(base, "o2"))
        r = _read(rp)
        check("degrade:bad_json",
              code == 0 and r.get("status") == "input_error" and r.get("errors"),
              "invalid case.json -> input_error, exit 0")

        # (c) missing input directory
        code, rp = _run_bootstrap(os.path.join(base, "nope"), os.path.join(base, "w3"),
                                  os.path.join(base, "o3"))
        r = _read(rp)
        check("degrade:missing_input",
              code == 0 and r.get("status") == "input_error",
              "missing input dir -> input_error, exit 0")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_mathml_parse():
    base = tempfile.mkdtemp(prefix="sci-fm-parse-")
    try:
        in_dir = os.path.join(base, "in")
        os.makedirs(in_dir)
        with open(os.path.join(in_dir, "source-formulas.xml"), "w", encoding="utf-8") as fh:
            fh.write(synthetic_mathml())
        out_dir = os.path.join(base, "out")
        code = formula_parse.main(["parse", "--input", in_dir, "--output", out_dir])
        fm = _read(os.path.join(out_dir, "formula_model.json"))
        st = _read(os.path.join(out_dir, "symbol_table.json"))
        check("mathml:exit", code == 0, "parse exit 0")
        check("mathml:count", fm.get("formula_count") == 2, "two formulas extracted")
        latex_all = " ".join(f["latex"] for f in fm["formulas"])
        check("mathml:latex_frac", r"\frac" in latex_all, "fraction -> \\frac")
        check("mathml:latex_greek", r"\alpha" in latex_all and r"\pi" in latex_all,
              "greek entities resolved to \\alpha/\\pi")
        check("mathml:latex_sup", "{x}^{2}" in latex_all, "superscript preserved")
        check("mathml:symbols", st.get("symbols") and any(s["symbol"] == "\u03b1" for s in st["symbols"]),
              "symbol table records alpha")
        # determinism: parse again into a second output dir
        out_dir2 = os.path.join(base, "out2")
        formula_parse.main(["parse", "--input", in_dir, "--output", out_dir2])
        fm2 = _read(os.path.join(out_dir2, "formula_model.json"))
        check("mathml:determinism", fm["formulas"] == fm2["formulas"],
              "repeated parse yields identical formula model")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_verification():
    base = tempfile.mkdtemp(prefix="sci-fm-verify-")
    try:
        out_dir = os.path.join(base, "out")
        os.makedirs(out_dir)
        # in-process evaluator
        val = formula_parse.safe_eval("sqrt(x**2 + y**2)", {"x": 3, "y": 4})
        check("verify:eval", val == 5.0, "safe_eval sqrt(3^2+4^2)=5")
        raised = False
        try:
            formula_parse.safe_eval("1/0", {})
        except ZeroDivisionError:
            raised = True
        check("verify:zero_div", raised, "division by zero raised, not swallowed")
        # CLI verify
        code = formula_parse.main(["verify", "--output", out_dir, "--formula-id", "t1",
                                   "--expr", "x**2", "--values", '{"x": 3}',
                                   "--expected", "9"])
        vm = _read(os.path.join(out_dir, "verification_model.json"))
        rec = vm["records"][-1]
        check("verify:cli", code == 0 and rec["match"] is True and rec["actual"] == 9.0,
              "verify subcommand matches expected")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_output_contract(output_dir):
    if not output_dir:
        print("SKIP output:result_present - no --output given")
        return
    if not os.path.isfile(os.path.join(output_dir, "result.json")):
        check("output:result_present", False, "no result.json to validate")
        return
    r = _read(os.path.join(output_dir, "result.json"))
    ok = isinstance(r.get("case_id"), str)
    check("output:case_id", ok, "case_id present")
    ok2 = r.get("status") in ("ok", "partial", "insufficient_evidence", "input_error")
    check("output:status", ok2, "status is one of the four honest values")
    for key in ("sources", "uncertainty", "change_log"):
        check("output:%s" % key, key in r, "%s present" % key)
    un = r.get("uncertainty") or {}
    for sub in ("not_reported", "conflicts", "low_confidence"):
        check("output:uncertainty.%s" % sub, isinstance(un.get(sub), list),
              "uncertainty.%s is a list" % sub)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Self-check for sci-formula-math package.")
    ap.add_argument("--output", default=None, help="optional output dir with result.json")
    args = ap.parse_args(argv)

    test_frontmatter()
    test_scripts_compile()
    test_help()
    test_degradation()
    test_mathml_parse()
    test_verification()
    test_output_contract(args.output)

    failures = [c for c in CHECKS if not c[1]]
    for name, ok, detail in CHECKS:
        print("%s %s %s" % ("PASS" if ok else "FAIL", name, ("- " + detail) if detail else ""))
    print("-" * 60)
    print("selftest: %d/%d passed" % (len(CHECKS) - len(failures), len(CHECKS)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
