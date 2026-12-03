#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（仅标准库，退出码 0=通过）。

覆盖：--help、空输入、缺输入、坏 JSON、完整整理、证据完整性、幂等。
用法：python3 -B scripts/selftest.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main  # noqa: E402
import core as ci  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL") + "  " + name + (f"  [{detail}]" if detail else ""))


def read_result(out):
    p = os.path.join(out, "result.json")
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def make_case(root):
    """造一个最小案例：bib + 文本笔记 + 无文本层伪 PDF + 副本。"""
    case = os.path.join(root, "case.json")
    with open(case, "w", encoding="utf-8") as f:
        json.dump({"case_id": "selftest-case",
                   "output_contract": {"library": {}, "evidence": {}, "operations": [], "failures": {}}}, f)
    mats = os.path.join(root, "materials", "papers")
    os.makedirs(mats, exist_ok=True)
    bib = os.path.join(mats, "refs.bib")
    with open(bib, "w", encoding="utf-8") as f:
        f.write("@article{smith2023,\n"
                "  title={A Reproducible Method for Data Organization},\n"
                "  author={Smith, Alice and Jones, Bob},\n"
                "  journal={Journal of Reproducible Research},\n"
                "  year={2023}, doi={10.1234/example.2023}, keywords={data organization; metadata}\n}\n")
    shutil.copy2(bib, os.path.join(mats, "refs_copy.bib"))
    note = os.path.join(mats, "notes", "readme.md")
    os.makedirs(os.path.dirname(note), exist_ok=True)
    with open(note, "w", encoding="utf-8") as f:
        f.write("# 实验笔记\n关键词：深度学习、元数据\n")
    pdf = os.path.join(mats, "scanned.pdf")
    with open(pdf, "wb") as f:
        f.write(b"%PDF-1.4\n\x00\x01 scanned placeholder no text layer\n")
    data = os.path.join(mats, "dataset.csv")
    with open(data, "w", encoding="utf-8") as f:
        f.write("id,value\n1,0.5\n2,0.7\n")
    return case


def run_cli(args):
    return main.main(args)


def test_help():
    try:
        main.main(["--help"])
        check("help_exit_zero", True)
    except SystemExit as e:
        check("help_exit_zero", e.code == 0, f"exit={e.code}")


def test_missing_input():
    out = tempfile.mkdtemp(prefix="st_miss_")
    work = os.path.join(out, "work")
    inp = os.path.join(out, "nope")
    rc = run_cli(["--input", inp, "--output", os.path.join(out, "out"), "--work", work])
    r = read_result(os.path.join(out, "out"))
    check("missing_input_rc_zero", rc == 0)
    check("missing_input_status", r["status"] == "input_error", r["status"])
    check("missing_input_valid_json", "case_id" in r and "status" in r)


def test_empty_input():
    base = tempfile.mkdtemp(prefix="st_empty_")
    inp = os.path.join(base, "input")
    os.makedirs(inp)
    rc = run_cli(["--input", inp, "--output", os.path.join(base, "out"), "--work", os.path.join(base, "work")])
    r = read_result(os.path.join(base, "out"))
    check("empty_input_rc_zero", rc == 0)
    check("empty_input_status", r["status"] == "insufficient_evidence", r["status"])


def test_bad_case_json():
    base = tempfile.mkdtemp(prefix="st_bad_")
    inp = os.path.join(base, "input")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    with open(os.path.join(inp, "paper.pdf"), "wb") as f:
        f.write(b"%PDF-1.4\nx")
    rc = run_cli(["--input", inp, "--output", os.path.join(base, "out"), "--work", os.path.join(base, "work")])
    r = read_result(os.path.join(base, "out"))
    check("bad_json_rc_zero", rc == 0)
    check("bad_json_degradations", any(d.get("source") == "case.json" for d in r.get("degradations", [])))


def test_full_and_idempotent():
    base = tempfile.mkdtemp(prefix="st_full_")
    inp = os.path.join(base, "input")
    os.makedirs(inp)
    make_case(inp)
    out1 = os.path.join(base, "out1")
    out2 = os.path.join(base, "out2")
    work1 = os.path.join(base, "work1")
    work2 = os.path.join(base, "work2")
    args1 = ["--input", inp, "--output", out1, "--work", work1,
             "--hierarchy", "document_type,topic", "--apply"]
    rc = run_cli(args1)
    r = read_result(out1)
    check("full_rc_zero", rc == 0)
    check("full_valid_json", "case_id" in r and "status" in r and "library" in r)
    check("full_catalog_covers_all", len(r["library"]["catalog"]) >= 5,
          f"{len(r['library']['catalog'])} entries")
    claims = r["library"]["evidence_map"]["claims"]
    check("claims_nonempty", len(claims) > 0, f"{len(claims)} claims")
    check("claims_locator_quote",
          all(c.get("locator") and c.get("quote") for c in claims),
          f"{sum(1 for c in claims if not (c.get('locator') and c.get('quote')))} missing")
    ops = r["operations"]
    check("apply_copied", any(o.get("status") in ("copied", "already_present") for o in ops))
    rollback = os.path.join(out1, "rollback.json")
    check("rollback_written", os.path.isfile(rollback))
    check("catalog_md_written", os.path.isfile(os.path.join(out1, "catalog.md")))
    check("library_tree_exists", os.path.isdir(os.path.join(out1, "library")))

    # 幂等：第二次运行（新输出目录，同输入）catalog/evidence/operations 除时间戳外一致
    run_cli(["--input", inp, "--output", out2, "--work", work2,
             "--hierarchy", "document_type,topic", "--apply"])
    r2 = read_result(out2)
    def strip_ts(obj):
        if isinstance(obj, dict):
            return {k: strip_ts(v) for k, v in obj.items()
                    if k not in ("change_log", "runtime", "mtime")}
        if isinstance(obj, list):
            return [strip_ts(v) for v in obj]
        return obj
    same = (strip_ts(r["library"]) == strip_ts(r2["library"])
            and strip_ts(r["evidence"]["hashes"]) == strip_ts(r2["evidence"]["hashes"]))
    check("idempotent_library", same)
    check("idempotent_ops", strip_ts(r["operations"]) == strip_ts(r2["operations"]))


def main_selftest():
    print("== library-precision-organizer selftest ==")
    test_help()
    test_missing_input()
    test_empty_input()
    test_bad_case_json()
    test_full_and_idempotent()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main_selftest())
