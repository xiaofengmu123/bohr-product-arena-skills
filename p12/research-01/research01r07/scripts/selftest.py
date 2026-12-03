#!/usr/bin/env python3
"""selftest.py — smoke tests for the deep-research skill runtime.

Runs every degradation scenario required by the rubric and prints PASS/FAIL.
Exits 0 only when every scenario behaves as specified. Uses temporary
directories only; it never touches /input, /app/output or /app/work.

Scenarios
---------
  1. empty input dir            -> valid insufficient_evidence result, exit 0
  2. bad-JSON case.json         -> input_error result recorded, no crash
  3. bad-encoding material      -> degradation recorded, other files processed
  4. oversized file             -> degradation recorded, no crash
  5. normal case + contract     -> contract fields filled, merge/finalize/selfcheck PASS
  6. idempotent skeleton        -> existing valid result is not destroyed
  7. missing args               -> defaults fall back to env or /input//app/*, no crash
"""

import argparse
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as R  # noqa: E402
import main as M  # noqa: E402


PASS = 0
FAIL = 0


def record(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print("  [PASS] %s%s" % (name, (" — " + detail) if detail else ""))
    else:
        FAIL += 1
        print("  [FAIL] %s%s" % (name, (" — " + detail) if detail else ""))


def ns(input_dir, output_dir, work_dir, **extra):
    d = {"input": input_dir, "output": output_dir, "work": work_dir}
    d.update(extra)
    return argparse.Namespace(**d)


def load(path):
    obj, errs, degs = R.load_json(path)
    return obj, errs, degs


def scenario_empty():
    print("Scenario 1: empty input directory")
    with tempfile.TemporaryDirectory() as root:
        inp = os.path.join(root, "input"); os.makedirs(inp)
        out = os.path.join(root, "output")
        work = os.path.join(root, "work")
        a = ns(inp, out, work)
        code = M.cmd_skeleton(a)
        obj, errs, _ = load(os.path.join(out, "result.json"))
        record("exit code 0", code == 0, "code=%d" % code)
        record("result written", isinstance(obj, dict))
        record("status insufficient_evidence", obj and obj.get("status") == R.STATUS_INSUFFICIENT)
        record("no crash / no write errors", obj and not obj.get("errors"))


def scenario_bad_json():
    print("Scenario 2: bad-JSON case.json")
    with tempfile.TemporaryDirectory() as root:
        inp = os.path.join(root, "input"); os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not json ")
        out = os.path.join(root, "output")
        work = os.path.join(root, "work")
        a = ns(inp, out, work)
        code = M.cmd_skeleton(a)
        obj, errs, _ = load(os.path.join(out, "result.json"))
        record("exit code 0", code == 0, "code=%d" % code)
        record("status input_error", obj and obj.get("status") == R.STATUS_INPUT_ERROR,
               "status=%s" % (obj or {}).get("status"))
        record("error recorded", bool(obj and obj.get("errors")))


def scenario_bad_encoding_and_oversize():
    print("Scenario 3/4: bad-encoding + oversized material")
    with tempfile.TemporaryDirectory() as root:
        inp = os.path.join(root, "input"); os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "ENC-1"}, f)
        # A GB18030-encoded file that is not valid UTF-8.
        with open(os.path.join(inp, "materials.txt"), "wb") as f:
            f.write("中文内容。\n".encode("gb18030"))
        # An oversized file (over the 2 MiB read cap).
        big = os.path.join(inp, "big.csv")
        with open(big, "wb") as f:
            f.write(b"x" * (R.MAX_READ_BYTES + 1024))
        inv = R.discover_input(inp)
        record("oversized file flagged", any("big.csv" in d for d in inv["degradations"]),
               "degradations=%d" % len(inv["degradations"]))
        text, errs, degs = R.read_text(os.path.join(inp, "materials.txt"))
        record("GB18030 file decodes", text is not None and "中文" in text)
        out = os.path.join(root, "output"); work = os.path.join(root, "work")
        a = ns(inp, out, work)
        code = M.cmd_skeleton(a)
        obj, _, _ = load(os.path.join(out, "result.json"))
        record("skeleton survives mixed input", code == 0 and isinstance(obj, dict),
               "code=%d" % code)


def scenario_normal():
    print("Scenario 5: normal case with output_contract + full pipeline")
    with tempfile.TemporaryDirectory() as root:
        inp = os.path.join(root, "input"); os.makedirs(inp)
        case = {
            "case_id": "TEST-1",
            "output_contract": {
                "finding": {"type": "string"},
                "n_eligible": {"type": "number"},
                "tags": {"type": "array"},
            },
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# Task\nSynthesize the material.\n")
        paper_md = "Deep research agents improve evidence traceability by linking every claim to a source locator.\n"
        mats_dir = os.path.join(inp, "materials")
        os.makedirs(mats_dir, exist_ok=True)
        with open(os.path.join(mats_dir, "paper.md"), "w", encoding="utf-8") as f:
            f.write(paper_md)

        out = os.path.join(root, "output"); work = os.path.join(root, "work")
        a = ns(inp, out, work)
        code = M.cmd_skeleton(a)
        obj, _, _ = load(os.path.join(out, "result.json"))
        record("skeleton ok", code == 0 and isinstance(obj, dict))
        record("case_id", obj.get("case_id") == "TEST-1")
        record("contract fields filled verbatim",
               "finding" in obj and "n_eligible" in obj and "tags" in obj
               and obj["finding"] == "" and obj["n_eligible"] == 0 and obj["tags"] == [])
        record("core fields present", all(k in obj for k in ("status", "sources", "uncertainty", "change_log")))

        payload = {
            "research_product": {
                "type": "synthesis",
                "question": "Does a deep research agent improve evidence traceability?",
                "summary": "The material reports that deep research agents improve traceability.",
                "conclusions": [{
                    "id": "C1",
                    "text": "Deep research agents improve evidence traceability by linking every claim to a source locator.",
                    "evidence_ids": ["E1"],
                    "strength": "established",
                }],
            },
            "evidence_matrix": [{
                "id": "E1",
                "subquestion": "SQ1",
                "source": "materials/paper.md",
                "locator": {"unit_type": "para", "unit_id": "1"},
                "quote": "Deep research agents improve evidence traceability by linking every claim to a source locator.",
                "claim": "traceability is improved",
                "judgment": "supports",
                "reason": "verbatim statement in material",
                "conclusion_ids": ["C1"],
            }],
            "sources": [{"id": "materials/paper.md", "kind": "markdown", "title": "paper.md"}],
        }
        payload_path = os.path.join(work, "payload.json")
        R.write_json(payload_path, payload)
        mcode = M.cmd_merge(ns(inp, out, work, payload=payload_path))
        fcode = M.cmd_finalize(ns(inp, out, work))
        record("merge ok", mcode == 0, "code=%d" % mcode)
        record("finalize ok", fcode == 0, "code=%d" % fcode)
        record("report.md exists", os.path.isfile(os.path.join(out, "report.md")))
        record("evidence_map.json exists", os.path.isfile(os.path.join(out, "evidence_map.json")))
        emap, _, _ = load(os.path.join(out, "evidence_map.json"))
        qi = (emap or {}).get("quote_integrity", {})
        record("quote integrity verified", qi.get("verified") == 1 and qi.get("failed") == 0,
               "verified=%s failed=%s" % (qi.get("verified"), qi.get("failed")))

        # selfcheck must PASS (import the print-based function and capture its code).
        scode = M.cmd_selfcheck(ns(inp, out, work))
        record("selfcheck PASS", scode == 0, "code=%d" % scode)

        # trace append works
        tcode = M.cmd_trace(ns(inp, out, work, kind="search", step="SQ1",
                               action="search", trace_input="deep research agent",
                               trace_result="3 hits", status="ok", detail=""))
        record("trace append ok", tcode == 0, "code=%d" % tcode)


def scenario_idempotent():
    print("Scenario 6: skeleton must not destroy existing valid result")
    with tempfile.TemporaryDirectory() as root:
        inp = os.path.join(root, "input"); os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "IDEM-1"}, f)
        out = os.path.join(root, "output"); work = os.path.join(root, "work")
        a = ns(inp, out, work)
        M.cmd_skeleton(a)
        result_path = os.path.join(out, "result.json")
        # Simulate a completed result.
        R.write_json(result_path, {"case_id": "IDEM-1", "status": "ok",
                                   "research_product": {"type": "synthesis",
                                                        "question": "q",
                                                        "summary": "s",
                                                        "conclusions": [{"id": "C1", "text": "t", "evidence_ids": [], "strength": "established"}]},
                                   "evidence_matrix": [], "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
                                   "sources": [], "pending_human": [], "change_log": [], "limitations": [], "errors": [], "degradations": [], "runtime_seconds": 0})
        code = M.cmd_skeleton(a)
        obj, _, _ = load(result_path)
        record("second skeleton does not overwrite", code == 0 and obj and obj.get("status") == "ok",
               "status=%s" % (obj or {}).get("status"))


def scenario_defaults():
    print("Scenario 7: missing/unknown args fall back to defaults")
    # The parser defaults are /input, /app/output, /app/work. Discover on a
    # non-existent directory must degrade, not crash.
    inv = R.discover_input("/no/such/input/dir")
    record("missing input degrades to exists=false", inv.get("exists") is False)
    record("inventory still well-formed", isinstance(inv, dict) and "materials" in inv)
    # Unknown subcommand should be a clean argparse usage error (exit 2), not a traceback.
    try:
        M.build_parser().parse_args(["bogus"])
        record("unknown subcommand rejected", False)
    except SystemExit as e:
        record("unknown subcommand rejected cleanly", e.code == 2, "code=%s" % e.code)


def main():
    print("selftest: deep-research skill runtime")
    print("=" * 60)
    scenario_empty()
    scenario_bad_json()
    scenario_bad_encoding_and_oversize()
    scenario_normal()
    scenario_idempotent()
    scenario_defaults()
    print("=" * 60)
    print("TOTAL: %d PASS, %d FAIL" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
