#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研编辑语境判别 Skill 的共享实现（纯标准库）。

职责（本模块不做科研判断，只做机械的解析 / 校验 / 留痕 / 降级）：
  1. 输入发现与容错读取：BOM / 坏编码 / 坏 JSON / 缺文件均不崩溃；
  2. docx 解析：按段、按句抽取文本，定位黄色高亮候选锚点（w:highlight）；
  3. 材料索引：candidate -> locator（para;sent + 段内字符偏移）+ 逐字 quote + 上下文；
  4. result.json 骨架落盘、证据溯源校验、一致性检查、报告合并、最小夹具自检。

判断本身由 Agent 按 SKILL.md 第 5 节的决策规则完成；本脚本保证其
“可回查、可复核、失败可解释、重复运行结果一致”。
"""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SKILL_NAME = "sci-edit-context-judge"
SKILL_VERSION = "1.0.0"

VERDICT_ZH = {"revise": "应修改", "keep": "应保留"}
ZH_TO_VERDICT = {"revise": "revise", "keep": "keep", "应修改": "revise", "应保留": "keep"}

# 统一输出字段（task.md 第二节）+ 附加追溯字段（评分 S/R 可复核性）
DEFAULT_CONTRACT = [
    "case_id", "result", "evidence", "status", "uncertainties",
    "sources", "pending_human", "change_log",
]

SENT_BOUNDARY = "。！？!?"
MAX_FILE_BYTES = 4 * 1024 * 1024


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def ts() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def _write_json(path: str, obj) -> None:
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _write_text(path: str, text: str) -> None:
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _write_bytes(path: str, data: bytes) -> None:
    ensure_dir(os.path.dirname(path))
    with open(path, "wb") as f:
        f.write(data)


def read_text(path: str, max_bytes: int = MAX_FILE_BYTES):
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return None, {"error": "文件过大，跳过（>%d 字节）" % max_bytes, "size": size}
        with open(path, "rb") as f:
            raw = f.read()
    except Exception as e:
        return None, {"error": str(e)}
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), {"error": "编码无法识别，已按 replace 降级"}


def read_json(path: str):
    text, err = read_text(path)
    if err and text is None:
        return None, err
    try:
        return json.loads(text), None
    except Exception as e:
        return None, {"error": "坏 JSON: %s" % e}


def _read_json_quiet(path: str):
    if not path or not os.path.isfile(path):
        return None, {"error": "文件不存在: %s" % path}
    return read_json(path)


def _norm(s) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", "", str(s))


def _q(tag: str) -> str:
    return "{%s}%s" % (W_NS, tag)


# --------------------------------------------------------------------------- #
# docx 解析
# --------------------------------------------------------------------------- #
def _paragraph_runs(p_el):
    """返回段落内每个 run 的 (text, highlight_color) 列表，含超链接内嵌 run。"""
    runs = []
    for r in p_el.iter(_q("r")):
        texts = [t.text or "" for t in r.iter(_q("t"))]
        text = "".join(texts)
        color = None
        rpr = r.find(_q("rPr"))
        if rpr is not None:
            hl = rpr.find(_q("highlight"))
            if hl is not None and hl.get(_q("val")):
                color = hl.get(_q("val"))
        runs.append((text, color))
    return runs


def _sentences(text: str):
    """按句末标点切句，返回 (text, start, end)，句末标点与闭引号归入本句。"""
    out = []
    n = len(text)
    start = 0
    i = 0
    while i < n:
        if text[i] in SENT_BOUNDARY:
            j = i + 1
            while j < n and text[j] in "”’\"'）)]}》】":
                j += 1
            out.append((text[start:j], start, j))
            start = j
            i = j
        else:
            i += 1
    if start < n:
        out.append((text[start:n], start, n))
    return out


def extract_docx(path: str):
    """解析 docx，返回 paragraphs 与 highlight 候选锚点。"""
    base = {"error": None, "paragraphs": [], "highlights": [], "sha256": None}
    if not os.path.isfile(path):
        base["error"] = "docx 不存在: %s" % path
        return base
    try:
        with open(path, "rb") as f:
            raw = f.read()
        base["sha256"] = sha256_hex(raw)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = set(z.namelist())
            if "word/document.xml" not in names:
                base["error"] = "word/document.xml 不存在"
                return base
            data = z.read("word/document.xml")
    except Exception as e:
        base["error"] = "docx 读取失败: %s" % e
        return base
    try:
        root = ET.fromstring(data)
    except Exception as e:
        base["error"] = "document.xml 解析失败: %s" % e
        return base

    paragraphs = []
    highlight_spans = []
    for pi, p in enumerate(root.iter(_q("p"))):
        runs = _paragraph_runs(p)
        full = "".join(t for t, _ in runs)
        if not full.strip():
            continue
        sents = _sentences(full)
        sent_records = [
            {"idx": si, "text": t, "start": s, "end": e}
            for si, (t, s, e) in enumerate(sents)
        ]
        paragraphs.append({"idx": pi, "text": full, "sentences": sent_records})

        off = 0
        spans = []
        for text, color in runs:
            if color and text:
                spans.append({"text": text, "color": color, "start": off, "end": off + len(text)})
            off += len(text)
        for sp in spans:
            sent_idx = None
            quote = ""
            before = ""
            after = ""
            for si, (t, s, e) in enumerate(sents):
                if s <= sp["start"] < e:
                    sent_idx = si
                    quote = t
                    before = sents[si - 1][0] if si > 0 else ""
                    after = sents[si + 1][0] if si + 1 < len(sents) else ""
                    break
            if sent_idx is None and sents:
                sent_idx = len(sents) - 1
                quote = sents[-1][0]
                before = sents[-2][0] if len(sents) > 1 else ""
                after = ""
            highlight_spans.append({
                "anchor_text": sp["text"],
                "highlight_color": sp["color"],
                "paragraph": pi,
                "sentence": sent_idx,
                "char_start": sp["start"],
                "char_end": sp["end"],
                "locator": "para:%d;sent:%d" % (pi, sent_idx if sent_idx is not None else -1),
                "sentence_quote": quote,
                "context_before": before,
                "context_after": after,
            })
    base["paragraphs"] = paragraphs
    base["highlights"] = highlight_spans
    return base


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_input(input_dir: str):
    disc = {
        "case_json": None, "task_md": None, "docx": [],
        "json_files": [], "other": [], "errors": [],
    }
    if not os.path.isdir(input_dir):
        disc["errors"].append("输入目录不存在: %s" % input_dir)
        return disc
    for root, _dirs, files in os.walk(input_dir):
        for fn in files:
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                disc["case_json"] = disc["case_json"] or p
            elif low == "task.md":
                disc["task_md"] = disc["task_md"] or p
            elif low.endswith(".docx"):
                disc["docx"].append(p)
            elif low.endswith(".json"):
                disc["json_files"].append(p)
            else:
                disc["other"].append(p)
    return disc


def _pick_docx(docx_list, case_id):
    if not docx_list:
        return None
    if len(docx_list) == 1:
        return docx_list[0]
    for p in docx_list:
        base = os.path.basename(p)
        if case_id and case_id.lower() in base.lower():
            return p
    for p in docx_list:
        base = os.path.basename(p)
        if "案例" in base or "case" in base.lower():
            return p
    return docx_list[0]


def _find_candidates_in_json(obj):
    """从任意 JSON schema 中尽力找出候选清单。"""
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for key in ("candidates", "candidate_list", "candidateList", "flags",
                    "annotations", "items", "findings", "highlights"):
            v = obj.get(key)
            if isinstance(v, list):
                return v
        for v in obj.values():
            if isinstance(v, dict):
                sub = _find_candidates_in_json(v)
                if sub:
                    return sub
            elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                # 可能直接就是候选数组
                return v
    return None


def _candidate_identity(entry):
    if not isinstance(entry, dict):
        return None, None, entry
    cid = (entry.get("id") or entry.get("candidate_id") or entry.get("candidateId")
           or entry.get("key") or entry.get("number") or entry.get("index"))
    text = (entry.get("text") or entry.get("anchor") or entry.get("anchor_text")
            or entry.get("expression") or entry.get("quote") or entry.get("matched")
            or entry.get("content"))
    return cid, text, entry


def _normalize_cid(case_id, cid, auto_n):
    if cid is None or str(cid).strip() == "":
        return "%s-%d" % (case_id, auto_n)
    s = str(cid).strip()
    if re.fullmatch(r"\d+", s):
        return "%s-%s" % (case_id, s)
    return s


def _locate_text_in_paragraphs(paragraphs, anchor_text):
    """在段落文本中定位 anchor，返回 locator + 逐字句 + 上下文。"""
    target = anchor_text if anchor_text else ""
    if not target:
        return None
    for p in paragraphs:
        idx = p["text"].find(target)
        if idx < 0:
            # 去空白再试
            for si, s in enumerate(p["sentences"]):
                if target in s["text"]:
                    idx = s["start"]
                    break
        if idx >= 0:
            for si, s in enumerate(p["sentences"]):
                if s["start"] <= idx < s["end"]:
                    before = p["sentences"][si - 1]["text"] if si > 0 else ""
                    after = p["sentences"][si + 1]["text"] if si + 1 < len(p["sentences"]) else ""
                    return {
                        "paragraph": p["idx"], "sentence": si,
                        "locator": "para:%d;sent:%d" % (p["idx"], si),
                        "sentence_quote": s["text"],
                        "context_before": before, "context_after": after,
                    }
    return None


def _make_candidate(case_id, h, cid, entry, auto_n, source_note=None):
    cid = _normalize_cid(case_id, cid, auto_n)
    anchor = (h or {}).get("anchor_text") or ""
    if entry and isinstance(entry, dict) and not anchor:
        _, anchor, _ = _candidate_identity(entry)
        anchor = anchor or ""
    return {
        "candidate_id": cid,
        "anchor_text": anchor,
        "highlight_color": (h or {}).get("highlight_color"),
        "locator": (h or {}).get("locator"),
        "paragraph": (h or {}).get("paragraph"),
        "sentence": (h or {}).get("sentence"),
        "char_start": (h or {}).get("char_start"),
        "char_end": (h or {}).get("char_end"),
        "sentence_quote": (h or {}).get("sentence_quote", ""),
        "context_before": (h or {}).get("context_before", ""),
        "context_after": (h or {}).get("context_after", ""),
        "script_note": source_note,
    }


# --------------------------------------------------------------------------- #
# 材料索引
# --------------------------------------------------------------------------- #
def build_material_index(input_dir: str, work_dir: str):
    disc = discover_input(input_dir)
    case_id = None
    case_data = None
    case_err = None
    if disc["case_json"]:
        case_data, case_err = read_json(disc["case_json"])
        if case_data and isinstance(case_data, dict):
            case_id = (case_data.get("id") or case_data.get("case_id")
                       or case_data.get("caseId"))
    if not case_id:
        if disc["case_json"]:
            case_id = os.path.splitext(os.path.basename(disc["case_json"]))[0]
        else:
            case_id = "unknown"

    # 抽取元信息（体裁、作者编辑范围、锁定要求、术语/研究设计说明）
    meta = {}
    if case_data and isinstance(case_data, dict):
        for key in ("genre", "domain", "discipline", "author_scope", "edit_scope",
                    "edit_scope_note", "locks", "locked", "lock_requirements",
                    "terminology", "research_design", "notes", "instructions",
                    "task", "material_note"):
            if key in case_data:
                meta[key] = case_data[key]
        # 保留 candidate 相关字段供判断，但不改判断结论
        for key in ("script_notes", "script_rules", "author_notes"):
            if key in case_data:
                meta[key] = case_data[key]

    docx_ex = None
    docx_path = _pick_docx(disc["docx"], case_id)
    docx_error = None
    if docx_path:
        docx_ex = extract_docx(docx_path)
        docx_error = docx_ex.get("error")
    else:
        docx_error = "未发现 .docx 材料"

    paragraphs = (docx_ex or {}).get("paragraphs", [])
    highlights = (docx_ex or {}).get("highlights", [])

    # 脚本候选清单
    script_entries = []
    for cf in disc["json_files"]:
        obj, _err = read_json(cf)
        if obj is None:
            continue
        lst = _find_candidates_in_json(obj)
        if lst:
            for e in lst:
                script_entries.append((cf, e))

    candidates = []
    used_hl = set()
    auto_n = 0

    def next_auto():
        nonlocal auto_n
        auto_n += 1
        return auto_n

    # 第一轮：脚本清单按文本/顺序匹配到高亮锚点
    for cf, entry in script_entries:
        cid, text, _ = _candidate_identity(entry)
        norm_target = _norm(text)
        matched = None
        if norm_target:
            for hi, h in enumerate(highlights):
                if hi in used_hl:
                    continue
                if (_norm(h["anchor_text"]) == norm_target
                        or norm_target in _norm(h["sentence_quote"])
                        or _norm(h["anchor_text"]) in norm_target):
                    matched = h
                    used_hl.add(hi)
                    break
        if matched is not None:
            candidates.append(_make_candidate(case_id, matched, cid, entry,
                                              next_auto(), source_note=cf))
            continue
        # 尝试全文定位
        loc = _locate_text_in_paragraphs(paragraphs, text) if text else None
        if loc is not None:
            h = dict(loc)
            h["anchor_text"] = text or ""
            candidates.append(_make_candidate(case_id, h, cid, entry,
                                              next_auto(), source_note=cf))
        else:
            # 脚本命中但无法在 docx 定位 → 记 gap，不编造 locator/quote
            candidates.append({
                "candidate_id": _normalize_cid(case_id, cid, next_auto()),
                "anchor_text": text or "",
                "highlight_color": None,
                "locator": None,
                "paragraph": None,
                "sentence": None,
                "sentence_quote": None,
                "context_before": None,
                "context_after": None,
                "script_note": cf,
                "gap": "脚本命中项未能在 docx 中定位",
            })

    # 第二轮：未被脚本匹配的高亮锚点，按文档顺序自动编号
    for hi, h in enumerate(highlights):
        if hi in used_hl:
            continue
        candidates.append(_make_candidate(case_id, h, None, None, next_auto(),
                                          source_note="docx-highlight"))

    sources = []
    if docx_path:
        sources.append({
            "type": "docx", "path": docx_path, "sha256": (docx_ex or {}).get("sha256"),
        })
    if disc["case_json"]:
        try:
            with open(disc["case_json"], "rb") as f:
                sources.append({"type": "case_json", "path": disc["case_json"],
                                "sha256": sha256_hex(f.read())})
        except Exception:
            sources.append({"type": "case_json", "path": disc["case_json"]})
    if disc["task_md"]:
        sources.append({"type": "task_md", "path": disc["task_md"]})

    gaps = [c["gap"] for c in candidates if c.get("gap")]
    errors = list(disc["errors"])
    if case_err:
        errors.append("case.json 读取失败: %s" % case_err.get("error", ""))
    if docx_error:
        errors.append(docx_error)

    index = {
        "case_id": case_id,
        "discovery": disc,
        "meta": meta,
        "sources": sources,
        "paragraphs": paragraphs,
        "candidates": candidates,
        "gaps": gaps,
        "errors": errors,
        "degradations": [],
        "generated_at": ts(),
    }
    if not candidates:
        index["degradations"].append("未定位到任何候选锚点或候选清单")
    return index


def _detect_contract(input_dir: str):
    """从 case.json 读取 output_contract；缺失时回退统一字段。"""
    disc = discover_input(input_dir)
    contract = list(DEFAULT_CONTRACT)
    if disc["case_json"]:
        obj, _err = read_json(disc["case_json"])
        if obj and isinstance(obj, dict):
            oc = obj.get("output_contract") or obj.get("outputContract")
            if isinstance(oc, list):
                merged = []
                for k in oc:
                    if k not in merged:
                        merged.append(k)
                for k in DEFAULT_CONTRACT:
                    if k not in merged:
                        merged.append(k)
                contract = merged
            elif isinstance(oc, dict):
                keys = [k for k in oc.keys() if k not in contract]
                contract = contract + keys
    return contract


# --------------------------------------------------------------------------- #
# 骨架落盘
# --------------------------------------------------------------------------- #
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    index = build_material_index(input_dir, work_dir)
    case_id = index.get("case_id", "unknown")
    contract = _detect_contract(input_dir)

    status = "partial"
    uncertainties = []
    if not index.get("candidates"):
        status = "insufficient_evidence" if not index.get("paragraphs") else "partial"
        uncertainties.append("未定位到候选锚点或候选清单；请人工核对输入")
    if index.get("gaps"):
        status = "partial"
        uncertainties.append("部分候选未能定位: %s" % "; ".join(index["gaps"]))

    skeleton = {
        "case_id": case_id,
        "status": status,
        "result": [],
        "evidence": [],
        "sources": index.get("sources", []),
        "uncertainties": uncertainties,
        "pending_human": [],
        "change_log": [
            {"ts": ts(), "step": "init",
             "note": "落盘结果骨架；材料索引已生成，候选数=%d" % len(index.get("candidates", []))}
        ],
        "errors": index.get("errors", []),
        "degradations": index.get("degradations", []),
        "runtime": {"skill": SKILL_NAME, "version": SKILL_VERSION, "started_at": ts()},
        "output_contract": contract,
    }

    index_path = os.path.join(work_dir, "material_index.json")
    contract_path = os.path.join(work_dir, "contract_meta.json")
    result_path = os.path.join(output_dir, "result.json")
    _write_json(index_path, index)
    _write_json(contract_path, {"case_id": case_id, "output_contract": contract})
    _write_json(result_path, skeleton)
    return {
        "case_id": case_id, "status": skeleton["status"],
        "candidates": len(index.get("candidates", [])),
        "material_index": index_path, "result": result_path,
    }


# --------------------------------------------------------------------------- #
# 证据溯源校验（locator + 逐字 quote）
# --------------------------------------------------------------------------- #
def validate_evidence(draft_path: str, index_path: str, work_dir: str):
    report = {"ok": True, "items": [], "problems": []}
    draft, e1 = read_json(draft_path)
    if draft is None:
        report["ok"] = False
        report["problems"].append({"type": "draft_unreadable", "error": e1})
        _write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report
    index, _e2 = _read_json_quiet(index_path)
    idx_by_id = {}
    if index:
        for c in index.get("candidates", []):
            idx_by_id[c.get("candidate_id")] = c

    results = draft.get("result") or []
    for item in results:
        cid = item.get("candidate_id")
        ev = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
        loc = ev.get("locator") or item.get("locator")
        quote = ev.get("sentence_quote") or item.get("sentence_quote")
        probs = []
        if not cid:
            probs.append("缺少 candidate_id")
        if not loc:
            probs.append("缺少 locator")
        if not quote:
            probs.append("缺少逐字 quote")
        if cid in idx_by_id:
            ref = idx_by_id[cid]
            if quote and ref.get("sentence_quote") and _norm(quote) != _norm(ref["sentence_quote"]):
                probs.append("quote 与材料索引不一致")
            if loc and ref.get("locator") and loc != ref.get("locator"):
                probs.append("locator 与材料索引不一致")
        else:
            probs.append("candidate_id 不在材料索引中（悬空来源）")
        report["items"].append({"candidate_id": cid, "ok": not probs, "problems": probs})
        if probs:
            report["ok"] = False

    result_ids = {i.get("candidate_id") for i in results}
    for cid in idx_by_id:
        if cid not in result_ids:
            report["ok"] = False
            report["problems"].append({"type": "uncovered", "candidate_id": cid,
                                       "note": "输入候选未产出判断"})
    _write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 一致性检查（字段 / 二元 / 范围 / 不改写）
# --------------------------------------------------------------------------- #
def check_consistency(draft_path: str, index_path: str, work_dir: str, result_path: str = None):
    report = {"ok": True, "checks": [], "problems": []}
    draft, err = read_json(draft_path)
    if draft is None:
        report["ok"] = False
        report["problems"].append({"type": "result_invalid_json", "error": err})
        _write_json(os.path.join(work_dir, "check_report.json"), report)
        return report
    report["checks"].append("result.json 可解析")

    for f in DEFAULT_CONTRACT:
        if f not in draft:
            report["ok"] = False
            report["problems"].append({"type": "missing_field", "field": f})

    results = draft.get("result") or []
    if not results:
        report["ok"] = False
        report["problems"].append({"type": "empty_result", "note": "result 为空"})

    seen = set()
    for item in results:
        cid = item.get("candidate_id")
        if cid in seen:
            report["ok"] = False
            report["problems"].append({"type": "duplicate_candidate", "candidate_id": cid})
        seen.add(cid)
        for f in ("candidate_id", "anchor_text", "observed_feature", "verdict",
                  "context_function", "handling_direction"):
            if f not in item or item.get(f) in (None, ""):
                report["ok"] = False
                report["problems"].append({"type": "candidate_missing_field",
                                           "candidate_id": cid, "field": f})
        v = item.get("verdict")
        if v not in ZH_TO_VERDICT:
            report["ok"] = False
            report["problems"].append({"type": "non_binary_verdict",
                                       "candidate_id": cid, "verdict": v})
        for key in ("rewritten_text", "rewrite", "replacement", "replacement_text",
                    "suggested_text"):
            if key in item and item.get(key) not in (None, ""):
                report["ok"] = False
                report["problems"].append({"type": "forbidden_rewrite",
                                           "candidate_id": cid, "field": key})

    index, _e2 = _read_json_quiet(index_path) if index_path else (None, None)
    if index:
        idx_ids = {c.get("candidate_id") for c in index.get("candidates", [])}
        for cid in seen:
            if cid not in idx_ids:
                report["ok"] = False
                report["problems"].append({"type": "out_of_scope_candidate",
                                           "candidate_id": cid})
        for cid in idx_ids:
            if cid not in seen:
                report["ok"] = False
                report["problems"].append({"type": "uncovered_candidate",
                                           "candidate_id": cid})
        report["checks"].append("候选范围与输入一致（无越界、无遗漏）")
    report["checks"].append("逐项字段齐全、二元判断、无改写原文")
    _write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 报告合并（回填 evidence_map / sources / uncertainties / status）
# --------------------------------------------------------------------------- #
def _build_evidence_map(index):
    out = []
    for c in (index or {}).get("candidates", []):
        out.append({
            "candidate_id": c.get("candidate_id"),
            "anchor": {
                "text": c.get("anchor_text", ""),
                "color": c.get("highlight_color"),
                "char_start": c.get("char_start"),
                "char_end": c.get("char_end"),
            },
            "locator": {
                "paragraph": c.get("paragraph"),
                "sentence": c.get("sentence"),
                "ref": c.get("locator"),
            },
            "quote": {
                "sentence": c.get("sentence_quote", ""),
                "context_before": c.get("context_before", ""),
                "context_after": c.get("context_after", ""),
            },
        })
    return out


def merge_reports(result_path: str, work_dir: str):
    result, err = read_json(result_path)
    if result is None:
        return {"ok": False, "error": err}
    index, _ = _read_json_quiet(os.path.join(work_dir, "material_index.json"))
    ev, _ = _read_json_quiet(os.path.join(work_dir, "evidence_report.json"))
    chk, _ = _read_json_quiet(os.path.join(work_dir, "check_report.json"))

    problems = []
    if ev and not ev.get("ok"):
        problems.extend(ev.get("problems", []))
    if chk and not chk.get("ok"):
        problems.extend(chk.get("problems", []))

    # 回填更细的 evidence_map（anchor + locator + quote 三段式）
    result["evidence"] = _build_evidence_map(index)
    if index:
        result["sources"] = index.get("sources", result.get("sources", []))
    result["change_log"].append({
        "ts": ts(), "step": "merge",
        "note": "合并 evidence/check 报告；问题数=%d" % len(problems),
    })

    if problems:
        result["status"] = "partial"
        seen_unc = {_norm(str(u)) for u in result.get("uncertainties", [])}
        for p in problems[:20]:
            tag = json.dumps(p, ensure_ascii=False, sort_keys=True)
            if _norm(tag) not in seen_unc:
                result.setdefault("uncertainties", []).append(
                    {"problem": p, "note": "证据/一致性复核未通过"})
                seen_unc.add(_norm(tag))
    else:
        # 有产出、无悬空、无缺口、候选全覆盖 → complete
        result["status"] = "complete"

    _write_json(result_path, result)
    return {"ok": not problems, "status": result["status"],
            "problem_count": len(problems)}


# --------------------------------------------------------------------------- #
# 自检（最小夹具全流程）
# --------------------------------------------------------------------------- #
_CT_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '</Types>'
)
_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    '</Relationships>'
)
_DOC_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    '<w:body>'
    '<w:p><w:r><w:t>既往研究显示该指标与预后相关，但因果方向尚未明确。</w:t></w:r></w:p>'
    '<w:p><w:r><w:t>本研究结果表明，</w:t></w:r>'
    '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr>'
    '<w:t>值得注意的是，干预组主要终点较对照组显著改善</w:t></w:r>'
    '<w:r><w:t>，但样本量较小。</w:t></w:r></w:p>'
    '</w:body></w:document>'
)


def _make_test_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT_XML)
        z.writestr("_rels/.rels", _RELS_XML)
        z.writestr("word/document.xml", _DOC_XML)
    return buf.getvalue()


def selfcheck():
    rep = {"ok": True, "checks": [], "problems": []}
    tmp = tempfile.mkdtemp(prefix="sciedit_selftest_")
    try:
        input_dir = os.path.join(tmp, "input")
        output_dir = os.path.join(tmp, "output")
        work_dir = os.path.join(tmp, "work")
        ensure_dir(input_dir)
        _write_text(os.path.join(input_dir, "task.md"),
                    "# 测试任务\n统一输出字段：case_id/result/evidence/status/uncertainties\n")
        _write_json(os.path.join(input_dir, "case.json"), {
            "id": "C01",
            "output_contract": ["case_id", "result", "evidence", "status", "uncertainties"],
        })
        _write_bytes(os.path.join(input_dir, "C01_案例.docx"), _make_test_docx())

        b = bootstrap_result(input_dir, output_dir, work_dir)
        rep["checks"].append("自检：init 落盘（候选数=%d）" % b.get("candidates", 0))
        if b.get("candidates", 0) < 1:
            rep["ok"] = False
            rep["problems"].append("自检：未提取到候选锚点")

        r, _e = read_json(os.path.join(output_dir, "result.json"))
        if r is None:
            rep["ok"] = False
            rep["problems"].append("自检：result.json 骨架非法")
        else:
            rep["checks"].append("自检：result.json 骨架可解析")

        index, _e2 = read_json(os.path.join(work_dir, "material_index.json"))
        results = []
        for c in (index or {}).get("candidates", []):
            results.append({
                "candidate_id": c["candidate_id"],
                "anchor_text": c.get("anchor_text", ""),
                "observed_feature": "强调语（测试）",
                "verdict": "keep",
                "verdict_zh": "应保留",
                "context_function": "证据限定",
                "handling_direction": "保留该表达及其证据限定含义",
                "evidence": {"locator": c.get("locator"),
                             "sentence_quote": c.get("sentence_quote", "")},
            })
        r["result"] = results
        _write_json(os.path.join(output_dir, "result.json"), r)

        ev = validate_evidence(os.path.join(output_dir, "result.json"),
                               os.path.join(work_dir, "material_index.json"), work_dir)
        chk = check_consistency(os.path.join(output_dir, "result.json"),
                                os.path.join(work_dir, "material_index.json"), work_dir)
        if not ev.get("ok"):
            rep["ok"] = False
            rep["problems"].append("自检：证据校验失败 %s" % json.dumps(ev.get("problems"), ensure_ascii=False))
        if not chk.get("ok"):
            rep["ok"] = False
            rep["problems"].append("自检：一致性检查失败 %s" % json.dumps(chk.get("problems"), ensure_ascii=False))

        m = merge_reports(os.path.join(output_dir, "result.json"), work_dir)
        if not m.get("ok"):
            rep["ok"] = False
            rep["problems"].append("自检：merge 未通过")
        final, _e3 = read_json(os.path.join(output_dir, "result.json"))
        if final is None or final.get("status") != "complete":
            rep["ok"] = False
            rep["problems"].append("自检：状态未升级为 complete")
        else:
            rep["checks"].append("自检：evidence/check/merge 全流程通过")

        # 空输入
        empty_dir = os.path.join(tmp, "empty")
        ensure_dir(empty_dir)
        b2 = bootstrap_result(empty_dir, os.path.join(tmp, "o2"), os.path.join(tmp, "w2"))
        r2, _e4 = read_json(os.path.join(tmp, "o2", "result.json"))
        if r2 is None or r2.get("status") not in ("insufficient_evidence", "partial", "input_error"):
            rep["ok"] = False
            rep["problems"].append("自检：空输入未诚实降级")
        else:
            rep["checks"].append("自检：空输入降级=%s" % r2.get("status"))

        # 坏 JSON
        bad_dir = os.path.join(tmp, "bad")
        ensure_dir(bad_dir)
        _write_text(os.path.join(bad_dir, "case.json"), "{bad json")
        b3 = bootstrap_result(bad_dir, os.path.join(tmp, "o3"), os.path.join(tmp, "w3"))
        r3, _e5 = read_json(os.path.join(tmp, "o3", "result.json"))
        if r3 is None:
            rep["ok"] = False
            rep["problems"].append("自检：坏 JSON 导致崩溃")
        else:
            rep["checks"].append("自检：坏 JSON 未崩溃")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if rep["ok"]:
        rep["checks"].append("全部自检通过")
    return rep


if __name__ == "__main__":
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
