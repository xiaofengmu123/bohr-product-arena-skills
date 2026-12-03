#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py -- self-check for the formula-reading Skill package.

Runs the deterministic converter and orchestrator against *synthetic* MathML
fixtures only (no benchmark scores, no fabricated case results).  Exit code 0
means every assertion passed.  Run from the package root as:

    python3 -B scripts/selftest.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from xml.etree import ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mathml2latex  # noqa: E402
import main as orche  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, got, expected) -> None:
    global PASS, FAIL
    if got == expected:
        PASS += 1
        print("ok   %s" % name)
    else:
        FAIL += 1
        print("FAIL %s\n     got:      %r\n     expected: %r" % (name, got, expected))


def mml(xml: str):
    return ET.fromstring(xml)


def test_converter() -> None:
    check("fraction", mathml2latex.mml_to_latex(mml(
        "<math><mfrac><mrow><mi>x</mi><mo>+</mo><mn>1</mn></mrow><mn>2</mn></mfrac></math>"
    )), r"\frac{x+1}{2}")

    check("subsup", mathml2latex.mml_to_latex(mml(
        "<math><msubsup><mi>E</mi><mi>k</mi><mn>2</mn></msubsup></math>"
    )), "{E}_{k}^{2}")

    check("greek", mathml2latex.mml_to_latex(mml(
        "<math><mi>\u03b1</mi><mo>+</mo><mi>\u03b2</mi></math>"
    )), r"\alpha+\beta")

    check("mfenced", mathml2latex.mml_to_latex(mml(
        "<math><mfenced open='(' close=')'><mi>x</mi><mo>+</mo><mn>1</mn></mfenced></math>"
    )), r"\left( x + 1\right)")

    check("mroot", mathml2latex.mml_to_latex(mml(
        "<math><mroot><mi>x</mi><mn>3</mn></mroot></math>"
    )), r"\sqrt[3]{x}")

    check("mtable", mathml2latex.mml_to_latex(mml(
        "<math><mtable><mtr><mtd><mi>a</mi></mtd><mtd><mi>b</mi></mtd></mtr>"
        "<mtr><mtd><mi>c</mi></mtd><mtd><mi>d</mi></mtd></mtr></mtable></math>"
    )), r"\begin{matrix}a & b \\ c & d\end{matrix}")

    check("largeop_limits", mathml2latex.mml_to_latex(mml(
        "<math><munderover><mo>\u2211</mo><mrow><mi>i</mi><mo>=</mo><mn>1</mn></mrow>"
        "<mi>n</mi></munderover></math>"
    )), r"{\sum}_{i=1}^{n}")

    check("function", mathml2latex.mml_to_latex(mml(
        "<math><mi>sin</mi><mfenced><mi>x</mi></mfenced></math>"
    )), r"\sin\left( x\right)")

    check("units_mtext", mathml2latex.mml_to_latex(mml(
        "<math><mn>3</mn><mtext>kg</mtext></math>"
    )), r"3\text{kg}")


def test_utils() -> None:
    val, err = mathml2latex.safe_arith("2*(3+4)**2/98")
    check("safe_arith", (round(val, 6) if val is not None else val, err), (1.0, None))
    check("safe_arith_guard", mathml2latex.safe_arith("__import__('os')")[1] is not None, True)
    check("brace_check", mathml2latex.check_latex(r"\frac{x{2}"), ["unbalanced_braces"])
    check("clean_latex", mathml2latex.check_latex(r"\frac{x+1}{2}"), [])


def test_contract() -> None:
    fields, _ = orche.load_contract({"output_contract": {"answer": {}, "variables": {}}})
    check("contract_dict", sorted(fields), ["answer", "variables"])
    fields, _ = orche.load_contract({"output_contract": ["latex", "derivation"]})
    check("contract_list", fields, ["latex", "derivation"])
    fields, _ = orche.load_contract({})
    check("contract_missing", fields, ["answer"])


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def test_bootstrap_empty() -> None:
    with tempfile.TemporaryDirectory() as td:
        inp = os.path.join(td, "input")
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")
        os.makedirs(inp)
        rc = orche.main(["bootstrap", "--input", inp, "--output", out, "--work", work])
        result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("bootstrap_empty_rc", rc, 0)
        check("bootstrap_empty_status", result["status"], "input_error")
        check("bootstrap_empty_legal", isinstance(result["sources"], list), True)


def test_bootstrap_xml() -> None:
    with tempfile.TemporaryDirectory() as td:
        inp = os.path.join(td, "input")
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")
        os.makedirs(os.path.join(inp, "artifacts"))
        _write(os.path.join(inp, "case.json"), json.dumps({
            "case_id": "selftest-1",
            "output_contract": {"formulas": {}, "variables": {}},
        }))
        _write(os.path.join(inp, "task.md"), "# task\n")
        _write(os.path.join(inp, "artifacts", "source-formulas.xml"),
               "<formulas><math id='eq1'><mfrac><mi>a</mi><mi>b</mi></mfrac></math></formulas>")
        rc = orche.main(["bootstrap", "--input", inp, "--output", out, "--work", work])
        result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("bootstrap_xml_rc", rc, 0)
        check("bootstrap_xml_status", result["status"], "partial")
        check("bootstrap_xml_sources", len(result["sources"]), 1)
        check("bootstrap_xml_latex", result["sources"][0]["latex"], r"\frac{a}{b}")
        check("bootstrap_xml_field", "formulas" in result and "variables" in result, True)
        rc = orche.main(["verify", "--input", inp, "--output", out, "--work", work])
        check("verify_ok", rc, 0)


def main() -> int:
    test_converter()
    test_utils()
    test_contract()
    test_bootstrap_empty()
    test_bootstrap_xml()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
