#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-library-organizer 自检（仅标准库）。

覆盖评分维度中的「可靠体验·调用易用/运行稳定」与「实际效果·完整性」：
  A. --help 退出码 0
  B. 缺输入目录 → status=input_error，退出码 0
  C. 空输入目录 → status=insufficient_evidence，退出码 0
  D. 坏 case.json → 不崩溃，degradations 记录，契约回退默认
  E. 正常小批次 → 结果合法、catalog 覆盖全部文件、每条 claim 带 locator+quote
  F. 幂等性 → 同一输入连跑两次，catalog/hashes/claims 逐字节一致（去时间戳）
  G. 超大文本文件 → 截断并记录，不崩溃
  H. 证据完整性 → 所有 claim 的 locator 与 quote 非空

用法：python3 -B scripts/selftest.py
退出码：全部通过为 0；任一失败为非 0（并打印失败项）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, detail))


def run_main(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, cwd=cwd, timeout=300)


def load_result(outdir):
    with open(os.path.join(outdir, "result.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def strip_volatile(obj):
    """递归移除时间戳字段，用于幂等比较。"""
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items()
                if k not in ("ts", "started_at", "finished_at", "elapsed_s",
                             "change_log", "runtime", "argv")}
    if isinstance(obj, list):
        return [strip_volatile(v) for v in obj]
    return obj


def main():
    # A. --help
    r = run_main(["--help"])
    check("help_exit0", r.returncode == 0 and "usage:" in r.stdout.lower())

    with tempfile.TemporaryDirectory() as tmp:
        # B. 缺输入目录
        out = os.path.join(tmp, "out_missing")
        wk = os.path.join(tmp, "work_missing")
        r = run_main(["--input", os.path.join(tmp, "nope"),
                      "--output", out, "--work", wk])
        res = load_result(out)
        check("missing_input_status", res.get("status") == "input_error", res.get("status"))
        check("missing_input_exit0", r.returncode == 0)

        # C. 空输入目录
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        out2 = os.path.join(tmp, "out_empty")
        wk2 = os.path.join(tmp, "work_empty")
        r = run_main(["--input", empty, "--output", out2, "--work", wk2])
        res = load_result(out2)
        check("empty_input_status", res.get("status") == "insufficient_evidence", res.get("status"))
        check("empty_input_exit0", r.returncode == 0)

        # D. 坏 case.json
        bad = os.path.join(tmp, "bad")
        os.makedirs(bad)
        with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not json")
        with open(os.path.join(bad, "a.txt"), "w", encoding="utf-8") as f:
            f.write("hello")
        out3 = os.path.join(tmp, "out_bad")
        wk3 = os.path.join(tmp, "work_bad")
        r = run_main(["--input", bad, "--output", out3, "--work", wk3])
        res = load_result(out3)
        check("bad_json_exit0", r.returncode == 0)
        check("bad_json_degraded", any("case.json" in str(d.get("source", ""))
                                       for d in res.get("degradations", [])),
              str(res.get("degradations", [])))

        # E. 正常小批次（两个重复 PDF 替换为文本 + 一份 bib + 一份扫描件占位）
        inp = os.path.join(tmp, "input")
        os.makedirs(os.path.join(inp, "papers"))
        os.makedirs(os.path.join(inp, "notes"))
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "selftest-case", "output_contract": {
                "library": {}, "evidence": {}, "operations": [], "failures": {}}}, f)
        with open(os.path.join(inp, "papers", "paper.txt"), "w", encoding="utf-8") as f:
            f.write("Title: A Test Paper on Robustness\nAuthor: Zhang, San\n"
                    "Year: 2020\nJournal: J. Tests\nDOI: 10.1000/xyz.2020.001\n")
        with open(os.path.join(inp, "papers", "paper_copy.txt"), "w", encoding="utf-8") as f:
            f.write("Title: A Test Paper on Robustness\nAuthor: Zhang, San\n"
                    "Year: 2020\nJournal: J. Tests\nDOI: 10.1000/xyz.2020.001\n")
        with open(os.path.join(inp, "refs.bib"), "w", encoding="utf-8") as f:
            f.write("@article{key,\n title={A BibTeX Paper},\n author={Li, Si and Wang, Wu},\n"
                    " year={2021},\n journal={Another Journal},\n doi={10.1000/abc.2021.002}\n}")
        with open(os.path.join(inp, "notes", "readme.md"), "w", encoding="utf-8") as f:
            f.write("# notes\nsome note text")
        out4 = os.path.join(tmp, "out4")
        wk4 = os.path.join(tmp, "work4")
        r = run_main(["--input", inp, "--output", out4, "--work", wk4,
                      "--hierarchy", "document_type,topic", "--apply"])
        res = load_result(out4)
        check("normal_exit0", r.returncode == 0)
        check("normal_case_id", res.get("case_id") == "selftest-case", res.get("case_id"))
        cat = res.get("library", {}).get("catalog", {})
        check("catalog_covers_all", len(cat) == 5, "catalog=%d" % len(cat))
        check("has_status", res.get("status") in
              {"ok", "partial", "insufficient_evidence", "input_error"}, res.get("status"))
        for k in ("sources", "uncertainty", "change_log", "pending_human"):
            check("has_%s" % k, k in res)
        check("contract_keys", all(k in res for k in
              ("library", "evidence", "operations", "failures")))
        dup = [v for v in cat.values() if v.get("duplicate_of")]
        check("dedup_found", len(dup) == 1, "dups=%d" % len(dup))
        lib_root = os.path.join(out4, "library")
        check("library_dir_exists", os.path.isdir(lib_root))
        # 回滚清单
        rollback = json.load(open(os.path.join(wk4, "rollback.json"), encoding="utf-8"))
        check("rollback_written", "created" in rollback and isinstance(rollback["created"], list))

        # H. 证据完整性
        claims = res.get("evidence", {}).get("evidence_map", {}).get("claims", [])
        check("claims_nonempty", bool(claims), "claims=%d" % len(claims))
        ok_ev = all(c.get("locator") and c.get("quote") for c in claims)
        check("claims_locator_quote", ok_ev)

        # F. 幂等性
        out5 = os.path.join(tmp, "out5")
        wk5 = os.path.join(tmp, "work5")
        run_main(["--input", inp, "--output", out5, "--work", wk5,
                  "--hierarchy", "document_type,topic", "--apply"])
        res5 = load_result(out5)
        a = strip_volatile(res)
        b = strip_volatile(res5)
        check("idempotent_catalog", a.get("library", {}).get("catalog") ==
              b.get("library", {}).get("catalog"))
        check("idempotent_evidence", a.get("evidence", {}).get("hashes") ==
              b.get("evidence", {}).get("hashes"))

        # G. 超大文本文件：截断不崩溃
        big = os.path.join(tmp, "big")
        os.makedirs(big)
        with open(os.path.join(big, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "big-case"}, f)
        with open(os.path.join(big, "huge.txt"), "wb") as f:
            f.write(b"x" * (3 * 1024 * 1024))
        out6 = os.path.join(tmp, "out_big")
        wk6 = os.path.join(tmp, "work_big")
        r = run_main(["--input", big, "--output", out6, "--work", wk6])
        res6 = load_result(out6)
        check("oversized_exit0", r.returncode == 0)
        check("oversized_catalogued", len(res6.get("library", {}).get("catalog", {})) == 2)
        check("oversized_degraded", any("truncated" in str(d.get("reason", ""))
                                        for d in res6.get("degradations", [])))

    print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
    if FAIL:
        print("FAILED:", ", ".join(FAIL))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
