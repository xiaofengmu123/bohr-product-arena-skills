"""research-workflow-plugin skill entry point.

Deterministic scaffold for the DSH harness. It:

  1. discovers whatever is under /input without assuming fixed names;
  2. writes a legal result.json skeleton *before* any analysis, so an
     interruption can never leave an empty output directory;
  3. extracts verbatim evidence (locator + quote) from the materials;
  4. drafts an honest, reproducible plugin skeleton;
  5. finalizes result.json with `status` set to the strength the evidence
     supports (partial / insufficient_evidence / input_error).

The script never fabricates numbers, citations, DOIs, or usage evidence.
The Agent is expected to run it first and then incrementally refine the
JSON and the drafted plugin under the budget in SKILL.md.

Usage (run from the skill root):
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import discover
import evidence


# --------------------------------------------------------------------------- #
# Result schema
# --------------------------------------------------------------------------- #

def _blank_analysis():
    return {
        "research_problem": {
            "domain": None,
            "research_question": None,
            "specific_difficulty": None,
            "impact_on_research": None,
        },
        "plugin_design": {
            "name": None,
            "form": "skill",
            "purpose": None,
            "rationale": None,
            "workflow_steps": [],
            "io_contract": {},
            "deliverables": [],
            "generated_by": "scaffold",
            "note": None,
        },
        "capability": {
            "new_operations": [],
            "verification_method": None,
        },
        "reliability": {
            "evidence_map_ref": "evidence_map.json",
            "source_conflicts": [],
            "candidate_conflicts": [],
            "reproducibility": None,
        },
        "real_use": {
            "used_in_step": "not_reported",
            "evidence_of_use": "not_reported",
            "improvement": "not_reported",
        },
    }


def default_for(spec):
    """Infer a neutral default for one output_contract field spec."""
    if isinstance(spec, list):
        return []
    if isinstance(spec, dict):
        t = str(spec.get("type", spec.get("kind", ""))).lower()
        if "list" in t or "array" in t or "[]" in t:
            return []
        if "object" in t or "dict" in t or "{}" in t:
            return {}
        return {}
    if isinstance(spec, str):
        s = spec.strip().lower()
        if s in ("list", "array", "[]", "array[string]", "array[object]"):
            return []
        if s in ("object", "dict", "{}"):
            return {}
        return None
    return None


def contract_defaults(contract):
    """Back-fill neutral values for every output_contract key (case_id aside)."""
    defaults = {}
    if not isinstance(contract, dict):
        return defaults
    for key, spec in contract.items():
        if key == "case_id":
            continue
        defaults[key] = default_for(spec)
    return defaults


# --------------------------------------------------------------------------- #
# Lightweight, honest heuristics
# --------------------------------------------------------------------------- #

def get_case_id(case_obj, task_text):
    if isinstance(case_obj, dict):
        for key in ("case_id", "id", "challenge_id", "challengeId"):
            val = case_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, int):
                return str(val)
    m = re.search(r"challenge[-_]?id\s*[:：]\s*`?([A-Za-z0-9_-]+)", task_text or "", re.I)
    if m:
        return m.group(1)
    return "unknown"


def get_title(case_obj, task_text):
    if isinstance(case_obj, dict):
        for key in ("title", "name"):
            val = case_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    m = re.search(r"^#\s+(.+)$", task_text or "", re.MULTILINE)
    if m:
        return m.group(1).strip()
    return None


def slugify(text):
    if not text:
        return "plugin"
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_-]+", "-", text).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return (s[:48] or "plugin").lower()


# --------------------------------------------------------------------------- #
# Core run
# --------------------------------------------------------------------------- #

def run(args, t0):
    out_dir = Path(args.output)
    work_dir = Path(args.work)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    runtime = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    change_log = []
    errors = []

    # 1. discover
    inv = discover.discover(args.input)
    case_obj, case_errs = (None, [])
    if inv["case"] is not None:
        case_obj, case_errs = discover.load_json(inv["case"]["path"])
        errors.extend(case_errs)
    task_text = None
    if inv["task"] is not None:
        task_text, _enc, task_errs = discover.read_text(inv["task"]["path"])
        errors.extend(task_errs)

    contract, _contract_key = discover.infer_contract(case_obj)
    case_id = get_case_id(case_obj, task_text)
    title = get_title(case_obj, task_text)

    # 2. build result skeleton and write it immediately (partial by default)
    result = {
        "case_id": case_id,
        "title": title,
        "status": "partial",
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": errors,
        "degradations": list(inv["degradations"]),
        "limitations": [],
        "change_log": change_log,
        "runtime": runtime,
    }
    result.update(contract_defaults(contract))
    result.update(_blank_analysis())
    change_log.append({
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "action": "skeleton_written",
        "detail": "result.json skeleton written before analysis",
    })
    _write_json(out_dir / "result.json", result)

    # 3. materials and evidence
    text_items = discover.load_text_items(inv)
    result["degradations"] = list(inv["degradations"])

    sources = []
    if inv["case"] is not None:
        sources.append({
            "path": inv["case"]["rel"], "kind": "case",
            "size": inv["case"]["size"],
        })
    if inv["task"] is not None:
        sources.append({
            "path": inv["task"]["rel"], "kind": "task",
            "size": inv["task"]["size"],
        })
    for item in text_items:
        sources.append({
            "path": item["rel"], "kind": item["kind"],
            "size": item["size"], "encoding": item["encoding"],
        })
    result["sources"] = sources

    # candidate statements
    diff_lines = evidence.find_matching_lines(text_items, evidence.DIFFICULTY_KEYWORDS)
    research_lines = evidence.find_matching_lines(text_items, evidence.RESEARCH_KEYWORDS)
    ev_map, ev_stats = evidence.build_evidence_map(text_items)
    candidate_conflicts = evidence.candidate_conflicts(ev_map)

    # 4. heuristic analysis (scaffold only — Agent refines per SKILL.md)
    ana = result
    ana["research_problem"]["domain"] = title or "not_reported"
    ana["research_problem"]["specific_difficulty"] = (
        _join_quotes(diff_lines) or "not_reported"
    )
    ana["research_problem"]["research_question"] = (
        _join_quotes(research_lines) or "not_reported"
    )

    slug = slugify(title or case_id)
    ana["plugin_design"]["name"] = f"{slug}-plugin"
    ana["plugin_design"]["purpose"] = (
        "改进科研流程中被卡住的一步，并让结论可回到原材料逐字核对"
    )
    ana["plugin_design"]["rationale"] = (
        _join_quotes(diff_lines[:3]) or "not_reported"
    )
    ana["plugin_design"]["workflow_steps"] = [
        {"step": 1, "name": "discover", "io": "input files -> inventory"},
        {"step": 2, "name": "extract", "io": "materials -> evidence_map.json"},
        {"step": 3, "name": "design", "io": "evidence -> plugin draft"},
        {"step": 4, "name": "verify", "io": "draft -> self-check against sources"},
        {"step": 5, "name": "deliver", "io": "verified draft -> /app/output"},
    ]
    ana["plugin_design"]["io_contract"] = {
        "input": "/input/case.json + /input/task.md (+ materials)",
        "output": "/app/output/result.json",
    }
    ana["plugin_design"]["note"] = (
        "scaffold 版本，Agent 必须基于材料逐项补全并写回 change_log"
    )
    ana["reliability"]["candidate_conflicts"] = candidate_conflicts
    ana["reliability"]["reproducibility"] = (
        "确定性脚本；同一输入重复运行分析部分一致"
    )

    # evidence_map.json
    evidence_doc = {
        "case_id": case_id,
        "stats": ev_stats,
        "difficulty_candidates": diff_lines,
        "research_candidates": research_lines,
        "facts": ev_map,
    }
    _write_json(out_dir / "evidence_map.json", evidence_doc)

    # 5. draft plugin (only if we have at least one readable source of text)
    deliverables = []
    has_text = task_text or bool(text_items)
    if has_text:
        deliverables = draft_plugin(out_dir, result, task_text, diff_lines, text_items)
    ana["plugin_design"]["deliverables"] = deliverables
    ana["capability"]["new_operations"] = [
        "扫描任意材料目录并容错读取（BOM/坏编码/坏 JSON）",
        "抽取逐字证据并生成 evidence_map.json（locator + quote）",
        "生成可复核的插件草稿并写回 result.json",
    ]
    ana["capability"]["verification_method"] = (
        "每个关键结论回指 evidence_map.json 中的 locator+quote；"
        "冲突候选在 reliability.candidate_conflicts 中列出"
    )

    # 6. honest status
    if inv["case"] is None and inv["task"] is None:
        result["status"] = "input_error"
        result["errors"].append("neither case.json nor task.md found")
    elif not has_text:
        result["status"] = "insufficient_evidence"
    else:
        result["status"] = "partial"

    if inv["case"] is None:
        result["pending_human"].append("缺少 case.json，case_id 与 output_contract 无法核对")
    if inv["task"] is None:
        result["pending_human"].append("缺少 task.md，题目要求无法逐字核对")
    if not text_items:
        result["pending_human"].append("没有可读材料，插件设计只能停留在骨架")

    if not ev_map:
        result["uncertainty"].append(
            "未从材料中抽取到 DOI/数值/引用；evidence_map.json 为空"
        )
    if candidate_conflicts:
        result["uncertainty"].append(
            "检测到同单位不同数值的候选冲突，需人工判定是否为 source_conflict"
        )

    # 7. finalize
    result["runtime"] = {
        "started_at": runtime["started_at"],
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "seconds": round(time.time() - t0, 3),
    }
    change_log.append({
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "action": "finalized",
        "detail": f"status={result['status']}; evidence facts={len(ev_map)}",
    })
    result["change_log"] = change_log
    result["degradations"] = list(inv["degradations"])
    result["errors"] = errors
    _write_json(out_dir / "result.json", result)

    _self_check(out_dir, result)

    print(json.dumps({
        "case_id": case_id,
        "status": result["status"],
        "sources": len(sources),
        "evidence_facts": len(ev_map),
        "deliverables": deliverables,
        "output": str(out_dir / "result.json"),
    }, ensure_ascii=False, indent=2))


def _join_quotes(lines, limit=4):
    if not lines:
        return None
    joined = "；".join(f"{ln['locator']}:{ln['quote'][:120]}" for ln in lines[:limit])
    return joined


def _write_json(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def draft_plugin(out_dir, result, task_text, diff_lines, text_items):
    """Write an honest plugin skeleton derived from the current case.

    Returned paths are relative to `out_dir`. Placeholders are explicit and
    never presented as finished analysis.
    """
    plugin_dir = out_dir / "plugin"
    scripts_dir = plugin_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    slug = result["plugin_design"]["name"] or "research-plugin"
    purpose = (
        result["plugin_design"]["purpose"]
        or "改进科研流程中被卡住的一步（待补全）"
    )
    difficulty = (
        _join_quotes(diff_lines[:2])
        or "（材料中未识别到明确困难描述，待 Agent 依据原材料补全）"
    )

    skill_md = f"""---
name: {slug}
description: {purpose}
version: 0.1.0
---

# {slug}

## 用途
{purpose}

## 针对的具体困难
{difficulty}

## 输入
- 输入目录：运行时的 /input/（case.json、task.md 及材料）
- 不假设固定文件名，逐项容错读取（utf-8-sig 优先）

## 输出
- /app/output/result.json（含 case_id、status、sources、uncertainty、change_log）
- /app/output/evidence_map.json（locator + 逐字 quote）

## 执行
```text
python3 -B scripts/run.py --input /input --output /app/output
```

## 自检
- [ ] 每个关键结论都能回指 evidence_map.json 的 locator+quote
- [ ] 缺材料/坏编码时如实标注，不编造
- [ ] 重复运行结果一致

## 待补全（Agent 必须完成）
- 针对本课题的具体操作步骤与时间预算
- 真实使用证据与改善度量（无证据则填 not_reported）
"""
    (plugin_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")

    run_py = f'''"""Minimal standard-library runner skeleton for {slug}.

Replace the placeholder steps with the concrete workflow designed from the
case materials. Keep it deterministic and never fabricate results.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    args = ap.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    result = {{
        "case_id": "unknown",
        "status": "insufficient_evidence",
        "sources": [],
        "uncertainty": [],
        "change_log": [],
    }}
    (out / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
'''
    (scripts_dir / "run.py").write_text(run_py, encoding="utf-8")

    readme = f"""# {slug}

## 运行
```text
python3 -B scripts/run.py --input /input --output /app/output
```

## 核对
打开 evidence_map.json，逐条比对 locator 与 quote 是否与原材料一致。

## 来源与改进
- 本包由 research-workflow-plugin Skill 的 scaffold 生成，字段均为可编辑文本。
- 复用的外部成果请在 README 中注明来源（当前未声明，待补全）。
"""
    (plugin_dir / "README.md").write_text(readme, encoding="utf-8")

    return [
        "plugin/SKILL.md",
        "plugin/scripts/run.py",
        "plugin/README.md",
        "evidence_map.json",
    ]


def _self_check(out_dir, result):
    """Verify the minimum contract; failures are reported, never fatal."""
    problems = []
    rp = out_dir / "result.json"
    if not rp.exists():
        problems.append("result.json missing")
    else:
        try:
            json.loads(rp.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            problems.append(f"result.json invalid: {exc}")
    if "case_id" not in result or not result.get("case_id"):
        problems.append("case_id missing or empty")
    if "status" not in result:
        problems.append("status missing")
    if problems:
        print("[self_check] problems: " + "; ".join(problems), file=sys.stderr)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    return ap.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    run(args, time.time())
