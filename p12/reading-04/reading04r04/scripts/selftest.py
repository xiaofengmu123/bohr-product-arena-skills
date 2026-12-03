#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— 交付前自检与结果核验。

两种用法：
1) 自检（不接触正式数据）：python3 -B scripts/selftest.py --selftest
   在临时目录构造合成夹具，跑通 bootstrap → 逐篇抽取 → compare → 核验，
   并覆盖空输入、坏 JSON 两种降级场景。退出码 0 表示通过。
2) 核验已产出结果：python3 -B scripts/selftest.py --input /input/case.json
   --output /app/output/result.json
   校验 result.json 的结构契约与证据完整性。退出码 0 表示合法。

仅依赖 Python 标准库。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

# 允许同目录导入 bootstrap / compare（脚本按相对路径从包根调用）。
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bootstrap  # noqa: E402
import compare  # noqa: E402

VALID_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}


def verify_result(result: dict, contract_fields: list) -> list:
    """返回问题列表；空列表表示通过。"""
    problems = []
    if not isinstance(result, dict):
        return ["result is not a JSON object"]
    if not result.get("case_id"):
        problems.append("case_id missing or empty")
    if result.get("status") not in VALID_STATUS:
        problems.append("status invalid: %r" % result.get("status"))
    for field in contract_fields:
        if field not in result:
            problems.append("contract field missing: %s" % field)
    if not isinstance(result.get("sources"), list):
        problems.append("sources must be array")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict):
                problems.append("sources[%d] not object" % i)
                continue
            if not s.get("quote") and s.get("type") != "cell":
                problems.append("sources[%d] quote missing" % i)
            if not (s.get("locator") or s.get("paragraph_id")):
                problems.append("sources[%d] locator/paragraph_id missing" % i)
    u = result.get("uncertainty")
    if not isinstance(u, dict):
        problems.append("uncertainty must be object")
    else:
        for key in ("not_reported", "conflicts", "low_confidence"):
            if not isinstance(u.get(key), list):
                problems.append("uncertainty.%s must be array" % key)
    if not isinstance(result.get("change_log"), list):
        problems.append("change_log must be array")
    if not isinstance(result.get("limitations"), list):
        problems.append("limitations must be array")
    if not isinstance(result.get("comparison"), dict):
        problems.append("comparison must be object")
    return problems


def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def make_cell(value, unit=None, quote=None, locator=None, paragraph_id=None,
              direction=None, strength=None):
    return {"value": value, "unit": unit, "quote": quote, "locator": locator,
            "paragraph_id": paragraph_id, "direction": direction, "strength": strength}


def build_synthetic_case(tmp: Path) -> dict:
    """构造两篇门控可比、结论方向冲突的合成案例，用于自检主链路。"""
    case = {"case_id": "selftest-case-001",
            "output_contract": {"answer": {"type": "string"},
                                "comparison_matrix": {"type": "array"}}}
    workorder = {
        "case_id": "selftest-case-001",
        "question": "比较两种材料对亚甲基蓝的吸附去除能力",
        "documents": [{"source_document_id": "doc-a"}, {"source_document_id": "doc-b"}],
        "comparability_gates": ["task", "metric", "units", "material", "pollutant", "budget"],
    }
    base_fields = {
        "task": make_cell("去除率", "百分比", "removal efficiency", "p1", "p1.para1"),
        "metric": make_cell("去除率(%)", "%", "removal rate (%)", "p1", "p1.para2"),
        "units": make_cell("%", "%", "percent", "p1", "p1.para2"),
        "material": make_cell("活性炭", None, "activated carbon", "p2", "p2.para1"),
        "pollutant": make_cell("亚甲基蓝", None, "methylene blue", "p2", "p2.para2"),
        "budget": make_cell("1.0 g/L", "g/L", "dosage 1.0 g/L", "p3", "p3.para1"),
        "research_object": make_cell("吸附系统", None, "adsorption system", "p1", "p1.para1"),
        "data_source": make_cell("实验室批次实验", None, "batch experiments", "p2", "p2.para1"),
        "sample": make_cell("n=3", None, "triplicate", "p2", "p2.para2"),
        "method": make_cell("批次吸附", None, "batch adsorption", "p3", "p3.para2"),
        "conditions": make_cell("25 °C, pH 7", None, "25 C, pH 7", "p3", "p3.para3"),
        "limitations": make_cell(["未测循环再生"], None, None, None),
    }
    doc_a = dict(base_fields)
    doc_a["main_conclusion"] = make_cell("去除率随剂量升高", None, "removal increases with dosage",
                                          "p4", "p4.para1", direction="positive", strength="strong")
    doc_b = dict(base_fields)
    doc_b["material"] = make_cell("生物炭", None, "biochar", "p2", "p2.para1")
    doc_b["main_conclusion"] = make_cell("高剂量下去除率下降", None, "removal decreases at high dosage",
                                          "p4", "p4.para1", direction="negative", strength="weak")
    return case, workorder, {"doc-a": {"source_document_id": "doc-a", "document_path": "a.pdf",
                                       "extraction_status": "ok", "fields": doc_a},
                             "doc-b": {"source_document_id": "doc-b", "document_path": "b.pdf",
                                       "extraction_status": "ok", "fields": doc_b}}


def run_pipeline(tmp: Path) -> list:
    """在 tmp 上跑 bootstrap + compare + verify，返回问题列表。"""
    inp = tmp / "input"
    out = tmp / "output"
    work = tmp / "work"
    inp.mkdir(parents=True, exist_ok=True)
    (inp / "case.json").write_text(
        json.dumps({"case_id": "selftest-case-001",
                    "output_contract": {"answer": {"type": "string"},
                                        "comparison_matrix": {"type": "array"}}}),
        encoding="utf-8")
    (inp / "comparison-workorder.json").write_text(
        json.dumps({"question": "比较两种材料对亚甲基蓝的吸附去除能力"}),
        encoding="utf-8")
    rc = bootstrap.main(["--input", str(inp), "--output", str(out), "--work", str(work)])
    if rc != 0:
        return ["bootstrap failed rc=%d" % rc]
    # 写入逐篇抽取（模拟阶段 1）。
    (work / "extractions").mkdir(parents=True, exist_ok=True)
    write_json(work / "extractions" / "doc-a.json",
               {"source_document_id": "doc-a", "document_path": "a.pdf",
                "extraction_status": "ok",
                "fields": {"task": make_cell("去除率", "%", "removal efficiency", "p1", "p1.para1"),
                           "metric": make_cell("去除率(%)", "%", "removal rate (%)", "p1", "p1.para2"),
                           "units": make_cell("%", "%", "percent", "p1", "p1.para2"),
                           "material": make_cell("活性炭", None, "activated carbon", "p2", "p2.para1"),
                           "pollutant": make_cell("亚甲基蓝", None, "methylene blue", "p2", "p2.para2"),
                           "budget": make_cell("1.0 g/L", "g/L", "dosage 1.0 g/L", "p3", "p3.para1"),
                           "main_conclusion": make_cell("去除率随剂量升高", None,
                                                          "removal increases with dosage", "p4", "p4.para1",
                                                          direction="positive", strength="strong")}})
    write_json(work / "extractions" / "doc-b.json",
               {"source_document_id": "doc-b", "document_path": "b.pdf",
                "extraction_status": "ok",
                "fields": {"task": make_cell("去除率", "%", "removal efficiency", "p1", "p1.para1"),
                           "metric": make_cell("去除率(%)", "%", "removal rate (%)", "p1", "p1.para2"),
                           "units": make_cell("%", "%", "percent", "p1", "p1.para2"),
                           "material": make_cell("活性炭", None, "activated carbon", "p2", "p2.para1"),
                           "pollutant": make_cell("亚甲基蓝", None, "methylene blue", "p2", "p2.para2"),
                           "budget": make_cell("1.0 g/L", "g/L", "dosage 1.0 g/L", "p3", "p3.para1"),
                           "main_conclusion": make_cell("高剂量下去除率下降", None,
                                                          "removal decreases at high dosage", "p4", "p4.para1",
                                                          direction="negative", strength="weak")}})
    rc = compare.main(["--input", str(inp), "--output", str(out), "--work", str(work)])
    if rc != 0:
        return ["compare failed rc=%d" % rc]
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    return verify_result(result, ["answer", "comparison_matrix"])


def run_degradation_tests(tmp: Path) -> list:
    """空输入与坏 JSON 两种降级场景。"""
    problems = []
    # 场景 1：空输入目录。
    empty_in = tmp / "empty" / "input"
    empty_out = tmp / "empty" / "output"
    empty_work = tmp / "empty" / "work"
    empty_in.mkdir(parents=True)
    rc = bootstrap.main(["--input", str(empty_in), "--output", str(empty_out), "--work", str(empty_work)])
    if rc != 0:
        problems.append("empty-input bootstrap rc=%d" % rc)
    r = json.loads((empty_out / "result.json").read_text(encoding="utf-8"))
    if r.get("status") not in VALID_STATUS:
        problems.append("empty-input status invalid")
    # 场景 2：坏 JSON case.json（有文件但不可解析）。
    bad_in = tmp / "bad" / "input"
    bad_out = tmp / "bad" / "output"
    bad_work = tmp / "bad" / "work"
    bad_in.mkdir(parents=True)
    (bad_in / "case.json").write_text("{not valid json", encoding="utf-8")
    rc = bootstrap.main(["--input", str(bad_in), "--output", str(bad_out), "--work", str(bad_work)])
    if rc != 0:
        problems.append("bad-json bootstrap rc=%d" % rc)
    r = json.loads((bad_out / "result.json").read_text(encoding="utf-8"))
    if r.get("status") not in VALID_STATUS:
        problems.append("bad-json status invalid")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="selftest.py",
                                     description="交付前自检与 result.json 核验。")
    parser.add_argument("--selftest", action="store_true", help="在临时目录跑合成夹具自检")
    parser.add_argument("--input", default="/input/case.json", help="case.json 路径（核验模式）")
    parser.add_argument("--output", default="/app/output/result.json", help="result.json 路径（核验模式）")
    args = parser.parse_args(argv)

    if args.selftest:
        with tempfile.TemporaryDirectory(prefix="sci-mdoc-selftest-") as td:
            root = Path(td)
            problems = run_pipeline(root)
            problems += run_degradation_tests(root)
        if problems:
            print("selftest: FAIL")
            for p in problems:
                print("  - %s" % p)
            return 1
        print("selftest: OK (pipeline + empty-input + bad-json)")
        return 0

    # 核验模式。
    result_path = Path(args.output)
    case_path = Path(args.input)
    if not result_path.exists():
        print("selftest: result.json not found: %s" % result_path)
        return 1
    try:
        result = json.loads(result_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        print("selftest: result.json not valid JSON: %s" % exc)
        return 1
    contract_fields = ["answer"]
    if case_path.exists():
        case_data = bootstrap.load_json(case_path)
        if isinstance(case_data, dict):
            contract_fields = sorted(bootstrap.normalize_contract(case_data.get("output_contract")).keys())
    problems = verify_result(result, contract_fields)
    if problems:
        print("selftest: FAIL (%d problems)" % len(problems))
        for p in problems:
            print("  - %s" % p)
        return 1
    print("selftest: OK (status=%s, contract=%s)" % (result.get("status"), contract_fields))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print("selftest: unexpected error: %s" % exc, file=sys.stderr)
        sys.exit(2)
