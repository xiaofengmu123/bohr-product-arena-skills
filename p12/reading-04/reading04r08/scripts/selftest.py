#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— sci-multidoc-compare 交付前自检 + result.json 契约校验。

两种模式：
  1) 自检（默认）：在临时目录构造“空输入 / 坏 JSON 工作单 / 完整流程”三类夹具，
     跑 bootstrap 与 assemble，断言官方 result_shape 与信封字段成立；
     全部通过退出码 0，任一失败退出码 1。
  2) 契约校验：`--check /path/to/result.json [--contract /path/to/case.json]`
     校验顶层键、status 枚举、output_contract 字段回填、matrix/comparability 类型。

只依赖标准库；不写入用户目录，不伪造运行记录。
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import core_impl as core  # noqa: E402

REQUIRED_KEYS = ["case_id", "status", "sources", "uncertainty", "change_log",
                 "field_dictionary", "matrix", "comparability", "synthesis", "coverage"]


def _read_json(path: Path):
    obj, _ = core.read_json_safe(path)
    return obj


def fixture_empty(base: Path) -> bool:
    """空输入 → insufficient_evidence + 契约成立。"""
    inp = base / "empty" / "input"
    out = base / "empty" / "output"
    work = base / "empty" / "work"
    inp.mkdir(parents=True, exist_ok=True)
    rc = core.run_bootstrap(inp, out, work)
    result = _read_json(out / "result.json")
    return (rc == 0 and result is not None
            and result.get("status") == "insufficient_evidence"
            and not core.validate_result(result))


def fixture_bad_json(base: Path) -> bool:
    """坏 JSON 工作单 → input_error + 契约成立。"""
    inp = base / "badjson" / "input"
    out = base / "badjson" / "output"
    work = base / "badjson" / "work"
    inp.mkdir(parents=True, exist_ok=True)
    (inp / "comparison-workorder.json").write_text("{ this is not json", encoding="utf-8")
    rc = core.run_bootstrap(inp, out, work)
    result = _read_json(out / "result.json")
    return (rc == 0 and result is not None
            and result.get("status") == "input_error"
            and not core.validate_result(result))


def _make_cell(value, units=None, locator="p1.col1", quote="q", dataset=None,
               metric_basis=None, condition=None):
    return {"value": value, "units": units, "dataset": dataset,
            "metric_basis": metric_basis, "condition": condition,
            "locator": locator, "paragraph_id": "p1.p2", "quote": quote,
            "status": "reported"}


def _make_doc(did, conclusion_value, metric_unit="%", object_value="污染物X",
              dataset_value="数据集D", method_value="方法M", condition_value="预算B"):
    fields = {
        "object": _make_cell(object_value),
        "dataset": _make_cell(dataset_value),
        "method": _make_cell(method_value),
        "condition": _make_cell(condition_value),
        "metric": _make_cell("去除率", units=metric_unit),
        "conclusion": _make_cell(conclusion_value, units=metric_unit),
        "limitation": {"status": "not_reported"},
    }
    return {"source_document_id": did, "title": f"Paper {did}", "file": f"{did}.pdf",
            "status": "ok", "fields": fields}


def fixture_full_flow(base: Path) -> bool:
    """完整流程：工作单 + 两篇归一记录 → 矩阵两行 → 未解释冲突进 pending_human。"""
    inp = base / "full" / "input"
    out = base / "full" / "output"
    work = base / "full" / "work"
    inp.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    (inp / "comparison-workorder.json").write_text(json.dumps({
        "case_id": "case-selftest",
        "output_contract": {"answer": None, "comparison_summary": None},
        "corpus": [{"source_document_id": "doc-a", "file": "a.pdf"},
                   {"source_document_id": "doc-b", "file": "b.pdf"}],
    }), encoding="utf-8")
    (inp / "a.pdf").write_bytes(b"%PDF-1.4\nfake")
    (inp / "b.pdf").write_bytes(b"%PDF-1.4\nfake")

    docs_obj = {"documents": [
        _make_doc("doc-a", "90"),
        _make_doc("doc-b", "70"),
    ]}
    (work / "documents.json").write_text(json.dumps(docs_obj, ensure_ascii=False),
                                         encoding="utf-8")

    if core.run_bootstrap(inp, out, work) != 0:
        return False
    if core.run_assemble(inp, work, out) != 0:
        return False
    result = _read_json(out / "result.json")
    if result is None:
        return False
    # 官方 result_shape：matrix 7 行（字段）× 2 格（文档）。
    if len(result.get("matrix", [])) != 7:
        return False
    if any(len(row.get("cells", [])) != 2 for row in result["matrix"]):
        return False
    if core.validate_result(result, contract={"answer": None, "comparison_summary": None}):
        return False
    syn = result.get("synthesis", {})
    if syn.get("consensus") not in ("冲突", "部分一致"):
        return False
    if not syn.get("unexplained_conflict"):
        return False
    if not result.get("pending_human"):
        return False
    # 六轴应全部 comparable（两文档同条件），结论 90 vs 70 冲突但无轴差异 → 未解释。
    pairs = result.get("comparability", [])
    if not pairs or pairs[0].get("verdict") != "comparable":
        return False
    # 可编辑产物存在。
    if not (out / "comparison_matrix.csv").exists():
        return False
    if not (out / "claims.jsonl").exists():
        return False
    return True


def self_test() -> int:
    passed, failed = [], []
    with tempfile.TemporaryDirectory(prefix="scimultidoc-selftest-") as tmp:
        base = Path(tmp)
        for name, fn in [("empty_input", fixture_empty),
                         ("bad_json", fixture_bad_json),
                         ("full_flow", fixture_full_flow)]:
            try:
                ok = fn(base)
                passed.append(name) if ok else failed.append(name)
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{name}:{exc!r}")
    print("=== sci-multidoc-compare 自检 ===")
    print("通过：" + (", ".join(passed) if passed else "无"))
    if failed:
        print("失败：" + ", ".join(failed))
        return 1
    print("全部通过。")
    return 0


def check_mode(result_path: Path, contract_path: Path | None) -> int:
    result = _read_json(result_path)
    if result is None:
        print(f"[selftest] {result_path} 不存在或非合法 JSON。", file=sys.stderr)
        return 1
    contract = None
    if contract_path is not None:
        cobj = _read_json(contract_path)
        if cobj and isinstance(cobj.get("output_contract"), dict):
            contract = cobj["output_contract"]
    errors = core.validate_result(result, contract)
    if errors:
        print("[selftest] 契约校验失败：")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"[selftest] {result_path} 契约校验通过（status={result.get('status')}）。")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="selftest.py",
        description="Skill 自检与 result.json 契约校验（仅标准库）。")
    parser.add_argument("--check", metavar="RESULT_JSON", help="校验指定 result.json")
    parser.add_argument("--contract", metavar="CASE_JSON",
                        help="配合 --check 提供工作单以校验 output_contract")
    args = parser.parse_args(argv)
    if args.check:
        return check_mode(Path(args.check), Path(args.contract) if args.contract else None)
    return self_test()


if __name__ == "__main__":
    sys.exit(main())
