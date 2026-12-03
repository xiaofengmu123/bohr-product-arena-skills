#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — discussion-drafting Skill 的共享实现（仅 Python 标准库）。

本模块不生成科研正文，只负责五件事，对应 SKILL.md 的执行流程：

1. 输入发现与鲁棒读取（空输入 / 坏 JSON / 坏编码 / 超大文件 / 缺参数均不崩溃）；
2. 输出契约回填（output_contract 全部键原样回填，未知键不删不改名）；
3. 证据溯源校验（每条 claim 需 locator + 逐字 quote）；
4. 防御性表达审计（无据退让 / 待核实写成缺陷 / 空泛设防 / 疑似编造数值）；
5. 收口一致性检查与报告合并。

设计取舍（本包相对通用写作包的差异）：
- 正文交付"干净讨论稿"，不在正文内嵌 [S:]/[C:] 标记或来源表/自评表；
- 溯源信息全部放 result.json（sources / uncertainty），正文保持可直接编辑；
- 审计以"标记检测 + 轻量交叉核对"产出候选清单，最终判定由模型完成，脚本不替模型下结论。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# 常量与限制（鲁棒性变体的核心）
# --------------------------------------------------------------------------- #
MAX_FILE_BYTES = 2 * 1024 * 1024        # 单文件 2MB，超限跳过并记录
MAX_DIR_DEPTH = 8                       # 目录递归深度上限
MAX_FILES = 300                         # 扫描文件数上限
TEXT_SUFFIXES = {
    ".md", ".markdown", ".txt", ".json", ".jsonl", ".ndjson", ".yaml", ".yml",
    ".csv", ".tsv", ".tex", ".rst", ".text", ".html", ".htm", ".xml", ".bib",
    ".ris", ".py", ".log", ".out",
}
SKIP_DIR_NAMES = {".git", "__pycache__", "node_modules", ".cache", "figures"}

# 防御性表达审计标记（中英双语，覆盖常见科研措辞）
HEDGE_TERMS = [
    "可能", "或许", "也许", "大概", "尚不", "尚难", "尚未", "有待", "仍需", "需进一步",
    "不能排除", "不能完全排除", "仍不明确", "尚不明确", "尚不清楚", "有待证实", "有待验证",
    "需要更多", "缺乏充分", "证据有限", "未能充分", "难以", "未必", "难以排除",
    "may", "might", "could", "possibly", "perhaps", "unclear", "remains unclear",
    "cannot be excluded", "cannot be ruled out", "insufficient", "limited evidence",
    "warrant further", "not fully",
]
DEFECT_TERMS = [
    "缺陷", "不足", "局限", "局限性", "限制", "受限于", "混杂", "偏倚", "样本量", "未控制",
    "未校正", "未纳入", "无法排除", "未测量", "未评估", "回顾性", "小样本", "无法推广",
    "外推", "不具代表性", "未随机", "非随机", "无法确定", "不能确定", "未报告", "未采集",
    "limitation", "limited by", "confound", "confounding", "bias", "sample size",
    "not controlled", "not adjusted", "not measured", "retrospective", "small sample",
    "not generalizable", "cannot rule out", "was not captured", "not reported",
]
SELF_REF = [
    "本研究", "本实验", "该研究", "我们的研究", "本工作", "our study", "this study",
    "we did not", "we were unable", "we could not", "we were not",
]
CLAIM_KINDS = {"fact", "boundary", "negative", "open", "future", "limitation"}
PENDING_MARKERS = ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]", "[未报告]")

# 疑似编造数值：小数 / 带单位的整数 / p 值 / n= / CI
_NUM = r"(?<![A-Za-z0-9_])(?:\d[\d,]*\.\d+|\d[\d,]*)(?!\.[0-9])"
_UNIT = r"(?:%|％|n\s*=|±|±|mg|μg|ug|g|kg|mL|ml|L|mm|cm|nm|μm|um|h|min|s|岁|例|人|倍|次|°C|℃|mmHg|mol|M|kDa|bp|Hz|IU|CI|CI\s*95)"
_NUM_UNIT_RE = re.compile(_NUM + r"\s*" + _UNIT + r"?", re.IGNORECASE)
_PVALUE_RE = re.compile(r"[pP]\s*[=<>≤≥]\s*0?\.\d+")
_N_EQ_RE = re.compile(r"[nN]\s*=\s*\d+")

_CJK = re.compile(r"[\u4e00-\u9fff]")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _norm_num(s: str) -> str:
    """归一化数值用于比对：去掉逗号与空白，小写单位。"""
    return re.sub(r"[\s,]", "", s).lower()


def _numbers_in(text: str):
    """提取文本中疑似科研数值（带单位/小数/p值/n=）。"""
    out = []
    for m in _NUM_UNIT_RE.finditer(text):
        raw = m.group(0).strip()
        if raw and any(ch.isdigit() for ch in raw):
            out.append(raw)
    for m in _PVALUE_RE.finditer(text):
        out.append(m.group(0))
    for m in _N_EQ_RE.finditer(text):
        out.append(m.group(0))
    return out


def safe_read_text(path: str, max_bytes: int = MAX_FILE_BYTES):
    """返回 (text, error)。坏编码回退 gb18030/latin-1，绝不抛异常。"""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", "getsize failed: %s" % exc
    if size == 0:
        return "", None
    if size > max_bytes:
        return "", "file exceeds %d bytes (size=%d)" % (max_bytes, size)
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return "", "read failed: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "decoded with replacement characters"


def atomic_write_text(path: str, text: str) -> str:
    """先写临时文件再替换，避免中途崩溃留下半截产物。返回错误信息或空串。"""
    directory = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(directory, exist_ok=True)
        tmp = os.path.join(directory, ".tmp.%d" % os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
        return ""
    except OSError as exc:
        return "write failed: %s" % exc


def atomic_write_json(path: str, obj) -> str:
    try:
        return atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))
    except (TypeError, ValueError) as exc:
        return "json serialize failed: %s" % exc


def load_json(path: str):
    """返回 (obj_or_None, error)。坏 JSON 不崩溃。"""
    text, err = safe_read_text(path)
    if err and "exceeds" in err:
        return None, err
    try:
        return json.loads(text), ""
    except json.JSONDecodeError as exc:
        return None, "bad json: %s" % exc
    except Exception as exc:  # noqa: BLE001
        return None, "json load failed: %s" % exc


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir: str):
    """有界扫描输入目录，识别 case.json / task.md / 材料文件。"""
    report = {
        "input_dir": os.path.abspath(input_dir),
        "case_json_path": None,
        "task_md_path": None,
        "files": [],
        "errors": [],
        "degradations": [],
    }
    if not os.path.isdir(input_dir):
        report["errors"].append("input dir does not exist: %s" % input_dir)
        return report
    seen = 0

    def _walk(root: str, depth: int):
        nonlocal seen
        if depth > MAX_DIR_DEPTH:
            report["degradations"].append("depth limit reached at %s" % root)
            return
        try:
            entries = sorted(os.listdir(root))
        except OSError as exc:
            report["degradations"].append("listdir failed: %s (%s)" % (root, exc))
            return
        for name in entries:
            if seen >= MAX_FILES:
                report["degradations"].append("file count limit %d reached" % MAX_FILES)
                return
            full = os.path.join(root, name)
            if os.path.islink(full):
                continue
            if os.path.isdir(full):
                if name in SKIP_DIR_NAMES:
                    continue
                _walk(full, depth + 1)
                continue
            if not os.path.isfile(full):
                continue
            seen += 1
            rel = os.path.relpath(full, input_dir)
            suffix = os.path.splitext(name)[1].lower()
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            if suffix not in TEXT_SUFFIXES:
                continue
            entry = {"path": full, "rel": rel, "size": size, "suffix": suffix}
            report["files"].append(entry)
            base = name.lower()
            if base == "case.json" and report["case_json_path"] is None:
                report["case_json_path"] = full
            elif base in ("task.md", "task.txt", "task.json") and report["task_md_path"] is None:
                report["task_md_path"] = full

    _walk(input_dir, 0)
    report["files"].sort(key=lambda d: d["rel"])
    return report


def load_case(input_dir: str):
    """读取 case.json（若存在），返回 (data, meta)。"""
    discovered = discover_inputs(input_dir)
    meta = discovered
    if not discovered["case_json_path"]:
        return None, meta
    data, err = load_json(discovered["case_json_path"])
    if err:
        meta["errors"].append("case.json: %s" % err)
    return data, meta


def extract_output_contract(case_data, meta):
    """从 case.json 的 output_contract 或环境说明文件中发现契约；失败返回空契约。"""
    contract = {}
    source = "not_found"
    errors = []

    if isinstance(case_data, dict):
        for key in ("output_contract", "outputContract", "output"):
            val = case_data.get(key)
            if isinstance(val, dict):
                contract = val
                source = "case.json:%s" % key
                break
    if not contract:
        # 在输入文件内容里寻找 output_contract 键或 output-requirements 文件名
        for entry in meta.get("files", []):
            name = os.path.basename(entry["rel"]).lower()
            if "output-requirements" in name or "output_contract" in name or "contract" in name:
                text, err = safe_read_text(entry["path"])
                if err and "exceeds" in err:
                    continue
                m = re.search(r'"output_contract"\s*:\s*(\{.*?\})\s*[,}]', text or "", re.S)
                if m:
                    try:
                        contract = json.loads(m.group(1))
                        source = entry["rel"]
                        break
                    except json.JSONDecodeError:
                        errors.append("output_contract parse failed in %s" % entry["rel"])
    return contract, source, errors


def extract_requirements(case_data):
    """提取文体 / 字数 / 范围要求，供 check 步骤复核。"""
    req = {}
    if not isinstance(case_data, dict):
        return req
    for key in ("requirements", "output_requirements", "style_requirements"):
        val = case_data.get(key)
        if isinstance(val, dict):
            req.update({k: v for k, v in val.items() if k not in req})
    for key in ("style", "genre", "tone", "audience", "word_count", "word_range",
                "length", "scope", "word_limit", "min_words", "max_words"):
        if key in case_data and key not in req:
            req[key] = case_data[key]
    return req


def pick_case_id(case_data, meta):
    if isinstance(case_data, dict):
        for key in ("id", "case_id", "caseId"):
            val = case_data.get(key)
            if isinstance(val, (str, int)) and str(val).strip():
                return str(val)
    path = meta.get("case_json_path") or meta.get("task_md_path")
    if path:
        base = os.path.splitext(os.path.basename(path))[0]
        if base and base.lower() != "task":
            return base
    return "unknown"


# --------------------------------------------------------------------------- #
# Step 0：骨架落盘
# --------------------------------------------------------------------------- #
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    """落盘 result.json 骨架 + material_index.json 骨架 + contract_meta.json。"""
    start = now_iso()
    result = {
        "case_id": "unknown",
        "status": "partial",
        "deliverable": os.path.join(output_dir, "discussion.md"),
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "runtime": {"start": start, "end": None, "seconds": 0},
    }
    case_data, meta = load_case(input_dir)
    result["case_id"] = pick_case_id(case_data, meta)
    result["errors"].extend(meta["errors"])
    result["degradations"].extend(meta["degradations"])

    contract, contract_source, contract_errors = extract_output_contract(case_data, meta)
    result["errors"].extend(contract_errors)

    # 原样回填 output_contract 全部键：缺失值给 null；契约已声明的非空值原样保留
    # （未知键不删不改名）。产出阶段的真实值由 merge 回填。
    for key, val in contract.items():
        if key in result:
            continue
        result[key] = val if val is not None else None

    # 空输入：无 case.json 且无任何材料 → insufficient_evidence
    material_files = [f for f in meta["files"]
                      if f["rel"] not in ("case.json", "task.md") and f["suffix"] != ".json"]
    if case_data is None and not material_files:
        result["status"] = "insufficient_evidence"
        result["uncertainty"].append({
            "item": "no case material found", "kind": "missing_input",
            "disposition": "cannot draft discussion without material",
        })

    result["change_log"].append({
        "ts": now_iso(), "step": "init",
        "note": "bootstrap skeleton written; contract source=%s" % contract_source,
    })

    contract_meta = {
        "contract": contract,
        "contract_source": contract_source,
        "requirements": extract_requirements(case_data),
        "input_files": [{"rel": f["rel"], "size": f["size"]} for f in meta["files"]],
        "case_json_path": meta["case_json_path"],
        "task_md_path": meta["task_md_path"],
    }
    index_scaffold = {
        "case_id": result["case_id"],
        "claims": [],
        "outline_points": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "_instructions": (
            "由模型按 SKILL.md Step 1 填充：每条 claim 必含 claim_id / kind(fact|boundary|"
            "negative|open|future|limitation) / text / locator / quote(材料逐字原文)。"
        ),
    }

    errs = []
    errs.append(atomic_write_json(os.path.join(output_dir, "result.json"), result))
    errs.append(atomic_write_json(os.path.join(work_dir, "material_index.json"), index_scaffold))
    errs.append(atomic_write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta))
    errs = [e for e in errs if e]
    for e in errs:
        result["errors"].append(e)
        result["degradations"].append("bootstrap write issue: %s" % e)
    result["runtime"]["end"] = now_iso()
    result["runtime"]["seconds"] = 0
    return result


# --------------------------------------------------------------------------- #
# 证据溯源校验
# --------------------------------------------------------------------------- #
def load_index(index_path: str):
    if not index_path:
        return {}, "index path not provided"
    data, err = load_json(index_path)
    if data is None:
        return {}, err
    return data, ""


def validate_evidence(draft_path: str, index_path: str, work_dir: str):
    """校验：每条 claim 有 locator + quote；草稿中的数值可在索引逐字 quote 中找到。"""
    index, err = load_index(index_path)
    report = {
        "ok": True, "step": "evidence",
        "claims_total": 0, "claims_missing_locator": [], "claims_missing_quote": [],
        "unmatched_numbers": [], "dangling_markers": [], "errors": [],
    }
    if err:
        report["ok"] = False
        report["errors"].append(err)
        return report
    claims = index.get("claims", [])
    report["claims_total"] = len(claims)
    seen_ids = set()
    for i, c in enumerate(claims):
        cid = c.get("claim_id") or c.get("id") or ("claim_%d" % i)
        if cid in seen_ids:
            report["errors"].append("duplicate claim_id %s" % cid)
        seen_ids.add(cid)
        if not c.get("locator"):
            report["claims_missing_locator"].append(cid)
        if not (c.get("quote") or "").strip():
            report["claims_missing_quote"].append(cid)
        kind = c.get("kind")
        if kind and kind not in CLAIM_KINDS:
            report["errors"].append("claim %s has unknown kind %r" % (cid, kind))

    # 草稿数值比对：先归一化索引中所有 quote 的数值
    quote_pool = " ".join((c.get("quote") or "") for c in claims)
    quote_norms = {_norm_num(n) for n in _numbers_in(quote_pool)}
    draft_text, derr = safe_read_text(draft_path)
    if derr and "exceeds" in derr:
        report["errors"].append("draft %s" % derr)
    elif derr:
        report["errors"].append("draft read: %s" % derr)
    else:
        for n in _numbers_in(draft_text):
            norm = _norm_num(n)
            if norm and norm not in quote_norms and not any(c.isalpha() for c in norm[1:]):
                # 仅对"带单位的数值/小数/p值"告警，避免误伤章节号、年份、字数
                if any(ch.isalpha() for ch in n) or "." in n or "=" in n:
                    report["unmatched_numbers"].append(n)
        # 悬空溯源/自评标记（本任务正文应干净，出现即提醒）
        for marker in ("[S:", "[C:", "[待确认]", "[缺失]"):
            if marker in draft_text:
                report["dangling_markers"].append(marker)

    if (report["claims_missing_locator"] or report["claims_missing_quote"]
            or report["unmatched_numbers"] or report["dangling_markers"] or report["errors"]):
        report["ok"] = False
    return report


# --------------------------------------------------------------------------- #
# 防御性表达审计（本包核心）
# --------------------------------------------------------------------------- #
def _split_sentences(text: str):
    """按行 + 句末标点切句，保留真实行号；不把小数 48.2 误当句末。"""
    out = []
    for lineno, line in enumerate((text or "").split("\n"), 1):
        # 先按中英文句末标点切
        parts = re.split(r"(?<=[。！？；!?;])", line)
        for p in parts:
            # 英文句号后跟空格 + 大写才算句末，避免切小数
            subs = re.split(r"(?<=\.)\s+(?=[A-Z])", p)
            for s in subs:
                s = s.strip()
                if s:
                    out.append({"line": lineno, "text": s})
    return out


def _claim_terms(claim):
    """提取 claim 用于匹配的锚：数值 + 最长 CJK 子串（<=12字）。"""
    terms = []
    for n in _numbers_in(claim.get("quote", "") or ""):
        terms.append(_norm_num(n))
    text = claim.get("text", "") or claim.get("quote", "") or ""
    cjk = re.findall(r"[\u4e00-\u9fffA-Za-z]{6,24}", text)
    for t in cjk:
        terms.append(t.lower())
    return terms


def _overlaps(sentence: str, claim) -> bool:
    terms = _claim_terms(claim)
    if not terms:
        return False
    s_low = sentence.lower()
    return any(t and t in s_low for t in terms)


def audit_defensive(draft_path: str, index_path: str, work_dir: str):
    """审计四类冗余防御性表达，产出候选清单供模型判定与回读修订。"""
    index, err = load_index(index_path)
    report = {
        "ok": True, "step": "defensive_audit",
        "downgrade_candidates": [], "upgrade_candidates": [],
        "vague_caveat_candidates": [], "unmatched_numbers": [],
        "supported_defects": [], "errors": [],
    }
    if err:
        report["ok"] = False
        report["errors"].append(err)
        return report
    claims = index.get("claims", [])
    draft, derr = safe_read_text(draft_path)
    if derr:
        report["errors"].append("draft: %s" % derr)
        report["ok"] = False
        return report

    # 数值池
    quote_norms = {_norm_num(n) for c in claims for n in _numbers_in(c.get("quote", "") or "")}

    for sent in _split_sentences(draft):
        text = sent["text"]
        has_defect = any(t in text.lower() for t in DEFECT_TERMS)
        has_hedge = any(t in text.lower() for t in HEDGE_TERMS)
        has_selfref = any(t in text.lower() for t in SELF_REF)
        numbers = _numbers_in(text)

        if has_defect and has_selfref:
            # 待核实项写成缺陷的候选：先看是否与 open claim 重叠
            matched_open = any(_overlaps(text, c) for c in claims if c.get("kind") == "open")
            matched_supported = any(
                _overlaps(text, c)
                for c in claims if c.get("kind") in ("limitation", "boundary", "negative")
            )
            item = {"line": sent["line"], "text": text, "matched_open": matched_open,
                    "matched_reported": matched_supported}
            report["upgrade_candidates"].append(item)
        elif has_defect and has_hedge:
            report["vague_caveat_candidates"].append(
                {"line": sent["line"], "text": text})
        elif has_hedge and numbers:
            matched_fact = any(_overlaps(text, c) for c in claims if c.get("kind") == "fact")
            report["downgrade_candidates"].append(
                {"line": sent["line"], "text": text, "matched_fact": matched_fact,
                 "numbers": numbers})

        # 数值核对
        for n in numbers:
            norm = _norm_num(n)
            if norm and norm not in quote_norms and (any(ch.isalpha() for ch in n)
                                                     or "." in n or "=" in n):
                report["unmatched_numbers"].append(
                    {"line": sent["line"], "value": n})

    # 已报告缺陷（limitation/boundary）中未被草稿覆盖的，可能属于"删除关键边界"风险
    for c in claims:
        if c.get("kind") in ("limitation", "boundary", "negative"):
            if not _overlaps(draft, c):
                report["supported_defects"].append(
                    {"claim_id": c.get("claim_id"), "kind": c.get("kind"),
                     "text": c.get("text", "")[:80]})

    flagged = (report["downgrade_candidates"] or report["upgrade_candidates"]
               or report["vague_caveat_candidates"] or report["unmatched_numbers"]
               or report["supported_defects"])
    report["ok"] = not flagged
    return report


# --------------------------------------------------------------------------- #
# 收口一致性检查
# --------------------------------------------------------------------------- #
def _count_words(text: str):
    cjk = len(_CJK.findall(text))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:[-\'][A-Za-z0-9]+)*", text))
    return {"cjk_chars": cjk, "latin_words": latin, "total_tokens": cjk + latin}


def check_consistency(draft_path: str, index_path: str, work_dir: str, result_path=None):
    """三查：契约可读 / 章节图表与字数 / 溯源与待核标记闭合。"""
    report = {"ok": True, "step": "check", "checks": [], "errors": []}

    def add(ok, name, detail):
        report["checks"].append({"name": name, "ok": ok, "detail": detail})
        if not ok:
            report["ok"] = False

    draft, derr = safe_read_text(draft_path)
    if derr:
        add(False, "draft_readable", derr)
    elif not (draft or "").strip():
        add(False, "draft_nonempty", "discussion draft is empty")
    else:
        add(True, "draft_nonempty", "draft has %d chars" % len(draft))
        wc = _count_words(draft)
        add(True, "word_count", str(wc))

    # 正文不得附来源表/自评表（题目明确要求干净正文）
    if draft:
        for bad in ("来源表", "证据映射", "自评", "Self-evaluation", "Source table",
                    "claim_id", "[S:", "[C:"):
            if bad in draft:
                add(False, "clean_body", "body should not embed %r; move trace to result.json" % bad)
                break
        else:
            add(True, "clean_body", "no embedded trace/self-eval table")

    index, ierr = load_index(index_path)
    if ierr:
        add(False, "index_readable", ierr)
    else:
        claims = index.get("claims", [])
        add(True, "index_readable", "%d claims" % len(claims))
        missing = [c.get("claim_id") for c in claims
                   if not c.get("locator") or not (c.get("quote") or "").strip()]
        add(not missing, "claims_traceable", "missing locator/quote: %s" % (missing or "none"))
        kinds = [c.get("kind") for c in claims if c.get("kind") not in CLAIM_KINDS]
        add(not kinds, "claim_kinds_valid", "invalid kinds: %s" % (kinds or "none"))

    if result_path:
        rdata, rerr = load_json(result_path)
        if rerr or not isinstance(rdata, dict):
            add(False, "result_valid", rerr or "result.json not a dict")
        else:
            add(True, "result_valid", "case_id=%s status=%s" % (
                rdata.get("case_id"), rdata.get("status")))
            missing_contract = [k for k, v in rdata.items()
                                if k not in ("case_id", "status", "deliverable") and v is None]
            add(not missing_contract, "contract_filled",
                "contract keys still null: %s" % (missing_contract or "none"))
            # 待核标记需被 uncertainty 覆盖
            unc_text = json.dumps(rdata.get("uncertainty", []), ensure_ascii=False)
            dangling = [m for m in PENDING_MARKERS if draft and m in draft and m not in unc_text]
            add(not dangling, "pending_covered",
                "pending markers not covered by uncertainty: %s" % (dangling or "none"))

    report["errors"] = report["errors"] or []
    return report


def merge_reports(result_path: str, work_dir: str):
    """把 evidence/audit/check 报告合并回 result.json，回填 sources/uncertainty 并升级状态。"""
    rdata, rerr = load_json(result_path)
    if rdata is None or not isinstance(rdata, dict):
        rdata = {"case_id": "unknown", "errors": [rerr or "result.json unreadable"]}
    rdata.setdefault("sources", [])
    rdata.setdefault("uncertainty", [])
    rdata.setdefault("pending_human", [])
    rdata.setdefault("change_log", [])
    rdata.setdefault("errors", [])
    rdata.setdefault("degradations", [])

    reports = {}
    for step in ("evidence", "defensive_audit", "check"):
        p = os.path.join(work_dir, "%s_report.json" % step)
        data, err = load_json(p)
        if data is None:
            if os.path.exists(p):
                rdata["errors"].append("merge: %s %s" % (step, err))
            continue
        reports[step] = data

    index, _ = load_index(os.path.join(work_dir, "material_index.json"))
    claims = index.get("claims", []) if isinstance(index, dict) else []

    # sources：从索引回填，保留 locator+quote
    src_map = {s.get("claim_id"): s for s in rdata.get("sources", []) if isinstance(s, dict)}
    for c in claims:
        cid = c.get("claim_id")
        if not cid:
            continue
        entry = {
            "claim_id": cid, "kind": c.get("kind"), "text": c.get("text"),
            "locator": c.get("locator"), "quote": c.get("quote"),
        }
        src_map[cid] = entry
    rdata["sources"] = sorted(src_map.values(), key=lambda x: str(x.get("claim_id")))

    # uncertainty：合并三类候选
    unc_items = []
    aud = reports.get("defensive_audit", {})
    for c in aud.get("downgrade_candidates", []):
        unc_items.append({"item": c.get("text"), "kind": "downgrade_candidate",
                          "disposition": "check whether finding was weakened without basis"})
    for c in aud.get("upgrade_candidates", []):
        unc_items.append({"item": c.get("text"), "kind": "open_as_defect",
                          "disposition": "rephrase unverified item as open question, not defect"})
    for c in aud.get("vague_caveat_candidates", []):
        unc_items.append({"item": c.get("text"), "kind": "vague_caveat",
                          "disposition": "remove or replace with specific reported boundary"})
    for n in aud.get("unmatched_numbers", []):
        unc_items.append({"item": str(n), "kind": "unverified_number",
                          "disposition": "confirm against material or remove"})
    for b in aud.get("supported_defects", []):
        unc_items.append({"item": b.get("text"), "kind": "reported_boundary_missing",
                          "disposition": "ensure reported boundary/negative result is retained"})
    rdata["uncertainty"] = unc_items

    # 状态判定
    unresolved = any(
        reports.get(s, {}).get("ok") is False for s in ("evidence", "defensive_audit", "check"))
    deliverable = rdata.get("deliverable") or os.path.join(os.path.dirname(result_path), "discussion.md")
    has_deliverable = os.path.isfile(deliverable) if isinstance(deliverable, str) else False
    if rdata.get("status") == "insufficient_evidence":
        pass
    elif not has_deliverable:
        rdata["status"] = "partial"
    elif unresolved:
        rdata["status"] = "partial"
    else:
        rdata["status"] = "complete"

    rdata["change_log"].append({
        "ts": now_iso(), "step": "merge",
        "note": "merged evidence/audit/check; status=%s; %d sources; %d uncertainty" % (
            rdata["status"], len(rdata["sources"]), len(rdata["uncertainty"])),
    })
    rdata["runtime"]["end"] = now_iso()
    atomic_write_json(result_path, rdata)
    return rdata


# --------------------------------------------------------------------------- #
# 自检（空输入 / 坏 JSON / 缺输入 / 完整流程）
# --------------------------------------------------------------------------- #
def selfcheck():
    import tempfile

    report = {"ok": True, "cases": []}

    def case(name, fn):
        try:
            detail = fn()
            ok = bool(detail.get("ok", True))
        except Exception as exc:  # noqa: BLE001
            detail, ok = {"error": repr(exc)}, False
        report["cases"].append({"name": name, "ok": ok, "detail": detail})
        if not ok:
            report["ok"] = False

    def _empty_input():
        with tempfile.TemporaryDirectory() as root:
            inp = os.path.join(root, "empty_input")
            out = os.path.join(root, "output")
            work = os.path.join(root, "work")
            os.makedirs(inp, exist_ok=True)
            r = bootstrap_result(inp, out, work)
            return {"ok": r.get("status") == "insufficient_evidence",
                    "status": r.get("status")}

    def _bad_json():
        with tempfile.TemporaryDirectory() as root:
            inp = os.path.join(root, "input")
            out = os.path.join(root, "output")
            work = os.path.join(root, "work")
            os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
            with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
                fh.write("{ not valid json")
            with open(os.path.join(inp, "materials", "record.md"), "w", encoding="utf-8") as fh:
                fh.write("# record\n")
            r = bootstrap_result(inp, out, work)
            return {"ok": r.get("status") in ("partial", "input_error"),
                    "status": r.get("status"), "errors": r.get("errors")}

    def _full_flow():
        with tempfile.TemporaryDirectory() as root:
            inp = os.path.join(root, "input")
            out = os.path.join(root, "output")
            work = os.path.join(root, "work")
            os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
            case_json = {
                "id": "C99", "output_contract": {"deliverable": "discussion.md"},
                "requirements": {"style": "IMRaD discussion", "word_range": [200, 500]},
            }
            with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
                json.dump(case_json, fh)
            with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
                fh.write("# task\n")
            with open(os.path.join(inp, "materials", "record.md"), "w", encoding="utf-8") as fh:
                fh.write("## record\nn = 120; 干预组 34.5% 达到终点。\n")
            bootstrap_result(inp, out, work)
            index = {
                "case_id": "C99",
                "claims": [{
                    "claim_id": "F1", "kind": "fact",
                    "text": "干预组 34.5% 达到主要终点",
                    "locator": "materials/record.md#L2",
                    "quote": "干预组 34.5% 达到终点",
                }],
                "outline_points": [], "citations": [], "conflicts": [], "gaps": [],
            }
            atomic_write_json(os.path.join(work, "material_index.json"), index)
            draft = "# 讨论\n干预组 34.5% 达到主要终点，差异有统计学意义。\n"
            atomic_write_text(os.path.join(out, "discussion.md"), draft)
            ev = validate_evidence(os.path.join(out, "discussion.md"),
                                   os.path.join(work, "material_index.json"), work)
            aud = audit_defensive(os.path.join(out, "discussion.md"),
                                  os.path.join(work, "material_index.json"), work)
            chk = check_consistency(os.path.join(out, "discussion.md"),
                                    os.path.join(work, "material_index.json"),
                                    work, os.path.join(out, "result.json"))
            atomic_write_json(os.path.join(work, "evidence_report.json"), ev)
            atomic_write_json(os.path.join(work, "defensive_audit_report.json"), aud)
            atomic_write_json(os.path.join(work, "check_report.json"), chk)
            r = merge_reports(os.path.join(out, "result.json"), work)
            return {"ok": r.get("status") == "complete",
                    "status": r.get("status"),
                    "evidence_ok": ev.get("ok"), "audit_ok": aud.get("ok"),
                    "check_ok": chk.get("ok")}

    case("empty_input", _empty_input)
    case("bad_json", _bad_json)
    case("full_flow", _full_flow)
    return report


if __name__ == "__main__":
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
