#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 自检：验证 bootstrap 的早落盘与降级路径。

在临时目录中构造四类场景，分别调用 bootstrap 与 verify：
  1. 空输入目录         -> insufficient_evidence，result.json 合法；
  2. 坏 JSON case.json  -> input_error，仍写合法 result.json；
  3. 缺 case.json 但有 workorder + 假 PDF -> partial/insufficient_evidence 合法；
  4. 完整合成输入       -> partial 骨架，矩阵行数 = 论文数。

全部通过退出码 0；任一失败退出码 1。仅依赖 Python 标准库。
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BOOTSTRAP = os.path.join(HERE, "bootstrap.py")
VERIFY = os.path.join(HERE, "verify.py")

SAMPLE_WORKORDER = {
    "task": "compare dye removal efficiency",
    "papers": [
        {"source_document_id": "paper-a", "file": "a.pdf"},
        {"source_document_id": "paper-b", "file": "b.pdf"},
    ],
    "compare_fields": ["material", "pollutant", "metric", "units", "conclusion"],
}

FAKE_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def run_bootstrap(input_dir, output_dir, work_dir):
    proc = subprocess.run(
        [sys.executable, "-B", BOOTSTRAP,
         "--input", input_dir, "--output", output_dir, "--work", work_dir],
        capture_output=True, text=True,
    )
    return proc.returncode, proc.stderr


def run_verify(result_path, case_path):
    cmd = [sys.executable, "-B", VERIFY, "--output", result_path]
    if case_path:
        cmd += ["--input", case_path]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, proc.stderr


def load_result(output_dir):
    with open(os.path.join(output_dir, "result.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def scenario_empty(tmp):
    base = os.path.join(tmp, "empty")
    inp, out, work = base + "/input", base + "/output", base + "/work"
    os.makedirs(inp)
    rc, err = run_bootstrap(inp, out, work)
    r = load_result(out)
    ok = rc == 0 and r.get("status") == "insufficient_evidence" and r.get("case_id") is not None
    return "empty_input", ok, rc, err, r.get("status")


def scenario_bad_json(tmp):
    base = os.path.join(tmp, "badjson")
    inp, out, work = base + "/input", base + "/output", base + "/work"
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ this is not json")
    rc, err = run_bootstrap(inp, out, work)
    r = load_result(out)
    ok = rc == 0 and r.get("status") == "input_error"
    return "bad_json", ok, rc, err, r.get("status")


def scenario_missing_case(tmp):
    base = os.path.join(tmp, "missingcase")
    inp, out, work = base + "/input", base + "/output", base + "/work"
    os.makedirs(inp)
    with open(os.path.join(inp, "comparison-workorder.json"), "w", encoding="utf-8") as fh:
        json.dump(SAMPLE_WORKORDER, fh)
    with open(os.path.join(inp, "a.pdf"), "wb") as fh:
        fh.write(FAKE_PDF)
    with open(os.path.join(inp, "b.pdf"), "wb") as fh:
        fh.write(FAKE_PDF)
    rc, err = run_bootstrap(inp, out, work)
    r = load_result(out)
    ok = rc == 0 and len(r.get("comparison_matrix", [])) == 2
    return "missing_case", ok, rc, err, r.get("status")


def scenario_full(tmp):
    base = os.path.join(tmp, "full")
    inp, out, work = base + "/input", base + "/output", base + "/work"
    os.makedirs(inp)
    case = {"case_id": "case-selftest", "output_contract": {"answer": None, "matrix": []}}
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# selftest task\n")
    with open(os.path.join(inp, "comparison-workorder.json"), "w", encoding="utf-8") as fh:
        json.dump(SAMPLE_WORKORDER, fh)
    for name in ("a.pdf", "b.pdf"):
        with open(os.path.join(inp, name), "wb") as fh:
            fh.write(FAKE_PDF)
    rc, err = run_bootstrap(inp, out, work)
    r = load_result(out)
    vrc, verr = run_verify(os.path.join(out, "result.json"), os.path.join(inp, "case.json"))
    ok = (rc == 0 and vrc == 0
          and r.get("case_id") == "case-selftest"
          and "answer" in r and "matrix" in r
          and len(r.get("comparison_matrix", [])) == 2)
    return "full", ok, (rc, vrc), (err + verr), r.get("status")


def main():
    results = []
    with tempfile.TemporaryDirectory(prefix="sci-multidoc-selftest-") as tmp:
        for fn in (scenario_empty, scenario_bad_json, scenario_missing_case, scenario_full):
            name, ok, rc, err, status = fn(tmp)
            results.append((name, ok, rc, err, status))
            print("%-14s %s rc=%s status=%s" % (name, "PASS" if ok else "FAIL", rc, status))

    failed = [r for r in results if not r[1]]
    if failed:
        for name, ok, rc, err, status in failed:
            print("FAILED %s: rc=%s status=%s\n%s" % (name, rc, status, err), file=sys.stderr)
        print("selftest: %d/%d failed" % (len(failed), len(results)), file=sys.stderr)
        return 1
    print("selftest: all %d scenarios pass" % len(results), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
