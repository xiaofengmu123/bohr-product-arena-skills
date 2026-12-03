#!/usr/bin/env python3
"""selftest.py — smoke tests for the deep-research skill runtime.

Runs in a fresh temporary directory on every invocation; it never ships
fixtures or formal test answers. Covers:

  T1 empty input     -> legal result, status=insufficient_evidence, exit 0
  T2 bad JSON        -> recorded error, no crash
  T3 normal path     -> contract backfill + evidence + selfcheck PASS
  T4 determinism     -> same input run twice yields identical content hash

Usage:  python3 -B scripts/selftest.py
Exit code 0 when all tests pass.
"""

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as R  # noqa: E402


def write(dirpath, name, text):
    path = os.path.join(dirpath, name)
    R.ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def run_pipeline(input_dir, work_dir, output_dir, payload=None, contract=None,
                 case_id="case-1"):
    """Compose the same steps main.py performs, via the shared library."""
    inv = R.discover_input(input_dir)
    case_obj, errs, degs = (None, [], [])
    if inv.get("case_json"):
        case_obj, errs, degs = R.load_json(inv["case_json"])
        contract = R.build_contract(case_obj) if contract is None else contract
    if contract is None:
        contract = copy_contract()
    result = R.build_skeleton(inv, case_obj, case_id, contract,
                              errors=errs, degradations=degs)
    if payload:
        result = R.deep_merge(result, payload)
        R.append_change(result, "merge", "selftest payload")
    result = R.finalize_result(result, input_dir, started_at=R.epoch_now() - 1.0)
    R.ensure_dir(output_dir)
    R.write_json(os.path.join(output_dir, "result.json"), result)
    R.write_json(os.path.join(output_dir, "evidence_map.json"),
                 R.build_evidence_map(result, input_dir, work_dir))
    report = R.run_selfcheck(result, input_dir, work_dir)
    return result, report


def copy_contract():
    return {
        "research_product": {"type": None, "question": "", "summary": "", "conclusions": []},
        "evidence_matrix": [],
        "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
        "sources": [],
        "pending_human": [],
        "extra_field": None,
    }


def test_empty(tmp):
    input_dir = os.path.join(tmp, "in-empty")
    work_dir = os.path.join(tmp, "work-empty")
    output_dir = os.path.join(tmp, "out-empty")
    R.ensure_dir(input_dir)
    result, report = run_pipeline(input_dir, work_dir, output_dir)
    assert result["status"] == R.STATUS_INSUFFICIENT, result["status"]
    assert result["pending_human"], "insufficient_evidence must list pending_human"
    assert report["verdict"] == "PASS", report
    # result.json must be parseable from disk
    on_disk, errs, _ = R.load_json(os.path.join(output_dir, "result.json"))
    assert isinstance(on_disk, dict) and not errs
    return "empty input -> insufficient_evidence + PASS"


def test_bad_json(tmp):
    input_dir = os.path.join(tmp, "in-bad")
    work_dir = os.path.join(tmp, "work-bad")
    output_dir = os.path.join(tmp, "out-bad")
    R.ensure_dir(input_dir)
    write(input_dir, "case.json", "{ this is not valid json !")
    write(input_dir, "task.md", "# broken task\n")
    inv = R.discover_input(input_dir)
    case_obj, errs, degs = R.load_json(inv["case_json"])
    assert case_obj is None and errs, "bad JSON must be reported"
    result, report = run_pipeline(input_dir, work_dir, output_dir,
                                  contract=copy_contract())
    assert result["status"] == R.STATUS_INPUT_ERROR, result["status"]
    assert any("bad JSON" in e for e in result["errors"]), result["errors"]
    return "bad JSON -> input_error, recorded, no crash"


def test_normal(tmp):
    input_dir = os.path.join(tmp, "in-normal")
    work_dir = os.path.join(tmp, "work-normal")
    output_dir = os.path.join(tmp, "out-normal")
    R.ensure_dir(input_dir)
    contract = copy_contract()
    write(input_dir, "case.json", json.dumps({
        "case_id": "case-1",
        "output_contract": contract,
    }, ensure_ascii=False, indent=2))
    write(input_dir, "task.md", "# 评估某干预的效果\n")
    write(input_dir, "materials/note.md",
          "# 材料\n\n第2段：Vitamin D supplementation reduced fall risk by 23% (n=1,204).\n")
    quote = "Vitamin D supplementation reduced fall risk by 23% (n=1,204)."
    eid = R.stable_id("E", "materials/note.md", "para:materials/note.md ¶2", quote)
    cid = R.stable_id("C", eid, "intervention effect")
    payload = {
        "research_product": {
            "type": "synthesis",
            "question": "Vitamin D 是否能降低跌倒风险？",
            "summary": "材料显示干预与跌倒风险下降相关。",
            "conclusions": [{
                "id": cid, "text": "该材料报告跌倒风险下降 23%。",
                "evidence_ids": [eid], "strength": "inferred",
                "subquestion_ids": ["SQ1"],
            }],
        },
        "evidence_matrix": [{
            "id": eid, "subquestion": "SQ1", "source": "materials/note.md",
            "locator": {"unit_type": "para", "unit_id": "materials/note.md ¶2"},
            "quote": quote, "claim": "干预使跌倒风险下降 23%",
            "judgment": "supports", "reason": "逐字引用命中材料",
            "conclusion_ids": [cid],
        }],
        "sources": [{"id": "S1", "path": "materials/note.md", "kind": "md",
                     "title": "note.md", "note": "synthetic selftest fixture"}],
        "uncertainty": {
            "conflicts": [],
            "biases": [],
            "gaps": [{"id": "G1", "text": "缺少对照组与随机化信息",
                       "basis": "检索缺口", "affects": "因果判断"}],
            "undetermined": [],
        },
    }
    result, report = run_pipeline(input_dir, work_dir, output_dir, payload=payload)
    # contract field backfilled
    assert "extra_field" in result and result["extra_field"] is None, result
    # evidence backlinked and quote verified
    assert result["research_product"]["conclusions"], "conclusions empty"
    assert report["verdict"] == "PASS", report
    emap, errs, _ = R.load_json(os.path.join(output_dir, "evidence_map.json"))
    assert eid in emap["quote_integrity"]["verified"], emap["quote_integrity"]
    return "normal path -> contract backfill + quote verified + PASS"


def test_determinism(tmp):
    input_dir = os.path.join(tmp, "in-det")
    work_a = os.path.join(tmp, "work-a")
    work_b = os.path.join(tmp, "work-b")
    out_a = os.path.join(tmp, "out-a")
    out_b = os.path.join(tmp, "out-b")
    R.ensure_dir(input_dir)
    write(input_dir, "case.json", json.dumps({
        "case_id": "case-1",
        "output_contract": copy_contract(),
    }, ensure_ascii=False, indent=2))
    write(input_dir, "materials/a.txt", "baseline text\n")
    payload = {
        "research_product": {
            "type": "trend", "question": "确定性测试", "summary": "两次运行一致",
            "conclusions": [{
                "id": R.stable_id("C", "a", "determinism"),
                "text": "同一输入两次运行产物一致。",
                "evidence_ids": [R.stable_id("E", "materials/a.txt", "line:1", "baseline text")],
                "strength": "established",
            }],
        },
        "evidence_matrix": [{
            "id": R.stable_id("E", "materials/a.txt", "line:1", "baseline text"),
            "subquestion": "SQ1", "source": "materials/a.txt",
            "locator": {"unit_type": "line", "unit_id": "materials/a.txt:1"},
            "quote": "baseline text", "claim": "确定性成立",
            "judgment": "supports", "reason": "命中材料",
            "conclusion_ids": [R.stable_id("C", "a", "determinism")],
        }],
        "sources": [],
        "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
    }
    r1, _ = run_pipeline(input_dir, work_a, out_a, payload=payload)
    r2, _ = run_pipeline(input_dir, work_b, out_b, payload=payload)
    h1 = r1["run_manifest"]["content_sha256"]
    h2 = r2["run_manifest"]["content_sha256"]
    assert h1 == h2, (h1, h2)
    assert r1["run_manifest"]["input_fingerprint"] == \
        r2["run_manifest"]["input_fingerprint"]
    return "determinism -> identical content_sha256 + fingerprint"


def main():
    results = []
    with tempfile.TemporaryDirectory(prefix="sci-skill-selftest-") as tmp:
        for name, func in (
            ("T1 empty input", test_empty),
            ("T2 bad JSON", test_bad_json),
            ("T3 normal path", test_normal),
            ("T4 determinism", test_determinism),
        ):
            try:
                detail = func(tmp)
                results.append((name, "PASS", detail))
            except AssertionError as exc:
                results.append((name, "FAIL", str(exc)))
            except Exception as exc:  # noqa: BLE001
                results.append((name, "ERROR", "%s: %s" % (type(exc).__name__, exc)))
    failed = 0
    for name, status, detail in results:
        print("%s  %-14s %s" % (status, name, detail))
        if status != "PASS":
            failed += 1
    print("selftest: %d/%d passed" % (len(results) - failed, len(results)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
