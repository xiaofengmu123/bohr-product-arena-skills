#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — Phase 3: 校验 result.json 是否符合输出契约。

退出码 0 = 通过；非 0 = 存在需要修复的问题（打印到 stderr）。
用法:
    python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
"""

import argparse
import json
import sys

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh), None
    except FileNotFoundError:
        return None, "文件不存在"
    except json.JSONDecodeError as exc:
        return None, "JSON 解析失败: %s" % exc


def check(result_path, case_path):
    """返回问题列表（空 = 通过）。"""
    problems = []
    result, err = _load_json(result_path)
    if err:
        return ["result.json 无法读取: %s" % err]
    if not isinstance(result, dict):
        return ["result.json 顶层不是对象"]

    cid = result.get("case_id")
    status = result.get("status")
    if not isinstance(cid, str):
        problems.append("case_id 缺失或不是字符串")
    elif not cid and status in ("ok", "partial"):
        problems.append("case_id 为空但 status=%s，应回填" % status)

    if status not in ALLOWED_STATUS:
        problems.append("status 非法: %r" % status)

    # output_contract 字段（缺省 answer）
    contract_fields = ["answer"]
    case, cerr = _load_json(case_path)
    if cerr is None and isinstance(case, dict):
        c = case.get("output_contract")
        if isinstance(c, dict) and c:
            contract_fields = list(c.keys())
    for key in contract_fields:
        if key not in result:
            problems.append("缺少 output_contract 字段: %s" % key)

    sources = result.get("sources")
    if not isinstance(sources, list):
        problems.append("sources 必须是数组")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                problems.append("sources[%d] 不是对象" % i)
                continue
            if not isinstance(s.get("locator"), str) or not s["locator"]:
                problems.append("sources[%d] 缺少非空 locator" % i)
            if not isinstance(s.get("quote"), str) or not s["quote"]:
                problems.append("sources[%d] 缺少非空 quote" % i)

    u = result.get("uncertainty")
    if not isinstance(u, dict):
        problems.append("uncertainty 必须是对象")
    else:
        for k in UNCERTAINTY_KEYS:
            if not isinstance(u.get(k), list):
                problems.append("uncertainty.%s 必须是数组" % k)

    if not isinstance(result.get("change_log"), list):
        problems.append("change_log 必须是数组")
    if not isinstance(result.get("pending_human"), list):
        problems.append("pending_human 必须是数组")
    if not isinstance(result.get("artifacts"), list):
        problems.append("artifacts 必须是数组")
    if not isinstance(result.get("evidence_map"), dict):
        problems.append("evidence_map 必须是对象")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验 result.json 输出契约")
    ap.add_argument("--input", default="/input/case.json", help="case.json 路径（默认 /input/case.json）")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json 路径（默认 /app/output/result.json）")
    args = ap.parse_args(argv)

    problems = check(args.output, args.input)
    if problems:
        for p in problems:
            print("[verify] FAIL: %s" % p, file=sys.stderr)
        print("[verify] %d 个问题" % len(problems), file=sys.stderr)
        return 1
    print("[verify] OK: result.json 符合输出契约")
    return 0


if __name__ == "__main__":
    sys.exit(main())
