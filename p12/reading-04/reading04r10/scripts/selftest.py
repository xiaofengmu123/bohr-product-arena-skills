# -*- coding: utf-8 -*-
"""selftest.py：用合成样例验证引擎与入口的确定性、可比性、冲突与降级。

不依赖任何正式测试案例，不含预写答案；全部为合成 fixture，输出标为示例。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as core
import main


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        if isinstance(obj, str):
            handle.write(obj)
        else:
            json.dump(obj, handle, ensure_ascii=False, indent=2)


def make_records():
    """两篇论文：material 不同、metric 一致 → 应触发 noncomparable + 禁止定量合成。"""
    return {
        "doc-a": {
            "source_document_id": "doc-a",
            "document_file": "a.txt",
            "extraction": {
                "paper_title": {"value": "Paper A", "status": "reported", "quote": "Paper A", "locator": "doc-a:p1"},
                "research_object": {"value": "光催化降解", "status": "reported", "quote": "photocatalytic degradation", "locator": "doc-a:p1"},
                "research_task": {"value": "降解亚甲基蓝", "status": "reported", "quote": "degrade methylene blue", "locator": "doc-a:p1"},
                "method": {"value": "光催化", "status": "reported", "quote": "photocatalysis", "locator": "doc-a:p2"},
                "material": {"value": "TiO2", "status": "reported", "quote": "TiO2", "locator": "doc-a:p2"},
                "pollutant": {"value": "亚甲基蓝", "status": "reported", "quote": "methylene blue", "locator": "doc-a:p1"},
                "metric": {"value": "去除率", "status": "reported", "quote": "removal efficiency", "locator": "doc-a:p3"},
                "metric_value": {"value": "98%", "status": "reported", "quote": "98%", "locator": "doc-a:p3", "unit": "%"},
                "unit": {"value": "%", "status": "reported", "quote": "98%", "locator": "doc-a:p3"},
                "main_conclusion": {"value": "TiO2 有效", "status": "reported", "quote": "TiO2 is effective", "locator": "doc-a:p5"},
            },
        },
        "doc-b": {
            "source_document_id": "doc-b",
            "document_file": "b.txt",
            "extraction": {
                "paper_title": {"value": "Paper B", "status": "reported", "quote": "Paper B", "locator": "doc-b:p1"},
                "research_object": {"value": "光催化降解", "status": "reported", "quote": "photocatalytic degradation", "locator": "doc-b:p1"},
                "research_task": {"value": "降解亚甲基蓝", "status": "reported", "quote": "degrade methylene blue", "locator": "doc-b:p1"},
                "method": {"value": "光催化", "status": "reported", "quote": "photocatalysis", "locator": "doc-b:p2"},
                "material": {"value": "ZnO", "status": "reported", "quote": "ZnO", "locator": "doc-b:p2"},
                "pollutant": {"value": "亚甲基蓝", "status": "reported", "quote": "methylene blue", "locator": "doc-b:p1"},
                "metric": {"value": "去除率", "status": "reported", "quote": "removal efficiency", "locator": "doc-b:p3"},
                "metric_value": {"value": "91%", "status": "reported", "quote": "91%", "locator": "doc-b:p3", "unit": "%"},
                "unit": {"value": "%", "status": "reported", "quote": "91%", "locator": "doc-b:p3"},
                "main_conclusion": {"value": "ZnO 有效", "status": "reported", "quote": "ZnO is effective", "locator": "doc-b:p5"},
            },
        },
    }


def test_engine():
    records = make_records()
    doc_ids = ["doc-a", "doc-b"]
    matrix = core.align_records(records, doc_ids)
    assert len(matrix["rows"]) == len(core.FIELD_DEFS), "矩阵行数应等于字段字典大小"
    comparability = core.test_comparability(matrix)
    assert comparability["dimensions"]["material"]["verdict"] == "noncomparable"
    assert comparability["dimensions"]["metric"]["verdict"] == "comparable"
    assert comparability["synthesis_gate"]["quantitative_pooling"] == "not_allowed"
    conflicts = core.detect_conflicts(matrix)
    assert any(c["field_id"] == "material" for c in conflicts), "material 取值不同应产生冲突"
    assert not any(c["field_id"] == "metric" for c in conflicts), "metric 取值一致不应产生冲突"
    # 结构校验：完整 result 应无 errors
    result = core.make_skeleton("t1", ["answer"], doc_ids=doc_ids)
    result["comparison_matrix"] = matrix
    result["comparability"] = comparability
    result["conflicts"] = conflicts
    errors, warnings = core.validate_result(result, ["answer"])
    assert not errors, "完整 result 不应有结构错误: %s" % errors
    return "test_engine ok"


def test_pipeline():
    with tempfile.TemporaryDirectory() as tmp:
        input_dir = os.path.join(tmp, "input")
        output_dir = os.path.join(tmp, "output")
        work_dir = os.path.join(tmp, "work")
        _write(os.path.join(input_dir, "case.json"), {"case_id": "t1", "output_contract": {"answer": "比较矩阵"}})
        _write(os.path.join(input_dir, "task.md"), "# 示例任务\n")
        _write(os.path.join(input_dir, "comparison-workorder.json"), {
            "documents": [
                {"source_document_id": "doc-a", "file": "a.txt"},
                {"source_document_id": "doc-b", "file": "b.txt"},
            ],
            "note": "synthetic fixture",
        })
        _write(os.path.join(input_dir, "a.txt"), "Paper A synthetic text.\n")
        _write(os.path.join(input_dir, "b.txt"), "Paper B synthetic text.\n")
        rc = main.main(["--input", input_dir, "--output", output_dir, "--work", work_dir, "scaffold"])
        assert rc == 0, "scaffold 应返回 0"
        # 模拟 Agent 填写 document_record
        records = make_records()
        for doc_id, record in records.items():
            _write(os.path.join(work_dir, "document_record_%s.json" % doc_id), record)
        rc = main.main(["--input", input_dir, "--output", output_dir, "--work", work_dir, "finalize"])
        assert rc == 0, "finalize 应返回 0"
        rc = main.main(["--input", input_dir, "--output", output_dir, "--work", work_dir, "verify"])
        assert rc == 0, "verify 应返回 0"
        result, err = main.read_json(os.path.join(output_dir, "result.json"))
        assert err is None, "result.json 应可读: %s" % err
        assert result["case_id"] == "t1"
        assert result["status"] in core.ALLOWED_STATUS
        assert "answer" in result
        assert isinstance(result["comparison_matrix"], dict)
        assert result["comparability"]["synthesis_gate"]["quantitative_pooling"] == "not_allowed"
        assert os.path.isfile(os.path.join(output_dir, "report.md"))
    return "test_pipeline ok"


def test_degradations():
    with tempfile.TemporaryDirectory() as tmp:
        # 空输入目录 → insufficient_evidence
        input_dir = os.path.join(tmp, "empty")
        output_dir = os.path.join(tmp, "out1")
        work_dir = os.path.join(tmp, "work1")
        os.makedirs(input_dir)
        rc = main.main(["--input", input_dir, "--output", output_dir, "--work", work_dir, "scaffold"])
        assert rc == 0
        result, _ = main.read_json(os.path.join(output_dir, "result.json"))
        assert result["status"] == core.INSUFFICIENT
        # 坏 JSON → 捕获降级，仍写合法骨架
        input_dir = os.path.join(tmp, "bad")
        output_dir = os.path.join(tmp, "out2")
        work_dir = os.path.join(tmp, "work2")
        _write(os.path.join(input_dir, "case.json"), "{not valid json")
        rc = main.main(["--input", input_dir, "--output", output_dir, "--work", work_dir, "scaffold"])
        assert rc == 0
        result, _ = main.read_json(os.path.join(output_dir, "result.json"))
        assert result["status"] in core.ALLOWED_STATUS
        assert any("bad_json" in e for e in result.get("errors", []))
    return "test_degradations ok"


def main_selftest():
    checks = [test_engine, test_pipeline, test_degradations]
    for check in checks:
        message = check()
        print(message)
    print("selftest ok: %d checks passed" % len(checks))
    return 0


if __name__ == "__main__":
    sys.exit(main_selftest())
