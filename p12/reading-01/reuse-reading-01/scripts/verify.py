#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — result.json 自检：对照 case.json 的 output_contract。

调用：
    python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json

检查项：
  - result.json 是否为合法 JSON 对象；
  - case_id、status 是否存在且 status 在枚举内；
  - case.json output_contract 的每个字段是否在 result.json 顶层出现
    （值为 null/空视为"未填"告警，键缺失视为硬错误）；
  - sources/uncertainty/change_log 三个增强字段是否存在；
  - sources 每项是否含 locator 与 quote。

退出码：0 = 通过或仅告警；1 = 存在硬错误。只用标准库。
"""

import argparse
import json
import sys

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
DEFAULT_CONTRACT = ["answer"]


def read_text(path):
    with open(path, "rb") as f:
        data = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def load_json(path):
    try:
        text = read_text(path)
        return json.loads(text), None
    except OSError as e:
        return None, "read error: %s" % e
    except (json.JSONDecodeError, ValueError) as e:
        return None, "bad json: %s" % e


def parse_contract_value(v):
    fields = []
    if isinstance(v, dict):
        for k in v.keys():
            fields.append(str(k))
        return fields
    if isinstance(v, list):
        for item in v:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                name = (item.get("name") or item.get("field")
                        or item.get("id") or item.get("key"))
                if name:
                    fields.append(str(name))
                else:
                    fields.extend(str(k) for k in item.keys())
        return fields or list(DEFAULT_CONTRACT)
    return list(DEFAULT_CONTRACT)


def extract_contract_fields(obj):
    if not isinstance(obj, dict):
        return list(DEFAULT_CONTRACT)
    for key in ("output_contract", "output_schema", "output_fields",
                "expected_fields", "fields", "result_schema"):
        if obj.get(key) is not None:
            return parse_contract_value(obj[key])
    return list(DEFAULT_CONTRACT)


def main():
    ap = argparse.ArgumentParser(description="result.json 自检")
    ap.add_argument("--input", default="/input/case.json")
    ap.add_argument("--output", default="/app/output/result.json")
    ap.add_argument("--report", default=None, help="检查报告 JSON 路径；省略则打印到 stdout")
    args = ap.parse_args()

    case_obj, err = load_json(args.input)
    contract = extract_contract_fields(case_obj) if case_obj is not None else list(DEFAULT_CONTRACT)
    case_id_ref = None
    if isinstance(case_obj, dict):
        for k in ("case_id", "id", "challenge_id", "problem_id"):
            if case_obj.get(k) not in (None, ""):
                case_id_ref = str(case_obj[k])
                break

    result, err2 = load_json(args.output)
    hard, warn = [], []

    if result is None:
        hard.append("result.json unreadable: %s" % err2)
    elif not isinstance(result, dict):
        hard.append("result.json is not a JSON object")
    else:
        cid = result.get("case_id")
        if cid in (None, ""):
            hard.append("missing/empty case_id")
        elif case_id_ref and str(cid) != case_id_ref:
            warn.append("case_id '%s' != case.json '%s'" % (cid, case_id_ref))

        st = result.get("status")
        if st in (None, ""):
            hard.append("missing status")
        elif st not in ALLOWED_STATUS:
            hard.append("invalid status '%s'" % st)

        for key in ("sources", "uncertainty", "change_log"):
            if key not in result:
                hard.append("missing required key '%s'" % key)
            elif key == "uncertainty" and isinstance(result[key], dict):
                for sub in ("not_reported", "conflicts", "low_confidence"):
                    if sub not in result[key]:
                        warn.append("uncertainty.%s missing" % sub)

        for field in contract:
            if field not in result:
                hard.append("contract field '%s' missing" % field)
            elif result[field] in (None, "", [], {}):
                warn.append("contract field '%s' empty/unfilled" % field)

        sources = result.get("sources")
        if isinstance(sources, list):
            for i, s in enumerate(sources):
                if not isinstance(s, dict) or not (s.get("locator") and s.get("quote")):
                    warn.append("sources[%d] missing locator/quote" % i)
        if isinstance(result.get("change_log"), list) and not result["change_log"]:
            warn.append("change_log empty")

    checks = [{"check": h, "status": "fail"} for h in hard]
    checks += [{"check": w, "status": "warn"} for w in warn]
    if not hard and not warn:
        checks.append({"check": "all", "status": "pass"})

    exit_code = 1 if hard else 0
    report = {
        "case_id": case_id_ref,
        "contract_fields": contract,
        "hard_errors": hard,
        "warnings": warn,
        "checks": checks,
        "exit_code": exit_code,
    }
    if args.report:
        with open(args.report, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write("\n")
    else:
        json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
        print()
    print("verify exit_code=%d hard_errors=%d warnings=%d"
          % (exit_code, len(hard), len(warn)), file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
