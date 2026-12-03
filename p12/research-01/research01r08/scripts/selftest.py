#!/usr/bin/env python3
"""selftest.py — smoke tests for the rubric-aligned deep-research skill.

Runs the CLI in-process against three synthetic inputs (empty directory, bad JSON
case, normal case with a verbatim quote) and asserts the documented failure modes
and the PASS verdict. No network, no third-party packages, no formal test answers.
Exit code 0 means all smoke tests passed.
"""

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main as M


def run_cli(argv):
    return M.main(argv)


def make_case(root, case_obj, material_text=None, material_name="paper.md"):
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case_obj, fh, ensure_ascii=False)
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# task\n研究问题示例。\n")
    if material_text is not None:
        os.makedirs(os.path.join(root, "materials"), exist_ok=True)
        with open(os.path.join(root, "materials", material_name), "w", encoding="utf-8") as fh:
            fh.write(material_text)


def test_empty():
    base = tempfile.mkdtemp(prefix="selftest_empty_")
    try:
        inp, out, work = (os.path.join(base, "input"), os.path.join(base, "output"),
                          os.path.join(base, "work"))
        os.makedirs(inp)
        run_cli(["skeleton", "--input", inp, "--output", out, "--work", work])
        with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
            r = json.load(fh)
        assert r["status"] == "insufficient_evidence", r["status"]
        assert r["limitations"], "empty input must record a limitation"
        return True, "empty-dir -> insufficient_evidence"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_bad_json():
    base = tempfile.mkdtemp(prefix="selftest_badjson_")
    try:
        inp, out, work = (os.path.join(base, "input"), os.path.join(base, "output"),
                          os.path.join(base, "work"))
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not valid json")
        run_cli(["skeleton", "--input", inp, "--output", out, "--work", work])
        with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
            r = json.load(fh)
        assert r["status"] == "input_error", r["status"]
        assert r["errors"], "bad JSON must be recorded"
        return True, "bad-json -> input_error + errors recorded"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_normal():
    base = tempfile.mkdtemp(prefix="selftest_normal_")
    try:
        inp, out, work = (os.path.join(base, "input"), os.path.join(base, "output"),
                          os.path.join(base, "work"))
        case_obj = {
            "case_id": "smoke-case-001",
            "output_contract": {
                "summary": "string",
                "key_findings": "list",
                "metadata": {"type": "object", "properties": {"n": "integer"}},
            },
        }
        material = ("# Paper A\n\n## Results\n\n"
                    "The treatment reduced mortality by 18 percent relative to control.\n")
        make_case(inp, case_obj, material_text=material)

        run_cli(["skeleton", "--input", inp, "--output", out, "--work", work])
        with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
            r = json.load(fh)
        assert r["case_id"] == "smoke-case-001", r["case_id"]
        for field in ("summary", "key_findings", "metadata"):
            assert field in r, "contract field %s missing" % field

        payload = {
            "status": "ok",
            "research_question": "Does the treatment reduce mortality?",
            "research_product": {
                "type": "synthesis",
                "question": "Does the treatment reduce mortality?",
                "summary": "The treatment reduced mortality by 18 percent relative to control.",
                "conclusions": [{
                    "id": "C1",
                    "text": "The treatment reduced mortality by 18 percent relative to control.",
                    "evidence_ids": ["E1"],
                    "strength": "established",
                }],
            },
            "decomposition": [
                {"id": "SQ1", "question": "Effect on mortality?", "depends_on": []},
                {"id": "SQ2", "question": "Comparison to control?", "depends_on": ["SQ1"]},
            ],
            "search_plan": {
                "phases": [{
                    "id": "P1", "order": 1, "subquestion_ids": ["SQ1"],
                    "query": "mortality treatment", "source_scope": "materials/paper.md",
                    "stop_condition": "exact effect size found",
                }],
                "stop_rules": ["stop once effect size extracted"],
                "dedup_rule": "no repeated source range",
            },
            "tool_trace": [{
                "id": "T1", "tool": "read", "params": {"path": "materials/paper.md"},
                "result_summary": "found 18% mortality reduction", "status": "ok",
            }],
            "evidence_matrix": [{
                "id": "E1", "subquestion_ids": ["SQ1"], "source": "materials/paper.md",
                "locator": {"unit_type": "para", "unit_id": "paper.md §Results"},
                "quote": "The treatment reduced mortality by 18 percent relative to control.",
                "claim": "treatment reduces mortality by 18%",
                "judgment": "supports", "reason": "verbatim result sentence",
                "conclusion_ids": ["C1"],
            }],
            "uncertainty": {
                "conflicts": [{
                    "id": "X1", "source_a": "paper.md", "source_b": "(none)",
                    "issue": "no conflicting source present", "resolution": "single-source case",
                }],
                "biases": [],
                "gaps": [{
                    "id": "G1", "description": "no long-term follow-up reported",
                    "basis": "material does not report follow-up duration",
                }],
                "undetermined": [],
            },
            "sources": [{"source": "materials/paper.md", "role": "primary"}],
            "pending_human": [{"id": "H1", "item": "confirm follow-up window",
                               "reason": "not reported in material"}],
            "summary": "The treatment reduced mortality by 18 percent relative to control.",
            "key_findings": ["18 percent mortality reduction"],
            "metadata": {"n": 1},
        }
        with open(os.path.join(work, "payload.json"), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.makedirs(work, exist_ok=True)
        run_cli(["merge", "--payload", os.path.join(work, "payload.json"),
                 "--input", inp, "--output", out, "--work", work])
        run_cli(["finalize", "--input", inp, "--output", out, "--work", work])
        run_cli(["selfcheck", "--input", inp, "--output", out, "--work", work])

        with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
            r = json.load(fh)
        with open(os.path.join(out, "evidence_map.json"), encoding="utf-8") as fh:
            emap = json.load(fh)
        qi = emap["quote_integrity"]
        assert qi["verified"] == 1 and qi["mismatch"] == 0, qi
        assert r["status"] == "ok", r["status"]
        assert r["research_product"]["summary"], "summary filled"
        return True, "normal path -> ok + quote verified"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main():
    results = []
    for fn in (test_empty, test_bad_json, test_normal):
        try:
            ok, msg = fn()
            results.append((fn.__name__, True, msg))
        except Exception as exc:  # noqa: BLE001 - smoke test must report, not die
            results.append((fn.__name__, False, "%s: %s" % (type(exc).__name__, exc)))
    print("selftest results")
    print("=" * 60)
    all_ok = True
    for name, ok, msg in results:
        all_ok = all_ok and ok
        print("  [%s] %s: %s" % ("PASS" if ok else "FAIL", name, msg))
    print("=" * 60)
    print("selftest: %s" % ("PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
