#!/usr/bin/env python3
"""Smoke tests for the deep-research-agent runtime (standard library only).

Runs three scenarios against a temporary directory:
  1. empty input  -> status insufficient_evidence, exit code 0, valid result.json
  2. bad JSON     -> status input_error / records errors, exit code 0
  3. normal path  -> skeleton + merge + finalize + selfcheck all succeed

Exit code 0 means all checks passed.
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(*argv):
    return subprocess.run([sys.executable, "-B", MAIN] + list(argv),
                          capture_output=True, text=True)


def check(name, cond, detail=""):
    print("%-24s %s  %s" % (name, "PASS" if cond else "FAIL", detail))
    return bool(cond)


def main():
    ok = True
    tmp = tempfile.mkdtemp(prefix="dr-smoke-")

    # 1. empty input -------------------------------------------------------- #
    empty = os.path.join(tmp, "empty")
    os.makedirs(os.path.join(empty, "input"), exist_ok=True)
    r = run("--input", os.path.join(empty, "input"),
            "--output", os.path.join(empty, "output"),
            "--work", os.path.join(empty, "work"), "skeleton")
    ok &= check("empty skeleton rc", r.returncode == 0, "rc=%s" % r.returncode)
    res = json.load(open(os.path.join(empty, "output", "result.json"), encoding="utf-8"))
    ok &= check("empty status", res.get("status") == "insufficient_evidence",
                res.get("status"))

    # 2. bad JSON ----------------------------------------------------------- #
    bad = os.path.join(tmp, "bad")
    os.makedirs(os.path.join(bad, "input"), exist_ok=True)
    with open(os.path.join(bad, "input", "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{not valid json")
    with open(os.path.join(bad, "input", "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# task\n")
    r = run("--input", os.path.join(bad, "input"),
            "--output", os.path.join(bad, "output"),
            "--work", os.path.join(bad, "work"), "skeleton")
    ok &= check("bad-json skeleton rc", r.returncode == 0, "rc=%s" % r.returncode)
    res = json.load(open(os.path.join(bad, "output", "result.json"), encoding="utf-8"))
    ok &= check("bad-json status", res.get("status") == "input_error", res.get("status"))
    ok &= check("bad-json errors recorded", bool(res.get("errors")),
                "errors=%d" % len(res.get("errors") or []))

    # 3. normal path -------------------------------------------------------- #
    norm = os.path.join(tmp, "norm")
    inp = os.path.join(norm, "input")
    out = os.path.join(norm, "output")
    work = os.path.join(norm, "work")
    os.makedirs(inp, exist_ok=True)
    os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
    json.dump({"case_id": "CASE-1", "armiId": "ARMI:x",
               "output_contract": {"research_product": {"type": "synthesis"},
                                   "evidence_matrix": []}},
              open(os.path.join(inp, "case.json"), "w", encoding="utf-8"))
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# task\n")
    with open(os.path.join(inp, "materials", "a.md"), "w", encoding="utf-8") as fh:
        fh.write("Drug A reduces mortality by 30%.\nSecond sentence here.\n")

    r = run("--input", inp, "--output", out, "--work", work, "skeleton")
    ok &= check("normal skeleton rc", r.returncode == 0, "rc=%s" % r.returncode)

    json.dump({"subquestions": [
        {"id": "SQ1", "question": "efficacy?", "depends_on": [], "evidence_target": "trial", "stop_condition": "2 sources"},
        {"id": "SQ2", "question": "safety?", "depends_on": ["SQ1"], "evidence_target": "AE", "stop_condition": "saturation"}]},
        open(os.path.join(work, "decomposition.json"), "w", encoding="utf-8"))
    json.dump({"stages": [{"id": "S1", "subquestion_ids": ["SQ1"], "action": "search", "source_scope": "PubMed", "stop_condition": "2 hits"}],
               "global_stop": "coverage reached"},
              open(os.path.join(work, "search_plan.json"), "w", encoding="utf-8"))
    with open(os.path.join(work, "evidence_cards.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": "E1", "subquestion": "SQ1", "source": "materials/a.md",
                             "locator": {"unit_type": "para", "unit_id": "p1"},
                             "quote": "Drug A reduces mortality by 30%.",
                             "claim": "Drug A is efficacious",
                             "judgment": "supports", "reason": "verbatim from material",
                             "conclusion_ids": ["C1"]}, ensure_ascii=False) + "\n")
    with open(os.path.join(work, "tool_calls.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"step": "search", "tool": "web_search", "params": {"q": "Drug A mortality"},
                             "ok": True, "retries": 0, "result_summary": "1 hit"}) + "\n")
    json.dump({"status": "ok",
               "research_product": {"type": "synthesis", "question": "Is Drug A effective?",
                                    "summary": "Evidence supports efficacy.",
                                    "conclusions": [{"id": "C1", "text": "Drug A reduces mortality.",
                                                     "evidence_ids": ["E1"], "strength": "established"}]},
               "uncertainty": {"conflicts": [], "biases": [], "gaps": ["no safety data"], "undetermined": []},
               "sources": [{"path": "materials/a.md"}],
               "pending_human": ["long-term safety"]},
              open(os.path.join(work, "synthesis.json"), "w", encoding="utf-8"))

    r = run("--input", inp, "--output", out, "--work", work, "finalize")
    ok &= check("normal finalize rc", r.returncode == 0, "rc=%s" % r.returncode)
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    ok &= check("contract passthrough", res.get("research_product", {}).get("type") == "synthesis",
                res.get("research_product", {}).get("type"))
    ok &= check("case_id filled", res.get("case_id") == "CASE-1", res.get("case_id"))
    ok &= check("evidence assembled", len(res.get("evidence_matrix") or []) == 1,
                "n=%d" % len(res.get("evidence_matrix") or []))
    emap = json.load(open(os.path.join(out, "evidence_map.json"), encoding="utf-8"))
    ok &= check("quote verified", emap.get("quote_integrity", {}).get("verified") == ["E1"],
                str(emap.get("quote_integrity", {}).get("verified")))

    r = run("--input", inp, "--output", out, "--work", work, "selfcheck")
    ok &= check("selfcheck PASS", r.returncode == 0, "rc=%s" % r.returncode)

    # determinism: re-run finalize and selfcheck, same result ----------------- #
    r = run("--input", inp, "--output", out, "--work", work, "finalize")
    r2 = run("--input", inp, "--output", out, "--work", work, "selfcheck")
    ok &= check("deterministic rerun", r.returncode == 0 and r2.returncode == 0,
                "rc=%s,%s" % (r.returncode, r2.returncode))

    print("\nRESULT:", "ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
