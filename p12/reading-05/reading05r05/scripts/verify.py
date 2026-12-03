#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — result.json 契约校验（仅标准库）。

硬性校验：
  1. result.json 可读且为对象；
  2. case_id 非空字符串、status 取值合法；
  3. output_contract 的全部字段都出现在 result.json 顶层（逐字段对齐，不增删改名）；
  4. 必需元字段 sources / uncertainty / pending_human / change_log 存在且形状正确；
  5. sources 每项含 locator + quote；change_log 每项含 action。

软性提示（warning）：
  - 契约字段值为 null 但未列入 uncertainty.not_reported；
  - sources 为空但 status=ok。

退出码：0 表示通过；1 表示存在硬性错误（Agent 应修复后重跑）。
"""
import argparse
import json
import os
import sys

STATUSES = {"ok", "partial", "insufficient_evidence", "input_error"}
META_KEYS = ("sources", "uncertainty", "pending_human", "change_log")


def load_json(path):
    if not os.path.isfile(path):
        return None, "missing file %s" % path
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh), None
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        return None, "unreadable: %s" % exc


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验 result.json 与 output_contract 对齐")
    ap.add_argument("--input", default="/input", help="含 case.json 的输入目录")
    ap.add_argument("--output", default="/app/output", help="含 result.json 的输出目录")
    ap.add_argument("--work", default="/app/work", help="工作目录（占位）")
    args = ap.parse_args(argv)

    errors = []
    warnings = []

    case, case_err = load_json(os.path.join(args.input, "case.json"))
    contract = {"answer": None}
    if case_err is not None or not isinstance(case, dict):
        warnings.append("case.json 缺失/不可读；使用缺省契约 {'answer'}")
    else:
        c = case.get("output_contract")
        if isinstance(c, dict) and c:
            contract = c
        else:
            warnings.append("case.json 无 output_contract；使用缺省契约 {'answer'}")

    result, res_err = load_json(os.path.join(args.output, "result.json"))
    if res_err is not None or not isinstance(result, dict):
        print("FAIL: result.json 不可读或非对象: %s" % (res_err or "not object"))
        return 1

    # 1. case_id
    if not isinstance(result.get("case_id"), str) or not result["case_id"].strip():
        errors.append("case_id 缺失或为空字符串")

    # 2. status
    if result.get("status") not in STATUSES:
        errors.append("status 非法: %r（应为 %s 之一）"
                      % (result.get("status"), "/".join(sorted(STATUSES))))

    # 3. output_contract 逐字段对齐
    for key in contract:
        if key not in result:
            errors.append("output_contract 字段缺失: %r" % key)
    for key in result:
        if key not in contract and key not in META_KEYS and key not in (
                "case_id", "status", "errors", "degradations", "limitations",
                "runtime", "field_states"):
            warnings.append("result.json 含非契约附加键: %r（允许，但请确认）" % key)

    # 4. 必需元字段
    for key in META_KEYS:
        if key not in result:
            errors.append("元字段缺失: %r" % key)

    if not isinstance(result.get("sources"), list):
        errors.append("sources 应为数组")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
                errors.append("sources[%d] 缺少 locator/quote" % i)

    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        errors.append("uncertainty 应为对象")
    else:
        for key in ("not_reported", "conflicts", "low_confidence"):
            if key not in unc or not isinstance(unc[key], list):
                errors.append("uncertainty.%s 缺失或非数组" % key)

    if not isinstance(result.get("pending_human"), list):
        errors.append("pending_human 应为数组")

    log = result.get("change_log")
    if not isinstance(log, list) or not log:
        errors.append("change_log 为空或非数组")
    else:
        for i, entry in enumerate(log):
            if not isinstance(entry, dict) or "action" not in entry:
                errors.append("change_log[%d] 缺少 action" % i)

    # 5. 软性提示：null 字段是否已申报 not_reported
    not_reported = result.get("uncertainty", {}).get("not_reported", [])
    if isinstance(not_reported, list):
        for key in contract:
            if result.get(key) is None and key not in not_reported:
                warnings.append("契约字段 %r 为 null 但未列入 uncertainty.not_reported"
                                % key)
    if result.get("status") == "ok" and not result.get("sources"):
        warnings.append("status=ok 但 sources 为空（请确认结论均有证据）")

    print("verify: %d error(s), %d warning(s); contract fields=%d"
          % (len(errors), len(warnings), len(contract)))
    for e in errors:
        print("  [ERR] " + e)
    for w in warnings:
        print("  [WARN] " + w)
    # 逐字段状态摘要
    nr_list = not_reported if isinstance(not_reported, list) else []
    for key in contract:
        val = result.get(key)
        if key in nr_list:
            state = "not_reported"
        elif val is not None:
            state = "reported"
        else:
            state = "null"
        print("  field %-20s -> %s" % (repr(key), state))

    if errors:
        print("VERIFY FAILED")
        return 1
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
