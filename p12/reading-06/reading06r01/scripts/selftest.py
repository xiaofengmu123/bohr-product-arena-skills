#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— 自检脚本：用临时目录模拟四类输入，验证 bootstrap/evidence/verify 的健壮性。

运行:
    python3 -B scripts/selftest.py

覆盖场景:
    1. 空输入目录      → bootstrap 退出码 0，写 insufficient_evidence 合法骨架；
    2. 缺 case.json    → bootstrap 退出码 0，写 insufficient_evidence 合法骨架；
    3. 坏 JSON         → bootstrap 退出码 0，写 input_error 合法骨架；
    4. 正常 case+材料  → bootstrap 退出码 0；补证据后 verify 退出码 0；
    5. --help          → bootstrap/evidence/verify 均 SystemExit(0)。

全部通过才退出码 0，否则 1。仅依赖 Python 标准库。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa: E402
import evidence  # noqa: E402
import verify  # noqa: E402

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")


def _read(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _run_bootstrap(d):
    return bootstrap.run(["--input", d["inp"], "--output", d["out"], "--work", d["work"]])


def _assert_skeleton(d, expect_status=None):
    result = _read(os.path.join(d["out"], "result.json"))
    assert isinstance(result.get("case_id"), str) and result["case_id"], "case_id 缺失"
    assert result.get("status") in ALLOWED_STATUS, "status 非法"
    if expect_status:
        assert result["status"] == expect_status, "status=%s != %s" % (result["status"], expect_status)
    assert isinstance(result.get("sources"), list)
    assert isinstance(result.get("evidence_map"), list)
    assert isinstance(result.get("uncertainty"), dict)
    for k in ("not_reported", "conflicts", "low_confidence"):
        assert isinstance(result["uncertainty"].get(k), list)
    assert isinstance(result.get("pending_human"), list)
    assert isinstance(result.get("change_log"), list) and result["change_log"]
    manifest = _read(os.path.join(d["work"], "manifest.json"))
    assert manifest.get("case_id") == result["case_id"]
    return result


def _case_empty(tmp):
    return {"inp": os.path.join(tmp, "empty"),
            "out": os.path.join(tmp, "out_empty"),
            "work": os.path.join(tmp, "work_empty")}


def _case_missing(tmp):
    d = {"inp": os.path.join(tmp, "missing"),
         "out": os.path.join(tmp, "out_missing"),
         "work": os.path.join(tmp, "work_missing")}
    os.makedirs(d["inp"])
    _write(os.path.join(d["inp"], "notes.md"), "# 只有材料没有 case\n")
    return d


def _case_bad_json(tmp):
    d = {"inp": os.path.join(tmp, "bad"),
         "out": os.path.join(tmp, "out_bad"),
         "work": os.path.join(tmp, "work_bad")}
    os.makedirs(d["inp"])
    _write(os.path.join(d["inp"], "case.json"), "{ not valid json !!!")
    return d


def _case_normal(tmp):
    d = {"inp": os.path.join(tmp, "normal"),
         "out": os.path.join(tmp, "out_normal"),
         "work": os.path.join(tmp, "work_normal")}
    os.makedirs(d["inp"])
    _write(os.path.join(d["inp"], "case.json"), json.dumps({
        "case_id": "case-demo-1",
        "output_contract": {"answer": None, "methods": []},
        "task": "验证两份数值方法的指标是否落在容差内",
    }, ensure_ascii=False))
    with open(os.path.join(d["inp"], "paper.pdf"), "wb") as fh:
        fh.write(b"%PDF-1.4 fake minimal body for magic detection\n%%EOF\n")
    _write(os.path.join(d["inp"], "notes.md"), "# 材料\n")
    return d


def _expect_help_exit(fn):
    try:
        fn(["--help"])
        return False
    except SystemExit as exc:
        return exc.code == 0


def _add_evidence_and_verify(d):
    result = _read(os.path.join(d["out"], "result.json"))
    result["status"] = "ok"
    result["answer"] = {"conclusion": "部分复现"}
    result["methods"] = ["method_a", "method_b"]
    result["evidence_map"] = [
        {"claim_id": "e-answer", "claim": "answer", "claim_field": "answer",
         "scope": "result", "provenance": "paper_declared", "locator": "p1.col1.b1",
         "quote": "准确率 0.912", "confidence": "high", "status": "reported",
         "value": 0.912, "page": 1, "source_file": "paper.pdf", "source_type": "table"},
        {"claim_id": "e-methods", "claim": "methods", "claim_field": "methods",
         "scope": "method", "provenance": "experiment_measured",
         "locator": "log/run.txt#L12", "quote": "method_a=0.907 method_b=0.915",
         "confidence": "high", "status": "reported", "value": [0.907, 0.915],
         "page": None, "source_file": "log/run.txt", "source_type": "log"},
    ]
    result["sources"] = [
        {"locator": "p1.col1.b1", "quote": "准确率 0.912", "page": 1, "type": "table"},
        {"locator": "log/run.txt#L12", "quote": "method_a=0.907 method_b=0.915", "type": "log"},
    ]
    result["change_log"].append({"time": "2026-12-04T00:00:00Z", "action": "selftest_fill",
                                 "status": "ok", "detail": "自检补全证据"})
    with open(os.path.join(d["out"], "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    return verify.run(["--input", os.path.join(d["inp"], "case.json"),
                       "--output", os.path.join(d["out"], "result.json")])


def main():
    tmp = tempfile.mkdtemp(prefix="sci-repro-selftest-")
    results = []

    def record(name, cond, detail=""):
        results.append((name, bool(cond), detail))
        print("PASS  %-28s %s" % (name, detail) if cond else "FAIL  %-28s %s" % (name, detail))

    try:
        # 场景 1：空输入
        d1 = _case_empty(tmp)
        code = _run_bootstrap(d1)
        record("empty_input_bootstrap", code == 0)
        try:
            _assert_skeleton(d1, "insufficient_evidence")
            record("empty_input_skeleton", True)
        except AssertionError as exc:
            record("empty_input_skeleton", False, str(exc))

        # 场景 2：缺 case.json
        d2 = _case_missing(tmp)
        code = _run_bootstrap(d2)
        record("missing_case_bootstrap", code == 0)
        try:
            _assert_skeleton(d2, "insufficient_evidence")
            record("missing_case_skeleton", True)
        except AssertionError as exc:
            record("missing_case_skeleton", False, str(exc))

        # 场景 3：坏 JSON
        d3 = _case_bad_json(tmp)
        code = _run_bootstrap(d3)
        record("bad_json_bootstrap", code == 0)
        try:
            _assert_skeleton(d3, "input_error")
            record("bad_json_skeleton", True)
        except AssertionError as exc:
            record("bad_json_skeleton", False, str(exc))

        # 场景 4：正常 case + 材料，补证据后 verify 通过
        d4 = _case_normal(tmp)
        code = _run_bootstrap(d4)
        record("normal_bootstrap", code == 0)
        _assert_skeleton(d4, "partial")
        incomplete = verify.run(["--input", os.path.join(d4["inp"], "case.json"),
                                 "--output", os.path.join(d4["out"], "result.json")])
        record("normal_incomplete_verify_nonzero", incomplete != 0)
        final = _add_evidence_and_verify(d4)
        record("normal_complete_verify_zero", final == 0)
        # evidence check 也应通过
        ec = evidence.run(["check", "--input", os.path.join(d4["inp"], "case.json"),
                           "--output", os.path.join(d4["out"], "result.json")])
        record("normal_evidence_check_zero", ec == 0)

        # 场景 5：--help
        record("bootstrap_help", _expect_help_exit(bootstrap.run))
        record("evidence_help", _expect_help_exit(evidence.run))
        record("verify_help", _expect_help_exit(verify.run))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [name for name, ok, _ in results if not ok]
    print("\n%d/%d 项通过" % (sum(1 for _, ok, _ in results if ok), len(results)))
    if failed:
        print("失败项: %s" % ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
