#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 结果自检与确定性自测（仅标准库）。

两种模式：
  1) 校验模式：对照 /input/case.json 校验 /app/output/result.json 的契约完整性。
     python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
  2) 自测模式：合成夹具跑 空输入 / 坏 JSON / 缺输入 三类降级，并对同一输入
     连续两次运行断言 result.json 字节一致（确定性）。自测不写正式产物。
     python3 -B scripts/verify.py --selftest --work /tmp/selftest

退出码：0 全部通过；1 校验发现不满足项或自测失败。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap  # noqa: E402  （同目录模块，标准库 + 本项目脚本）
import layout    # noqa: E402

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


# --------------------------------------------------------------------------
# 校验模式
# --------------------------------------------------------------------------
def check_result(case_path, result_path):
    """校验 result.json；返回 (ok, issues)。issues 为空即通过。"""
    issues = []
    if not os.path.isfile(result_path):
        return False, ["missing_result_json:%s" % result_path]
    try:
        with open(result_path, "r", encoding="utf-8-sig") as fh:
            result = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        return False, ["bad_result_json:%s" % exc]

    if not isinstance(result, dict):
        return False, ["result_not_object"]

    # case_id
    cid = result.get("case_id")
    if cid is None or not isinstance(cid, str) or not cid:
        issues.append("missing_or_empty_case_id")
    elif os.path.isfile(case_path):
        try:
            with open(case_path, "r", encoding="utf-8-sig") as fh:
                case = json.load(fh)
            expect = bootstrap.case_id_of(case)
            if isinstance(case, dict) and expect != "unknown" and cid != expect:
                issues.append("case_id_mismatch:result=%s:input=%s" % (cid, expect))
        except (json.JSONDecodeError, OSError):
            issues.append("case_json_unreadable")

    # status
    status = result.get("status")
    if status not in ALLOWED_STATUS:
        issues.append("bad_status:%s" % status)

    # 契约字段完整性
    contract = {"answer": None}
    if os.path.isfile(case_path):
        try:
            with open(case_path, "r", encoding="utf-8-sig") as fh:
                case = json.load(fh)
            if isinstance(case, dict):
                contract = bootstrap.normalize_contract(case.get("output_contract"))
        except (json.JSONDecodeError, OSError):
            pass
    for key in contract:
        if key not in result:
            issues.append("missing_contract_field:%s" % key)

    # sources 证据溯源
    sources = result.get("sources")
    if not isinstance(sources, list):
        issues.append("sources_not_list")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                issues.append("source_%d_not_object" % i)
                continue
            if not (s.get("locator") and isinstance(s.get("locator"), str)):
                issues.append("source_%d_missing_locator" % i)
            if not (s.get("quote") and isinstance(s.get("quote"), str)):
                issues.append("source_%d_missing_quote" % i)

    # uncertainty 三数组
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        issues.append("uncertainty_not_object")
    else:
        for k in UNCERTAINTY_KEYS:
            if not isinstance(unc.get(k), list):
                issues.append("uncertainty_%s_not_list" % k)

    # change_log / pending_human
    if not isinstance(result.get("change_log"), list) or not result.get("change_log"):
        issues.append("change_log_missing_or_empty")
    if not isinstance(result.get("pending_human"), list):
        issues.append("pending_human_not_list")

    # 一致性软警告：status=ok 但契约字段全为 null → 疑似未填
    if status == "ok" and contract:
        filled = [k for k in contract if result.get(k) not in (None, [], {})]
        if not filled:
            issues.append("soft_warning:status_ok_but_all_contract_fields_null")

    return (len(issues) == 0), issues


def verify_mode(args) -> int:
    ok, issues = check_result(args.input, args.output)
    if ok:
        print("verify ok: %s" % args.output)
        return 0
    print("verify failed (%d issues):" % len(issues))
    for i in issues:
        print("  - %s" % i)
    return 1


# --------------------------------------------------------------------------
# 自测模式（合成夹具，运行时生成，非正式案例答案）
# --------------------------------------------------------------------------
SYNTHETIC_BLOCKS = [
    {"page": 1, "x0": 90, "top": 60, "x1": 520, "bottom": 78, "text": "Journal of Synthetic Research, Vol. 1"},
    {"page": 1, "x0": 90, "top": 100, "x1": 520, "bottom": 130, "text": "A Deterministic Method for Two-Column PDF Reading Order"},
    {"page": 1, "x0": 90, "top": 145, "x1": 520, "bottom": 200, "text": "Abstract: We describe a layout parser with no random components. Every output is byte-reproducible."},
    {"page": 1, "x0": 90, "top": 220, "x1": 300, "bottom": 240, "text": "1 Introduction"},
    {"page": 1, "x0": 90, "top": 250, "x1": 300, "bottom": 320, "text": "Multi-column documents are common in scientific publishing. Reading order must preserve column flow."},
    {"page": 1, "x0": 90, "top": 340, "x1": 300, "bottom": 360, "text": "Table 1. Synthetic metrics."},
    {"page": 1, "x0": 90, "top": 365, "x1": 300, "bottom": 385, "text": "Metric  Value   Unit"},
    {"page": 1, "x0": 90, "top": 388, "x1": 300, "bottom": 408, "text": "accuracy  0.98   ratio"},
    {"page": 1, "x0": 330, "top": 250, "x1": 520, "bottom": 320, "text": "We fix the column order left-to-right and top-to-bottom within each column."},
    {"page": 1, "x0": 330, "top": 340, "x1": 520, "bottom": 400, "text": "E = m c\u00b2  where \u03b3 = 1/\u221a(1-\u03b2\u00b2)"},
    {"page": 1, "x0": 330, "top": 405, "x1": 520, "bottom": 420, "text": "(1)"},
    {"page": 1, "x0": 330, "top": 430, "x1": 520, "bottom": 470, "text": "Fig. 1  Two-column layout with a spanner abstract at top."},
    {"page": 1, "x0": 90, "top": 780, "x1": 520, "bottom": 795, "text": "Page 1 of 2"},
    {"page": 2, "x0": 90, "top": 60, "x1": 520, "bottom": 78, "text": "Journal of Synthetic Research, Vol. 1"},
    {"page": 2, "x0": 90, "top": 100, "x1": 300, "bottom": 130, "text": "2 Methods"},
    {"page": 2, "x0": 90, "top": 140, "x1": 300, "bottom": 260, "text": "All algorithms use sorted keys and deterministic clustering. No random seed is consumed."},
    {"page": 2, "x0": 330, "top": 100, "x1": 520, "bottom": 130, "text": "3 Results"},
    {"page": 2, "x0": 330, "top": 140, "x1": 520, "bottom": 260, "text": "The two runs produce identical bytes for the same input, as verified by self-test."},
    {"page": 2, "x0": 90, "top": 780, "x1": 520, "bottom": 795, "text": "Page 2 of 2"},
]


def _write_synth_case(case_dir, case_obj):
    with open(os.path.join(case_dir, "case.json"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(case_obj, ensure_ascii=False, sort_keys=True))


def _write_synth_blocks(work_dir):
    with open(os.path.join(work_dir, "blocks.jsonl"), "w", encoding="utf-8") as fh:
        for b in SYNTHETIC_BLOCKS:
            fh.write(json.dumps(b, ensure_ascii=False) + "\n")


def _run_bootstrap(input_dir, output_dir, work_dir):
    return bootstrap.run(argparse.Namespace(input=input_dir, output=output_dir, work=work_dir))


def _run_layout(blocks_path, work_dir):
    return layout.run(argparse.Namespace(blocks=blocks_path, work=work_dir))


def _deterministic_fill(result, struct):
    """用合成结构确定性回填契约字段（仅自测；不读取任何真实案例）。"""
    result["answer"] = (struct["sections"][0]["title"]
                        if struct["sections"] else "no_section")
    result["key_points"] = [s["title"] for s in struct["sections"]]
    result["confidence"] = 1.0
    result["sources"] = [{
        "locator": (struct["sections"][0]["locator"]
                    if struct["sections"] else "p1.col1.b1"),
        "quote": (struct["sections"][0]["title"]
                  if struct["sections"] else "no_section"),
        "page": 1,
        "type": "heading",
    }]
    result["change_log"].append({
        "step": 2,
        "action": "deterministic_fill_selftest",
        "detail": "合成夹具回填，用于确定性断言",
        "sha256": "",
    })
    result["runtime"]["steps"] = 2
    return result


def _pipeline_once(root, case_obj):
    """同一合成输入执行一次完整 pipeline，返回 result.json 字节。"""
    input_dir = os.path.join(root, "input")
    output_dir = os.path.join(root, "output")
    work_dir = os.path.join(root, "work")
    os.makedirs(input_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    _write_synth_case(input_dir, case_obj)
    _write_synth_blocks(work_dir)
    _run_bootstrap(input_dir, output_dir, work_dir)
    _run_layout(os.path.join(work_dir, "blocks.jsonl"), work_dir)
    with open(os.path.join(work_dir, "structure.json"), "r", encoding="utf-8") as fh:
        struct = json.load(fh)
    with open(os.path.join(output_dir, "result.json"), "r", encoding="utf-8") as fh:
        result = json.load(fh)
    result = _deterministic_fill(result, struct)
    with open(os.path.join(output_dir, "result.json"), "w", encoding="utf-8") as fh:
        fh.write(bootstrap.canonical_dumps(result))
    with open(os.path.join(output_dir, "result.json"), "rb") as fh:
        return fh.read()


def selftest_mode(args) -> int:
    failures = []
    root = tempfile.mkdtemp(prefix="selftest_", dir=args.work or None)

    # 1) 空输入目录
    d = os.path.join(root, "empty"); os.makedirs(os.path.join(d, "input"))
    _run_bootstrap(os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work"))
    with open(os.path.join(d, "output", "result.json"), "r", encoding="utf-8") as fh:
        r = json.load(fh)
    if r.get("status") not in ("insufficient_evidence", "input_error"):
        failures.append("empty_input_status:%s" % r.get("status"))

    # 2) 坏 JSON
    d = os.path.join(root, "badjson"); os.makedirs(os.path.join(d, "input"))
    with open(os.path.join(d, "input", "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ not valid json ")
    _run_bootstrap(os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work"))
    with open(os.path.join(d, "output", "result.json"), "r", encoding="utf-8") as fh:
        r = json.load(fh)
    if r.get("status") != "input_error":
        failures.append("bad_json_status:%s" % r.get("status"))

    # 3) 缺输入 case.json（目录存在但无 case.json）
    d = os.path.join(root, "nocase"); os.makedirs(os.path.join(d, "input"))
    _run_bootstrap(os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work"))
    with open(os.path.join(d, "output", "result.json"), "r", encoding="utf-8") as fh:
        r = json.load(fh)
    if r.get("status") != "input_error":
        failures.append("missing_case_status:%s" % r.get("status"))

    # 4) 确定性：同一合成输入跑两次，result.json 字节一致
    case_obj = {
        "case_id": "synthetic-self-test-000",
        "output_contract": {"answer": "str", "key_points": "list", "confidence": "number"},
    }
    b1 = _pipeline_once(os.path.join(root, "det1"), case_obj)
    b2 = _pipeline_once(os.path.join(root, "det2"), case_obj)
    if b1 != b2:
        failures.append("determinism_mismatch:len1=%d:len2=%d" % (len(b1), len(b2)))

    # 5) 合成结果通过 verify 校验
    case_file = os.path.join(root, "det1", "input", "case.json")
    result_file = os.path.join(root, "det1", "output", "result.json")
    ok, issues = check_result(case_file, result_file)
    if not ok:
        failures.append("selftest_verify_failed:%s" % ",".join(issues))

    if args.keep:
        print("selftest root kept at: %s" % root)
    else:
        shutil.rmtree(root, ignore_errors=True)

    if failures:
        print("selftest FAILED (%d):" % len(failures))
        for f in failures:
            print("  - %s" % f)
        return 1
    print("selftest ok: empty/bad-json/missing-case/determinism/verify all passed")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="verify.py",
        description="结果自检（校验模式）与确定性自测（--selftest）。")
    p.add_argument("--input", default="/input/case.json", help="case.json 路径（校验模式）")
    p.add_argument("--output", default="/app/output/result.json", help="result.json 路径（校验模式）")
    p.add_argument("--selftest", action="store_true", help="运行合成夹具自测")
    p.add_argument("--work", default=None, help="自测临时目录（默认系统 temp）")
    p.add_argument("--keep", action="store_true", help="保留自测临时目录")
    return p


if __name__ == "__main__":
    a = build_parser().parse_args()
    if a.selftest:
        sys.exit(selftest_mode(a))
    sys.exit(verify_mode(a))
