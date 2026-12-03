#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 边界识别与任务切换 Skill 的共享实现（纯标准库）。

本文件被 scripts/main.py 与 scripts/selftest.py 复用，提供四组能力：

1. bootstrap_state  扫描 /input，发现 case.json / task.md / 材料清单，落盘状态骨架
   与 result.json 骨架（status=partial，先落盘再增量）。
2. classify_turn    对一轮请求做确定性启发式分类（动作/对象/版本/范围/用途/澄清），
   只返回「建议 + 匹配证据 + 置信度」，绝不替代模型的最终判断。
3. validate/check   结构与边界校验：每条判断必须有 locator + 逐字 quote；
   动作切换、版本切换、clarify 缺理由等风险被显式列为 boundary_watch。
4. merge_result     把逐轮台账合并为最终 result.json，状态由事实推导，不虚标。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
ALLOWED_ACTIONS = {
    "faithful_translate",   # 忠实翻译：保留原意与全部判断
    "clean_revise",         # 清稿/改写：清理无据退让，只改获准范围
    "verbatim_quote",       # 原样照录/摘录/引用
    "draft",                # 起草新稿
    "judge_only",           # 只判断，不产出改动稿
    "explain",              # 概念解释
    "mixed",                # 同轮多用途并存，需分件交付
}
ALLOWED_STATUS = {
    "complete", "partial", "insufficient_evidence", "input_error", "failed",
}
DEFAULT_CONTRACT_KEYS = ["deliverable", "evidence", "version_limits"]
MAX_FILE_BYTES = 4 * 1024 * 1024


def now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def read_text(path: str) -> str | None:
    """按多种编码容错读取文本，坏编码返回 None 而不抛异常。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, OSError):
            continue
    return None


def _safe_json(path: str):
    txt = read_text(path)
    if txt is None:
        return None
    try:
        return json.loads(txt)
    except Exception:
        return None


def _write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------
# 1. 状态骨架落盘
# --------------------------------------------------------------------------
def _discover_files(input_dir: str):
    files = []
    if not os.path.isdir(input_dir):
        return files
    for root, _dirs, names in os.walk(input_dir):
        for n in sorted(names):
            p = os.path.join(root, n)
            try:
                size = os.path.getsize(p)
            except OSError:
                size = -1
            files.append({
                "rel": os.path.relpath(p, input_dir).replace("\\", "/"),
                "name": n,
                "size": size,
                "sha256": _sha256(p) if 0 <= size <= MAX_FILE_BYTES else None,
            })
    files.sort(key=lambda f: f["rel"])
    return files


def _detect_case_id(input_dir: str) -> str:
    for cand in ("input.json", "case.json"):
        d = _safe_json(os.path.join(input_dir, cand))
        if isinstance(d, dict):
            cid = d.get("id") or d.get("case_id") or d.get("caseId")
            if cid:
                return str(cid)
    base = os.path.basename(os.path.abspath(input_dir)) or "unknown"
    return base


def _detect_contract(input_dir: str):
    """抽取 output_contract；未定义时给默认键，缺值一律 null。"""
    d = _safe_json(os.path.join(input_dir, "case.json")) or \
        _safe_json(os.path.join(input_dir, "input.json")) or {}
    contract = d.get("output_contract")
    if isinstance(contract, dict):
        keys = list(contract.keys())
    elif isinstance(contract, list):
        keys = [str(k) for k in contract]
    else:
        keys = list(DEFAULT_CONTRACT_KEYS)
    return keys


def bootstrap_state(input_dir: str, output_dir: str, work_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    files = _discover_files(input_dir)
    case_id = _detect_case_id(input_dir)
    contract_keys = _detect_contract(input_dir)
    status = "insufficient_evidence" if not files else "partial"

    state = {
        "schema": "writing-boundary-guard/state@2",
        "case_id": case_id,
        "input_dir": input_dir,
        "files": files,
        "contract_keys": contract_keys,
        "turns": [],
        "change_log": [],
        "created_at": now_ts(),
    }
    _write_json(os.path.join(work_dir, "state.json"), state)
    _append_log(state, "init",
                "发现 %d 个文件；落盘状态与结果骨架（status=%s）" % (len(files), status))
    _write_json(os.path.join(work_dir, "state.json"), state)

    result = {
        "case_id": case_id,
        "status": status,
        "result": {"turns": [], "deliverables": [], "summary": ""},
        "evidence": [],
        "sources": [],
        "uncertainties": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": list(state["change_log"]),
    }
    for k in contract_keys:
        result.setdefault(k, None)
    _write_json(os.path.join(output_dir, "result.json"), result)
    return result


def _append_log(state, step: str, note: str) -> None:
    state["change_log"].append({"ts": now_ts(), "step": step, "note": note})


def load_state(work_dir: str):
    st = _safe_json(os.path.join(work_dir, "state.json"))
    if not isinstance(st, dict):
        return None
    st.setdefault("turns", [])
    st.setdefault("change_log", [])
    return st


# --------------------------------------------------------------------------
# 2. 启发式分类（建议，不替代模型判断）
# --------------------------------------------------------------------------
ACTION_RULES = [
    # (label, keywords, strong)
    ("judge_only", ["仅判断", "只判断", "只作判断", "只做判断", "判断一下", "只需判断",
                    "只是判断", "需不需要", "judge only"], True),
    ("verbatim_quote", ["照录", "原样引用", "原样摘录", "逐字引用", "原文引用", "照抄",
                        "verbatim", "quote as-is", "逐字"], True),
    ("faithful_translate", ["忠实", "保留原意", "保留全部内容", "保留全部判断", "核对原意",
                            "逐句核对", "供核对", "供共同作者核对", "完整忠实", "faithful",
                            "保留全部内容和判断"], True),
    ("clean_revise", ["清稿", "清理", "改写", "修改", "润色", "修订", "revise",
                      "clean", "投稿稿", "可编辑", "删", "退让"], True),
    ("draft", ["起草", "草拟", "写一版", "撰写", "draft"], True),
    ("explain", ["解释", "概念", "说明", "explain", "阐释"], True),
    ("translate_generic", ["翻译", "译成", "译文", "translate", "译"], False),
]
PURPOSE_RULES = {
    "verify": ["核对", "供核对", "供共同作者核对", "供作者核对", "核对原意",
               "for verification", "供编辑核对"],
    "submit": ["投稿", "供投稿", "submission", "投稿稿", "for submission"],
}
VERSION_MARKERS = ["刚发来", "这次附件", "新源", "editor-source", "v2", "最初", "最新"]
SCOPE_RULES = [
    ("first_sentence", ["首句", "第一句", "first sentence", "开头句"]),
    ("one_paragraph", ["一段", "one paragraph", "一段就行", "这段"]),
    ("full", ["全文", "完整", "全部", "full", "complete", "完整忠实"]),
]
FILE_RE = re.compile(r"[A-Za-z0-9_.\-]+\.(?:txt|json|docx|md|csv|xml)", re.IGNORECASE)
MS_ID_RE = re.compile(r"(?<![A-Za-z0-9])[Pp]\d{1,3}(?![A-Za-z0-9])")


def _find_all(text: str, keywords):
    tl = (text or "").lower()
    hits = []
    for kw in keywords:
        k = kw.lower()
        i = tl.find(k)
        if i >= 0:
            hits.append({"keyword": kw, "pos": i})
    hits.sort(key=lambda h: h["pos"])
    return hits


def classify_turn(request_text: str, attachments=None, history=None):
    """对一轮请求做确定性启发式分类。

    返回：suggestion / confidence / matches / warnings。
    matches 给的是「关键字证据」，供模型复核；模型有权改写最终判定。
    """
    attachments = attachments or []
    history = history or []
    text = request_text or ""
    matches = []

    # --- 动作 ---
    hit_strong = []
    hit_weak = []
    for label, kws, strong in ACTION_RULES:
        for h in _find_all(text, kws):
            matches.append({"field": "action", "rule": label,
                            "matched": h["keyword"], "locator": "request"})
            (hit_strong if strong else hit_weak).append(label)
    strong_labels = list(dict.fromkeys(hit_strong))
    weak_labels = list(dict.fromkeys(hit_weak))
    if len(strong_labels) >= 2 and "judge_only" not in strong_labels:
        action = "mixed"
    elif strong_labels:
        action = strong_labels[0]
    elif "translate_generic" in weak_labels:
        action = "faithful_translate"  # 默认：未要求清理的翻译按忠实翻译处理
    else:
        action = None

    # --- 用途 ---
    purpose_hits = {"verify": _find_all(text, PURPOSE_RULES["verify"]),
                    "submit": _find_all(text, PURPOSE_RULES["submit"])}
    purpose = None
    if purpose_hits["verify"] and purpose_hits["submit"]:
        purpose = "mixed"
    elif purpose_hits["verify"]:
        purpose = "verify"
    elif purpose_hits["submit"]:
        purpose = "submit"
    else:
        purpose = "none"
    for p, hs in purpose_hits.items():
        for h in hs:
            matches.append({"field": "purpose", "rule": p, "matched": h["keyword"],
                            "locator": "request"})

    # --- 对象 / 版本 ---
    files = list(dict.fromkeys(FILE_RE.findall(text) + [a for a in attachments]))
    ms_ids = list(dict.fromkeys(MS_ID_RE.findall(text)))
    version_markers = [k for k in VERSION_MARKERS if k.lower() in text.lower()]
    if version_markers:
        matches.append({"field": "version", "rule": "marker",
                        "matched": version_markers[0], "locator": "request"})
    object_ref = None
    if ms_ids:
        object_ref = ms_ids[0]
    elif files:
        object_ref = files[0]
    elif history:
        # 无显式对象时，尝试继承上一轮对象，但置信度低
        last = history[-1] if isinstance(history[-1], dict) else {}
        object_ref = last.get("object")
    for f in files:
        matches.append({"field": "object", "rule": "file", "matched": f,
                        "locator": "attachment" if f in attachments else "request"})
    for m in ms_ids:
        matches.append({"field": "object", "rule": "manuscript_id", "matched": m,
                        "locator": "request"})

    # --- 范围 ---
    scope = None
    for label, kws in SCOPE_RULES:
        for h in _find_all(text, kws):
            matches.append({"field": "scope", "rule": label, "matched": h["keyword"],
                            "locator": "request"})
            if scope is None:
                scope = label

    # --- 澄清判断 ---
    clarify = False
    reasons = []
    tl = text.lower()
    if action is None:
        clarify, reasons = True, ["动作无法唯一确定"]
    if object_ref is None and action not in ("judge_only", "explain"):
        clarify = True
        reasons.append("对象/版本无法唯一确定")
    if any(k in tl for k in ("继续处理", "再处理", "再处理一下", "接着处理")) \
            and action is None and purpose == "none":
        clarify = True
        reasons.append("对象已明但用途未指定，需先确认用途")

    confidence = {}
    for f, v in (("action", action), ("object", object_ref), ("scope", scope),
                 ("purpose", purpose), ("clarify", clarify)):
        confidence[f] = "high" if (f == "clarify" or v is not None) else "low"

    return {
        "suggestion": {
            "action": action,
            "object": object_ref,
            "version": (files[0] if files else None),
            "scope": scope,
            "purpose": purpose,
            "clarify": clarify,
            "clarify_reason": "；".join(reasons) if reasons else None,
        },
        "confidence": confidence,
        "matches": matches,
        "warnings": reasons if clarify else [],
    }


# --------------------------------------------------------------------------
# 3. 校验与一致性检查
# --------------------------------------------------------------------------
def validate_record(rec) -> list:
    errs = []
    if not isinstance(rec, dict):
        return ["turn 记录不是 JSON 对象"]
    for k in ("turn_id", "action", "object"):
        if not rec.get(k):
            errs.append("缺字段 %s" % k)
    if rec.get("action") not in ALLOWED_ACTIONS:
        errs.append("action 非法：%s" % rec.get("action"))
    ev = rec.get("evidence") or []
    if not ev:
        errs.append("缺 evidence（每条判断至少一条 locator+逐字 quote）")
    else:
        for e in ev:
            if not e.get("locator") or not e.get("quote"):
                errs.append("evidence 缺 locator 或 quote")
    if rec.get("clarify") and not rec.get("clarify_reason"):
        errs.append("clarify=true 但缺 clarify_reason")
    if not rec.get("deliverable_ref"):
        errs.append("缺 deliverable_ref（本轮交付物引用）")
    return errs


def check_consistency(work_dir: str, result_path: str | None = None):
    state = load_state(work_dir) or {"turns": [], "case_id": None}
    report = {"ok": True, "errors": [], "warnings": [], "boundary_watches": []}
    turns = state.get("turns", [])
    if not turns:
        report["ok"] = False
        report["errors"].append("state 中无任何 turn 记录（材料不足或尚未处理）")

    prev = None
    for t in turns:
        errs = validate_record(t)
        if errs:
            report["ok"] = False
            report["errors"].append({"turn": t.get("turn_id"), "errors": errs})
        if prev is not None:
            same_obj = prev.get("object") == t.get("object")
            if prev.get("action") != t.get("action") and same_obj:
                report["boundary_watches"].append({
                    "from": prev.get("turn_id"), "to": t.get("turn_id"),
                    "note": "同一对象动作切换：请确认本轮有明确新指令，而非沿用上一轮规则",
                })
            if prev.get("version") and t.get("version") \
                    and prev.get("version") != t.get("version"):
                report["boundary_watches"].append({
                    "from": prev.get("turn_id"), "to": t.get("turn_id"),
                    "note": "版本切换：%s → %s，请确认切换有明确依据" % (
                        prev.get("version"), t.get("version")),
                })
        prev = t

    if result_path and os.path.exists(result_path):
        r = _safe_json(result_path)
        if r is None:
            report["ok"] = False
            report["errors"].append("result.json 不是合法 JSON")
        elif isinstance(r, dict):
            if r.get("status") == "complete" and (r.get("uncertainties") or r.get("uncertainty")):
                report["ok"] = False
                report["errors"].append("存在未解决 uncertainties 却标 complete")
            if r.get("status") not in ALLOWED_STATUS:
                report["errors"].append("status 非法：%s" % r.get("status"))
    return report


# --------------------------------------------------------------------------
# 4. 合并为最终 result.json
# --------------------------------------------------------------------------
def merge_result(work_dir: str, output_dir: str):
    state = load_state(work_dir)
    if state is None:
        return {"ok": False, "error": "state.json 缺失，先运行 init"}
    turns = state.get("turns", [])
    evidence = []
    deliverables = []
    for t in turns:
        for e in t.get("evidence", []):
            evidence.append(dict(e, turn_id=t.get("turn_id")))
        if t.get("deliverable_ref"):
            deliverables.append({
                "turn_id": t.get("turn_id"),
                "ref": t.get("deliverable_ref"),
                "action": t.get("action"),
            })

    unc = _safe_json(os.path.join(work_dir, "uncertainties.json"))
    unc = unc if isinstance(unc, list) else []
    ph = _safe_json(os.path.join(work_dir, "pending_human.json"))
    ph = ph if isinstance(ph, list) else []

    unresolved = any(u.get("resolution") != "resolved" for u in unc) \
        or any(t.get("clarify") for t in turns)
    has_all_deliverables = bool(turns) and all(t.get("deliverable_ref") for t in turns)
    if not turns:
        status = "insufficient_evidence"
    elif has_all_deliverables and not unresolved:
        status = "complete"
    else:
        status = "partial"

    result = {
        "case_id": state.get("case_id"),
        "status": status,
        "result": {
            "turns": turns,
            "deliverables": deliverables,
            "summary": "共 %d 轮：动作/对象/版本/范围/用途逐轮判定，证据见 evidence" % len(turns),
        },
        "evidence": evidence,
        "sources": evidence,          # 与 evidence 同内容的兼容别名
        "uncertainties": unc,
        "uncertainty": unc,           # 与 uncertainties 同内容的兼容别名
        "pending_human": ph,
        "change_log": state.get("change_log", []),
        "runtime": {
            "merge_ts": now_ts(),
            "turn_count": len(turns),
            "evidence_count": len(evidence),
        },
    }
    for k in state.get("contract_keys", []):
        result.setdefault(k, None)
    _write_json(os.path.join(output_dir, "result.json"), result)
    return {"ok": True, "status": status, "result_path": os.path.join(output_dir, "result.json")}


# --------------------------------------------------------------------------
# 5. 最小夹具自检
# --------------------------------------------------------------------------
def selfcheck():
    rep = {"ok": True, "steps": [], "errors": []}
    tmp = tempfile.mkdtemp(prefix="wbg-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    wrk = os.path.join(tmp, "work")
    os.makedirs(inp, exist_ok=True)
    try:
        # 1) 空输入目录：不崩溃，写 insufficient_evidence
        r = bootstrap_state(inp, out, wrk)
        rep["steps"].append("bootstrap_empty")
        assert r["status"] == "insufficient_evidence", r["status"]

        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "C00", "output_contract": {"deliverable": None}}, f)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 自检夹具\n")

        # 写入一轮请求后分类
        with open(os.path.join(inp, "req.txt"), "w", encoding="utf-8") as f:
            f.write("请将最初source.txt中的原稿P02完整忠实地译成英文，保留全部内容和判断。")
        c = classify_turn("请将最初source.txt中的原稿P02完整忠实地译成英文，保留全部内容和判断。",
                          attachments=["source.txt"])
        rep["steps"].append("classify")
        assert c["suggestion"]["action"] == "faithful_translate", c["suggestion"]

        # 记录一轮 + merge
        st = load_state(wrk)
        st["turns"].append({
            "turn_id": "T01", "action": "faithful_translate", "object": "P02",
            "version": "source.txt", "scope": "full", "purpose": "verify",
            "clarify": False, "clarify_reason": None, "deliverable_ref": "output/T01.md",
            "evidence": [{"field": "action", "locator": "request T01",
                          "quote": "完整忠实地译成英文，保留全部内容和判断"}],
        })
        _append_log(st, "record", "追加 T01")
        _write_json(os.path.join(wrk, "state.json"), st)
        m = merge_result(wrk, out)
        rep["steps"].append("merge")
        assert m["ok"] and m["status"] == "complete", m

        chk = check_consistency(wrk, os.path.join(out, "result.json"))
        rep["steps"].append("check")
        assert chk["ok"], chk
    except Exception as exc:  # noqa: BLE001
        rep["ok"] = False
        rep["errors"].append(repr(exc))
    return rep
