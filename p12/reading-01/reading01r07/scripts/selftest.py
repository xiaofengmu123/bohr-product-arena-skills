#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 包级自检。

覆盖七类场景：空输入 / 坏 JSON / 缺 case.json / 超大文件 / 正常契约 /
布局还原 / 契约校验。仅标准库，确定性，退出码 0 = 全部通过。
用法:
    python3 -B scripts/selftest.py
"""

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bootstrap
import layout
import verify

RESULTS = []


def _run(label, fn):
    try:
        fn()
        RESULTS.append(True)
        print("[selftest] PASS: %s" % label)
    except AssertionError as exc:
        RESULTS.append(False)
        print("[selftest] FAIL: %s -> %s" % (label, exc))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append(False)
        print("[selftest] FAIL: %s -> %r" % (label, exc))


def _write(path, data, mode="wb"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as fh:
        fh.write(data)


def _bootstrap(input_dir, out, work):
    code = bootstrap.main(["--input", input_dir, "--output", out, "--work", work])
    assert code == 0, "bootstrap 退出码 %d" % code
    with open(os.path.join(out, "result.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def main():
    root = tempfile.mkdtemp(prefix="sci-pdf-selftest-")

    def test_empty_input():
        base = os.path.join(root, "t1")
        d = os.path.join(base, "input")
        os.makedirs(d)
        r = _bootstrap(d, os.path.join(base, "output"), os.path.join(base, "work"))
        assert r["status"] == "insufficient_evidence", r["status"]
        assert "answer" in r, "缺省契约字段 answer 未回填"
        assert isinstance(r["sources"], list) and isinstance(r["change_log"], list)

    def test_bad_json():
        base = os.path.join(root, "t2")
        d = os.path.join(base, "input")
        os.makedirs(d)
        _write(os.path.join(d, "case.json"), "{bad json", "w")
        _write(os.path.join(d, "task.md"), "# t\n", "w")
        r = _bootstrap(d, os.path.join(base, "output"), os.path.join(base, "work"))
        assert r["status"] == "input_error", r["status"]
        assert isinstance(r["errors"], list) and r["errors"]

    def test_missing_case():
        base = os.path.join(root, "t3")
        d = os.path.join(base, "input")
        os.makedirs(d)
        _write(os.path.join(d, "task.md"), "# t\n", "w")
        _write(os.path.join(d, "paper.pdf"), b"%PDF-1.7\nfake")
        r = _bootstrap(d, os.path.join(base, "output"), os.path.join(base, "work"))
        assert r["status"] == "insufficient_evidence", r["status"]
        assert any("missing_case_json" in (l or "") for l in r["limitations"])

    def test_oversized():
        base = os.path.join(root, "t4")
        d = os.path.join(base, "input")
        os.makedirs(d)
        _write(os.path.join(d, "case.json"),
               json.dumps({"case_id": "c1", "output_contract": {"answer": "x"}}), "w")
        _write(os.path.join(d, "task.md"), "# t\n", "w")
        _write(os.path.join(d, "paper.pdf"), b"%PDF-1.7\nfake")
        big = os.path.join(d, "huge.txt")
        with open(big, "wb") as fh:
            fh.truncate(bootstrap.TEXT_SIZE_LIMIT + 10)
        r = _bootstrap(d, os.path.join(base, "output"), os.path.join(base, "work"))
        assert any("oversized_text_material" in (l or "") for l in r["limitations"])

    def test_valid_contract():
        base = os.path.join(root, "t5")
        d = os.path.join(base, "input")
        os.makedirs(d)
        _write(os.path.join(d, "case.json"),
               json.dumps({"case_id": "case-01",
                           "output_contract": {"abstract": "论文摘要", "title": "论文标题"}}), "w")
        _write(os.path.join(d, "task.md"), "# t\n", "w")
        _write(os.path.join(d, "paper.pdf"), b"%PDF-1.7\nfake")
        r = _bootstrap(d, os.path.join(base, "output"), os.path.join(base, "work"))
        assert r["status"] == "partial", r["status"]
        assert r["abstract"] is None and r["title"] is None
        assert r["case_id"] == "case-01"
        assert set(("not_reported", "conflicts", "low_confidence")) <= set(r["uncertainty"])
        return d, os.path.join(base, "output")

    def test_layout():
        base = os.path.join(root, "t6")
        os.makedirs(base, exist_ok=True)
        blk = os.path.join(base, "blocks.jsonl")
        lines = [
            {"page": 1, "x0": 70, "top": 20, "x1": 530, "bottom": 32, "text": "Header text"},
            {"page": 1, "x0": 70, "top": 80, "x1": 290, "bottom": 95, "text": "Left1"},
            {"page": 1, "x0": 70, "top": 98, "x1": 290, "bottom": 113, "text": "Left2"},
            {"page": 1, "x0": 70, "top": 116, "x1": 290, "bottom": 131, "text": "Left3"},
            {"page": 1, "x0": 310, "top": 80, "x1": 530, "bottom": 95, "text": "Right1"},
            {"page": 1, "x0": 310, "top": 98, "x1": 530, "bottom": 113, "text": "Right2"},
            {"page": 1, "x0": 310, "top": 116, "x1": 530, "bottom": 131, "text": "Right3"},
            {"page": 1, "x0": 70, "top": 780, "x1": 530, "bottom": 792, "text": "Footer text"},
        ]
        _write(blk, "\n".join(json.dumps(x) for x in lines), "w")
        out_path = os.path.join(base, "structure.json")
        code = layout.main(["--blocks", blk, "--out", out_path])
        assert code == 0
        st = json.load(open(out_path, encoding="utf-8"))
        assert len(st["pages"]) == 1
        p = st["pages"][0]
        assert p["columns"] == 2, p["columns"]
        assert p["header"] == ["Header text"]
        assert p["footer"] == ["Footer text"]
        col_types = [b["type"] for b in p["reading_order"] if b["type"] in ("col1", "col2")]
        assert col_types.count("col1") == 3 and col_types.count("col2") == 3

    def test_verify_ok():
        base = os.path.join(root, "t7")
        d = os.path.join(base, "input")
        os.makedirs(d)
        _write(os.path.join(d, "case.json"),
               json.dumps({"case_id": "case-02", "output_contract": {"abstract": "x"}}), "w")
        _write(os.path.join(d, "task.md"), "# t\n", "w")
        _write(os.path.join(d, "paper.pdf"), b"%PDF-1.7\nfake")
        out = os.path.join(base, "output")
        _bootstrap(d, out, os.path.join(base, "work"))
        problems = verify.check(os.path.join(out, "result.json"), os.path.join(d, "case.json"))
        assert problems == [], problems

    def test_verify_bad():
        base = os.path.join(root, "t8")
        os.makedirs(base, exist_ok=True)
        case_path = os.path.join(base, "case.json")
        result_path = os.path.join(base, "result.json")
        _write(case_path, json.dumps({"case_id": "c", "output_contract": {"a": "x"}}), "w")
        _write(result_path, json.dumps({"case_id": "c", "status": "ok", "a": None}), "w")
        problems = verify.check(result_path, case_path)
        assert problems, "缺 sources 应被检出"

    tests = [
        ("空输入目录", test_empty_input),
        ("坏 JSON", test_bad_json),
        ("缺 case.json", test_missing_case),
        ("超大文件", test_oversized),
        ("正常契约", test_valid_contract),
        ("布局还原", test_layout),
        ("契约校验-通过", test_verify_ok),
        ("契约校验-拒绝", test_verify_bad),
    ]
    for label, fn in tests:
        _run(label, fn)

    shutil.rmtree(root, ignore_errors=True)
    passed = sum(RESULTS)
    print("[selftest] %d/%d 通过" % (passed, len(tests)))
    return 0 if passed == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
