# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（仅 Python 标准库）。

本模块不生成任何科研内容，只做四件事：
1) 发现与解析 /input 下的 case.json、task.md、材料与来源卡；
2) 落盘 result.json 骨架（前 3 分钟必做，保证任何中断都留下合法 partial 结果）；
3) 对术语表/证据/来源做"locator + 逐字 quote"溯源校验与一致性检查；
4) 合并各产物与检查报告为最终 result.json，诚实回填 status/sources/uncertainty/
   pending_human/change_log。

设计要点：result.json 是"契约字段直嵌"的单源真相——output_contract 的每个字段
都以同名顶层键出现在 result.json 中（内容内嵌，而非仅给路径），同时仍把同名
独立文件写入 /app/output 以符合"示范结构"。详见 references/conventions.md。
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
import traceback

# ---------------------------------------------------------------------------
# 常量与默认契约
# ---------------------------------------------------------------------------

# 题目示范结构（challenge.json 未显式给出 output_contract 时的缺省值）。
# 键 = 契约字段名，值 = 产物文件名。运行时若 case.json 提供 output_contract，
# 一律以 case.json 为准；未知键不改名、不删除。
DEFAULT_OUTPUT_CONTRACT = {
    "terms": "terms.json",
    "pending": "pending.json",
    "sources": "sources.json",
    "evidence": "evidence.json",
    "changes": "changes.json",
    "run_log": "run-log.json",
    "summary": "summary.md",
}

# 固定附加字段（output_contract 之外，result.json 必须包含）。
FIXED_FIELDS = ["case_id", "status", "uncertainty", "pending_human", "change_log"]

# status 取值与含义。
VALID_STATUSES = {
    "complete",           # 全部契约产物已产出且证据/一致性校验无阻塞项
    "partial",            # 有产物但存在缺项/缺证据/缺来源，已如实标注
    "insufficient_evidence",  # 材料不足以建表或证据不足，产物退化为 pending/limitations
    "input_error",        # 输入坏 JSON/坏编码/缺 case.json，无法解析任务
    "failed",             # 脚本或环境失败，但已保留骨架
}

# 术语收录状态（collected 只代表"整理者已收录"，与评审状态分离）。
TERM_STATUSES = {"collected", "revised", "deprecated"}
REVIEW_STATUSES = {"pending_review", "verified", "revised", "rejected"}

# 证据-概念匹配度。只有 match/partial 可作为术语成立证据；concept_mismatch 不能支撑。
CONCEPT_MATCH = {"match", "partial", "concept_mismatch"}

# 来源读取状态。unread/missing/access_failed 不得伪装成已读。
SOURCE_STATUSES = {"read", "unread", "missing", "access_failed"}

# pending 原因枚举（可扩展，但须写清 reason）。
PENDING_REASONS = {
    "insufficient_evidence",   # 有材料但证据不足，缺 locator/quote 或只有关键词命中
    "concept_mismatch",        # 中英概念确实不对应
    "access_failed",           # 来源访问失败，无法核验
    "missing_source",          # 来源未提供
    "conflicting",             # 多来源冲突，待取舍
}

CHANGE_ACTIONS = {"add", "revise", "merge", "deprecate", "rename"}

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录

UTC = datetime.timezone.utc


# ---------------------------------------------------------------------------
# 基础 IO（容错编码、坏 JSON、大小上限）
# ---------------------------------------------------------------------------

def now_iso():
    return datetime.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
    return path


def read_text(path, max_bytes=MAX_FILE_BYTES):
    """以 utf-8-sig → utf-8 → gb18030 → latin-1 顺序读取文本；失败返回 None。"""
    if not path or not os.path.isfile(path):
        return None
    size = os.path.getsize(path)
    if size > max_bytes:
        return None  # 超限：调用方应记录为 skipped
    raw = None
    try:
        with open(path, "rb") as f:
            raw = f.read(max_bytes + 1)
    except OSError:
        return None
    if raw is None:
        return None
    if len(raw) > max_bytes:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_json(path, max_bytes=MAX_FILE_BYTES):
    """读取 JSON；任何解析错误都返回 (None, error_string)，不抛异常。"""
    text = read_text(path, max_bytes)
    if text is None:
        if not os.path.isfile(path):
            return None, "missing_file"
        return None, "too_large_or_unreadable"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json: %s" % exc


def write_json(path, obj):
    ensure_dir(os.path.dirname(os.path.abspath(path)) or ".")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def write_text(path, text):
    ensure_dir(os.path.dirname(os.path.abspath(path)) or ".")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if isinstance(text, str) else str(text))
    return path


def sha256_of(path):
    if not path or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


# ---------------------------------------------------------------------------
# 输入发现与解析
# ---------------------------------------------------------------------------

def discover_input(input_dir):
    """扫描 /input，返回文件清单与按类型归类的路径。不假设固定文件名。"""
    manifest = {
        "input_dir": input_dir,
        "case_file": None,
        "task_file": None,
        "materials": [],
        "errors": [],
        "degradations": [],
    }
    if not input_dir or not os.path.isdir(input_dir):
        manifest["errors"].append("input_dir_missing: %s" % input_dir)
        return manifest
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            low = name.lower()
            if rel.startswith(".") or name.startswith("."):
                continue
            size = os.path.getsize(full) if os.path.isfile(full) else -1
            entry = {"path": full, "rel": rel, "size": size}
            if low in ("case.json", "input.json"):
                manifest["case_file"] = full
            elif low in ("task.md", "task.txt", "brief.md", "brief.json"):
                if low == "task.md":
                    manifest["task_file"] = full
                manifest["materials"].append(entry)
            else:
                manifest["materials"].append(entry)
    return manifest


def load_case(input_dir):
    """解析 case.json：返回 case_id、task 摘要、output_contract、材料清单。"""
    manifest = discover_input(input_dir)
    if manifest["case_file"] is None:
        return {
            "manifest": manifest,
            "case_id": None,
            "ok": False,
            "error": "no_case_file",
            "output_contract": dict(DEFAULT_OUTPUT_CONTRACT),
        }
    data, err = read_json(manifest["case_file"])
    if err is not None:
        return {
            "manifest": manifest,
            "case_id": None,
            "ok": False,
            "error": err,
            "output_contract": dict(DEFAULT_OUTPUT_CONTRACT),
        }
    if not isinstance(data, dict):
        data = {}
    case_id = data.get("id") or data.get("case_id") or data.get("caseId")
    if case_id is None:
        base = os.path.basename(manifest["case_file"])
        case_id = os.path.splitext(base)[0]
    contract = data.get("output_contract") or data.get("outputs") or data.get("contract")
    if isinstance(contract, dict) and contract:
        out = {}
        for k, v in contract.items():
            if isinstance(v, str):
                out[k] = v
            elif isinstance(v, dict):
                out[k] = v.get("path") or v.get("file") or (k + ".json")
            else:
                out[k] = v
        output_contract = out
    else:
        output_contract = dict(DEFAULT_OUTPUT_CONTRACT)
    return {
        "manifest": manifest,
        "case_id": str(case_id),
        "ok": True,
        "error": None,
        "output_contract": output_contract,
        "raw": data,
    }


# ---------------------------------------------------------------------------
# Step 0：骨架落盘
# ---------------------------------------------------------------------------

def bootstrap_result(input_dir, output_dir, work_dir):
    """前 3 分钟必做：落盘 result.json 骨架 + 材料索引 + 契约元数据。"""
    output_dir = ensure_dir(output_dir or "/app/output")
    work_dir = ensure_dir(work_dir or "/app/work")
    case = load_case(input_dir)

    contract_meta = {
        "case_id": case["case_id"],
        "output_contract": case["output_contract"],
        "fixed_fields": list(FIXED_FIELDS),
        "generated_at": now_iso(),
    }
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    # 材料索引骨架：后续 Step 1 逐材料回填 claims/citations。
    material_index = {
        "case_id": case["case_id"],
        "generated_at": now_iso(),
        "materials": [],
        "claims": [],      # 每条含 locator + quote（Step 1 回填）
        "citations": [],   # 文献条目（Step 1 回填）
        "conflicts": [],
        "gaps": [],
    }
    for m in case["manifest"]["materials"]:
        size_note = "ok" if m["size"] <= MAX_FILE_BYTES else "skipped_over_size_limit"
        material_index["materials"].append({
            "rel": m["rel"],
            "path": m["path"],
            "size_bytes": m["size"],
            "state": size_note,
        })
    write_json(os.path.join(work_dir, "material_index.json"), material_index)

    # result.json 骨架：所有契约字段 + 固定字段齐备，值给空占位，status=partial。
    skeleton = {"case_id": case["case_id"], "status": "partial"}
    for field, fname in case["output_contract"].items():
        skeleton[field] = {
            "file": fname,
            "path": os.path.join(output_dir, fname),
            "present": False,
            "sha256": None,
            "note": "not_yet_produced",
        }
    skeleton["uncertainty"] = []
    skeleton["pending_human"] = []
    skeleton["change_log"] = [{
        "ts": now_iso(),
        "step": "init",
        "note": "落盘 result.json 骨架与材料索引；status=partial，产物待生成",
    }]
    if case["error"]:
        skeleton["status"] = "input_error" if case["error"] != "no_case_file" else "insufficient_evidence"
        skeleton["uncertainty"].append({"field": "*", "issue": case["error"]})
    write_json(os.path.join(output_dir, "result.json"), skeleton)

    return {
        "case_id": case["case_id"],
        "case_ok": case["ok"],
        "case_error": case["error"],
        "output_contract": case["output_contract"],
        "result_path": os.path.join(output_dir, "result.json"),
        "material_index_path": os.path.join(work_dir, "material_index.json"),
    }


# ---------------------------------------------------------------------------
# 产物读取（容错）
# ---------------------------------------------------------------------------

def load_product(output_dir, contract, field):
    fname = contract.get(field)
    if not fname:
        return None, "no_file_defined", None
    path = os.path.join(output_dir, fname)
    if field == "summary":
        text = read_text(path)
        if text is None:
            return None, "missing_or_unreadable", path
        return text, None, path
    data, err = read_json(path)
    return data, err, path


def resolve_id_map(obj, key):
    """把 dict（键=id）或 list（每项含 key）统一为 {id: item}。"""
    if isinstance(obj, dict):
        return {str(k): v for k, v in obj.items()}
    if isinstance(obj, list):
        out = {}
        for i, v in enumerate(obj):
            if isinstance(v, dict):
                vid = v.get(key) or v.get("id") or ("%s%02d" % (key, i + 1))
                out[str(vid)] = v
        return out
    return {}


# ---------------------------------------------------------------------------
# Schema 校验（结构 + 交叉引用）
# ---------------------------------------------------------------------------

def validate_terms(terms):
    issues, warnings = [], []
    if not isinstance(terms, dict) or not terms:
        return issues, warnings
    for tid, t in terms.items():
        if not isinstance(t, dict):
            issues.append("terms[%s]: 非对象" % tid)
            continue
        if t.get("term_id") and str(t.get("term_id")) != str(tid):
            issues.append("terms[%s]: term_id 与键不一致" % tid)
        for req in ("zh", "en", "sub_domain", "definition_zh", "usage_boundary"):
            if not t.get(req):
                issues.append("terms[%s]: 缺字段 %s" % (tid, req))
        ev = t.get("evidence_ids")
        if not isinstance(ev, list) or not ev:
            issues.append("terms[%s]: evidence_ids 为空或非列表" % tid)
        if t.get("status") not in TERM_STATUSES:
            issues.append("terms[%s]: status 非法 %r" % (tid, t.get("status")))
        if t.get("review_status") is not None and t.get("review_status") not in REVIEW_STATUSES:
            warnings.append("terms[%s]: review_status 非标准值 %r" % (tid, t.get("review_status")))
    return issues, warnings


def validate_sources(sources):
    issues, warnings = [], []
    if not isinstance(sources, dict) or not sources:
        return ["sources 为空或非对象"], warnings
    for sid, s in sources.items():
        if not isinstance(s, dict):
            issues.append("sources[%s]: 非对象" % sid)
            continue
        if s.get("source_id") and str(s.get("source_id")) != str(sid):
            issues.append("sources[%s]: source_id 与键不一致" % sid)
        if not s.get("title"):
            issues.append("sources[%s]: 缺 title" % sid)
        if s.get("status") not in SOURCE_STATUSES:
            issues.append("sources[%s]: status 非法 %r" % (sid, s.get("status")))
    return issues, warnings


def validate_evidence(evidence):
    issues, warnings = [], []
    if not isinstance(evidence, dict) or not evidence:
        return ["evidence 为空或非对象"], warnings
    for eid, e in evidence.items():
        if not isinstance(e, dict):
            issues.append("evidence[%s]: 非对象" % eid)
            continue
        if e.get("evidence_id") and str(e.get("evidence_id")) != str(eid):
            issues.append("evidence[%s]: evidence_id 与键不一致" % eid)
        if not e.get("source_id"):
            issues.append("evidence[%s]: 缺 source_id" % eid)
        if not isinstance(e.get("term_ids"), list):
            issues.append("evidence[%s]: term_ids 非列表" % eid)
        quote = e.get("quote")
        if not quote or not str(quote).strip():
            issues.append("evidence[%s]: 缺逐字 quote" % eid)
        if not e.get("locator"):
            issues.append("evidence[%s]: 缺 locator" % eid)
        if e.get("concept_match") not in CONCEPT_MATCH:
            issues.append("evidence[%s]: concept_match 非法 %r" % (eid, e.get("concept_match")))
    return issues, warnings


def validate_pending(pending):
    issues = []
    if not isinstance(pending, list):
        return ["pending 非列表"]
    for i, p in enumerate(pending):
        if not isinstance(p, dict):
            issues.append("pending[%d]: 非对象" % i)
            continue
        if not p.get("reason") or p.get("reason") not in PENDING_REASONS:
            issues.append("pending[%d]: reason 缺失或非法 %r" % (i, p.get("reason")))
        if not p.get("detail"):
            issues.append("pending[%d]: 缺 detail（必须说明原因）" % i)
        if not p.get("zh") and not p.get("en"):
            issues.append("pending[%d]: 缺中英文表达" % i)
    return issues


def validate_changes(changes):
    issues = []
    if not isinstance(changes, list):
        return ["changes 非列表"]
    for i, c in enumerate(changes):
        if not isinstance(c, dict):
            issues.append("changes[%d]: 非对象" % i)
            continue
        if c.get("action") not in CHANGE_ACTIONS:
            issues.append("changes[%d]: action 非法 %r" % (i, c.get("action")))
        if not c.get("reason"):
            issues.append("changes[%d]: 缺 reason" % i)
        if c.get("action") == "merge" and not isinstance(c.get("merged_from"), list):
            issues.append("changes[%d]: merge 必须含 merged_from 列表" % i)
    return issues


def validate_runlog(run_log):
    issues = []
    if not isinstance(run_log, dict):
        return ["run_log 非对象"]
    if not run_log.get("case_id"):
        issues.append("run_log: 缺 case_id")
    if not isinstance(run_log.get("steps"), list):
        issues.append("run_log: steps 非列表")
    if not isinstance(run_log.get("unfinished"), list):
        issues.append("run_log: unfinished 非列表")
    return issues


# ---------------------------------------------------------------------------
# 证据溯源校验（evidence 命令）
# ---------------------------------------------------------------------------

def validate_evidence_cmd(output_dir, index_path, work_dir):
    contract = dict(DEFAULT_OUTPUT_CONTRACT)
    meta, _ = read_json(os.path.join(work_dir, "contract_meta.json"))
    if meta and isinstance(meta, dict) and meta.get("output_contract"):
        contract = meta["output_contract"]

    terms, terr, _ = load_product(output_dir, contract, "terms")
    evidence, eerr, _ = load_product(output_dir, contract, "evidence")
    sources, serr, _ = load_product(output_dir, contract, "sources")

    report = {
        "generated_at": now_iso(),
        "ok": True,
        "errors": [],
        "warnings": [],
        "cross_checks": {},
    }
    if terr:
        report["ok"] = False
        report["errors"].append("terms 读取失败: %s" % terr)
    if eerr:
        report["ok"] = False
        report["errors"].append("evidence 读取失败: %s" % eerr)
    if serr:
        report["errors"].append("sources 读取失败: %s" % serr)

    term_map = resolve_id_map(terms, "term_id")
    ev_map = resolve_id_map(evidence, "evidence_id")
    src_map = resolve_id_map(sources, "source_id")

    # 结构校验
    for label, fn in (("terms", validate_terms), ("evidence", validate_evidence),
                      ("sources", validate_sources)):
        data = {"terms": terms, "evidence": evidence, "sources": sources}[label]
        iss, warns = fn(data)
        if iss:
            report["errors"].extend("%s: %s" % (label, x) for x in iss)
        if warns:
            report["warnings"].extend("%s: %s" % (label, x) for x in warns)

    # 交叉校验 1：每条证据的来源存在，且来源为 read 时才可作为 match 证据。
    for eid, e in ev_map.items():
        sid = e.get("source_id")
        if sid and sid not in src_map:
            report["errors"].append("evidence[%s] 引用了不存在的 source_id=%s" % (eid, sid))
        elif sid:
            sstatus = src_map[sid].get("status")
            if sstatus != "read" and e.get("concept_match") in ("match", "partial"):
                report["errors"].append(
                    "evidence[%s] concept_match=%s 但 source[%s].status=%s（不得把未读来源当证据）"
                    % (eid, e.get("concept_match"), sid, sstatus))

    # 交叉校验 2：每个术语的证据引用都解析，且至少一条 match/partial + quote + locator。
    for tid, t in term_map.items():
        ev_ids = t.get("evidence_ids") or []
        resolved = []
        for eid in ev_ids:
            if str(eid) in ev_map:
                resolved.append(str(eid))
            else:
                report["errors"].append("terms[%s] 引用不存在的 evidence_id=%s" % (tid, eid))
        strong = 0
        for eid in resolved:
            e = ev_map[eid]
            if (e.get("concept_match") in ("match", "partial")
                    and str(e.get("quote", "")).strip() and e.get("locator")):
                strong += 1
        if strong == 0:
            report["errors"].append(
                "terms[%s] 没有任何 match/partial 且含 quote+locator 的证据（应转 pending）" % tid)
        report["cross_checks"][tid] = {"evidence_ids": resolved, "strong_evidence": strong}

    # 交叉校验 3：未挂到任何术语的证据（孤儿证据）给出警告，防止悬空关联。
    used = set()
    for t in term_map.values():
        for eid in (t.get("evidence_ids") or []):
            used.add(str(eid))
    for eid in ev_map:
        if eid not in used:
            report["warnings"].append("evidence[%s] 未被任何术语引用（孤儿证据）" % eid)

    # 悬空来源：read 的来源未被证据使用。
    cited_src = {str(e.get("source_id")) for e in ev_map.values()}
    for sid in src_map:
        if src_map[sid].get("status") == "read" and sid not in cited_src:
            report["warnings"].append("sources[%s] 标记 read 但无证据引用" % sid)

    report["ok"] = len(report["errors"]) == 0
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 一致性检查（check 命令）
# ---------------------------------------------------------------------------

def check_consistency(output_dir, index_path, work_dir, result_path=None):
    contract = dict(DEFAULT_OUTPUT_CONTRACT)
    meta, _ = read_json(os.path.join(work_dir, "contract_meta.json"))
    if meta and isinstance(meta, dict) and meta.get("output_contract"):
        contract = meta["output_contract"]

    report = {
        "generated_at": now_iso(),
        "ok": True,
        "errors": [],
        "warnings": [],
        "products": {},
    }

    pending, perr, _ = load_product(output_dir, contract, "pending")
    changes, cerr, _ = load_product(output_dir, contract, "changes")
    run_log, rerr, _ = load_product(output_dir, contract, "run_log")
    summary, suerr, spath = load_product(output_dir, contract, "summary")
    terms, terr, _ = load_product(output_dir, contract, "terms")

    if perr:
        report["errors"].append("pending 读取失败: %s" % perr)
    if cerr:
        report["errors"].append("changes 读取失败: %s" % cerr)
    if rerr:
        report["errors"].append("run_log 读取失败: %s" % rerr)
    if suerr:
        report["errors"].append("summary 读取失败: %s" % suerr)
    if terr:
        report["errors"].append("terms 读取失败: %s" % terr)

    for label, fn in (("pending", validate_pending), ("changes", validate_changes),
                      ("run_log", validate_runlog)):
        data = {"pending": pending, "changes": changes, "run_log": run_log}[label]
        iss = fn(data)
        if iss:
            report["errors"].extend("%s: %s" % (label, x) for x in iss)

    term_map = resolve_id_map(terms, "term_id")

    # changes 引用的 term 必须存在或来自 merged_from 的旧 ID。
    for i, c in enumerate(changes or []):
        tid = c.get("term_id")
        if tid and str(tid) not in term_map:
            report["warnings"].append("changes[%d] 引用 term_id=%s 不在当前 terms 中（可能为旧 ID）" % (i, tid))

    # summary 必须覆盖核心段落（可核验性）。
    if isinstance(summary, str) and summary.strip():
        for kw in ("适用范围", "核验", "待补证"):
            if kw not in summary:
                report["warnings"].append("summary 缺少关键段：%s" % kw)
    elif not (isinstance(summary, str) and summary.strip()):
        report["errors"].append("summary 为空，无法核验")

    # 产品存在性与摘要覆盖。
    for field, fname in contract.items():
        path = os.path.join(output_dir, fname)
        present = os.path.isfile(path)
        report["products"][field] = {"file": fname, "present": present, "sha256": sha256_of(path)}
        if not present:
            report["errors"].append("产物缺失：%s" % fname)

    # 若存在 result.json，校验其可解析且含全部契约字段。
    if result_path and os.path.isfile(result_path):
        rdata, err = read_json(result_path)
        if err:
            report["errors"].append("result.json 不可解析: %s" % err)
        elif isinstance(rdata, dict):
            missing = [k for k in contract if k not in rdata]
            if missing:
                report["errors"].append("result.json 缺契约字段: %s" % ", ".join(missing))
            if rdata.get("status") not in VALID_STATUSES:
                report["errors"].append("result.json status 非法: %r" % rdata.get("status"))

    report["ok"] = len(report["errors"]) == 0
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 合并报告 → 最终 result.json（merge 命令）
# ---------------------------------------------------------------------------

def merge_reports(result_path, output_dir, work_dir):
    contract = dict(DEFAULT_OUTPUT_CONTRACT)
    case_id = None
    meta, _ = read_json(os.path.join(work_dir, "contract_meta.json"))
    if meta and isinstance(meta, dict):
        contract = meta.get("output_contract") or contract
        case_id = meta.get("case_id")

    ev_report, _ = read_json(os.path.join(work_dir, "evidence_report.json"))
    chk_report, _ = read_json(os.path.join(work_dir, "check_report.json"))

    result = {"case_id": case_id, "status": "partial"}
    # 逐字段内嵌产物内容（单源真相），并记录 path/present/sha256。
    for field, fname in contract.items():
        path = os.path.join(output_dir, fname)
        data, err, p = load_product(output_dir, contract, field)
        if err is None:
            result[field] = data
        else:
            result[field] = None if field != "summary" else ""
        result[field + "__meta"] = {
            "file": fname,
            "path": path,
            "present": os.path.isfile(path),
            "sha256": sha256_of(path),
            "read_error": err,
        }

    # 回溯字段：sources 契约字段同时充当证据溯源记录，不再另造重复键。
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = []

    if ev_report and isinstance(ev_report, dict):
        for w in ev_report.get("warnings", []):
            result["uncertainty"].append({"field": "evidence", "issue": w})
    if chk_report and isinstance(chk_report, dict):
        for w in chk_report.get("warnings", []):
            result["uncertainty"].append({"field": "consistency", "issue": w})

    # pending 表本身就是"待人工/待补证"清单，并入 pending_human。
    pending = result.get("pending")
    if isinstance(pending, list):
        for i, p in enumerate(pending):
            result["pending_human"].append({
                "pending_index": i,
                "zh": p.get("zh"),
                "en": p.get("en"),
                "reason": p.get("reason"),
                "detail": p.get("detail"),
                "next_action": p.get("next_action"),
            })
    # 未完成项来自 run-log。
    run_log = result.get("run_log")
    if isinstance(run_log, dict):
        for u in run_log.get("unfinished", []):
            result["pending_human"].append({"source": "run_log.unfinished", "detail": u})

    # change_log：由既有骨架 + run-log.steps + changes.json 合成，保留 ts/step/note。
    old = None
    if os.path.isfile(result_path):
        old, _ = read_json(result_path)
    if old and isinstance(old, dict) and isinstance(old.get("change_log"), list):
        result["change_log"].extend(old["change_log"])
    if isinstance(run_log, dict) and isinstance(run_log.get("steps"), list):
        for s in run_log["steps"]:
            if isinstance(s, dict):
                result["change_log"].append({
                    "ts": s.get("ts") or now_iso(),
                    "step": s.get("step") or "run",
                    "note": s.get("note") or s.get("action") or "",
                })
    if isinstance(result.get("changes"), list):
        for c in result["changes"]:
            if isinstance(c, dict):
                result["change_log"].append({
                    "ts": c.get("timestamp") or now_iso(),
                    "step": "change:" + str(c.get("action", "")),
                    "note": c.get("reason") or "",
                })

    # status 判定：产物齐 + 无证据/一致性错误 + 无未完成项 → complete。
    # 注意：存在 pending 条目不代表 incomplete——"待补证"是合法结论（已评估、写明原因），
    # 不能为凑齐数量而编造；但 run_log.unfinished 表示"确实没做完"，须降级 partial。
    errors = []
    if ev_report and isinstance(ev_report, dict):
        errors.extend(ev_report.get("errors", []))
    if chk_report and isinstance(chk_report, dict):
        errors.extend(chk_report.get("errors", []))
    all_present = all(
        isinstance(result.get(k + "__meta"), dict) and result[k + "__meta"].get("present")
        for k in contract
    )
    unfinished = (run_log or {}).get("unfinished") if isinstance(run_log, dict) else []
    has_unfinished = isinstance(unfinished, list) and len(unfinished) > 0
    if all_present and not errors and not has_unfinished:
        result["status"] = "complete"
    else:
        # 保留骨架阶段已判定的输入级状态（input_error/insufficient_evidence），
        # 仅当输入可解析时才回退为 partial。
        prior = (old or {}).get("status") if isinstance(old, dict) else None
        result["status"] = prior if prior in ("input_error", "insufficient_evidence", "failed") \
            else "partial"
    if has_unfinished:
        result["uncertainty"].append({
            "field": "run_log.unfinished",
            "issue": "%d 项未完成" % len(unfinished),
        })

    result["uncertainty"].extend({"field": "errors", "issue": e} for e in errors)
    write_json(result_path, result)
    return {
        "result_path": result_path,
        "status": result["status"],
        "errors": errors,
        "products_present": {k: (result.get(k + "__meta") or {}).get("present", False) for k in contract},
    }


# ---------------------------------------------------------------------------
# 最小夹具自检（selfcheck）
# ---------------------------------------------------------------------------

def selfcheck():
    """在临时目录构造最小输入，跑 init → evidence → check → merge 全流程。"""
    rep = {"ok": False, "checks": []}
    tmp = tempfile.mkdtemp(prefix="term_skill_selftest_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        ensure_dir(inp)
        write_json(os.path.join(inp, "case.json"), {
            "id": "selftest-case",
            "task": "最小夹具",
            "output_contract": dict(DEFAULT_OUTPUT_CONTRACT),
        })
        write_text(os.path.join(inp, "task.md"), "# 自检任务\n")

        boot = bootstrap_result(inp, out, work)
        rep["checks"].append({"name": "bootstrap", "ok": boot["case_id"] == "selftest-case"})

        # 写最小产物：1 术语 + 1 证据 + 1 来源。
        write_json(os.path.join(out, "terms.json"), {
            "T01": {
                "term_id": "T01", "zh": "比表面积", "en": "specific surface area",
                "sub_domain": "孔结构表征", "definition_zh": "单位质量固体所具有的总表面积。",
                "definition_en": "Total surface area per unit mass of a solid.",
                "usage_boundary": "多孔/粉体材料；区别于几何外表面积。",
                "aliases_zh": ["比表面"], "aliases_en": ["SSA"],
                "evidence_ids": ["E01"], "status": "collected", "review_status": "pending_review",
            }
        })
        write_json(os.path.join(out, "sources.json"), {
            "SRC01": {
                "source_id": "SRC01", "type": "paper", "title": "示例文献",
                "authors": "示例作者", "year": 2026, "journal": "示例期刊", "doi": None,
                "locator_base": "source-cards/SRC01.md", "read_scope": "abstract", "status": "read",
            }
        })
        write_json(os.path.join(out, "evidence.json"), {
            "E01": {
                "evidence_id": "E01", "source_id": "SRC01", "term_ids": ["T01"],
                "quote": "比表面积（specific surface area）指单位质量固体所具有的总表面积。",
                "locator": "source-cards/SRC01.md#L3", "read_scope": "abstract",
                "concept_match": "match", "note": "",
            }
        })
        write_json(os.path.join(out, "pending.json"), [])
        write_json(os.path.join(out, "changes.json"), [])
        write_json(os.path.join(out, "run-log.json"), {
            "case_id": "selftest-case", "started_at": now_iso(), "finished_at": now_iso(),
            "steps": [{"ts": now_iso(), "step": "evidence", "note": "自检"}],
            "tools_used": ["selftest"], "unfinished": [], "notes": [],
        })
        write_text(os.path.join(out, "summary.md"),
                   "# 自检摘要\n\n适用范围：最小夹具。核验：通过。待补证：无。\n")

        ev = validate_evidence_cmd(out, os.path.join(work, "material_index.json"), work)
        rep["checks"].append({"name": "evidence", "ok": ev.get("ok") is True,
                              "errors": ev.get("errors", [])})
        chk = check_consistency(out, os.path.join(work, "material_index.json"), work,
                                result_path=os.path.join(out, "result.json"))
        rep["checks"].append({"name": "check", "ok": chk.get("ok") is True,
                              "errors": chk.get("errors", [])})
        merged = merge_reports(os.path.join(out, "result.json"), out, work)
        rep["checks"].append({"name": "merge", "ok": merged.get("status") == "complete"})

        final, err = read_json(os.path.join(out, "result.json"))
        if err is None and isinstance(final, dict):
            keys_ok = all(k in final for k in DEFAULT_OUTPUT_CONTRACT) and \
                      all(k in final for k in FIXED_FIELDS)
            rep["checks"].append({"name": "result_keys", "ok": keys_ok,
                                  "missing": [k for k in list(DEFAULT_OUTPUT_CONTRACT) + FIXED_FIELDS
                                              if k not in final]})

        rep["ok"] = all(c.get("ok") for c in rep["checks"])
    except Exception:  # noqa: BLE001 — 自检必须永不抛异常
        rep["checks"].append({"name": "exception", "ok": False,
                              "error": traceback.format_exc()})
        rep["ok"] = False
    return rep
