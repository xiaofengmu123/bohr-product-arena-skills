#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selftest：在临时目录跑 discover/skeleton/index/validate 的降级与正常路径。

覆盖：--help、空输入、坏 JSON、缺 output_contract、正常小材料。全部输入均在
tempfile 下即时构造，不预写任何正式测试产物。退出码 0=全部通过。
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args):
    return subprocess.run(
        [sys.executable, "-B", MAIN] + args,
        capture_output=True, text=True,
    )


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def case_env(root, case_text=None, material=None):
    """构造一个最小 case 环境，返回 (input, output, work) 目录。"""
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    for d in (inp, out, work):
        os.makedirs(d, exist_ok=True)
    if case_text is not None:
        write(os.path.join(inp, "case.json"), case_text)
    if material is not None:
        write(os.path.join(inp, "materials", "paper.md"), material)
    return inp, out, work


def main():
    results = []

    def check(name, cond, detail=""):
        results.append((name, bool(cond), detail))
        print(("PASS  " if cond else "FAIL  ") + name
              + (("  -> " + detail) if detail else ""))

    # 1. --help 退出码 0
    check("help_exit_0", run(["--help"]).returncode == 0)

    root = tempfile.mkdtemp(prefix="nanopub-selftest-")

    # 2. 空输入目录
    inp, out, work = case_env(os.path.join(root, "empty"))
    codes = []
    for cmd in (["discover", "--input", inp, "--work", work],
                ["skeleton", "--input", inp, "--output", out, "--work", work],
                ["index", "--input", inp, "--work", work],
                ["validate", "--input", inp, "--output", out, "--work", work]):
        codes.append(run(cmd).returncode)
    r = load(os.path.join(out, "result.json"))
    check("empty_all_exit_0", all(c == 0 for c in codes),
          f"codes={codes}")
    check("empty_has_case_and_status", bool(r.get("case_id")) and r.get("status") in
          {"insufficient_evidence", "input_error", "partial", "ok"},
          f"status={r.get('status')}")

    # 3. 坏 JSON
    inp, out, work = case_env(os.path.join(root, "badjson"),
                              case_text="{not valid json")
    run(["discover", "--input", inp, "--work", work])
    code = run(["skeleton", "--input", inp, "--output", out, "--work", work]).returncode
    r = load(os.path.join(out, "result.json"))
    check("badjson_exit_0", code == 0)
    check("badjson_status", r.get("status") == "input_error" and r.get("errors"),
          f"status={r.get('status')} errors={len(r.get('errors', []))}")

    # 4. 缺 output_contract → 回退标准结构
    inp, out, work = case_env(os.path.join(root, "nocontract"),
                              case_text='{"case_id": "c-1"}',
                              material="# Intro\n\nThis is a claim.\n")
    run(["discover", "--input", inp, "--work", work])
    run(["skeleton", "--input", inp, "--output", out, "--work", work])
    r = load(os.path.join(out, "result.json"))
    check("fallback_assertions", "assertions" in r and r["assertions"] == [])
    check("fallback_summary", "answer_summary" in r and r["answer_summary"] is None)
    check("fallback_noted", any(d.get("reason") == "output_contract_missing"
                                for d in r.get("degradations", [])))

    # 5. 正常小材料 + 契约
    inp, out, work = case_env(os.path.join(root, "normal"),
                              case_text='{"case_id": "c-2", '
                                        '"output_contract": {"findings": {"type": "array"}, '
                                        '"title": {"type": "string"}}}',
                              material="# Paper\n\nA first result sentence.\n\nA second result sentence.\n")
    run(["discover", "--input", inp, "--work", work])
    run(["skeleton", "--input", inp, "--output", out, "--work", work])
    code = run(["index", "--input", inp, "--work", work]).returncode
    r = load(os.path.join(out, "result.json"))
    manifest = load(os.path.join(work, "input_manifest.json"))
    corpus = os.path.join(work, "evidence_corpus.jsonl")
    n_corpus = sum(1 for _ in open(corpus, encoding="utf-8")) if os.path.isfile(corpus) else 0
    check("normal_index", code == 0 and n_corpus >= 2, f"corpus={n_corpus}")
    check("normal_contract_fields", r.get("findings") == [] and r.get("title") is None)
    check("normal_material_found", "materials/paper.md" in manifest.get("materials", []))
    code = run(["validate", "--input", inp, "--output", out, "--work", work]).returncode
    check("normal_validate_gate", code == 0)

    n_pass = sum(1 for _, ok, _ in results if ok)
    n_total = len(results)
    print(f"\n{n_pass}/{n_total} passed")
    return 0 if n_pass == n_total else 1


if __name__ == "__main__":
    sys.exit(main())
