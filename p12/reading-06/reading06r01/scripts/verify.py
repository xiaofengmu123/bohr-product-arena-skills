#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py —— 阶段 3 自检：校验 result.json 与题目契约、证据溯源、状态诚实性。

用法:
    python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json

校验项（任一失败 → 退出码非 0，需修复后重跑）:
    1. result.json 存在且为合法 JSON；
    2. case_id 为字符串且非空；status ∈ {ok, partial, insufficient_evidence, input_error}；
    3. output_contract 全部字段以原样键名出现在 result 顶层；
    4. sources 为数组且每项含非空 locator 与 quote；
    5. uncertainty 含 not_reported/conflicts/low_confidence 三个数组；
    6. evidence_map 每条证据溯源完整（reported/source_conflict 必须有 locator+quote）；
    7. change_log 非空且含 time/action；
    8. primary_artifacts 列出的文件在输出目录真实存在。

仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evidence as ev  # noqa: E402

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")


def validate(result, contract, output_dir):
    problems = []
    if not isinstance(result, dict):
        return ["result_not_object"]

    case_id = result.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        problems.append("case_id_missing_or_invalid")

    status = result.get("status")
    if status not in ALLOWED_STATUS:
        problems.append("invalid_status=%s" % status)

    for key in contract:
        if key not in result:
            problems.append("missing_contract_field=%s" % key)

    if not isinstance(result.get("sources"), list):
        problems.append("sources_not_list")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict):
                problems.append("sources[%d]_not_object" % i)
                continue
            if not str(s.get("locator") or "").strip():
                problems.append("sources[%d]_no_locator" % i)
            if not str(s.get("quote") or "").strip():
                problems.append("sources[%d]_no_quote" % i)

    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        problems.append("uncertainty_missing")
    else:
        for k in ("not_reported", "conflicts", "low_confidence"):
            if not isinstance(unc.get(k), list):
                problems.append("uncertainty.%s_not_list" % k)

    if not isinstance(result.get("pending_human"), list):
        problems.append("pending_human_not_list")

    log = result.get("change_log")
    if not isinstance(log, list) or not log:
        problems.append("change_log_missing_or_empty")
    else:
        for i, item in enumerate(log):
            if not isinstance(item, dict) or "time" not in item or "action" not in item:
                problems.append("change_log[%d]_invalid" % i)

    if not isinstance(result.get("evidence_map"), list):
        problems.append("evidence_map_not_list")

    arts = result.get("primary_artifacts", [])
    if not isinstance(arts, list):
        problems.append("primary_artifacts_not_list")
    else:
        for name in arts:
            if not isinstance(name, str):
                continue
            p = os.path.join(output_dir, name)
            if not os.path.isfile(p):
                problems.append("artifact_missing=%s" % name)

    # 证据溯源完整性：复用 evidence 模块
    _, uncovered, _states, ev_problems = ev.check_coverage(contract, result)
    problems.extend(["uncovered_field=%s" % f for f in uncovered])
    problems.extend(ev_problems)
    return problems


def run(argv):
    parser = argparse.ArgumentParser(
        prog="verify.py",
        description="校验 result.json 与题目契约及证据溯源。")
    parser.add_argument("--input", default="/input/case.json")
    parser.add_argument("--output", default="/app/output/result.json")
    args = parser.parse_args(argv)

    result = ev.load_json(args.output)
    if result is None:
        print(json.dumps({"ok": False, "problems": ["result_json_missing_or_invalid"]},
                         ensure_ascii=False, indent=2))
        return 2

    case = ev.load_json(args.input)
    contract = {"answer": None}
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        contract = case["output_contract"]

    problems = validate(result, contract, os.path.dirname(args.output) or ".")
    report = {
        "ok": len(problems) == 0,
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "contract_fields": list(contract.keys()),
        "problems": problems,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def main():
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
