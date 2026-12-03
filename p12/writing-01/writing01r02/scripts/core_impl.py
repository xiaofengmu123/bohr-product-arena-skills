#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 学术论文写作 Skill 的共享实现（纯标准库，被 main.py 与 selftest.py 复用）。

设计原则：
1. 时间预算与早落盘（本包的核心变体）。init 在前 3 分钟内把一版**合法的 partial 结果**
   （result.json + material_index.json + budget_ledger.json）落到磁盘；之后每个阶段用
   checkpoint 增量提交，任何时刻进程中断，/app/output/result.json 都保持合法且诚实。
2. 结果状态是"最大有效前缀"：status 反映当前实际完成度，绝不虚标 complete。
3. 证据可回溯：每条 claim 必须带 locator + 逐字 quote；校验器检查 [S:] / [C:] 是否悬空、
   claim 是否可回溯、文献条目是否有定义且被真正使用。

本模块不生成任何科研内容，只负责骨架、台账、校验与合并。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录
DEFAULT_CONTRACT_FIELDS = ["deliverable", "fact_source_map", "version_limits"]
DEFAULT_DELIVERABLE = "manuscript.md"
STATUS_ORDER = {
    "failed": 0,
    "input_error": 1,
    "insufficient_evidence": 2,
    "partial": 3,
    "complete": 4,
}

TEXT_EXT = {".md", ".txt", ".json", ".csv", ".tex", ".bib", ".xml", ".yaml", ".yml", ".log", ".rst"}
DOC_EXT = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".ods"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".svg", ".gif", ".webp"}

UNRESOLVED_PATTERN = re.compile(
    r"\[(待确认|缺失|冲突待确认|无法解析|待核|未报告|not_reported)\]"
)
S_MARKER = re.compile(r"\[S:([^\]]+)\]")
C_MARKER = re.compile(r"\[C:([^\]]+)\]")
REF_SECTION = re.compile(r"^\s*(#{1,3})\s*(参考文献|References|Bibliography)\s*$", re.MULTILINE)
FIGURE_PATTERN = re.compile(r"(?:图|Fig(?:ure)?\.?)\s*(\d+)", re.IGNORECASE)
TABLE_PATTERN = re.compile(r"(?:表|Table)\s*(\d+)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 基础 I/O（容错：BOM / 坏编码 / 坏 JSON 不崩溃）
# ---------------------------------------------------------------------------

def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def read_text_safe(path, limit=None):
    if not path or not os.path.isfile(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(limit) if limit else fh.read()
        except (UnicodeDecodeError, ValueError, OSError):
            continue
    return None


def read_json_safe(path, default=None):
    raw = read_text_safe(path)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError, TypeError):
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


# ---------------------------------------------------------------------------
# 输入发现与契约解析
# ---------------------------------------------------------------------------

def discover_materials(input_dir):
    """扫描输入目录；不假设固定文件名。返回 (materials, issues)。"""
    items = []
    issues = {}
    if not os.path.isdir(input_dir):
        issues["missing_input_dir"] = input_dir
        return items, issues
    skip_dirs = {"work", "output", "node_modules", "__pycache__", ".git"}
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for name in sorted(files):
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            rel = os.path.relpath(full, input_dir)
            ext = os.path.splitext(name)[1].lower()
            if name in ("case.json", "task.md"):
                mtype = "contract"
            elif ext in TEXT_EXT:
                mtype = "text"
            elif ext in DOC_EXT:
                mtype = "document"
            elif ext in IMG_EXT:
                mtype = "image"
            else:
                mtype = "other"
            items.append({
                "file": rel,
                "type": mtype,
                "size": size,
                "status": "skipped_oversize" if size > MAX_MATERIAL_BYTES else "pending",
            })
    return items, issues


def resolve_case_id(input_dir):
    case = read_json_safe(os.path.join(input_dir, "case.json"), {}) or {}
    if isinstance(case, dict):
        for key in ("case_id", "id"):
            val = case.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return "case-unknown"


def resolve_contract(input_dir):
    """回读 output_contract，返回 (fields, specs)。specs 保留字段类型提示，供回填缺省值。"""
    case = read_json_safe(os.path.join(input_dir, "case.json"), {}) or {}
    if not isinstance(case, dict):
        return list(DEFAULT_CONTRACT_FIELDS), {}
    oc = case.get("output_contract")
    fields = []
    specs = {}
    if isinstance(oc, dict):
        for k, v in oc.items():
            fields.append(str(k))
            specs[str(k)] = v
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                name = None
                for k in ("name", "field", "key"):
                    if isinstance(item.get(k), str):
                        name = item[k]
                        break
                if name:
                    fields.append(name)
                    specs[name] = item
    return fields or list(DEFAULT_CONTRACT_FIELDS), specs


def extract_contract_fields(input_dir):
    fields, _ = resolve_contract(input_dir)
    return fields


def initial_value_for(field, spec=None):
    # 已知字段优先按语义给可编辑初值；未知字段再按契约类型提示回填。
    f = (field or "").lower()
    if "deliverable" in f:
        return {"path": None, "files": [], "description": "未产出（骨架阶段）", "format": None}
    if "fact_source" in f or ("source" in f and "map" in f):
        return []
    if "version" in f or "limit" in f or "boundary" in f:
        return {"modifications": [], "pending_human": [], "material_gaps": [], "anomalies": []}

    t = None
    if isinstance(spec, dict):
        t = spec.get("type") or spec.get("kind") or spec.get("schema")
    if isinstance(t, str):
        t = t.lower()
        if t in ("array", "list"):
            return []
        if t in ("object", "dict", "map"):
            return {}
        if t in ("string", "str", "text", "markdown"):
            return ""
        if t in ("number", "int", "float", "integer", "bool", "boolean"):
            return None
    return None


# ---------------------------------------------------------------------------
# 时间预算台账（早落盘 + 增量 checkpoint）
# ---------------------------------------------------------------------------

PHASE_PLAN = [
    {"id": "skeleton", "name": "骨架落盘", "window": [0, 180], "requests": [3, 7],
     "goal": "result.json 骨架 + material_index.json + budget_ledger.json 合法落盘",
     "exit": "status 诚实（partial/insufficient_evidence），契约字段齐备"},
    {"id": "evidence", "name": "材料索引与证据抽取", "window": [180, 360], "requests": [8, 14],
     "goal": "逐材料读取，claims 带 locator+逐字 quote，citations 回填，记录 conflicts/gaps",
     "exit": "关键数值/引用均可回溯，或已显式标 [缺失]/[无法解析]"},
    {"id": "draft", "name": "撰写稿件", "window": [360, 660], "requests": [18, 25],
     "goal": "manuscript.md 完整章节稿，每个事实挂 [S:]/[C:]，缺项显式标注",
     "exit": "是章节稿而非提纲；无裸数字；引文区有定义"},
    {"id": "verify", "name": "一致性复核", "window": [660, 780], "requests": [6, 9],
     "goal": "evidence+check 报告；修正悬空标记、编号冲突、摘要与结果冲突",
     "exit": "无悬空 [S:]/[C:]；图/表编号连续；待核清单已输出"},
    {"id": "close", "name": "收口交付", "window": [780, 840], "requests": [3, 6],
     "goal": "merge 回填 sources/uncertainty；补 pending_human；渲染预览",
     "exit": "status 与完成度一致；change_log 完整"},
    {"id": "reserve", "name": "余量", "window": [840, 900], "requests": [0, 3],
     "goal": "只做收尾与失败兜底，不再扩展新内容",
     "exit": "留 60 秒余量应对中断"},
]


def new_budget_ledger():
    now = time.time()
    return {
        "created_at": _now_iso(),
        "start_epoch": now,
        "deadline_epoch": now + 900.0,
        "total_seconds": 900,
        "request_budget": 64,
        "requests_used": 0,
        "checkpoints": [],
        "phases": PHASE_PLAN,
    }


def active_phase(ledger):
    now = time.time()
    start = float(ledger.get("start_epoch", now))
    elapsed = now - start
    for ph in ledger.get("phases", []):
        lo, hi = ph.get("window", [0, 0])
        if lo <= elapsed < hi:
            return ph, elapsed
    return None, elapsed


def budget_status(ledger):
    now = time.time()
    start = float(ledger.get("start_epoch", now))
    deadline = float(ledger.get("deadline_epoch", start + 900.0))
    elapsed = now - start
    remaining = max(0.0, deadline - now)
    requests_used = int(ledger.get("requests_used", 0))
    request_budget = int(ledger.get("request_budget", 64))
    ph, _ = active_phase(ledger)
    warnings = []
    if remaining <= 0:
        warnings.append("已超出 900 秒总预算：立即收口，不再扩展新内容")
    if requests_used >= request_budget:
        warnings.append("模型请求已用满 64 次：停止生成，转入 merge/自检")
    if ph is None and remaining > 0:
        warnings.append("已进入余量阶段：只做收尾")
    return {
        "elapsed_seconds": round(elapsed, 1),
        "remaining_seconds": round(remaining, 1),
        "phase": ph.get("id") if ph else "reserve",
        "phase_goal": ph.get("goal") if ph else "收尾兜底",
        "requests_used": requests_used,
        "request_budget": request_budget,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 骨架落盘
# ---------------------------------------------------------------------------

def bootstrap_result(input_dir, output_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    t0 = time.time()

    case = read_json_safe(os.path.join(input_dir, "case.json"), {}) or {}
    task_md = read_text_safe(os.path.join(input_dir, "task.md"))
    case_id = resolve_case_id(input_dir)
    fields, specs = resolve_contract(input_dir)
    materials, issues = discover_materials(input_dir)
    contract_explicit = bool(isinstance(case, dict) and case.get("output_contract"))

    result = {"case_id": case_id}
    for f in fields:
        result[f] = initial_value_for(f, specs.get(f))
    result["status"] = "partial" if materials else "insufficient_evidence"
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = [{"ts": _now_iso(), "step": "init", "note": "骨架落盘；正文尚未产出"}]
    result["errors"] = []
    result["degradations"] = []
    result["runtime"] = {
        "started_at": _now_iso(),
        "elapsed_seconds": round(time.time() - t0, 2),
        "phase": "skeleton",
    }

    index = {
        "materials": materials,
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
    }
    meta = {
        "case_id": case_id,
        "output_contract_fields": fields,
        "contract_explicit": contract_explicit,
        "has_task_md": bool(task_md),
        "discovery_issues": issues,
    }
    ledger = new_budget_ledger()

    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"), meta)
    write_json(os.path.join(work_dir, "budget_ledger.json"), ledger)

    return {
        "case_id": case_id,
        "status": result["status"],
        "output_contract_fields": fields,
        "material_count": len([m for m in materials if m["status"] == "pending"]),
        "skipped_materials": [m["file"] for m in materials if m["status"] == "skipped_oversize"],
        "issues": issues,
        "wrote": ["/app/output/result.json", "/app/work/material_index.json",
                  "/app/work/contract_meta.json", "/app/work/budget_ledger.json"],
    }


# ---------------------------------------------------------------------------
# checkpoint / plan / budget
# ---------------------------------------------------------------------------

def checkpoint(work_dir, output_dir, step, note, requests_used):
    ledger = read_json_safe(os.path.join(work_dir, "budget_ledger.json"), new_budget_ledger())
    used = max(int(ledger.get("requests_used", 0)), int(requests_used or 0))
    ledger["requests_used"] = used
    ph, elapsed = active_phase(ledger)
    entry = {
        "ts": _now_iso(),
        "step": step,
        "note": note or "",
        "elapsed_seconds": round(elapsed, 1),
        "phase": ph.get("id") if ph else "reserve",
        "requests_used": used,
    }
    ledger.setdefault("checkpoints", []).append(entry)
    write_json(os.path.join(work_dir, "budget_ledger.json"), ledger)

    result_path = os.path.join(output_dir, "result.json")
    result = read_json_safe(result_path, {"case_id": "case-unknown"})
    if isinstance(result, dict):
        result.setdefault("change_log", []).append({
            "ts": entry["ts"], "step": step, "note": note or "",
        })
        if isinstance(result.get("runtime"), dict):
            result["runtime"]["elapsed_seconds"] = round(elapsed, 1)
            result["runtime"]["phase"] = entry["phase"]
        write_json(result_path, result)
    return {"checkpoint": entry, "budget": budget_status(ledger)}


def plan(work_dir):
    ledger = read_json_safe(os.path.join(work_dir, "budget_ledger.json"), new_budget_ledger())
    if not os.path.isfile(os.path.join(work_dir, "budget_ledger.json")):
        write_json(os.path.join(work_dir, "budget_ledger.json"), ledger)
    return {
        "total_seconds": 900,
        "request_budget": 64,
        "phases": ledger.get("phases", PHASE_PLAN),
        "budget": budget_status(ledger),
    }


# ---------------------------------------------------------------------------
# 证据溯源校验
# ---------------------------------------------------------------------------

def _draft_defined_refs(draft):
    m = REF_SECTION.search(draft or "")
    if not m:
        return set()
    tail = draft[m.end():]
    return set(C_MARKER.findall(tail))


def validate_evidence(draft_path, index_path, work_dir):
    draft = read_text_safe(draft_path) or ""
    index = read_json_safe(index_path, {}) or {}
    claims = index.get("claims", []) or []
    citations = index.get("citations", []) or []
    claim_ids = {str(c.get("claim_id")) for c in claims}
    ref_ids = {str(c.get("ref_id")) for c in citations}
    defined_in_draft = _draft_defined_refs(draft)

    s_marks = S_MARKER.findall(draft)
    c_marks = C_MARKER.findall(draft)

    dangling_s = sorted(set(s_marks) - claim_ids)
    dangling_c = sorted(set(c_marks) - ref_ids - defined_in_draft)
    untraced = sorted(
        str(c.get("claim_id")) for c in claims
        if not (c.get("locator") and c.get("quote"))
    )
    used_c = set(c_marks)
    unused_c = sorted(ref_ids - used_c)
    claims_without_ref = sorted(
        str(c.get("claim_id")) for c in claims
        if c.get("kind") in ("citation", "conclusion") and not c.get("ref_ids")
    )

    report = {
        "draft": draft_path,
        "s_markers": sorted(set(s_marks)),
        "c_markers": sorted(set(c_marks)),
        "dangling_s": dangling_s,
        "dangling_c": dangling_c,
        "untraced_claims": untraced,
        "unused_citations": unused_c,
        "claims_without_ref": claims_without_ref,
        "ok": not (dangling_s or dangling_c or untraced),
    }
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 一致性检查
# ---------------------------------------------------------------------------

def _check_numbering(numbers):
    nums = sorted({int(n) for n in numbers})
    missing = []
    for i in range(1, len(nums) + 1):
        if i not in nums:
            missing.append(i)
    # 只报告 [1..max] 之间的缺号
    maxn = max(nums) if nums else 0
    missing = [i for i in range(1, maxn + 1) if i not in nums]
    return nums, missing


def check_consistency(draft_path, index_path, work_dir, result_path=None):
    draft = read_text_safe(draft_path) or ""
    index = read_json_safe(index_path, {}) or {}
    unresolved = UNRESOLVED_PATTERN.findall(draft)
    figs, missing_figs = _check_numbering(FIGURE_PATTERN.findall(draft))
    tabs, missing_tabs = _check_numbering(TABLE_PATTERN.findall(draft))

    sections = {}
    for label, pat in (
        ("abstract", r"^\s*#{1,3}\s*(摘要|Abstract)"),
        ("introduction", r"^\s*#{1,3}\s*(引言|Introduction)"),
        ("methods", r"^\s*#{1,3}\s*(方法|Methods?|材料与方法)"),
        ("results", r"^\s*#{1,3}\s*(结果|Results?)"),
        ("discussion", r"^\s*#{1,3}\s*(讨论|Discussion)"),
        ("conclusion", r"^\s*#{1,3}\s*(结论|Conclusion)"),
        ("references", r"^\s*#{1,3}\s*(参考文献|References|Bibliography)"),
    ):
        sections[label] = bool(re.search(pat, draft, re.MULTILINE))
    missing_sections = [k for k, v in sections.items() if not v]

    gaps = index.get("gaps", []) or []
    conflicts = index.get("conflicts", []) or []
    report = {
        "draft": draft_path,
        "unresolved_markers": sorted(set(unresolved)),
        "figure_numbers": figs,
        "missing_figure_numbers": missing_figs,
        "table_numbers": tabs,
        "missing_table_numbers": missing_tabs,
        "sections": sections,
        "missing_sections": missing_sections,
        "material_gaps": len(gaps),
        "conflicts": len(conflicts),
        "result_path": result_path,
    }
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 合并收口
# ---------------------------------------------------------------------------

def _artifact_exists(result, output_dir):
    candidates = [os.path.join(output_dir, DEFAULT_DELIVERABLE)]
    d = result.get("deliverable")
    if isinstance(d, dict):
        for key in ("path",):
            p = d.get(key)
            if isinstance(p, str) and p:
                candidates.append(os.path.join(output_dir, os.path.basename(p)))
        for f in d.get("files", []) or []:
            if isinstance(f, str):
                candidates.append(os.path.join(output_dir, os.path.basename(f)))
    for p in candidates:
        if os.path.isfile(p) and os.path.getsize(p) > 50:
            return True
    return False


def merge_reports(result_path, work_dir):
    result = read_json_safe(result_path, {"case_id": "case-unknown"})
    index = read_json_safe(os.path.join(work_dir, "material_index.json"), {}) or {}
    ev = read_json_safe(os.path.join(work_dir, "evidence_report.json"), {}) or {}
    chk = read_json_safe(os.path.join(work_dir, "check_report.json"), {}) or {}

    claims = index.get("claims", []) or []
    sources = [
        {
            "claim_id": str(c.get("claim_id")),
            "locator": c.get("locator"),
            "quote": c.get("quote"),
            "source_file": c.get("source_file"),
            "kind": c.get("kind"),
            "ref_ids": c.get("ref_ids") or [],
        }
        for c in claims
    ]
    result["sources"] = sources

    uncertainty = list(result.get("uncertainty") or [])
    for m in chk.get("unresolved_markers", []) or []:
        uncertainty.append({"type": "unresolved_marker", "marker": m, "note": "稿件中显式标注的待办/缺项"})
    for g in index.get("gaps", []) or []:
        uncertainty.append({"type": "material_gap", "detail": g})
    for c in index.get("conflicts", []) or []:
        uncertainty.append({"type": "source_conflict", "detail": c})
    # 去重
    seen = set()
    deduped = []
    for u in uncertainty:
        key = json.dumps(u, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            deduped.append(u)
    result["uncertainty"] = deduped

    output_dir = os.path.dirname(os.path.abspath(result_path))
    dangling = bool(ev.get("dangling_s") or ev.get("dangling_c"))
    untraced = bool(ev.get("untraced_claims"))
    has_gaps = bool(index.get("gaps"))
    deliverable_ok = _artifact_exists(result, output_dir)

    if not deliverable_ok and not sources and not chk:
        new_status = "insufficient_evidence"
    elif dangling or untraced or has_gaps:
        new_status = "partial"
    elif deliverable_ok:
        new_status = "complete"
    else:
        new_status = "partial"
    result["status"] = new_status

    result.setdefault("change_log", []).append({
        "ts": _now_iso(),
        "step": "merge",
        "note": "合并 evidence/check 报告，回填 sources/uncertainty，status=%s" % new_status,
    })
    write_json(result_path, result)
    return {
        "status": new_status,
        "deliverable_ok": deliverable_ok,
        "dangling": dangling,
        "untraced_claims": untraced,
        "material_gaps": has_gaps,
        "source_count": len(sources),
        "uncertainty_count": len(deduped),
    }


# ---------------------------------------------------------------------------
# 自检（最小夹具，退出码 0 为通过）
# ---------------------------------------------------------------------------

def selfcheck():
    import shutil
    import tempfile

    base = tempfile.mkdtemp(prefix="skill_selfcheck_")
    results = {}
    try:
        # 场景 1：空输入目录 → insufficient_evidence，且不抛异常
        inp = os.path.join(base, "empty_in"); out = os.path.join(base, "empty_out"); work = os.path.join(base, "empty_work")
        os.makedirs(inp)
        r1 = bootstrap_result(inp, out, work)
        results["empty_input"] = r1["status"]
        assert r1["status"] == "insufficient_evidence"
        assert os.path.isfile(os.path.join(out, "result.json"))

        # 场景 2：坏 JSON → 不崩溃，回退默认契约字段
        inp2 = os.path.join(base, "bad_in"); out2 = os.path.join(base, "bad_out"); work2 = os.path.join(base, "bad_work")
        os.makedirs(inp2)
        with open(os.path.join(inp2, "case.json"), "w", encoding="utf-8") as fh:
            fh.write('{"id": "case-x", "output_contract": {"deliverable": {"type": "object"}')  # 故意缺右括号
        with open(os.path.join(inp2, "mat.md"), "w", encoding="utf-8") as fh:
            fh.write("# material\n数值 42 mg，n=30。")
        r2 = bootstrap_result(inp2, out2, work2)
        results["bad_json"] = r2["status"]
        res2 = read_json_safe(os.path.join(out2, "result.json"), {})
        assert "case_id" in res2 and "deliverable" in res2 and "fact_source_map" in res2

        # 场景 3：合法契约 → 全部字段原样回填（含未知键 extra_field）
        inp3 = os.path.join(base, "case_in"); out3 = os.path.join(base, "case_out"); work3 = os.path.join(base, "case_work")
        os.makedirs(inp3)
        with open(os.path.join(inp3, "case.json"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "id": "case-y",
                "output_contract": {
                    "deliverable": {"type": "object"},
                    "fact_source_map": {"type": "array"},
                    "version_limits": {"type": "object"},
                    "extra_field": {"type": "string"},
                },
            }))
        with open(os.path.join(inp3, "mat.md"), "w", encoding="utf-8") as fh:
            fh.write("# material\n数值 42 mg，n=30。")
        r3 = bootstrap_result(inp3, out3, work3)
        results["valid_contract"] = r3["status"]
        res3 = read_json_safe(os.path.join(out3, "result.json"), {})
        assert res3["case_id"] == "case-y"
        for key in ("deliverable", "fact_source_map", "version_limits", "extra_field"):
            assert key in res3, "missing contract field: %s" % key

        # 场景 4：证据 + 一致性 + 合并全链路
        idx = read_json_safe(os.path.join(work3, "material_index.json"), {})
        idx["claims"] = [{
            "claim_id": "1", "locator": "mat.md#L2", "quote": "数值 42 mg，n=30",
            "source_file": "mat.md", "kind": "number", "ref_ids": [],
        }]
        idx["citations"] = [{
            "ref_id": "1", "authors": "Author A", "year": "2020", "title": "T",
            "journal": "J", "volume": None, "issue": None, "pages": None, "doi": "unknown",
        }]
        write_json(os.path.join(work3, "material_index.json"), idx)
        with open(os.path.join(out3, "manuscript.md"), "w", encoding="utf-8") as fh:
            fh.write("# 标题\n\n## 摘要\n剂量为 42 mg [S:1]，样本量 n=30 [S:1]。\n\n## 参考文献\n[C:1] Author A. T. J 2020. DOI unknown\n")
        ev = validate_evidence(os.path.join(out3, "manuscript.md"),
                               os.path.join(work3, "material_index.json"), work3)
        results["evidence_ok"] = ev["ok"]
        assert ev["ok"]
        chk = check_consistency(os.path.join(out3, "manuscript.md"),
                                os.path.join(work3, "material_index.json"), work3)
        results["check_ran"] = isinstance(chk, dict)
        m = merge_reports(os.path.join(out3, "result.json"), work3)
        results["merge_status"] = m["status"]
        assert m["status"] == "complete"

        return {"ok": True, "results": results}
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    rep = selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep.get("ok") else 1)
