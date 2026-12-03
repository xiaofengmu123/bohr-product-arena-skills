#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入 / 坏 JSON / 缺 case.json / 正常输入 四类场景。

每个场景都在临时目录里临时构造输入（不随包分发示例答案或正式测试产物），
运行 bootstrap 与 verify，断言 bootstrap 不崩溃、result.json 合法、verify 通过。

用法：
    python3 -B scripts/selftest.py
    python3 -B scripts/selftest.py --help

退出码：0 = 全部通过；1 = 存在失败。仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bootstrap  # noqa: E402
import verify as verify_mod  # noqa: E402


MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>\nendobj\n"
    b"4 0 obj\n<< /Length 44 >>\nstream\n"
    b"BT /F1 12 Tf 72 720 Td (synthetic selftest pdf) Tj ET\n"
    b"endstream\nendobj\n"
    b"trailer\n<< /Root 1 0 R /Size 5 >>\n%%EOF\n"
)


def write(path: str, content: bytes | str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(content, bytes) else "w"
    kwargs = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as fh:
        fh.write(content)


def run_one(name: str, populate) -> bool:
    """populate(input_dir) 构造一个场景；返回是否通过。"""
    base = tempfile.mkdtemp(prefix=f"selftest-{name}-")
    input_dir = os.path.join(base, "input")
    output_dir = os.path.join(base, "output")
    work_dir = os.path.join(base, "work")
    os.makedirs(input_dir, exist_ok=True)
    populate(input_dir)

    ok = True
    # bootstrap 必须退出码 0 且产出合法 result.json
    code = bootstrap.run_bootstrap(input_dir, output_dir, work_dir)
    if code != 0:
        print(f"[FAIL] {name}: bootstrap exit {code}")
        ok = False
    result_path = os.path.join(output_dir, "result.json")
    if not os.path.isfile(result_path):
        print(f"[FAIL] {name}: result.json not written")
        ok = False
        shutil.rmtree(base, ignore_errors=True)
        return ok
    result = verify_mod.load_json(result_path)
    if not isinstance(result, dict):
        print(f"[FAIL] {name}: result.json not a JSON object")
        ok = False
        shutil.rmtree(base, ignore_errors=True)
        return ok

    # 每场景预期的诚实状态
    expected = {
        "empty_input": "insufficient_evidence",
        "bad_json": "input_error",
        "missing_case": "input_error",
        "normal": "partial",
    }.get(name)
    if expected and result.get("status") != expected:
        print(f"[FAIL] {name}: status={result.get('status')}, expected={expected}")
        ok = False

    # verify 必须通过（骨架本身应是合法产物）
    vcode = verify_mod.verify(result_path, list((result.get("evidence_map") or {}).keys()) or None)
    if vcode != 0:
        print(f"[FAIL] {name}: verify exit {vcode}")
        ok = False

    print(f"[{'PASS' if ok else 'FAIL'}] {name}: status={result.get('status')}")
    shutil.rmtree(base, ignore_errors=True)
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="selftest.py", description="self-check on temporary inputs")
    parser.parse_args(argv)

    cases = []

    def empty_input(d):
        pass

    def bad_json(d):
        write(os.path.join(d, "case.json"), "{not valid json")

    def missing_case(d):
        write(os.path.join(d, "task.md"), "# task\nsynthetic\n")
        write(os.path.join(d, "paper.pdf"), MINIMAL_PDF)

    def normal(d):
        write(os.path.join(d, "case.json"), json.dumps({
            "case_id": "selftest-case-001",
            "output_contract": {"answer": None, "method": None, "metric": None},
        }, ensure_ascii=False))
        write(os.path.join(d, "task.md"), "# task\nanswer with evidence\n")
        write(os.path.join(d, "paper.pdf"), MINIMAL_PDF)

    cases = [
        ("empty_input", empty_input),
        ("bad_json", bad_json),
        ("missing_case", missing_case),
        ("normal", normal),
    ]

    passed = 0
    for name, populate in cases:
        if run_one(name, populate):
            passed += 1

    # 附加：sortblocks 确定性自检
    try:
        blocks = [
            {"page": 1, "x0": 300, "top": 100, "x1": 500, "bottom": 110, "text": "right top"},
            {"page": 1, "x0": 50, "top": 100, "x1": 250, "bottom": 110, "text": "left top"},
            {"page": 1, "x0": 50, "top": 120, "x1": 250, "bottom": 130, "text": "left bottom"},
        ]
        ordered = bootstrap.sort_blocks(blocks)
        texts = [b["text"] for b in ordered]
        assert texts == ["left top", "left bottom", "right top"], texts
        assert ordered[0]["locator"] == "p1.col1.b1"
        passed += 1
        print("[PASS] sortblocks: deterministic multi-column order")
    except AssertionError as exc:
        print(f"[FAIL] sortblocks: {exc}")

    total = len(cases) + 1
    print(f"\nselftest summary: {passed}/{total} passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
