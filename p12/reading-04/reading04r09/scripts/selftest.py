#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""multi-doc-compare 离线自检（synthetic 输入，不访问网络，纯标准库）。

覆盖：空输入、坏 JSON、缺输入、契约回填、验证器、finalize 产物、确定性、
字段字典完整性。运行：python3 scripts/selftest.py
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {name}")
    else:
        FAIL += 1
        print(f"[FAIL] {name} {detail}")


def write_file(path, content, binary=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if binary else "w"
    kw = {} if binary else {"encoding": "utf-8"}
    with open(path, mode, **kw) as fh:
        fh.write(content)


def run_main(args):
    from contextlib import redirect_stdout
    import io
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main.main(args)
    return code, buf.getvalue()


def test_empty_input():
    d = tempfile.mkdtemp(prefix="mdc-empty-")
    inp, out, work = os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work")
    os.makedirs(inp)
    code, _ = run_main(["bootstrap", "--input", inp, "--output", out, "--work", work])
    result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("空输入 → insufficient_evidence 且退出码 0",
          code == 0 and result["status"] == "insufficient_evidence", f"code={code}")
    check("空输入骨架含 sources/uncertainty/change_log",
          "sources" in result and "uncertainty" in result and "change_log" in result)
    shutil.rmtree(d, ignore_errors=True)


def test_bad_json():
    d = tempfile.mkdtemp(prefix="mdc-bad-")
    inp, out, work = os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work")
    os.makedirs(inp)
    write_file(os.path.join(inp, "case.json"), "{not valid json")
    code, _ = run_main(["bootstrap", "--input", inp, "--output", out, "--work", work])
    result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("坏 JSON → input_error 且 errors 已记录",
          code == 0 and result["status"] == "input_error" and result.get("errors"),
          f"status={result['status']}")
    shutil.rmtree(d, ignore_errors=True)


def test_contract_and_workorder():
    d = tempfile.mkdtemp(prefix="mdc-case-")
    inp, out, work = os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work")
    os.makedirs(os.path.join(inp, "materials"))
    write_file(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "case-test-1",
        "output_contract": {"answer": None, "comparison": None, "extra_list": []},
    }, ensure_ascii=False))
    write_file(os.path.join(inp, "comparison-workorder.json"), json.dumps({
        "research_question": "某吸附剂对染料的去除效果比较",
        "documents": [
            {"source_document_id": "doc-a", "source_file": "a.pdf", "title": "Paper A"},
            {"source_document_id": "doc-b", "source_file": "b.pdf", "title": "Paper B"},
        ],
    }, ensure_ascii=False))
    write_file(os.path.join(inp, "materials", "a.pdf"), b"%PDF-1.4\nfake", binary=True)
    write_file(os.path.join(inp, "materials", "b.pdf"), b"%PDF-1.4\nfake", binary=True)

    code, _ = run_main(["bootstrap", "--input", inp, "--output", out, "--work", work])
    result = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("契约字段原样回填顶层", all(k in result for k in ("answer", "comparison", "extra_list")))
    check("workorder 文档清单预填", len(result["comparison"]["documents"]) == 2)
    check("研究问题预填", result["research_question"] == "某吸附剂对染料的去除效果比较")
    check("字段字典预填 12 字段", len(result["comparison"]["field_definitions"]) == 12)

    # 构造一份"合格"的 result 供 verify / finalize
    row = {
        "source_document_id": "doc-a",
        "title": "Paper A",
        "cells": {
            "object": {"value": "活性炭", "unit": None, "status": "reported",
                       "evidence": {"locator": "doc-a p2", "quote": "activated carbon"}},
        },
    }
    result["comparison"]["matrix"]["rows"] = [row]
    result["comparison"]["comparability"]["checks"] = [
        {"dimension": d, "comparable": True, "reason": "一致"} for d in main.COMPARABILITY_DIMENSIONS
    ]
    result["sources"] = [{"source_document_id": "doc-a", "paragraph_id": "p2",
                          "locator": "doc-a p2", "quote": "activated carbon"}]
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False)

    code, _ = run_main(["verify", "--input", inp, "--output", out])
    check("verify 对合格结果 PASS", code == 0, f"code={code}")

    code, _ = run_main(["finalize", "--input", inp, "--output", out, "--work", work])
    report_exists = os.path.isfile(os.path.join(out, "report.md"))
    csv_exists = os.path.isfile(os.path.join(out, "comparison_matrix.csv"))
    check("finalize 产出 report.md 与 comparison_matrix.csv", code == 0 and report_exists and csv_exists)

    # verify 应发现缺失 quote 的 reported cell
    result2 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    result2["comparison"]["matrix"]["rows"][0]["cells"]["material"] = {
        "value": "X", "status": "reported", "evidence": {"locator": "p3", "quote": ""}
    }
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result2, fh, ensure_ascii=False)
    code, _ = run_main(["verify", "--input", inp, "--output", out])
    check("verify 捕获缺逐字 quote", code != 0, f"code={code}")
    shutil.rmtree(d, ignore_errors=True)


def test_determinism():
    d = tempfile.mkdtemp(prefix="mdc-det-")
    inp, out1, out2, work = (os.path.join(d, "input"), os.path.join(d, "o1"),
                             os.path.join(d, "o2"), os.path.join(d, "work"))
    os.makedirs(os.path.join(inp, "materials"))
    write_file(os.path.join(inp, "case.json"), json.dumps({"case_id": "det", "output_contract": {"a": None}}))
    write_file(os.path.join(inp, "materials", "x.pdf"), b"%PDF-1.4\nx", binary=True)
    run_main(["bootstrap", "--input", inp, "--output", out1, "--work", work])
    run_main(["bootstrap", "--input", inp, "--output", out2, "--work", work])
    r1 = open(os.path.join(out1, "result.json"), encoding="utf-8").read()
    r2 = open(os.path.join(out2, "result.json"), encoding="utf-8").read()
    check("两次 bootstrap 结果逐字节一致", r1 == r2)
    shutil.rmtree(d, ignore_errors=True)


def test_schema_integrity():
    check("字段字典含 12 字段", len(main.FIELD_DICTIONARY) == 12)
    check("六维可比性", len(main.COMPARABILITY_DIMENSIONS) == 6)
    ok = all(set(main.DIMENSION_FIELDS[d]) <= set(main.FIELD_DICTIONARY)
             for d in main.COMPARABILITY_DIMENSIONS)
    check("维度→字段映射都在字段字典内", ok)


def test_help_exit0():
    code, _ = run_main(["--help"])
    check("main.py --help 退出码 0", code == 0, f"code={code}")


def main_test():
    test_empty_input()
    test_bad_json()
    test_contract_and_workorder()
    test_determinism()
    test_schema_integrity()
    test_help_exit0()
    print(f"\nselftest: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main_test())
