#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-formula-reasoning 自检脚本（纯标准库）。

在不依赖外部材料的前提下，对三个关键场景做端到端冒烟测试：
  1) 空输入目录   -> bootstrap 退出码 0，status=insufficient_evidence，result.json 合法。
  2) 坏 JSON      -> bootstrap 退出码 0，status=input_error，result.json 合法。
  3) 最小真实案例 -> 含 MathML 公式与文本块，bootstrap + extract + verify 全部退出码 0。
另对 MathML 转换器与安全数值求值做单元断言。

退出码 0 = 全部通过；非 0 = 有失败项。运行：
  python3 -B scripts/selftest.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as core  # noqa: E402

MAIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
PY = sys.executable


def run_main(*argv):
    return subprocess.run([PY, "-B", MAIN, *argv], capture_output=True, text=True)


def check(name, cond, detail=""):
    if cond:
        print("  PASS  %s" % name)
    else:
        print("  FAIL  %s %s" % (name, detail))
    return bool(cond)


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def test_mathml_converter():
    print("[selftest] MathML converter")
    ok = True
    c = core.MathMLConverter()
    cases = [
        # (MathML, 期望 LaTeX 片段)
        ("<math><mfrac><mi>x</mi><mn>2</mn></mfrac></math>", r"\frac{x}{2}"),
        ("<math><msup><mi>x</mi><mn>2</mn></msup></math>", r"{x}^{2}"),
        ("<math><msub><mi>a</mi><mi>i</mi></msub></math>", r"{a}_{i}"),
        ("<math><msqrt><mi>x</mi></msqrt></math>", r"\sqrt{x}"),
        ("<math><msubsup><mi>F</mi><mi>i</mi><mi>j</mi></msubsup></math>", r"{F}_{i}^{j}"),
        ("<math><mi>&#x3C0;</mi></math>", r"\pi"),
    ]
    for xml, expected in cases:
        import xml.etree.ElementTree as ET
        root = ET.fromstring(xml)
        got = c.convert(root)
        if expected not in got:
            ok = False
            print("    FAIL convert %r -> %r (want %r)" % (xml, got, expected))
    # 变量提取。
    import xml.etree.ElementTree as ET
    xml = "<math><mrow><msub><mi>x</mi><mi>i</mi></msub><mo>+</mo><mi>y</mi><mo>+</mo><mi>&#x3B1;</mi></mrow></math>"
    root = ET.fromstring(xml)
    vars_ = c.extract_variables(root)
    # 下标索引 i 也是公式符号，应进入变量表（讲得清：i 有取值范围）。
    ok = check("variables extracted", set(vars_) == {"x", "i", "y", "α"}, str(vars_)) and ok
    print()
    return ok


def test_safe_eval():
    print("[selftest] safe numeric evaluator")
    ok = True
    ok = check("add", core.safe_eval_numeric("2+3", {})[0] == 5) and ok
    ok = check("pow", core.safe_eval_numeric("2**10", {})[0] == 1024) and ok
    ok = check("variable", core.safe_eval_numeric("x**2 + y", {"x": 3, "y": 1})[0] == 10) and ok
    v, e = core.safe_eval_numeric("__import__('os').system('id')", {})
    ok = check("code-injection blocked", e is not None and "disallowed" in e, str(e)) and ok
    v, e = core.safe_eval_numeric("1/0", {})
    ok = check("div-zero detected", e == "division_by_zero", str(e)) and ok
    v, e = core.safe_eval_numeric("undefined_var + 1", {})
    ok = check("undefined var detected", e is not None and "undefined_variable" in e, str(e)) and ok
    print()
    return ok


def test_scenario_empty(tmpdir):
    print("[selftest] scenario 1: empty input directory")
    inp = os.path.join(tmpdir, "empty_in")
    out = os.path.join(tmpdir, "empty_out")
    work = os.path.join(tmpdir, "empty_work")
    os.makedirs(inp)
    p = run_main("bootstrap", "--input", inp, "--output", out, "--work", work)
    ok = check("exit code 0", p.returncode == 0, str(p.returncode))
    if p.returncode == 0:
        r = load_json(os.path.join(out, "result.json"))
        ok = check("status insufficient_evidence", r.get("status") == "insufficient_evidence", str(r.get("status"))) and ok
        ok = check("legal json + case_id", bool(r.get("case_id"))) and ok
    print()
    return ok


def test_scenario_badjson(tmpdir):
    print("[selftest] scenario 2: bad case.json")
    inp = os.path.join(tmpdir, "bad_in")
    out = os.path.join(tmpdir, "bad_out")
    work = os.path.join(tmpdir, "bad_work")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ this is not json ")
    # 再放一个假 PDF，确保不被判为"无材料"。
    with open(os.path.join(inp, "paper.pdf"), "wb") as fh:
        fh.write(b"%PDF-1.4\nfake")
    p = run_main("bootstrap", "--input", inp, "--output", out, "--work", work)
    ok = check("exit code 0", p.returncode == 0, str(p.returncode))
    if p.returncode == 0:
        r = load_json(os.path.join(out, "result.json"))
        ok = check("status input_error", r.get("status") == "input_error", str(r.get("status"))) and ok
        ok = check("case_id present", bool(r.get("case_id"))) and ok
    print()
    return ok


def test_scenario_valid(tmpdir):
    print("[selftest] scenario 3: minimal valid case with MathML")
    inp = os.path.join(tmpdir, "valid_in")
    out = os.path.join(tmpdir, "valid_out")
    work = os.path.join(tmpdir, "valid_work")
    os.makedirs(os.path.join(inp, "artifacts"))
    os.makedirs(work, exist_ok=True)

    case = {
        "id": "case-test-001",
        "output_contract": {"formula_latex": None, "variable_table": [], "derivation": []},
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 测试任务\nchallenge_id: `case-test-001`\n")
    with open(os.path.join(inp, "paper.pdf"), "wb") as fh:
        fh.write(b"%PDF-1.4\nminimal pdf body")

    # source-formulas.xml：一个分式、一个上下标。
    formulas_xml = (
        '<formulas xmlns="http://www.w3.org/1998/Math/MathML">'
        '<math id="eq1"><mfrac><mi>x</mi><mn>2</mn></mfrac></math>'
        '<math id="eq2"><msubsup><mi>F</mi><mi>i</mi><mi>j</mi></msubsup></math>'
        '</formulas>'
    )
    with open(os.path.join(inp, "artifacts", "source-formulas.xml"), "w", encoding="utf-8") as fh:
        fh.write(formulas_xml)

    # blocks.jsonl：两个文本块。
    blocks = [
        {"page": 1, "x0": 10.0, "top": 100.0, "x1": 200.0, "bottom": 110.0,
         "text": "We define x as the independent variable."},
        {"page": 1, "x0": 10.0, "top": 120.0, "x1": 200.0, "bottom": 130.0,
         "text": "The stress tensor is F_{ij}."},
    ]
    with open(os.path.join(work, "blocks.jsonl"), "w", encoding="utf-8") as fh:
        for b in blocks:
            fh.write(json.dumps(b, ensure_ascii=False) + "\n")

    ok = True
    p1 = run_main("bootstrap", "--input", inp, "--output", out, "--work", work)
    ok = check("bootstrap exit 0", p1.returncode == 0, p1.stderr) and ok
    p2 = run_main("extract", "--input", inp, "--output", out, "--work", work)
    ok = check("extract exit 0", p2.returncode == 0, p2.stderr) and ok
    if p2.returncode == 0:
        formulas = load_json(os.path.join(work, "formulas.json"))
        ok = check("2 formulas parsed", formulas.get("count") == 2, str(formulas.get("count"))) and ok
        latexes = [f["latex"] for f in formulas["formulas"]]
        ok = check("frac preserved", any(r"\frac{x}{2}" in l for l in latexes), str(latexes)) and ok
        ok = check("subsup preserved", any("{F}_{i}^{j}" in l for l in latexes), str(latexes)) and ok
        structure = load_json(os.path.join(out, "structure.json"))
        ok = check("metadata exists", "metadata" in structure) and ok
    p3 = run_main("verify", "--input", os.path.join(inp, "case.json"),
                  "--output", os.path.join(out, "result.json"))
    ok = check("verify exit 0", p3.returncode == 0, p3.stdout + p3.stderr) and ok

    # 数值核验复算：注入一条 verification，期望 recompute 算回正确值。
    r = load_json(os.path.join(out, "result.json"))
    r.setdefault("main_outputs", {})["verification"] = [{
        "formula_id": "eq2",
        "expression": "F ** 2",
        "substitutions": {"F": 3.0},
        "expected_value": 9.0,
        "note": "示例：平方关系代入复算",
    }]
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(r, fh, ensure_ascii=False)
    p4 = run_main("recompute", "--output", os.path.join(out, "result.json"))
    ok = check("recompute exit 0", p4.returncode == 0, p4.stderr) and ok
    r2 = load_json(os.path.join(out, "result.json"))
    v = r2["main_outputs"]["verification"][0]
    ok = check("recomputed value correct", v.get("computed") == 9.0 and v.get("match") is True, str(v)) and ok
    print()
    return ok


def test_help():
    print("[selftest] CLI help")
    ok = True
    for cmd in (("--help",), ("bootstrap", "--help"), ("extract", "--help"), ("verify", "--help")):
        p = run_main(*cmd)
        ok = check("main.py %s exit 0" % " ".join(cmd), p.returncode == 0, p.stderr) and ok
    print()
    return ok


def main():
    print("sci-formula-reasoning selftest")
    print("=" * 60)
    results = [
        test_help(),
        test_mathml_converter(),
        test_safe_eval(),
    ]
    with tempfile.TemporaryDirectory(prefix="sci-selftest-") as tmpdir:
        results.append(test_scenario_empty(tmpdir))
        results.append(test_scenario_badjson(tmpdir))
        results.append(test_scenario_valid(tmpdir))
    print("=" * 60)
    n_pass = sum(1 for r in results if r)
    print("RESULT: %d/%d groups passed" % (n_pass, len(results)))
    return 0 if n_pass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
