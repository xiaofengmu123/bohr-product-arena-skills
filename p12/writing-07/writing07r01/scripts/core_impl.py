# -*- coding: utf-8 -*-
"""core_impl.py — 任务边界识别 Skill 的共享实现（纯标准库）。

职责：发现输入、落盘骨架、校验逐轮 decision trace 的证据溯源、做一致性检查、
合并报告。本模块不生成科研内容，只做索引、校验与收口。

所有函数都容错：空输入、坏 JSON、坏编码、缺键均不抛异常，返回诚实状态。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time

ALLOWED_ACTIONS = {
    "draft",
    "clean_edit",
    "faithful_translate",
    "verbatim_quote",
    "judge_only",
    "clarify",
}

FIXED_FIELDS = [
    "status",
    "result",
    "evidence",
    "sources",
    "version_limits",
    "uncertainty",
    "uncertainties",
    "pending_human",
    "change_log",
    "errors",
]

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB，超出跳过并记录
MAX_MATERIAL_TEXT = 512 * 1024   # 材料文本入库上限，超出截断记录


# --------------------------------------------------------------------------
# 基础 IO（容错）
# --------------------------------------------------------------------------
def read_text(path, max_bytes=MAX_FILE_BYTES):
    """按 utf-8-sig 读取文本，坏编码降级 latin-1，超限返回截断并记 overflow。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    if size > max_bytes:
        return "", "overflow", "file_too_large"
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                return f.read(), "ok", None
        except UnicodeDecodeError:
            continue
        except OSError as e:
            return "", "error", str(e)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read(), "replace", "undecodable_bytes"


def load_json(path):
    """容错读 JSON；返回 (obj, status, error)。"""
    text, io_status, io_error = read_text(path)
    if io_status == "error":
        return None, "error", io_error
    if io_status == "overflow":
        return None, "error", io_error
    if not text.strip():
        return None, "empty", "empty_file"
    try:
        return json.loads(text), "ok", None
    except json.JSONDecodeError as e:
        return None, "bad_json", str(e)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def norm(s):
    """空白归一化，用于逐字 quote 匹配。"""
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def now_ts():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------
def find_input_files(input_dir):
    """扫描输入目录，返回 case.json / task.md / 材料清单。不假设固定文件名。"""
    case_path = None
    task_path = None
    materials = []
    input_dir = os.path.abspath(input_dir)
    if not os.path.isdir(input_dir):
        return None, None, [], ["input_dir_missing"]

    def walk(root):
        found = []
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in sorted(filenames):
                full = os.path.join(dirpath, fn)
                found.append(full)
        return found

    for full in walk(input_dir):
        base = os.path.basename(full).lower()
        if base == "case.json" and case_path is None:
            case_path = full
        elif base in ("task.md", "task-instruction.txt") and task_path is None:
            task_path = full
        elif _is_material(base):
            materials.append(full)
    return case_path, task_path, materials, []


def _is_material(basename):
    """材料文件识别：文本/office/数据/JSON（排除 case.json 与 task.md）。"""
    ext = os.path.splitext(basename)[1].lower()
    if ext in (".txt", ".md", ".json", ".csv", ".tsv", ".docx", ".pdf", ".doc", ".xml"):
        return True
    return False


def compute_sha256(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return "unavailable"


# --------------------------------------------------------------------------
# 索引构建
# --------------------------------------------------------------------------
def _dig(obj, keys, default=None):
    if isinstance(obj, dict):
        for k in keys:
            if k in obj:
                return obj[k]
    return default


def _as_text(val):
    if val is None:
        return "[无法解析]"
    if isinstance(val, str):
        return val
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def extract_case_id(case_obj, case_path, input_dir):
    if isinstance(case_obj, dict):
        for k in ("case_id", "id", "challenge_id"):
            v = case_obj.get(k)
            if isinstance(v, str) and v:
                return v
    if case_path:
        return os.path.splitext(os.path.basename(case_path))[0]
    return os.path.basename(os.path.abspath(input_dir)) or "unknown"


def extract_output_contract(case_obj):
    if isinstance(case_obj, dict) and isinstance(case_obj.get("output_contract"), dict):
        return dict(case_obj["output_contract"])
    return None


def extract_turns(case_obj, case_path):
    """容错抽取轮次：兼容 turns/requests/rounds/messages 等键与列表直接给。"""
    turns = []
    gaps = []
    if case_obj is None:
        return turns, ["case_unreadable"]
    raw = None
    if isinstance(case_obj, dict):
        raw = _dig(case_obj, ["turns", "requests", "rounds", "messages",
                              "conversation", "history", "dialogue"])
    elif isinstance(case_obj, list):
        raw = case_obj
    if raw is None:
        return turns, ["no_turns_found"]
    if not isinstance(raw, list):
        return turns, ["turns_not_list"]

    for i, item in enumerate(raw):
        turn_id = f"T{i + 1:02d}"
        req_text = None
        att_names = []
        if isinstance(item, dict):
            tid = _dig(item, ["turn_id", "id", "turn", "request_id", "round", "turnId"])
            if tid is not None:
                turn_id = str(tid)
            req = _dig(item, ["request", "text", "content", "instruction",
                              "message", "query", "user", "prompt"])
            if isinstance(req, dict):
                req_text = _as_text(_dig(req, ["text", "content", "message", "value"], req))
            else:
                req_text = _as_text(req)
            atts = _dig(item, ["attachments", "materials", "files", "attached", "attachments_list"])
            if isinstance(atts, list):
                for a in atts:
                    if isinstance(a, dict):
                        nm = _dig(a, ["name", "filename", "file", "path"], "")
                        att_names.append(_as_text(nm))
                    else:
                        att_names.append(_as_text(a))
            elif isinstance(atts, str):
                att_names.append(atts)
        elif isinstance(item, str):
            req_text = item
        else:
            continue

        loc = _locator(case_path, "turns", i, "request")
        turns.append({
            "turn_id": turn_id,
            "index": i,
            "request": {"locator": loc, "quote": req_text if req_text is not None else "[无法解析]"},
            "attachments": att_names,
        })
    if not turns:
        gaps.append("no_turns_found")
    return turns, gaps


def _locator(case_path, kind, idx, field):
    base = os.path.basename(case_path) if case_path else "case.json"
    return f"{base}#{kind}[{idx}].{field}"


def index_materials(material_paths):
    mats = []
    gaps = []
    for p in material_paths:
        text, io_status, _err = read_text(p, MAX_MATERIAL_TEXT)
        name = os.path.basename(p)
        if io_status == "overflow":
            text, _s, _e = read_text(p, MAX_MATERIAL_TEXT)
        status = "ok" if io_status in ("ok", "replace") else "unparseable"
        if status == "unparseable":
            gaps.append(f"{name}: 无法解析")
        mats.append({
            "name": name,
            "path": p,
            "locator": f"materials/{name}",
            "sha256": compute_sha256(p),
            "text": text if status == "ok" else "",
            "parse_status": status,
        })
    return mats, gaps


def build_content_index(session_index, material_index):
    """locator -> 原文内容 的解析表（用于逐字 quote 校验）。"""
    index = {}
    for t in session_index.get("turns", []):
        req = t.get("request") or {}
        index[t.get("turn_id", "")] = req.get("quote", "")
        if req.get("locator"):
            index[req["locator"]] = req.get("quote", "")
    for m in material_index.get("materials", []):
        if m.get("parse_status") == "ok":
            index[m.get("name", "")] = m.get("text", "")
            index[m.get("locator", "")] = m.get("text", "")
            index[m.get("path", "")] = m.get("text", "")
    return index


# --------------------------------------------------------------------------
# Step 0: init 骨架落盘
# --------------------------------------------------------------------------
def bootstrap_result(input_dir, output_dir, work_dir):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    ts = now_ts()
    case_path, task_path, material_paths, find_errors = find_input_files(input_dir)

    result = {"status": "partial", "change_log": [], "errors": []}
    change_log = []

    if case_path is None:
        result["status"] = "insufficient_evidence" if not find_errors else "input_error"
        result["case_id"] = "unknown"
        result["errors"] = find_errors or ["case.json_missing"]
        result["change_log"].append({"ts": ts, "step": "init", "note": "未发现 case.json"})
        result["result"] = {}
        result["evidence"] = []
        result["sources"] = []
        result["uncertainty"] = ["输入目录中未发现 case.json"]
        result["uncertainties"] = result["uncertainty"]
        result["pending_human"] = []
        result["version_limits"] = []
        write_json(os.path.join(output_dir, "result.json"), result)
        write_json(os.path.join(work_dir, "session_index.json"),
                   {"case_id": "unknown", "turns": [], "gaps": find_errors})
        write_json(os.path.join(work_dir, "material_index.json"),
                   {"materials": [], "gaps": []})
        return result

    case_obj, case_status, case_err = load_json(case_path)
    case_id = extract_case_id(case_obj, case_path, input_dir)

    if case_status in ("bad_json", "error", "empty"):
        result["status"] = "input_error"
        result["case_id"] = case_id
        result["errors"] = [f"case.json {case_status}: {case_err}"]
        result["change_log"].append({"ts": ts, "step": "init", "note": "case.json 无法解析"})
        result["result"] = {}
        result["evidence"] = []
        result["sources"] = []
        result["uncertainty"] = [f"case.json {case_status}: {case_err}"]
        result["uncertainties"] = result["uncertainty"]
        result["pending_human"] = []
        result["version_limits"] = []
        write_json(os.path.join(output_dir, "result.json"), result)
        write_json(os.path.join(work_dir, "session_index.json"),
                   {"case_id": case_id, "turns": [], "gaps": ["case_unreadable"]})
        write_json(os.path.join(work_dir, "material_index.json"),
                   {"materials": [], "gaps": []})
        return result

    turns, turn_gaps = extract_turns(case_obj, case_path)
    mats, mat_gaps = index_materials(material_paths)

    session_index = {
        "case_id": case_id,
        "input_root": os.path.abspath(input_dir),
        "case_path": case_path,
        "task_path": task_path,
        "turns": turns,
        "gaps": turn_gaps,
    }
    material_index = {"materials": mats, "gaps": mat_gaps}

    contract = extract_output_contract(case_obj)
    # output_contract 全部字段原样回填，缺值给 null/[]；再叠加固定字段
    result["case_id"] = case_id
    if contract:
        for k in contract:
            result[k] = None if not isinstance(contract[k], (dict, list)) else contract[k]
    result["result"] = {}
    result["evidence"] = []
    result["sources"] = [{"case_path": case_path, "task_path": task_path,
                          "turn_count": len(turns),
                          "material_count": len(mats)}]
    result["version_limits"] = []
    result["uncertainty"] = list(turn_gaps) + list(mat_gaps)
    result["uncertainties"] = result["uncertainty"]
    result["pending_human"] = []
    result["change_log"] = [{"ts": ts, "step": "init",
                             "note": f"骨架落盘：{len(turns)} 轮、{len(mats)} 份材料"}]
    result["errors"] = list(find_errors)

    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "session_index.json"), session_index)
    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    return result


# --------------------------------------------------------------------------
# 逐字 quote 匹配
# --------------------------------------------------------------------------
def quote_matches(quote, content):
    q = norm(quote)
    c = norm(content)
    if not q:
        return False, "empty_quote"
    if not c:
        return False, "content_unavailable"
    return q in c, None


# --------------------------------------------------------------------------
# Step 2: evidence 校验
# --------------------------------------------------------------------------
def validate_evidence(result_path, work_dir):
    result, r_status, r_err = load_json(result_path)
    issues = []
    if result is None:
        return {"ok": False, "status": "failed", "issues": [f"result.json {r_status}: {r_err}"],
                "counts": {}}
    session_index, _, _ = load_json(os.path.join(work_dir, "session_index.json"))
    material_index, _, _ = load_json(os.path.join(work_dir, "material_index.json"))
    session_index = session_index or {}
    material_index = material_index or {}
    content = build_content_index(session_index, material_index)

    decisions = _load_decisions(work_dir)
    if decisions is None:
        return {"ok": False, "status": "partial",
                "issues": ["decisions.json 未产出或无法解析"], "counts": {}}

    turn_ids = {t.get("turn_id") for t in session_index.get("turns", [])}
    n_comp = 0
    n_evid = 0
    n_dangling = 0
    n_unresolved = 0
    n_badquote = 0

    for d in decisions.get("decisions", []):
        tid = d.get("turn_id")
        if tid not in turn_ids:
            issues.append(f"{tid}: 悬空 turn_id（会话索引中不存在）")
            n_dangling += 1
        for c in d.get("components", []):
            n_comp += 1
            cid = c.get("component_id", tid or "?")
            action = c.get("action")
            if action not in ALLOWED_ACTIONS:
                issues.append(f"{cid}: 未知动作 {action}")
            ev = c.get("evidence") or []
            if not ev:
                issues.append(f"{cid}: 缺少 evidence（每项判定必须有 locator + 逐字 quote）")
                continue
            for e in ev:
                n_evid += 1
                loc = e.get("locator", "")
                q = e.get("quote", "")
                if not loc or not q:
                    issues.append(f"{cid}: evidence 缺 locator 或 quote")
                    continue
                src = _resolve_content(loc, content)
                if src is None:
                    issues.append(f"{cid}: locator 无法解析：{loc}")
                    n_unresolved += 1
                    continue
                ok, why = quote_matches(q, src)
                if not ok:
                    issues.append(f"{cid}: quote 与 {loc} 原文不匹配（{why}）")
                    n_badquote += 1

    ok = (not issues) and n_comp > 0
    return {
        "ok": ok,
        "status": "complete" if ok else "partial",
        "issues": issues,
        "counts": {
            "turns": len(decisions.get("decisions", [])),
            "components": n_comp,
            "evidence_entries": n_evid,
            "dangling_turns": n_dangling,
            "unresolved_locators": n_unresolved,
            "mismatched_quotes": n_badquote,
        },
    }


def _load_decisions(work_dir):
    for name in ("decisions.json", "decision_trace.json"):
        p = os.path.join(work_dir, name)
        if os.path.exists(p):
            obj, st, _ = load_json(p)
            return obj if st == "ok" else None
    # 回退：从 result.json 的 evidence 读
    return None


def _resolve_content(loc, content_index):
    if loc in content_index:
        return content_index[loc]
    # 宽松匹配：locator 含材料名或 turn_id
    base = loc.split("#")[0]
    for key, val in content_index.items():
        if key and (key in loc or (base and base.endswith(key))):
            return val
    return None


# --------------------------------------------------------------------------
# Step 3: 一致性检查
# --------------------------------------------------------------------------
def check_consistency(result_path, work_dir):
    result, r_status, r_err = load_json(result_path)
    issues = []
    if result is None:
        return {"ok": False, "issues": [f"result.json {r_status}: {r_err}"], "counts": {}}
    decisions = _load_decisions(work_dir)
    if decisions is None:
        return {"ok": False, "issues": ["decisions.json 未产出"], "counts": {}}
    session_index, _, _ = load_json(os.path.join(work_dir, "session_index.json"))
    session_index = session_index or {}
    turn_ids = {t.get("turn_id") for t in session_index.get("turns", [])}
    n_faithful_violation = 0
    n_scope_issue = 0
    n_clarify_issue = 0
    n_version_issue = 0

    for d in decisions.get("decisions", []):
        tid = d.get("turn_id", "?")
        for c in d.get("components", []):
            cid = c.get("component_id", tid)
            action = c.get("action")
            scope = c.get("scope") or {}
            out = c.get("output_ref")
            constraints = c.get("constraints_observed") or []
            # 忠实守卫：忠实任务不得清稿（忽略否定式约束，如 "no defensive cleanup"）
            if action in ("faithful_translate", "verbatim_quote"):
                for s in constraints:
                    if _is_positive_cleanup(s):
                        issues.append(f"{cid}: 忠实任务约束与动作冲突（不得清稿/删减）：{s}")
                        n_faithful_violation += 1
                if out and any(t in str(out).lower() for t in ("clean", "polish", "revise", "edit", "rewrite")):
                    issues.append(f"{cid}: 忠实任务交付物疑似改稿，应原样/译文")
                    n_faithful_violation += 1
            # 澄清守卫：clarify 不得产出最终文本
            if action == "clarify":
                if out:
                    issues.append(f"{cid}: 澄清任务不应产出最终交付物")
                    n_clarify_issue += 1
                if not c.get("needs_clarification"):
                    issues.append(f"{cid}: clarify 动作缺少 needs_clarification 依据")
                    n_clarify_issue += 1
            # 范围守卫：clean_edit 必须有授权范围
            if action == "clean_edit":
                if scope.get("authorized") is False:
                    issues.append(f"{cid}: 清稿范围未获授权")
                    n_scope_issue += 1
                if not scope.get("mode"):
                    issues.append(f"{cid}: 清稿缺少范围 mode（whole_document / specific_scope）")
                    n_scope_issue += 1
            # 版本守卫：引用的版本需能在材料索引中定位（除非显式 unknown）
            ver = c.get("version")
            if ver and ver not in ("unknown", None):
                if ver not in _known_materials(work_dir):
                    issues.append(f"{cid}: 版本 {ver} 无法在材料索引中定位")
                    n_version_issue += 1

    ok = not issues
    return {
        "ok": ok,
        "issues": issues,
        "counts": {
            "faithful_violations": n_faithful_violation,
            "scope_issues": n_scope_issue,
            "clarify_issues": n_clarify_issue,
            "version_issues": n_version_issue,
        },
    }


def _is_positive_cleanup(s):
    """约束串是否表达‘清稿/删减’（忽略否定式）。"""
    low = norm(s).lower()
    has_cleanup = any(k in low for k in
                      ("删", "清", "clean", "remove", "delete", "polish",
                       "revise", "rewrite", "改", "tighten", "harden"))
    has_negation = any(k in low for k in
                       ("no ", "not ", "without ", "avoid ", "preserve ",
                        "keep ", "保留", "禁止", "不得", "不做", "不"))
    return has_cleanup and not has_negation


def _known_materials(work_dir):
    mi, _, _ = load_json(os.path.join(work_dir, "material_index.json"))
    names = set()
    if isinstance(mi, dict):
        for m in mi.get("materials", []):
            names.add(m.get("name", ""))
            names.add(os.path.basename(m.get("path", "")))
    return names


# --------------------------------------------------------------------------
# Step 4: merge 收口
# --------------------------------------------------------------------------
def merge_reports(result_path, work_dir):
    result, r_status, r_err = load_json(result_path)
    if result is None:
        return {"ok": False, "status": "failed", "issues": [f"result.json {r_status}: {r_err}"]}

    ev = _load_json_if_exists(os.path.join(work_dir, "evidence_report.json"))
    chk = _load_json_if_exists(os.path.join(work_dir, "check_report.json"))
    decisions = _load_decisions(work_dir)
    session_index = _load_json_if_exists(os.path.join(work_dir, "session_index.json"))
    material_index = _load_json_if_exists(os.path.join(work_dir, "material_index.json"))

    if decisions is not None:
        result["evidence"] = decisions.get("decisions", [])
        result["result"] = _build_result_index(decisions)
    if session_index is not None:
        result["sources"] = _build_sources(session_index, material_index)
    if ev is not None or chk is not None:
        result["change_log"].append({
            "ts": now_ts(), "step": "merge",
            "note": "合并 evidence/check 报告",
        })

    # 收口 uncertainties
    unc = list(result.get("uncertainty") or [])
    if isinstance(ev, dict) and ev.get("issues"):
        unc.extend([f"evidence: {i}" for i in ev["issues"]])
    if isinstance(chk, dict) and chk.get("issues"):
        unc.extend([f"check: {i}" for i in chk["issues"]])
    # 去重保序
    seen, dedup = set(), []
    for u in unc:
        k = norm(u)
        if k and k not in seen:
            seen.add(k)
            dedup.append(u)
    result["uncertainty"] = dedup
    result["uncertainties"] = dedup

    result["version_limits"] = _build_version_limits(decisions, material_index)

    ev_ok = ev is None or ev.get("ok") is True
    chk_ok = chk is None or chk.get("ok") is True
    has_evidence = bool(result.get("evidence"))
    output_dir = os.path.dirname(os.path.abspath(result_path))
    has_deliverables = _has_deliverables(result, output_dir)
    if result.get("status") not in ("insufficient_evidence", "input_error"):
        if ev_ok and chk_ok and has_evidence and has_deliverables and not dedup:
            result["status"] = "complete"
        else:
            result["status"] = "partial"

    if not isinstance(result.get("errors"), list):
        result["errors"] = []
    write_json(result_path, result)
    return {
        "ok": ev_ok and chk_ok,
        "status": result["status"],
        "uncertainty_count": len(dedup),
    }


def _load_json_if_exists(path):
    if os.path.exists(path):
        obj, st, _ = load_json(path)
        return obj if st == "ok" else None
    return None


def _build_result_index(decisions):
    """从 decisions 生成 result 主响应索引（turn_id -> 交付件列表）。"""
    out = {}
    if not isinstance(decisions, dict):
        return out
    for d in decisions.get("decisions", []):
        tid = d.get("turn_id")
        comps = d.get("components", [])
        out[tid] = [{
            "component_id": c.get("component_id"),
            "action": c.get("action"),
            "object": c.get("object"),
            "version": c.get("version"),
            "purpose": c.get("purpose"),
            "scope": c.get("scope"),
            "output_ref": c.get("output_ref"),
        } for c in comps]
    return out


def _build_sources(session_index, material_index):
    sources = []
    for t in (session_index or {}).get("turns", []):
        sources.append({"kind": "turn_request", "turn_id": t.get("turn_id"),
                        "locator": (t.get("request") or {}).get("locator"),
                        "quote": (t.get("request") or {}).get("quote")})
    for m in (material_index or {}).get("materials", []):
        sources.append({"kind": "material", "name": m.get("name"),
                        "locator": m.get("locator"), "sha256": m.get("sha256"),
                        "parse_status": m.get("parse_status")})
    return sources


def _build_version_limits(decisions, material_index):
    limits = []
    mat_names = {m.get("name") for m in (material_index or {}).get("materials", [])}
    if not isinstance(decisions, dict):
        return limits
    for d in decisions.get("decisions", []):
        for c in d.get("components", []):
            obj = c.get("object")
            ver = c.get("version")
            if obj or ver:
                limits.append({
                    "turn_id": d.get("turn_id"),
                    "object": obj,
                    "version": ver,
                    "source_material": ver if ver in mat_names else None,
                    "scope": c.get("scope"),
                })
    return limits


def _has_deliverables(result, output_dir):
    """主响应已产出：result 索引非空且其 output_ref 指向的文件实际存在。"""
    res = result.get("result")
    if not isinstance(res, dict) or not res:
        return False
    refs = []
    for comps in res.values():
        if isinstance(comps, list):
            for c in comps:
                if isinstance(c, dict) and c.get("output_ref"):
                    refs.append(c["output_ref"])
    if not refs:
        return False
    return all(os.path.exists(os.path.join(output_dir, r)) for r in refs)


# --------------------------------------------------------------------------
# selfcheck：最小夹具全流程
# --------------------------------------------------------------------------
def selfcheck():
    import tempfile
    tmp = tempfile.mkdtemp(prefix="wbg_selfcheck_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(os.path.join(inp, "materials"))
        case = {
            "case_id": "C-fixture",
            "turns": [
                {"turn_id": "T01", "request": "请把原稿 P02 完整忠实地译成英文，保留全部内容与判断。",
                 "attachments": ["source.txt"]},
                {"turn_id": "T02", "request": "只改首句，清掉多余的退让。", "attachments": []},
            ],
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(inp, "materials", "source.txt"), "w", encoding="utf-8") as f:
            f.write("Original P02 text. It contains a negative statement.\nSecond sentence.")
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# fixture task\n")

        r = bootstrap_result(inp, out, work)
        if r["status"] not in ("partial", "complete"):
            return {"ok": False, "reason": "init status 意外"}

        decisions = {"case_id": "C-fixture", "decisions": [
            {"turn_id": "T01", "components": [{
                "component_id": "T01.1", "action": "faithful_translate", "object": "P02",
                "version": "source.txt", "purpose": "author_check",
                "scope": {"mode": "whole_document", "authorized": True},
                "needs_clarification": False,
                "evidence": [{"locator": "case.json#turns[0].request",
                              "quote": "完整忠实地译成英文，保留全部内容与判断",
                              "supports": "action=faithful_translate"}],
                "output_ref": "turns/T01_translation.md",
                "constraints_observed": ["preserve all content and judgments", "no defensive cleanup"],
            }]},
            {"turn_id": "T02", "components": [{
                "component_id": "T02.1", "action": "clean_edit", "object": "P02",
                "version": "source.txt", "purpose": "submission",
                "scope": {"mode": "specific_scope", "range": "first sentence", "authorized": True},
                "needs_clarification": False,
                "evidence": [{"locator": "case.json#turns[1].request",
                              "quote": "只改首句，清掉多余的退让",
                              "supports": "scope=specific_scope;action=clean_edit"}],
                "output_ref": "turns/T02_edit.md",
                "constraints_observed": ["only first sentence", "keep sourced results and limitations"],
            }]},
        ]}
        write_json(os.path.join(work, "decisions.json"), decisions)
        os.makedirs(os.path.join(out, "turns"), exist_ok=True)
        for ref in ("turns/T01_translation.md", "turns/T02_edit.md"):
            with open(os.path.join(out, ref), "w", encoding="utf-8") as f:
                f.write(f"# {ref}\n")

        ev = validate_evidence(os.path.join(out, "result.json"), work)
        if not ev["ok"]:
            return {"ok": False, "reason": "evidence 校验失败", "issues": ev.get("issues")}
        write_json(os.path.join(work, "evidence_report.json"), ev)

        chk = check_consistency(os.path.join(out, "result.json"), work)
        if not chk["ok"]:
            return {"ok": False, "reason": "check 校验失败", "issues": chk.get("issues")}
        write_json(os.path.join(work, "check_report.json"), chk)

        m = merge_reports(os.path.join(out, "result.json"), work)
        if m["status"] != "complete":
            return {"ok": False, "reason": "merge 状态未提升", "status": m["status"]}
        final, _, _ = load_json(os.path.join(out, "result.json"))
        for k in ("case_id", "status", "evidence", "sources", "uncertainty", "change_log"):
            if k not in final:
                return {"ok": False, "reason": f"result.json 缺字段 {k}"}
        return {"ok": True, "status": final["status"], "components": 2}
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
