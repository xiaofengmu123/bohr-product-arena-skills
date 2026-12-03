# -*- coding: utf-8 -*-
"""main.py — 个人科研插件 Skill 的主入口（仅 Python 标准库）。

模式：
  scaffold  先落盘一版合法的 result.json 骨架（status=partial），保证中途异常不丢产物
  extract   抽取材料中的段落级候选证据，写 /app/work/evidence_candidates.json
  finalize  合并 Agent 手写的草稿 + 证据校验，产出最终 /app/output 产物与 result.json
  verify    自检：重新读取 result.json，按评分维度逐条检查，输出 PASS/FAIL
  full      = scaffold + extract + finalize（确定性最小运行；草稿缺省时如实标 partial）

调用约定：路径参数可省略，缺省 /input、/app/output、/app/work；仅用相对路径引用脚本。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import common as C

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

SCORING_DIMENSIONS = [
    ("real_difficulty", "真实困难：原始材料能说明研究什么、卡在哪里、对后续研究的影响"),
    ("dev_rationale", "开发理由：说明哪一步值得改进、所选形式为何适合"),
    ("new_capability", "新增能力：能在 DSH 中完成的、可核对的具体科研操作"),
    ("reliability", "结果可靠：结果能回到原材料或独立参照核对，换材料仍可复现"),
    ("real_usage", "实际使用：有材料说明产物已用于自己研究的哪一步"),
    ("real_improvement", "实际改善：与原做法相比，可核实的质量/错误/工作量改善"),
]

DEFAULT_CONTRACT = {
    "deliverables": None,
    "evidence_map": None,
    "self_assessment": None,
}


def now_epoch() -> float:
    return time.time()


def _fresh_scoring():
    return {key: {"claim": None, "evidence_locators": [], "confidence": None, "status": "pending"}
            for key, _desc in SCORING_DIMENSIONS}


def parse_args(argv):
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="个人科研插件：材料发现 -> 证据抽取 -> 契约化产物与自检（仅标准库）",
    )
    ap.add_argument("--input", default=C.DEFAULT_INPUT, help="输入目录（默认 /input）")
    ap.add_argument("--output", default=C.DEFAULT_OUTPUT, help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default=C.DEFAULT_WORK, help="工作目录（默认 /app/work）")
    ap.add_argument("--mode", default="full",
                    choices=["scaffold", "extract", "finalize", "verify", "full"],
                    help="运行模式（默认 full）")
    ap.add_argument("--seed", type=int, default=20261204, help="确定性种子（保留，当前无需随机）")
    return ap.parse_args(argv)


# --------------------------------------------------------------------------- #
# 模式：scaffold —— 立即落盘合法骨架
# --------------------------------------------------------------------------- #
def mode_scaffold(input_dir, output_dir, work_dir):
    started = now_epoch()
    C.ensure_dir(output_dir)
    C.ensure_dir(work_dir)
    case_obj, task_text, meta, errors, degradations = C.load_case_and_task(input_dir)

    status = "partial"
    if not os.path.isdir(input_dir):
        status = "input_error"
    elif not case_obj and not task_text:
        status = "insufficient_evidence"

    contract = meta["contract"] if meta["contract"] else DEFAULT_CONTRACT
    result = {
        "case_id": meta["case_id"],
        "status": status,
    }
    # 回填契约键：缺值给 None/[]，不改名、不删未知键（此处契约为空时用默认键）。
    for key, default in contract.items():
        result.setdefault(key, _contract_default(key, default))

    result.setdefault("challenge_id", meta["challenge_id"])
    result.setdefault("task_title", meta["title"])
    result.setdefault("task_summary", None)
    result.setdefault("artifacts", {})
    result.setdefault("scoring", _fresh_scoring())
    result.setdefault("sources", [])
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("change_log", [{
        "at": C.utcnow_iso(),
        "step": "scaffold",
        "note": "先落盘合法骨架；后续步骤只做增量改进",
    }])
    result.setdefault("errors", list(errors))
    result.setdefault("degradations", list(degradations))
    result.setdefault("limitations", [])
    result.setdefault("runtime", {
        "started_at": C.utcnow_iso(),
        "elapsed_seconds": round(now_epoch() - started, 2),
    })

    # 同步任务元信息到工作目录，供后续 finalize 使用
    C.dump_json(os.path.join(work_dir, "meta.json"), {
        "case_id": meta["case_id"],
        "challenge_id": meta["challenge_id"],
        "title": meta["title"],
        "has_contract": meta["has_contract"],
        "contract": meta["contract"],
        "case_path": meta["case_path"],
        "task_path": meta["task_path"],
        "input_errors": list(errors),
        "input_degradations": list(degradations),
    })
    C.dump_json(os.path.join(output_dir, "result.json"), result)
    return result, errors, degradations


def _contract_default(key, default):
    # 契约键先回填为空值；最终值由 finalize 阶段填入（缺值给 null/[]，不改名、不删键）。
    return None


# --------------------------------------------------------------------------- #
# 模式：extract —— 抽取候选证据
# --------------------------------------------------------------------------- #
def mode_extract(input_dir, work_dir):
    C.ensure_dir(work_dir)
    candidates, errors, degradations = C.extract_evidence_candidates(input_dir, work_dir)
    summary = {
        "generated_at": C.utcnow_iso(),
        "candidate_count": len(candidates),
        "note": "候选证据为段落级逐字片段，最终证据需由 Agent 按相关性选取并回填 locator/quote",
    }
    C.dump_json(os.path.join(work_dir, "extract_summary.json"), summary)
    return summary, errors, degradations


# --------------------------------------------------------------------------- #
# 模式：finalize —— 合并草稿、校验证据、写最终产物
# --------------------------------------------------------------------------- #
def _load_draft(work_dir, name):
    p = os.path.join(work_dir, name)
    if not os.path.isfile(p):
        return None
    text, err, _enc, deg = C.read_text(p)
    if err:
        return {"_error": err}
    return {"text": text, "_degraded": deg}


def _validate_evidence(evidence, source_texts):
    """校验 evidence_map 中每条的 quote 能逐字回源；返回 (verified, issues)。"""
    issues = []
    for idx, ev in enumerate(evidence):
        if not isinstance(ev, dict):
            issues.append("evidence[%d]_not_object" % idx)
            continue
        loc = ev.get("locator")
        quote = ev.get("quote")
        if not loc or not quote:
            issues.append("evidence[%d]_missing_locator_or_quote" % idx)
            ev["verified"] = False
            continue
        path, _start, _end = C.parse_locator(loc)
        src = source_texts.get(path) or source_texts.get(loc)
        if src is None:
            ev["verified"] = False
            issues.append("evidence[%d]_source_not_found:%s" % (idx, loc))
        elif C.verify_quote(src, quote):
            ev["verified"] = True
        else:
            ev["verified"] = False
            issues.append("evidence[%d]_quote_not_verbatim:%s" % (idx, loc))
    return evidence, issues


def mode_finalize(input_dir, output_dir, work_dir):
    started = now_epoch()
    C.ensure_dir(output_dir)
    C.ensure_dir(work_dir)

    # 1) 读骨架与任务元信息（若直接 finalize，则先 scaffold 一次）
    meta_file = os.path.join(work_dir, "meta.json")
    if not os.path.isfile(meta_file):
        mode_scaffold(input_dir, output_dir, work_dir)
    meta, meta_err = C.load_json_loose(meta_file)
    if meta is None or not isinstance(meta, dict):
        meta = {}
    result_path = os.path.join(output_dir, "result.json")
    result, rerr = C.load_json_loose(result_path)
    if result is None or not isinstance(result, dict):
        result = {"case_id": meta.get("case_id")}

    errors = list(meta.get("input_errors") or [])
    degradations = list(meta.get("input_degradations") or [])
    if meta_err:
        errors.append("meta_read:%s" % meta_err)
    if rerr:
        errors.append("result_read:%s" % rerr)

    case_id = result.get("case_id") or meta.get("case_id")
    result["case_id"] = case_id

    # 2) 证据候选（若未抽取则补抽）
    candidates_file = os.path.join(work_dir, "evidence_candidates.json")
    if not os.path.isfile(candidates_file):
        mode_extract(input_dir, work_dir)
    candidates_obj, cerr = C.load_json_loose(candidates_file)
    candidates = (candidates_obj or {}).get("candidates", []) if isinstance(candidates_obj, dict) else []
    if cerr:
        degradations.append("candidates_read:%s" % cerr)

    source_texts = C.load_source_texts(input_dir)

    # 3) 读取 Agent 手写草稿
    proposal = _load_draft(work_dir, "proposal.md")
    self_assessment = _load_draft(work_dir, "self_assessment.md")
    evidence_map = C.load_work_json(work_dir, "evidence_map.json")
    scoring_draft = C.load_work_json(work_dir, "scoring.json")

    evidence_list = []
    conflicts = []
    if isinstance(evidence_map, dict) and isinstance(evidence_map.get("evidence"), list):
        evidence_list = evidence_map["evidence"]
    if isinstance(evidence_map, dict) and isinstance(evidence_map.get("conflicts"), list):
        conflicts = evidence_map["conflicts"]

    evidence_list, ev_issues = _validate_evidence(evidence_list, source_texts)
    degradations.extend(ev_issues)
    if conflicts:
        degradations.append("source_conflict_flagged:%d" % len(conflicts))

    # 4) 写主产物（真实写盘；草稿缺省时写诚实的占位，不编造结论）
    artifacts = {}
    if proposal is not None and proposal.get("_error") is None:
        C.write_text(os.path.join(output_dir, "proposal.md"), proposal["text"])
        artifacts["proposal"] = "proposal.md"
    else:
        artifacts["proposal"] = _write_placeholder_proposal(output_dir, meta, candidates)
        degradations.append("proposal_draft_missing_or_unreadable")

    if self_assessment is not None and self_assessment.get("_error") is None:
        C.write_text(os.path.join(output_dir, "self_assessment.md"), self_assessment["text"])
        artifacts["self_assessment"] = "self_assessment.md"
    else:
        artifacts["self_assessment"] = _write_placeholder_assessment(output_dir, result.get("scoring"))
        degradations.append("self_assessment_draft_missing_or_unreadable")

    C.dump_json(os.path.join(output_dir, "evidence_map.json"), {
        "evidence": evidence_list,
        "conflicts": conflicts,
        "candidate_count": len(candidates),
    })
    artifacts["evidence_map"] = "evidence_map.json"

    # 5) 汇总 result.json
    scoring = result.get("scoring") or _fresh_scoring()
    if isinstance(scoring_draft, dict):
        for key in scoring:
            if key in scoring_draft and isinstance(scoring_draft[key], dict):
                scoring[key].update(scoring_draft[key])
    result["scoring"] = scoring

    result["artifacts"] = artifacts
    # 回填契约键的实际值（若契约缺失这些键，也不会新增错误字段）
    result["deliverables"] = sorted(artifacts.values())
    result["evidence_map"] = artifacts.get("evidence_map")
    result["self_assessment"] = artifacts.get("self_assessment")
    result["sources"] = _build_sources(meta, source_texts, candidates)
    result["errors"] = errors
    result["degradations"] = degradations
    result["uncertainty"] = _build_uncertainty(evidence_list, conflicts, ev_issues)
    result["pending_human"] = _build_pending(proposal, self_assessment, evidence_list)
    result["limitations"] = result.get("limitations") or []
    result["change_log"] = (result.get("change_log") or []) + [{
        "at": C.utcnow_iso(),
        "step": "finalize",
        "note": "草稿合并 + 证据逐字校验完成",
    }]
    runtime = result.get("runtime") or {}
    runtime["finished_at"] = C.utcnow_iso()
    runtime["elapsed_seconds"] = round(now_epoch() - started, 2)
    result["runtime"] = runtime

    # 6) 状态判定（诚实）
    result["status"] = _decide_status(result, proposal, self_assessment, evidence_list,
                                      source_texts, errors)
    C.dump_json(result_path, result)
    return result, errors, degradations


def _decide_status(result, proposal, self_assessment, evidence_list, source_texts, errors):
    if any("input_dir_missing" in (e or "") or "listdir_failed" in (e or "") for e in errors):
        return "input_error"
    if not source_texts and not evidence_list and (proposal is None or self_assessment is None):
        return "insufficient_evidence"
    has_proposal = proposal is not None and proposal.get("_error") is None
    has_assessment = self_assessment is not None and self_assessment.get("_error") is None
    all_verified = bool(evidence_list) and all(bool(e.get("verified")) for e in evidence_list)
    if has_proposal and has_assessment and all_verified and not errors:
        return "ok"
    return "partial"


def _build_sources(meta, source_texts, candidates):
    by_src = {}
    for c in candidates:
        by_src.setdefault(c["source"], 0)
        by_src[c["source"]] += 1
    out = []
    for rel in sorted(source_texts):
        out.append({"source": rel, "blocks": by_src.get(rel, 0)})
    return out


def _build_uncertainty(evidence_list, conflicts, ev_issues):
    unc = []
    unverified = [e.get("locator") for e in evidence_list if not e.get("verified")]
    if unverified:
        unc.append("未通过逐字校验的证据定位器: %s" % ", ".join(map(str, unverified)))
    if conflicts:
        unc.append("存在 source_conflict（同一指标多来源不一致），已如实并列记录: %d 处" % len(conflicts))
    if ev_issues:
        unc.append("证据校验问题: %s" % "; ".join(ev_issues[:5]))
    return unc


def _build_pending(proposal, self_assessment, evidence_list):
    pending = []
    if proposal is None or proposal.get("_error") is not None:
        pending.append("proposal 主稿尚未由 Agent 撰写，需人工/后续模型补充")
    if self_assessment is None or self_assessment.get("_error") is not None:
        pending.append("self_assessment 自评尚未由 Agent 撰写，需补充")
    if not evidence_list:
        pending.append("evidence_map 尚未填写关键证据（可从 evidence_candidates 中选取）")
    return pending


def _write_placeholder_proposal(output_dir, meta, candidates):
    lines = [
        "# 插件方案（占位，待补充）",
        "",
        "> 本文件为确定性脚手架产物，非最终内容。请勿当作结论使用。",
        "",
        "- case_id: %s" % (meta.get("case_id") or "unknown"),
        "- 任务：%s" % (meta.get("title") or "（未知，见 /input/task.md）"),
        "- 候选证据块数量：%d" % len(candidates),
        "",
        "## 现状",
        "尚未完成主稿撰写。请依据 /input 材料补齐：真实困难、开发理由、",
        "新增能力、结果可靠、实际使用、实际改善六项，并将每项结论回指到证据。",
    ]
    p = os.path.join(output_dir, "proposal.md")
    C.write_text(p, "\n".join(lines) + "\n")
    return "proposal.md"


def _write_placeholder_assessment(output_dir, scoring):
    lines = [
        "# 自评（占位，待补充）",
        "",
        "> 确定性脚手架产物；各维度未评估时为 pending，禁止编造分数。",
        "",
        "| 维度 | 状态 | 依据 |",
        "| --- | --- | --- |",
    ]
    for key, desc in SCORING_DIMENSIONS:
        state = (scoring or {}).get(key, {}) or {}
        lines.append("| %s | %s | %s |" % (key, state.get("status", "pending"), desc[:40]))
    p = os.path.join(output_dir, "self_assessment.md")
    C.write_text(p, "\n".join(lines) + "\n")
    return "self_assessment.md"


# --------------------------------------------------------------------------- #
# 模式：verify —— 自检
# --------------------------------------------------------------------------- #
def mode_verify(input_dir, output_dir, work_dir):
    result_path = os.path.join(output_dir, "result.json")
    checks = []
    ok_all = True

    def check(name, cond, detail=""):
        nonlocal ok_all
        passed = bool(cond)
        if not passed:
            ok_all = False
        checks.append({"check": name, "pass": passed, "detail": detail})
        print("[%s] %s %s" % ("PASS" if passed else "FAIL", name, detail))

    exists = os.path.isfile(result_path)
    check("result.json 存在", exists, result_path)
    result = None
    if exists:
        result, err = C.load_json_loose(result_path)
        check("result.json 是合法 JSON", result is not None, str(err) if err else "")
    if isinstance(result, dict):
        check("case_id 非空", bool(result.get("case_id")), str(result.get("case_id")))
        check("status 合法", result.get("status") in STATUSES, str(result.get("status")))
        for key in ("sources", "uncertainty", "change_log"):
            check("含字段 %s" % key, key in result)
        artifacts = result.get("artifacts") or {}
        check("含主产物路径", isinstance(artifacts, dict) and len(artifacts) > 0)
        for name in ("proposal", "evidence_map", "self_assessment"):
            rel = artifacts.get(name)
            if rel:
                check("产物 %s 存在" % rel, os.path.isfile(os.path.join(output_dir, rel)))
        # 契约回填
        meta_file = os.path.join(work_dir, "meta.json")
        meta = C.load_json_loose(meta_file)[0] if os.path.isfile(meta_file) else None
        contract = (meta or {}).get("contract") or DEFAULT_CONTRACT
        missing_contract = [k for k in contract if k not in result]
        check("output_contract 字段全部回填", not missing_contract,
              "缺失: %s" % ",".join(missing_contract) if missing_contract else "")
        scoring = result.get("scoring") or {}
        check("六维评分维度齐全", set(k for k, _ in SCORING_DIMENSIONS).issubset(scoring.keys()),
              ",".join(sorted(scoring.keys())))

    summary = {
        "checked_at": C.utcnow_iso(),
        "checks": checks,
        "all_pass": ok_all,
    }
    C.dump_json(os.path.join(output_dir, "verify_report.json"), summary)
    print("self-check: %s" % ("PASS" if ok_all else "FAIL"))
    return 0 if ok_all else 1


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main(argv):
    args = parse_args(argv)
    input_dir = os.path.abspath(args.input)
    output_dir = os.path.abspath(args.output)
    work_dir = os.path.abspath(args.work)

    if args.mode in ("scaffold", "full"):
        result, _e, _d = mode_scaffold(input_dir, output_dir, work_dir)
        if args.mode == "scaffold":
            print("scaffold ok; status=%s; case_id=%s" % (result["status"], result["case_id"]))
            return 0

    if args.mode in ("extract", "full"):
        summary, _e, _d = mode_extract(input_dir, work_dir)
        if args.mode == "extract":
            print("extract ok; candidates=%d" % summary["candidate_count"])
            return 0

    if args.mode in ("finalize", "full"):
        result, _e, _d = mode_finalize(input_dir, output_dir, work_dir)
        if args.mode == "finalize" or args.mode == "full":
            print("finalize ok; status=%s; case_id=%s" % (result["status"], result["case_id"]))
            return 0

    if args.mode == "verify":
        return mode_verify(input_dir, output_dir, work_dir)

    print("unknown mode: %s" % args.mode, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
