#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检 + 运行时 result.json 契约校验

两种模式：
  1) 自检（默认）：在临时目录构造空输入 / 坏 JSON / 完整流程三类夹具，跑 bootstrap 与 compare，
     断言 result.json 契约成立；全部通过退出码 0，任一失败退出码 1。
  2) 契约校验：`--check /path/to/result.json [--contract /path/to/case.json]`
     校验 result.json 顶层键、状态枚举、output_contract 字段回填。

只依赖标准库；不写入用户目录，不伪造运行记录。
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bootstrap  # noqa: E402
import compare  # noqa: E402

VALID_STATUSES = {"ok", "partial", "insufficient_evidence", "input_error"}
REQUIRED_KEYS = ["case_id", "status", "sources", "uncertainty", "change_log"]


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            obj = json.loads(fh.read())
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def validate_result(obj: dict, contract: dict | None = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(obj, dict):
        return ["result.json 不是 JSON 对象"]
    if "case_id" not in obj:
        errors.append("缺 case_id")
    if obj.get("status") not in VALID_STATUSES:
        errors.append("status 不在 %s" % sorted(VALID_STATUSES))
    for key in REQUIRED_KEYS:
        if key not in obj:
            errors.append("缺顶层键 %s" % key)
    if not isinstance(obj.get("sources"), list):
        errors.append("sources 应为数组")
    if not isinstance(obj.get("uncertainty"), dict):
        errors.append("uncertainty 应为对象")
    if not isinstance(obj.get("change_log"), list):
        errors.append("change_log 应为数组")
    if contract:
        for key in contract:
            if key not in obj:
                errors.append("缺 output_contract 字段 %s" % key)
    return errors


def _run_case(tmp: Path, name: str, setup) -> tuple[str, dict | None, str | None]:
    """运行一个夹具，返回 (状态, result 对象, 失败原因)。"""
    inp = tmp / name / "input"
    out = tmp / name / "output"
    work = tmp / name / "work"
    inp.mkdir(parents=True, exist_ok=True)
    setup(inp, work)
    rc = bootstrap.run(inp, out, work)
    result = _read_json(out / "result.json")
    if result is None:
        return "no_result", None, "bootstrap 未产出 result.json"
    return str(result.get("status")), result, ("bootstrap_exit=%d" % rc) if rc != 0 else None


def fixture_empty(tmp: Path) -> bool:
    """空输入 → insufficient_evidence + 契约成立。"""
    status, result, err = _run_case(tmp, "empty", lambda i, w: None)
    ok = (status == "insufficient_evidence") and (err is None) and not validate_result(result)
    return ok


def fixture_bad_json(tmp: Path) -> bool:
    """坏 JSON 工作单 → input_error + 契约成立。"""
    def setup(inp: Path, work: Path):
        (inp / "comparison-workorder.json").write_text("{ this is not json", encoding="utf-8")
    status, result, err = _run_case(tmp, "badjson", setup)
    ok = (status == "input_error") and (err is None) and not validate_result(result)
    return ok


def fixture_full_flow(tmp: Path) -> bool:
    """完整流程：工作单 + 两篇归一记录 → 矩阵两行 + 结论冲突归因。"""
    def setup(inp: Path, work: Path):
        (inp / "comparison-workorder.json").write_text(json.dumps({
            "case_id": "case-selftest",
            "output_contract": {"answer": None, "comparison_summary": None},
            "corpus": [
                {"source_document_id": "doc-a", "file": "a.pdf"},
                {"source_document_id": "doc-b", "file": "b.pdf"},
            ],
        }), encoding="utf-8")
        (inp / "a.pdf").write_bytes(b"%PDF-1.4\nfake")
        (inp / "b.pdf").write_bytes(b"%PDF-1.4\nfake")
        work.mkdir(parents=True, exist_ok=True)
        doc = {
            "case_id": "case-selftest",
            "documents": [
                {
                    "source_document_id": "doc-a", "title": "Paper A", "file": "a.pdf",
                    "locator": "p1", "status": "ok",
                    "fields": {
                        "object": {"value": "污染物X", "locator": "p1.col1", "quote": "We study pollutant X.", "status": "reported"},
                        "dataset": {"value": "数据集D", "locator": "p2", "quote": "dataset D.", "status": "reported"},
                        "method": {"value": "方法M", "locator": "p3", "quote": "method M.", "status": "reported"},
                        "condition": {"value": "预算B", "locator": "p4", "quote": "budget B.", "status": "reported"},
                        "metric": {"value": "去除率", "unit": "%", "locator": "p5", "quote": "removal rate.", "status": "reported"},
                        "conclusion": {"value": "90", "unit": "%", "locator": "p6", "quote": "90% removal.", "status": "reported"},
                        "limitation": {"status": "not_reported"},
                    },
                    "results": [{"metric": "去除率", "value": "90", "unit": "%", "locator": "p6", "quote": "90% removal."}],
                },
                {
                    "source_document_id": "doc-b", "title": "Paper B", "file": "b.pdf",
                    "locator": "p1", "status": "ok",
                    "fields": {
                        "object": {"value": "污染物X", "locator": "p1.col1", "quote": "We study pollutant X.", "status": "reported"},
                        "dataset": {"value": "数据集D", "locator": "p2", "quote": "dataset D.", "status": "reported"},
                        "method": {"value": "方法M", "locator": "p3", "quote": "method M.", "status": "reported"},
                        "condition": {"value": "预算B", "locator": "p4", "quote": "budget B.", "status": "reported"},
                        "metric": {"value": "去除率", "unit": "%", "locator": "p5", "quote": "removal rate.", "status": "reported"},
                        "conclusion": {"value": "70", "unit": "%", "locator": "p6", "quote": "70% removal.", "status": "reported"},
                        "limitation": {"status": "not_reported"},
                    },
                    "results": [{"metric": "去除率", "value": "70", "unit": "%", "locator": "p6", "quote": "70% removal."}],
                },
            ],
        }
        (work / "documents.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    inp = tmp / "full" / "input"
    out = tmp / "full" / "output"
    work = tmp / "full" / "work"
    inp.mkdir(parents=True, exist_ok=True)
    setup(inp, work)
    if bootstrap.run(inp, out, work) != 0:
        return False
    if compare.run(inp, work, out) != 0:
        return False
    result = _read_json(out / "result.json")
    if result is None:
        return False
    matrix = result.get("comparison", {}).get("matrix", [])
    if len(matrix) != 2:
        return False
    if validate_result(result, contract={"answer": None, "comparison_summary": None}):
        return False
    # 结论取值 90% vs 70% 且可比轴一致 → 应判未解释冲突，进入 pending_human。
    syn = result.get("comparison", {}).get("synthesis", {})
    if syn.get("consensus") not in ("冲突", "部分一致"):
        return False
    if not syn.get("unexplained_conflict"):
        return False
    return True


def self_test() -> int:
    passed, failed = [], []
    with tempfile.TemporaryDirectory(prefix="scidoc-compare-selftest-") as tmp:
        base = Path(tmp)
        for name, fn in [
            ("empty_input", fixture_empty),
            ("bad_json", fixture_bad_json),
            ("full_flow", fixture_full_flow),
        ]:
            try:
                if fn(base):
                    passed.append(name)
                else:
                    failed.append(name)
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{name}:{exc!r}")
    print("=== sci-doc-compare 自检 ===")
    print("通过：%s" % (", ".join(passed) if passed else "无"))
    if failed:
        print("失败：%s" % ", ".join(failed))
        return 1
    print("全部通过。")
    return 0


def check_mode(result_path: Path, contract_path: Path | None) -> int:
    result = _read_json(result_path)
    if result is None:
        print("[selftest] %s 不是合法 JSON 或不存在。" % result_path, file=sys.stderr)
        return 1
    contract = None
    if contract_path is not None:
        obj = _read_json(contract_path)
        if obj is not None:
            contract = obj.get("output_contract") if isinstance(obj.get("output_contract"), dict) else None
    errors = validate_result(result, contract)
    if errors:
        print("[selftest] 契约校验失败：")
        for e in errors:
            print("  - %s" % e)
        return 1
    print("[selftest] %s 契约校验通过（status=%s）。" % (result_path, result.get("status")))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="selftest.py",
        description="Skill 自检与 result.json 契约校验（仅标准库）。",
    )
    parser.add_argument("--check", metavar="RESULT_JSON", help="校验指定 result.json")
    parser.add_argument("--contract", metavar="CASE_JSON", help="配合 --check 提供工作单以校验 output_contract")
    args = parser.parse_args(argv)
    if args.check:
        return check_mode(Path(args.check), Path(args.contract) if args.contract else None)
    return self_test()


if __name__ == "__main__":
    sys.exit(main())
