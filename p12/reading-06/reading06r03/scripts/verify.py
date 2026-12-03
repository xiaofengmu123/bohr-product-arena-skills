#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify.py：校验 result.json 的结构契约、证据溯源与确定性标记。

退出码：0=通过，非 0=存在需修复项。
仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")
BANNED_TIME_KEYS = ("timestamp", "wall_clock", "wallclock", "datetime", "elapsed")


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except FileNotFoundError:
        return None, f"missing:{path}"
    except Exception as e:  # noqa: BLE001
        return None, f"bad_json:{e}"


def contract_keys(case):
    """返回 case.json output_contract 声明的字段名；缺省为 ['answer']。"""
    if not isinstance(case, dict):
        return ["answer"]
    oc = case.get("output_contract")
    if isinstance(oc, dict):
        return list(oc.keys())
    if isinstance(oc, list):
        keys = []
        for item in oc:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and "name" in item:
                keys.append(item["name"])
        return keys if keys else ["answer"]
    return ["answer"]


def scan_nondeterminism(obj, path, errors):
    """递归扫描禁止的挂钟时间字段。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            low = str(k).lower()
            if any(b in low for b in BANNED_TIME_KEYS):
                errors.append(f"含非确定性时间字段: {path}.{k}")
            scan_nondeterminism(v, f"{path}.{k}", errors)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            scan_nondeterminism(v, f"{path}[{i}]", errors)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="verify.py", description="校验 result.json 契约")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    args = ap.parse_args(argv)

    errors = []
    result, err = load_json(os.path.join(args.output, "result.json"))
    if err:
        print(f"FAIL {err}", file=sys.stderr)
        return 1
    if not isinstance(result, dict):
        print("FAIL result 不是 JSON 对象", file=sys.stderr)
        return 1

    # 1 基本字段
    if not isinstance(result.get("case_id"), str) or not result.get("case_id"):
        errors.append("case_id 缺失或非字符串")
    if result.get("status") not in STATUSES:
        errors.append(f"status 非法: {result.get('status')}")

    # 2 output_contract 字段原样回填
    case, cerr = load_json(os.path.join(args.input, "case.json"))
    for k in contract_keys(case if cerr is None else None):
        if k not in result:
            errors.append(f"缺少契约字段: {k}")

    # 3 sources 证据溯源
    sources = result.get("sources")
    if not isinstance(sources, list):
        errors.append("sources 非数组")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                errors.append(f"sources[{i}] 非对象")
                continue
            if not isinstance(s.get("locator"), str) or not s.get("locator"):
                errors.append(f"sources[{i}].locator 缺失或非字符串")
            if not isinstance(s.get("quote"), str):
                errors.append(f"sources[{i}].quote 缺失或非字符串")

    # 4 uncertainty
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        errors.append("uncertainty 非对象")
    else:
        for key in UNCERTAINTY_KEYS:
            if not isinstance(unc.get(key), list):
                errors.append(f"uncertainty.{key} 非数组")

    # 5 change_log / pending_human
    if not isinstance(result.get("change_log"), list):
        errors.append("change_log 非数组")
    if "pending_human" in result and not isinstance(result.get("pending_human"), list):
        errors.append("pending_human 非数组")

    # 6 确定性标记
    scan_nondeterminism(result, "result", errors)

    if errors:
        for e in errors:
            print(f"FAIL {e}", file=sys.stderr)
        return 1
    print(f"OK status={result.get('status')} case_id={result.get('case_id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
