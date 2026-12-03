#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-library-organizer 编排入口（仅 Python 标准库）。

承诺：
  1. 启动后立即写 /app/output/result.json 骨架（status=partial），任何中途异常都
     保留至少一份合法 JSON 骨架。
  2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写回滚清单。
  3. 绝不编造作者/年份/DOI；每条结论都进入 evidence_map 并带 locator + 逐字 quote。

用法:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,year] [--apply]

依赖 scripts/core_impl.py（同目录，仅标准库）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import core_impl as ci

__version__ = "1.0.0"

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}

EXTRAS = ("status", "sources", "uncertainty", "change_log",
          "errors", "degradations", "pending_human", "runtime",
          "intermediate_artifacts")
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_contract(case):
    if isinstance(case, dict):
        for key in ("output_contract", "outputContract", "output_schema",
                    "result_contract", "contract"):
            if case.get(key):
                return case[key]
    return None


def deep_placeholder(v):
    if isinstance(v, dict):
        return {k: deep_placeholder(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def normalize_contract(contract):
    if isinstance(contract, dict) and contract:
        return list(contract.keys()), contract
    if isinstance(contract, list) and contract:
        keys = [k if isinstance(k, str) else str(k) for k in contract]
        return keys, {k: None for k in keys}
    return list(DEFAULT_CONTRACT.keys()), DEFAULT_CONTRACT


def build_result(case_id, contract, data):
    keys, cmap = normalize_contract(contract)
    result = {"case_id": case_id}
    for key in keys:
        if key in data:
            result[key] = data[key]
        else:
            result[key] = deep_placeholder(cmap.get(key))
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in EXTRAS:
        if extra in data:
            result.setdefault(extra, data[extra])
    result.setdefault("status", data.get("status", "partial"))
    return result


def empty_data(status="partial"):
    return {
        "library": {"catalog": {}, "hierarchy": {}, "metadata": {},
                    "versions": [], "evidence_map": {}},
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "claims": [], "by_subject": {}, "conflicts": []},
        "operations": [],
        "failures": {"skipped": [], "conflicts": [], "permission_errors": [],
                     "duplicates": [], "recoveries": []},
        "status": status,
        "sources": [],
        "uncertainty": {},
        "change_log": [],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime": {},
        "intermediate_artifacts": {},
    }


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据溯源、中间表示可复核。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（模型补充）")
    ap.add_argument("--hierarchy", default="document_type",
                    help="目录层级维度，逗号分隔（document_type/topic/year/type/kind）")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args = ap.parse_args(argv)

    started_at = ci.now_iso()
    runtime = {
        "started_at": started_at,
        "python_version": sys.version.split()[0],
        "argv": list(argv or sys.argv[1:]),
        "apply": bool(args.apply),
        "pdftotext": bool(ci.find_pdftotext()),
        "schema_version": ci.SCHEMA_VERSION,
    }

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(os.path.join(args.work, "text"), exist_ok=True)

    input_missing = not os.path.isdir(args.input)
    case_path = os.path.join(args.input, "case.json")
    case = None if input_missing else read_json(case_path)
    case_id = "unknown"
    contract = None
    degradations = []
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id")
                   or case.get("challenge_id") or case.get("armiId") or "unknown")
        contract = read_contract(case)
    if not isinstance(contract, (dict, list)) or not contract:
        contract = DEFAULT_CONTRACT
    if input_missing:
        degradations.append({"source": "input", "reason": "input directory not found"})
    elif not os.path.isfile(case_path):
        degradations.append({"source": "case.json", "reason": "not found; default contract"})
    elif case is None:
        degradations.append({"source": "case.json",
                             "reason": "unreadable or invalid JSON; default contract"})

    # 第 1 道保障：立即落骨架（前 3 分钟硬性要求）
    skeleton = build_result(case_id, contract, empty_data(
        "input_error" if input_missing else "partial"))
    skeleton["runtime"] = runtime
    skeleton["degradations"] = degradations
    write_json(os.path.join(args.output, "result.json"), skeleton)

    if input_missing:
        return 0

    try:
        hierarchy = [h.strip() for h in args.hierarchy.split(",") if h.strip()]
        runtime["case_id"] = case_id
        runtime["contract"] = contract
        runtime["input_missing"] = False
        payload = ci.run_pipeline(
            input_dir=args.input, output_dir=os.path.join(args.output, "library"),
            work_dir=args.work, task_path=args.task,
            decisions_path=args.decisions, hierarchy_dims=hierarchy,
            apply=args.apply, runtime=runtime)
        # 主流程级降级信息（如 case.json 无法解析）合并进结果，避免被覆盖
        payload["result"]["degradations"] = degradations + payload["result"].get("degradations", [])
        result = build_result(case_id, contract, payload["result"])
        write_json(os.path.join(args.output, "result.json"), result)
        write_json(os.path.join(args.work, "inventory.json"), payload["inventory"])
        write_json(os.path.join(args.work, "decisions.json"), payload["decisions"])
        write_json(os.path.join(args.output, "plan.json"), payload["plan"])
        write_json(os.path.join(args.work, "rollback.json"), payload["rollback"])
        write_json(os.path.join(args.work, "verification.json"), payload["verification"])
    except Exception as e:  # 任何异常都不覆盖已存在的合法骨架
        try:
            skeleton = build_result(case_id, contract, empty_data("partial"))
            skeleton["runtime"] = runtime
            skeleton["degradations"] = degradations
            skeleton["errors"] = [{"step": "pipeline", "reason": "%s: %s" %
                                   (type(e).__name__, e)}]
            write_json(os.path.join(args.output, "result.json"), skeleton)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
