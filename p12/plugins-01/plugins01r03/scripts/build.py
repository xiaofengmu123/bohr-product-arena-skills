#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结果装配、产物脚手架与自检。

只依赖 Python 标准库。核心原则：先落盘一份合法的 partial 结果，
再做分析与增量改进；status 必须诚实，缺材料不编造。
"""
import datetime
import json
import os
import time

import evidence

RESULT_FILENAME = "result.json"
DESIGN_FILENAME = "plugin_design.md"
EVIDENCE_FILENAME = "evidence_map.json"

# 默认输出契约字段（题目未显式给 output_contract 时使用）。
# 四个字段对应交付要求：插件文件 / 脱敏样例 / 实际产物 / 使用说明。
DEFAULT_CONTRACT_FIELDS = ("plugin_files", "sample_artifact", "actual_result", "readme")

# 自检时用于判定"是否仍待人工填写"的占位标记
PLACEHOLDER_MARKERS = ("TODO", "待补充", "待填", "NEEDS_REVIEW", "FILL_ME", "{{")

# 评分维度（人工评审 rubric），evidence_map 与结果按此组织
SCORING_DIMENSIONS = (
    "research_problem",        # 真实困难
    "development_rationale",   # 开发理由
    "new_capability",          # 新增能力
    "reliability",             # 结果可靠
    "actual_use",              # 实际使用
    "actual_improvement",      # 实际改善
)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _get(case, *keys):
    if not isinstance(case, dict):
        return None
    for key in keys:
        value = case.get(key)
        if value is not None:
            return value
    return None


def contract_fields(case):
    """题目显式 output_contract 优先；否则使用默认字段。"""
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        fields = list(case["output_contract"].keys())
        if fields:
            return fields
    return list(DEFAULT_CONTRACT_FIELDS)


def _extract_title(task_text):
    if not task_text:
        return None
    for line in task_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# ") and not stripped.startswith("# 题目说明"):
            return stripped[2:].strip()
    return None


def _build_skeleton(inv, case_id, challenge_id, title, fields):
    result = {
        "case_id": case_id,
        "status": "partial",
    }
    for field in fields:
        result[field] = None
    result.update({
        "challenge_id": challenge_id,
        "title": title,
        "sources": [],
        "uncertainty": [],
        "change_log": [{
            "time": now_iso(),
            "action": "skeleton_written",
            "reason": "先落盘合法 partial 骨架，后续仅增量改进",
        }],
        "errors": list(inv["errors"]),
        "degradations": list(inv["degradations"]),
        "pending_human": [],
        "evaluation": {dim: {"summary": None, "evidence": []} for dim in SCORING_DIMENSIONS},
        "runtime": {"start": now_iso(), "end": None, "elapsed_seconds": None},
    })
    return result


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def bootstrap(input_dir, output_dir, work_dir):
    """第 1 步：发现输入并立即写 result.json 骨架。"""
    started = time.time()
    inv = evidence.discover_inputs(input_dir)
    case = inv["case"]
    task = inv["task"]
    fields = contract_fields(case)
    case_id = evidence.stable_case_id(case, input_dir)
    challenge_id = _get(case, "challenge_id", "challengeId", "id")
    title = _get(case, "title", "title_zh") or _extract_title(task) or "未命名科研案例"

    result = _build_skeleton(inv, case_id, challenge_id, title, fields)

    if not inv["exists"]:
        result["status"] = "input_error"
    elif case is None and task is None and not inv["materials"]:
        result["status"] = "insufficient_evidence"
        result["pending_human"].append("输入目录为空或缺少 case.json / task.md / 材料")

    result_path = os.path.join(output_dir, RESULT_FILENAME)
    try:
        write_json(result_path, result)
    except Exception as exc:
        # 写盘失败也要尽力留下最小合法产物，不让进程崩溃
        minimal = {"case_id": case_id, "status": "input_error",
                   "errors": ["write result failed: {}".format(exc)]}
        try:
            write_json(result_path, minimal)
        except Exception:
            pass
        print("bootstrap: write failed -> {}".format(exc))
        return 1, "bootstrap failed to write skeleton"
    elapsed = time.time() - started
    return 0, "bootstrap ok case_id={} status={} ({:.2f}s)".format(
        case_id, result["status"], elapsed)


def _scaffold_design(inv, case_id, title, items):
    """生成 plugin_design.md 脚手架：事实段自动填，推理段留给 Agent。"""
    case = inv["case"]
    task = inv["task"] or ""
    lines = []
    lines.append("# 科研插件设计：{}".format(title))
    lines.append("")
    lines.append("## 0. 案例标识")
    lines.append("")
    lines.append("- case_id: `{}`".format(case_id))
    lines.append("- challenge_id: {}".format(_get(case, "challenge_id", "challengeId") or "not_reported"))
    lines.append("- 材料清单：{}".format(
        ", ".join(m["rel"] for m in inv["materials"]) or "无材料"))
    lines.append("")
    lines.append("## 1. 真实困难（research_problem）")
    lines.append("")
    lines.append("TODO：一句话说明研究者正在研究什么、原做法卡在哪一步、对后续研究有何影响。")
    lines.append("")
    lines.append("## 2. 开发理由（development_rationale）")
    lines.append("")
    lines.append("TODO：结合原做法，说明哪一步值得改进、为什么选择该插件形式。")
    lines.append("")
    lines.append("## 3. 插件设计（new_capability）")
    lines.append("")
    lines.append("- 插件形式：TODO")
    lines.append("- 输入契约：TODO（运行时输入位置、格式）")
    lines.append("- 输出契约：TODO（产物路径与字段）")
    lines.append("- 关键步骤：TODO（分步骤、每步输入输出）")
    lines.append("")
    lines.append("## 4. 可靠性设计（reliability）")
    lines.append("")
    lines.append("- 每个关键结论/数值回指材料片段（locator + quote）；冲突信息并列标注 source_conflict。")
    lines.append("- 不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。")
    lines.append("- TODO：给出换一份适用材料仍能完成任务的证据。")
    lines.append("")
    lines.append("## 5. 实际使用与收益（actual_use / actual_improvement）")
    lines.append("")
    lines.append("- 实际使用：TODO")
    lines.append("- 实际改善：TODO（质量提高 / 错误或工作量减少，计入复核成本）")
    lines.append("")
    lines.append("## 6. 证据摘录（自动生成，可核对）")
    lines.append("")
    if not items:
        lines.append("_无材料，未能抽取证据。_")
    for item in items:
        lines.append("- `{}` — {}".format(item["locator"], item["quote"]))
    lines.append("")
    return "\n".join(lines)


def _build_evidence_map(items):
    mapping = {dim: [] for dim in SCORING_DIMENSIONS}
    for item in items:
        # 无法自动判断维度：先归入 reliability 作证据池，Agent 复核后归位
        mapping["reliability"].append(item)
    return {"note": "证据池按 reliability 暂存；Agent 复核后把每项归入对应维度。",
            "evidence": mapping, "count": len(items)}


def _has_placeholders(text):
    if not text:
        return True
    return any(marker in text for marker in PLACEHOLDER_MARKERS)


def run(input_dir, output_dir, work_dir):
    """完整确定性流水线：骨架 -> 证据抽取 -> 脚手架 -> 自检。"""
    t0 = time.time()
    bootstrap(input_dir, output_dir, work_dir)

    inv = evidence.discover_inputs(input_dir)
    case = inv["case"]
    task = inv["task"]
    fields = contract_fields(case)
    case_id = evidence.stable_case_id(case, input_dir)
    challenge_id = _get(case, "challenge_id", "challengeId", "id")
    title = _get(case, "title", "title_zh") or _extract_title(task) or "未命名科研案例"

    items = evidence.extract_evidence(inv)

    design_path = os.path.join(output_dir, DESIGN_FILENAME)
    evidence_path = os.path.join(output_dir, EVIDENCE_FILENAME)
    design_text = _scaffold_design(inv, case_id, title, items)
    with open(design_path, "w", encoding="utf-8") as handle:
        handle.write(design_text)
    write_json(evidence_path, _build_evidence_map(items))

    # 组装最终 result（status 由占位符检查决定，默认 partial）
    result = _build_skeleton(inv, case_id, challenge_id, title, fields)
    result["sources"] = items
    result["uncertainty"].append(
        "自动抽取的段落仅做证据池；维度归属与结论强度需 Agent 复核后写入")
    result["plugin_files"] = [DESIGN_FILENAME, EVIDENCE_FILENAME]
    result["readme"] = None
    result["evaluation"]["reliability"]["evidence"] = items
    result["change_log"].append({
        "time": now_iso(),
        "action": "scaffold_built",
        "reason": "生成 plugin_design.md 与 evidence_map.json，推理段留待填充",
    })

    if not inv["exists"]:
        result["status"] = "input_error"
    elif case is None and task is None and not inv["materials"]:
        result["status"] = "insufficient_evidence"
    elif _has_placeholders(design_text):
        result["status"] = "partial"
        result["pending_human"].append("plugin_design.md 仍有 TODO，需填充推理段后 finalize")
    else:
        result["status"] = "ok"

    result["runtime"]["end"] = now_iso()
    result["runtime"]["elapsed_seconds"] = round(time.time() - t0, 3)
    write_json(os.path.join(output_dir, RESULT_FILENAME), result)
    return 0, "run done status={} evidence={} ({:.2f}s)".format(
        result["status"], len(items), result["runtime"]["elapsed_seconds"])


def check(output_dir):
    """自检：产物存在、JSON 合法、字段齐全、占位符残留情况。"""
    problems = []
    result_path = os.path.join(output_dir, RESULT_FILENAME)
    design_path = os.path.join(output_dir, DESIGN_FILENAME)
    evidence_path = os.path.join(output_dir, EVIDENCE_FILENAME)

    if not os.path.isfile(result_path):
        problems.append("missing {}".format(RESULT_FILENAME))
        return 1, "check failed: " + "; ".join(problems)

    try:
        with open(result_path, "r", encoding="utf-8") as handle:
            result = json.load(handle)
    except Exception as exc:
        problems.append("result.json not valid: {}".format(exc))
        return 1, "check failed: " + "; ".join(problems)

    for field in ("case_id", "status"):
        if not result.get(field):
            problems.append("missing field {}".format(field))

    for field in ("sources", "uncertainty", "change_log"):
        if not isinstance(result.get(field), list):
            problems.append("field {} should be a list".format(field))

    if not os.path.isfile(design_path):
        problems.append("missing {}".format(DESIGN_FILENAME))
    if not os.path.isfile(evidence_path):
        problems.append("missing {}".format(EVIDENCE_FILENAME))

    if problems:
        return 1, "check issues: " + "; ".join(problems)

    # 占位符残留是合法的中间态（status 应为 partial）；仅当 status 与内容矛盾时报错
    design_text = ""
    if os.path.isfile(design_path):
        with open(design_path, "r", encoding="utf-8") as handle:
            design_text = handle.read()
    notes = []
    if _has_placeholders(design_text):
        notes.append("placeholders remain (partial)")
    elif result.get("status") == "partial":
        notes.append("no placeholders but status=partial; consider finalize")
    if result.get("status") == "ok" and _has_placeholders(design_text):
        return 1, "check issues: status=ok but placeholders remain"
    suffix = " [" + "; ".join(notes) + "]" if notes else ""
    return 0, "check ok status={}{}".format(result.get("status"), suffix)


def finalize(output_dir):
    """末步：按产物实际内容重新定 status，不依赖 Agent 声称。"""
    result_path = os.path.join(output_dir, RESULT_FILENAME)
    design_path = os.path.join(output_dir, DESIGN_FILENAME)
    if not os.path.isfile(result_path):
        return 1, "finalize: missing result.json"
    with open(result_path, "r", encoding="utf-8") as handle:
        result = json.load(handle)

    design_text = ""
    if os.path.isfile(design_path):
        with open(design_path, "r", encoding="utf-8") as handle:
            design_text = handle.read()

    prev = result.get("status")
    if result.get("status") == "input_error":
        new_status = "input_error"
    elif result.get("status") == "insufficient_evidence":
        new_status = "insufficient_evidence"
    elif _has_placeholders(design_text):
        new_status = "partial"
    else:
        new_status = "ok"

    result["status"] = new_status
    result["change_log"].append({
        "time": now_iso(),
        "action": "finalize",
        "reason": "按产物实际内容重新定级 {} -> {}".format(prev, new_status),
    })
    result["runtime"]["end"] = now_iso()
    write_json(result_path, result)
    return 0, "finalize ok {} -> {}".format(prev, new_status)
