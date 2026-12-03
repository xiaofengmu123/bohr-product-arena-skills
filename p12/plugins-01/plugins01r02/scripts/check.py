#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检脚本：校验 /app/output/result.json 与主产物，逐条输出 PASS/FAIL/WARN。

用法：
  python3 scripts/check.py [--input /input] [--output /app/output]

退出码：0 = 无关键失败（允许 WARN）；1 = 存在关键失败。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

CONTRACT_KEYS = (
    "output_contract", "outputContract", "output", "expected_output",
    "expectedOutput", "contract", "result_schema", "resultSchema",
)
ALLOWED_FINAL_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
DEFAULT_CONTRACT = {
    "summary": None,
    "analysis": {},
    "evidence_table": [],
    "artifacts": [],
    "evidence_map": [],
}
REQUIRED_EXTRA = ["status", "sources", "uncertainty", "change_log"]


def load_json(path):
    if not path or not os.path.exists(path):
        return None, "missing"
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh), "ok"
    except json.JSONDecodeError as exc:
        return None, f"json_error:{exc}"
    except OSError as exc:
        return None, f"read_error:{exc}"


def find_output_contract(case_obj):
    if isinstance(case_obj, dict):
        for key in CONTRACT_KEYS:
            if key in case_obj and case_obj[key] is not None:
                return case_obj[key]
    return None


def contract_fields(contract):
    if isinstance(contract, dict):
        if "properties" in contract:
            return list(contract["properties"].keys())
        if "fields" in contract:
            names = []
            for f in contract["fields"]:
                if isinstance(f, dict):
                    names.append(f.get("name") or f.get("key") or f.get("field"))
                elif isinstance(f, str):
                    names.append(f)
            return [n for n in names if n]
        return list(contract.keys())
    if isinstance(contract, list):
        names = []
        for f in contract:
            if isinstance(f, dict):
                names.append(f.get("name") or f.get("key") or f.get("field"))
            elif isinstance(f, str):
                names.append(f)
        return [n for n in names if n]
    return list(DEFAULT_CONTRACT.keys())


def main(argv=None):
    ap = argparse.ArgumentParser(prog="check.py", description="result.json 自检")
    ap.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    ap.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    args = ap.parse_args(argv)

    result_path = os.path.join(args.output, "result.json")
    case_path = os.path.join(args.input, "case.json")

    fails, warns = 0, 0

    def report(level, name, detail=""):
        print(f"[{level}] {name}" + (f"  {detail}" if detail else ""))

    # 1. result.json 存在且合法
    result, status = load_json(result_path)
    if result is None:
        report("FAIL", "result.json 存在且为合法 JSON", status)
        print("SUMMARY: 1 FAIL")
        return 1
    report("PASS", "result.json 存在且为合法 JSON")

    # 2. case_id
    cid = result.get("case_id")
    if isinstance(cid, str) and cid.strip():
        if cid == "unknown":
            report("WARN", "case_id 非空", "为 unknown，建议核对来源"); warns += 1
        else:
            report("PASS", "case_id 非空", cid)
    else:
        report("FAIL", "case_id 非空"); fails += 1

    # 3. status
    st = result.get("status")
    if st in ALLOWED_FINAL_STATUS:
        report("PASS", "status 合法", st)
    elif st == "in_progress":
        report("WARN", "status 仍为 in_progress（尚未 finalize）", st); warns += 1
    else:
        report("FAIL", "status 合法", repr(st)); fails += 1

    # 4. 固定附加键
    for key in REQUIRED_EXTRA:
        if key in result:
            report("PASS", f"存在固定附加键 {key}")
        else:
            report("FAIL", f"存在固定附加键 {key}"); fails += 1

    # 5. contract 字段回填
    case_obj, _ = load_json(case_path)
    need = contract_fields(find_output_contract(case_obj))
    missing = [k for k in need if k not in result]
    if missing:
        report("FAIL", "output_contract 字段完整", f"缺失: {missing}"); fails += 1
    else:
        report("PASS", "output_contract 字段完整", f"{len(need)} 个字段")

    # 6. 证据映射：每项带 locator + quote
    em = result.get("evidence_map")
    if isinstance(em, list) and em:
        bad = [i for i, e in enumerate(em)
               if not (isinstance(e, dict) and str(e.get("locator", "")).strip() and str(e.get("quote", "")).strip())]
        if bad:
            report("FAIL", "evidence_map 每项含 locator + quote", f"缺项索引: {bad}"); fails += 1
        else:
            report("PASS", "evidence_map 每项含 locator + quote", f"{len(em)} 条")
    else:
        report("WARN", "evidence_map 为空（建议为每条结论附证据）"); warns += 1

    # 7. 产物文件存在
    artifacts = result.get("artifacts")
    if isinstance(artifacts, list) and artifacts:
        missing_files = [a for a in artifacts if not os.path.exists(os.path.join(args.output, a) if not os.path.isabs(a) else a)]
        if missing_files:
            report("FAIL", "artifacts 文件均存在", f"缺失: {missing_files}"); fails += 1
        else:
            report("PASS", "artifacts 文件均存在", f"{len(artifacts)} 个")
    else:
        report("WARN", "artifacts 为空（建议列出主产物路径）"); warns += 1

    # 8. 置信度诚实性
    if st == "ok" and not result.get("sources"):
        report("WARN", "status=ok 但 sources 为空（有结论却无来源）"); warns += 1

    print(f"SUMMARY: {fails} FAIL, {warns} WARN")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
