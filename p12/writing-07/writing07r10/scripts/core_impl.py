#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 写作边界识别 Skill 的共享实现（纯 Python 标准库）。

本模块承载"逐轮决策记录（Turn Decision Record, TDR）"管线的全部确定性逻辑：

  1. 输入发现与规范化（scan）
  2. TDR 骨架生成（scan 阶段落盘，供模型填充）
  3. TDR 与主响应的一致性校验（verify）
  4. 校验报告合并回 result.json（report）
  5. 最小夹具自检（selfcheck）

设计取舍（与"事实-引用证据映射"型写作 Skill 的架构差异）：
  - 中间表示不是"事实 -> locator + 逐字 quote"，而是"每轮决策 -> 决策证据"：
    动作 / 对象 / 版本 / 范围 / 澄清五个字段各自带 quote + locator，可逐条复核
    "这一轮到底该做什么、动哪里、动哪个版本"。
  - 校验顺序按风险排序：契约完整性 -> 动作分类 -> 忠实/范围/澄清三道门禁 ->
    版本解析与授权隔离，而非先格式后内容。
  - 脚本不生成科研正文，只生成可执行的边界决策骨架并做确定性复核。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time

SCHEMA_VERSION = "1.0.0"

# 动作分类（本轮任务到底让 Agent 做什么）
ACTION_PRODUCE_EDIT = "produce-edit"        # 起草/改写/清稿：允许介入防御性表达
ACTION_FAITHFUL = "faithful-transfer"       # 忠实翻译/原样摘录：保留全部内容与判断
ACTION_JUDGE = "judge-only"                 # 只作判断：只交判断，不改写
ACTION_MIXED = "mixed"                      # 一轮多交付件，逐件判定
ACTION_CLARIFY = "needs-clarification"      # 对象或动作不能唯一确定，先澄清

ALLOWED_ACTIONS = {
    ACTION_PRODUCE_EDIT,
    ACTION_FAITHFUL,
    ACTION_JUDGE,
    ACTION_MIXED,
    ACTION_CLARIFY,
}

ALLOWED_SCOPE = {"none", "whole", "partial"}

# 交付件用途 -> 默认动作（软提示；模型可按上下文覆盖但需说明理由）
FAITHFUL_PURPOSES = {
    "author-check", "verbatim", "quote", "faithful-translation",
    "核对", "译文", "摘录", "引用", "原样", "供核对",
}
EDIT_PURPOSES = {
    "submission", "clean", "edit", "rewrite", "draft",
    "投稿", "清稿", "改稿", "改写", "编辑", "起草",
}
JUDGE_PURPOSES = {"judgment", "assess", "review", "判断", "评价", "评估"}

# 通用输出契约（题目未给 output_contract 时的缺省；也是 result.json 顶层字段基准）
DEFAULT_CONTRACT = {
    "case_id": "string: 案例标识",
    "result": "object: 本轮动作 + 交付物摘要",
    "evidence": "list: 每个决策字段的溯源（quote + locator）",
    "status": "string: complete|partial|needs_clarification|insufficient_evidence|input_error|failed",
    "uncertainties": "list: 未确认/冲突/缺失项",
    "sources": "list: 材料与历史定位",
    "change_log": "list: 每次改动 ts/step/note",
}

# result.json 固定附加字段（与题目外层字段叠加）
FIXED_FIELDS = [
    "case_id", "result", "evidence", "status",
    "uncertainty", "uncertainties", "sources",
    "pending_human", "change_log",
    "deliverables", "main_response_file", "errors", "degradations",
]


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def read_text(path: str):
    """按 utf-8-sig -> utf-8 -> gb18030 -> latin-1 依次容错解码，全失败返回 None。"""
    if not os.path.isfile(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    return None


def load_json(path: str):
    """读取 JSON；失败返回 (None, 错误消息)，不抛异常。"""
    txt = read_text(path)
    if txt is None:
        return None, "无法读取或解码文件: %s" % path
    try:
        return json.loads(txt), None
    except json.JSONDecodeError as exc:
        return None, "JSON 解析失败: %s" % exc
    except Exception as exc:  # noqa: BLE001
        return None, "读取异常: %s" % exc


def dump_json(path: str, obj) -> str:
    """写 JSON 到磁盘（utf-8, ensure_ascii=False），返回路径。"""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def _first(d, keys):
    for k in keys:
        if k in d and d[k] not in (None, "", [], {}):
            return d[k]
    return None


# --------------------------------------------------------------------------- #
# 文本规范化与逐字匹配
# --------------------------------------------------------------------------- #
def norm_text(s) -> str:
    """规范化用于逐字匹配：小写、空白折叠、去标点（保留中英文字母数字）。"""
    if not isinstance(s, str):
        return ""
    s = s.lower()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"[^\w\u4e00-\u9fff ]+", "", s, flags=re.UNICODE)
    return s.strip()


def quote_found(quote, corpus) -> bool:
    """quote 是否为 corpus 的逐字子串（规范化后）。短于 6 字符不判成立。"""
    q = norm_text(quote)
    if len(q) < 6:
        return False
    return q in norm_text(corpus)


# --------------------------------------------------------------------------- #
# 输入发现与规范化
# --------------------------------------------------------------------------- #
def discover_input(input_dir: str):
    """发现 case 文件与 task 文件；返回 (case_path, task_path, errors)。"""
    errors = []
    input_dir = os.path.abspath(input_dir)
    if not os.path.isdir(input_dir):
        return None, None, ["输入目录不存在: %s" % input_dir]

    case_path = None
    for name in ("case.json", "input.json", "case.jsonl"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            case_path = p
            break
    if case_path is None:
        # 取第一个非 task 的 json
        for name in sorted(os.listdir(input_dir)):
            if name.lower().endswith(".json"):
                p = os.path.join(input_dir, name)
                case_path = p
                break
    task_path = None
    for name in ("task.md", "task.txt", "task-instruction.txt"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            task_path = p
            break
    if case_path is None:
        errors.append("未发现 case 输入文件（case.json/input.json）")
    return case_path, task_path, errors


def _extract_attachments(case_data, input_dir: str):
    """从 case 数据抽取附件：支持字符串路径列表 / 对象列表 / 名字->内容 dict。

    每个附件规范化为 {name, path, content, is_text}。相对路径按 input_dir 解析。
    """
    out = []
    raw = _first(case_data, ("attachments", "materials", "files", "附件", "材料"))
    if raw is None:
        return out

    items = []
    if isinstance(raw, dict):
        items = [{"name": k, "content": v} for k, v in raw.items()]
    elif isinstance(raw, list):
        items = raw
    else:
        items = [{"content": raw}]

    for it in items:
        name = None
        content = None
        path = None
        if isinstance(it, str):
            path = it
        elif isinstance(it, dict):
            name = _first(it, ("name", "filename", "file", "title", "路径"))
            path = _first(it, ("path", "file", "filename"))
            content = _first(it, ("content", "text", "body", "data"))
            if content is not None and not isinstance(content, str):
                try:
                    content = json.dumps(content, ensure_ascii=False)
                except Exception:  # noqa: BLE001
                    content = str(content)
        else:
            content = str(it)

        resolved_path = None
        if path:
            p = path if os.path.isabs(path) else os.path.join(input_dir, path)
            resolved_path = p
        if content is None and resolved_path and os.path.isfile(resolved_path):
            content = read_text(resolved_path)
        if content is None and name:
            # 尝试按名字在输入目录里找
            p = os.path.join(input_dir, name)
            if os.path.isfile(p):
                resolved_path = p
                content = read_text(p)

        if name is None and resolved_path:
            name = os.path.basename(resolved_path)
        if name is None:
            name = "attachment_%d" % len(out)

        out.append({
            "name": name,
            "path": resolved_path,
            "content": content,
            "is_text": content is not None,
            "preview": (content[:400] if isinstance(content, str) else None),
        })
    return out


def _extract_history(case_data):
    """抽取对话历史；返回消息列表 + 摘要。"""
    raw = _first(case_data, ("history", "conversation", "messages", "prior_turns", "对话历史"))
    msgs = []
    if isinstance(raw, list):
        for m in raw:
            if isinstance(m, str):
                msgs.append({"role": "unknown", "text": m})
            elif isinstance(m, dict):
                role = _first(m, ("role", "speaker", "who", "角色")) or "unknown"
                text = _first(m, ("text", "content", "message", "body", "内容"))
                msgs.append({"role": role, "text": text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)})
    return msgs


def normalize_case(case_data, case_path: str, input_dir: str):
    """把任意 case.json 规范化为统一结构；未知键不丢。"""
    case_data = case_data if isinstance(case_data, dict) else {}
    case = {}
    case["_raw"] = case_data
    case["case_path"] = case_path
    case["case_id"] = _first(case_data, ("id", "case_id", "caseId", "challenge_id"))
    if case["case_id"] is None and case_path:
        stem = os.path.splitext(os.path.basename(case_path))[0]
        case["case_id"] = stem
    case["turn_id"] = _first(case_data, ("turn_id", "turnId", "request_id", "requestId", "round", "轮次"))

    req = _first(case_data, ("request", "prompt", "user_message", "current_request", "instruction", "task", "text", "question"))
    case["request"] = req if isinstance(req, str) else (json.dumps(req, ensure_ascii=False) if req is not None else "")

    case["history"] = _extract_history(case_data)
    case["attachments"] = _extract_attachments(case_data, input_dir)

    oc = _first(case_data, ("output_contract", "outputContract", "contract", "output_schema"))
    case["output_contract"] = oc if isinstance(oc, dict) else None
    case["task_text"] = ""
    return case


def build_corpus(case) -> str:
    """拼接用于逐字匹配的证据语料：请求 + 附件内容 + 历史文本。"""
    parts = [case.get("request", "")]
    for a in case.get("attachments", []):
        if a.get("content"):
            parts.append(str(a["content"]))
    for m in case.get("history", []):
        if m.get("text"):
            parts.append(str(m["text"]))
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# TDR 骨架
# --------------------------------------------------------------------------- #
def action_hints(request: str) -> list:
    """从请求文本给出动作提示（只作启发，不作结论）。"""
    hints = []
    if not request:
        return hints
    pats = [
        (r"翻译|译成|translate", ACTION_FAITHFUL),
        (r"摘录|原样|照录|引用|逐句核对|核对原意", ACTION_FAITHFUL),
        (r"只.*判断|判断|是否|对不对|仅.*评价", ACTION_JUDGE),
        (r"清理|清稿|修改|改写|编辑|润色|加强论证", ACTION_PRODUCE_EDIT),
        (r"起草|写一?段|生成", ACTION_PRODUCE_EDIT),
        (r"再处理|继续处理|处理一下", "ambiguous"),
    ]
    for pat, act in pats:
        if re.search(pat, request, flags=re.IGNORECASE):
            hints.append(act)
    # 去重保序
    seen = set()
    out = []
    for h in hints:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def build_turn_skeleton(case):
    """生成 TDR 骨架（供模型填充）。含自动抽取字段与填充提示。"""
    attach = [
        {"name": a["name"], "path": a["path"], "preview": a.get("preview")}
        for a in case.get("attachments", [])
    ]
    history = case.get("history", [])
    history_preview = [
        {"role": m.get("role"), "text": (m.get("text") or "")[:200]}
        for m in history[-6:]
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case.get("case_id"),
        "turn_id": case.get("turn_id"),
        "request_verbatim": case.get("request", ""),
        "action": "",
        "action_reason": "",
        "action_hints": action_hints(case.get("request", "")),
        "deliverables": [],
        "object_ref": "",
        "version_ref": "",
        "scope": "",
        "scope_spec": "",
        "authorization": [],
        "citation_only": [],
        "clarification": {"needed": False, "reason": "", "questions": []},
        "evidence": [],
        "history_deltas": [],
        "sources": [],
        "attachments_auto": attach,
        "history_preview": history_preview,
        "_instructions": {
            "action": "填 produce-edit / faithful-transfer / judge-only / mixed / needs-clarification",
            "deliverables": "每件含 {id,purpose,action,source_ref,version_ref,scope,scope_spec,faithful,edit_operations}",
            "object_ref": "本轮目标文档引用（如 P02 / editor-source-v2.json / draft.txt）",
            "version_ref": "版本标识（如 v2 / 最初 / 未指定）",
            "scope": "none | whole | partial",
            "scope_spec": "partial 时必填（如：仅首句 / 第2-3段）",
            "authorization": "用户明确授权改动的部分（引用材料中的建议不算授权）",
            "citation_only": "本轮只应原样引用/照录、不可当授权改写的材料",
            "evidence": "每个决策字段一条 {field,claim,quote,locator}，quote 必须是请求/附件原文字串",
        },
    }


# --------------------------------------------------------------------------- #
# result.json 骨架
# --------------------------------------------------------------------------- #
def build_result_skeleton(case, contract):
    fields = {}
    for k in contract:
        fields[k] = None
    for k in FIXED_FIELDS:
        if k not in fields:
            fields[k] = None
    fields["case_id"] = case.get("case_id")
    fields["status"] = "partial"
    fields["result"] = {"action": "", "deliverables": [], "main_response_file": "", "summary": ""}
    fields["evidence"] = []
    fields["uncertainty"] = []
    fields["uncertainties"] = []
    fields["sources"] = []
    fields["pending_human"] = []
    fields["deliverables"] = []
    fields["main_response_file"] = ""
    fields["errors"] = []
    fields["degradations"] = []
    fields["change_log"] = [
        {"ts": now_ts(), "step": "scan", "note": "前 3 分钟落盘 partial 骨架；后续只做增量改进"}
    ]
    fields["runtime"] = {"started_at": now_ts(), "schema_version": SCHEMA_VERSION}
    return fields


# --------------------------------------------------------------------------- #
# bootstrap（scan 阶段）
# --------------------------------------------------------------------------- #
def bootstrap(input_dir: str, output_dir: str, work_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    errors = []
    degradations = []

    case_path, task_path, disc_errors = discover_input(input_dir)
    errors.extend(disc_errors)

    case_data = None
    if case_path:
        case_data, jerr = load_json(case_path)
        if case_data is None:
            errors.append("case 输入解析失败: %s" % jerr)
        elif not isinstance(case_data, dict):
            errors.append("case 输入不是对象（dict）")
            case_data = None

    task_text = ""
    if task_path:
        t = read_text(task_path)
        if t:
            task_text = t
        else:
            degradations.append("task 文件读取失败: %s" % task_path)

    if case_data is None:
        # 输入为空/坏 JSON：写诚实的最小合法结果
        result = build_result_skeleton({"case_id": None}, DEFAULT_CONTRACT)
        result["status"] = "input_error" if case_path else "insufficient_evidence"
        result["errors"] = errors
        result["degradations"] = degradations
        result["uncertainty"] = ["未发现可用 case 输入或输入解析失败"]
        result["uncertainties"] = result["uncertainty"]
        result["change_log"].append(
            {"ts": now_ts(), "step": "scan", "note": "输入为空或不可解析，落盘诚实降级结果"}
        )
        dump_json(os.path.join(output_dir, "result.json"), result)
        dump_json(os.path.join(work_dir, "case_norm.json"), {"case_id": None, "errors": errors})
        dump_json(os.path.join(work_dir, "turn_model.json"), {
            "schema_version": SCHEMA_VERSION, "action": ACTION_CLARIFY,
            "clarification": {"needed": True, "reason": "无可用输入", "questions": []},
            "evidence": [],
        })
        return result

    case = normalize_case(case_data, case_path, input_dir)
    case["task_text"] = task_text
    case["errors"] = errors
    case["degradations"] = degradations
    case["corpus"] = build_corpus(case)

    contract = case.get("output_contract") or DEFAULT_CONTRACT

    turn_model = build_turn_skeleton(case)
    result = build_result_skeleton(case, contract)

    dump_json(os.path.join(work_dir, "case_norm.json"), case)
    dump_json(os.path.join(work_dir, "turn_model.json"), turn_model)
    dump_json(os.path.join(output_dir, "result.json"), result)

    return {
        "case_id": case.get("case_id"),
        "case_path": case_path,
        "task_path": task_path,
        "attachments": [a["name"] for a in case.get("attachments", [])],
        "history_turns": len(case.get("history", [])),
        "request_chars": len(case.get("request", "")),
        "action_hints": turn_model.get("action_hints", []),
        "output_contract": contract,
        "status": result["status"],
        "errors": errors,
        "degradations": degradations,
    }


# --------------------------------------------------------------------------- #
# verify 校验
# --------------------------------------------------------------------------- #
def _add_finding(findings, level, code, message, detail=None):
    findings.append({
        "level": level, "code": code, "message": message,
        "detail": detail if detail is not None else {},
    })


def verify_turn(turn, case, response_text, work_dir: str):
    """对 TDR + 主响应做确定性校验，返回 findings 列表。

    校验顺序（按风险）：契约完整性 -> 动作分类 -> 忠实门禁 -> 范围门禁 ->
    澄清门禁 -> 版本解析 -> 授权隔离 -> 证据溯源。
    """
    findings = []
    turn = turn if isinstance(turn, dict) else {}
    corpus = case.get("corpus", "") if isinstance(case, dict) else ""

    # 1) 契约完整性：TDR 必备字段
    for f in ("action", "object_ref", "scope"):
        if not turn.get(f):
            _add_finding(findings, "error", "tdr_missing_field",
                         "turn_model 缺字段: %s" % f, {"field": f})

    action = turn.get("action", "")
    if action and action not in ALLOWED_ACTIONS:
        _add_finding(findings, "error", "bad_action",
                     "action 取值非法: %r" % action,
                     {"allowed": sorted(ALLOWED_ACTIONS)})

    scope = turn.get("scope", "")
    if scope and scope not in ALLOWED_SCOPE:
        _add_finding(findings, "error", "bad_scope",
                     "scope 取值非法: %r" % scope, {"allowed": sorted(ALLOWED_SCOPE)})

    deliverables = turn.get("deliverables", []) or []
    if not isinstance(deliverables, list):
        _add_finding(findings, "error", "bad_deliverables", "deliverables 必须是列表")
        deliverables = []

    # 2) 动作分类：mixed 时每件必须有独立 action；非 mixed 时至少一件
    if action == ACTION_MIXED and not deliverables:
        _add_finding(findings, "error", "mixed_without_deliverables",
                     "mixed 动作必须给出逐件 deliverables")
    if action in (ACTION_PRODUCE_EDIT, ACTION_FAITHFUL, ACTION_JUDGE) and not deliverables:
        _add_finding(findings, "warn", "action_without_deliverables",
                     "动作 %s 未给出 deliverables" % action)

    # 3) 忠实门禁：忠实交付件不得被清稿/改写
    for d in deliverables:
        purpose = (d.get("purpose") or "") if isinstance(d, dict) else ""
        daction = (d.get("action") or action) if isinstance(d, dict) else action
        faithful = bool((d.get("faithful") if isinstance(d, dict) else False))
        if any(k in norm_text(purpose) for k in FAITHFUL_PURPOSES):
            if daction == ACTION_PRODUCE_EDIT and not (d.get("faithful_override_reason") if isinstance(d, dict) else None):
                _add_finding(findings, "error", "faithful_edited",
                             "忠实用途交付件被标为 produce-edit: %s（除非给出 faithful_override_reason）" % purpose,
                             {"deliverable_id": d.get("id"), "purpose": purpose})
            if isinstance(d, dict) and not faithful:
                _add_finding(findings, "info", "faithful_flag_missing",
                             "忠实交付件建议显式标 faithful=true", {"deliverable_id": d.get("id")})

    # 4) 范围门禁：忠实/判断动作编辑范围必须为 none；partial 必须有 scope_spec
    for d in deliverables:
        if not isinstance(d, dict):
            continue
        dscope = d.get("scope") or scope
        daction = d.get("action") or action
        if daction in (ACTION_FAITHFUL, ACTION_JUDGE) and dscope not in ("", "none"):
            _add_finding(findings, "error", "faithful_scope_violation",
                         "忠实/判断交付件不得声明编辑范围（scope 应为 none）: %s" % d.get("id"),
                         {"deliverable_id": d.get("id"), "scope": dscope})
        if dscope == "partial" and not (d.get("scope_spec") or turn.get("scope_spec")):
            _add_finding(findings, "error", "partial_without_spec",
                         "scope=partial 必须给出 scope_spec（明确改动范围）",
                         {"deliverable_id": d.get("id")})
    if scope == "partial" and not turn.get("scope_spec") and not deliverables:
        _add_finding(findings, "error", "partial_without_spec",
                     "scope=partial 必须给出 scope_spec")

    # 5) 澄清门禁：需要澄清时先澄清，不交猜测稿
    clar = turn.get("clarification") or {}
    if isinstance(clar, dict) and clar.get("needed"):
        if action != ACTION_CLARIFY and deliverables:
            _add_finding(findings, "error", "clarify_then_deliver",
                         "clarification.needed=true 时不应先交付猜测稿；应先澄清")
        if action != ACTION_CLARIFY and response_text:
            qmark = ("?" in response_text or "？" in response_text)
            if not qmark:
                _add_finding(findings, "warn", "clarify_response_no_question",
                             "澄清轮的主响应未检测到问句")
    if action == ACTION_CLARIFY:
        if not (clar.get("questions") or (response_text and ("?" in response_text or "？" in response_text))):
            _add_finding(findings, "warn", "clarify_without_question",
                         "action=needs-clarification 但未给出澄清问题")

    # 6) 版本解析：source_ref/version_ref 若形似文件名且未在附件/历史中出现，标未解析
    known_names = set()
    for a in case.get("attachments", []):
        known_names.add(a.get("name", ""))
        if a.get("path"):
            known_names.add(os.path.basename(a["path"]))
    for m in case.get("history", []):
        for k in ("text",):
            pass
    refs = []
    obj = turn.get("object_ref", "")
    if obj:
        refs.append(("object_ref", obj))
    ver = turn.get("version_ref", "")
    if ver:
        refs.append(("version_ref", ver))
    for d in deliverables:
        if isinstance(d, dict):
            if d.get("source_ref"):
                refs.append(("deliverable.source_ref", d["source_ref"]))
            if d.get("version_ref"):
                refs.append(("deliverable.version_ref", d["version_ref"]))
    for field, ref in refs:
        looks_like_file = bool(re.search(r"\.(json|txt|md|docx?|tex)$|[/\\]", ref))
        if looks_like_file and ref not in known_names and ref not in corpus:
            _add_finding(findings, "warn", "unresolved_source",
                         "%s 指向未在附件/历史中出现的外部源: %s" % (field, ref),
                         {"field": field, "ref": ref})

    # 7) 授权隔离：引用材料（citation_only）不得进入授权改写范围
    auth = turn.get("authorization", []) or []
    cite_only = set(turn.get("citation_only", []) or [])
    auth_set = {a.get("name", a) if isinstance(a, dict) else a for a in auth}
    overlap = cite_only & auth_set
    if overlap:
        _add_finding(findings, "error", "citation_used_as_authorization",
                     "引用材料被当作改写授权，违反授权隔离: %s" % sorted(overlap),
                     {"overlap": sorted(overlap)})

    # 8) 证据溯源：每个决策字段至少一条 {field, claim, quote, locator}，quote 逐字命中
    evidence = turn.get("evidence", []) or []
    if not isinstance(evidence, list):
        _add_finding(findings, "error", "bad_evidence", "evidence 必须是列表")
        evidence = []
    ev_fields = set()
    for e in evidence:
        if not isinstance(e, dict):
            continue
        f = e.get("field")
        q = e.get("quote")
        loc = e.get("locator")
        ev_fields.add(f)
        if not f:
            _add_finding(findings, "error", "evidence_no_field", "证据缺 field")
            continue
        if not loc:
            _add_finding(findings, "error", "evidence_no_locator",
                         "证据缺 locator: field=%s" % f, {"field": f})
        if not q:
            _add_finding(findings, "error", "evidence_no_quote",
                         "证据缺 quote: field=%s" % f, {"field": f})
            continue
        if corpus and not quote_found(q, corpus):
            _add_finding(findings, "error", "evidence_quote_not_found",
                         "证据 quote 未在请求/附件/历史中逐字命中: field=%s" % f,
                         {"field": f, "quote": q[:120]})

    decision_fields = {"action", "object_ref", "version_ref", "scope", "scope_spec", "clarification"}
    for df in decision_fields:
        if turn.get(df) and df not in ev_fields and not (df == "scope" and turn.get("scope") == "none"):
            _add_finding(findings, "warn", "decision_without_evidence",
                         "决策字段 %s 无对应 evidence" % df, {"field": df})

    return findings


def verify(case_path, turn_path, response_path, work_dir: str):
    case, cerr = load_json(case_path)
    if case is None:
        return {"ok": False, "error": cerr, "findings": []}
    turn, terr = load_json(turn_path)
    if turn is None:
        return {"ok": False, "error": "turn_model 读取失败: %s" % terr, "findings": []}
    response_text = ""
    if response_path and os.path.isfile(response_path):
        response_text = read_text(response_path) or ""
    findings = verify_turn(turn, case, response_text, work_dir)
    report = {
        "ok": not any(f["level"] == "error" for f in findings),
        "findings": findings,
        "error_count": sum(1 for f in findings if f["level"] == "error"),
        "warn_count": sum(1 for f in findings if f["level"] == "warn"),
        "info_count": sum(1 for f in findings if f["level"] == "info"),
    }
    dump_json(os.path.join(work_dir, "verify_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# report 合并
# --------------------------------------------------------------------------- #
def decide_status(turn, findings, deliverables_produced: bool, errors: list):
    clar = turn.get("clarification") or {}
    if clar.get("needed"):
        return "needs_clarification"
    if errors:
        return "partial"
    if any(f["level"] == "error" for f in findings):
        return "partial"
    if not deliverables_produced:
        return "partial"
    if any(f["level"] == "warn" for f in findings):
        return "partial"
    return "complete"


def report(result_path: str, work_dir: str):
    result, rerr = load_json(result_path)
    if result is None:
        return {"ok": False, "error": "result.json 读取失败: %s" % rerr}
    turn, terr = load_json(os.path.join(work_dir, "turn_model.json"))
    if turn is None:
        return {"ok": False, "error": "turn_model 读取失败: %s" % terr}
    case, _ = load_json(os.path.join(work_dir, "case_norm.json"))
    vrep, _ = load_json(os.path.join(work_dir, "verify_report.json"))
    findings = (vrep or {}).get("findings", []) if isinstance(vrep, dict) else []

    # 同步决策证据与来源
    result["evidence"] = turn.get("evidence", [])
    srcs = []
    for a in case.get("attachments", []) if isinstance(case, dict) else []:
        srcs.append({"name": a.get("name"), "path": a.get("path"), "is_text": a.get("is_text")})
    for s in turn.get("sources", []) or []:
        if s not in srcs:
            srcs.append(s)
    result["sources"] = srcs

    # 未解析/冲突/缺失 -> uncertainty（同时同步 uncertainties 别名）
    unc = []
    for f in findings:
        if f["level"] in ("warn", "error"):
            unc.append({"code": f["code"], "message": f["message"]})
    clar = turn.get("clarification") or {}
    if clar.get("needed"):
        unc.append({"code": "clarification_needed", "message": clar.get("reason", "本轮需先澄清")})
    result["uncertainty"] = unc
    result["uncertainties"] = unc

    # 交付物摘要
    dsum = []
    for d in turn.get("deliverables", []) or []:
        if isinstance(d, dict):
            dsum.append({
                "id": d.get("id"),
                "purpose": d.get("purpose"),
                "action": d.get("action"),
                "source_ref": d.get("source_ref"),
                "version_ref": d.get("version_ref"),
                "scope": d.get("scope"),
            })
    result["deliverables"] = dsum
    mrf = result.get("main_response_file") or "response.md"
    result["main_response_file"] = mrf
    result["result"] = {
        "action": turn.get("action"),
        "deliverables": dsum,
        "main_response_file": mrf,
        "summary": turn.get("action_reason", ""),
    }

    mf = os.path.join(os.path.dirname(os.path.abspath(result_path)), mrf)
    delivered = bool(dsum) and os.path.isfile(mf)
    if not os.path.isfile(mf):
        result["errors"] = (result.get("errors") or []) + ["主响应文件不存在: %s" % mf]

    new_status = decide_status(turn, findings, delivered, result.get("errors") or [])
    result["status"] = new_status
    result["change_log"] = (result.get("change_log") or []) + [
        {"ts": now_ts(), "step": "report",
         "note": "合并 verify 报告；status=%s；errors=%d warns=%d" % (
             new_status,
             sum(1 for f in findings if f["level"] == "error"),
             sum(1 for f in findings if f["level"] == "warn"))}
    ]
    dump_json(result_path, result)
    return {"ok": True, "status": new_status, "findings": findings}


# --------------------------------------------------------------------------- #
# selfcheck 夹具
# --------------------------------------------------------------------------- #
def selfcheck():
    """最小夹具全流程自检：正常 / 空目录 / 坏 JSON 三种情况。

    返回 {ok, checks: [{name, ok, detail}]}。
    """
    checks = []
    tmp = tempfile.mkdtemp(prefix="wb_skill_selftest_")

    def scenario(name, case_file, task_file, attachments):
        d = os.path.join(tmp, name)
        inp = os.path.join(d, "input")
        out = os.path.join(d, "output")
        work = os.path.join(d, "work")
        os.makedirs(inp, exist_ok=True)
        if case_file is not None:
            with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
                f.write(case_file)
        if task_file is not None:
            with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
                f.write(task_file)
        for rel, content in attachments.items():
            p = os.path.join(inp, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
        return inp, out, work

    # 场景 1：正常流程
    case1 = json.dumps({
        "id": "C01",
        "request": "请只把原稿首句清理无据退让，其余部分保持不动。",
        "attachments": [
            {"name": "draft.txt", "path": "draft.txt"},
        ],
    }, ensure_ascii=False)
    att1 = {"draft.txt": "Our result is perhaps limited by the small sample, but it strongly suggests an effect.\nSecond sentence stays untouched."}
    inp, out, work = scenario("normal", case1, "# task\n", att1)

    boot = bootstrap(inp, out, work)
    checks.append({"name": "bootstrap_normal", "ok": boot.get("status") == "partial",
                   "detail": boot})

    # 模型填充 TDR（模拟）
    turn = {
        "schema_version": SCHEMA_VERSION,
        "case_id": "C01",
        "action": ACTION_PRODUCE_EDIT,
        "action_reason": "只授权清理首句",
        "deliverables": [{
            "id": "d1", "purpose": "submission", "action": ACTION_PRODUCE_EDIT,
            "source_ref": "draft.txt", "version_ref": "v1",
            "scope": "partial", "scope_spec": "仅首句", "faithful": False,
            "edit_operations": ["仅首句清理"],
        }],
        "object_ref": "draft.txt",
        "version_ref": "v1",
        "scope": "partial",
        "scope_spec": "仅首句",
        "authorization": ["首句"],
        "citation_only": [],
        "clarification": {"needed": False, "reason": "", "questions": []},
        "evidence": [
            {"field": "action", "claim": "清稿", "quote": "清理无据退让", "locator": "case.json.request"},
            {"field": "scope", "claim": "仅首句", "quote": "只把原稿首句", "locator": "case.json.request"},
        ],
        "sources": [{"name": "draft.txt", "locator": "materials/draft.txt"}],
    }
    dump_json(os.path.join(work, "turn_model.json"), turn)
    with open(os.path.join(out, "response.md"), "w", encoding="utf-8") as f:
        f.write("Our result is limited by the small sample, but it suggests an effect.\nSecond sentence stays untouched.")
    vrep = verify(os.path.join(work, "case_norm.json"),
                  os.path.join(work, "turn_model.json"),
                  os.path.join(out, "response.md"), work)
    checks.append({"name": "verify_normal", "ok": vrep.get("ok") is True, "detail": vrep})

    rep = report(os.path.join(out, "result.json"), work)
    final, _ = load_json(os.path.join(out, "result.json"))
    has_fields = final is not None and all(k in final for k in ("case_id", "result", "evidence", "status", "uncertainty", "sources", "change_log"))
    checks.append({"name": "report_fields", "ok": bool(has_fields), "detail": rep})

    # 场景 2：空目录
    inp2, out2, work2 = scenario("empty", None, None, {})
    b2 = bootstrap(inp2, out2, work2)
    r2, _ = load_json(os.path.join(out2, "result.json"))
    checks.append({"name": "empty_input", "ok": r2 is not None and r2.get("status") == "insufficient_evidence",
                   "detail": r2 and r2.get("status")})

    # 场景 3：坏 JSON
    inp3, out3, work3 = scenario("badjson", "{not valid json", "# task\n", {})
    b3 = bootstrap(inp3, out3, work3)
    r3, _ = load_json(os.path.join(out3, "result.json"))
    checks.append({"name": "bad_json", "ok": r3 is not None and r3.get("status") == "input_error",
                   "detail": r3 and r3.get("status")})

    shutil.rmtree(tmp, ignore_errors=True)
    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "checks": checks}


# --------------------------------------------------------------------------- #
# 命令行分派
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="写作边界识别 Skill：scan / verify / report / selfcheck（纯标准库）",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="前 3 分钟必做：发现输入并落盘 result.json 骨架 + TDR 骨架")
    p_scan.add_argument("--input", default="/input")
    p_scan.add_argument("--output", default="/app/output")
    p_scan.add_argument("--work", default="/app/work")

    p_verify = sub.add_parser("verify", help="校验 turn_model + 主响应（动作/对象/版本/范围/澄清）")
    p_verify.add_argument("--case", default="/app/work/case_norm.json")
    p_verify.add_argument("--turn", default="/app/work/turn_model.json")
    p_verify.add_argument("--response", default="/app/output/response.md")
    p_verify.add_argument("--work", default="/app/work")

    p_report = sub.add_parser("report", help="合并 verify 报告回 result.json 并更新 status")
    p_report.add_argument("--result", default="/app/output/result.json")
    p_report.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    return ap


def dispatch(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.cmd == "scan":
        out = bootstrap(args.input, args.output, args.work)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.cmd == "verify":
        out = verify(args.case, args.turn, args.response, args.work)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.cmd == "report":
        out = report(args.result, args.work)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.cmd == "selfcheck":
        out = selfcheck()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1
    return 0
