#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 校验 result.json 是否符合输出契约与可核验性要求。

检查项：
  - result.json 存在且为合法 JSON；
  - case_id 存在且为字符串；
  - status 属于 ok|partial|insufficient_evidence|input_error；
  - case.json output_contract 的全部字段都在 result.json 顶层出现；
  - 每个 sources 项都有 locator 与逐字 quote；
  - uncertainty 含 not_reported/conflicts/low_confidence 三个数组；
  - change_log 为列表。

退出码：0 表示通过；1 表示失败并把问题写到 stderr。
仅依赖 Python 标准库。
"""

import argparse
import json
import os
import sys

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")


def _read_json(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        return json.load(fh)


def _fields_from_case(case):
    if isinstance(case, dict):
        oc = case.get("output_contract")
        if isinstance(oc, dict):
            return list(oc.keys())
        if isinstance(oc, list):
            return [str(x) for x in oc]
    return ["answer"]


def check(result_path, case_path=None):
    problems = []

    if not os.path.isfile(result_path):
        problems.append("missing:result.json")
        return problems

    try:
        result = _read_json(result_path)
    except (OSError, ValueError) as exc:
        problems.append("bad_json:%s" % exc)
        return problems

    if not isinstance(result, dict):
        problems.append("result_not_object")
        return problems

    # case_id
    if not isinstance(result.get("case_id"), str) or not result["case_id"]:
        problems.append("case_id_missing_or_not_string")

    # status
    if result.get("status") not in ALLOWED_STATUS:
        problems.append("invalid_status:%r" % result.get("status"))

    # output_contract 全部字段
    if case_path and os.path.isfile(case_path):
        try:
            case = _read_json(case_path)
        except (OSError, ValueError):
            case = None
        for field in _fields_from_case(case):
            if field not in result:
                problems.append("missing_contract_field:%s" % field)

    # sources 证据
    sources = result.get("sources")
    if not isinstance(sources, list):
        problems.append("sources_not_list")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
                problems.append("source_%d_missing_locator_or_quote" % i)

    # uncertainty
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        problems.append("uncertainty_not_object")
    else:
        for key in ("not_reported", "conflicts", "low_confidence"):
            if not isinstance(unc.get(key), list):
                problems.append("uncertainty_%s_not_list" % key)

    # change_log
    if not isinstance(result.get("change_log"), list):
        problems.append("change_log_not_list")

    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description="校验 result.json 契约与可核验性")
    parser.add_argument("--output", default="/app/output/result.json", help="result.json 路径")
    parser.add_argument("--input", default="/input/case.json", help="case.json 路径（可选）")
    args = parser.parse_args(argv)

    problems = check(args.output, args.input)
    if problems:
        for p in problems:
            print("FAIL: %s" % p, file=sys.stderr)
        print("verify: %d problem(s)" % len(problems), file=sys.stderr)
        return 1
    print("verify: ok", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
