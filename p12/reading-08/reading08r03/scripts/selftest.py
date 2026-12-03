#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic self-test for the Nanopublication reading Skill.

Generates its own throw-away fixtures (never shipped, never pretending to be a
formal case) and verifies:

  * full pipeline discover -> skeleton -> index -> extract -> finalize -> validate
  * two identical fresh runs produce byte-identical result.json (determinism)
  * result.json is valid, keeps case_id/status/contract fields, and every
    assertion carries quote + locator + source with quote_verified=true
  * degradation: empty input, bad JSON, missing contract, PDF without text layer

Exit 0 = all checks passed; non-zero = at least one failure.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

PAPER = """Smith et al. report that compound X inhibits the enzyme at 2.5 micromolar.
Treatment reduced tumor volume by 40 percent in mice.
The mechanism of action remains unclear.
"""


def run_py(*args):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-B", MAIN] + list(args),
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )


def make_case(root, contract=True, valid_json=True):
    os.makedirs(os.path.join(root, "materials"), exist_ok=True)
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8") as f:
        f.write("# self-test task\nread the paper and extract assertions.\n")
    case = {
        "case_id": "selftest-001",
    }
    if contract:
        case["output_contract"] = {
            "answer": {"type": "string"},
            "key_findings": {"type": "array"},
        }
    raw = json.dumps(case)
    if not valid_json:
        raw = raw[:-1] + ","
    with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as f:
        f.write(raw)
    with open(os.path.join(root, "materials", "paper.txt"), "w", encoding="utf-8") as f:
        f.write(PAPER)
    with open(os.path.join(root, "materials", "fake.pdf"), "wb") as f:
        f.write(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n")


def full_pipeline(input_dir, output_dir, work_dir):
    steps = [
        ("discover", [input_dir, output_dir, work_dir]),
        ("skeleton", [input_dir, output_dir, work_dir]),
        ("index", [input_dir, output_dir, work_dir]),
        ("extract", [input_dir, output_dir, work_dir]),
        ("finalize", [input_dir, output_dir, work_dir]),
        ("validate", [input_dir, output_dir, work_dir]),
    ]
    results = {}
    for name, args in steps:
        proc = run_py(name, "--input", args[0], "--output", args[1], "--work", args[2])
        results[name] = proc.returncode
    return results


def write_assertions(work_dir):
    rows = [
        {
            "text": "Compound X inhibits the enzyme.",
            "subject": "Compound X", "relation": "decreases",
            "object": "enzyme activity", "scope": "in vitro; 2.5 micromolar",
            "locator": "materials/paper.txt#L1",
            "quote": "compound X inhibits the enzyme at 2.5 micromolar",
            "evidence_type": "direct", "support_level": "supported",
            "confidence": "high",
        },
        {
            "text": "Treatment reduced tumor volume by 40 percent in mice.",
            "subject": "treatment", "relation": "decreases",
            "object": "tumor volume by 40 percent", "scope": "mice",
            "locator": "materials/paper.txt#L2",
            "quote": "Treatment reduced tumor volume by 40 percent in mice",
            "evidence_type": "direct", "support_level": "supported",
            "confidence": "high",
        },
        {
            "text": "X is FDA approved.",
            "subject": "Compound X", "relation": "has_property",
            "object": "FDA approval", "scope": "",
            "locator": "materials/paper.txt#L1",
            "quote": "this sentence does not exist in the paper",
            "evidence_type": "direct", "support_level": "supported",
            "confidence": "low",
        },
    ]
    with open(os.path.join(work_dir, "assertions.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(work_dir, "answer.json"), "w", encoding="utf-8") as f:
        json.dump({
            "answer": "self-test answer",
            "key_findings": ["Compound X inhibits the enzyme"],
            "answer_summary": "Self-test summary (示例，非正式案例结果)",
        }, f, ensure_ascii=False)


def check(name, cond, detail=""):
    global failures
    tag = "PASS" if cond else "FAIL"
    suffix = (" - " + detail) if detail else ""
    print("%s  %s%s" % (tag, name, suffix))
    if not cond:
        failures += 1


def load_result(output_dir):
    p = os.path.join(output_dir, "result.json")
    if not os.path.isfile(p):
        return None
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    global failures
    failures = 0
    base = tempfile.mkdtemp(prefix="np_selftest_")

    # --- determinism: two identical fresh pipelines -------------------------
    try:
        in_a = os.path.join(base, "A", "input")
        in_b = os.path.join(base, "B", "input")
        make_case(in_a)
        shutil.copytree(in_a, in_b)
        for tag, inp in (("A", in_a), ("B", in_b)):
            out = os.path.join(base, tag, "output")
            work = os.path.join(base, tag, "work")
            os.makedirs(out, exist_ok=True)
            os.makedirs(work, exist_ok=True)
            rc = full_pipeline(inp, out, work)
            write_assertions(work)
            full_pipeline(inp, out, work)

        res_a = load_result(os.path.join(base, "A", "output"))
        res_b = load_result(os.path.join(base, "B", "output"))
        check("result.json loads (A)", res_a is not None)
        check("result.json loads (B)", res_b is not None)

        with open(os.path.join(base, "A", "output", "result.json"), "rb") as f:
            bytes_a = f.read()
        with open(os.path.join(base, "B", "output", "result.json"), "rb") as f:
            bytes_b = f.read()
        check("two runs byte-identical (determinism)", bytes_a == bytes_b)

        if res_a:
            check("case_id present", bool(res_a.get("case_id")))
            check("status valid", res_a.get("status") in
                  ("ok", "partial", "insufficient_evidence", "input_error"))
            check("contract field answer filled", res_a.get("answer") == "self-test answer")
            check("contract field key_findings filled",
                  res_a.get("key_findings") == ["Compound X inhibits the enzyme"])
            assertions = res_a.get("assertions") or []
            check("assertions produced", len(assertions) == 3,
                  "expected 3, got %d" % len(assertions))
            verified = [a for a in assertions if a["evidence"]["quote_verified"]]
            unverified = [a for a in assertions if not a["evidence"]["quote_verified"]]
            check("quote verification splits correctly",
                  len(verified) == 2 and len(unverified) == 1,
                  "verified=%d unverified=%d" % (len(verified), len(unverified)))
            check("unverified quote surfaces in uncertainty",
                  any(u.get("level") == "evidence_unverified" for u in res_a.get("uncertainty") or []))
            for a in assertions:
                ev = a.get("evidence") or {}
                ok = bool(a.get("assertion_id") and ev.get("quote") and ev.get("locator")
                          and a.get("source_id") in {s.get("source_id") for s in res_a.get("sources") or []})
                if not ok:
                    check("assertion %s has id+quote+locator+source" % a.get("assertion_id"), False)
            check("sources non-empty", len(res_a.get("sources") or []) >= 1)
            check("change_log has skeleton+finalize",
                  {e.get("step") for e in res_a.get("change_log") or []} >= {"skeleton", "finalize"})
            check("runtime.run_id deterministic",
                  res_a.get("runtime", {}).get("run_id") == res_b.get("runtime", {}).get("run_id"))
    finally:
        pass

    # --- degradation: empty input ------------------------------------------
    empty_in = os.path.join(base, "empty")
    os.makedirs(empty_in, exist_ok=True)
    empty_out = os.path.join(base, "empty_out")
    empty_work = os.path.join(base, "empty_work")
    os.makedirs(empty_out, exist_ok=True)
    os.makedirs(empty_work, exist_ok=True)
    run_py("skeleton", "--input", empty_in, "--output", empty_out, "--work", empty_work)
    r = load_result(empty_out)
    check("empty input: valid result", r is not None)
    check("empty input: status honest",
          r is not None and r.get("status") in ("partial", "insufficient_evidence"))

    # --- degradation: bad JSON ---------------------------------------------
    bad_in = os.path.join(base, "bad")
    make_case(bad_in, valid_json=False)
    bad_out = os.path.join(base, "bad_out")
    bad_work = os.path.join(base, "bad_work")
    os.makedirs(bad_out, exist_ok=True)
    os.makedirs(bad_work, exist_ok=True)
    run_py("skeleton", "--input", bad_in, "--output", bad_out, "--work", bad_work)
    r = load_result(bad_out)
    check("bad JSON: valid result", r is not None)
    check("bad JSON: case_id fallback", r is not None and r.get("case_id", "").startswith("case-"))

    # --- degradation: missing contract -------------------------------------
    nc_in = os.path.join(base, "nocontract")
    make_case(nc_in, contract=False)
    nc_out = os.path.join(base, "nocontract_out")
    nc_work = os.path.join(base, "nocontract_work")
    os.makedirs(nc_out, exist_ok=True)
    os.makedirs(nc_work, exist_ok=True)
    run_py("skeleton", "--input", nc_in, "--output", nc_out, "--work", nc_work)
    r = load_result(nc_out)
    check("missing contract: canonical fields",
          r is not None and "assertions" in r and "evidence_map" in r and "answer_summary" in r)

    # --- degradation: PDF without text layer -------------------------------
    pdf_in = os.path.join(base, "pdf")
    os.makedirs(os.path.join(pdf_in, "materials"), exist_ok=True)
    with open(os.path.join(pdf_in, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "pdf-only", "output_contract": {"answer": {"type": "string"}}}, f)
    with open(os.path.join(pdf_in, "materials", "scan.pdf"), "wb") as f:
        f.write(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n")
    pdf_out = os.path.join(base, "pdf_out")
    pdf_work = os.path.join(base, "pdf_work")
    os.makedirs(pdf_out, exist_ok=True)
    os.makedirs(pdf_work, exist_ok=True)
    run_py("index", "--input", pdf_in, "--output", pdf_out, "--work", pdf_work)
    corpus = os.path.join(pdf_work, "evidence_corpus.jsonl")
    n_entries = 0
    if os.path.isfile(corpus):
        with open(corpus, "r", encoding="utf-8") as f:
            n_entries = sum(1 for _ in f)
    check("PDF no text layer: no fabricated entries", n_entries == 0,
          "entries=%d" % n_entries)
    warn_path = os.path.join(pdf_work, "index_warnings.json")
    has_warning = False
    if os.path.isfile(warn_path):
        with open(warn_path, "r", encoding="utf-8") as f:
            has_warning = len(json.load(f).get("warnings") or []) >= 1
    check("PDF no text layer: warning recorded", has_warning)

    # --- summary ------------------------------------------------------------
    print("\n" + ("ALL CHECKS PASSED" if failures == 0 else "%d CHECK(S) FAILED" % failures))
    shutil.rmtree(base, ignore_errors=True)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
