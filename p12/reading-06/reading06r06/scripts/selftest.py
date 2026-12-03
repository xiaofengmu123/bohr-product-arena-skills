# -*- coding: utf-8 -*-
"""selftest.py - 自检与确定性验证（不访问网络、不依赖正式案例）。

验证内容（对应 SKILL.md 自检清单的可执行部分）：
  1) 空输入目录 → 退出码 0，写合法 insufficient_evidence 结果；
  2) 坏 JSON / 坏编码 → 记录 errors/degradations，不崩溃；
  3) 骨架 schema：case_id / status / reproduction / artifacts / sources /
     uncertainty / change_log 齐备；
  4) output_contract 字段原样回填、缺值填 null/[]；
  5) 同一输入两次运行：确定性子集哈希一致 + report/CSV 逐字节一致；
  6) 容差比较：绝对/相对容差与 within_tolerance 判定正确；
  7) 参数来源分类：paper_explicit / code_inferred / not_reported 与冲突标记正确；
  8) 证据校验：缺 quote / 重复 id 被识别；
  9) verify 子命令对合法/非法结果退出码分别为 0/1。
全部使用合成/示例数据，绝不涉及正式案例结果。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _tmp_dir():
    return tempfile.mkdtemp(prefix="repro_selftest_")


def _write(path, text, binary=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if binary else "w"
    if binary:
        data = text if isinstance(text, bytes) else text.encode("utf-8")
        with open(path, mode) as fh:
            fh.write(data)
    else:
        with open(path, mode, encoding="utf-8") as fh:
            fh.write(text)


def _synthetic_input(root, case_override=None, bad_case=False):
    inp = os.path.join(root, "input")
    os.makedirs(inp, exist_ok=True)
    case = {
        "case_id": "selftest-repro-001",
        "output_contract": {
            "answer": "str",
            "evidence_records": "list",
            "unreported": "list",
        },
        "scope": "参数/代码/指标验算与差异归因",
        "research_question": "合成问题：对齐超参与指标并归因差异",
    }
    if case_override:
        case.update(case_override)
    if bad_case:
        _write(os.path.join(inp, "case.json"), '{"case_id": "broken", ',
               binary=True)
    else:
        _write(os.path.join(inp, "case.json"), json.dumps(case, ensure_ascii=False))
    _write(os.path.join(inp, "task.md"),
           "# 合成任务\n复现论文并核对指标。\n")
    _write(os.path.join(inp, "materials", "paper_notes.md"),
           "# 合成材料\n学习率 lr=1e-3；测试准确率 85.0%。\n")
    # 坏编码文件（GBK 字节，按 utf-8 会失败，触发编码回退）
    _write(os.path.join(inp, "materials", "legacy.txt"),
           "这是一段 GBK 编码的中文注释。".encode("gb18030"), binary=True)
    return inp


def _run_pipeline(inp):
    out = os.path.join(os.path.dirname(inp), "output")
    work = os.path.join(os.path.dirname(inp), "work")
    rc1 = core_impl.bootstrap(inp, out, work)
    result, problems = core_impl.load_result(out)
    # 模拟 Agent 填写一个指标比较结果后 finalize
    if result is not None:
        result["artifacts"]["comparison_table"] = [{
            "metric": "test_acc", "paper_value": 0.85, "reproduced_value": 0.847,
            "abs_tol": None, "rel_tol": 0.01, "deviation_abs": -0.003,
            "deviation_rel": -0.003529411765, "within_tolerance": True,
            "comparison_basis": "same_data_same_eval",
            "difference_kind": "numeric_fluctuation",
        }]
        result["artifacts"]["parameter_table"] = [{
            "name": "lr", "paper_value": "1e-3", "code_default": "1e-4",
            "chosen_value": "1e-3", "basis": "paper_explicit",
            "conflict": {"kind": "paper_vs_code", "paper": "1e-3", "code": "1e-4"},
            "paper_locator": "materials/paper_notes.md#L2",
            "paper_quote": "学习率 lr=1e-3",
        }]
        result["artifacts"]["evidence_map"] = [{
            "id": "ev-001", "locator": "materials/paper_notes.md#L2",
            "quote": "学习率 lr=1e-3", "kind": "text", "used_by": ["param:lr"],
        }]
        result["sources"] = [{
            "locator": "materials/paper_notes.md#L2", "quote": "学习率 lr=1e-3",
        }]
        core_impl.write_json(os.path.join(out, "result.json"), result)
    rc2 = core_impl.finalize(out, work)
    return out, work, rc1, rc2, result, problems


def _read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def _test_empty_input():
    root = _tmp_dir()
    inp = os.path.join(root, "empty_input")
    os.makedirs(inp, exist_ok=True)
    out = os.path.join(root, "out")
    work = os.path.join(root, "work")
    rc = core_impl.bootstrap(inp, out, work)
    result = json.loads(core_impl.read_text_tolerant(
        os.path.join(out, "result.json"))["text"])
    assert rc == 0, "空输入应退出码 0"
    assert result.get("status") == "insufficient_evidence", result.get("status")
    assert result.get("case_id"), "应含 case_id"
    assert isinstance(result.get("change_log"), list) and result["change_log"]
    assert os.path.isfile(os.path.join(work, "plan.json"))
    return "空输入 → insufficient_evidence 且退出码 0"


def _test_bad_json():
    root = _tmp_dir()
    inp = _synthetic_input(root, bad_case=True)
    out = os.path.join(root, "out")
    work = os.path.join(root, "work")
    rc = core_impl.bootstrap(inp, out, work)
    result = json.loads(core_impl.read_text_tolerant(
        os.path.join(out, "result.json"))["text"])
    assert rc == 0, "坏 JSON 应退出码 0"
    assert result.get("status") == "input_error", result.get("status")
    assert any("JSON" in e for e in result.get("errors", [])), result.get("errors")
    return "坏 JSON → input_error 且 errors 已记录"


def _test_schema_and_contract():
    root = _tmp_dir()
    inp = _synthetic_input(root)
    out, work, rc1, rc2, result, problems = _run_pipeline(inp)
    assert rc1 == 0 and rc2 == 0
    for key in ("case_id", "status", "reproduction", "artifacts", "sources",
                "uncertainty", "pending_human", "limitations", "errors",
                "degradations", "change_log", "runtime"):
        assert key in result, "缺少字段 %s" % key
    assert result.get("answer") is None
    assert result.get("evidence_records") == []
    assert result.get("unreported") == []
    assert result.get("case_id") == "selftest-repro-001"
    assert result.get("reproduction", {}).get("scope")
    for s in core_impl.SEVEN_STAGES:
        assert s in result["reproduction"]["seven_stage"], s
    return "schema 与 output_contract 回填正确"


def _test_determinism():
    root = _tmp_dir()
    out1, work1, _, _, r1, _ = _run_pipeline(_synthetic_input(os.path.join(root, "run1")))
    out2, work2, _, _, r2, _ = _run_pipeline(_synthetic_input(os.path.join(root, "run2")))
    assert core_impl.content_hash(r1) == core_impl.content_hash(r2), \
        "两次运行确定性子集哈希不一致"
    for fname in ("report.md", "comparison_table.csv", "parameter_table.csv"):
        b1 = _read_bytes(os.path.join(out1, fname))
        b2 = _read_bytes(os.path.join(out2, fname))
        assert b1 == b2, "产物 %s 两次运行不一致" % fname
    return "两次运行 content_hash 与产物逐字节一致"


def _test_compare():
    c1 = core_impl.compare_metric(0.85, 0.847, abs_tol=0.01)
    assert c1["within_tolerance"] is True, c1
    c2 = core_impl.compare_metric(0.85, 0.847, abs_tol=0.001)
    assert c2["within_tolerance"] is False, c2
    c3 = core_impl.compare_metric(0.85, 0.847, rel_tol=0.01)
    assert c3["within_tolerance"] is True, c3
    c4 = core_impl.compare_metric(0.85, 0.80, rel_tol=0.01)
    assert c4["within_tolerance"] is False, c4
    c5 = core_impl.compare_metric("N/A", 0.8, abs_tol=0.01)
    assert c5["within_tolerance"] is None and c5["note"] == "value_missing_or_non_numeric"
    return "容差比较（绝对/相对/缺失值）判定正确"


def _test_param_basis():
    r1 = core_impl.classify_param_basis("1e-3", "1e-3")
    assert r1["basis"] == "paper_explicit" and r1["conflict"] is None, r1
    r2 = core_impl.classify_param_basis("1e-3", "1e-4")
    assert r2["basis"] == "paper_explicit" and r2["conflict"], r2
    r3 = core_impl.classify_param_basis(None, "1e-4")
    assert r3["basis"] == "code_inferred", r3
    r4 = core_impl.classify_param_basis(None, None)
    assert r4["basis"] == "not_reported", r4
    return "参数来源分类与冲突标记正确"


def _test_evidence_validation():
    problems = core_impl.validate_evidence_records([
        {"id": "ev-001", "locator": "p1", "quote": "x"},
        {"id": "ev-001", "locator": "p2", "quote": ""},
    ])
    assert any("重复" in p for p in problems), problems
    assert any("quote" in p for p in problems), problems
    return "证据校验：缺 quote / 重复 id 被识别"


def _test_verify_command():
    root = _tmp_dir()
    out, work, _, _, result, _ = _run_pipeline(_synthetic_input(root))
    # 合法结果 verify 通过（直接调用 core_impl 的校验函数等价退出码 0）
    problems = core_impl.validate_result(result)
    assert problems == [], problems
    # 破坏一个字段 → 校验失败
    broken = json.loads(json.dumps(result))
    broken["sources"] = [{"locator": "p1"}]  # 缺 quote
    problems2 = core_impl.validate_result(broken)
    assert any("quote" in p for p in problems2), problems2
    return "verify：合法结果通过、非法结果被识别"


def run(quiet=False):
    tests = [
        ("空输入", _test_empty_input),
        ("坏 JSON", _test_bad_json),
        ("schema/契约", _test_schema_and_contract),
        ("确定性", _test_determinism),
        ("容差比较", _test_compare),
        ("参数分类", _test_param_basis),
        ("证据校验", _test_evidence_validation),
        ("verify 校验", _test_verify_command),
    ]
    passed, failed = 0, 0
    lines = []
    for name, fn in tests:
        try:
            detail = fn()
            lines.append("[PASS] %s — %s" % (name, detail))
            passed += 1
        except Exception as exc:  # noqa: BLE001
            lines.append("[FAIL] %s — %s: %s" % (name, type(exc).__name__, exc))
            failed += 1
    summary = "selftest: %d passed, %d failed" % (passed, failed)
    lines.append(summary)
    if not quiet:
        print("\n".join(lines))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(run())
