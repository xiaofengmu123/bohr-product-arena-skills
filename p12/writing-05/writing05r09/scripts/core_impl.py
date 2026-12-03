#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 讨论起草（防冗余防御性表达）Skill 的共享实现（纯标准库）。

被 main.py 与 selftest.py 复用。本模块不生成任何科研内容，只负责：
- 输入发现与骨架落盘（init）
- 证据溯源校验（evidence：locator + 逐字 quote）
- 防御性表达审计（audit：hedge 候选识别，并判断是否溯源到有据限定）
- 一致性检查（check：干净交付稿、字数、状态诚实）
- 报告合并（merge：回填 sources/uncertainty/pending_human/version_limits/change_log）
- 最小夹具自检（selfcheck）

关键设计：正文先在 /app/work/draft_annotated.md 中以 [S:claim_id] 做内部溯源，
再经 strip 去除标注生成 /app/output/discussion.md 干净交付稿（不含来源表/自评表）。
所有数值、结论、限定都以 claim_id 挂回 material_index.json 的 locator + 逐字 quote。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time

# ---------------------------------------------------------------- 常量 ----
DEFAULT_CONTRACT_FIELDS = ["deliverable", "fact_source_map", "version_limits"]
FIXED_RESULT_FIELDS = ["status", "sources", "uncertainty", "pending_human", "change_log"]
META_RESULT_FIELDS = ["errors", "degradations", "runtime"]

# 主张的认知状态（epistemic status），是"分清事实/待核实/未来建议"的核心分类。
EPISTEMIC_TYPES = [
    "observed",            # 研究事实/观测结果：材料直接记录
    "interpreted",         # 基于观测的解读/推断
    "unverified_question", # 待核实问题：提纲中的"会不会还有别的因素"
    "future_work",         # 未来建议
    "limitation",          # 真实限制：材料明确报告的
    "boundary",            # 设计边界/适用条件/纳入排除标准
    "negative_result",     # 阴性结果：实际观测到"无效应/无差异"
    "comparison",          # 与既往工作/文献对照（材料提供）
    "literature",          # 文献陈述（材料提供）
]

# 这些认知状态是"必要限定"，允许保留 hedge，不视为冗余防御。
KEEP_EPISTEMIC = {
    "limitation", "boundary", "negative_result",
    "observed", "interpreted", "comparison",
}

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[._\-/][A-Za-z0-9]+)*")
MARKER_RE = re.compile(r"\[S:([A-Za-z0-9_\-]+)\]")
CITE_RE = re.compile(r"\[C:([A-Za-z0-9_\-]+)\]")
STRIP_RE = re.compile(r"\[[SC]:[A-Za-z0-9_\-]+\]")
# 标注去除后可能残留"标点前空格"，清理之，保证交付稿排版干净。
CJK_PUNCT_RE = re.compile(r"[ \t]+([，。！？；：、])")

# 防御性表达候选模式（启发式，只做"候选"标出，不做硬删除）。
# 复合规则：一句话同时命中"未报告/未测量"与"缺陷后果"类词，疑似"待核实问题→缺陷"转化。
COMPOUND_PATTERNS = [
    ("unverified_to_defect_zh", [
        re.compile(r"未报告|未测量|未纳入|未检测|未分析|未收集|未记录|未控制|未评估|"
                   r"未调整|未校正|未考虑|未随访|未随机|未设盲"),
        re.compile(r"缺陷|不足|局限|偏差|偏倚|不可靠|削弱|风险|"
                   r"降低.{0,4}(可信|可靠|稳健|证据)"),
    ]),
    ("unverified_to_defect_en", [
        re.compile(r"\b(not (reported|measured|assessed|controlled|adjusted|collected|"
                   r"analyzed|randomized)|no (adjustment|control|blinding))\b", re.IGNORECASE),
        re.compile(r"\b(limitation|confound|bias|flaw|deficiency|unreliable|undermine|"
                   r"cannot exclude|weakens)\b", re.IGNORECASE),
    ]),
]

DEFENSIVE_PATTERNS = [
    ("hedge_stack_zh", re.compile(r"可能.{0,12}可能|或许|也许|大概|恐怕")),
    ("hedge_stack_en", re.compile(r"\bmay\b.{0,20}\bmay\b|\bmight\b.{0,20}\bmight\b")),
    ("vague_limitation_zh",
     re.compile(r"(样本量|样本|数据量|数据).{0,12}(较小|有限|不足|偏小|偏少)")),
    ("vague_limitation_en",
     re.compile(r"\b(sample|data)\b.{0,20}\b(small|limited|insufficient)\b", re.IGNORECASE)),
    ("apology_zh", re.compile(r"(本研究|本文|我们)?(仅|只是|初步|尚需|有待改进|仍不足以|还有待|谈不上)")),
    ("apology_en",
     re.compile(r"\b(this study|we|the present study)\b.{0,20}\b(only|merely|just)\b",
                re.IGNORECASE)),
    ("reflexive_negation_zh", re.compile(r"(本文|本研究|我们)?(不主张|并不旨在|并非|无意|不是.{0,6}而是)")),
    ("reflexive_negation_en",
     re.compile(r"\b(we do not claim|is not intended to|rather than|not to say)\b",
                re.IGNORECASE)),
    ("hedge_verb_zh", re.compile(r"(有待进一步|不能完全排除|无法排除|尚不明确|有待验证)")),
    ("hedge_verb_en",
     re.compile(r"\b(cannot (fully )?exclude|remains unclear|warrants further)\b",
                re.IGNORECASE)),
]

# 交付稿中不应出现的"来源表/自评表"类段落关键词。
FORBIDDEN_SECTIONS = [
    "来源表", "自评表", "自评", "待核实清单", "给作者的问题",
    "证据映射", "引用清单", "核查清单", "变更记录",
]

TEXT_EXTS = (".md", ".txt", ".json", ".csv", ".tsv", ".html", ".yaml", ".yml", ".xml")


# ---------------------------------------------------------------- 基础 IO ----
def _iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def read_text(path, limit=None):
    """按 utf-8-sig → utf-8 → latin-1 顺序读取文本，失败返回 None。"""
    if not path or not os.path.isfile(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                data = fh.read(limit) if limit else fh.read()
            return data
        except (UnicodeDecodeError, OSError):
            continue
    return None


def write_text(path, text):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def load_json(path):
    txt = read_text(path)
    if txt is None:
        return None
    try:
        return json.loads(txt)
    except (json.JSONDecodeError, ValueError):
        return None


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------- 输入发现 ----
def discover_input(input_dir):
    files = {"case": None, "task": None, "materials": []}
    if not input_dir or not os.path.isdir(input_dir):
        return files
    for root, _dirs, names in os.walk(input_dir):
        for n in sorted(names):
            p = os.path.join(root, n)
            low = n.lower()
            if low in ("case.json", "input.json", "case_input.json") or \
                    (low.startswith("case") and low.endswith(".json")):
                if files["case"] is None:
                    files["case"] = p
            elif low in ("task.md", "task.txt", "instruction.md"):
                if files["task"] is None:
                    files["task"] = p
            elif low.endswith(TEXT_EXTS) or low.endswith(".pdf"):
                files["materials"].append(p)
    return files


def extract_contract(case):
    """从 case.json 取 output_contract 字段名；缺省回退到默认三字段。"""
    oc = None
    if isinstance(case, dict):
        oc = case.get("output_contract") or case.get("outputContract") or case.get("contract")
    if oc is None:
        return list(DEFAULT_CONTRACT_FIELDS)
    if isinstance(oc, dict):
        keys = [k for k in oc if k not in ("__comment__", "description", "notes")]
        return keys or list(DEFAULT_CONTRACT_FIELDS)
    if isinstance(oc, list):
        out = []
        for it in oc:
            if isinstance(it, str):
                out.append(it)
            elif isinstance(it, dict) and it.get("name"):
                out.append(it["name"])
        return out or list(DEFAULT_CONTRACT_FIELDS)
    return list(DEFAULT_CONTRACT_FIELDS)


def _pick_case_id(case, case_path):
    if isinstance(case, dict):
        for k in ("id", "case_id", "challenge_id", "caseId", "name"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if case_path:
        stem = os.path.splitext(os.path.basename(case_path))[0]
        if stem and stem.lower() != "case":
            return stem
    return "unknown"


# ---------------------------------------------------------------- init ----
def bootstrap_result(input_dir, output_dir, work_dir):
    started = time.time()
    rep = {"ok": True, "errors": [], "case_id": None, "contract_fields": [],
           "status": "failed", "input_files": {}}
    for d in (output_dir, work_dir):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            rep["ok"] = False
            rep["errors"].append("无法创建目录 %s: %s" % (d, e))
            return rep

    files = discover_input(input_dir)
    rep["input_files"] = {k: v for k, v in files.items() if k != "materials"} or files
    case = load_json(files["case"]) if files["case"] else None

    if files["case"] and case is None:
        rep["errors"].append("case.json 解析失败，按 input_error 处理")
    case_id = _pick_case_id(case, files["case"])
    contract_fields = extract_contract(case)

    if not files["case"] and not files["materials"]:
        status = "insufficient_evidence"
    elif files["case"] and case is None:
        status = "input_error"
    elif case is None and files["materials"]:
        status = "partial"
    else:
        status = "partial"

    result = {"case_id": case_id, "status": status}
    for f in contract_fields:
        result[f] = None
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = [
        {"ts": _iso_now(), "step": "init", "note": "落盘 partial 骨架（先落盘、再增量）"}
    ]
    result["errors"] = list(rep["errors"])
    result["degradations"] = []
    result["runtime"] = {"started_at": _iso_now(),
                         "seconds": round(time.time() - started, 2)}

    write_json(os.path.join(output_dir, "result.json"), result)

    index = {
        "case_id": case_id,
        "materials": files["materials"],
        "requirements": {
            "style": None,
            "word_count": {"min": None, "max": None},
            "language": None,
            "scope": None,
        },
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"),
               {"contract_fields": contract_fields, "fixed_fields": FIXED_RESULT_FIELDS})

    rep.update({"case_id": case_id, "contract_fields": contract_fields, "status": status})
    return rep


# ---------------------------------------------------------------- evidence ----
def _load_claims_by_id(index):
    claims = (index or {}).get("claims", [])
    return {c.get("claim_id"): c for c in claims if c.get("claim_id")}


def validate_evidence(draft_path, index_path, work_dir):
    rep = {"ok": True, "draft_path": draft_path, "index_path": index_path,
           "dangling_sources": [], "dangling_citations": [], "missing_trace": [],
           "unused_claims": [], "errors": []}
    draft = read_text(draft_path)
    index = load_json(index_path) or {}
    if draft is None:
        rep["ok"] = False
        rep["errors"].append("标注稿不可读：%s" % draft_path)

    claims_by_id = _load_claims_by_id(index)
    cite_keys = set()
    for c in (index.get("citations") or []):
        k = c.get("key") or c.get("ref_id")
        if k:
            cite_keys.add(k)

    if draft:
        s_ids, c_ids = MARKER_RE.findall(draft), CITE_RE.findall(draft)
        for sid in s_ids:
            c = claims_by_id.get(sid)
            if c is None:
                rep["dangling_sources"].append(sid)
                continue
            quote = (c.get("quote") or "").strip()
            locator = (c.get("locator") or "").strip()
            if not quote or quote == "[无法解析]" or not locator:
                rep["missing_trace"].append(sid)
        for cid in c_ids:
            if cid not in cite_keys:
                rep["dangling_citations"].append(cid)
        used = set(s_ids)
        for cid in claims_by_id:
            if cid not in used:
                rep["unused_claims"].append(cid)

    rep["ok"] = not (rep["dangling_sources"] or rep["dangling_citations"] or
                     rep["missing_trace"] or rep["errors"])
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "evidence_report.json"), rep)
    return rep


# ---------------------------------------------------------------- audit ----
def split_sentences(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        for part in re.split(r"(?<=[。！？.!?；;])\s*", line):
            if part.strip():
                out.append(part.strip())
    return out


def audit_draft(draft_path, index_path, work_dir):
    rep = {"ok": True, "flagged": [], "allowed": [], "escalated": [],
           "pattern_counts": {}, "errors": []}
    draft = read_text(draft_path)
    index = load_json(index_path) or {}
    claims_by_id = _load_claims_by_id(index)
    if draft is None:
        rep["ok"] = False
        rep["errors"].append("标注稿不可读：%s" % draft_path)
        write_json(os.path.join(work_dir, "audit_report.json"), rep)
        return rep

    for si, sent in enumerate(split_sentences(draft)):
        matched = []
        for name, pat in DEFENSIVE_PATTERNS:
            m = pat.search(sent)
            if m:
                matched.append({"pattern": name, "span": m.group(0)})
                rep["pattern_counts"][name] = rep["pattern_counts"].get(name, 0) + 1
        for name, pats in COMPOUND_PATTERNS:
            if all(p.search(sent) for p in pats):
                matched.append({"pattern": name, "span": sent[:80]})
                rep["pattern_counts"][name] = rep["pattern_counts"].get(name, 0) + 1
        if not matched:
            continue
        s_ids = MARKER_RE.findall(sent)
        item = {"sentence_index": si, "sentence": sent, "markers": s_ids,
                "patterns": matched}
        if not s_ids:
            item["verdict"] = "untraced"
            item["reason"] = "含防御性候选但无 [S:] 溯源，疑似无据退让，需复核"
            rep["flagged"].append(item)
            continue
        eps = []
        for sid in s_ids:
            c = claims_by_id.get(sid)
            if c and c.get("epistemic"):
                eps.append(c["epistemic"])
        if any(e in ("limitation", "boundary", "negative_result", "observed") for e in eps):
            item["verdict"] = "allowed"
            item["reason"] = "限定已溯源到有据 claim，属必要科学限定，保留"
            rep["allowed"].append(item)
        elif any(e == "unverified_question" for e in eps):
            item["verdict"] = "escalate"
            item["reason"] = "疑似把待核实问题写成缺陷/含糊限定，应改写为未来建议或显式未知"
            rep["escalated"].append(item)
        else:
            item["verdict"] = "review"
            item["reason"] = "含 hedge，但溯源类型不足以证明限定有据，需人工确认"
            rep["flagged"].append(item)

    rep["ok"] = not rep["errors"]
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "audit_report.json"), rep)
    return rep


# ---------------------------------------------------------------- strip ----
def _finalize(text):
    """去标注并清理标点前空格，得到干净交付文本。"""
    return CJK_PUNCT_RE.sub(r"\1", STRIP_RE.sub("", text or ""))


def strip_draft(draft_path, output_path):
    draft = read_text(draft_path)
    if draft is None:
        return {"ok": False, "error": "标注稿不可读：%s" % draft_path}
    clean = _finalize(draft).strip() + "\n"
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    write_text(output_path, clean)
    return {"ok": True, "output": output_path, "word_count": count_words(clean)}


def count_words(text):
    return len(CJK_RE.findall(text)) + len(LATIN_WORD_RE.findall(text))


def _norm(text):
    return re.sub(r"\s+", " ", text or "").strip()


# ---------------------------------------------------------------- check ----
def check_consistency(draft_path, deliverable_path, index_path, result_path, work_dir):
    rep = {"ok": True, "clean_deliverable": True, "markers_in_deliverable": [],
           "forbidden_sections": [], "word_count": None, "word_count_ok": None,
           "draft_deliverable_match": True, "status_ok": True, "errors": []}
    draft = read_text(draft_path)
    deliverable = read_text(deliverable_path)
    index = load_json(index_path) or {}
    result = load_json(result_path) or {}

    if deliverable is None:
        rep["ok"] = False
        rep["clean_deliverable"] = False
        rep["errors"].append("交付稿不可读：%s" % deliverable_path)
    else:
        markers = MARKER_RE.findall(deliverable) + CITE_RE.findall(deliverable)
        rep["markers_in_deliverable"] = markers
        if markers:
            rep["clean_deliverable"] = False
        for sec in FORBIDDEN_SECTIONS:
            if sec in deliverable:
                rep["forbidden_sections"].append(sec)
                rep["clean_deliverable"] = False
        rep["word_count"] = count_words(deliverable)
        wc = ((index.get("requirements") or {}).get("word_count") or {})
        lo, hi = wc.get("min"), wc.get("max")
        if lo is not None or hi is not None:
            lo = lo if lo is not None else 0
            hi = hi if hi is not None else float("inf")
            rep["word_count_ok"] = bool(lo <= rep["word_count"] <= hi)
        else:
            rep["word_count_ok"] = None

    if draft and deliverable:
        rep["draft_deliverable_match"] = _norm(_finalize(draft)) == _norm(deliverable)
        if not rep["draft_deliverable_match"]:
            rep["ok"] = False

    if result.get("status") == "complete" and \
            (deliverable is None or rep["markers_in_deliverable"] or rep["forbidden_sections"]):
        rep["status_ok"] = False
        rep["ok"] = False

    rep["ok"] = rep["ok"] and rep["clean_deliverable"] and \
        rep["draft_deliverable_match"] and not rep["errors"]
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "check_report.json"), rep)
    return rep


# ---------------------------------------------------------------- merge ----
def merge_reports(result_path, work_dir):
    result = load_json(result_path) or {}
    ev = load_json(os.path.join(work_dir, "evidence_report.json")) or {}
    au = load_json(os.path.join(work_dir, "audit_report.json")) or {}
    chk = load_json(os.path.join(work_dir, "check_report.json")) or {}
    idx = load_json(os.path.join(work_dir, "material_index.json")) or {}

    out_dir = os.path.dirname(result_path) or "."
    disc_path = os.path.join(out_dir, "discussion.md")
    deliverable_exists = os.path.isfile(disc_path)
    content = read_text(disc_path) if deliverable_exists else None

    # sources：claim -> locator + 逐字 quote，并标 used。
    unused = set(ev.get("unused_claims") or [])
    sources = []
    for c in (idx.get("claims") or []):
        cid = c.get("claim_id")
        if not cid:
            continue
        sources.append({
            "claim_id": cid,
            "epistemic": c.get("epistemic"),
            "locator": c.get("locator"),
            "quote": c.get("quote"),
            "used": cid not in unused,
        })

    uncertainty = []
    pending_human = []
    for it in (au.get("escalated") or []):
        pending_human.append({"type": "escalated_hedge", "sentence": it["sentence"],
                              "reason": it["reason"]})
    for it in (au.get("flagged") or []):
        pending_human.append({"type": "unresolved_hedge", "sentence": it["sentence"],
                              "reason": it["reason"]})
    for sid in (ev.get("dangling_sources") or []):
        uncertainty.append({"type": "dangling_source", "claim_id": sid})
    for cid in (ev.get("dangling_citations") or []):
        uncertainty.append({"type": "dangling_citation", "key": cid})
    for sid in (ev.get("missing_trace") or []):
        uncertainty.append({"type": "missing_trace", "claim_id": sid})
    for g in (idx.get("gaps") or []):
        uncertainty.append({"type": "gap", "detail": g})
    for c in (idx.get("conflicts") or []):
        pending_human.append({"type": "source_conflict", "detail": c})
    for sec in (chk.get("forbidden_sections") or []):
        uncertainty.append({"type": "forbidden_section", "detail": sec})

    word_count = chk.get("word_count")
    version_limits = {
        "word_count": {
            "min": ((idx.get("requirements") or {}).get("word_count") or {}).get("min"),
            "max": ((idx.get("requirements") or {}).get("word_count") or {}).get("max"),
            "actual": word_count,
            "ok": chk.get("word_count_ok"),
        },
        "style": (idx.get("requirements") or {}).get("style"),
        "language": (idx.get("requirements") or {}).get("language"),
        "scope": (idx.get("requirements") or {}).get("scope"),
        "markers_stripped": not bool(chk.get("markers_in_deliverable")),
    }

    result["case_id"] = result.get("case_id") or (idx.get("case_id") or "unknown")
    result["deliverable"] = {
        "path": "discussion.md",
        "format": "markdown",
        "exists": deliverable_exists,
        "word_count": word_count,
        "compliant": bool(chk.get("clean_deliverable")),
        "content": content,
    }
    result["fact_source_map"] = sources
    result["version_limits"] = version_limits
    result["sources"] = sources
    result["uncertainty"] = uncertainty
    result["pending_human"] = pending_human

    # 状态诚实：全部无悬空/无缺口/无未解决 hedge 且交付稿合规才升 complete。
    clean_evidence = not (ev.get("dangling_sources") or ev.get("dangling_citations") or
                          ev.get("missing_trace"))
    clean_audit = not (au.get("escalated") or au.get("flagged"))
    no_gaps = not (idx.get("gaps"))
    if deliverable_exists and clean_evidence and clean_audit and no_gaps and \
            chk.get("clean_deliverable") is True and chk.get("draft_deliverable_match") is True \
            and (chk.get("word_count_ok") is not False):
        result["status"] = "complete"
    elif deliverable_exists:
        result["status"] = "partial"
    else:
        result["status"] = result.get("status") or "failed"

    result["change_log"] = (result.get("change_log") or []) + [
        {"ts": _iso_now(), "step": "merge", "note": "合并 evidence/audit/check 报告并回填字段"}
    ]
    result["degradations"] = result.get("degradations") or []
    result["runtime"] = result.get("runtime") or {}

    write_json(result_path, result)
    return {"ok": True, "status": result["status"], "result_path": result_path,
            "uncertainty_count": len(uncertainty), "pending_human_count": len(pending_human)}


# ---------------------------------------------------------------- selfcheck ----
def selfcheck():
    rep = {"ok": True, "checks": []}
    base = tempfile.mkdtemp(prefix="disc-skill-selfcheck-")

    def rec(name, cond, detail=""):
        rep["checks"].append({"name": name, "ok": bool(cond), "detail": detail})
        if not cond:
            rep["ok"] = False

    try:
        # 1) 正常流程夹具
        case_dir = os.path.join(base, "input")
        out_dir = os.path.join(base, "output")
        work_dir = os.path.join(base, "work")
        os.makedirs(case_dir, exist_ok=True)
        write_json(os.path.join(case_dir, "case.json"), {
            "id": "C01",
            "output_contract": {"deliverable": {"type": "markdown"},
                                "fact_source_map": {"type": "array"},
                                "version_limits": {"type": "object"}},
        })
        write_text(os.path.join(case_dir, "task.md"), "# 讨论起草（自检夹具）\n")
        write_text(os.path.join(case_dir, "record.md"),
                   "# 研究记录\n## 样本\n共 120 例，随访 6 个月。\n"
                   "## 结果\n干预组缓解率 62%（74/120），对照组 41%（49/120），差异有统计学意义。\n")
        write_text(os.path.join(case_dir, "outline.md"),
                   "# 讨论提纲\n- 主要发现：干预与缓解率升高相关。\n"
                   "- 待核实：是否还有混杂因素未控制。\n- 未来：开展随机对照验证。\n")

        bootstrap_result(case_dir, out_dir, work_dir)

        # 模拟 Step 2：填充 material_index（由 Agent 完成，脚本只负责校验）。
        index = load_json(os.path.join(work_dir, "material_index.json"))
        index["requirements"] = {"style": "讨论正文", "word_count": {"min": 10, "max": 5000},
                                 "language": "zh", "scope": "C01"}
        index["claims"] = [
            {"claim_id": "cl-1", "epistemic": "observed",
             "locator": "record.md#结果", "quote": "干预组缓解率 62%（74/120），对照组 41%（49/120）"},
            {"claim_id": "cl-2", "epistemic": "unverified_question",
             "locator": "outline.md#待核实", "quote": "是否还有混杂因素未控制"},
            {"claim_id": "cl-3", "epistemic": "future_work",
             "locator": "outline.md#未来", "quote": "开展随机对照验证"},
            {"claim_id": "cl-4", "epistemic": "observed",
             "locator": "record.md#样本", "quote": "共 120 例，随访 6 个月"},
        ]
        write_json(os.path.join(work_dir, "material_index.json"), index)

        ann = os.path.join(work_dir, "draft_annotated.md")
        write_text(ann,
                   "# 讨论\n\n本队列随访 6 个月，干预组缓解率高于对照组 [S:cl-1][S:cl-4]。"
                   "该效应来自观察性设计，是否仍有混杂未控制尚待后续随机对照研究明确 [S:cl-2]。"
                   "下一步应开展随机对照试验加以验证 [S:cl-3]。\n")

        strip_draft(ann, os.path.join(out_dir, "discussion.md"))
        validate_evidence(ann, os.path.join(work_dir, "material_index.json"), work_dir)
        audit_draft(ann, os.path.join(work_dir, "material_index.json"), work_dir)
        check_consistency(ann, os.path.join(out_dir, "discussion.md"),
                          os.path.join(work_dir, "material_index.json"),
                          os.path.join(out_dir, "result.json"), work_dir)
        merge_reports(os.path.join(out_dir, "result.json"), work_dir)

        r = load_json(os.path.join(out_dir, "result.json"))
        rec("normal: result.json 可读", r is not None)
        rec("normal: case_id=C01", r and r.get("case_id") == "C01")
        rec("normal: 契约字段齐备", r and all(k in r for k in
            ("deliverable", "fact_source_map", "version_limits")))
        rec("normal: 固定字段齐备", r and all(k in r for k in FIXED_RESULT_FIELDS))
        rec("normal: 状态 complete", r and r.get("status") == "complete",
            "status=" + str(r and r.get("status")))
        rec("normal: 交付稿无 [S:] 标记",
            r and "[S:" not in (r.get("deliverable") or {}).get("content", ""))
        rec("normal: 事实有 locator+quote",
            r and all(s.get("quote") and s.get("locator") for s in r.get("sources", [])))

        # 2) 空输入目录
        empty = os.path.join(base, "empty")
        os.makedirs(empty, exist_ok=True)
        bootstrap_result(empty, os.path.join(base, "out2"), os.path.join(base, "wk2"))
        r2 = load_json(os.path.join(base, "out2", "result.json"))
        rec("empty: 合法 result.json", r2 is not None)
        rec("empty: insufficient_evidence", r2 and r2.get("status") == "insufficient_evidence",
            "status=" + str(r2 and r2.get("status")))

        # 3) 坏 JSON
        bad = os.path.join(base, "bad")
        os.makedirs(bad, exist_ok=True)
        write_text(os.path.join(bad, "case.json"), "{ this is not json")
        bootstrap_result(bad, os.path.join(base, "out3"), os.path.join(base, "wk3"))
        r3 = load_json(os.path.join(base, "out3", "result.json"))
        rec("badjson: 不崩溃且可读", r3 is not None)
        rec("badjson: input_error", r3 and r3.get("status") == "input_error",
            "status=" + str(r3 and r3.get("status")))
    finally:
        import shutil
        shutil.rmtree(base, ignore_errors=True)

    return rep
