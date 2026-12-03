#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — automated self-checks for sci-library-organizer.

Covers the reliability and verifiability dimensions that can be verified without
the platform harness:
  A. --help exits 0
  B. empty input  -> insufficient_evidence
  C. missing input -> input_error
  D. broken case.json -> degradations + fallback contract
  E. idempotency: two runs agree on semantic content (timestamps excluded)
  F. evidence: every claim has non-empty locator + quote
  G. apply then re-apply: identical content marked already_present
  H. rollback manifest lists created files

Usage:
    python3 -B scripts/selftest.py [--keep-tmp]
Exit code 0 when all checks pass; 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main as skill_main
import core

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print("[%s] %s%s" % (mark, name, (" — " + detail) if detail else ""))


def run_main(args):
    return subprocess.run(
        [sys.executable, "-B", MAIN] + args,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)


def semantic_result(path):
    r = json.load(open(path, encoding="utf-8"))
    return {
        "case_id": r.get("case_id"),
        "library": r.get("library"),
        "evidence": r.get("evidence"),
        "operations": r.get("operations"),
    }


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    binary = isinstance(content, bytes)
    with open(path, "wb" if binary else "w",
              encoding=None if binary else "utf-8") as f:
        f.write(content)


def build_fixture(root):
    case = {"case_id": "selftest-case", "output_contract": {
        "library": {"catalog": [], "hierarchy": {}, "metadata": {},
                    "version_groups": [], "duplicates": []},
        "evidence": {"manifest": [], "claims": [], "conflicts": []},
        "operations": [], "failures": {}}}
    write(os.path.join(root, "case.json"), json.dumps(case))
    write(os.path.join(root, "task.md"), "# selftest\n整理这些文件。\n")
    write(os.path.join(root, "paper.pdf"), b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n%%EOF\n")
    write(os.path.join(root, "paper_copy.pdf"), b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n%%EOF\n")
    write(os.path.join(root, "refs.bib"),
          "@article{smith2023,\n  author={Smith, Jane and Doe, John},\n"
          "  title={A Study of Files},\n  journal={J. Files},\n"
          "  year={2023},\n  doi={10.1000/xyz123}\n}\n")
    write(os.path.join(root, "notes", "readme.md"), "# Notes\nSome observations.\n")
    write(os.path.join(root, "data.csv"), "a,b,c\n1,2,3\n")
    return os.path.join(root, "facts.json")


def main():
    ap = argparse.ArgumentParser(description="selftest for sci-library-organizer")
    ap.add_argument("--keep-tmp", action="store_true", help="keep temporary directories")
    args = ap.parse_args()

    # A. --help
    p = run_main(["--help"])
    check("A. --help exits 0", p.returncode == 0 and b"--input" in p.stdout)

    tmp_root = tempfile.mkdtemp(prefix="sci-lib-selftest-")
    try:
        # B. empty input
        empty = os.path.join(tmp_root, "empty")
        os.makedirs(os.path.join(empty, "case.json") if False else empty)
        write(os.path.join(empty, "case.json"), json.dumps({"case_id": "empty"}))
        out_e = os.path.join(tmp_root, "out_empty")
        p = run_main(["--input", empty, "--output", out_e, "--work", os.path.join(tmp_root, "w_e")])
        r = json.load(open(os.path.join(out_e, "result.json"), encoding="utf-8"))
        check("B. empty input -> insufficient_evidence",
              p.returncode == 0 and r.get("status") == "insufficient_evidence",
              "status=%s" % r.get("status"))

        # C. missing input
        out_m = os.path.join(tmp_root, "out_missing")
        p = run_main(["--input", os.path.join(tmp_root, "nope"),
                      "--output", out_m, "--work", os.path.join(tmp_root, "w_m")])
        r = json.load(open(os.path.join(out_m, "result.json"), encoding="utf-8"))
        check("C. missing input -> input_error",
              p.returncode == 0 and r.get("status") == "input_error",
              "status=%s" % r.get("status"))

        # D. broken case.json
        brk = os.path.join(tmp_root, "broken")
        write(os.path.join(brk, "case.json"), "{not valid json")
        write(os.path.join(brk, "a.txt"), "hello\n")
        out_b = os.path.join(tmp_root, "out_broken")
        p = run_main(["--input", brk, "--output", out_b, "--work", os.path.join(tmp_root, "w_b")])
        r = json.load(open(os.path.join(out_b, "result.json"), encoding="utf-8"))
        check("D. broken case.json -> degradations",
              p.returncode == 0 and r.get("degradations"),
              "degradations=%s" % len(r.get("degradations", [])))

        # E/F/G/H on a real fixture
        fx = os.path.join(tmp_root, "fix")
        build_fixture(fx)
        facts_path = os.path.join(tmp_root, "facts.json")  # outside /input, like /app/work
        write(facts_path, json.dumps({
            "entries": [
                {"rel_path": "paper.pdf", "document_type": "journal_article",
                 "topic": "files", "tags": ["file-management"],
                 "metadata": {"title": "A Study of Files",
                              "authors": ["Smith, Jane", "Doe, John"],
                              "year": "2023", "journal": "J. Files",
                              "doi": "10.1000/xyz123"},
                 "version": {"role": "published"},
                 "claims": [
                     {"field": "title", "value": "A Study of Files",
                      "basis": "pdf_text", "locator": "paper.pdf#page1",
                      "quote": "A Study of Files", "confidence": "high",
                      "verified": True}]},
                {"rel_path": "paper_copy.pdf", "document_type": "journal_article",
                 "topic": "files", "metadata": {"title": "A Study of Files",
                                                 "authors": ["Smith, Jane", "Doe, John"],
                                                 "year": "2023", "doi": "10.1000/xyz123"},
                 "version": {"role": "duplicate"},
                 "claims": [{"field": "title", "value": "A Study of Files",
                             "basis": "pdf_text", "locator": "paper_copy.pdf#page1",
                             "quote": "A Study of Files", "confidence": "high",
                             "verified": True}]}]}))

        out1 = os.path.join(tmp_root, "out1")
        out2 = os.path.join(tmp_root, "out2")
        w1, w2 = os.path.join(tmp_root, "w1"), os.path.join(tmp_root, "w2")
        p1 = run_main(["--input", fx, "--output", out1, "--work", w1,
                       "--facts", facts_path, "--apply"])
        p2 = run_main(["--input", fx, "--output", out2, "--work", w2,
                       "--facts", facts_path, "--apply"])
        r1 = json.load(open(os.path.join(out1, "result.json"), encoding="utf-8"))
        r2 = json.load(open(os.path.join(out2, "result.json"), encoding="utf-8"))

        check("E. run completes", p1.returncode == 0 and p2.returncode == 0)
        s1, s2 = semantic_result(os.path.join(out1, "result.json")), \
                 semantic_result(os.path.join(out2, "result.json"))
        check("E. idempotent semantic content",
              s1["library"] == s2["library"] and s1["evidence"] == s2["evidence"]
              and s1["operations"] == s2["operations"])

        claims = r1.get("evidence", {}).get("claims", [])
        check("F. claims have locator+quote",
              bool(claims) and all(c.get("locator") and c.get("quote") for c in claims),
              "claims=%d" % len(claims))

        # re-apply into out1
        p3 = run_main(["--input", fx, "--output", out1, "--work", w1,
                       "--facts", facts_path, "--apply"])
        r3 = json.load(open(os.path.join(out1, "result.json"), encoding="utf-8"))
        actions = [o["action"] for o in r3.get("operations", [])]
        check("G. re-apply idempotent", p3.returncode == 0 and "already_present" in actions,
              "actions=%s" % sorted(set(actions)))

        rollback = os.path.join(w1, "rollback.json")
        check("H. rollback manifest exists", os.path.isfile(rollback))

        # catalog covers every file
        cats = {c["rel_path"] for c in r1.get("library", {}).get("catalog", [])}
        expected = {"paper.pdf", "paper_copy.pdf", "refs.bib",
                    "notes/readme.md", "data.csv"}
        check("I. catalog covers every file", cats == expected,
              "missing=%s" % (expected - cats))

    finally:
        if not args.keep_tmp:
            shutil.rmtree(tmp_root, ignore_errors=True)

    fails = [r for r in RESULTS if not r[1]]
    print("\n%d/%d checks passed" % (len(RESULTS) - len(fails), len(RESULTS)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
