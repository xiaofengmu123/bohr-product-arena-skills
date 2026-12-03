#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 阶段 3：校验 /app/output/result.json 是否满足输出契约。

只做结构化校验与诚实性交叉检查，不修改科学结论，也不推断数值。
仅依赖 Python 标准库。

用法：
    python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
    python3 -B scripts/verify.py --output /app/output/result.json     # 无 case.json 时
    python3 -B scripts/verify.py --help

退出码：0 = 通过；1 = 存在硬失败（缺字段/坏状态/证据结构缺失）；2 = 参数或读取错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")

HARD = "HARD"
SOFT = "SOFT"


def load_json(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        return None


def check_result(result: object, contract_keys: list[str] | None) -> list[tuple[str, str]]:
    """返回 [(severity, message)]。硬失败会使退出码非 0。"""
    problems: list[tuple[str, str]] = []
    if not isinstance(result, dict):
        return [(HARD, "result is not a JSON object")]

    # 1. case_id / status
    if not isinstance(result.get("case_id"), str) or not result["case_id"]:
        problems.append((HARD, "case_id missing or not a non-empty string"))
    if result.get("status") not in ALLOWED_STATUS:
        problems.append((HARD, f"status must be one of {ALLOWED_STATUS}"))

    # 2. 契约字段全部在场（null/[] 允许，缺键不允许）
    for key in contract_keys or []:
        if key not in result:
            problems.append((HARD, f"output_contract field missing: {key!r}"))

    # 3. sources 结构
    sources = result.get("sources")
    if not isinstance(sources, list):
        problems.append((HARD, "sources must be an array"))
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                problems.append((HARD, f"sources[{i}] is not an object"))
                continue
            loc = s.get("locator")
            quote = s.get("quote")
            if not isinstance(loc, str) or not loc.strip():
                problems.append((HARD, f"sources[{i}].locator missing or empty"))
            if not isinstance(quote, str):
                problems.append((HARD, f"sources[{i}].quote missing or not a string"))

    # 4. uncertainty 三个数组
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        problems.append((HARD, "uncertainty must be an object with not_reported/conflicts/low_confidence"))
    else:
        for k in UNCERTAINTY_KEYS:
            if k not in unc or not isinstance(unc[k], list):
                problems.append((HARD, f"uncertainty.{k} missing or not an array"))

    # 5. pending_human / change_log / limitations / errors / degradations
    for key in ("pending_human", "change_log", "limitations", "errors", "degradations"):
        if not isinstance(result.get(key), list):
            problems.append((HARD, f"{key} missing or not an array"))

    # 6. artifacts（主产物路径）
    artifacts = result.get("artifacts")
    if not isinstance(artifacts, dict) or not isinstance(artifacts.get("result_json"), str):
        problems.append((HARD, "artifacts.result_json missing or not a string"))

    # ---- 诚实性软检查（仅告警，不导致失败）----
    if result.get("status") == "ok" and not sources:
        problems.append((SOFT, "status=ok but sources is empty; strong results need evidence"))
    if result.get("status") == "insufficient_evidence" and not unc.get("not_reported"):
        problems.append((SOFT, "status=insufficient_evidence but uncertainty.not_reported is empty"))
    if isinstance(result.get("evidence_map"), dict):
        for k, ev in result["evidence_map"].items():
            if isinstance(ev, list) and ev and k in result and result[k] is None:
                problems.append((SOFT, f"field {k!r} has evidence but value is null"))

    return problems


def verify(path: str, contract_keys: list[str] | None) -> int:
    if not os.path.isfile(path):
        print(f"HARD: result.json missing: {path}", file=sys.stderr)
        return 1
    result = load_json(path)
    if result is None:
        print(f"HARD: result.json is not valid JSON: {path}", file=sys.stderr)
        return 1
    problems = check_result(result, contract_keys)
    hard = [p for p in problems if p[0] == HARD]
    soft = [p for p in problems if p[0] == SOFT]
    for sev, msg in problems:
        print(f"{sev}: {msg}")
    print(f"verify: {len(soft)} warning(s), {len(hard)} hard failure(s)")
    return 1 if hard else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="verify.py", description="validate result.json against output contract")
    parser.add_argument("--input", default=None, help="optional case.json path for contract keys")
    parser.add_argument("--output", default="/app/output/result.json", help="result.json path")
    args = parser.parse_args(argv)

    contract_keys: list[str] | None = None
    if args.input and os.path.isfile(args.input):
        case = load_json(args.input)
        if isinstance(case, dict):
            oc = case.get("output_contract")
            if isinstance(oc, dict):
                contract_keys = list(oc.keys())
            elif isinstance(oc, list):
                contract_keys = [str(k) for k in oc]
            elif isinstance(oc, str) and oc:
                contract_keys = [oc]
    return verify(args.output, contract_keys)


if __name__ == "__main__":
    raise SystemExit(main())
