#!/usr/bin/env python3
"""selftest.py — 自检脚本（仅标准库）。

覆盖：
- MathML→LaTeX 转换正确性（分式、上下标、希腊字母、根式）；
- 流水线 result.json 契约（case_id / status / 契约字段 / sources / uncertainty / change_log）；
- 证据溯源（locator + 逐字 quote）；
- 降级：空输入、坏 JSON、缺公式表示；
- 数值核验（算得回）；
- 重复运行确定性。

用法：
  python3 -B scripts/selftest.py --tmp <临时目录>
退出码 0 表示全部通过；非 0 表示失败。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mathml
import main as skill_main

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s" % name)
    else:
        FAIL += 1
        print("FAIL  %s  %s" % (name, detail))


_CASE_SEQ = [0]


def make_case(tmp, formulas_xml, publisher_xml, case_json=None):
    """构造一个最小案例输入目录（每次调用独立子目录，避免交叉污染）。"""
    _CASE_SEQ[0] += 1
    inp = os.path.join(tmp, "case%d" % _CASE_SEQ[0], "input")
    os.makedirs(inp, exist_ok=True)
    if formulas_xml is not None:
        with open(os.path.join(inp, "source-formulas.xml"), "w", encoding="utf-8") as f:
            f.write(formulas_xml)
    if publisher_xml is not None:
        with open(os.path.join(inp, "publisher-source.xml"), "w", encoding="utf-8") as f:
            f.write(publisher_xml)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 测试任务\n")
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write(case_json if case_json is not None else json.dumps({
            "case_id": "test-001",
            "output_contract": {"answer": "string", "formulas": "list",
                                "variable_table": "list"},
        }))
    return inp


FORMULAS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<formulas>
  <math id="eq1"><mrow><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></mrow></math>
  <math id="eq2"><mrow><mi>&#x03B8;</mi><mo>=</mo><mfrac><mrow><mi>k</mi><msup><mi>x</mi><mn>2</mn></msup></mrow><mn>2</mn></mfrac></mrow></math>
</formulas>
"""

PUBLISHER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<article>
  <body>
    <p>In this paper, the mass m denotes the particle mass in kilograms, and k denotes the spring constant.</p>
    <disp-formula id="eq1"><math id="eq1"><mrow><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></mrow></math></disp-formula>
    <p>The displacement is x, and &#x03B8; represents the angle in radians.</p>
  </body>
</article>
"""


def test_latex():
    cases = [
        ("<mfrac><mi>a</mi><mi>b</mi></mfrac>", "\\frac{a}{b}"),
        ("<msup><mi>x</mi><mn>2</mn></msup>", "{x}^{2}"),
        ("<msub><mi>x</mi><mi>i</mi></msub>", "{x}_{i}"),
        ("<msqrt><mi>x</mi></msqrt>", "\\sqrt{x}"),
        ("<mi>&#x03B1;</mi>", "\\alpha"),
        ("<mrow><mi>a</mi><mo>+</mo><mi>b</mi></mrow>", "a+b"),
    ]
    for xml, want in cases:
        node = mathml.ET.fromstring(xml)
        got = mathml.mathml_to_latex(node)
        check("latex %s" % xml, got == want, "got=%r want=%r" % (got, want))


def test_pipeline(tmp):
    inp = make_case(tmp, FORMULAS_XML, PUBLISHER_XML)
    out = os.path.join(tmp, "out1")
    work = os.path.join(tmp, "work1")
    result = skill_main.run_pipeline(inp, out, work)

    rpath = os.path.join(out, "result.json")
    check("result.json exists", os.path.isfile(rpath))
    r = json.load(open(rpath, encoding="utf-8"))
    check("case_id", r.get("case_id") == "test-001", r.get("case_id"))
    check("status ok", r.get("status") == "ok", r.get("status"))
    check("contract answer filled", r.get("answer") is not None)
    check("contract formulas list", isinstance(r.get("formulas"), list)
          and len(r["formulas"]) == 2, str(r.get("formulas")))
    check("contract variable_table list", isinstance(r.get("variable_table"), list))
    check("sources non-empty", len(r.get("sources", [])) >= 2)
    check("uncertainty object", isinstance(r.get("uncertainty"), dict)
          and "not_reported" in r["uncertainty"])
    check("change_log non-empty", len(r.get("change_log", [])) >= 1)

    em = r.get("evidence_map", {})
    check("evidence_map formulas", len(em.get("formulas", {})) == 2)
    f1 = em["formulas"].get("eq1")
    check("formula has locator", bool(f1 and f1.get("locator")))
    check("formula has verbatim quote", bool(f1 and f1.get("quote")
          and "<math" in f1["quote"]))
    check("formula latex", f1 and "frac" not in f1["latex"] and "c" in f1["latex"],
          f1.get("latex") if f1 else "")
    f2 = em["formulas"].get("eq2")
    check("fraction preserved", f2 and "\\frac" in f2["latex"], f2.get("latex") if f2 else "")
    check("evaluable eq1", bool(f1 and f1.get("evaluable")))
    check("evaluable eq2", bool(f2 and f2.get("evaluable")))

    # 变量溯源
    varmap = em.get("variables", {})
    check("mass symbol found", "m" in varmap, str(list(varmap.keys())))
    check("mass definition traced", varmap.get("m", {}).get("definition") is not None)

    # 数值核验（算得回）
    eq1 = em["formulas"]["eq1"]
    res = mathml.verify(eq1, {"m": 2.0, "c": 3.0}, expected=18.0)
    check("numeric verification matches", res.get("status") == "matched",
          str(res))


def test_degradations(tmp):
    # 空输入
    empty = os.path.join(tmp, "empty")
    os.makedirs(empty, exist_ok=True)
    out = os.path.join(tmp, "out_empty")
    r = skill_main.run_pipeline(empty, out, os.path.join(tmp, "w_empty"))
    check("empty -> insufficient_evidence", r.get("status") == "insufficient_evidence",
          r.get("status"))

    # 坏 JSON
    inp = make_case(tmp, None, None, case_json="{not valid json")
    out = os.path.join(tmp, "out_bad")
    r = skill_main.run_pipeline(inp, out, os.path.join(tmp, "w_bad"))
    check("bad json -> input_error", r.get("status") == "input_error", r.get("status"))
    check("bad json still valid result", os.path.isfile(
        os.path.join(out, "result.json")))

    # 缺公式表示（C02 缺失分支）
    inp2 = make_case(tmp, None, "<article><body><p>no formulas here</p></body></article>")
    out2 = os.path.join(tmp, "out_noformula")
    r2 = skill_main.run_pipeline(inp2, out2, os.path.join(tmp, "w_noformula"))
    check("no formula -> insufficient_evidence",
          r2.get("status") == "insufficient_evidence", r2.get("status"))
    check("no formula notes limitation", len(r2.get("limitations", [])) >= 1)


def test_determinism(tmp):
    inp = make_case(tmp, FORMULAS_XML, PUBLISHER_XML)
    out1 = os.path.join(tmp, "det1")
    out2 = os.path.join(tmp, "det2")
    r1 = skill_main.run_pipeline(inp, out1, os.path.join(tmp, "wd1"))
    r2 = skill_main.run_pipeline(inp, out2, os.path.join(tmp, "wd2"))

    def strip(obj):
        o = dict(obj)
        for k in ("change_log", "runtime"):
            o.pop(k, None)
        return json.dumps(o, ensure_ascii=False, sort_keys=True)

    check("deterministic run", strip(r1) == strip(r2))


def main(argv=None):
    ap = argparse.ArgumentParser(description="sci-math selftest")
    ap.add_argument("--tmp", default=None, help="临时目录（默认自动创建）")
    args = ap.parse_args(argv)

    tmp = args.tmp or tempfile.mkdtemp(prefix="sci-math-selftest-")
    os.makedirs(tmp, exist_ok=True)

    test_latex()
    test_pipeline(tmp)
    test_degradations(tmp)
    test_determinism(tmp)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
