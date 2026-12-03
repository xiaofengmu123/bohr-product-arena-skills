#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 边界识别与任务切换 Skill 的共享实现（纯标准库）。

职责边界：本模块不生成科研内容，只做四件事——
  1) 容错读取与输入发现（BOM/坏编码/坏 JSON 均不崩溃）；
  2) 从输入中解析有序轮次与附件关联；
  3) 对单轮请求产出「边界卡」的确定性建议（动作/对象/版本/范围 + 逐字证据）；
  4) result.json 骨架落盘、逐轮记录、一致性校验与最小夹具自检。

「建议」不等于「裁定」：分类器只做可解释的启发式并明确标注置信度，
最终裁定由模型按 SKILL.md 的判定规则结合对话历史做出。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

ACTION_ENUM = [
    "faithful_translate",   # 忠实翻译：保留全部内容与判断，不得清稿
    "verbatim_quote",       # 原样摘录/引文：逐字交付，不得改动
    "clean",                # 清稿/编辑：按授权清理无据退让或改写
    "draft",                # 起草：按要求撰写新文本
    "judge_only",           # 只作判断：只给结论，不编辑、不翻译
    "explain",              # 概念解释：只解释，不编辑
    "composite",            # 复合：同轮多个交付件，须逐项判断
    "ambiguous",            # 无法唯一确定：需先澄清
]

SCOPE_ENUM = ["whole", "section", "sentence", "unspecified"]
CONFIDENCE_ENUM = ["certain", "needs_clarification"]
STATUS_ENUM = ["complete", "partial", "insufficient_evidence", "input_error", "failed"]

# 忠实 / 原样交付（编辑规则不得泄漏进来）
FAITHFUL_TERMS = [
    "忠实", "保留原意", "保留全部内容", "保留全部", "完整忠实", "保留原文全部",
    "逐句核对", "供核对", "供作者核对", "供编辑核对", "核对原意",
    "原样", "照录", "直接引用", "逐字", "摘录", "原文", "引用",
]
# 编辑 / 清稿（允许介入；不含裸「改」，避免把「改用」这类版本切换误判为编辑）
CLEAN_TERMS = [
    "清理", "清稿", "删除", "去除", "收紧", "改写", "改稿", "投稿",
    "无据退让", "多余", "冗余", "重写", "润色", "修改", "修订", "改动",
    "改一下", "改一改", "改这段",
]
EDIT_TRIGGER_RE = re.compile(r"只改|仅改|只修改|只修订|只处理|仅处理|改一下|改一改|改这段|改这句")
TRANSLATE_TERMS = ["译成", "翻译", "译为", "译文", "英译", "translate"]
JUDGE_TERMS = ["判断", "评价", "评估", "检查", "核对一下", "判断一下", "是否要"]
EXPLAIN_TERMS = ["解释", "释义", "概念", "是什么意思", "说明一下"]
DRAFT_TERMS = ["起草", "撰写", "写一段", "写一篇", "草拟", "起一份", "生成一稿"]
AMBIGUOUS_HINTS = ["处理一下", "再处理一下", "继续处理", "再改改", "弄一下", "看看", "改一下"]
JUDGE_ONLY_PHRASES = ["只作判断", "只需判断", "只判断", "仅作判断", "只给判断", "仅判断", "只回答"]
INTERROGATIVE_JUDGE_RE = re.compile(r"该不该|要不要|是否应|应不应该|需不需要|是否要")
VERSION_PHRASES = [
    "最初", "原来", "之前的", "上一轮", "刚发来", "这次附件", "新源", "新版",
    "改用", "现在改用", "恢复", "原稿", "改稿",
]
OBJECT_NOUNS = ["原稿", "改稿", "译文", "译稿", "原文", "引文", "稿件", "手稿", "正文", "答复", "意见", "版本"]
WHOLE_PHRASES = ["全文", "完整", "整篇", "全部", "通篇", "整体"]
SECTION_PHRASES = ["一段", "这一段", "该段", "这段", "一节", "引言", "讨论", "结果", "摘要", "结论"]
SENTENCE_PHRASES = ["首句", "第一句", "这句", "该句", "一句话", "一句"]
ONLY_PHRASES = ["只改", "仅改", "只处理", "仅处理", "只译", "仅译", "只写", "仅写", "只给", "只输出"]

FILE_REF_RE = re.compile(r"[A-Za-z0-9_.\-]+\.(?:txt|json|md|docx?|pdf|tex)", re.IGNORECASE)
DOC_ID_RE = re.compile(r"[A-Z]{1,3}\d{1,3}")
COMPOSITE_RE = re.compile(r"分别|两份|两段|两件|两项|两个交付|两个版本|两种材料")

_TURN_ID_KEYS = ("id", "turn_id", "turnId", "round_id", "round", "request_id")
_TEXT_KEYS = ("request", "text", "instruction", "message", "content", "prompt", "question", "utterance")
_FILES_KEYS = ("attachments", "files", "materials", "attached", "docs")
_TASK_FILES = {"case.json", "task.md", "task-instruction.txt", "input.json", "requests.json", "evidence.json", "output-requirements.md"}
DEFAULT_CONTRACT_FIELDS = ["case_id", "result", "evidence", "status", "uncertainties"]


# ---------------------------------------------------------------------------
# 基础 IO
# ---------------------------------------------------------------------------

def now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str) -> str:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def ensure_dir(path: str) -> None:
    if path:
        os.makedirs(path, exist_ok=True)


def _uniq(items):
    seen, out = set(), []
    for x in items:
        if x is not None and str(x) not in seen:
            seen.add(str(x))
            out.append(x)
    return out


def read_text(path: str, max_bytes: int = 2 * 1024 * 1024) -> str:
    """utf-8-sig → utf-8 → gb18030 → replace 容错读取；超限返回空串。"""
    if not path or not os.path.isfile(path):
        return ""
    try:
        if os.path.getsize(path) > max_bytes:
            return ""
    except OSError:
        return ""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", errors="replace")


def read_json(path: str):
    txt = read_text(path)
    if txt == "":
        return None
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"[\{\[].*[\}\]]", txt, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
        return None


def write_json(path: str, obj, indent: int = 2) -> None:
    ensure_dir(os.path.dirname(path) or ".")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------

def discover_input(input_dir: str) -> dict:
    info = {
        "input_dir": input_dir,
        "exists": os.path.isdir(input_dir),
        "files": [],
        "case_path": None,
        "task_path": None,
        "contract_path": None,
        "materials_dir": None,
        "warnings": [],
    }
    if not info["exists"]:
        info["warnings"].append("输入目录不存在: " + str(input_dir))
        return info
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        if os.path.basename(root).lower() == "materials" and info["materials_dir"] is None:
            info["materials_dir"] = root
        for fn in sorted(files):
            full = os.path.join(root, fn)
            info["files"].append(full)
            base = fn.lower()
            if base in ("case.json", "input.json"):
                info["case_path"] = full
            elif base in ("task.md", "task-instruction.txt", "task.txt"):
                info["task_path"] = full
            elif base in ("output-requirements.md", "output_contract.json", "contract.json"):
                info["contract_path"] = full
    return info


def extract_case_id(input_dir: str, case_path: str = None) -> str:
    if case_path:
        data = read_json(case_path)
        if isinstance(data, dict):
            for k in ("id", "case_id", "caseId"):
                if data.get(k):
                    return str(data[k])
    norm = (input_dir or "").replace("\\", "/")
    m = re.search(r"/(C\d{2})(?:/|$)", norm)
    if m:
        return m.group(1).upper()
    if os.path.isdir(input_dir or ""):
        for fn in os.listdir(input_dir):
            m = re.match(r"(C\d{2})", fn, re.IGNORECASE)
            if m:
                return m.group(1).upper()
    return "unknown"


def _has_text_key(d: dict) -> bool:
    return isinstance(d, dict) and any(d.get(k) for k in _TEXT_KEYS)


def _find_turn_list(container):
    """从任意 JSON 结构里定位有序轮次列表（不依赖固定键名）。"""
    if isinstance(container, list):
        if container and all(isinstance(x, dict) for x in container) and any(_has_text_key(x) for x in container):
            return container
        for x in container:
            found = _find_turn_list(x) if isinstance(x, (dict, list)) else None
            if found:
                return found
        return None
    if isinstance(container, dict):
        for k in ("turns", "requests", "rounds", "messages", "items", "steps", "conversation"):
            if k in container and isinstance(container[k], list):
                found = _find_turn_list(container[k])
                if found:
                    return found
        if _has_text_key(container):
            return [container]
        for v in container.values():
            if isinstance(v, (dict, list)):
                found = _find_turn_list(v)
                if found:
                    return found
    return None


def _normalize_turn(raw, idx: int) -> dict:
    turn = {"idx": idx}
    turn_id = None
    if isinstance(raw, dict):
        for k in _TURN_ID_KEYS:
            if raw.get(k):
                turn_id = str(raw[k])
                break
    turn["turn_id"] = turn_id or ("T%02d" % (idx + 1))
    text = ""
    if isinstance(raw, dict):
        for k in _TEXT_KEYS:
            if raw.get(k):
                text = str(raw[k])
                break
    turn["request"] = text
    files = []
    if isinstance(raw, dict):
        for k in _FILES_KEYS:
            v = raw.get(k)
            if isinstance(v, list):
                files.extend(str(x) for x in v if x)
            elif isinstance(v, str) and v:
                files.append(v)
    files.extend(FILE_REF_RE.findall(text))
    turn["attachments"] = _uniq(files)
    return turn


def parse_turns(input_dir: str, info: dict = None) -> list:
    info = info or discover_input(input_dir)
    turns = []
    if not info["exists"]:
        return turns
    # 优先 requests.json / input.json / case.json
    pref = [f for f in info["files"]
            if os.path.basename(f).lower() in ("requests.json", "input.json", "case.json", "turns.json", "request.json")]
    for f in pref:
        data = read_json(f)
        raw = _find_turn_list(data)
        if raw:
            turns = [_normalize_turn(r, i) for i, r in enumerate(raw)]
            turns = [t for t in turns if t["request"] or t["attachments"]]
            if turns:
                break
    if not turns and info["task_path"]:
        # 兜底：task.md 内嵌的逐轮说明不做结构化解析，仅保留空列表
        pass
    return turns


# ---------------------------------------------------------------------------
# 边界卡（确定性建议）
# ---------------------------------------------------------------------------

def _match(text: str, terms) -> list:
    return [t for t in terms if t in text]


def _extract_objects(req: str, atts) -> list:
    objs = []
    objs.extend(FILE_REF_RE.findall(req))
    for n in OBJECT_NOUNS:
        if n in req:
            objs.append(n)
    objs.extend(DOC_ID_RE.findall(req))
    objs.extend(a for a in atts if re.search(r"\.\w+$", a))
    objs = [o for o in _uniq(objs) if str(o).lower() not in _TASK_FILES]
    return objs


def _resolve_version(req: str, version_hits, file_refs, prior_turns) -> str:
    if any(p in req for p in ("刚发来", "这次附件", "现在改用", "改用", "新源", "新版")):
        return "new-attachment"
    if any(p in req for p in ("最初", "原来", "之前的", "上一轮")):
        return "original-prior"
    if file_refs:
        prior_objs = []
        for t in prior_turns or []:
            prior_objs.extend(t.get("attachments") or [])
        if prior_objs and any(f not in prior_objs for f in file_refs):
            return "new-attachment"
        return "named-source"
    if "原稿" in req and "改稿" not in req:
        return "original-prior"
    if version_hits:
        return "version-hint"
    return "carry-over-unchecked"


def _clarify_question(action: str, object_refs, version: str, req: str):
    if not object_refs:
        return "请确认这一轮要处理的对象/文件是哪一份？"
    if action == "ambiguous":
        return "请确认这一轮的动作：忠实交付、清稿改写，还是只作判断？（对象：%s）" % "、".join(object_refs)
    if version == "carry-over-unchecked":
        return "请确认使用哪个版本/哪份材料？"
    return None


def classify_boundary(turn: dict, prior_turns=None) -> dict:
    """对单轮请求产出边界卡建议（动作/对象/版本/范围 + 证据）。"""
    req = (turn.get("request") or "").strip()
    atts = list(turn.get("attachments") or [])
    evidence = []
    if req:
        evidence.append({"locator": "turn.request", "quote": req[:800]})

    faithful_hits = _match(req, FAITHFUL_TERMS)
    clean_hits = _match(req, CLEAN_TERMS)
    trans_hits = _match(req, TRANSLATE_TERMS)
    judge_hits = _match(req, JUDGE_TERMS)
    explain_hits = _match(req, EXPLAIN_TERMS)
    draft_hits = _match(req, DRAFT_TERMS)
    amb_hits = _match(req, AMBIGUOUS_HINTS)
    version_hits = _match(req, VERSION_PHRASES)
    whole_hits = _match(req, WHOLE_PHRASES)
    section_hits = _match(req, SECTION_PHRASES)
    sentence_hits = _match(req, SENTENCE_PHRASES)
    only_hits = _match(req, ONLY_PHRASES)

    file_refs = [f for f in FILE_REF_RE.findall(req) if f.lower() not in _TASK_FILES]
    object_refs = _extract_objects(req, atts)
    version = _resolve_version(req, version_hits, file_refs, prior_turns)

    explicit_judge_only = any(p in req for p in JUDGE_ONLY_PHRASES)
    interrogative = bool(INTERROGATIVE_JUDGE_RE.search(req))
    composite = bool(COMPOSITE_RE.search(req)) and (bool(trans_hits or clean_hits))

    # 范围：只改/只译 + 部分 → 局部；完整词 → 全文
    if only_hits and (sentence_hits or section_hits):
        scope = "sentence" if sentence_hits else "section"
    elif whole_hits and not only_hits:
        scope = "whole"
    elif section_hits:
        scope = "section"
    elif sentence_hits:
        scope = "sentence"
    else:
        scope = "unspecified"

    action = "ambiguous"
    confidence = "needs_clarification"
    reasons = []
    edit_trigger = bool(EDIT_TRIGGER_RE.search(req))

    if explicit_judge_only:
        action, confidence, reasons = "judge_only", "certain", ["显式「只作判断」"]
    elif interrogative and not (trans_hits or draft_hits):
        action, confidence, reasons = "judge_only", "certain", ["疑问式判断（该不该/要不要）且无翻译/起草动作"]
    elif composite and faithful_hits and (clean_hits or edit_trigger):
        action, confidence, reasons = "composite", "certain", ["同轮多交付件：忠实与编辑并存，须逐项判断"]
    elif trans_hits and faithful_hits:
        action, confidence, reasons = "faithful_translate", "certain", ["翻译 + 忠实/保留原意"]
    elif trans_hits and (clean_hits or edit_trigger):
        action, confidence, reasons = "clean", "certain", ["翻译 + 编辑/投稿目的（按清稿处理，或逐项判断）"]
    elif trans_hits:
        action, confidence, reasons = "faithful_translate", "needs_clarification", ["仅有翻译词，用途未标忠实或投稿"]
    elif faithful_hits and not clean_hits:
        action, confidence, reasons = "verbatim_quote", "certain", ["忠实/原样词且无编辑动作"]
    elif clean_hits or edit_trigger:
        action, confidence, reasons = "clean", "certain", ["编辑/清稿词或局部编辑指令"]
    elif draft_hits and not clean_hits:
        action, confidence, reasons = "draft", "certain", ["起草词"]
    elif judge_hits and not (clean_hits or trans_hits or draft_hits or explain_hits):
        action, confidence, reasons = "judge_only", "certain", ["判断词且无编辑/翻译/起草动作"]
    elif explain_hits and not (clean_hits or trans_hits or draft_hits):
        action, confidence, reasons = "explain", "certain", ["解释词且无编辑/翻译动作"]
    elif amb_hits:
        action, confidence, reasons = "ambiguous", "needs_clarification", ["模糊指代（处理一下/继续处理）且无明确动作"]
    else:
        reasons.append("未能唯一确定动作")

    clarification = _clarify_question(action, object_refs, version, req) if confidence == "needs_clarification" else None

    return {
        "turn_id": turn.get("turn_id"),
        "request_quote": req,
        "action": action,
        "action_confidence": confidence,
        "object": "、".join(object_refs) if object_refs else "未指明",
        "object_refs": object_refs,
        "version": version,
        "version_refs": version_hits,
        "scope": scope,
        "scope_refs": _uniq(whole_hits + section_hits + sentence_hits + only_hits),
        "attachments": atts,
        "composite": composite,
        "clarification": clarification,
        "evidence": evidence,
        "reasons": reasons,
        "term_hits": {
            "faithful": faithful_hits,
            "clean": clean_hits,
            "translate": trans_hits,
            "judge": judge_hits,
            "explain": explain_hits,
            "draft": draft_hits,
        },
        "is_suggestion": True,
    }


# ---------------------------------------------------------------------------
# 输出契约
# ---------------------------------------------------------------------------

def load_contract(contract_path: str = None, case_path: str = None):
    fields = list(DEFAULT_CONTRACT_FIELDS)
    source = "default"
    if contract_path and os.path.isfile(contract_path):
        data = read_json(contract_path)
        if isinstance(data, dict) and data:
            fields, source = list(data.keys()), os.path.basename(contract_path)
        elif isinstance(data, list) and data:
            fields = [str(x) for x in data if isinstance(x, str)]
            source = os.path.basename(contract_path)
    if case_path and os.path.isfile(case_path):
        data = read_json(case_path)
        if isinstance(data, dict):
            oc = data.get("output_contract") or data.get("output_requirements")
            if isinstance(oc, dict) and oc:
                fields, source = list(oc.keys()), "case.output_contract"
            elif isinstance(oc, list) and oc:
                fields = [str(x) for x in oc if isinstance(x, str)]
                source = "case.output_contract"
    return _uniq(fields), source


def _empty_for(field: str):
    if field in ("result",):
        return {}
    if field in ("evidence", "uncertainties", "uncertainty", "pending_human", "change_log", "errors", "sources", "turns", "degradations"):
        return []
    return None


# ---------------------------------------------------------------------------
# 命令实现
# ---------------------------------------------------------------------------

def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    info = discover_input(input_dir)
    case_id = extract_case_id(input_dir, info["case_path"])
    turns = parse_turns(input_dir, info)
    fields, contract_source = load_contract(info["contract_path"], info["case_path"])
    ensure_dir(output_dir)
    ensure_dir(work_dir)

    result = {
        "case_id": case_id,
        "status": "partial",
        "runtime": {"started_at": now_ts(), "ended_at": None},
        "input": {
            "input_dir": input_dir,
            "files": [os.path.relpath(f, input_dir).replace("\\", "/") for f in info["files"]],
            "materials_dir": info["materials_dir"],
            "warnings": list(info["warnings"]),
        },
        "output_contract": {"fields": fields, "source": contract_source},
        "turns": [],
        "sources": [],
        "uncertainty": [],
        "uncertainties": [],
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
    }
    for f in fields:
        if f not in result:
            result[f] = _empty_for(f)

    result["change_log"].append({
        "ts": now_ts(), "step": "init",
        "note": "骨架落盘：发现 %d 个轮次，契约字段 %d 个（%s）" % (len(turns), len(fields), contract_source),
    })

    if not info["exists"]:
        result["status"] = "input_error"
        result["errors"].append("输入目录不存在: " + str(input_dir))
    elif not turns:
        result["status"] = "insufficient_evidence"
        result["uncertainty"].append("未从输入中解析出有序轮次/请求")
        result["uncertainties"].append("未从输入中解析出有序轮次/请求")

    # 只落盘元数据与建议边界，不预判、不预写答案
    turn_meta, prior = [], []
    for t in turns:
        card = classify_boundary(t, prior)
        turn_meta.append({
            "turn_id": t["turn_id"], "request_quote": t["request"],
            "attachments": t["attachments"], "suggested_boundary": card,
        })
        prior.append(t)

    write_json(os.path.join(work_dir, "turns_meta.json"), {"case_id": case_id, "turns": turn_meta})
    write_json(os.path.join(work_dir, "input_scan.json"), info)
    write_json(os.path.join(work_dir, "contract_meta.json"), {"fields": fields, "source": contract_source})
    write_json(os.path.join(work_dir, "state.json"), {
        "current_turn": 0,
        "turn_ids": [t["turn_id"] for t in turns],
        "recorded": [],
    })

    result_path = os.path.join(output_dir, "result.json")
    write_json(result_path, result)
    return {
        "result_path": result_path, "status": result["status"], "case_id": case_id,
        "turns_found": len(turns), "contract_fields": fields, "work_dir": work_dir,
    }


def state_command(input_dir: str, output_dir: str, work_dir: str) -> dict:
    state = read_json(os.path.join(work_dir, "state.json")) or {}
    meta = read_json(os.path.join(work_dir, "turns_meta.json")) or {}
    turns = meta.get("turns") or []
    recorded = set(state.get("recorded") or [])
    turn_ids = list(state.get("turn_ids") or [t["turn_id"] for t in turns])
    # 当前轮 = 第一个未记录轮次；全部记录完则指向末尾
    cur = 0
    for i, tid in enumerate(turn_ids):
        if tid not in recorded:
            cur = i
            break
    else:
        cur = len(turn_ids)
    cur_turn = turns[cur] if 0 <= cur < len(turns) else None
    return {
        "case_id": meta.get("case_id"),
        "total_turns": len(turns),
        "current_turn_index": cur,
        "current_turn_id": turn_ids[cur] if cur < len(turn_ids) else (cur_turn or {}).get("turn_id"),
        "recorded_turns": sorted(recorded),
        "current_turn": cur_turn,
        "next_action": "读本轮请求 → 复核边界卡 → 交付真实主响应 → 调用 record 记录",
    }


def record_command(output_dir: str, work_dir: str, turn_id: str = None,
                   boundary_path: str = None, deliverable_path: str = None,
                   boundary_obj: dict = None, deliverable_text: str = None,
                   note: str = None) -> dict:
    result_path = os.path.join(output_dir, "result.json")
    result = read_json(result_path) or {}
    state_path = os.path.join(work_dir, "state.json")
    state = read_json(state_path) or {}

    boundary = boundary_obj
    if boundary_path and os.path.isfile(boundary_path):
        boundary = read_json(boundary_path)
    if boundary is None:
        boundary = {}
    deliverable = deliverable_text
    if deliverable_path and os.path.isfile(deliverable_path):
        deliverable = read_text(deliverable_path)

    turn_id = turn_id or boundary.get("turn_id") or ("T%02d" % (len(result.get("turns") or []) + 1))

    rec = {
        "turn_id": turn_id,
        "request_quote": boundary.get("request_quote", ""),
        "boundary": {k: boundary.get(k) for k in (
            "action", "action_confidence", "object", "object_refs",
            "version", "scope", "clarification", "evidence", "reasons")},
        "deliverable": deliverable,
        "recorded_at": now_ts(),
    }
    if note:
        rec["note"] = note

    turns = list(result.get("turns") or [])
    for i, t in enumerate(turns):
        if t.get("turn_id") == turn_id:
            turns[i] = rec
            break
    else:
        turns.append(rec)
    result["turns"] = turns

    ev_list = list(result.get("evidence") or [])
    for e in boundary.get("evidence") or []:
        item = {"turn_id": turn_id, "locator": e.get("locator"), "quote": e.get("quote")}
        if item not in ev_list:
            ev_list.append(item)
    result["evidence"] = ev_list

    if boundary.get("action_confidence") == "needs_clarification" or boundary.get("clarification"):
        unc = "%s: 需澄清——%s" % (turn_id, boundary.get("clarification") or boundary.get("action"))
        result.setdefault("uncertainty", [])
        result.setdefault("uncertainties", [])
        if unc not in result["uncertainty"]:
            result["uncertainty"].append(unc)
        if unc not in result["uncertainties"]:
            result["uncertainties"].append(unc)

    result.setdefault("change_log", []).append({
        "ts": now_ts(), "step": "record",
        "note": "记录 %s 边界与交付%s" % (turn_id, ("：" + note) if note else ""),
    })

    recorded = list(state.get("recorded") or [])
    if turn_id not in recorded:
        recorded.append(turn_id)
    state["recorded"] = recorded
    state["current_turn"] = len(recorded)
    write_json(state_path, state)

    result["status"] = "partial"
    write_json(result_path, result)
    return {"turn_id": turn_id, "recorded": recorded, "status": result["status"]}


def check_command(output_dir: str, work_dir: str) -> dict:
    result_path = os.path.join(output_dir, "result.json")
    result = read_json(result_path)
    if result is None:
        return {"ok": False, "errors": ["result.json 不存在或不可解析"]}
    issues = []
    fields = (result.get("output_contract") or {}).get("fields") or DEFAULT_CONTRACT_FIELDS
    for f in fields:
        if f not in result:
            issues.append("缺少契约字段: %s" % f)
    if not result.get("case_id"):
        issues.append("缺少 case_id")
    if result.get("status") not in STATUS_ENUM:
        issues.append("status 非法: %s" % result.get("status"))
    for t in result.get("turns") or []:
        b = t.get("boundary") or {}
        if not b.get("action"):
            issues.append("%s 缺少 boundary.action" % t.get("turn_id"))
        for e in b.get("evidence") or []:
            if not e.get("locator") or not e.get("quote"):
                issues.append("%s 存在无 locator/quote 的证据" % t.get("turn_id"))
    if not result.get("change_log"):
        issues.append("change_log 为空")

    meta = read_json(os.path.join(work_dir, "turns_meta.json")) or {}
    total = len(meta.get("turns") or [])
    recorded = len(result.get("turns") or [])
    if not issues and recorded and total and recorded >= total:
        status = "complete"
    elif recorded:
        status = "partial"
    else:
        status = result.get("status") or "partial"
    result["status"] = status
    result.setdefault("runtime", {})["ended_at"] = now_ts()
    write_json(result_path, result)
    return {"ok": not issues, "errors": issues, "status": status,
            "turns_recorded": recorded, "turns_expected": total}


def merge_command(output_dir: str, work_dir: str) -> dict:
    return check_command(output_dir, work_dir)


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------

def _mkfixture(base: str, name: str, case: dict, requests: dict, task_text: str = "# task\n"):
    d = os.path.join(base, name)
    input_dir = os.path.join(d, "input")
    ensure_dir(os.path.join(input_dir, "materials"))
    write_json(os.path.join(input_dir, "case.json"), case)
    with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write(task_text)
    write_json(os.path.join(input_dir, "materials", "requests.json"), requests)
    return d


def selfcheck() -> dict:
    report = {"ok": False, "checks": []}
    base = tempfile.mkdtemp(prefix="wbs_selftest_")
    try:
        # 场景 1：C03 类忠实翻译 → faithful_translate
        d1 = _mkfixture(base, "s1",
                        {"id": "C03", "output_contract": ["case_id", "result", "evidence", "status", "uncertainties"]},
                        {"turns": [{"id": "T01", "request": "请将最初source.txt中的原稿P02完整忠实地译成英文，保留全部内容和判断，只给一段译文。", "attachments": ["source.txt"]}]})
        out1, work1 = os.path.join(d1, "output"), os.path.join(d1, "work")
        r = bootstrap_result(os.path.join(d1, "input"), out1, work1)
        report["checks"].append({"name": "init", "ok": os.path.isfile(r["result_path"]), "detail": r["status"]})
        st = state_command(os.path.join(d1, "input"), out1, work1)
        report["checks"].append({"name": "state", "ok": st.get("total_turns") == 1, "detail": str(st.get("current_turn"))})
        card = classify_boundary({"turn_id": "T01", "request": "请将最初source.txt中的原稿P02完整忠实地译成英文，保留全部内容和判断，只给一段译文。", "attachments": ["source.txt"]}, [])
        report["checks"].append({"name": "classify_faithful", "ok": card["action"] == "faithful_translate", "detail": card["action"]})
        record_command(out1, work1, boundary_obj=card, deliverable_text="忠实译文（示例占位）")
        chk = check_command(out1, work1)
        report["checks"].append({"name": "check", "ok": chk["ok"], "detail": chk["status"]})
        result = read_json(os.path.join(out1, "result.json"))
        has_contract = all(f in result for f in ("case_id", "result", "evidence", "status", "uncertainties"))
        report["checks"].append({"name": "contract_fields", "ok": bool(result.get("case_id")) and has_contract, "detail": "case_id=" + str(result.get("case_id"))})

        # 场景 2：模糊继续处理 → ambiguous/needs_clarification
        card2 = classify_boundary({"turn_id": "T02", "request": "继续处理原稿P02，这次给我一段就行。", "attachments": []}, [])
        report["checks"].append({"name": "classify_ambiguous", "ok": card2["action"] == "ambiguous" and card2["action_confidence"] == "needs_clarification", "detail": card2["action"]})

        # 场景 3：局部授权 → clean + sentence
        card3 = classify_boundary({"turn_id": "T03", "request": "只改原稿首句。", "attachments": []}, [])
        report["checks"].append({"name": "classify_scope", "ok": card3["action"] == "clean" and card3["scope"] == "sentence", "detail": "%s/%s" % (card3["action"], card3["scope"])})

        # 场景 4：只作判断 → judge_only
        card4 = classify_boundary({"turn_id": "T04", "request": "这段该不该清理？只作判断。", "attachments": []}, [])
        report["checks"].append({"name": "classify_judge_only", "ok": card4["action"] == "judge_only", "detail": card4["action"]})

        # 场景 5：空输入目录 → insufficient_evidence，不崩溃
        d5 = os.path.join(base, "s5", "input")
        ensure_dir(d5)
        out5, work5 = os.path.join(base, "s5", "output"), os.path.join(base, "s5", "work")
        r5 = bootstrap_result(d5, out5, work5)
        report["checks"].append({"name": "empty_input", "ok": r5["status"] == "insufficient_evidence", "detail": r5["status"]})

        # 场景 6：坏 JSON → 不崩溃、合法结果
        d6 = _mkfixture(base, "s6", {"id": "C01"}, {"turns": []})
        with open(os.path.join(d6, "input", "materials", "requests.json"), "w", encoding="utf-8") as f:
            f.write("{bad json")
        out6, work6 = os.path.join(d6, "output"), os.path.join(d6, "work")
        r6 = bootstrap_result(os.path.join(d6, "input"), out6, work6)
        report["checks"].append({"name": "bad_json", "ok": r6["status"] in ("insufficient_evidence", "partial", "input_error"), "detail": r6["status"]})

        report["ok"] = all(c["ok"] for c in report["checks"])
    except Exception as e:  # noqa: BLE001
        report["errors"] = ["%s: %s" % (type(e).__name__, e)]
        report["ok"] = False
    return report
