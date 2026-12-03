#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — library-precision-organizer 编排入口（仅标准库）。

承诺：
1. 启动后立即写 /app/output/result.json 骨架（status=partial），任何中途异常都保留
   至少一份合法 JSON 骨架，绝不留下空产物。
2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写回滚清单。
3. 绝不编造作者/年份/DOI；每条结论都进 evidence_map，带 locator + 逐字 quote。

用法:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,topic] [--apply]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import core as ci

__version__ = ci.SCHEMA_VERSION

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}


# --------------------------------------------------------------------------- #
# 契约读取
# --------------------------------------------------------------------------- #

def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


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


def build_result(case_id, contract, data):
    keys, cmap = normalize_contract(contract)
    result = {"case_id": case_id}
    for key in keys:
        result[key] = data.get(key) if key in data else deep_placeholder(cmap.get(key))
    # 完整性兜底：无论契约是否列出，都补齐四类主结果与健壮性字段
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in ci.EXTRAS:
        if extra in data:
            result.setdefault(extra, data[extra])
    return result


def empty_data(status="partial"):
    return {
        "library": {"catalog": {}, "hierarchy": [], "metadata": {},
                    "versions": [], "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                                                     "claims": [], "by_subject": {}, "conflicts": []}},
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                                      "claims": [], "by_subject": {}, "conflicts": []},
                     "conflicts": []},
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
    }


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="library-precision-organizer",
        description="科研资料整理：盘点·分类·命名·去重·版本，证据可溯源、可复核、可回滚。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（模型补充证据）")
    ap.add_argument("--hierarchy", default="document_type,topic",
                    help="目录层级维度，逗号分隔（document_type/topic/year/type）")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    t0 = time.time()
    runtime = {
        "started_at": ci.now_iso(), "python_version": sys.version.split()[0],
        "argv": list(argv or sys.argv[1:]), "apply": bool(args.apply),
        "hierarchy": args.hierarchy,
        "pdftotext": bool(ci.find_pdftotext()),
    }

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    # 1) 读契约
    case_path = os.path.join(args.input, "case.json")
    case = read_json(case_path)
    input_missing = not os.path.isdir(args.input)
    case_id = "unknown"
    contract = None
    degradations = []
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("challenge_id") or "unknown"
        contract = read_contract(case)
    if not isinstance(contract, (dict, list)) or (isinstance(contract, (dict, list)) and not contract):
        contract = DEFAULT_CONTRACT
    if os.path.isfile(case_path):
        if case is None:
            degradations.append({"source": "case.json",
                                 "reason": "unreadable or invalid JSON; fallback to default contract"})
    else:
        degradations.append({"source": "case.json", "reason": "not found; fallback to default contract"})

    # 2) 立即落骨架（前 3 分钟硬性要求的第一道保障）
    data = empty_data("partial" if not input_missing else "input_error")
    data["runtime"] = runtime
    data["degradations"] = list(degradations)
    data["change_log"] = [{"t": ci.now_iso(), "event": "skeleton_written"}]
    result_path = os.path.join(args.output, "result.json")
    _write_json(result_path, build_result(case_id, contract, data))

    # 3) 主流程（任何异常都保留骨架，错误写入 errors）
    try:
        if input_missing:
            data["status"] = "input_error"
            data["errors"].append({"source": "input", "reason": "input directory missing"})
            data["change_log"].append({"t": ci.now_iso(), "event": "input_error"})
        else:
            final = ci.run_pipeline(args.input, args.output, args.work, args.task,
                                    args.decisions, args.hierarchy, args.apply,
                                    case_id, runtime, initial_degradations=degradations)
            data = final
    except Exception as exc:  # noqa: BLE001 — 保证不崩溃，诚实记录
        data["status"] = "partial" if data.get("status") != "input_error" else "input_error"
        data.setdefault("errors", []).append({"source": "pipeline", "reason": str(exc)})
        data["change_log"].append({"t": ci.now_iso(), "event": "pipeline_error"})
        data["runtime"]["finished_at"] = ci.now_iso()
    else:
        data["runtime"]["finished_at"] = ci.now_iso()
        data["runtime"]["elapsed_sec"] = round(time.time() - t0, 3)

    _write_json(result_path, build_result(case_id, contract, data))
    return 0


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


if __name__ == "__main__":
    raise SystemExit(main())
