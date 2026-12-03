#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结果契约校验脚本（标准库 only）。

校验 /app/output/result.json 是否满足输出契约，供定稿前自检与评审复核：
  - 合法 JSON；
  - 顶层含 case_id、status、sources、uncertainty、change_log；
  - status 在 {ok, partial, insufficient_evidence, input_error} 内；
  - 覆盖 case.json output_contract 的全部字段；
  - sources 逐项含 locator + quote；uncertainty 含三个数组；change_log 为非空数组。

用法：
  python3 -B scripts/verify.py --output /app/output/result.json
  python3 -B scripts/verify.py --output /app/output/result.json --input /input/case.json
退出码：0 = 通过；1 = 存在结构/契约问题；2 = result.json 缺失或不可解析。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

REQUIRED = ("case_id", "status", "sources", "uncertainty", "change_log")
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


def read_text(path: str) -> str:
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", errors="replace")


def load_json_tolerant(path: str):
    try:
        return json.loads(read_text(path))
    except (ValueError, OSError) as exc:
        return exc


def checks(result: dict, contract: dict | None) -> list:
    problems = []

    for key in REQUIRED:
        if key not in result:
            problems.append("missing top-level key: %s" % key)

    status = result.get("status")
    if status not in ALLOWED_STATUS:
        problems.append("invalid status: %r (allowed: %s)"
                        % (status, ", ".join(ALLOWED_STATUS)))

    if isinstance(result.get("case_id"), str) and not result["case_id"].strip():
        problems.append("case_id is empty string")

    if not isinstance(result.get("sources"), list):
        problems.append("sources must be a list")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict):
                problems.append("sources[%d] not an object" % i)
                continue
            if not s.get("locator"):
                problems.append("sources[%d] missing locator" % i)
            if not s.get("quote"):
                problems.append("sources[%d] missing quote" % i)

    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        problems.append("uncertainty must be an object")
    else:
        for k in UNCERTAINTY_KEYS:
            if k not in unc or not isinstance(unc[k], list):
                problems.append("uncertainty.%s must be a list" % k)

    if not isinstance(result.get("change_log"), list) or not result["change_log"]:
        problems.append("change_log must be a non-empty list")

    if contract:
        for key in contract:
            if key not in result:
                problems.append("missing contract field: %s" % key)

    # 诚实性：低置信/冲突/未报告的内容若同时出现在主字段并注明
    return problems


def main(argv: list) -> int:
    p = argparse.ArgumentParser(description="校验 result.json 输出契约")
    p.add_argument("--output", default="/app/output/result.json")
    p.add_argument("--input", default=None,
                   help="可选 case.json，用于核对 output_contract 字段覆盖")
    args = p.parse_args(argv)

    result = load_json_tolerant(args.output)
    if isinstance(result, OSError) and not os.path.exists(args.output):
        sys.stderr.write("missing result.json: %s\n" % args.output)
        return 2
    if isinstance(result, (ValueError, OSError)):
        sys.stderr.write("unparseable result.json: %s\n" % result)
        return 2
    if not isinstance(result, dict):
        sys.stderr.write("result.json must be a JSON object\n")
        return 1

    contract = None
    if args.input and os.path.isfile(args.input):
        case = load_json_tolerant(args.input)
        if isinstance(case, dict):
            c = case.get("output_contract")
            if isinstance(c, dict):
                contract = c

    problems = checks(result, contract)
    if problems:
        for pr in problems:
            sys.stderr.write("FAIL: %s\n" % pr)
        print(json.dumps({"ok": False, "problems": problems},
                         ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"ok": True, "case_id": result.get("case_id"),
                      "status": result.get("status"),
                      "contract_fields_checked": sorted(contract.keys()) if contract else None},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
