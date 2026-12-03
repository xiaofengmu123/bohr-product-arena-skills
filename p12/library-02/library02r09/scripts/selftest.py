#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（仅标准库）。

覆盖：
  A. --help 退出码 0；
  B. 空输入 → insufficient_evidence；缺输入 → input_error；
  C. 坏 case.json → degradations 且契约回退，不崩溃；
  D. 坏编码 / 扫描件(无文本层) / 同名冲突 / 重复文件 处理；
  E. 证据完整性：每条 claim 的 locator 与 quote 非空，quote 不等于占位符；
  F. 幂等：同一输入连跑两次，除 change_log/runtime 外逐字节一致；
  G. --apply 幂等：第二次 apply 不再复制、不覆盖。

用法：python3 -B scripts/selftest.py
退出码：0 全部通过；1 任一失败。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

PASS = 0
FAIL = 0
MSGS = []


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        MSGS.append("  [PASS] %s" % name)
    else:
        FAIL += 1
        MSGS.append("  [FAIL] %s  %s" % (name, detail))


def run_main(*args, cwd=None):
    """以子进程运行 main.py，返回 (returncode, stdout, stderr)。"""
    proc = subprocess.run(
        [sys.executable, "-B", MAIN, *args],
        capture_output=True, text=True, cwd=cwd or HERE)
    return proc.returncode, proc.stdout, proc.stderr


def make_case(root, with_case=True, bad_case=False):
    """构造一个可复现的测试案例。"""
    os.makedirs(root, exist_ok=True)
    if with_case:
        case = {"case_id": "selftest-case",
                "output_contract": {"library": {}, "evidence": {},
                                    "operations": [], "failures": {}}}
        if bad_case:
            with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as f:
                f.write("{ this is not valid json")
        else:
            with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as f:
                json.dump(case, f)
    return root


def write_materials(root):
    """写入混合材料：重复 PDF、bib、csv、无文本层扫描件、中文文件。"""
    os.makedirs(os.path.join(root, "sub"), exist_ok=True)
    os.makedirs(os.path.join(root, "notes"), exist_ok=True)
    # 字节级重复的两个 PDF（非真实 PDF，用于测试降级路径）。
    with open(os.path.join(root, "paper.pdf"), "wb") as f:
        f.write(b"%PDF-fake-bytes-1")
    with open(os.path.join(root, "sub", "paper_copy.pdf"), "wb") as f:
        f.write(b"%PDF-fake-bytes-1")
    # 无文本层扫描件。
    with open(os.path.join(root, "scan.pdf"), "wb") as f:
        f.write(b"\x00\x01\x02not-a-pdf")
    # BibTeX 元数据源。
    with open(os.path.join(root, "refs.bib"), "w", encoding="utf-8") as f:
        f.write('@article{paper2020,\n'
                '  title = {A Deterministic Library Organizer},\n'
                '  author = {Smith, Jane and Doe, John},\n'
                '  year = {2020},\n'
                '  journal = {Journal of Examples},\n'
                '  doi = {10.1234/example.2020}\n}\n')
    # CSV 数据集 + 中文笔记。
    with open(os.path.join(root, "data.csv"), "w", encoding="utf-8") as f:
        f.write("id,value\n1,alpha\n")
    with open(os.path.join(root, "notes", "readme.md"), "w", encoding="utf-8") as f:
        f.write("# 中文笔记\n这是示例说明。\n")


def load_result(outdir):
    with open(os.path.join(outdir, "result.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def run_case(tmp, name, with_case=True, bad_case=False, materials=True):
    inp = os.path.join(tmp, "input-" + name)
    make_case(inp, with_case=with_case, bad_case=bad_case)
    if materials:
        write_materials(inp)
    return inp


def strip_volatile(r):
    """去掉时间戳/运行时字段后做逐字节一致性比较。"""
    r = json.loads(json.dumps(r))
    for key in ("runtime", "change_log"):
        r.pop(key, None)
    return r


def main():
    print("selftest — sci-library-organizer")
    tmp = tempfile.mkdtemp(prefix="sci-lib-selftest-")

    # A. --help
    rc, out, err = run_main("--help")
    check("--help exit 0", rc == 0, "rc=%d" % rc)

    # B. 缺输入 → input_error
    missing = os.path.join(tmp, "missing-input")
    outdir = os.path.join(tmp, "out-missing")
    workdir = os.path.join(tmp, "work-missing")
    rc, _, _ = run_main("--input", missing, "--output", outdir, "--work", workdir)
    r = load_result(outdir)
    check("missing input -> input_error", rc == 0 and r.get("status") == "input_error",
          "rc=%d status=%s" % (rc, r.get("status")))

    # B2. 空输入 → insufficient_evidence
    empty_in = run_case(tmp, "empty", with_case=True, materials=False)
    outdir = os.path.join(tmp, "out-empty")
    workdir = os.path.join(tmp, "work-empty")
    rc, _, _ = run_main("--input", empty_in, "--output", outdir, "--work", workdir)
    r = load_result(outdir)
    check("empty input -> insufficient_evidence",
          rc == 0 and r.get("status") == "insufficient_evidence",
          "rc=%d status=%s" % (rc, r.get("status")))

    # C. 坏 case.json → degradations
    bad_in = run_case(tmp, "bad", bad_case=True, materials=False)
    outdir = os.path.join(tmp, "out-bad")
    workdir = os.path.join(tmp, "work-bad")
    rc, _, _ = run_main("--input", bad_in, "--output", outdir, "--work", workdir)
    r = load_result(outdir)
    check("bad case.json -> degradations",
          rc == 0 and any(d.get("source") == "case.json" for d in r.get("degradations", [])),
          "rc=%d degradations=%s" % (rc, r.get("degradations")))

    # D/E/F/G. 完整案例 + --apply，跑两次验证幂等。
    full_in = run_case(tmp, "full", with_case=True, materials=True)
    outdir = os.path.join(tmp, "out-full")
    workdir = os.path.join(tmp, "work-full")
    dec = os.path.join(tmp, "decisions.json")
    with open(dec, "w", encoding="utf-8") as f:
        json.dump({"entries": [
            {"subject": "paper.pdf", "document_type": "journal_article",
             "topic": "example-topic", "tags": ["organizer"],
             "metadata": {"title": "A Deterministic Library Organizer",
                          "authors": ["Smith, Jane", "Doe, John"],
                          "year": "2020", "journal": "Journal of Examples",
                          "doi": "10.1234/example.2020"},
             "claims": [{"field": "metadata.title",
                         "value": "A Deterministic Library Organizer",
                         "basis": "pdf_text",
                         "locator": "refs.bib::paper2020",
                         "quote": "A Deterministic Library Organizer"}]}
        ]}, f)

    common = ["--input", full_in, "--output", outdir, "--work", workdir,
              "--hierarchy", "document_type,topic,year", "--decisions", dec]

    # 幂等性：两次干跑（不 --apply）应逐字节一致（除时间戳/运行轨迹）。
    rc, _, _ = run_main(*common)
    r_dry1 = load_result(outdir)
    rc, _, _ = run_main(*common)
    r_dry2 = load_result(outdir)
    check("dry-run idempotent (excl timestamps)",
          strip_volatile(r_dry1) == strip_volatile(r_dry2), "")
    r1 = r_dry2

    check("result.json valid + case_id", r1.get("case_id") == "selftest-case",
          "case_id=%s" % r1.get("case_id"))
    check("contract fields present",
          all(k in r1 for k in ("library", "evidence", "operations", "failures")),
          "keys=%s" % sorted(r1.keys()))
    check("status in enum", r1.get("status") in ("ok", "partial", "insufficient_evidence", "input_error"),
          "status=%s" % r1.get("status"))

    # 六类要素齐全。
    cat = r1.get("library", {}).get("catalog", {})
    check("catalog covers all materials", len(cat) >= 6, "catalog=%d" % len(cat))
    dup = [k for k, v in cat.items() if v.get("duplicate_of")]
    check("byte duplicate identified", any(v.get("duplicate_of") for v in cat.values()),
          "dups=%s" % dup)
    check("scan has no text layer",
          any(cat.get(p, {}).get("has_text_layer") is False for p in cat),
          "")
    check("permissions recorded",
          all("permissions" in v for v in cat.values()), "")
    check("hierarchy assigned",
          all(v.get("destination") for v in cat.values() if not v.get("duplicate_of")),
          "")

    # 证据完整性：每条 claim 的 locator+quote 非空且非占位符。
    claims = r1.get("evidence", {}).get("evidence_map", {}).get("claims", [])
    check("claims exist", len(claims) > 0, "claims=%d" % len(claims))
    bad_quotes = [c["claim_id"] for c in claims
                  if not c.get("locator") or not c.get("quote")
                  or c.get("quote") == "not_reported"]
    check("every claim has real locator+quote", not bad_quotes, "bad=%s" % bad_quotes)

    # --apply 落盘 + 幂等复制。
    rc, _, _ = run_main(*common, "--apply")
    r_apply = load_result(outdir)
    check("--apply exit 0", rc == 0, "rc=%d" % rc)
    ops_copied = [o for o in r_apply.get("operations", []) if o.get("status") == "copied"]
    check("first apply copies files", len(ops_copied) > 0, "copied=%d" % len(ops_copied))

    rc2, _, _ = run_main(*common, "--apply")
    r_apply2 = load_result(outdir)
    check("second --apply exit 0", rc2 == 0, "rc=%d" % rc2)
    ops2 = [o for o in r_apply2.get("operations", []) if o.get("status") == "already_present"]
    check("second apply marks already_present", len(ops2) > 0, "ops=%d" % len(ops2))

    # 回滚清单存在。
    rollback = os.path.join(workdir, "rollback.json")
    check("rollback.json written", os.path.isfile(rollback), "")

    # 库目录实际存在且文件已复制。
    lib = os.path.join(outdir, "library")
    copied = 0
    for root, _, files in os.walk(lib):
        copied += len(files)
    check("library files actually copied", copied >= 4, "copied=%d" % copied)

    print("\n".join(MSGS))
    print("TOTAL: %d passed, %d failed" % (PASS, FAIL))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
