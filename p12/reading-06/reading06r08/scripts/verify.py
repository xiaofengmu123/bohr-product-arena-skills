#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 交付自检与数值容差比对。

子命令:
  validate (默认): 校验 result.json 与 case.json 的契约一致性、证据溯源与状态诚实性。
                   退出码 0=通过，1=存在需修复的问题。
  compare:        对单组数值做容差判定（abs|rel|pct），输出结构化 verdict，供差异归因使用。
                   退出码恒为 0（诊断成功），判定结论写在 verdict 字段。

用法:
  python3 -B scripts/verify.py --case /input/case.json --result /app/output/result.json
  python3 -B scripts/verify.py compare --ref 0.835 --got 0.831 --tol 0.01 --mode abs

仅使用 Python 标准库。
"""

import argparse
import json
import os
import sys

DEFAULT_CONTRACT = ["answer"]
VALID_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


def read_text_tolerant(path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, UnicodeError):
            continue
    return "", "undecodable"


def read_json_tolerant(path):
    raw, err = read_text_tolerant(path)
    if err:
        return None, "encoding_error"
    try:
        return json.loads(raw), None
    except json.JSONDecodeError as exc:
        return None, "bad_json:%s" % exc


def extract_contract(case_obj):
    if not isinstance(case_obj, dict):
        return list(DEFAULT_CONTRACT)
    oc = case_obj.get("output_contract")
    if oc is None:
        return list(DEFAULT_CONTRACT)
    if isinstance(oc, str):
        return [oc]
    if isinstance(oc, list):
        fields = [str(x) for x in oc if isinstance(x, str)]
        return fields or list(DEFAULT_CONTRACT)
    if isinstance(oc, dict):
        fields = [str(k) for k in oc.keys()]
        return fields or list(DEFAULT_CONTRACT)
    return list(DEFAULT_CONTRACT)


def do_validate(args):
    issues = []
    result_path = args.result
    if not os.path.isfile(result_path):
        print("FAIL result.json 缺失: %s" % result_path)
        return 1

    result, err = read_json_tolerant(result_path)
    if err:
        print("FAIL result.json 不可读: %s" % err)
        return 1
    if not isinstance(result, dict):
        print("FAIL result.json 顶层必须是对象")
        return 1

    cid = result.get("case_id")
    if not (isinstance(cid, str) and cid.strip()):
        issues.append("case_id 缺失或为空")

    status = result.get("status")
    if status not in VALID_STATUS:
        issues.append("status 非法: %r" % status)

    # 契约字段：优先读 case.json，回退到 result.contract_fields，再回退缺省。
    contract_fields = None
    if os.path.isfile(args.case):
        case_obj, case_err = read_json_tolerant(args.case)
        if case_err is None and isinstance(case_obj, dict):
            contract_fields = extract_contract(case_obj)
    if contract_fields is None:
        cf = result.get("contract_fields")
        contract_fields = [str(x) for x in cf] if isinstance(cf, list) else list(DEFAULT_CONTRACT)

    for field in contract_fields:
        if field not in result:
            issues.append("缺 output_contract 字段: %s" % field)
        elif status == "ok" and (result.get(field) in (None, "", [], {})):
            issues.append("status=ok 但契约字段为空: %s" % field)

    sources = result.get("sources")
    if not isinstance(sources, list):
        issues.append("sources 必须是数组")
    else:
        for i, src in enumerate(sources):
            if not isinstance(src, dict):
                issues.append("sources[%d] 必须是对象" % i)
                continue
            loc = src.get("locator")
            quote = src.get("quote")
            if not (isinstance(loc, str) and loc.strip()):
                issues.append("sources[%d] 缺 locator" % i)
            if not (isinstance(quote, str) and quote.strip()):
                issues.append("sources[%d] 缺逐字 quote" % i)

    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        issues.append("uncertainty 必须是对象")
    else:
        for key in UNCERTAINTY_KEYS:
            if key not in unc or not isinstance(unc[key], list):
                issues.append("uncertainty.%s 必须是数组" % key)

    if not isinstance(result.get("change_log"), list):
        issues.append("change_log 必须是数组")

    if not isinstance(result.get("pending_human"), list):
        issues.append("pending_human 必须是数组")

    if status == "ok" and not sources:
        issues.append("status=ok 但 sources 为空（关键结论应有证据）")

    if issues:
        for item in issues:
            print("FAIL %s" % item)
        print("verify: %d 个问题需修复" % len(issues))
        return 1

    print("verify: PASS case_id=%s status=%s contract_fields=%s sources=%d"
          % (cid, status, len(contract_fields), len(sources)))
    return 0


def to_float(value):
    try:
        return float(value), None
    except (TypeError, ValueError):
        return None, "non_numeric:%r" % value


def do_compare(args):
    ref, rerr = to_float(args.ref)
    got, gerr = to_float(args.got)
    tol, terr = to_float(args.tol)
    if rerr:
        print(json.dumps({"verdict": "insufficient_ref", "error": rerr}, ensure_ascii=False))
        return 0
    if gerr:
        print(json.dumps({"verdict": "bad_got", "error": gerr}, ensure_ascii=False))
        return 0
    if terr:
        print(json.dumps({"verdict": "bad_tol", "error": terr}, ensure_ascii=False))
        return 0

    mode = args.mode
    if mode not in ("abs", "rel", "pct"):
        print(json.dumps({"verdict": "bad_mode",
                          "error": "mode 必须为 abs|rel|pct"}, ensure_ascii=False))
        return 0

    delta = got - ref
    abs_delta = abs(delta)
    rel_delta = None
    within = False
    if ref == 0:
        within = (abs_delta <= tol) if mode == "abs" else False
    else:
        rel_delta = delta / ref
        if mode == "abs":
            within = abs_delta <= tol
        elif mode == "rel":
            within = abs(rel_delta) <= tol
        else:  # pct
            within = abs(rel_delta) * 100.0 <= tol

    verdict = "match" if within else "mismatch"
    print(json.dumps({
        "ref": ref, "got": got, "tol": tol, "mode": mode,
        "delta": delta, "abs_delta": abs_delta, "rel_delta": rel_delta,
        "within": within, "verdict": verdict,
    }, ensure_ascii=False))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="verify: 交付自检与数值容差比对")
    sub = p.add_subparsers(dest="cmd")

    v = sub.add_parser("validate", help="校验 result.json 契约与证据（缺省子命令）")
    v.add_argument("--case", default="/input/case.json", help="case.json 路径")
    v.add_argument("--result", default="/app/output/result.json", help="result.json 路径")

    c = sub.add_parser("compare", help="单组数值容差判定")
    c.add_argument("--ref", required=True, help="论文报告值")
    c.add_argument("--got", required=True, help="实际测得值")
    c.add_argument("--tol", required=True, help="容差（abs=绝对，rel/pct=相对）")
    c.add_argument("--mode", default="abs", choices=["abs", "rel", "pct"],
                   help="容差模式，缺省 abs")

    args = p.parse_args(argv)
    if args.cmd == "compare":
        return do_compare(args)
    return do_validate(args)


if __name__ == "__main__":
    sys.exit(main())
