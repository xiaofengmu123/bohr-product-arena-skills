# -*- coding: utf-8 -*-
"""科研协作 Skill：双人文献筛选合并与分歧解决 —— 单入口脚本。

用法：
    python -B scripts/main.py --input /input --output /app/output --work /app/work

设计要点：
1. 先落盘一版合法的 result.json 骨架，再做完整分析，任何中途异常都不留空产物；
2. 全部只依赖标准库；路径缺省为 /input、/app/output、/app/work；
3. 确定性：无随机数、所有集合按序输出，同一输入重复运行得到一致的分析结果。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import discover  # noqa: E402
import reconcile  # noqa: E402

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}

# 本题 challenge.json 无显式 output_contract（human_review_only）；以下字段为本
# Skill 自行约定并承诺始终回填的契约字段，按评分维度对应证据/结论。
CONTRACT_FIELDS = [
    "case_id", "status", "task", "scenario", "summary", "artifacts",
    "sources", "uncertainty", "change_log", "errors", "degradations",
    "runtime", "self_check",
]

ARTIFACT_FILES = {
    "merged_screening": "merged_screening.md",
    "disagreement_list": "disagreement_list.md",
    "evidence_map": "evidence_map.json",
}


def _write_json(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _load_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _skeleton_result(case_id: str) -> dict:
    return {
        "case_id": case_id or "unknown-case",
        "status": "partial",
        "task": "literature_screening_reconcile",
        "scenario": "双人文献筛选合并与分歧解决",
        "summary": {},
        "artifacts": {},
        "sources": [],
        "uncertainty": ["分析进行中：骨架已落盘，正在发现并解析输入材料"],
        "pending_human": [],
        "change_log": [{"step": "skeleton", "status": "partial",
                        "detail": "分析前先写入合法骨架，保证任何中断下仍有可读结果"}],
        "errors": [],
        "degradations": [],
        "runtime": {"seconds": 0.0},
    }


def _quick_case_id(input_dir: str) -> dict:
    """快速读取 case.json（若存在），用于骨架阶段，失败不致命。"""
    info = {"case_id": "", "output_contract": None}
    for name in ("case.json", "task.md"):
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        text, _ = discover.read_text_robust(p)
        if not text:
            continue
        if name.endswith(".json"):
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                for k in ("case_id", "challenge_id", "armiId", "benchmarkId", "id"):
                    if k in obj and obj[k] not in (None, ""):
                        info["case_id"] = str(obj[k]).strip()
                        break
                if isinstance(obj.get("output_contract"), dict):
                    info["output_contract"] = obj["output_contract"]
        else:
            import re
            m = re.search(r"(?:challenge_id|case_id)\s*[:：]\s*([A-Za-z0-9._-]+)", text)
            if m:
                info["case_id"] = m.group(1)
        if info["case_id"]:
            break
    return info


def _echo_contract(result: dict, contract) -> None:
    """若材料提供 output_contract，逐键回填（未知键不删除，缺值给 null）。"""
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in result:
                result[k] = v if v is not None else None


def _determine_status(disc, rows, members, fatal_error: bool) -> str:
    if fatal_error:
        return "input_error"
    if not disc.articles and not disc.records:
        return "insufficient_evidence"
    if disc.articles and not disc.records:
        return "partial"
    if disc.records and not disc.articles:
        return "partial"
    if len(members) < 2:
        return "partial"
    return "ok"


def _uncertainty_items(disc, members) -> list:
    items = []
    if not disc.articles:
        items.append("未发现文献清单（corpus），无法给出标题/摘要对照")
    if not disc.records:
        items.append("未发现任何筛选记录，无法合并分歧")
    elif len(members) < 2:
        items.append("仅发现 %d 名筛选者，缺少另一方记录，无法进行分歧合并" % len(members))
    return items


def _pending_human_items(summary) -> list:
    items = []
    if summary.get("discussion_needed"):
        items.append("需讨论文献的最终决定与理由待合作者填写（见 disagreement_list.md）")
    items.append("实际合作者使用证据（脱敏批注/修订记录/共同产物）需另附，本脚本不生成、不伪造")
    return items


def _self_check(outdir: str) -> dict:
    passed, failed = [], []

    def chk(cond, name):
        (passed if cond else failed).append(name)

    rpath = os.path.join(outdir, "result.json")
    chk(os.path.isfile(rpath), "result.json 存在")
    r = {}
    try:
        r = _load_json(rpath)
        chk(isinstance(r, dict), "result.json 为对象")
    except Exception as exc:
        chk(False, "result.json 为合法 JSON（%s）" % exc)
    chk(bool(r.get("case_id")), "case_id 非空")
    chk(r.get("status") in ALLOWED_STATUS, "status 取值合法")
    chk(isinstance(r.get("sources"), list), "sources 为列表")
    chk(isinstance(r.get("uncertainty"), list), "uncertainty 为列表")
    chk(isinstance(r.get("pending_human"), list), "pending_human 为列表")
    chk(isinstance(r.get("change_log"), list), "change_log 为列表")
    for key in ("merged_screening", "disagreement_list", "evidence_map"):
        p = os.path.join(outdir, ARTIFACT_FILES[key])
        chk(os.path.isfile(p) and os.path.getsize(p) > 0, "%s 存在且非空" % ARTIFACT_FILES[key])
    mp = os.path.join(outdir, "merged_screening.md")
    if os.path.isfile(mp):
        txt = open(mp, encoding="utf-8").read()
        chk("|" in txt and "文献编号" in txt, "merged_screening.md 含合并表格")
    ep = os.path.join(outdir, "evidence_map.json")
    if os.path.isfile(ep):
        try:
            ev = _load_json(ep)
            chk(isinstance(ev, dict) and isinstance(ev.get("articles"), list), "evidence_map.json 结构合法")
        except Exception:
            chk(False, "evidence_map.json 为合法 JSON")
    return {"ok": not failed, "passed": passed, "failed": failed}


def run(args) -> int:
    t0 = time.time()
    try:
        os.makedirs(args.output, exist_ok=True)
        os.makedirs(args.work, exist_ok=True)
    except OSError as exc:
        print("无法创建输出目录: %s" % exc, file=sys.stderr)
        return 1

    change_log = []
    errors: list = []
    degradations: list = []

    # 1) 骨架先行
    quick = _quick_case_id(args.input)
    result = _skeleton_result(quick.get("case_id"))
    _echo_contract(result, quick.get("output_contract"))
    _write_json(os.path.join(args.output, "result.json"), result)
    change_log.append({"step": "skeleton", "status": "partial",
                       "detail": "已落盘结果骨架，随后进入发现与解析"})

    # 2) 发现与解析
    disc = discover.discover(args.input)
    errors.extend(disc.errors)
    degradations.extend(disc.degradations)
    change_log.append({"step": "discover", "status": "done",
                       "detail": "扫描到 %d 篇文献、%d 份筛选记录、%d 个来源文件"
                                 % (len(disc.articles), len(disc.records), len(disc.sources))})

    # 3) 合并
    rows, members = reconcile.reconcile(disc.articles, disc.records)
    change_log.append({"step": "reconcile", "status": "done",
                       "detail": "按文献编号合并 %d 名筛选者的判定" % len(members)})

    # 4) 生成报告
    merged_md, discussion_md, summary, evidence = reconcile.build_reports(rows, members, disc.meta)
    try:
        _write_text(os.path.join(args.output, "merged_screening.md"), merged_md)
        _write_text(os.path.join(args.output, "disagreement_list.md"), discussion_md)
        _write_json(os.path.join(args.output, "evidence_map.json"), evidence)
    except OSError as exc:
        errors.append("写产物失败: %s" % exc)
        change_log.append({"step": "write_artifacts", "status": "failed", "detail": str(exc)})
    else:
        change_log.append({"step": "write_artifacts", "status": "done",
                           "detail": "已生成 merged_screening.md、disagreement_list.md、evidence_map.json"})

    # 5) 最终 result.json
    fatal = bool(disc.errors and not (disc.articles or disc.records))
    status = _determine_status(disc, rows, members, fatal)
    uncertainty = _uncertainty_items(disc, members)
    result = {
        "case_id": quick.get("case_id") or disc.meta.get("case_id") or "unknown-case",
        "status": status,
        "task": "literature_screening_reconcile",
        "scenario": "双人文献筛选合并与分歧解决",
        "summary": summary,
        "artifacts": dict(ARTIFACT_FILES),
        "sources": disc.sources,
        "uncertainty": uncertainty,
        "pending_human": _pending_human_items(summary),
        "change_log": change_log,
        "errors": errors,
        "degradations": degradations,
        "runtime": {
            "seconds": round(time.time() - t0, 3),
            "files_scanned": len(disc.sources),
            "articles": len(disc.articles),
            "screeners": len(members),
        },
    }
    _echo_contract(result, quick.get("output_contract"))
    _write_json(os.path.join(args.output, "result.json"), result)

    # 6) 自检并写回
    check = _self_check(args.output)
    try:
        final = _load_json(os.path.join(args.output, "result.json"))
    except Exception:
        final = result
    final["self_check"] = check
    _write_json(os.path.join(args.output, "result.json"), final)
    change_log.append({"step": "self_check", "status": "done",
                       "detail": "通过 %d 项，未通过 %d 项" % (len(check["passed"]), len(check["failed"]))})
    final["change_log"] = change_log
    _write_json(os.path.join(args.output, "result.json"), final)

    print("status=%s case_id=%s articles=%d screeners=%d self_check_ok=%s"
          % (status, final["case_id"], len(disc.articles), len(members), check["ok"]))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="双人文献筛选合并与分歧解决（标准库实现）")
    ap.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"),
                    help="输入目录（默认 /input）")
    ap.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"),
                    help="产物目录（默认 /app/output）")
    ap.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"),
                    help="工作目录（默认 /app/work）")
    ap.add_argument("--seed", type=int, default=42,
                    help="随机种子（保留，当前实现无随机性）")
    args = ap.parse_args()
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
