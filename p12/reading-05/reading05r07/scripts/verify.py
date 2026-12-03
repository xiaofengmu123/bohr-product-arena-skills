#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 阶段 3：契约校验 + 自检（selftest）。

用法:
    # 校验 result.json 是否满足 output_contract
    python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
    # 运行鲁棒性自检（空输入/坏 JSON/超大文件/有效 MathML/缺参数/契约校验）
    python3 -B scripts/verify.py --selftest

校验项:
    - result.json 存在且为合法 JSON
    - case_id（字符串）、status（四态之一）、change_log（非空数组）
    - output_contract 全部字段回填（允许值为 null/[]）
    - sources 每项含 locator + quote
    - uncertainty 含 not_reported / conflicts / low_confidence
    - pending_human / errors / degradations / limitations 字段存在

退出码: 0 = 通过；1 = 有未修复问题。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile

VERSION = "2.0.0"
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def _read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def verify_contract(result, contract):
    issues = []
    if not isinstance(result, dict):
        return ["result 不是 JSON 对象"]
    if not isinstance(result.get("case_id"), str) or not result.get("case_id"):
        issues.append("缺 case_id（字符串）")
    if result.get("status") not in ALLOWED_STATUS:
        issues.append(f"status 非法: {result.get('status')!r}")
    for key in (contract or {}):
        if key not in result:
            issues.append(f"output_contract 字段缺失: {key}")
    if not isinstance(result.get("sources"), list):
        issues.append("sources 不是数组")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
                issues.append(f"sources[{i}] 缺 locator/quote")
    u = result.get("uncertainty") or {}
    for k in ("not_reported", "conflicts", "low_confidence"):
        if not isinstance(u.get(k), list):
            issues.append(f"uncertainty 缺 {k} 数组")
    for k in ("pending_human", "errors", "degradations", "limitations"):
        if not isinstance(result.get(k), list):
            issues.append(f"{k} 字段缺失或不是数组")
    if not isinstance(result.get("change_log"), list) or not result.get("change_log"):
        issues.append("change_log 缺失或为空")
    return issues


def _run(argv, cwd=None):
    return subprocess.run([sys.executable, "-B", *argv], cwd=cwd,
                          capture_output=True, text=True, timeout=120)


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


SAMPLE_MATHML = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns:m="http://www.w3.org/1998/Math/MathML">
  <m:math id="eq1"><m:mrow>
    <m:mi>α</m:mi><m:mo>=</m:mo>
    <m:mfrac><m:mrow><m:mi>a</m:mi></m:mrow><m:mrow><m:mi>b</m:mi></m:mrow></m:mfrac>
  </m:mrow></m:math>
  <m:math id="eq2"><m:mrow>
    <m:mi>x</m:mi><m:msubsup><m:mi>y</m:mi><m:mi>i</m:mi><m:mn>2</m:mn></m:msubsup>
  </m:mrow></m:math>
  <m:math id="eq3"><m:mrow>
    <m:mn>1</m:mn><m:mo>+</m:mo>
    <m:mfrac><m:mn>1</m:mn><m:mn>2</m:mn></m:mfrac>
  </m:mrow></m:math>
</article>
"""


def selftest() -> int:
    bootstrap = os.path.join(SCRIPT_DIR, "bootstrap.py")
    formulas = os.path.join(SCRIPT_DIR, "formulas.py")
    verify = os.path.join(SCRIPT_DIR, "verify.py")
    results = []

    def report(name, ok, detail=""):
        results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    # ---- 0. --help 与缺参数默认值 ----
    for name, path in (("bootstrap", bootstrap), ("formulas", formulas), ("verify", verify)):
        p = _run([path, "--help"])
        ok = p.returncode == 0 and "usage" in p.stdout.lower()
        report(f"{name} --help", ok, f"rc={p.returncode}")
    p = _run([bootstrap, "--help"])
    defaults_ok = all(s in p.stdout for s in ("/input", "/app/output", "/app/work"))
    report("缺参数默认值", defaults_ok, "argparse 默认 /input /app/output /app/work")

    with tempfile.TemporaryDirectory(prefix="sci-skill-selftest-") as td:
        # ---- 1. 空输入目录 ----
        d_in = os.path.join(td, "empty_in")
        d_out = os.path.join(td, "empty_out")
        d_work = os.path.join(td, "empty_work")
        os.makedirs(d_in)
        p = _run([bootstrap, "--input", d_in, "--output", d_out, "--work", d_work])
        r = _read_json(os.path.join(d_out, "result.json"))
        ok = (p.returncode == 0 and r.get("status") == "insufficient_evidence"
              and r.get("case_id") == "unknown" and isinstance(r.get("change_log"), list))
        report("空输入目录降级", ok, f"status={r.get('status')}")

        # ---- 2. 坏 JSON case.json（同时有有效 MathML）----
        d_in = os.path.join(td, "badjson_in")
        d_out = os.path.join(td, "badjson_out")
        d_work = os.path.join(td, "badjson_work")
        os.makedirs(d_in)
        _write(os.path.join(d_in, "case.json"), "{ this is not valid json {{{")
        _write(os.path.join(d_in, "source-formulas.xml"), SAMPLE_MATHML)
        p = _run([bootstrap, "--input", d_in, "--output", d_out, "--work", d_work])
        r = _read_json(os.path.join(d_out, "result.json"))
        p2 = _run([formulas, "--input", d_in, "--output", d_out, "--work", d_work])
        r2 = _read_json(os.path.join(d_out, "result.json"))
        ok = (p.returncode == 0 and r.get("status") == "input_error"
              and r2.get("case_id") == "unknown"
              and len(r2.get("parsed", {}).get("formulas", [])) == 3)
        report("坏 JSON 降级且继续提取", ok, f"status={r.get('status')} formulas={len(r2.get('parsed', {}).get('formulas', []))}")

        # ---- 3. 有效 MathML：LaTeX 还原 + 数值核验 ----
        d_in = os.path.join(td, "valid_in")
        d_out = os.path.join(td, "valid_out")
        d_work = os.path.join(td, "valid_work")
        os.makedirs(d_in)
        os.makedirs(d_work, exist_ok=True)
        _write(os.path.join(d_in, "case.json"),
               json.dumps({"case_id": "selftest-case", "output_contract": {"answer": None}}))
        _write(os.path.join(d_in, "source-formulas.xml"), SAMPLE_MATHML)
        _write(os.path.join(d_work, "substitutions.json"),
               json.dumps({"a": {"value": 6, "unit": "m"}, "b": {"value": 3, "unit": "s"}}))
        _write(os.path.join(d_work, "expected.json"), json.dumps({"eq3": {"value": 1.5}}))
        _run([bootstrap, "--input", d_in, "--output", d_out, "--work", d_work])
        _run([formulas, "--input", d_in, "--output", d_out, "--work", d_work,
              "--substitutions", os.path.join(d_work, "substitutions.json"),
              "--expected", os.path.join(d_work, "expected.json")])
        r = _read_json(os.path.join(d_out, "result.json"))
        parsed = r.get("parsed", {})
        latexes = {f["id"]: f["latex"] for f in parsed.get("formulas", [])}
        checked = {c["id"]: c for c in parsed.get("verification", {}).get("checked", [])}
        ok = (r.get("status") == "partial"
              and "\\frac" in latexes.get("eq1", "")
              and "_" in latexes.get("eq2", "") and "^" in latexes.get("eq2", "")
              and "\\alpha" in latexes.get("eq1", "")
              and checked.get("eq3", {}).get("match") is True
              and abs(checked["eq3"]["value"] - 1.5) < 1e-9
              and any(v.get("provenance") == "assumed" and v.get("symbol") == "α"
                      for v in parsed.get("variables", [])))
        detail = f"latex(eq1)={latexes.get('eq1','')} eq3={checked.get('eq3',{}).get('value')}"
        report("有效 MathML 提取/LaTeX/核验", ok, detail)

        # ---- 4. 超大文件跳过 ----
        d_in = os.path.join(td, "big_in")
        d_out = os.path.join(td, "big_out")
        d_work = os.path.join(td, "big_work")
        os.makedirs(d_in)
        _write(os.path.join(d_in, "case.json"), json.dumps({"case_id": "big", "output_contract": {"answer": None}}))
        with open(os.path.join(d_in, "huge.pdf"), "wb") as fh:
            fh.write(b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024 + 10))
        p = _run([bootstrap, "--input", d_in, "--output", d_out, "--work", d_work])
        r = _read_json(os.path.join(d_out, "result.json"))
        ok = (p.returncode == 0 and r.get("status") in ("partial", "ok")
              and any("超大文件" in d for d in r.get("degradations", [])))
        report("超大文件跳过并记录", ok, f"degradations={len(r.get('degradations', []))}")

        # ---- 5. 契约校验：缺字段 -> 非零退出；修复 -> 0 ----
        d_out = os.path.join(td, "contract_out")
        os.makedirs(d_out)
        bad = {"case_id": "x", "status": "ok", "sources": [],
               "uncertainty": {"not_reported": []}, "change_log": [{}]}
        _write(os.path.join(d_out, "result.json"), json.dumps(bad))
        case_path = os.path.join(d_in, "case.json")  # 复用有效 case
        p = _run([verify, "--input", case_path, "--output", os.path.join(d_out, "result.json")])
        ok_bad = p.returncode != 0
        # 修复为完整
        good = {
            "case_id": "x", "status": "ok", "answer": None, "sources": [],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "pending_human": [], "errors": [], "degradations": [], "limitations": [],
            "change_log": [{"ts": "t", "event": "e", "detail": ""}],
        }
        _write(os.path.join(d_out, "result.json"), json.dumps(good))
        p2 = _run([verify, "--input", case_path, "--output", os.path.join(d_out, "result.json")])
        report("契约校验（缺字段报错/完整通过）", ok_bad and p2.returncode == 0,
               f"bad_rc={p.returncode} good_rc={p2.returncode}")

    fails = [n for n, ok, _ in results if not ok]
    print(f"\n[selftest] {len(results) - len(fails)}/{len(results)} 通过")
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="result.json 契约校验与自检")
    ap.add_argument("--input", default="/input/case.json", help="case.json 路径")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json 路径")
    ap.add_argument("--selftest", action="store_true", help="运行鲁棒性自检")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    contract = {}
    if os.path.isfile(args.input):
        try:
            case = _read_json(args.input)
            contract = case.get("output_contract") or {}
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[verify] 警告：无法读取 case.json（{exc}），仅校验骨架字段", file=sys.stderr)
    else:
        print(f"[verify] 警告：未找到 {args.input}，仅校验骨架字段", file=sys.stderr)

    if not os.path.isfile(args.output):
        print("[verify] FAIL：result.json 不存在")
        return 1
    try:
        result = _read_json(args.output)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[verify] FAIL：result.json 解析失败: {exc}")
        return 1

    issues = verify_contract(result, contract)
    if issues:
        for i in issues:
            print(f"[verify] FAIL：{i}")
        return 1
    print(f"[verify] OK：case_id={result.get('case_id')} status={result.get('status')} "
          f"contract_fields={len(contract)} sources={len(result.get('sources', []))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
