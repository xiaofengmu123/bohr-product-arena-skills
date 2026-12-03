#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 包健壮性自检。

在系统临时目录构造输入，以子进程逐一运行 bootstrap.py 与 verify.py，断言退出码与
产物内容。覆盖: 空输入、坏 JSON、缺 case.json、缺输入目录、合法契约、重复运行确定性、
数值容差比对（命中/未命中）。全部通过退出 0，任一失败退出 1。

仅使用 Python 标准库；不产生正式案例产物，不伪造运行结果。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
BOOTSTRAP = os.path.join(SCRIPTS_DIR, "bootstrap.py")
VERIFY = os.path.join(SCRIPTS_DIR, "verify.py")


def run(script, *args):
    return subprocess.run([sys.executable, "-B", script] + list(args),
                          capture_output=True, text=True)


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def strip_runtime(obj):
    obj = json.loads(json.dumps(obj))
    rt = obj.get("runtime")
    if isinstance(rt, dict):
        rt.pop("started_at", None)
    return obj


def run_bootstrap(indir, outdir, workdir):
    return run(BOOTSTRAP, "--input", indir, "--output", outdir, "--work", workdir)


def result_of(outdir):
    return load_json(os.path.join(outdir, "result.json"))


def test_empty_input(tmp):
    indir = os.path.join(tmp, "empty")
    os.makedirs(indir)
    r = run_bootstrap(indir, os.path.join(tmp, "o_empty"), os.path.join(tmp, "w_empty"))
    if r.returncode != 0:
        return False, "exit=%d" % r.returncode
    return result_of(os.path.join(tmp, "o_empty")).get("status") == "insufficient_evidence", "status"


def test_bad_json(tmp):
    indir = os.path.join(tmp, "badjson")
    write(os.path.join(indir, "case.json"), "{not valid json")
    r = run_bootstrap(indir, os.path.join(tmp, "o_bad"), os.path.join(tmp, "w_bad"))
    if r.returncode != 0:
        return False, "exit=%d" % r.returncode
    res = result_of(os.path.join(tmp, "o_bad"))
    return res.get("status") == "input_error" and res.get("errors"), "status"


def test_missing_case_json(tmp):
    indir = os.path.join(tmp, "nocase")
    write(os.path.join(indir, "task.md"), "# 任务\n无 case.json\n")
    r = run_bootstrap(indir, os.path.join(tmp, "o_nocase"), os.path.join(tmp, "w_nocase"))
    if r.returncode != 0:
        return False, "exit=%d" % r.returncode
    return result_of(os.path.join(tmp, "o_nocase")).get("status") == "insufficient_evidence", "status"


def test_missing_input_dir(tmp):
    r = run_bootstrap(os.path.join(tmp, "nope"), os.path.join(tmp, "o_nope"), os.path.join(tmp, "w_nope"))
    if r.returncode != 0:
        return False, "exit=%d" % r.returncode
    return result_of(os.path.join(tmp, "o_nope")).get("status") == "insufficient_evidence", "status"


def test_valid_contract(tmp):
    indir = os.path.join(tmp, "valid")
    write(os.path.join(indir, "case.json"),
          json.dumps({"case_id": "case-1", "output_contract": {"answer": None, "metric": None}}))
    write(os.path.join(indir, "task.md"), "# 复现任务\n")
    outdir = os.path.join(tmp, "o_valid")
    r = run_bootstrap(indir, outdir, os.path.join(tmp, "w_valid"))
    if r.returncode != 0:
        return False, "bootstrap exit=%d" % r.returncode
    res = result_of(outdir)
    for f in ("answer", "metric"):
        if f not in res:
            return False, "missing contract field %s" % f
    v = run(VERIFY, "validate", "--case", os.path.join(indir, "case.json"),
            "--result", os.path.join(outdir, "result.json"))
    return v.returncode == 0, "verify exit=%d" % v.returncode


def test_determinism(tmp):
    indir = os.path.join(tmp, "det")
    write(os.path.join(indir, "case.json"),
          json.dumps({"case_id": "case-d", "output_contract": ["answer"]}))
    o1, o2 = os.path.join(tmp, "o_d1"), os.path.join(tmp, "o_d2")
    run_bootstrap(indir, o1, os.path.join(tmp, "w_d1"))
    run_bootstrap(indir, o2, os.path.join(tmp, "w_d2"))
    a = strip_runtime(result_of(o1))
    b = strip_runtime(result_of(o2))
    return a == b, "identical-modulo-timestamp"


def test_compare_match(tmp):
    r = run(VERIFY, "compare", "--ref", "0.835", "--got", "0.831", "--tol", "0.01", "--mode", "abs")
    if r.returncode != 0:
        return False, "exit=%d" % r.returncode
    v = json.loads(r.stdout)
    return v.get("verdict") == "match", v.get("verdict")


def test_compare_mismatch(tmp):
    r = run(VERIFY, "compare", "--ref", "0.835", "--got", "0.71", "--tol", "0.01", "--mode", "abs")
    if r.returncode != 0:
        return False, "exit=%d" % r.returncode
    v = json.loads(r.stdout)
    return v.get("verdict") == "mismatch", v.get("verdict")


def main():
    tests = [
        ("empty_input", test_empty_input),
        ("bad_json", test_bad_json),
        ("missing_case_json", test_missing_case_json),
        ("missing_input_dir", test_missing_input_dir),
        ("valid_contract", test_valid_contract),
        ("determinism", test_determinism),
        ("compare_match", test_compare_match),
        ("compare_mismatch", test_compare_mismatch),
    ]
    tmp = tempfile.mkdtemp(prefix="repro-selftest-")
    passed = 0
    try:
        for name, fn in tests:
            try:
                ok, detail = fn(tmp)
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, "exception %r" % exc
            print("[%s] %-20s %s" % ("PASS" if ok else "FAIL", name, detail))
            passed += 1 if ok else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("selftest: %d/%d passed" % (passed, len(tests)))
    return 0 if passed == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
