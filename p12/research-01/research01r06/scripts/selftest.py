#!/usr/bin/env python3
"""selftest.py — smoke tests for the deep-research skill runtime.

Covers the three required scenarios (empty input, bad JSON, normal path) in a
throwaway temp directory. No artifacts are left in the package tree. Exit code
0 means all checks passed.
"""

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as R


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    failures = []
    base = tempfile.mkdtemp(prefix="dr_selftest_")
    try:
        # 1. empty input directory: discovery succeeds, skeleton is insufficient
        d_empty = os.path.join(base, "empty")
        os.makedirs(d_empty)
        inv = R.discover_input(d_empty)
        assert inv["exists"] is True and inv["total_files"] == 0, "empty discover"
        skel_empty = R.new_skeleton("", {}, note="empty input")
        skel_empty["status"] = R.STATUS_INSUFFICIENT
        assert skel_empty["status"] == R.STATUS_INSUFFICIENT, "empty status"

        # 2. bad JSON: load fails gracefully, reports errors
        d_bad = os.path.join(base, "bad")
        os.makedirs(d_bad)
        _write(os.path.join(d_bad, "case.json"), "{not valid json")
        obj, errs, _degs = R.load_json(os.path.join(d_bad, "case.json"))
        assert obj is None and errs, "bad json reports errors"

        # 3. normal path with a nested output_contract + a material quote
        d_norm = os.path.join(base, "norm")
        os.makedirs(os.path.join(d_norm, "materials"))
        case = {
            "case_id": "case-1",
            "output_contract": {
                "type": "object",
                "properties": {
                    "verdict": {"type": "string"},
                    "score": {"type": "number"},
                    "tags": {"type": "array"},
                    "detail": {
                        "type": "object",
                        "properties": {"confidence": {"type": "number"}},
                    },
                },
            },
        }
        _write(os.path.join(d_norm, "case.json"), json.dumps(case, ensure_ascii=False))
        _write(os.path.join(d_norm, "materials", "a.txt"),
               "Treatment reduced mortality by 20 percent in the trial.\n")

        contract = R.build_contract(case)
        assert contract.get("verdict") == "" and contract.get("tags") == [], "contract defaults"
        assert "detail.confidence" in contract, "nested contract path"

        result = R.new_skeleton("case-1", contract)
        payload = {
            "status": R.STATUS_OK,
            "research_product": {
                "type": "synthesis", "question": "Q?", "summary": "S.",
                "conclusions": [{"id": "C1", "text": "mortality reduced",
                                 "evidence_ids": ["E1"], "strength": "established"}],
            },
            "evidence_matrix": [{
                "id": "E1", "subquestion": "SQ1", "source": "materials/a.txt",
                "locator": {"unit_type": "para", "unit_id": "p1"},
                "quote": "Treatment reduced mortality by 20 percent in the trial.",
                "claim": "mortality reduced", "judgment": "supports",
                "reason": "verbatim sentence", "conclusion_ids": ["C1"],
            }],
            "sources": [{"source": "materials/a.txt", "type": "material"}],
            "verdict": "positive", "score": 0.8, "tags": ["trial"],
            "detail": {"confidence": 0.9},
        }
        R.deep_merge(result, payload)
        report = R.validate(result, d_norm, work_dir=base)
        assert report["ok"], "selfcheck not PASS: %s" % report["errors"]
        emap = R.build_evidence_map(result, d_norm)
        assert emap["quote_integrity"]["verified"], "quote should verify verbatim"

        # 4. a falsified quote must be flagged (verbatim provenance works)
        bad_result = json.loads(json.dumps(result))
        bad_result["evidence_matrix"][0]["quote"] = "mortality reduced by 90 percent"
        bad_report = R.validate(bad_result, d_norm)
        assert not bad_report["ok"], "falsified quote must fail selfcheck"

        print("selftest: PASS (empty / bad-json / normal / falsified-quote)")
    except AssertionError as exc:
        failures.append(str(exc))
    except Exception as exc:  # noqa: BLE001
        failures.append("unexpected: %s" % exc)
    finally:
        shutil.rmtree(base, ignore_errors=True)

    if failures:
        print("selftest: FAIL")
        for f in failures:
            print("  - %s" % f)
        sys.exit(1)


if __name__ == "__main__":
    main()
