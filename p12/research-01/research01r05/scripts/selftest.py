#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — smoke tests for the deep-research runtime (standard library only).

Covers the reliability contract: empty input dir, unparseable case.json,
missing case.json, and a normal path with a nested output_contract. The whole
pipeline (skeleton -> merge -> finalize -> selfcheck) runs in-process.

Exit code: 0 when every assertion passes, 1 otherwise.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main as M
import core_impl as R


def ns(input_dir, output_dir, work_dir, **kw):
    a = argparse.Namespace(input=input_dir, output=output_dir, work=work_dir)
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def load(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def make_case(root):
    write(os.path.join(root, "case.json"), json.dumps({
        "case_id": "case-demo-001",
        "task": {"question": "评估方法 X 在条件 Y 下的证据强度"},
        "output_contract": {
            "research_product": {
                "type": "synthesis",
                "question": "",
                "summary": "",
                "conclusions": [],
            },
            "evidence_matrix": [],
            "uncertainty": {"conflicts": [], "gaps": [], "undetermined": []},
        },
    }, ensure_ascii=False))
    write(os.path.join(root, "task.md"), "# 任务\n评估方法 X 在条件 Y 下的证据强度。\n")
    os.makedirs(os.path.join(root, "materials"), exist_ok=True)
    write(os.path.join(root, "materials", "paper_a.md"),
          "# 论文 A\n\n方法 X 在条件 Y 下将误差降低 32%。\n\n这是结论句的直接来源片段。\n")


def make_payload(work):
    write(os.path.join(work, "payload.json"), json.dumps({
        "research_product": {
            "type": "synthesis",
            "question": "评估方法 X 在条件 Y 下的证据强度",
            "summary": "材料显示方法 X 在条件 Y 下误差降低 32%。",
            "conclusions": [{
                "id": "C1",
                "text": "方法 X 在条件 Y 下将误差降低 32%。",
                "evidence_ids": ["E1"],
                "strength": "established",
            }],
        },
        "evidence_matrix": [{
            "id": "E1",
            "subquestion": "SQ1",
            "source": "materials/paper_a.md",
            "locator": {"unit_type": "para", "unit_id": "p1"},
            "quote": "方法 X 在条件 Y 下将误差降低 32%。",
            "claim": "误差降低 32%",
            "judgment": "supports",
            "reason": "逐字命中论文 A 正文",
            "conclusion_ids": ["C1"],
        }],
        "uncertainty": {"conflicts": [], "gaps": ["缺少条件 Z 下的对照数据"], "undetermined": []},
        "status": "ok",
    }, ensure_ascii=False))


def run_case(empty=False, bad_json=False, missing_case=False):
    root = tempfile.mkdtemp(prefix="selsktest-")
    i, o, w = (os.path.join(root, "input"), os.path.join(root, "output"),
               os.path.join(root, "work"))
    os.makedirs(i)
    os.makedirs(o)
    os.makedirs(w)
    if empty:
        pass
    elif bad_json:
        write(os.path.join(i, "case.json"), "{ this is not json ]")
    elif missing_case:
        write(os.path.join(i, "task.md"), "# 任务\n")
    else:
        make_case(i)
        make_payload(w)
    return i, o, w


def main():
    failures = []

    def check(cond, msg):
        if not cond:
            failures.append(msg)
        print(("PASS  " if cond else "FAIL  ") + msg)

    # 1) empty input
    i, o, w = run_case(empty=True)
    M.cmd_skeleton(ns(i, o, w))
    r = load(os.path.join(o, "result.json"))
    check(r.get("status") == R.STATUS_INSUFFICIENT, "empty dir -> insufficient_evidence")
    check(r.get("case_id") == "", "empty dir -> case_id empty string")

    # 2) unparseable case.json
    i, o, w = run_case(bad_json=True)
    M.cmd_skeleton(ns(i, o, w))
    r = load(os.path.join(o, "result.json"))
    check(r.get("status") in (R.STATUS_INPUT_ERROR, R.STATUS_PARTIAL), "bad JSON -> honest status")
    check(isinstance(r.get("errors"), list) and len(r["errors"]) > 0, "bad JSON -> error recorded")

    # 3) missing case.json
    i, o, w = run_case(missing_case=True)
    M.cmd_skeleton(ns(i, o, w))
    r = load(os.path.join(o, "result.json"))
    check(isinstance(r, dict) and "change_log" in r, "missing case.json -> valid skeleton")

    # 4) normal path: skeleton -> merge -> finalize -> selfcheck
    i, o, w = run_case()
    M.cmd_skeleton(ns(i, o, w))
    r = load(os.path.join(o, "result.json"))
    check(r.get("case_id") == "case-demo-001", "normal -> case_id extracted")
    check(r.get("status") == R.STATUS_PARTIAL, "normal skeleton -> status partial")
    check("research_product" in r and "evidence_matrix" in r, "normal -> contract echoed")

    M.cmd_merge(ns(i, o, w, payload=os.path.join(w, "payload.json")))
    r = load(os.path.join(o, "result.json"))
    ok_c, missing, mism, _ = R.check_contract_compliance(
        r, R.build_contract(load(os.path.join(i, "case.json")))[0])
    check(ok_c and not missing and not mism, "normal merge -> all contract leaves aligned")
    check(r.get("status") == "ok", "normal merge -> payload status preserved")
    cl = r.get("change_log") or []
    check(len(cl) >= 2 and all(x.get("field_paths") is not None for x in cl),
          "normal -> change_log entries audited")

    M.cmd_finalize(ns(i, o, w))
    check(os.path.isfile(os.path.join(o, "contract_report.json")), "finalize -> contract_report.json")
    check(os.path.isfile(os.path.join(o, "evidence_map.json")), "finalize -> evidence_map.json")
    check(os.path.isfile(os.path.join(o, "report.md")), "finalize -> report.md")
    cr = load(os.path.join(o, "contract_report.json"))
    check(cr.get("compliance") is True, "finalize -> contract_report compliance=true")
    em = load(os.path.join(o, "evidence_map.json"))
    qi = em.get("quote_integrity", {}).get("summary", {})
    check(qi.get("verified", 0) >= 1, "finalize -> quote re-sourced as verified")

    M.cmd_selfcheck(ns(i, o, w))
    smd = open(os.path.join(o, "selfcheck.md"), encoding="utf-8").read()
    check("结论: PASS" in smd, "selfcheck -> 结论: PASS")

    shutil.rmtree(os.path.join(i, ".."), ignore_errors=True)

    if failures:
        print("\n%d failure(s)" % len(failures))
        return 1
    print("\nall selftests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
