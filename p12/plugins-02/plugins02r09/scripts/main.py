#!/usr/bin/env python3
"""科研协作插件题目的主入口（仅标准库）。

用法：
  python3 -B scripts/main.py --help
  python3 -B scripts/main.py [--input /input --output /app/output --work /app/work]
  python3 -B scripts/main.py --skeleton     # 只做发现 + 骨架 result.json（前 3 分钟保证）
  python3 -B scripts/main.py --refresh      # 增量刷新 result.json 的交付物/change_log（不重算）

行为保证：
- 即使 /input 为空、case.json 坏掉，也退出码 0 并写出合法 result.json（insufficient_evidence / input_error）
- 分析结论确定性；change_log / runtime 反映本次运行实际时间
"""

import argparse
import json
import os
import sys
import time

import common
import reconcile

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

# 本题 challenge.json 未定义 output_contract，采用如下默认契约（与评分维度对齐）。
DEFAULT_CONTRACT = {
    "case_id": "案例标识",
    "status": "ok | partial | insufficient_evidence | input_error",
    "scenario": "识别出的协作场景",
    "problem": "科研问题与插件价值（真实困难、开发理由）",
    "plugin": "插件解决问题的能力（新增能力、结果可靠）",
    "usage": "真实使用与科研收益（实际使用、实际改善）",
    "deliverables": "产出的文件路径列表",
    "evidence_map": "每个关键结论 -> locator + 逐字 quote",
    "sources": "读取到的输入材料来源",
    "uncertainty": "证据不足/不确定项",
    "change_log": "运行过程中的动作记录",
    "errors": "错误列表",
    "degradations": "降级处理列表",
    "pending_human": "需要人工确认的缺口",
    "runtime": "时间与请求预算记录",
}


def build_parser():
    p = argparse.ArgumentParser(description="科研协作插件：发现材料、对账合并、产出插件与 result.json")
    p.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 /input）")
    p.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录（默认 /app/output）")
    p.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 /app/work）")
    p.add_argument("--skeleton", action="store_true", help="只写骨架 result.json")
    p.add_argument("--refresh", action="store_true", help="刷新 result.json 元数据，不重算分析")
    p.add_argument("--scenario", default=None,
                   help="强制场景：literature_screening | figure_tracking | generic_records")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    started = time.time()
    common.ensure_dir(args.output)
    common.ensure_dir(args.work)

    if args.refresh:
        return _refresh(args)

    loaded = common.load_input(args.input)
    case_id = loaded["case_id"]
    status = _initial_status(loaded)

    # 1) 先落盘一版骨架，任何后续异常都不留空产物
    skeleton = _skeleton_result(case_id, loaded)
    common.write_json(os.path.join(args.output, "result.json"), skeleton)
    _log(skeleton, "skeleton", "result.json 骨架已落盘")

    if args.skeleton:
        print("skeleton written:", os.path.join(args.output, "result.json"))
        return 0

    # 2) 场景识别 + 对账
    scenario = args.scenario or reconcile.detect_scenario(loaded)[0]
    try:
        rec = _run_scenario(scenario, loaded)
    except Exception as exc:  # noqa: BLE001
        skeleton["status"] = "input_error"
        skeleton["errors"].append({"item": "pipeline", "detail": str(exc)})
        common.write_json(os.path.join(args.output, "result.json"), skeleton)
        print("error written;", exc, file=sys.stderr)
        return 0

    # 3) 生成交付物（报告 / 插件 / README / 证据 / 合并产物）
    deliverables = _generate_deliverables(args, loaded, scenario, rec)

    # 4) 汇总最终 result.json
    result = _final_result(case_id, loaded, scenario, rec, deliverables, skeleton,
                           started, args)
    common.write_json(os.path.join(args.output, "result.json"), result)
    print("done:", os.path.join(args.output, "result.json"), "status=", result["status"])
    return 0


# ---------------------------------------------------------------- 状态
def _case_parse_failed(loaded):
    case = loaded.get("case")
    if isinstance(case, dict) and case.get("_error"):
        return True
    return any(d.get("issue", "").startswith("bad_json") for d in loaded.get("degradations", []))


def _initial_status(loaded):
    if _case_parse_failed(loaded):
        return "input_error"
    if not loaded.get("case") and not loaded.get("task"):
        return "insufficient_evidence"
    return "partial"


def _run_scenario(scenario, loaded):
    case = loaded.get("case") or {}
    if scenario == "literature_screening":
        return {"scenario": scenario, "screening": reconcile.reconcile_screening(case, loaded["materials"])}
    if scenario == "figure_tracking":
        return {"scenario": scenario, "figures": reconcile.reconcile_figures(case, loaded["materials"])}
    return {"scenario": "generic_records", "generic": reconcile.reconcile_generic(case)}


# ---------------------------------------------------------------- result.json
def _skeleton_result(case_id, loaded):
    return {
        "case_id": case_id,
        "status": _initial_status(loaded),
        "scenario": None,
        "problem": {"real_difficulty": "not_reported", "development_rationale": "not_reported"},
        "plugin": {"new_capability": "not_reported", "reliability": "not_reported"},
        "usage": {"actual_use": "not_reported", "actual_improvement": "not_reported"},
        "deliverables": [],
        "evidence_map": [],
        "sources": [{"path": m["rel"], "role": m["kind"]} for m in loaded["materials"]],
        "uncertainty": [],
        "change_log": [],
        "errors": [dict(e) if isinstance(e, dict) else {"detail": e} for e in loaded.get("errors", [])],
        "degradations": [dict(d) if isinstance(d, dict) else {"detail": d} for d in loaded.get("degradations", [])],
        "pending_human": [],
        "runtime": {"started": common.now_iso(), "budget_seconds": 900, "budget_requests": 64, "note": "见 SKILL.md 时间预算"},
    }


def _final_result(case_id, loaded, scenario, rec, deliverables, skeleton, started, args):
    result = dict(skeleton)
    result["case_id"] = case_id
    result["scenario"] = scenario
    result["deliverables"] = sorted(d["rel"] for d in deliverables)
    result["sources"] = [{"path": m["rel"], "role": m["kind"]} for m in loaded["materials"]]

    # 证据映射
    evidence = []
    if rec.get("screening"):
        evidence.extend(rec["screening"].get("evidence", []))
        conflicts = rec["screening"].get("conflicts", [])
        for c in conflicts:
            evidence.append({
                "claim": "record %s 出现筛选分歧" % c.get("id"),
                "locator": "; ".join(
                    m.get("raw", {}).get("_locator", "") for m in c.get("members", {}).values()
                    if isinstance(m.get("raw", {}), dict)),
                "quote": json.dumps(
                    {k: (v.get("decision")) for k, v in c.get("members", {}).items()},
                    ensure_ascii=False),
                "flag": "source_conflict",
            })
    if rec.get("figures"):
        evidence.extend(rec["figures"].get("evidence", []))
    if rec.get("generic"):
        evidence.extend([])
    result["evidence_map"] = evidence

    result["problem"] = _build_problem(loaded, scenario, rec)
    result["plugin"] = _build_plugin(loaded, scenario, rec)
    result["usage"] = _build_usage(loaded, scenario, rec)
    result["uncertainty"] = _build_uncertainty(loaded, scenario, rec)
    result["pending_human"] = _build_pending(loaded, scenario, rec)

    # 与输入中出现的 output_contract 合并（若有），不丢键
    if loaded.get("contract") and isinstance(loaded["contract"], dict) and "__noted_in_task__" not in loaded["contract"]:
        for k, v in loaded["contract"].items():
            result.setdefault(k, v)

    result["status"] = _decide_status(loaded, scenario, rec)
    result["runtime"]["finished"] = common.now_iso()
    result["runtime"]["elapsed_seconds"] = round(time.time() - started, 2)
    return result


def _decide_status(loaded, scenario, rec):
    if _case_parse_failed(loaded):
        return "input_error"
    if not loaded.get("case") and not loaded.get("task"):
        return "insufficient_evidence"
    if scenario == "literature_screening":
        n = len(rec.get("screening", {}).get("records", []))
        return "ok" if n > 0 else "insufficient_evidence"
    if scenario == "figure_tracking":
        return "ok" if rec.get("figures", {}).get("count", 0) > 0 else "insufficient_evidence"
    return "ok" if (loaded.get("case") or loaded.get("task")) else "insufficient_evidence"


def _build_problem(loaded, scenario, rec):
    case = loaded.get("case") or {}
    d = {"real_difficulty": "not_reported", "development_rationale": "not_reported"}
    if scenario == "literature_screening":
        n_conf = len(rec.get("screening", {}).get("conflicts", []))
        n_total = len(rec.get("screening", {}).get("records", []))
        members = rec.get("screening", {}).get("members", [])
        d["real_difficulty"] = ("多名成员独立筛选同一批文献，判断不一致的条目需要集中讨论；"
                                "当前材料共 %d 条记录、%d 条分歧、成员 %s。" % (n_total, n_conf, members or "未识别"))
        d["development_rationale"] = ("把『逐行对表 + 去文献库翻摘要』的重复劳动收敛为按编号合并、只列分歧项；"
                                      "分歧理由与摘要并排，可核可改。")
    elif scenario == "figure_tracking":
        n = rec.get("figures", {}).get("count", 0)
        d["real_difficulty"] = "论文配图与原始切片图像的对应关系需要交稿前核对，材料含 %d 条面板关联。" % n
        d["development_rationale"] = "把配图与原图/裁剪区域并排关联，疑问直接标注，减少来回发截图、描述位置。"
    else:
        d["real_difficulty"] = "材料提供了多成员记录，需要按共同标识合并并核对各自贡献。"
        d["development_rationale"] = "以文件交接或共享目录为媒介，让下一位成员能接着使用、核对或补充上一位的材料。"
    if isinstance(case, dict) and case.get("_error"):
        d["development_rationale"] += "（注意：case.json 解析失败，以上基于任务说明推断。）"
    return d


def _build_plugin(loaded, scenario, rec):
    d = {"new_capability": "not_reported", "reliability": "not_reported", "files": ["plugin/SKILL.md"]}
    if scenario == "literature_screening":
        n_conf = len(rec.get("screening", {}).get("conflicts", []))
        d["new_capability"] = ("合并多份筛选记录并按文献编号对齐；自动只列出意见不同的文章，"
                               "并排展示摘要与各方理由，最终决定记在该文献下。")
        d["reliability"] = "分歧项数 %d；换一份筛选表重跑仍按编号对齐（确定性合并）。" % n_conf
    elif scenario == "figure_tracking":
        d["new_capability"] = "给每幅小图关联原图并标出裁剪位置，合作者并排核对，疑问可直接标注。"
        d["reliability"] = "关联来源与裁剪位置逐条抽取，缺失即标注，不补造。"
    else:
        d["new_capability"] = "按键合并多成员记录，字段级冲突显式标注 source_conflict。"
        d["reliability"] = "合并结果可复现；冲突不隐藏。"
    return d


def _build_usage(loaded, scenario, rec):
    d = {"actual_use": "not_reported", "actual_improvement": "not_reported"}
    # 实际使用必须以真实合作者批注/修订/共同产物为据；材料若缺则如实标注，不模拟。
    d["actual_use"] = ("材料中若包含合作者的批注、修订记录或共同产物，可据此佐证实际使用；"
                       "否则为 not_reported，不可视作已实际使用。")
    d["actual_improvement"] = ("对照原流程，判断是否减少了追问/返工/错用，并计入整理核对维护成本；"
                               "未核实前为 not_reported。")
    return d


def _build_uncertainty(loaded, scenario, rec):
    u = []
    if loaded.get("degradations"):
        u.append({"item": "input_degraded", "note": "部分输入文件解析降级，见 degradations。"})
    if scenario == "literature_screening":
        members = rec.get("screening", {}).get("members", [])
        if len(members) < 2:
            u.append({"item": "members", "note": "未能识别两个独立成员，可能影响分歧判定。"})
        single = [r for r in rec.get("screening", {}).get("records", []) if r.get("status") == "single_member_only"]
        if single:
            u.append({"item": "single_member_records", "note": "%d 条记录只有单一成员决策。" % len(single)})
    if not loaded.get("case"):
        u.append({"item": "no_case", "note": "缺少 case.json，无法从材料抽取具体事实。"})
    return u


def _build_pending(loaded, scenario, rec):
    p = []
    if scenario == "literature_screening":
        for c in rec.get("screening", {}).get("conflicts", []):
            p.append({"item": "conflict_%s" % c.get("id"), "why": "两方决策不一致，需讨论后录入最终决定。"})
    if not loaded.get("contract") or loaded["contract"].get("__noted_in_task__"):
        p.append({"item": "output_contract", "why": "challenge.json 未定义 output_contract，采用 SKILL.md 默认契约。"})
    return p


def _log(result, action, detail):
    result["change_log"].append({
        "time": common.now_iso(),
        "action": action,
        "detail": detail,
    })


# ---------------------------------------------------------------- 交付物生成
def _generate_deliverables(args, loaded, scenario, rec):
    out = args.output
    files = []

    # 合并产物
    if scenario == "literature_screening":
        merged_path = os.path.join(out, "merged_records.csv")
        _write_screening_csv(merged_path, rec["screening"])
        files.append({"rel": "merged_records.csv", "kind": "merged"})

        disagree_path = os.path.join(out, "disagreements.md")
        _write_disagreements_md(disagree_path, rec["screening"])
        files.append({"rel": "disagreements.md", "kind": "discussion_list"})

    if scenario == "figure_tracking":
        fmap_path = os.path.join(out, "figure_map.md")
        _write_figure_map_md(fmap_path, rec["figures"])
        files.append({"rel": "figure_map.md", "kind": "figure_correspondence"})

    # 证据映射
    ev_path = os.path.join(out, "evidence_map.json")
    common.write_json(ev_path, {"case_id": loaded["case_id"], "evidence": rec.get("screening", {}).get("evidence", []) or rec.get("figures", {}).get("evidence", []) or []})
    files.append({"rel": "evidence_map.json", "kind": "evidence"})

    # 报告
    report_path = os.path.join(out, "report.md")
    _write_report(report_path, loaded, scenario, rec)
    files.append({"rel": "report.md", "kind": "report"})

    # 插件（协作插件本身）
    plugin_path = os.path.join(out, "plugin", "SKILL.md")
    _write_plugin(plugin_path, loaded, scenario, rec)
    files.append({"rel": "plugin/SKILL.md", "kind": "plugin"})

    # README
    readme_path = os.path.join(out, "README.md")
    _write_readme(readme_path, loaded, scenario)
    files.append({"rel": "README.md", "kind": "readme"})

    return files


def _write_screening_csv(path, sc):
    rows = [["id", "members", "status", "decision_summary", "title", "reason_summary"]]
    for r in sc.get("records", []):
        mems = r.get("members", {})
        rows.append([
            str(r.get("id", "")),
            "|".join(sorted(mems.keys())),
            r.get("status", ""),
            " / ".join("%s:%s" % (k, v.get("decision")) for k, v in sorted(mems.items())),
            str(r.get("title", "") or r.get("摘要", "") or ""),
            " | ".join("%s: %s" % (k, (v.get("reason") or "")) for k, v in sorted(mems.items())),
        ])
    _write_csv(path, rows)


def _write_disagreements_md(path, sc):
    lines = ["# 待讨论的文献筛选分歧", ""]
    lines.append("按文献编号合并两份结果，以下只列出意见不同的文章。")
    lines.append("")
    conflicts = sc.get("conflicts", [])
    if not conflicts:
        lines.append("（未发现分歧项。）")
    for i, c in enumerate(conflicts, 1):
        lines.append("## %s. 文献 %s" % (i, c.get("id")))
        title = c.get("title") or c.get("摘要") or ""
        if title:
            lines.append("")
            lines.append("标题/摘要：%s" % title)
        for k, v in sorted(c.get("members", {}).items()):
            lines.append("- %s：决策 = %s，理由 = %s" % (k, v.get("decision"), v.get("reason") or "（未填写）"))
        lines.append("- 最终决定：**待讨论**")
        lines.append("")
    common.write_text(path, "\n".join(lines))


def _write_figure_map_md(path, figs):
    lines = ["# 配图与原图对应关系", ""]
    for f in figs.get("figures", []):
        lines.append("## 面板 %s" % f.get("id"))
        lines.append("- 原图：%s" % (f.get("source") or "**未关联**"))
        lines.append("- 裁剪区域：%s" % (f.get("crop") or "**未标注**"))
        if f.get("notes"):
            lines.append("- 批注：%s" % f["notes"])
        lines.append("")
    common.write_text(path, "\n".join(lines))


def _write_csv(path, rows):
    import csv
    common.ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerows(rows)


def _write_report(path, loaded, scenario, rec):
    lines = [
        "# 科研协作插件分析报告",
        "",
        "- 案例标识：`%s`" % loaded["case_id"],
        "- 识别场景：`%s`" % scenario,
        "",
        "## 1. 科研问题与插件价值",
        "",
    ]
    lines.append("（见 result.json.problem；此处给出可读摘要。）")
    lines.append("")
    if scenario == "literature_screening":
        sc = rec["screening"]
        lines.append("- 成员：%s" % (sc.get("members") or "未识别"))
        lines.append("- 总记录：%d 条" % len(sc.get("records", [])))
        lines.append("- 分歧：%d 条" % len(sc.get("conflicts", [])))
        lines.append("- 一致：%d 条" % len(sc.get("agreed", [])))
    elif scenario == "figure_tracking":
        lines.append("- 面板关联：%d 条" % rec["figures"].get("count", 0))
    lines.append("")
    lines.append("## 2. 插件解决问题的能力")
    lines.append("")
    lines.append("详见 plugin/SKILL.md。")
    lines.append("")
    lines.append("## 3. 真实使用与科研收益")
    lines.append("")
    lines.append("实际使用必须以真实合作者的批注、修订记录或共同产物为据；材料缺失即如实标注 not_reported，不模拟。")
    lines.append("")
    if loaded.get("degradations"):
        lines.append("## 降级处理")
        for d in loaded["degradations"]:
            lines.append("- %s" % d)
    common.write_text(path, "\n".join(lines))


def _write_plugin(path, loaded, scenario, rec):
    """生成协作插件 SKILL.md（场景专属、可编辑）。"""
    scenario_name = {"literature_screening": "文献筛选分歧对账", "figure_tracking": "配图与原图核对",
                     "generic_records": "多成员记录合并"}.get(scenario, scenario)
    body = [
        "---",
        "name: collab-" + scenario,
        "description: " + scenario_name + "的科研协作插件：合并多成员贡献、只列分歧、记录最终决定，并可被下一位成员复核。",
        "version: 0.1.0",
        "---",
        "",
        "# " + scenario_name,
        "",
        "## 用途",
        "",
        "把某位成员留下的材料（筛选记录 / 配图关联 / 记录条目）与另一位成员的贡献按共同标识合并，",
        "输出分歧项与可核对的共同产物。",
        "",
        "## 输入",
        "",
        "- 成员 A / 成员 B 各自留下的记录（JSON/CSV/Markdown，含共同标识与决策/理由）",
        "- 共享目录或文件交接",
        "",
        "## 输出",
        "",
        "- `merged_records.csv` / `figure_map.md`：合并后的共同产物",
        "- `disagreements.md`：只列意见不同的条目，并排展示摘要与理由",
        "- `result.json`：含证据映射与缺口标注",
        "",
        "## 核对与补充",
        "",
        "- 每条结论指向材料中的逐字片段（locator + quote）",
        "- 冲突不隐藏：两方不一致时标 source_conflict，等待讨论后录入最终决定",
        "- 缺失项标 not_reported，不编造",
    ]
    common.write_text(path, "\n".join(body))


def _write_readme(path, loaded, scenario):
    lines = [
        "# 科研协作插件使用说明",
        "",
        "## 运行环境",
        "- Python 3 标准库（无第三方依赖）",
        "- 入口：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`",
        "",
        "## 材料交接",
        "- 成员把各自记录放进 /input（case.json 或独立材料文件）",
        "- 插件按键合并并只列出分歧，最终决定由双方讨论后补录",
        "",
        "## 如何跑通样例 / 核对结果",
        "- `merged_records.csv` / `disagreements.md` 为共同产物",
        "- `evidence_map.json` 记录每条结论的证据定位",
        "- `result.json` 的 status / sources / uncertainty / change_log 说明完成度与缺口",
        "",
        "识别场景：`%s`；案例：`%s`" % (scenario, loaded["case_id"]),
    ]
    common.write_text(path, "\n".join(lines))


# ---------------------------------------------------------------- 增量刷新
def _refresh(args):
    """重扫描 /app/output 已有文件，仅刷新 result.json 的交付物与 change_log。"""
    result_path = os.path.join(args.output, "result.json")
    result, err = common.read_json(result_path)
    if result is None:
        print("no result.json to refresh;", err, file=sys.stderr)
        return 0
    files = [rel for rel, _ in common.list_files(args.output) if rel != "result.json"]
    result["deliverables"] = files
    result.setdefault("change_log", []).append({
        "time": common.now_iso(), "action": "refresh", "detail": "重扫描输出目录，更新交付物清单",
    })
    result.setdefault("runtime", {})["refreshed_at"] = common.now_iso()
    common.write_json(result_path, result)
    print("refreshed:", result_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
