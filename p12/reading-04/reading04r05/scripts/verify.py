#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-multidoc-compare · 定稿自检：校验 result.json 与 output_contract 逐字段对齐。

用法:
  python3 -B scripts/verify.py --input /input --output /app/output/result.json

退出码:
  0 通过; 1 契约/证据不完整或字段未说明; 2 result.json 缺失或非法 JSON。
仅依赖 Python 标准库。
"""

import argparse
import json
import os
import sys

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
DEFAULT_CONTRACT = {"answer": None}


def load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8-sig", errors="replace"))


def contract_from(doc):
    if not isinstance(doc, dict):
        return None
    for key in ("output_contract", "contract", "answer_fields", "fields"):
        val = doc.get(key)
        if isinstance(val, dict):
            return val
    return None


def find_spec(input_dir):
    case = os.path.join(input_dir, "case.json")
    workorders = [os.path.join(input_dir, "comparison-workorder.json"),
                  os.path.join(input_dir, "workorder.json")]
    if os.path.isfile(case):
        try:
            c = contract_from(load_json(case))
            if c:
                return c
        except Exception:
            pass
    for wo in workorders:
        if os.path.isfile(wo):
            try:
                c = contract_from(load_json(wo))
                if c:
                    return c
            except Exception:
                pass
    return DEFAULT_CONTRACT


def is_empty(value):
    if value is None:
        return True
    if isinstance(value, (list, dict, str)) and len(value) == 0:
        return True
    return False


def documented_fields(result):
    names = set()
    for group in ("not_reported", "conflicts", "low_confidence"):
        for item in result.get("uncertainty", {}).get(group, []):
            if isinstance(item, str):
                names.add(item)
            elif isinstance(item, dict) and item.get("field"):
                names.add(item["field"])
    for item in result.get("pending_human", []):
        if isinstance(item, str):
            names.add(item)
        elif isinstance(item, dict) and item.get("field"):
            names.add(item["field"])
    return names


def check_sources(result):
    errors = []
    sources = result.get("sources")
    if not isinstance(sources, list):
        return ["sources 必须是数组"]
    for i, s in enumerate(sources):
        if not isinstance(s, dict):
            errors.append("sources[%d] 不是对象" % i)
            continue
        if not s.get("locator"):
            errors.append("sources[%d] 缺 locator" % i)
        if not s.get("quote"):
            errors.append("sources[%d] 缺 quote" % i)
        if not s.get("source_document_id"):
            errors.append("sources[%d] 缺 source_document_id" % i)
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description="verify result.json against output_contract")
    parser.add_argument("--input", default="/input", help="输入目录 (默认 /input)")
    parser.add_argument("--output", default="/app/output/result.json",
                        help="result.json 路径 (默认 /app/output/result.json)")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.output):
        print("FAIL: result.json 不存在: %s" % args.output)
        return 2
    try:
        result = load_json(args.output)
    except Exception as exc:  # noqa: BLE001
        print("FAIL: result.json 非法 JSON: %s" % exc)
        return 2

    spec = result.get("_output_contract_spec")
    contract = spec if isinstance(spec, dict) else find_spec(args.input)
    contract_fields = sorted(contract.keys())

    errors = []
    if not isinstance(result.get("case_id"), str) or not result["case_id"]:
        errors.append("case_id 缺失或非字符串")
    if result.get("status") not in ALLOWED_STATUS:
        errors.append("status 非法: %r" % result.get("status"))

    for field in contract_fields:
        if field not in result:
            errors.append("缺 contract 字段: %s" % field)
            continue
        if is_empty(result[field]) and field not in documented_fields(result):
            errors.append("字段未填且未说明: %s (需写入 not_reported/pending_human)" % field)

    errors.extend(check_sources(result))

    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        errors.append("uncertainty 缺失或非对象")
    else:
        for key in ("not_reported", "conflicts", "low_confidence"):
            if not isinstance(unc.get(key), list):
                errors.append("uncertainty.%s 必须是数组" % key)

    clog = result.get("change_log")
    if not isinstance(clog, list) or not clog:
        errors.append("change_log 缺失或为空")
    else:
        seqs = [c.get("seq") for c in clog if isinstance(c, dict) and "seq" in c]
        if seqs and seqs != sorted(seqs):
            errors.append("change_log.seq 未单调递增")

    if errors:
        print("FAIL (%d issues):" % len(errors))
        for e in errors:
            print("  - " + e)
        return 1
    print("PASS: case_id=%s status=%s contract_fields=%s"
          % (result.get("case_id"), result.get("status"), ",".join(contract_fields)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
