#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输出契约与 result.json 构建/校验（仅标准库）。"""
from __future__ import annotations

import json
import time

CHALLENGE_ID = "challenge-cc48cba0"

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

# 本题 challenge.json 未提供显式 output_contract；
# 按其评分表格（scoring.content）构造输出契约，分值权重为表格权重，不是"得分"。
SCORING_DIMENSIONS = {
    "research_problem_value": {
        "label": "科研问题与插件价值",
        "max_score": 30,
        "sub": {
            "real_difficulty": "真实困难（15）",
            "development_rationale": "开发理由（15）",
        },
    },
    "problem_solving_ability": {
        "label": "插件解决问题的能力",
        "max_score": 30,
        "sub": {
            "new_capability": "新增能力（15）",
            "result_reliability": "结果可靠（15）",
        },
    },
    "real_use_benefit": {
        "label": "真实使用与科研收益",
        "max_score": 40,
        "sub": {
            "actual_use": "实际使用（20）",
            "actual_improvement": "实际改善（20）",
        },
    },
}


def empty_dimension(key: str) -> dict:
    dim = SCORING_DIMENSIONS[key]
    return {
        "label": dim["label"],
        "max_score": dim["max_score"],
        "claims": {
            sub: {"status": "pending_agent", "claim": None, "evidence": []}
            for sub in dim["sub"]
        },
    }


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def new_result(case_id: str | None, status: str = "partial") -> dict:
    t = now_iso()
    return {
        "schema_version": "1.0.0",
        "challenge_id": CHALLENGE_ID,
        "case_id": case_id or "unknown",
        "status": status if status in STATUSES else "partial",
        "task_title": None,
        "research_problem_value": empty_dimension("research_problem_value"),
        "problem_solving_ability": empty_dimension("problem_solving_ability"),
        "real_use_benefit": empty_dimension("real_use_benefit"),
        "sources": [],
        "uncertainty": [],
        "change_log": [
            {"time": t, "step": "init", "detail": "创建结果骨架", "status": status}
        ],
        "artifacts": {},
        "evidence_map": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": t, "finished_at": None, "elapsed_seconds": None},
    }


def add_log(r: dict, step: str, detail: str, status: str) -> None:
    r["change_log"].append(
        {"time": now_iso(), "step": step, "detail": detail, "status": status}
    )
    r["status"] = status


def validate(r: dict) -> list[str]:
    """返回缺失/非法字段列表；空列表表示通过。"""
    errs: list[str] = []
    required = (
        "case_id",
        "status",
        "sources",
        "uncertainty",
        "change_log",
        "research_problem_value",
        "problem_solving_ability",
        "real_use_benefit",
    )
    for k in required:
        if k not in r:
            errs.append(f"缺少字段: {k}")
    if r.get("status") not in STATUSES:
        errs.append(f"非法 status: {r.get('status')!r}")
    if not r.get("case_id"):
        errs.append("case_id 为空")
    for dim in SCORING_DIMENSIONS:
        d = r.get(dim)
        if not isinstance(d, dict):
            errs.append(f"维度 {dim} 不是对象")
            continue
        for sub in SCORING_DIMENSIONS[dim]["sub"]:
            c = d.get("claims", {}).get(sub)
            if not isinstance(c, dict):
                errs.append(f"{dim}.{sub} 缺少 claims 项")
    return errs


def dump(r: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=2)


def finalize(r: dict, started_ts: float, path: str) -> None:
    """写入运行时统计并落盘，作为定稿出口。"""
    r["runtime"]["finished_at"] = now_iso()
    r["runtime"]["elapsed_seconds"] = round(time.time() - started_ts, 3)
    dump(r, path)
