#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 校验 result.json 是否满足输出契约（自检，退出码 0/1）。

用法：
    python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json
    python3 -B scripts/selftest.py --help
退出码 0 = 通过；1 = 未通过（逐条打印违规项）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evidence as ev  # noqa: E402

VALID_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
REQUIRED_KEYS = ("case_id", "status", "sources", "uncertainty", "change_log")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="selftest：校验 result.json")
    ap.add_argument("--input", default="/input/case.json")
    ap.add_argument("--output", default="/app/output/result.json")
    return ap.parse_args(argv)


def contract_fields(input_path):
    obj, _err = ev.safe_json_load(input_path)
    if isinstance(obj, dict) and isinstance(obj.get("output_contract"), dict):
        oc = obj["output_contract"]
        if oc:
            return list(oc.keys())
    return ["answer"]


def check(result_path, input_path):
    violations, warnings = [], []

    if not os.path.isfile(result_path):
        return ["result.json:missing"], []
    obj, err = ev.safe_json_load(result_path)
    if err:
        return ["result.json:%s" % err], []
    if not isinstance(obj, dict):
        return ["result.json:not_object"], []

    for key in REQUIRED_KEYS:
        if key not in obj:
            violations.append("missing_top_key:%s" % key)
    if not isinstance(obj.get("case_id"), str) or not obj.get("case_id"):
        violations.append("case_id:empty")
    if obj.get("status") not in VALID_STATUS:
        violations.append("status:invalid:%s" % obj.get("status"))

    for key in contract_fields(input_path):
        if key not in obj:
            violations.append("missing_contract_field:%s" % key)
        elif obj[key] is None and obj.get("status") == "ok":
            violations.append("contract_field_null_but_ok:%s" % key)

    src = obj.get("sources", [])
    if not isinstance(src, list):
        violations.append("sources:not_list")
    else:
        for i, s in enumerate(src):
            if not isinstance(s, dict):
                violations.append("sources[%d]:not_object" % i)
                continue
            if not s.get("locator"):
                violations.append("sources[%d]:missing_locator" % i)
            if not isinstance(s.get("quote"), str):
                violations.append("sources[%d]:missing_quote" % i)

    unc = obj.get("uncertainty", {})
    if not isinstance(unc, dict):
        violations.append("uncertainty:not_object")
    else:
        for sub in ("not_reported", "conflicts", "low_confidence"):
            if not isinstance(unc.get(sub), list):
                violations.append("uncertainty.%s:not_list" % sub)

    if not isinstance(obj.get("change_log"), list):
        violations.append("change_log:not_list")

    if obj.get("status") in ("insufficient_evidence", "input_error"):
        hints = (obj.get("limitations"), obj.get("pending_human"),
                 obj.get("uncertainty", {}).get("not_reported"),
                 obj.get("errors"))
        if not any(hints):
            warnings.append("non-ok status without explanation hint")

    # 证据逐字可复核：quote 为空但非占位说明时告警
    empty_quotes = sum(1 for s in src
                       if isinstance(s, dict) and not s.get("quote"))
    if empty_quotes:
        warnings.append("%d source(s) have empty quote" % empty_quotes)

    return violations, warnings


def main(argv=None) -> int:
    args = parse_args(argv)
    violations, warnings = check(args.output, args.input)
    for w in warnings:
        print("[warn] %s" % w)
    if violations:
        for v in violations:
            print("[FAIL] %s" % v)
        print("selftest: %d violation(s)" % len(violations))
        return 1
    print("selftest: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
