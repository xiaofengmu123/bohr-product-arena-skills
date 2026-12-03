#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：脚本 --help、端到端、异常路径（仅标准库）。

检查项：
  1. bootstrap.py / formula.py / verify.py 的 --help 退出码 0；
  2. 端到端 demo：bootstrap → formula extract → 补填契约字段 → verify 全通过；
  3. 空输入目录：bootstrap 退出码 0，result.json 为 insufficient_evidence；
  4. 坏 JSON：bootstrap 退出码 0，result.json 为 input_error。

退出码 0 表示全部通过，1 表示存在失败。可在任意环境（含 Windows）运行。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = ("bootstrap.py", "formula.py", "verify.py")

DEMO_CASE = {
    "case_id": "demo-001",
    "output_contract": {
        "formula_latex": None,
        "variables": None,
        "derivation_steps": None,
        "numerical_check": None,
        "answer": None,
    },
}

DEMO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns:mml="http://www.w3.org/1998/Math/MathML">
  <body>
    <sec id="sec2">
      <title>Model</title>
      <p>The energy <mml:math><mml:mi>E</mml:mi></mml:math> is defined as
        <disp-formula id="eq-12"><label>(12)</label>
        <mml:math display="block">
          <mml:mrow>
            <mml:mi>E</mml:mi>
            <mml:mo>=</mml:mo>
            <mml:mfrac>
              <mml:mrow><mml:mn>1</mml:mn></mml:mrow>
              <mml:mrow><mml:mn>2</mml:mn></mml:mrow>
            </mml:mfrac>
            <mml:mi>m</mml:mi>
            <mml:msup><mml:mi>v</mml:mi><mml:mn>2</mml:mn></mml:msup>
            <mml:mo>+</mml:mo>
            <mml:mi>&#x3B1;</mml:mi>
            <mml:msub><mml:mi>x</mml:mi><mml:mi>i</mml:mi></mml:msub>
          </mml:mrow>
        </mml:math></disp-formula>
        where <mml:math><mml:mi>m</mml:mi></mml:math> is mass.</p>
    </sec>
  </body>
</article>
"""


def _run(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True)


def _record(passes, fails, name, rc, detail=""):
    if rc == 0:
        passes.append(name + ((" :: " + detail) if detail else ""))
    else:
        fails.append(name + (" rc=%d %s" % (rc, detail)))


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _load(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main(argv=None):
    root = os.path.dirname(os.path.abspath(__file__))
    py = sys.executable
    passes, fails = [], []

    # 1. --help
    for s in SCRIPTS:
        p = os.path.join(root, s)
        r = _run([py, "-B", p, "--help"])
        _record(passes, fails, "help " + s, r.returncode)

    tmp = tempfile.mkdtemp(prefix="selftest-")
    try:
        # 2. 端到端
        inp = os.path.join(tmp, "e2e-input")
        outp = os.path.join(tmp, "e2e-output")
        work = os.path.join(tmp, "e2e-work")
        os.makedirs(inp)
        os.makedirs(work)
        _write(os.path.join(inp, "case.json"), json.dumps(DEMO_CASE))
        _write(os.path.join(inp, "source-formulas.xml"), DEMO_XML)

        r0 = _run([py, "-B", os.path.join(root, "bootstrap.py"),
                   "--input", inp, "--output", outp, "--work", work])
        _record(passes, fails, "e2e bootstrap", r0.returncode)

        r1 = _run([py, "-B", os.path.join(root, "formula.py"), "extract",
                   "--input", inp, "--output", outp, "--work", work])
        _record(passes, fails, "e2e formula.extract", r1.returncode)

        # 补填契约字段，模拟 Agent 阶段 2
        res_path = os.path.join(outp, "result.json")
        result = _load(res_path)
        struct = _load(os.path.join(outp, "structure.json"))
        assert struct["formula_count"] >= 1, "demo 应至少提取 1 个公式"
        eq = struct["formulas"][0]
        result["formula_latex"] = eq["latex"]
        result["variables"] = [{"symbol": s["display"], "definition": None}
                               for s in eq["symbols"]]
        result["derivation_steps"] = []
        result["numerical_check"] = None
        result["answer"] = eq["latex"]
        result["sources"] = [{"locator": eq["locator"],
                              "quote": eq["raw_mathml"][:200],
                              "type": "mathml"}]
        result["uncertainty"]["not_reported"] = [
            "variables", "derivation_steps", "numerical_check"]
        result["change_log"].append({"time": "selftest",
                                     "action": "demo field fill"})
        _write(res_path, json.dumps(result, ensure_ascii=False, indent=2))

        r2 = _run([py, "-B", os.path.join(root, "verify.py"),
                   "--input", inp, "--output", outp, "--work", work])
        _record(passes, fails, "e2e verify(filled)", r2.returncode)

        # 3. 空输入（缺 case.json）
        empty_in = os.path.join(tmp, "empty-input")
        empty_out = os.path.join(tmp, "empty-output")
        empty_work = os.path.join(tmp, "empty-work")
        os.makedirs(empty_in)
        r3 = _run([py, "-B", os.path.join(root, "bootstrap.py"),
                   "--input", empty_in, "--output", empty_out,
                   "--work", empty_work])
        ok3 = r3.returncode == 0
        try:
            er = _load(os.path.join(empty_out, "result.json"))
            ok3 = ok3 and er.get("status") == "insufficient_evidence"
        except (OSError, ValueError):
            ok3 = False
        _record(passes, fails, "empty-input bootstrap", 0 if ok3 else 1)

        # 4. 坏 JSON
        bad_in = os.path.join(tmp, "bad-input")
        bad_out = os.path.join(tmp, "bad-output")
        bad_work = os.path.join(tmp, "bad-work")
        os.makedirs(bad_in)
        _write(os.path.join(bad_in, "case.json"), "{ this is not json")
        r4 = _run([py, "-B", os.path.join(root, "bootstrap.py"),
                   "--input", bad_in, "--output", bad_out, "--work", bad_work])
        ok4 = r4.returncode == 0
        try:
            br = _load(os.path.join(bad_out, "result.json"))
            ok4 = ok4 and br.get("status") == "input_error"
        except (OSError, ValueError):
            ok4 = False
        _record(passes, fails, "bad-json bootstrap", 0 if ok4 else 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("SELFTEST PASS: %d" % len(passes))
    for p in passes:
        print("  + " + p)
    print("SELFTEST FAIL: %d" % len(fails))
    for f in fails:
        print("  - " + f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
