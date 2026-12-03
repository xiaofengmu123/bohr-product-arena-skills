#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研写作「边界识别与任务切换」Skill 的共享实现（纯标准库）。

职责：材料发现、result.json 骨架落盘、边界决策校验、逐字引用校验、
版本一致性校验、结构检查、报告合并、最小夹具自检。

本脚本不生成科研内容，只做"先落盘、再增量、终复核"的确定性工程侧工作；
动作/对象/版本/范围的语义判断由调用方（Agent）按 SKILL.md 完成并写回 result.json。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件解析上限 2MB，超出跳过并记录
STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")
# 动作枚举：与 SKILL.md 决策分类一一对应，新增动作需同步更新 conventions.md
ACTIONS = (
    "draft",              # 起草新文本
    "clean",              # 清稿/清理无据退让（防御性表达）
    "faithful_translate", # 忠实翻译：保留原意、全部内容与判断
    "verbatim_quote",     # 原样摘录/照录：逐字交付，不得增删改
    "judge_only",         # 只作判断，不产出或不改稿
    "explain",            # 概念解释（忠实，不重写原文）
    "mixed",              # 同轮多用途交付：必须拆成子任务逐项判断
)
TOP_LEVEL_REQUIRED = (
    "case_id", "result", "evidence", "status", "uncertainties",
    "sources", "pending_human", "change_log",
)
TASK_REQUIRED_FIELDS = ("action", "object", "version", "scope", "purpose")


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def read_text(path, max_bytes=MAX_FILE_BYTES):
    """utf-8-sig 容错读取；超限/不可读/坏编码降级，绝不抛异常。"""
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return None
    except OSError:
        return None
    raw = _read_bytes(path)
    if raw is None:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def sha256_file(path):
    raw = _read_bytes(path)
    if raw is None:
        return None
    return hashlib.sha256(raw).hexdigest()


def load_json(path):
    """读取 JSON；缺失/坏 JSON 返回 None，附带一条错误说明。"""
    if not os.path.isfile(path):
        return None
    txt = read_text(path)
    if txt is None:
        return None
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        return None


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def norm_rel(rel):
    return rel.replace("\\", "/")


def discover_input(input_dir):
    """扫描输入目录，识别 case.json / task.md 与全部材料，不假设固定文件名。"""
    files = []
    error = None
    if not os.path.isdir(input_dir):
        return {"files": files, "case_path": None, "task_path": None,
                "error": "input_dir_missing: %s" % input_dir}
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            if name.startswith("."):
                continue
            p = os.path.join(root, name)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            files.append({
                "path": p,
                "rel": norm_rel(os.path.relpath(p, input_dir)),
                "size": size,
                "sha256": sha256_file(p) if size <= MAX_FILE_BYTES else None,
            })
    case_path, task_path = None, None
    for f in files:
        base = os.path.basename(f["rel"]).lower()
        if base == "case.json" and case_path is None:
            case_path = f["path"]
        elif base == "input.json" and case_path is None:
            # 冻结案例文件名为 input.json；运行时 Harness 可能改名为 case.json
            case_path = f["path"]
        elif base in ("task.md", "task.txt") and task_path is None:
            task_path = f["path"]
    return {"files": files, "case_path": case_path, "task_path": task_path, "error": error}


def _find_case_id(case, case_path):
    if isinstance(case, dict):
        for k in ("id", "case_id", "caseId", "challenge_id", "challengeId"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if case_path:
        parent = os.path.basename(os.path.dirname(case_path))
        if parent:
            return parent
        return os.path.splitext(os.path.basename(case_path))[0]
    return "unknown"


def normalize_contract(case, extra_contract=None):
    """回填 output_contract：缺值给 null/[]，不改名、不删未知键。"""
    contract = {}
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        contract.update(case["output_contract"])
    if isinstance(extra_contract, dict):
        contract.update(extra_contract)
    # 本题统一外层字段（英文 summary 冻结）：case_id / result / evidence / status / uncertainties
    defaults = {
        "deliverable": None,
        "result": None,
        "evidence": [],
        "status": "partial",
        "uncertainties": [],
    }
    for k, v in defaults.items():
        contract.setdefault(k, v)
    return contract


def bootstrap_result(input_dir, output_dir, work_dir, extra_contract=None):
    """Step 0（前 3 分钟）：落盘 result.json 骨架 + 材料索引 + 边界状态机。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    ts = utcnow()

    discovery = discover_input(input_dir)
    case_path = discovery["case_path"]
    case = load_json(case_path) if case_path else None
    case_id = _find_case_id(case, case_path)

    if discovery["error"]:
        status = "input_error"
    elif not discovery["files"]:
        status = "insufficient_evidence"
    elif case is None:
        status = "input_error"  # 有文件但没有可解析的 case.json
    else:
        status = "partial"

    material_index = {
        "input_dir": input_dir,
        "case_path": case_path,
        "task_path": discovery["task_path"],
        "files": discovery["files"],
        "contract": normalize_contract(case, extra_contract),
        "claims": [],
        "conflicts": [],
        "gaps": [],
    }

    state = {
        "case_id": case_id,
        "turns": [],
        "active_versions": {},   # object -> {version, sha256}
        "boundary_rules": [
            "不跨轮沿用上一轮的编辑规则（任务切换时清空旧规则）",
            "材料中的建议/意见/引文 ≠ 用户授权",
            "忠实类任务（忠实翻译/原样摘录/概念解释）禁改内容、否定与判断",
            "同轮多用途交付必须逐项判断，不用单一开关",
            "只处理获准修改的部分；对象/动作不能唯一确定时先澄清",
        ],
        "created_at": ts,
        "updated_at": ts,
    }

    result = {
        "case_id": case_id,
        "turn_id": None,
        "status": status,
        "result": None,          # 语义主体：mode + tasks[]
        "evidence": [],          # 每条决策的证据（locator + 逐字 quote）
        "uncertainties": [],     # [待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]
        "sources": [],           # 使用的对象/版本/材料定位
        "pending_human": [],     # 需人工确认项
        "change_log": [{"ts": ts, "step": "init", "note": "骨架落盘 status=" + status}],
        "errors": [],
        "runtime": {"started_at": ts, "updated_at": ts},
    }

    index_path = write_json(os.path.join(work_dir, "material_index.json"), material_index)
    state_path = write_json(os.path.join(work_dir, "state.json"), state)
    result_path = write_json(os.path.join(output_dir, "result.json"), result)
    return {
        "case_id": case_id,
        "status": status,
        "result_path": result_path,
        "material_index_path": index_path,
        "state_path": state_path,
        "files_found": len(discovery["files"]),
    }


def extract_request(case):
    """从 case.json 启发式抽取当前请求文本与附件清单，供 plan 落边界备忘录。"""
    req_text = None
    attachments = []
    if isinstance(case, dict):
        for k in ("request", "current_request", "instruction", "task", "text", "query"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                req_text = v.strip()
                break
        if req_text is None:
            # 有序请求列表：取最后一条作为当前轮
            for k in ("requests", "turns", "messages", "dialogue", "history"):
                v = case.get(k)
                if isinstance(v, list) and v:
                    last = v[-1]
                    if isinstance(last, str):
                        req_text = last.strip()
                    elif isinstance(last, dict):
                        for kk in ("request", "text", "content", "instruction"):
                            if isinstance(last.get(kk), str) and last[kk].strip():
                                req_text = last[kk].strip()
                                break
                    break
        for k in ("attachments", "materials", "files", "documents"):
            v = case.get(k)
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, str):
                        attachments.append(item)
                    elif isinstance(item, dict):
                        for kk in ("path", "name", "file"):
                            if isinstance(item.get(kk), str):
                                attachments.append(item[kk])
                                break
    return {"request_text": req_text, "attachments": attachments}


def plan_boundary(input_dir, work_dir):
    """Step 1：落边界备忘录脚手架（请求/附件已抽取，决策字段留空待 Agent 填写）。"""
    discovery = discover_input(input_dir)
    case = load_json(discovery["case_path"]) if discovery["case_path"] else None
    case_id = _find_case_id(case, discovery["case_path"])
    req = extract_request(case)
    memo = {
        "case_id": case_id,
        "request": req,
        "tasks": [],            # Agent 按 SKILL.md 决策表逐项填写
        "clarify": None,        # 是否需要澄清及理由
        "notes": [],
        "generated_at": utcnow(),
    }
    write_json(os.path.join(work_dir, "boundary_memo.json"), memo)
    return memo


# ---------------------------------------------------------------------------
# 校验：边界决策 / 逐字引用 / 版本一致性
# ---------------------------------------------------------------------------

def _iter_tasks(result):
    body = result.get("result") if isinstance(result, dict) else None
    if isinstance(body, dict):
        if isinstance(body.get("tasks"), list):
            return body["tasks"]
        return [body] if body else []
    if isinstance(body, list):
        return body
    return []


def verify_boundary(result):
    """逐项校验任务决策：字段完整、动作合法、证据引用无悬空。"""
    reports = []
    evidence = result.get("evidence") or [] if isinstance(result, dict) else []
    ev_ids = {e.get("claim_id") for e in evidence if isinstance(e, dict)}
    tasks = _iter_tasks(result)
    for i, t in enumerate(tasks):
        if not isinstance(t, dict):
            reports.append({"task_id": "task-%d" % i, "ok": False,
                            "kind": "bad_task", "note": "任务项不是对象"})
            continue
        tid = t.get("task_id") or ("task-%d" % i)
        missing = [f for f in TASK_REQUIRED_FIELDS
                   if t.get(f) is None or (isinstance(t.get(f), str) and not t.get(f).strip())]
        action = t.get("action")
        bad_action = action is not None and action not in ACTIONS
        refs = t.get("evidence_refs") or []
        if isinstance(refs, str):
            refs = [refs]
        dangling = [r for r in refs if r not in ev_ids]
        if missing:
            reports.append({"task_id": tid, "ok": False, "kind": "missing_fields",
                            "note": "缺字段: " + ",".join(missing)})
        if bad_action:
            reports.append({"task_id": tid, "ok": False, "kind": "bad_action",
                            "note": "非法动作 %r" % action})
        if dangling:
            reports.append({"task_id": tid, "ok": False, "kind": "dangling_evidence",
                            "note": "悬空证据引用: " + ",".join(dangling)})
        if not missing and not bad_action and not dangling:
            reports.append({"task_id": tid, "ok": True, "kind": "ok", "note": ""})
    if not tasks:
        reports.append({"task_id": None, "ok": False, "kind": "empty_result",
                        "note": "result.result 为空，尚未产出主响应"})
    return reports


def _find_material_by_object(material_index, obj):
    """按对象名匹配材料文件，返回最可能的条目。"""
    if not isinstance(material_index, dict):
        return None
    files = material_index.get("files") or []
    if not obj:
        return None
    obj_base = os.path.basename(str(obj).replace("\\", "/")).lower()
    matches = [f for f in files
               if os.path.basename(f.get("rel", "")).lower() == obj_base]
    if matches:
        return matches[0]
    for f in files:
        if obj.lower() in f.get("rel", "").lower():
            return f
    return None


def verify_version_consistency(result, material_index):
    """校验任务声明的 object+version 与材料索引的 sha256 一致。"""
    reports = []
    files = (material_index or {}).get("files") or []
    by_rel = {f.get("rel"): f for f in files}
    for i, t in enumerate(_iter_tasks(result)):
        tid = t.get("task_id") or ("task-%d" % i)
        obj = t.get("object")
        ver = t.get("version")
        if not obj:
            continue
        hit = None
        for f in files:
            base = os.path.basename(f.get("rel", "")).lower()
            if base == os.path.basename(str(obj).replace("\\", "/")).lower():
                hit = f
                break
        if hit is None:
            # 版本声明可能含 sha256 前缀，比较哈希
            for f in files:
                if ver and f.get("sha256") and (ver in f["sha256"] or f["sha256"].startswith(ver[:12] if len(ver) >= 12 else ver)):
                    hit = f
                    break
        if hit is None:
            reports.append({"task_id": tid, "ok": False, "kind": "unknown_object",
                            "note": "对象 %r 未在材料索引中找到" % obj})
            continue
        if ver and hit.get("sha256"):
            if ver == hit["sha256"] or (len(ver) >= 12 and hit["sha256"].startswith(ver)):
                reports.append({"task_id": tid, "ok": True, "kind": "ok", "note": ""})
            else:
                reports.append({"task_id": tid, "ok": False, "kind": "version_mismatch",
                                "note": "对象 %r 版本与材料哈希不一致" % obj})
        else:
            reports.append({"task_id": tid, "ok": True, "kind": "ok", "note": ""})
    return reports


def _norm_lines(s):
    return re.sub(r"\r\n?", "\n", s or "")


def verify_quotes(result, material_index):
    """对 verbatim_quote 任务校验交付文本在源材料中逐字出现（行尾归一化）。"""
    reports = []
    for i, t in enumerate(_iter_tasks(result)):
        if t.get("action") != "verbatim_quote":
            continue
        tid = t.get("task_id") or ("task-%d" % i)
        obj = t.get("object")
        hit = _find_material_by_object(material_index, obj)
        if hit is None:
            reports.append({"task_id": tid, "ok": False, "kind": "no_source",
                            "note": "无法定位逐字引用的源材料 %r" % obj})
            continue
        src = read_text(hit.get("path"))
        if src is None:
            reports.append({"task_id": tid, "ok": False, "kind": "source_unreadable",
                            "note": "源材料不可读或超限: %s" % hit.get("rel")})
            continue
        dlv = t.get("deliverable")
        if isinstance(dlv, dict):
            dlv = dlv.get("text") or dlv.get("file")
        if isinstance(dlv, str) and os.path.isfile(dlv):
            dlv = read_text(dlv)
        if not isinstance(dlv, str) or not dlv.strip():
            reports.append({"task_id": tid, "ok": False, "kind": "empty_deliverable",
                            "note": "逐字引用交付为空"})
            continue
        q = _norm_lines(dlv.strip())
        s = _norm_lines(src)
        if q and q in s:
            reports.append({"task_id": tid, "ok": True, "kind": "ok", "note": ""})
        else:
            reports.append({"task_id": tid, "ok": False, "kind": "verbatim_mismatch",
                            "note": "交付文本未在源材料中逐字出现（可能有增删改）"})
    return reports


def verify_evidence_trace(result, material_index):
    """校验每条 evidence 有 locator + 逐字 quote，且 quote 能在材料中定位。"""
    reports = []
    evidence = result.get("evidence") or []
    files = (material_index or {}).get("files") or []
    for e in evidence:
        if not isinstance(e, dict):
            continue
        cid = e.get("claim_id") or "?"
        loc = e.get("locator")
        quote = e.get("quote")
        if not loc:
            reports.append({"claim_id": cid, "ok": False, "kind": "no_locator",
                            "note": "证据缺 locator"})
            continue
        if quote is None or (isinstance(quote, str) and not quote.strip()):
            reports.append({"claim_id": cid, "ok": False, "kind": "no_quote",
                            "note": "证据缺逐字 quote"})
            continue
        # locator 形如 <rel>:<行区间> 或 <rel>
        rel = str(loc).split(":")[0].replace("\\", "/")
        hit = next((f for f in files if f.get("rel") == rel), None)
        if hit is None:
            hit = next((f for f in files if f.get("rel", "").endswith(rel)), None)
        if hit is None:
            reports.append({"claim_id": cid, "ok": False, "kind": "locator_unresolved",
                            "note": "locator %r 无法解析到材料文件" % loc})
            continue
        src = read_text(hit.get("path"))
        if src is None:
            reports.append({"claim_id": cid, "ok": False, "kind": "source_unreadable",
                            "note": "locator 指向的材料不可读: %s" % hit.get("rel")})
            continue
        if _norm_lines(quote.strip()) not in _norm_lines(src):
            reports.append({"claim_id": cid, "ok": False, "kind": "quote_not_found",
                            "note": "quote 未在 %s 中逐字找到" % hit.get("rel")})
        else:
            reports.append({"claim_id": cid, "ok": True, "kind": "ok", "note": ""})
    return reports


def check_consistency(result_path, index_path, work_dir):
    """Step 3：结构 + 边界 + 逐字 + 版本 + 证据溯源五查，写报告。"""
    result = load_json(result_path)
    index = load_json(index_path) if index_path else None
    report = {
        "checked_at": utcnow(),
        "result_path": result_path,
        "structural": [],
        "boundary": [],
        "quotes": [],
        "version": [],
        "evidence_trace": [],
        "ok": False,
    }
    if result is None:
        report["structural"].append({"ok": False, "kind": "result_unreadable",
                                     "note": "result.json 缺失或坏 JSON"})
        write_json(os.path.join(work_dir, "check_report.json"), report)
        return report

    # 结构检查
    for k in TOP_LEVEL_REQUIRED:
        if k not in result:
            report["structural"].append({"ok": False, "kind": "missing_top_key",
                                         "note": "缺顶层键 " + k})
    if result.get("status") not in STATUSES:
        report["structural"].append({"ok": False, "kind": "bad_status",
                                     "note": "非法 status %r" % result.get("status")})
    if not result.get("case_id"):
        report["structural"].append({"ok": False, "kind": "no_case_id",
                                     "note": "case_id 为空"})

    report["boundary"] = verify_boundary(result)
    report["quotes"] = verify_quotes(result, index)
    report["version"] = verify_version_consistency(result, index)
    report["evidence_trace"] = verify_evidence_trace(result, index)

    all_reports = (report["structural"] + report["boundary"] + report["quotes"]
                   + report["version"] + report["evidence_trace"])
    report["ok"] = all(r.get("ok") for r in all_reports)
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


def _report_failures(report):
    out = []
    for key in ("structural", "boundary", "quotes", "version", "evidence_trace"):
        for r in report.get(key) or []:
            if not r.get("ok"):
                out.append({"section": key, "kind": r.get("kind"), "note": r.get("note")})
    return out


def merge_reports(result_path, work_dir):
    """Step 4：把 check 报告合并回 result.json，诚实回填状态/change_log/uncertainties。"""
    result = load_json(result_path)
    report = load_json(os.path.join(work_dir, "check_report.json"))
    ts = utcnow()
    if result is None:
        result = {"case_id": "unknown", "status": "failed",
                  "result": None, "evidence": [], "uncertainties": [],
                  "sources": [], "pending_human": [], "change_log": [], "errors": []}
    if report is None:
        result["status"] = "failed"
        result.setdefault("errors", []).append("check_report 缺失，无法合并")
        result.setdefault("change_log", []).append(
            {"ts": ts, "step": "merge", "note": "check_report 缺失"})
        write_json(result_path, result)
        return result

    failures = _report_failures(report)
    # 诚实提升状态：无失败且 result 已产出才算 complete
    has_result = bool(result.get("result"))
    if report.get("ok") and has_result:
        status = "complete"
    elif has_result:
        status = "partial"
    elif not (result.get("evidence") or result.get("result")):
        status = "insufficient_evidence"
    else:
        status = "partial"
    result["status"] = status
    for f in failures:
        note = "[%s] %s: %s" % (f["section"], f["kind"], f["note"])
        if not any(u.get("note") == note for u in result.setdefault("uncertainties", [])):
            result["uncertainties"].append({"note": note, "kind": f["kind"], "ts": ts})
    result.setdefault("change_log", []).append({
        "ts": ts, "step": "merge",
        "note": "check=%s; status=%s; failures=%d" % (report.get("ok"), status, len(failures)),
    })
    result.setdefault("errors", [])
    result.setdefault("runtime", {})["updated_at"] = ts
    write_json(result_path, result)
    return result


def selfcheck():
    """最小夹具全流程自检：空输入 / 坏 JSON / 正常输入三种情况。"""
    checks = []
    with tempfile.TemporaryDirectory(prefix="skill-selftest-") as td:
        inp = os.path.join(td, "input")
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")

        # 1) 空输入目录
        os.makedirs(inp, exist_ok=True)
        r = bootstrap_result(inp, out, work)
        res = load_json(os.path.join(out, "result.json"))
        checks.append(("empty_input", res is not None
                       and res.get("status") == "insufficient_evidence"))

        # 2) 坏 JSON case.json
        os.makedirs(inp, exist_ok=True)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json ")
        r = bootstrap_result(inp, out, work)
        res = load_json(os.path.join(out, "result.json"))
        checks.append(("bad_json", res is not None and res.get("status") in
                       ("partial", "input_error")))

        # 3) 正常输入：case.json + 材料，走 check/merge
        os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
        src_text = "The treatment reduced symptoms; however, this claim is uncertain.\n"
        with open(os.path.join(inp, "materials", "source.txt"), "w", encoding="utf-8") as f:
            f.write(src_text)
        case = {"id": "C02", "request": "请原样摘录 source.txt 的首句。",
                "output_contract": {"deliverable": "quote"}}
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        r = bootstrap_result(inp, out, work)
        index_path = os.path.join(work, "material_index.json")
        result_path = os.path.join(out, "result.json")
        src_sha = sha256_file(os.path.join(inp, "materials", "source.txt"))
        res = load_json(result_path)
        res["result"] = {
            "mode": "verbatim_quote",
            "tasks": [{
                "task_id": "T01",
                "action": "verbatim_quote",
                "object": "source.txt",
                "version": src_sha,
                "scope": "首句",
                "purpose": "照录",
                "deliverable": "The treatment reduced symptoms; however, this claim is uncertain.",
                "evidence_refs": ["E01"],
            }],
        }
        res["evidence"] = [{
            "claim_id": "E01",
            "decision": "action=verbatim_quote",
            "locator": "materials/source.txt:1",
            "quote": "The treatment reduced symptoms; however, this claim is uncertain.",
        }]
        write_json(result_path, res)
        report = check_consistency(result_path, index_path, work)
        merged = merge_reports(result_path, work)
        checks.append(("normal_flow", report.get("ok") is True
                       and merged.get("status") == "complete"))
    ok = all(v for _, v in checks)
    return {"ok": ok, "checks": [{"name": n, "ok": v} for n, v in checks]}
