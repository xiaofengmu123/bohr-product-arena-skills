#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Skill 主入口：发现输入 -> 落盘骨架 -> 抽取证据 -> 定稿 result.json（仅标准库）。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contract
import textproc


def _mkdir(d: str) -> None:
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass


def resolve_case_id(case_obj: object) -> str | None:
    if isinstance(case_obj, dict):
        for k in ("case_id", "id", "armiId", "challenge_id"):
            v = case_obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        # 某些案例把 case 元信息包在 case 键下
        for k in ("case", "case_info", "meta"):
            inner = case_obj.get(k)
            got = resolve_case_id(inner)
            if got:
                return got
    return None


def task_title_from(text: str) -> str | None:
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
        if s and not s.startswith("#"):
            return s[:200]
    return None


def write_evidence_map(evidence: list[dict], path: str) -> None:
    payload = []
    for idx, e in enumerate(evidence, 1):
        payload.append({"id": f"ev{idx:04d}", **e})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def write_facts_md(evidence: list[dict], path: str) -> None:
    lines = [
        "# 抽取事实比较表（可回原文核对）",
        "",
        "| # | source | locator | 数值片段 | 原文逐字 quote |",
        "| --- | --- | --- | --- | --- |",
    ]
    for idx, e in enumerate(evidence, 1):
        vals = ", ".join(e.get("matched_values", []))
        quote = e.get("quote", "").replace("|", "\\|").replace("\n", " ")
        src = e.get("source", "")
        loc = e.get("locator", "")
        lines.append(f"| {idx} | {src} | {loc} | {vals} | {quote} |")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def build(args: argparse.Namespace) -> int:
    started = time.time()
    out_res = os.path.join(args.output, "result.json")

    # 第 1 步：立即落盘合法骨架（任何后续异常都不留残缺产物）
    r = contract.new_result(None, "input_error")
    contract.add_log(r, "skeleton", "写入初始结果骨架", "input_error")
    contract.dump(r, out_res)

    if args.phase == "skeleton":
        return 0

    # 第 2 步：发现输入
    disc = textproc.discover_inputs(args.input)
    case_obj = None
    case_errs: list[str] = []
    task_text: str | None = None
    task_err = None

    if disc["missing_dir"]:
        r = contract.new_result(None, "input_error")
        contract.add_log(r, "skeleton", "输入目录不存在", "input_error")
        r["uncertainty"].append("输入目录不存在，无法发现材料")
        contract.finalize(r, started, out_res)
        return 0

    if disc["case"]:
        case_obj, case_errs = textproc.read_json_tolerant(disc["case"])
        if case_errs:
            r.setdefault("errors", []).extend(case_errs)
    if disc["task"]:
        task_text, task_err = textproc.read_text(disc["task"])
        if task_err:
            r.setdefault("errors", []).append(f"task.md: {task_err}")

    case_id = resolve_case_id(case_obj)
    r["case_id"] = case_id or "unknown"
    if task_text:
        r["task_title"] = task_title_from(task_text)

    # 第 3 步：抽取证据
    evidence: list[dict] = []
    sources: list[dict] = []
    degradations: list[str] = []

    for mat in disc["materials"]:
        rel = textproc.relpath_to(args.input, mat)
        ext = os.path.splitext(mat)[1].lower()
        text = None
        err = None
        if ext in textproc.PDF_EXTS:
            text, err = textproc.pdf_to_text(mat)
            if err:
                degradations.append(f"{rel}: {err}")
        else:
            text, err = textproc.read_text(mat)
            if err:
                if text is None:
                    degradations.append(f"{rel}: {err}")
                    continue
                degradations.append(f"{rel}: {err}")
        if text is None:
            continue
        try:
            nbytes = os.path.getsize(mat)
        except OSError:
            nbytes = None
        sources.append(
            {
                "path": rel,
                "bytes": nbytes,
                "kind": "pdf" if ext in textproc.PDF_EXTS else "text",
                "note": err if err else None,
            }
        )
        facts = textproc.extract_facts(text, rel, rel, args.max_facts)
        evidence.extend(facts)

    # 定稿状态：诚实判定，不编造结论
    if evidence:
        status = "ok"
    elif disc["materials"]:
        status = "partial"
    else:
        status = "insufficient_evidence"

    # 把证据条目写入 evidence_map 并回填 id
    ev_ids = []
    for idx, e in enumerate(evidence, 1):
        eid = f"ev{idx:04d}"
        e["id"] = eid
        ev_ids.append(eid)

    r["evidence_map"] = evidence
    r["sources"] = sources
    r["degradations"] = list(dict.fromkeys(degradations))
    r["errors"] = list(dict.fromkeys(r.get("errors", [])))

    # 主产物
    ev_map_path = os.path.join(args.output, "evidence_map.json")
    facts_md_path = os.path.join(args.output, "extracted_facts.md")
    write_evidence_map(evidence, ev_map_path)
    write_facts_md(evidence, facts_md_path)
    r["artifacts"] = {
        "result": {"path": "result.json", "abs_path": out_res},
        "evidence_map": {"path": "evidence_map.json", "abs_path": ev_map_path},
        "extracted_facts": {"path": "extracted_facts.md", "abs_path": facts_md_path},
    }

    # 缺失与不确定：脚本只做确定性抽取，定性维度交给 Agent 补写
    r["uncertainty"].append(
        "三个评分维度的 claim 由 Agent 依据材料补写并挂 evidence；脚本不自动生成定性结论"
    )
    if not evidence:
        r["uncertainty"].append("未从材料抽取到含数值+单位的论断，核对材料是否为纯文本/已解析")
    if not case_id:
        r["uncertainty"].append("case_id 未在 case.json 中识别到，已置为 unknown")
    r["pending_human"] = [
        "真实使用/实际改善证据需人工或 Agent 依据材料确认；材料未提供则保持 pending_agent"
    ]

    contract.add_log(r, "discover", f"发现材料 {len(disc['materials'])} 份", status)
    contract.add_log(r, "extract", f"抽取证据 {len(evidence)} 条", status)
    contract.add_log(r, "finalize", "定稿 result.json 与主产物", status)

    contract.finalize(r, started, out_res)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="科研证据抽取 Skill 主入口")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument(
        "--phase",
        choices=("skeleton", "all"),
        default="all",
        help="执行阶段：skeleton 仅落盘骨架；all 完整执行",
    )
    ap.add_argument("--selfcheck", action="store_true", help="仅校验已有 result.json")
    ap.add_argument("--max-facts", type=int, default=500, help="每条材料最大事实数")
    args = ap.parse_args(argv)

    _mkdir(args.output)
    _mkdir(args.work)

    out_res = os.path.join(args.output, "result.json")

    if args.selfcheck:
        if not os.path.isfile(out_res):
            print("FAIL: result.json 不存在")
            return 1
        try:
            with open(out_res, encoding="utf-8") as f:
                r = json.load(f)
        except Exception as e:  # noqa: BLE001
            print(f"FAIL: result.json 无法解析: {e}")
            return 1
        errs = contract.validate(r)
        if errs:
            print("FAIL:", "; ".join(errs))
            return 1
        print("OK", r.get("status"), r.get("case_id"))
        return 0

    try:
        return build(args)
    except Exception as e:  # noqa: BLE001
        # 最坏情况也要留下最小合法产物
        try:
            r = contract.new_result(None, "input_error")
            contract.add_log(r, "crash", f"未捕获异常: {e}", "input_error")
            contract.dump(r, out_res)
        except Exception:  # noqa: BLE001
            pass
        print(f"ERROR: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
