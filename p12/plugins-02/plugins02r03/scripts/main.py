#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research-collab-handoff 入口。

读取 /input 中的协作材料，识别场景，写产物到 /app/output，并始终落盘
合法的 result.json（先写骨架，再增量完善）。仅依赖标准库。

用法：
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work
    python3 -B scripts/main.py --skeleton-only   # 只落盘结果骨架（前三分钟检查点）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import engine  # noqa: E402

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

STANDARD_FIELDS = [
    "case_id", "status", "scenario", "deliverables", "sources", "evidence",
    "uncertainty", "pending_human", "errors", "degradations", "change_log", "runtime",
]


def parse_args(argv):
    p = argparse.ArgumentParser(
        prog="main.py",
        description="科研协作交接 Skill：合并筛选分歧、核对配图、生成可复核产物与 result.json",
    )
    p.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 /input）")
    p.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录（默认 /app/output）")
    p.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 /app/work）")
    p.add_argument("--skeleton-only", action="store_true",
                   help="只写 result.json 结果骨架后退出")
    return p.parse_args(argv)


def ensure_dirs(*dirs):
    for d in dirs:
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as exc:  # noqa: BLE001
            # 写盘失败时降级到当前目录，仍保证能产出
            os.makedirs(".", exist_ok=True)
            print("warn: cannot create dir %s: %s" % (d, exc), file=sys.stderr)


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def extract_case_id(case_doc, task_text):
    if isinstance(case_doc, dict):
        for k in ("case_id", "id", "challenge_id", "challengeId"):
            if case_doc.get(k):
                return str(case_doc.get(k))
    if task_text:
        m = re.search(r"challenge[-_]?id[:\s`'=]*([A-Za-z0-9._-]+)", task_text, re.I)
        if m:
            return m.group(1)
        m = re.search(r"(challenge-[A-Za-z0-9]+)", task_text)
        if m:
            return m.group(1)
    return "unknown"


def extract_contract(case_doc):
    if isinstance(case_doc, dict):
        for k in ("output_contract", "outputContract", "output", "contract", "result_schema"):
            if k in case_doc:
                return case_doc[k]
    return None


def normalize_contract(contract):
    """把 output_contract 归一化为 {field: spec_dict}；缺失字段时 spec 为空。"""
    if contract is None:
        return {}
    if isinstance(contract, dict):
        out = {}
        for k, v in contract.items():
            if isinstance(v, dict):
                out[str(k)] = v
            else:
                out[str(k)] = {"description": str(v) if v is not None else ""}
        return out
    if isinstance(contract, list):
        return {str(k): {} for k in contract if isinstance(k, str)}
    return {}


def build_skeleton(case_id, contract, started_at):
    result = {}
    for key in normalize_contract(contract):
        result[key] = None
    result["case_id"] = case_id
    result["status"] = "partial"
    result["scenario"] = None
    result["deliverables"] = []
    result["sources"] = []
    result["evidence"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["errors"] = []
    result["degradations"] = []
    result["change_log"] = [{
        "step": "skeleton", "status": "ok",
        "time": engine.utc_now_iso(),
        "elapsed_seconds": round(time.time() - started_at, 2),
        "action": "落盘结果骨架（先保证 /app/output/result.json 存在且合法）",
    }]
    result["runtime"] = {"started_at": engine.utc_now_iso(), "seconds": 0}
    return result


def compute_status(has_materials, has_deliverables, errors, degradations, pending):
    if not has_materials:
        return "insufficient_evidence"
    if errors and not has_deliverables:
        return "input_error"
    if degradations or pending or errors:
        return "partial"
    return "ok"


def main(argv=None):
    args = parse_args(argv)
    t0 = time.time()
    ensure_dirs(args.output, args.work)

    errors = []
    degradations = []
    change_log = []

    # 1) 快速读 case.json / task.md，先写骨架
    case_doc, task_text = engine.read_case_files(args.input, errors, degradations)
    case_id = extract_case_id(case_doc, task_text)
    contract = extract_contract(case_doc)
    skeleton = build_skeleton(case_id, contract, t0)
    write_json(os.path.join(args.output, "result.json"), skeleton)
    change_log.append(skeleton["change_log"][0])
    if args.skeleton_only:
        return 0

    # 2) 发现并解析全部材料
    docs = engine.load_documents(args.input, errors, degradations)
    change_log.append({
        "step": "discovery", "status": "ok",
        "time": engine.utc_now_iso(), "elapsed_seconds": round(time.time() - t0, 2),
        "action": "发现 %d 个可解析文档" % len(docs),
    })
    has_materials = len(docs) > 0

    # 3) 识别场景并处理
    scenario, focus_docs = engine.classify_scenario(docs)
    try:
        scenario, deliv, evidence, uncertainty, pending = engine.run_scenario(
            scenario, focus_docs, docs, args.output, errors, degradations)
        run_status = "ok"
    except Exception as exc:  # noqa: BLE001
        scenario = "general_handoff"
        deliv, evidence, uncertainty, pending = {}, [], [], [
            {"item": "处理过程异常，已降级为一般交接", "reason": str(exc)}]
        errors.append("pipeline_exception:%s" % exc)
        run_status = "degraded"

    change_log.append({
        "step": "scenario", "status": run_status,
        "time": engine.utc_now_iso(), "elapsed_seconds": round(time.time() - t0, 2),
        "action": "识别场景=%s；产物=%s" % (scenario, ", ".join(sorted(deliv)) or "无"),
    })

    # 4) 组织 result.json（先回填 output_contract 全部键，再写标准字段）
    result = {}
    contract_fields = normalize_contract(contract)
    deliv_norm = {engine.normalize_key(name): name for name in deliv}
    for key in contract_fields:
        matched = deliv_norm.get(engine.normalize_key(key))
        result[key] = deliv.get(matched) if matched else None

    sources = []
    for d in docs:
        sources.append({
            "path": d["rel"], "kind": (d.get("parsed") or {}).get("kind", "unknown"),
            "encoding": d.get("encoding"), "bytes": d.get("size"),
        })
    result["case_id"] = case_id
    result["status"] = compute_status(has_materials, bool(deliv), errors, degradations, pending)
    result["scenario"] = scenario
    result["deliverables"] = [
        {"name": name, "path": path, "format": os.path.splitext(path)[1].lstrip(".") or "file"}
        for name, path in sorted(deliv.items()) if isinstance(path, str)
    ]
    result["sources"] = sources
    result["evidence"] = evidence
    result["uncertainty"] = uncertainty
    result["pending_human"] = pending
    result["errors"] = sorted(set(errors))
    result["degradations"] = sorted(set(degradations))
    change_log.append({
        "step": "finalize", "status": "ok",
        "time": engine.utc_now_iso(), "elapsed_seconds": round(time.time() - t0, 2),
        "action": "result.json 定稿；status=%s" % result["status"],
    })
    result["change_log"] = change_log
    result["runtime"] = {
        "started_at": skeleton["runtime"]["started_at"],
        "finished_at": engine.utc_now_iso(),
        "seconds": round(time.time() - t0, 2),
    }

    # 5) 落盘最终 result.json（覆盖骨架）
    try:
        write_json(os.path.join(args.output, "result.json"), result)
    except Exception as exc:  # noqa: BLE001
        # 写盘失败：保留已有骨架即最小合法产物
        print("warn: cannot write final result.json: %s" % exc, file=sys.stderr)
        result["errors"].append("final_write_failed:%s" % exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
