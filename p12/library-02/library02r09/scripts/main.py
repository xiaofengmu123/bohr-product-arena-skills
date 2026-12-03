#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研资料整理编排入口（仅标准库）。

承诺
----
1. 启动后立即落盘一份合法 result.json 骨架（status=partial）；任何中途异常
   都保留至少一份合法 JSON，不留下空产物。
2. 绝不修改 /input；整理只做「复制」到 /app/output/library/ 并写回滚清单。
3. 绝不编造元数据；每个被采纳字段都有 locator + 逐字 quote，无证据写
   not_reported / null 并进 pending_human。

用法
----
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,topic,year] [--apply]

依赖同目录 core_impl.py（仅标准库）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import core_impl as ci

__version__ = "2.1.0"

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}

EXTRAS = ("status", "sources", "uncertainty", "change_log",
          "errors", "degradations", "pending_human", "runtime")
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")


# --------------------------------------------------------------------------- #
# 契约处理
# --------------------------------------------------------------------------- #

def deep_placeholder(v):
    if isinstance(v, dict):
        return {k: deep_placeholder(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def read_contract(case):
    if isinstance(case, dict):
        return (case.get("output_contract") or case.get("outputContract")
                or case.get("output_schema") or case.get("result_contract")
                or case.get("contract"))
    return None


def normalize_contract(contract):
    if isinstance(contract, dict) and contract:
        return list(contract.keys()), contract
    if isinstance(contract, list) and contract:
        keys = [k if isinstance(k, str) else str(k) for k in contract]
        return keys, {k: None for k in keys}
    return list(DEFAULT_CONTRACT.keys()), DEFAULT_CONTRACT


def empty_data(status="partial"):
    return {
        "library": {"catalog": {}, "hierarchy": [], "metadata": {},
                    "versions": [], "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                                                     "claims": [], "by_subject": {},
                                                     "conflicts": []},
                    "coverage": {}},
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                                      "claims": [], "by_subject": {}, "conflicts": []},
                     "conflicts": []},
        "operations": [],
        "failures": {"skipped": [], "conflicts": [], "permission_errors": [],
                     "duplicates": [], "recoveries": []},
        "status": status, "sources": [], "uncertainty": {},
        "change_log": [], "errors": [], "degradations": [], "pending_human": [],
        "runtime": {},
    }


def assemble(case_id, contract, data):
    keys, cmap = normalize_contract(contract)
    result = {"case_id": case_id}
    for key in keys:
        result[key] = data.get(key, deep_placeholder(cmap.get(key)))
    # 完整性兜底：契约未列出时也补齐主结果与健壮性字段。
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in EXTRAS:
        if extra in data:
            result.setdefault(extra, data[extra])
    return result


# --------------------------------------------------------------------------- #
# 编排
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据溯源、可复核可回滚。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（Agent 补充）")
    ap.add_argument("--hierarchy", default="document_type",
                    help="目录层级维度，逗号分隔（document_type/topic/year/type）")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    t0 = time.time()
    runtime = {"started_at": ci.now_iso(), "python_version": sys.version.split()[0],
               "argv": list(argv or sys.argv[1:]), "apply": bool(args.apply),
               "pdftotext": bool(ci.find_pdftotext())}

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    work_text = os.path.join(args.work, "text")
    os.makedirs(work_text, exist_ok=True)
    result_path = os.path.join(args.output, "result.json")

    # 0) 读契约，确定 case_id。
    case_path = os.path.join(args.input, "case.json")
    case = ci.read_json(case_path)
    input_missing = not os.path.isdir(args.input)
    case_id = "unknown"
    contract = None
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id")
                   or case.get("challenge_id") or "unknown")
        contract = read_contract(case)
    if not isinstance(contract, (dict, list)) or (isinstance(contract, (dict, list)) and not contract):
        contract = DEFAULT_CONTRACT

    degradations = []
    if os.path.isfile(case_path):
        if case is None:
            degradations.append({"source": "case.json",
                                 "reason": "unreadable or invalid JSON; fallback to default contract"})
    elif not input_missing:
        degradations.append({"source": "case.json",
                             "reason": "not found; fallback to default contract"})

    # 1) 立即落骨架：前 3 分钟硬性要求的第一道保障。
    if input_missing:
        data = empty_data("input_error")
        data["uncertainty"] = {"reason": "input directory missing: %s" % args.input}
    else:
        data = empty_data("partial")
        data["degradations"] = degradations
    data["runtime"] = runtime
    data["change_log"].append({"ts": ci.now_iso(), "event": "skeleton"})
    try:
        ci.jwrite(assemble(case_id, contract, data), result_path)
    except OSError as e:
        # 写盘失败：尽力写到 work 目录兜底，不让进程崩溃。
        try:
            ci.jwrite(assemble(case_id, contract, data),
                      os.path.join(args.work, "result_skeleton.json"))
        except OSError:
            pass
        data["errors"].append("cannot write result.json: %s" % e)

    if input_missing:
        try:
            ci.jwrite(assemble(case_id, contract, data), result_path)
        except OSError:
            pass
        return 0

    # 2) 完整管线（失败时保留骨架并写 errors）。
    try:
        result = ci.run_pipeline(
            input_dir=args.input, output_dir=args.output, work_dir=args.work,
            hierarchy_dims=[d.strip() for d in args.hierarchy.split(",") if d.strip()],
            decisions_path=args.decisions, apply=args.apply)
        result.setdefault("runtime", runtime)
        result["runtime"]["seconds"] = round(time.time() - t0, 2)
        ci.jwrite(assemble(case_id, contract, result), result_path)
    except Exception as exc:  # noqa: BLE001 —— 任何异常都保留合法骨架。
        try:
            data["errors"].append({"stage": "pipeline", "error": repr(exc)})
            data["status"] = "partial"
            ci.jwrite(assemble(case_id, contract, data), result_path)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
