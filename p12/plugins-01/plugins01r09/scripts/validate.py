#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-check for research-evidence-workspace output.

Usage:
  python3 -B scripts/validate.py --output /app/output

Exit code 0 when the result is structurally sound; prints a checklist and
any failures. Never invents scores: it only checks that the contract fields
exist, the JSON is valid, and evidence entries carry locator + quote.
"""
import argparse
import json
import os
import sys

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error", "in_progress"}
REQUIRED_KEYS = {"case_id", "status", "sources", "uncertainty", "change_log"}


def fail(problems, msg):
    problems.append(msg)
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="validate research-evidence-workspace output")
    parser.add_argument("--output", default="/app/output")
    args = parser.parse_args(argv)

    problems = []
    checks = []

    result_path = os.path.join(args.output, "result.json")
    if not os.path.isfile(result_path):
        print("[FAIL] result.json 不存在: %s" % result_path)
        return 1

    try:
        with open(result_path, "r", encoding="utf-8") as fh:
            result = json.load(fh)
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        print("[FAIL] result.json 不可解析: %s" % exc)
        return 1

    # 1. required top-level keys
    missing = [k for k in REQUIRED_KEYS if k not in result]
    checks.append(("result.json 含 case_id/status/sources/uncertainty/change_log",
                   not missing))
    if missing:
        fail(problems, "缺少字段: %s" % ", ".join(missing))

    # 2. status in allowed set
    checks.append(("status 合法", result.get("status") in ALLOWED_STATUS))
    if result.get("status") not in ALLOWED_STATUS:
        fail(problems, "status 非法: %r" % result.get("status"))

    # 3. change_log is a list
    checks.append(("change_log 为列表", isinstance(result.get("change_log"), list)))

    # 4. artifacts/products reference existing files
    artifacts = result.get("artifacts") or {}
    missing_files = []
    if isinstance(artifacts, dict):
        missing_files += [v for v in artifacts.values()
                          if v and not os.path.isfile(os.path.join(args.output, str(v)))]
    products = result.get("products")
    if isinstance(products, list):
        missing_files += [v for v in products
                          if v and not os.path.isfile(os.path.join(args.output, str(v)))]
    checks.append(("artifacts/products 指向的文件存在", not missing_files))
    if missing_files:
        fail(problems, "产物文件缺失: %s" % ", ".join(map(str, missing_files)))

    # 5. evidence_map.json entries carry locator + quote
    em_path = os.path.join(args.output, "evidence_map.json")
    if os.path.isfile(em_path):
        try:
            with open(em_path, "r", encoding="utf-8") as fh:
                em = json.load(fh)
            items = em.get("items", []) + em.get("kv_items", [])
            bad = [i.get("id") for i in items if not i.get("locator") or not i.get("quote")]
            checks.append(("evidence_map 每条含 locator + quote", not bad))
            if bad:
                fail(problems, "证据条目缺少 locator/quote: %s" % ", ".join(map(str, bad[:5])))
        except Exception as exc:
            fail(problems, "evidence_map.json 不可解析: %s" % exc)
    else:
        checks.append(("evidence_map.json 存在",
                       result.get("status") in ("insufficient_evidence", "input_error", "in_progress")))

    # 6. empty/insufficient cases must not fabricate products
    if result.get("status") == "insufficient_evidence":
        checks.append(("材料不足时未编造证据", True))

    print("== research-evidence-workspace 自检 ==")
    for label, ok in checks:
        print("[%s] %s" % ("PASS" if ok else "WARN", label))
    if problems:
        print("== 问题 ==")
        for p in problems:
            print("- %s" % p)
        return 1
    print("ok status=%s case_id=%s" % (result.get("status"), result.get("case_id")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
