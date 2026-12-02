#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检：校验 /app/output/result.json 的契约完整性与结构合法性。

用法：
  python3 -B scripts/validate.py --input /input --output /app/output [--strict]

退出码：0 = 通过（可能仍有 warning）；1 = 硬错误（需修复）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main  # noqa: E402

VALID_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
REQUIRED_TOP = {"case_id", "status", "sources", "uncertainty", "change_log"}
ASSERTION_KEYS = {
    "assertion_id", "text", "subject", "predicate", "object", "scope",
    "relation_type", "evidence", "support_level", "confidence", "source",
}


def load_result(path):
    if not os.path.isfile(path):
        return None, "missing:result.json not found"
    obj, err = main.read_json(path)
    if err:
        return None, "bad_json:" + err
    if not isinstance(obj, dict):
        return None, "not_object:result.json 顶层必须是对象"
    return obj, None


def contract_fields(input_dir):
    manifest = main.load_manifest("/app/work")
    contract = {}
    if manifest and manifest.get("output_contract"):
        contract = manifest.get("output_contract") or {}
    else:
        for root, _d, files in os.walk(input_dir):
            for fn in files:
                if fn.lower() == "case.json":
                    case, err = main.read_json(os.path.join(root, fn))
                    if not err:
                        contract = main.normalize_contract(main.find_output_contract(case))
                    break
    if not contract:
        contract = main.normalize_contract(main.CANONICAL_CONTRACT)
    return contract


def validate(result, contract, strict):
    hard, warn = [], []

    for k in REQUIRED_TOP:
        if k not in result:
            hard.append("缺顶层字段 %s" % k)
    if result.get("case_id") in (None, ""):
        hard.append("case_id 为空")
    if result.get("status") not in VALID_STATUS:
        hard.append("status 非法: %r" % result.get("status"))

    for k in contract:
        if k in main.RESERVED_KEYS:
            continue
        if k not in result:
            hard.append("缺契约字段 %s" % k)

    for k in ("sources", "uncertainty", "change_log"):
        if k in result and not isinstance(result[k], list):
            hard.append("%s 应为数组" % k)

    assertions = result.get("assertions")
    if isinstance(assertions, list):
        if not assertions:
            warn.append("assertions 为空数组（可能 insufficient_evidence）")
        for i, a in enumerate(assertions):
            if not isinstance(a, dict):
                hard.append("assertions[%d] 不是对象" % i)
                continue
            missing = [k for k in ASSERTION_KEYS if k not in a]
            if missing:
                warn.append("assertions[%d] 缺字段: %s" % (i, ",".join(missing)))
            ev = a.get("evidence")
            if isinstance(ev, dict):
                if not (ev.get("quote") or "").strip():
                    warn.append("assertions[%d] evidence.quote 为空" % i)
                if not (ev.get("locator") or "").strip():
                    warn.append("assertions[%d] evidence.locator 为空" % i)
            elif ev is None:
                warn.append("assertions[%d] 无 evidence" % i)
            src = a.get("source")
            if not isinstance(src, dict) or not (src.get("title") or src.get("source_id")):
                warn.append("assertions[%d] 无来源元数据" % i)

    return hard, warn


def main_cli(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--strict", action="store_true", help="把质量 warning 升级为硬错误")
    args = p.parse_args(argv)

    path = os.path.join(args.output, "result.json")
    result, err = load_result(path)
    if err:
        print("FAIL")
        print(" -", err)
        return 1

    contract = contract_fields(args.input)
    hard, warn = validate(result, contract, args.strict)

    print("result.json:", path)
    print("case_id:", result.get("case_id"))
    print("status:", result.get("status"))
    print("contract_fields:", sorted(contract.keys()))
    print("hard_errors: %d" % len(hard))
    for h in hard:
        print("  [hard]", h)
    print("warnings: %d" % len(warn))
    for w in warn:
        print("  [warn]", w)

    if hard or (args.strict and warn):
        print("RESULT: FAIL")
        return 1
    print("RESULT: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main_cli())
