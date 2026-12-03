#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 自检脚本（仅标准库）。

在临时目录构造小型输入，验证接口、稳定性、幂等与证据完整性。
退出码 0 表示全部通过；失败项打印明细并返回非 0。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(SCRIPT_DIR, "main.py")

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s %s%s" % ("[PASS]" if cond else "[FAIL]", name,
                       (" — " + detail) if detail else ""))


def run_main(args):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_sample_input(root):
    os.makedirs(os.path.join(root, "sub"), exist_ok=True)
    bib = ("@article{smith2020,\n  title={A Study of Materials},\n"
           "  author={Smith, John and Lee, Ana},\n  year={2020},\n"
           "  journal={Journal of Materials},\n  doi={10.1000/xyz123}}\n")
    with open(os.path.join(root, "refs.bib"), "w", encoding="utf-8") as f:
        f.write(bib)
    with open(os.path.join(root, "sub", "paper.txt"), "w", encoding="utf-8") as f:
        f.write("A Study of Materials\nJohn Smith, Ana Lee\n2020\n"
                "arXiv:2001.00001v1\n10.1000/xyz123\n"
                "deep learning, neural network, catalysis\n")
    # 字节级重复文件
    with open(os.path.join(root, "sub", "paper_copy.txt"), "w", encoding="utf-8") as f:
        f.write("A Study of Materials\nJohn Smith, Ana Lee\n2020\n"
                "arXiv:2001.00001v1\n10.1000/xyz123\n"
                "deep learning, neural network, catalysis\n")
    with open(os.path.join(root, "data.csv"), "w", encoding="utf-8") as f:
        f.write("x,y\n1,2\n3,4\n")
    with open(os.path.join(root, "notes.md"), "w", encoding="utf-8") as f:
        f.write("# Notes\nmachine learning regression\n")
    with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "case-self-001",
                   "output_contract": {"library": {}, "evidence": {},
                                       "operations": [], "failures": {}}}, f)


def test_help():
    p = run_main(["--help"])
    check("help exits 0", p.returncode == 0, "returncode=%d" % p.returncode)
    check("help prints usage", "usage:" in p.stdout.lower() or "usage" in p.stdout.lower())


def test_missing_input():
    with tempfile.TemporaryDirectory() as t:
        out, work = os.path.join(t, "o"), os.path.join(t, "w")
        p = run_main(["--input", os.path.join(t, "nope"),
                      "--output", out, "--work", work])
        check("missing input exits 0", p.returncode == 0)
        r = read_json(os.path.join(out, "result.json"))
        check("missing input -> input_error", r.get("status") == "input_error",
              r.get("status"))


def test_empty_input():
    with tempfile.TemporaryDirectory() as t:
        inp = os.path.join(t, "in"); os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "case-empty"}, f)
        out, work = os.path.join(t, "o"), os.path.join(t, "w")
        p = run_main(["--input", inp, "--output", out, "--work", work])
        check("empty input exits 0", p.returncode == 0)
        r = read_json(os.path.join(out, "result.json"))
        check("empty input -> insufficient_evidence",
              r.get("status") == "insufficient_evidence", r.get("status"))


def test_bad_json():
    with tempfile.TemporaryDirectory() as t:
        inp = os.path.join(t, "in"); os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")
        with open(os.path.join(inp, "a.txt"), "w", encoding="utf-8") as f:
            f.write("hello world\n")
        out, work = os.path.join(t, "o"), os.path.join(t, "w")
        p = run_main(["--input", inp, "--output", out, "--work", work])
        check("bad json exits 0", p.returncode == 0)
        r = read_json(os.path.join(out, "result.json"))
        check("bad json records degradation",
              any("case.json" in d.get("source", "") for d in r.get("degradations", [])))


def test_full_and_idempotent():
    with tempfile.TemporaryDirectory() as t:
        inp = os.path.join(t, "in"); os.makedirs(inp)
        build_sample_input(inp)
        out, work = os.path.join(t, "o"), os.path.join(t, "w")
        args = ["--input", inp, "--output", out, "--work", work,
                "--hierarchy", "document_type,year", "--apply"]
        p = run_main(args)
        check("full run exits 0", p.returncode == 0, p.stderr[:120])
        r = read_json(os.path.join(out, "result.json"))
        check("result has case_id", bool(r.get("case_id")))
        check("result has contract fields",
              all(k in r for k in ("library", "evidence", "operations", "failures")))
        check("result has extras", all(k in r for k in
              ("status", "sources", "uncertainty", "change_log")))
        claims = r.get("evidence", {}).get("claims", [])
        check("claims non-empty", len(claims) > 0)
        check("claims have locator+quote",
              all(c.get("locator") and c.get("quote") for c in claims))
        check("catalog covers all files",
              len(r["library"]["catalog"]) == 5,
              "catalog=%d" % len(r["library"]["catalog"]))
        dupes = [c for c in r["library"]["catalog"].values() if c.get("duplicate_of")]
        check("duplicate detected", len(dupes) == 1, "dupes=%d" % len(dupes))
        check("plan.json exists", os.path.isfile(os.path.join(out, "plan.json")))
        check("inventory/decisions/rollback exist",
              all(os.path.isfile(os.path.join(work, n)) for n in
                  ("inventory.json", "decisions.json", "rollback.json")))

        # 幂等：重跑一次，比较关键字段（不含时间戳）
        snap_a = json.dumps({
            "catalog": r["library"]["catalog"],
            "claims": r["evidence"]["claims"],
            "operations": [o for o in r["operations"] if o.get("state") != "verified"],
        }, sort_keys=True)
        p2 = run_main(args)
        r2 = read_json(os.path.join(out, "result.json"))
        snap_b = json.dumps({
            "catalog": r2["library"]["catalog"],
            "claims": r2["evidence"]["claims"],
            "operations": [o for o in r2["operations"] if o.get("state") != "verified"],
        }, sort_keys=True)
        check("idempotent (catalog/claims/operations identical)", snap_a == snap_b)


def main():
    print("sci-library-organizer selftest @ %s" % SCRIPT_DIR)
    test_help()
    test_missing_input()
    test_empty_input()
    test_bad_json()
    test_full_and_idempotent()
    print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
    if FAIL:
        print("failed:", ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
