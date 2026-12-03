#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-multidoc-compare · 自检：空输入/坏 JSON/缺输入/最小合法/契约不完整 六场景。

用法:
  python3 -B scripts/selftest.py

仅依赖 Python 标准库；用临时目录构造夹具，不接触真实案例；全部通过时退出码 0。
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BOOTSTRAP = os.path.join(HERE, "bootstrap.py")
VERIFY = os.path.join(HERE, "verify.py")
PY = sys.executable or "python3"


def run(script, args):
    return subprocess.run([PY, "-B", script] + args,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def write(path, text=None, obj=None, binary=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if binary is not None:
        with open(path, "wb") as fh:
            fh.write(binary)
    elif obj is not None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False)
    else:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text or "")


def load_result(outdir):
    with open(os.path.join(outdir, "result.json"), encoding="utf-8") as fh:
        return json.load(fh)


def scenario(name, setup, expect_bootstrap, expect_status):
    with tempfile.TemporaryDirectory() as tmp:
        ind = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(ind)
        setup(ind)
        r = run(BOOTSTRAP, ["--input", ind, "--output", out, "--work", work])
        ok = r.returncode == expect_bootstrap
        status = None
        if os.path.isfile(os.path.join(out, "result.json")):
            try:
                status = load_result(out)["status"]
            except Exception:
                status = "INVALID_JSON"
        ok = ok and status == expect_status
        print("%-24s %s (exit=%d status=%s)"
              % (name, "PASS" if ok else "FAIL", r.returncode, status))
        if not ok:
            print(r.stderr.decode("utf-8", errors="replace"))
        return ok


def main():
    results = []

    results.append(scenario("empty_input", lambda d: None, 0, "insufficient_evidence"))
    results.append(scenario("bad_json",
                            lambda d: write(os.path.join(d, "case.json"), "{ not json"),
                            0, "input_error"))
    results.append(scenario("no_spec_with_pdf",
                            lambda d: write(os.path.join(d, "paper.pdf"),
                                            binary=b"%PDF-1.4\n%%fake"),
                            0, "insufficient_evidence"))

    def minimal(d):
        write(os.path.join(d, "case.json"), obj={
            "case_id": "demo-1",
            "output_contract": {"answer": None, "comparison_table": []}})
        write(os.path.join(d, "paper.pdf"), binary=b"%PDF-1.4\n%%fake")
    results.append(scenario("minimal_valid", minimal, 0, "partial"))

    # verify: contract 字段未填且未说明 -> 退出 1
    with tempfile.TemporaryDirectory() as tmp:
        ind = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(ind)
        write(os.path.join(ind, "case.json"), obj={
            "case_id": "demo-2", "output_contract": {"answer": None}})
        write(os.path.join(ind, "paper.pdf"), binary=b"%PDF-1.4\n%%fake")
        run(BOOTSTRAP, ["--input", ind, "--output", out, "--work", work])
        v = run(VERIFY, ["--input", ind, "--output", os.path.join(out, "result.json")])
        ok = v.returncode == 1
        print("%-24s %s (verify exit=%d)"
              % ("verify_unfilled", "PASS" if ok else "FAIL", v.returncode))
        results.append(ok)

    # verify: 补填后 -> 退出 0
    with tempfile.TemporaryDirectory() as tmp:
        ind = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(ind)
        write(os.path.join(ind, "case.json"), obj={
            "case_id": "demo-3", "output_contract": {"answer": None}})
        write(os.path.join(ind, "paper.pdf"), binary=b"%PDF-1.4\n%%fake")
        run(BOOTSTRAP, ["--input", ind, "--output", out, "--work", work])
        result = load_result(out)
        result["status"] = "ok"
        result["answer"] = {"judgment": "consistent", "statement": "demo"}
        result["comparison_matrix"] = {"schema_version": "1.0", "rows": []}
        result["sources"] = [{"source_document_id": "paper.pdf",
                              "paragraph_id": "p1.b1", "locator": "p1",
                              "quote": "demo"}]
        result["change_log"].append({"seq": 2, "ts": "t", "event": "fill",
                                     "detail": "demo"})
        with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        v = run(VERIFY, ["--input", ind, "--output", os.path.join(out, "result.json")])
        ok = v.returncode == 0
        print("%-24s %s (verify exit=%d)"
              % ("verify_filled", "PASS" if ok else "FAIL", v.returncode))
        if not ok:
            print(v.stdout.decode("utf-8", errors="replace"))
            print(v.stderr.decode("utf-8", errors="replace"))
        results.append(ok)

    print("-" * 60)
    print("selftest: %d/%d passed" % (sum(results), len(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
