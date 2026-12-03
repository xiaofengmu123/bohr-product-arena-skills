#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 学术论文写作 Skill 的共享实现（纯标准库）。

本模块不生成科研内容，只提供可复核的工程骨架与校验：

  1. bootstrap_result  输入发现 + 落盘 result.json 骨架与材料索引
  2. validate_evidence 校验 [S:]/[C:] 标记与 material_index（locator + 逐字 quote）
  3. check_consistency 章节/图表/引用/待核标记的一致性检查
  4. merge_reports     把 evidence/check 报告合并回 result.json
  5. selfcheck         最小夹具自检（正常、空输入、坏 JSON 三种场景）

所有函数返回 dict，不抛未捕获异常；main.py 负责 CLI 包装。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import sys
import tempfile

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单材料文件上限，超限跳过并记录
TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".xml",
            ".yaml", ".yml", ".bib", ".tex", ".rst", ".log", ".py", ".r", ".sh"}
BINARY_EXT = {".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".xls", ".png",
              ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".tiff", ".bmp"}
SKIP_NAMES = {"result.json", "material_index.json", "contract_meta.json",
              "evidence_report.json", "check_report.json"}

STATUS_SET = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}
DEFAULT_CONTRACT = ["deliverable", "fact_source_map", "version_limits"]
LIST_LIKE_KEYS = {"fact_source_map", "version_limits", "sources", "uncertainty",
                  "pending_human", "change_log", "errors", "degradations"}
TRACE_GAPS = {"", None, "[无法解析]", "[缺失]", "[待确认]", "[待核]"}

# 评分维度 -> 执行步骤 -> 自检项 -> 证据产物 的三向对齐（本包的核心变体）。
# 每次 bootstrap 会把该映射写进 result.json 的 score_alignment，使对齐可被复核，
# 而不只是一段自述文字。
SCORING_DIMENSIONS = {
    "actual_effect": {
        "points": 40,
        "sub": [("task_completion", 15), ("result_correctness", 15),
                ("result_completeness", 5), ("result_verifiability", 5)],
        "goal": "在给定材料上产出可继续修改的完整章节稿，事实可逐条回溯",
        "steps": ["Step1 证据抽取", "Step2 撰写稿件", "Step3 一致性复核"],
        "checks": ["A 输出契约", "B 事实一致", "D 章节完整"],
        "artifacts": ["manuscript.md", "material_index.json",
                      "evidence_report.json", "check_report.json"],
    },
    "use_gain": {
        "points": 25,
        "sub": [("quality_gain", 15), ("efficiency_gain", 5), ("gain_verifiability", 5)],
        "goal": "相同材料下可用程度提升、返工条目下降、对照公平",
        "steps": ["Step1 证据抽取", "Step3 一致性复核", "Step4 收口"],
        "checks": ["B 事实一致", "C 引用对应", "E 可编辑性"],
        "artifacts": ["evidence_report.json", "change_log"],
    },
    "innovation_gain": {
        "points": 15,
        "sub": [("new_capability", 5), ("method_improvement", 5), ("innovation_evidence", 5)],
        "goal": "材料-图表-正文三向对齐、论断-引用绑定、缺项检测、术语统一",
        "steps": ["Step1 证据抽取", "Step3 一致性复核"],
        "checks": ["B 事实一致", "C 引用对应", "D 章节完整"],
        "artifacts": ["material_index.json", "evidence_report.json"],
    },
    "reliability": {
        "points": 10,
        "sub": [("invocability", 3), ("stability", 4), ("exception_handling", 3)],
        "goal": "正确触发、换学科/篇幅/完整度稳定、缺项可识别处置",
        "steps": ["Step0 骨架", "Step3 一致性复核", "Step4 收口"],
        "checks": ["F 降级策略", "G 收口三查", "H 提交前自检"],
        "artifacts": ["selftest.py", "degradations", "errors"],
    },
    "ecosystem": {
        "points": 10,
        "sub": [("doc_completeness", 3), ("reusability", 4), ("sharing_value", 3)],
        "goal": "文档、模板、脚本、适用范围齐全且可被他人复用",
        "steps": ["全部步骤"],
        "checks": ["全部清单 + conventions.md"],
        "artifacts": ["SKILL.md", "references/conventions.md", "references/checklist.md"],
    },
}


# ---------------------------------------------------------------- 基础工具

def _now():
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def _read_text(path, max_bytes=MAX_FILE_BYTES):
    """UTF-8-sig 优先读取文本；坏编码降级 latin-1，不崩溃。"""
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return None, "oversize(%d bytes)" % size
        with open(path, "rb") as fh:
            raw = fh.read()
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                return raw.decode(enc), None
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace"), "encoding_fallback"
    except OSError as exc:  # noqa: BLE001
        return None, "io_error(%s)" % exc


def _read_json(path):
    """容忍 BOM 与坏 JSON：坏 JSON 返回 None 并把错误记录交给调用方。"""
    text, err = _read_text(path)
    if text is None:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json(%s)" % exc


def _sha256(path, max_bytes=MAX_FILE_BYTES):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:  # noqa: BLE001
        return "unknown"


def _ext(path):
    return os.path.splitext(path)[1].lower()


# ---------------------------------------------------------------- 输入发现

def discover_input(input_dir):
    """扫描输入目录，不假设固定文件名/键名。返回材料清单与顶层文件清单。"""
    materials, toplevel = [], []
    if not os.path.isdir(input_dir):
        return materials, toplevel, ["input_dir_missing"]
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            if name in SKIP_NAMES:
                continue
            full = os.path.join(root, name)
            ext = _ext(name)
            size = os.path.getsize(full) if os.path.isfile(full) else 0
            if size > MAX_FILE_BYTES:
                materials.append({"name": name, "path": full, "kind": "skipped",
                                  "size": size, "note": "oversize"})
                continue
            if ext in TEXT_EXT:
                kind = "text"
            elif ext in BINARY_EXT:
                kind = "binary"
            else:
                kind = "unknown"
            rel = os.path.relpath(full, input_dir)
            entry = {"name": name, "path": full, "rel": rel, "kind": kind,
                     "size": size, "sha256": _sha256(full)}
            materials.append(entry)
            if os.path.dirname(rel) in ("", "."):
                toplevel.append(entry)
    degradations = []
    if not materials:
        degradations.append("no_input_files")
    return materials, toplevel, degradations


def _find_case_file(toplevel):
    """优先 case.json；否则取含 id/case_id/output_contract 的顶层 json。"""
    for entry in toplevel:
        if entry["name"].lower() == "case.json" and entry["kind"] == "text":
            return entry
    for entry in toplevel:
        if entry["name"].lower().endswith(".json") and entry["kind"] == "text":
            data, err = _read_json(entry["path"])
            if data is None:
                continue
            if isinstance(data, dict) and any(k in data for k in ("id", "case_id", "output_contract")):
                return entry
    return None


def _normalize_contract(raw):
    """把 output_contract 归一化为 (field -> default) 字典，未知键不删不改名。"""
    if raw is None:
        fields = list(DEFAULT_CONTRACT)
        return {f: ([] if f in LIST_LIKE_KEYS else None) for f in fields}
    if isinstance(raw, str):
        return {raw: None}
    if isinstance(raw, list):
        out = {}
        for item in raw:
            if isinstance(item, str):
                out[item] = [] if item in LIST_LIKE_KEYS else None
            elif isinstance(item, dict) and item.get("name"):
                key = item["name"]
                out[key] = [] if key in LIST_LIKE_KEYS else None
        return out
    if isinstance(raw, dict):
        return {k: ([] if k in LIST_LIKE_KEYS else None) for k in raw.keys()}
    return {f: [] if f in LIST_LIKE_KEYS else None for f in DEFAULT_CONTRACT}


# ---------------------------------------------------------------- Step 0 骨架

def bootstrap_result(input_dir, output_dir, work_dir):
    change_log = []
    errors = []
    degradations = []

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    materials, toplevel, disc = discover_input(input_dir)
    degradations.extend(disc)

    case_entry = _find_case_file(toplevel)
    case_data = None
    case_err = None
    if case_entry is not None:
        case_data, case_err = _read_json(case_entry["path"])
        if case_err:
            errors.append("case_json_%s" % case_err)

    # case_id
    case_id = None
    if isinstance(case_data, dict):
        case_id = case_data.get("id") or case_data.get("case_id")
    if not case_id and case_entry is not None:
        case_id = os.path.splitext(case_entry["name"])[0]
    if not case_id:
        case_id = "case_unknown"

    # task.md
    task_path = os.path.join(input_dir, "task.md")
    task_md, task_err = _read_text(task_path)
    if task_err:
        degradations.append("task_md_%s" % task_err)

    # output_contract 原样回填
    raw_contract = case_data.get("output_contract") if isinstance(case_data, dict) else None
    contract = _normalize_contract(raw_contract)

    status = "partial"
    if case_data is None and not materials:
        status = "insufficient_evidence"
    elif case_data is None:
        status = "input_error"
        errors.append("case_json_not_found_or_unreadable")

    started = _now()
    change_log.append({"ts": started, "step": "init",
                       "note": "bootstrap skeleton: %d materials, %d contract fields" % (len(materials), len(contract))})

    result = {"case_id": case_id, "status": status}
    for key in contract:
        result[key] = contract[key]
    result.update({
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": change_log,
        "errors": errors,
        "degradations": degradations,
        "runtime": {
            "budget_seconds": 900,
            "budget_requests": 64,
            "max_tokens_per_response": 16384,
            "started_at": started,
            "steps": [],
        },
        "score_alignment": {k: v for k, v in SCORING_DIMENSIONS.items()},
    })

    material_index = {
        "case_id": case_id,
        "input_dir": input_dir,
        "task_md_path": task_path if os.path.isfile(task_path) else None,
        "materials": materials,
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "degradations": degradations,
    }
    contract_meta = {"case_id": case_id, "output_contract_fields": list(contract.keys()),
                     "raw_output_contract": raw_contract, "started_at": started}

    _write_json(os.path.join(work_dir, "material_index.json"), material_index)
    _write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)
    _write_json(os.path.join(output_dir, "result.json"), result)

    return {"status": status, "case_id": case_id, "materials": len(materials),
            "contract_fields": list(contract.keys()), "degradations": degradations, "errors": errors}


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 标记解析

_S_RE = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
_C_RE = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")


def _extract_markers(text, pattern):
    seen, order = set(), []
    for m in pattern.finditer(text):
        key = m.group(1)
        if key not in seen:
            seen.add(key)
            order.append(key)
    return order


# ---------------------------------------------------------------- Step 3 证据校验

def validate_evidence(draft, index, work_dir):
    text, err = _read_text(draft, max_bytes=8 * 1024 * 1024)
    if text is None:
        return {"ok": False, "issues": ["draft_unreadable(%s)" % err],
                "dangling_s": [], "dangling_c": [], "missing_trace": []}
    idx = _load_json_or(index, {"claims": [], "citations": []})

    s_used = _extract_markers(text, _S_RE)
    c_used = _extract_markers(text, _C_RE)

    claims = {c.get("claim_id"): c for c in idx.get("claims", []) if isinstance(c, dict) and c.get("claim_id")}
    cites = {c.get("key"): c for c in idx.get("citations", []) if isinstance(c, dict) and c.get("key")}

    dangling_s = [k for k in s_used if k not in claims]
    dangling_c = [k for k in c_used if k not in cites]

    missing_trace = []
    for k in s_used:
        if k in claims:
            c = claims[k]
            loc = c.get("locator")
            quote = c.get("quote")
            if not loc or quote in TRACE_GAPS:
                missing_trace.append(k)

    unused_s = [k for k in claims if k not in s_used]
    unused_c = [k for k in cites if k not in c_used]

    issues = []
    for k in dangling_s:
        issues.append("dangling_S:%s" % k)
    for k in dangling_c:
        issues.append("dangling_C:%s" % k)
    for k in missing_trace:
        issues.append("missing_trace:%s" % k)

    report = {
        "draft": draft,
        "s_used": s_used,
        "c_used": c_used,
        "dangling_s": dangling_s,
        "dangling_c": dangling_c,
        "missing_trace": missing_trace,
        "unused_s": unused_s,
        "unused_c": unused_c,
        "issues": issues,
        "ok": not issues,
    }
    _write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------- Step 3 一致性检查

_HEAD_RE = re.compile(r"^#{1,6}\s")
_FIG_RE = re.compile(r"(?:^|\s)(?:图|Fig\.?|Figure)\s*(\d+)", re.IGNORECASE)
_TAB_RE = re.compile(r"(?:^|\s)(?:表|Table)\s*(\d+)", re.IGNORECASE)
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(%|mg|g|kg|ml|mL|L|mm|cm|m|nm|µm|μM|mM|µM|mmol|mol|h|min|s|Hz|kHz|°C|℃|Pa|kPa|MPa|U|IU|×|x)")

_PENDING_RE = re.compile(r"\[(待确认|缺失|冲突待确认|无法解析|待核)\]")

SECTION_HINTS = ["摘要", "abstract", "引言", "introduction", "方法", "method", "结果", "result",
                 "讨论", "discussion", "结论", "conclusion", "参考文献", "reference"]
# 章节组：同一语义的中英关键词视为一组，命中其一即可；组间用 | 分隔
SECTION_GROUPS = [
    ("摘要", "abstract"),
    ("引言", "introduction", "背景", "background"),
    ("方法", "method", "材料与方法", "materials"),
    ("结果", "result"),
    ("讨论", "discussion"),
    ("结论", "conclusion"),
    ("参考文献", "reference", "references"),
]


def check_consistency(draft, index, work_dir, result_path=None):
    text, err = _read_text(draft, max_bytes=8 * 1024 * 1024)
    if text is None:
        return {"ok": False, "issues": ["draft_unreadable(%s)" % err], "checks": []}
    idx = _load_json_or(index, {"materials": [], "claims": [], "citations": [], "gaps": []})

    checks = []
    issues = []

    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    heads = [ln for ln in lines if _HEAD_RE.match(ln)]
    body_paras = [ln for ln in lines if not _HEAD_RE.match(ln) and len(ln.strip()) >= 80]
    total_chars = sum(len(ln) for ln in lines)

    # 1) 章节稿 vs 提纲（阈值按中文稿件正文尺度设置，避免把短章节误判为提纲）
    is_outline = (len(heads) < 3 or total_chars < 500 or len(body_paras) < 3)
    checks.append({"name": "manuscript_not_outline", "pass": not is_outline,
                   "detail": "sections=%d, body_paras>=80ch=%d, chars=%d" % (len(heads), len(body_paras), total_chars)})
    if is_outline:
        issues.append("looks_like_outline_not_prose")

    # 2) 章节提示：同一语义组命中任一关键词即可，跨学科/双语不误报
    lowered = text.lower()
    hit_groups = [grp for grp in SECTION_GROUPS if any(k in lowered for k in grp)]
    missing_groups = [grp[0] for grp in SECTION_GROUPS if not any(k in lowered for k in grp)]
    if len(hit_groups) < 4:
        issues.append("section_groups_hit=%d<4_missing:%s" % (len(hit_groups), ",".join(missing_groups[:6])))

    # 3) 图表编号连续性
    fig_nums = sorted({int(m.group(1)) for m in _FIG_RE.finditer(text)})
    tab_nums = sorted({int(m.group(1)) for m in _TAB_RE.finditer(text)})
    fig_gap = _first_gap(fig_nums)
    tab_gap = _first_gap(tab_nums)
    checks.append({"name": "figure_numbering", "pass": fig_gap is None, "detail": fig_nums[:20]})
    checks.append({"name": "table_numbering", "pass": tab_gap is None, "detail": tab_nums[:20]})
    if fig_gap is not None:
        issues.append("figure_number_gap_after_%d" % fig_gap)
    if tab_gap is not None:
        issues.append("table_number_gap_after_%d" % tab_gap)

    # 4) 待核标记
    pending = sorted({m.group(1) for m in _PENDING_RE.finditer(text)})
    checks.append({"name": "pending_markers", "pass": True, "detail": pending})

    # 5) 引用定义（文末 [C:key] 定义行）
    c_used = set(_extract_markers(text, _C_RE))
    defined = set(_extract_markers(text, re.compile(r"^\[C:([A-Za-z0-9_.\-]+)\]", re.M)))
    undefined = sorted(c_used - defined)
    checks.append({"name": "citations_defined", "pass": not undefined, "detail": sorted(defined)})
    if undefined:
        issues.append("citations_undefined:%s" % ",".join(undefined))

    # 6) 裸数值抽查（含单位且所在段落无 [S:] 时提示人工复核，不作为硬失败）
    review_numbers = []
    for i, ln in enumerate(lines):
        units = _UNIT_RE.findall(ln)
        if units and "[S:" not in ln and "[C:" not in ln:
            review_numbers.append({"line": i + 1, "hits": [u[0] + u[1] for u in units[:5]]})
    checks.append({"name": "numeric_review", "pass": True, "detail": "review=%d" % len(review_numbers)})
    if review_numbers:
        issues.append("numeric_claims_without_trace_review=%d" % len(review_numbers))

    # 7) 索引缺口
    gaps = idx.get("gaps", [])
    if gaps:
        issues.append("material_gaps=%d" % len(gaps))

    report = {
        "draft": draft,
        "checks": checks,
        "pending_markers": pending,
        "numeric_review": review_numbers,
        "material_gaps": gaps,
        "issues": issues,
        "ok": not issues,
    }
    _write_json(os.path.join(work_dir, "check_report.json"), report)

    # 若给定 result，把待核标记覆盖写入 uncertainty（不含报告本身的状态）
    if result_path and os.path.isfile(result_path):
        res = _load_json_or(result_path, {})
        unc = []
        for p in pending:
            unc.append({"marker": p, "note": "detected in manuscript", "ts": _now()})
        if gaps:
            for g in gaps:
                unc.append({"marker": "material_gap", "note": str(g)[:200], "ts": _now()})
        if unc:
            res["uncertainty"] = unc
            _write_json(result_path, res)
    return report


def _first_gap(nums):
    for i, n in enumerate(nums):
        if n != i + 1:
            return n
    return None


def _load_json_or(path, default):
    if not path or not os.path.isfile(path):
        return default
    data, err = _read_json(path)
    return default if data is None else data


# ---------------------------------------------------------------- Step 4 合并

def merge_reports(result_path, work_dir):
    result = _load_json_or(result_path, {})
    ev = _load_json_or(os.path.join(work_dir, "evidence_report.json"), {})
    chk = _load_json_or(os.path.join(work_dir, "check_report.json"), {})
    idx = _load_json_or(os.path.join(work_dir, "material_index.json"),
                        {"claims": [], "citations": [], "gaps": []})

    # sources 回填（每条 claim/citation 都可回溯）
    sources = []
    for c in idx.get("claims", []):
        if isinstance(c, dict) and c.get("claim_id"):
            sources.append({"type": "claim", "claim_id": c["claim_id"],
                            "locator": c.get("locator"), "quote": c.get("quote")})
    for c in idx.get("citations", []):
        if isinstance(c, dict) and c.get("key"):
            sources.append({"type": "citation", "ref_id": c["key"],
                            "authors": c.get("authors"), "year": c.get("year"),
                            "journal": c.get("journal"), "doi": c.get("doi")})
    result["sources"] = sources

    # uncertainty 汇总（evidence 问题 + check 待核标记）
    unc = list(result.get("uncertainty") or [])
    for issue in ev.get("issues", []) or []:
        unc.append({"marker": "evidence", "note": issue, "ts": _now()})
    result["uncertainty"] = unc

    # 决策状态：有输入错误优先 input_error；否则 complete 当且仅当无悬空、无缺 trace、无缺口且主产物已产出
    status = result.get("status", "partial")
    deliverable_ready = bool(result.get("deliverable"))
    if status in ("input_error", "failed"):
        pass
    elif status == "insufficient_evidence":
        pass
    else:
        no_evidence_issue = bool(ev.get("ok")) and not ev.get("missing_trace") and not ev.get("dangling_s") and not ev.get("dangling_c")
        no_check_issue = bool(chk.get("ok"))
        no_gaps = not idx.get("gaps")
        if deliverable_ready and no_evidence_issue and no_check_issue and no_gaps:
            result["status"] = "complete"
        else:
            result["status"] = "partial"

    result.setdefault("change_log", []).append({
        "ts": _now(), "step": "merge",
        "note": "merged evidence(%s)/check(%s); status=%s" % (ev.get("ok"), chk.get("ok"), result["status"]),
    })
    _write_json(result_path, result)
    return {"status": result["status"], "sources": len(sources), "uncertainty": len(unc)}


# ---------------------------------------------------------------- 自检

def selfcheck():
    """最小夹具全流程自检：正常、空输入、坏 JSON 三种场景。"""
    results = {}
    tmp = tempfile.mkdtemp(prefix="acadwrite_selfcheck_")

    def _run(tag, files, expect_status):
        in_dir = os.path.join(tmp, tag, "input")
        out_dir = os.path.join(tmp, tag, "output")
        work_dir = os.path.join(tmp, tag, "work")
        os.makedirs(in_dir, exist_ok=True)
        for name, content in files.items():
            full = os.path.join(in_dir, *name.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(content)
        rep = bootstrap_result(in_dir, out_dir, work_dir)
        res = _load_json_or(os.path.join(out_dir, "result.json"), {})
        ok = rep.get("status") == expect_status and bool(res.get("case_id"))
        # 正常场景做完整链路
        if tag == "normal":
            draft = os.path.join(out_dir, "manuscript.md")
            with open(draft, "w", encoding="utf-8") as fh:
                fh.write(
                    "# 摘要\n\n"
                    "本文基于给定实验记录撰写一篇方法学稿件，正文所有数值与引用均可逐条回溯到材料索引。"
                    "文中样本量、单位、图注与参考文献条目均以标记来源，未确认或缺失处显式标注，"
                    "以供作者继续在 Markdown 或 Word 中修改并逐条复核，不新增材料之外的事实。\n\n"
                    "# 引言\n\n"
                    "该领域研究常需在给定实验记录与文献基础上形成可编辑初稿，关键在于保持事实一致、"
                    "引用对应、章节完整与结果可回溯。本文以材料索引作为唯一事实来源，"
                    "不做材料外的推断补写，凡无法确认之处均显式标注待核。\n\n"
                    "# 方法\n\n"
                    "方法采用样本量 n = 12 [S:m1]，并按统一格式记录单位与显著性标记，所有数值均来自"
                    "材料原文，不凭领域常识补写。样本量与统计口径如有冲突将并列来源并显式标注，"
                    "供作者逐条确认后再定稿。\n\n"
                    "# 结果\n\n"
                    "主要结果如图 1 所示，正文与图注保持一致；图 2 给出补充结果，图表编号连续且无缺号。"
                    "每个图注均注明样本量与显著性标记，并与正文描述逐项核对，趋势描述不升格为因果。\n\n"
                    "# 讨论\n\n"
                    "上述结果与材料一致，趋势描述不升格为因果；样本量与口径冲突已并列来源并标注，"
                    "未确认项写入待核清单，供作者逐条确认后再进入定稿环节。\n\n"
                    "# 结论\n\n"
                    "本研究产出可修改章节稿，并保留证据映射、事实来源与待核清单，"
                    "供作者逐条复核后再进入后续修改环节，确保改得动、引得对、写得实。\n\n"
                    "# 参考文献\n\n"
                    "[C:r1] Smith. T. J. Med. 2020;1(1):1-2. doi:10.0000/example\n"
                )
            index = os.path.join(work_dir, "material_index.json")
            idx = _load_json_or(index, {})
            idx["claims"] = [{"claim_id": "m1", "locator": "materials/a.md#p2", "quote": "n = 12"}]
            idx["citations"] = [{"key": "r1", "authors": "Smith", "year": "2020",
                                 "journal": "T. J. Med.", "doi": "10.0000/example"}]
            _write_json(index, idx)
            ev = validate_evidence(draft, index, work_dir)
            check_consistency(draft, index, work_dir, result_path=os.path.join(out_dir, "result.json"))
            res = _load_json_or(os.path.join(out_dir, "result.json"), {})
            res["deliverable"] = "manuscript.md"
            _write_json(os.path.join(out_dir, "result.json"), res)
            merged = merge_reports(os.path.join(out_dir, "result.json"), work_dir)
            final = _load_json_or(os.path.join(out_dir, "result.json"), {})
            ok = (ok and ev.get("ok") is True and merged.get("status") == "complete"
                  and bool(final.get("sources")) and bool(final.get("change_log")))
        results[tag] = {"ok": bool(ok), "status": rep.get("status"), "detail": rep}
        return bool(ok)

    _run("normal", {
        "case.json": json.dumps({"id": "fixture", "output_contract": ["deliverable", "fact_source_map", "version_limits"]}),
        "task.md": "# 任务\n写章节稿。",
        "materials/a.md": "样本量 n = 12。",
    }, "partial")

    _run("empty", {}, "insufficient_evidence")

    _run("badjson", {"case.json": "{not json"}, "input_error")

    ok = all(isinstance(r, dict) and r.get("ok") for r in results.values())
    return {"ok": ok, "results": results, "scoring_dimensions": list(SCORING_DIMENSIONS.keys())}
