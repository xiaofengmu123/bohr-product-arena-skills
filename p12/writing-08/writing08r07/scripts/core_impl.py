#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（纯标准库）。

职责边界：
- 本模块不生成任何术语内容。术语、定义、引文、边界等事实只能来自调用方（Agent）
  依据给定材料撰写；脚本负责「发现输入 → 落盘骨架 → 结构校验 → 交叉引用校验 → 合并收口」。
- 设计取舍（鲁棒性变体）：空输入、坏 JSON、坏编码、缺参数、超大文件、写盘失败均
  优雅降级，不抛未捕获异常，不遗留半成品，重复运行结果确定。

产物语义（与 task.md 对齐）：
  terms.json      已收录术语表（每条挂稳定 ID 与证据 ID，缺证据者不得混入）
  pending.json    待补证表（证据不足/冲突/无法确认，必须写明原因）
  sources.json    来源清单（含 reading_status 与 sha256）
  evidence.json   逐条证据（来源标识 + 逐字短引文 + 具体位置 + 实际阅读范围）
  changes.json    维护/修订记录（合并去向、修改前后值）
  run-log.json    运行记录（步骤、预算、工具、未完成部分）
  summary.md      可读摘要（供人复核）
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

MAX_FILE_BYTES = 2_000_000        # 单文件解析上限，超限跳过并记录（超大文件降级）
MAX_DISCOVERY_FILES = 500         # 输入扫描文件数上限
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

DELIVERABLE_NAMES = [
    "terms.json",
    "pending.json",
    "sources.json",
    "evidence.json",
    "changes.json",
    "run-log.json",
    "summary.md",
]

DEFAULT_CONTRACT = {
    "deliverables": list(DELIVERABLE_NAMES),
    "fact_source_map": "evidence.json",
    "version_limits": "changes.json",
}

RESULT_STATUSES = {
    "complete",
    "partial",
    "insufficient_evidence",
    "input_error",
    "failed",
}

TERM_STATUSES = {"collected", "revised", "merged_into", "removed", "pending"}
SOURCE_STATUSES = {"read", "unread", "missing", "access_failed", "concept_mismatch"}
CHANGE_TYPES = {"add", "merge", "replace", "verify", "expand", "correct", "remove"}


# --------------------------------------------------------------------------- #
# 基础工具：时间、哈希、确定性写入
# --------------------------------------------------------------------------- #

def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: Path, obj) -> None:
    _atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def write_text(path: Path, text: str) -> None:
    _atomic_write_text(path, text)


# --------------------------------------------------------------------------- #
# 输入发现与降级解析
# --------------------------------------------------------------------------- #

def read_text_file(path: Path, max_bytes: int = MAX_FILE_BYTES) -> dict:
    """容错读取文本。返回 {ok, text, encoding, error, skipped, size}。"""
    rec = {"path": str(path), "ok": False, "text": None, "encoding": None,
           "error": None, "skipped": False, "size": 0}
    try:
        size = path.stat().st_size
        rec["size"] = size
        if size > max_bytes:
            rec["skipped"] = True
            rec["error"] = "oversize:%d>%d" % (size, max_bytes)
            return rec
        raw = path.read_bytes()
        for enc in TEXT_ENCODINGS:
            try:
                rec["text"] = raw.decode(enc)
                rec["encoding"] = enc
                rec["ok"] = True
                return rec
            except UnicodeDecodeError:
                continue
        rec["text"] = raw.decode("latin-1")
        rec["encoding"] = "latin-1-fallback"
        rec["ok"] = True
    except OSError as exc:
        rec["error"] = str(exc)
    return rec


def read_json_file(path: Path, max_bytes: int = MAX_FILE_BYTES) -> dict:
    """容错读取 JSON。返回 {ok, data, error, skipped, size, encoding}。"""
    rec = read_text_file(path, max_bytes)
    rec["data"] = None
    if not rec["ok"]:
        return rec
    try:
        rec["data"] = json.loads(rec["text"])
    except (ValueError, TypeError) as exc:
        rec["ok"] = False
        rec["error"] = "bad_json:" + str(exc)
    return rec


def discover_input(input_dir: str) -> dict:
    """扫描输入目录，返回 {files, degradations}。不假设固定文件名。"""
    root = Path(input_dir)
    files = []
    degradations = []
    if not root.exists():
        return {"files": files, "degradations": [{"kind": "missing_input_dir", "path": str(root)}]}

    count = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.name.startswith("."):
            continue
        count += 1
        if count > MAX_DISCOVERY_FILES:
            degradations.append({"kind": "too_many_files", "path": str(p)})
            continue
        rec = {"path": str(p), "relpath": str(p.relative_to(root)),
               "name": p.name, "ext": p.suffix.lower().lstrip("."), "skipped": False,
               "size": 0, "sha256": None, "error": None}
        try:
            rec["size"] = p.stat().st_size
            if rec["size"] > MAX_FILE_BYTES:
                rec["skipped"] = True
                rec["error"] = "oversize"
                degradations.append({"kind": "oversize_skipped", "path": str(p), "size": rec["size"]})
            else:
                rec["sha256"] = _sha256_file(p)
        except OSError as exc:
            rec["error"] = str(exc)
            degradations.append({"kind": "stat_failed", "path": str(p), "error": str(exc)})
        files.append(rec)
    return {"files": files, "degradations": degradations}


def find_case_file(input_dir: str) -> Path | None:
    root = Path(input_dir)
    for cand in ("case.json", "input.json"):
        p = root / cand
        if p.is_file():
            return p
    # 子目录如 cases/C01/input.json
    for p in sorted(root.rglob("input.json")):
        return p
    for p in sorted(root.rglob("case.json")):
        return p
    return None


def find_task_md(input_dir: str) -> Path | None:
    root = Path(input_dir)
    p = root / "task.md"
    if p.is_file():
        return p
    for p in sorted(root.rglob("task.md")):
        return p
    return None


def resolve_case_id(case_obj, case_path: Path | None) -> str:
    if isinstance(case_obj, dict):
        for key in ("case_id", "id"):
            v = case_obj.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if case_path is not None:
        return case_path.stem
    return "unknown-case"


def resolve_contract(case_obj) -> dict:
    """读取 output_contract；未定义/非法时回退默认契约。"""
    if isinstance(case_obj, dict):
        oc = case_obj.get("output_contract")
        if isinstance(oc, dict) and oc:
            return {str(k): v for k, v in oc.items()}
    return dict(DEFAULT_CONTRACT)


# --------------------------------------------------------------------------- #
# Step 0：骨架落盘（先落盘、再增量）
# --------------------------------------------------------------------------- #

def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    out = Path(output_dir)
    work = Path(work_dir)
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    discovery = discover_input(input_dir)
    case_path = find_case_file(input_dir)
    task_path = find_task_md(input_dir)

    case_obj = None
    case_error = None
    if case_path is not None:
        rec = read_json_file(case_path)
        case_obj = rec["data"]
        if not rec["ok"]:
            case_error = rec["error"]

    case_id = resolve_case_id(case_obj, case_path)
    contract = resolve_contract(case_obj)
    status = "input_error" if case_error else ("insufficient_evidence" if not discovery["files"] else "partial")

    material_index = {
        "case_id": case_id,
        "input_dir": str(input_dir),
        "case_file": str(case_path) if case_path else None,
        "task_file": str(task_path) if task_path else None,
        "generated_at": now_iso(),
        "files": discovery["files"],
        "degradations": discovery["degradations"],
    }
    contract_meta = {
        "case_id": case_id,
        "output_contract": contract,
        "defaults_used": not (isinstance(case_obj, dict) and isinstance(case_obj.get("output_contract"), dict)),
        "case_json_error": case_error,
    }
    write_json(work / "material_index.json", material_index)
    write_json(work / "contract_meta.json", contract_meta)

    result = new_result_skeleton(case_id, contract, status)
    result["change_log"].append({"ts": now_iso(), "step": "init", "note": "骨架落盘：material_index/contract_meta/result 就绪"})
    if case_error:
        result["errors"].append({"code": "case_json_error", "detail": case_error})
    for d in discovery["degradations"]:
        result["degradations"].append(d)
    write_json(out / "result.json", result)

    # 同时落盘七类产物骨架（空数组/模板），保证“先有一版合法结果，再做增量”。
    write_deliverable_skeletons(out, case_id)

    return result


def new_result_skeleton(case_id: str, contract: dict, status: str) -> dict:
    result = {"case_id": case_id}
    for key in contract:
        result[key] = None
    result.update({
        "status": status,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": now_iso(), "step": "init", "note": "result.json 骨架创建"}],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": now_iso(), "python": sys.version.split()[0]},
    })
    return result


def write_deliverable_skeletons(out: Path, case_id: str) -> None:
    write_json(out / "terms.json", {"case_id": case_id, "terms": []})
    write_json(out / "pending.json", {"case_id": case_id, "pending": []})
    write_json(out / "sources.json", {"case_id": case_id, "sources": []})
    write_json(out / "evidence.json", {"case_id": case_id, "evidence": []})
    write_json(out / "changes.json", {"case_id": case_id, "changes": []})
    write_json(out / "run-log.json", {"case_id": case_id, "started_at": now_iso(), "steps": [], "tools_used": [], "unfinished": []})
    write_text(out / "summary.md", "# 术语库建设摘要\n\n尚未生成内容。\n")


# --------------------------------------------------------------------------- #
# 产物读取与规范化
# --------------------------------------------------------------------------- #

def _as_list(obj, key_candidates):
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for key in key_candidates:
            v = obj.get(key)
            if isinstance(v, list):
                return v
    return None


def load_deliverable(path: Path):
    if path.suffix == ".md":
        rec = read_text_file(path)
        return {"ok": rec["ok"], "data": rec["text"], "error": rec["error"]}
    rec = read_json_file(path)
    return {"ok": rec["ok"], "data": rec["data"], "error": rec["error"]}


# --------------------------------------------------------------------------- #
# Step 1/3：证据与结构校验
# --------------------------------------------------------------------------- #

def _ensure_ids_unique(items, field):
    seen = {}
    dupes = []
    for it in items:
        v = it.get(field) if isinstance(it, dict) else None
        if not isinstance(v, str) or not v.strip():
            continue
        if v in seen:
            dupes.append(v)
        seen[v] = True
    return dupes


def validate_evidence(draft_dir: str, index_path: str, work_dir: str) -> dict:
    """校验七类产物的结构、必填字段与交叉引用。返回报告。"""
    d = Path(draft_dir)
    report = {
        "ok": False,
        "counts": {},
        "defined": {"terms": [], "sources": [], "evidence": [], "changes": [], "pending": []},
        "issues": [],
        "dangling_refs": [],
        "missing_fields": [],
    }

    loaded = {}
    for name in DELIVERABLE_NAMES:
        rec = load_deliverable(d / name)
        loaded[name] = rec
        if not rec["ok"]:
            report["issues"].append({"level": "error", "code": "unreadable", "file": name, "detail": rec["error"]})

    terms = _as_list(loaded["terms.json"]["data"], ("terms",)) or []
    pending = _as_list(loaded["pending.json"]["data"], ("pending",)) or []
    sources = _as_list(loaded["sources.json"]["data"], ("sources",)) or []
    evidence = _as_list(loaded["evidence.json"]["data"], ("evidence",)) or []
    changes = _as_list(loaded["changes.json"]["data"], ("changes",)) or []

    report["counts"] = {"terms": len(terms), "pending": len(pending), "sources": len(sources),
                        "evidence": len(evidence), "changes": len(changes)}

    term_ids = [t.get("id") for t in terms if isinstance(t, dict) and isinstance(t.get("id"), str)]
    source_ids = [s.get("source_id") for s in sources if isinstance(s, dict) and isinstance(s.get("source_id"), str)]
    evidence_ids = [e.get("evidence_id") for e in evidence if isinstance(e, dict) and isinstance(e.get("evidence_id"), str)]
    change_ids = [c.get("change_id") for c in changes if isinstance(c, dict) and isinstance(c.get("change_id"), str)]
    pending_ids = [p.get("id") for p in pending if isinstance(p, dict) and isinstance(p.get("id"), str)]

    report["defined"] = {"terms": term_ids, "sources": source_ids, "evidence": evidence_ids,
                         "changes": change_ids, "pending": pending_ids}
    term_set, source_set, ev_set = set(term_ids), set(source_ids), set(evidence_ids)

    for field, ids in (("term", term_ids), ("source", source_ids), ("evidence", evidence_ids),
                       ("change", change_ids), ("pending", pending_ids)):
        dupes = _ensure_ids_unique(ids and [{"id": i} for i in ids] or [], "id")
        if dupes:
            report["issues"].append({"level": "error", "code": "duplicate_id", "field": field, "detail": sorted(set(dupes))})

    # --- terms.json ---
    for t in terms:
        if not isinstance(t, dict):
            report["issues"].append({"level": "error", "code": "non_object", "file": "terms.json"})
            continue
        tid = t.get("id")
        for req in ("id", "zh", "en", "subfield", "definition", "usage_boundary", "status"):
            if not t.get(req) or not str(t.get(req)).strip():
                report["missing_fields"].append({"file": "terms.json", "id": tid, "field": req})
        st = t.get("status")
        if st not in TERM_STATUSES:
            report["issues"].append({"level": "error", "code": "bad_term_status", "id": tid, "detail": st})
        evs = t.get("evidence_ids")
        if not isinstance(evs, list) or not evs:
            if st not in ("merged_into", "removed", "pending"):
                report["issues"].append({"level": "error", "code": "term_no_evidence", "id": tid})
        else:
            for ev in evs:
                if ev not in ev_set:
                    report["dangling_refs"].append({"from": "terms.json", "id": tid, "ref": ev, "to": "evidence.json"})
        if st == "merged_into":
            mi = t.get("merged_into")
            if not mi or mi not in term_set:
                report["missing_fields"].append({"file": "terms.json", "id": tid, "field": "merged_into"})

    # --- evidence.json ---
    for e in evidence:
        if not isinstance(e, dict):
            report["issues"].append({"level": "error", "code": "non_object", "file": "evidence.json"})
            continue
        eid = e.get("evidence_id")
        for req in ("evidence_id", "source_id", "quote", "locator"):
            if not e.get(req) or not str(e.get(req)).strip():
                report["missing_fields"].append({"file": "evidence.json", "id": eid, "field": req})
        sid = e.get("source_id")
        if sid and sid not in source_set:
            report["dangling_refs"].append({"from": "evidence.json", "id": eid, "ref": sid, "to": "sources.json"})
        tids = e.get("term_ids")
        if isinstance(tids, list):
            for tid in tids:
                if tid not in term_set:
                    report["dangling_refs"].append({"from": "evidence.json", "id": eid, "ref": tid, "to": "terms.json"})

    # --- sources.json ---
    for s in sources:
        if not isinstance(s, dict):
            report["issues"].append({"level": "error", "code": "non_object", "file": "sources.json"})
            continue
        sid = s.get("source_id")
        if not sid or not str(sid).strip():
            report["missing_fields"].append({"file": "sources.json", "id": sid, "field": "source_id"})
        rs = s.get("reading_status")
        if rs not in SOURCE_STATUSES:
            report["issues"].append({"level": "error", "code": "bad_source_status", "id": sid, "detail": rs})

    # --- pending.json ---
    for p in pending:
        if not isinstance(p, dict):
            report["issues"].append({"level": "error", "code": "non_object", "file": "pending.json"})
            continue
        pid = p.get("id")
        if not p.get("id") or not str(p.get("id")).strip():
            report["missing_fields"].append({"file": "pending.json", "id": pid, "field": "id"})
        if not p.get("reason") or not str(p.get("reason")).strip():
            report["missing_fields"].append({"file": "pending.json", "id": pid, "field": "reason"})

    # --- changes.json ---
    for c in changes:
        if not isinstance(c, dict):
            report["issues"].append({"level": "error", "code": "non_object", "file": "changes.json"})
            continue
        cid = c.get("change_id")
        tid = c.get("term_id")
        ctype = c.get("change_type")
        for req in ("change_id", "term_id", "change_type", "reason"):
            if not c.get(req) or not str(c.get(req)).strip():
                report["missing_fields"].append({"file": "changes.json", "id": cid, "field": req})
        if ctype not in CHANGE_TYPES:
            report["issues"].append({"level": "error", "code": "bad_change_type", "id": cid, "detail": ctype})
        if tid and tid != "new" and tid not in term_set:
            report["dangling_refs"].append({"from": "changes.json", "id": cid, "ref": tid, "to": "terms.json"})
        if ctype in ("merge", "replace", "correct") and ("before" not in c or "after" not in c):
            report["missing_fields"].append({"file": "changes.json", "id": cid, "field": "before/after"})

    errors = [i for i in report["issues"] if i["level"] == "error"]
    report["ok"] = not errors and not report["dangling_refs"] and not report["missing_fields"]

    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    write_json(work / "evidence_report.json", report)
    return report


# --------------------------------------------------------------------------- #
# Step 3：一致性与收口检查
# --------------------------------------------------------------------------- #

def check_consistency(draft_dir: str, index_path: str | None, work_dir: str,
                      result_path: str | None = None) -> dict:
    d = Path(draft_dir)
    report = {"ok": False, "issues": [], "missing_files": [], "result_ok": False}

    for name in DELIVERABLE_NAMES:
        p = d / name
        if not p.is_file():
            report["missing_files"].append(name)
            report["issues"].append({"level": "error", "code": "missing_file", "file": name})
        else:
            rec = load_deliverable(p)
            if not rec["ok"]:
                report["issues"].append({"level": "error", "code": "unreadable", "file": name, "detail": rec["error"]})
            elif name == "summary.md":
                if not rec["data"] or "尚未生成内容" in rec["data"] or len(rec["data"].strip()) < 40:
                    report["issues"].append({"level": "warn", "code": "summary_trivial", "file": name})

    # result.json 契约检查
    result = None
    if result_path:
        rp = Path(result_path)
    else:
        rp = d / "result.json"
    if rp.is_file():
        rec = load_deliverable(rp)
        if rec["ok"] and isinstance(rec["data"], dict):
            result = rec["data"]
            for req in ("case_id", "status", "sources", "uncertainty", "pending_human", "change_log"):
                if req not in result:
                    report["issues"].append({"level": "error", "code": "result_missing_field", "field": req})
            if result.get("status") not in RESULT_STATUSES:
                report["issues"].append({"level": "error", "code": "bad_result_status", "detail": result.get("status")})
        else:
            report["issues"].append({"level": "error", "code": "bad_result_json", "detail": rec["error"]})
    else:
        report["issues"].append({"level": "error", "code": "missing_file", "file": "result.json"})

    errors = [i for i in report["issues"] if i["level"] == "error"]
    report["ok"] = not errors
    report["result_ok"] = bool(result)

    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    write_json(work / "check_report.json", report)
    return report


# --------------------------------------------------------------------------- #
# Step 4：合并收口
# --------------------------------------------------------------------------- #

def merge_reports(result_path: str, work_dir: str) -> dict:
    rp = Path(result_path)
    rec = load_deliverable(rp)
    result = rec["data"] if (rec["ok"] and isinstance(rec["data"], dict)) else {"case_id": "unknown-case"}

    work = Path(work_dir)
    ev_report = load_deliverable(work / "evidence_report.json")
    chk_report = load_deliverable(work / "check_report.json")
    ev = ev_report["data"] if ev_report["ok"] else {}
    chk = chk_report["data"] if chk_report["ok"] else {}

    # 回填 sources：来自 material_index 的文件清单 + 产物内来源。
    sources = []
    mi = load_deliverable(work / "material_index.json")
    if mi["ok"] and isinstance(mi["data"], dict):
        for f in mi["data"].get("files", []):
            sources.append({"path": f.get("relpath"), "status": "skipped" if f.get("skipped") else "seen",
                            "sha256": f.get("sha256")})
    src_file = Path(result_path).parent / "sources.json"
    src_rec = load_deliverable(src_file)
    srcs = _as_list(src_rec["data"], ("sources",)) if src_rec["ok"] else []
    for s in srcs:
        if isinstance(s, dict) and s.get("source_id"):
            sources.append({"source_id": s.get("source_id"), "status": s.get("reading_status")})
    result["sources"] = sources

    # 回填 uncertainty / pending_human / errors / degradations。
    uncertainty = []
    pending_human = []
    for issue in (ev.get("issues", []) or []) + (chk.get("issues", []) or []):
        entry = "{}: {}".format(issue.get("code", "issue"), issue.get("detail") or issue.get("file") or issue.get("field") or "")
        uncertainty.append(entry)
        if issue.get("level") == "error":
            pending_human.append(entry)
    for mf in ev.get("missing_fields", []) or []:
        pending_human.append("missing_field {}/{}".format(mf.get("file"), mf.get("field")))
    for dr in ev.get("dangling_refs", []) or []:
        pending_human.append("dangling_ref {}:{}".format(dr.get("from"), dr.get("ref")))
    result["uncertainty"] = uncertainty
    result["pending_human"] = pending_human

    # 状态提升规则（诚实）：无 error、无悬空、无缺字段、summary 非空 且 terms 非空才 complete。
    terms_file = Path(result_path).parent / "terms.json"
    terms_rec = load_deliverable(terms_file)
    terms = _as_list(terms_rec["data"], ("terms",)) if terms_rec["ok"] else []
    summary_file = Path(result_path).parent / "summary.md"
    summary_rec = load_deliverable(summary_file)
    summary_done = summary_rec["ok"] and summary_rec["data"] and "尚未生成内容" not in (summary_rec["data"] or "")

    if rec["ok"] and result.get("status") in ("input_error", "failed"):
        pass  # 已标记异常，保持
    elif not result.get("sources") and not terms:
        result["status"] = "insufficient_evidence"
    elif ev.get("ok") and chk.get("ok") and terms and summary_done:
        result["status"] = "complete"
    else:
        result["status"] = "partial"

    # 回填契约字段：deliverables 以实际产物为准。
    produced = [name for name in DELIVERABLE_NAMES if (Path(result_path).parent / name).is_file()]
    result["deliverables"] = produced
    result["change_log"].append({"ts": now_iso(), "step": "merge",
                                 "note": "合并 evidence/check 报告，status=%s" % result["status"]})
    result["runtime"]["finished_at"] = now_iso()

    write_json(rp, result)
    return result


# --------------------------------------------------------------------------- #
# 自检（最小夹具，覆盖空输入/坏 JSON/缺输入/超大文件/最小可运行案例）
# --------------------------------------------------------------------------- #

def selfcheck() -> dict:
    checks = []
    tmp = Path(tempfile.mkdtemp(prefix="termbase-selftest-"))
    try:
        # 1) 空输入目录
        empty = tmp / "empty"
        empty.mkdir()
        r = bootstrap_result(str(empty), str(tmp / "out1"), str(tmp / "work1"))
        checks.append({"case": "empty_input", "ok": r["status"] == "insufficient_evidence",
                       "status": r["status"]})

        # 2) 坏 JSON
        bad = tmp / "bad"
        bad.mkdir()
        (bad / "case.json").write_text("{ this is not json", encoding="utf-8")
        r2 = bootstrap_result(str(bad), str(tmp / "out2"), str(tmp / "work2"))
        checks.append({"case": "bad_json", "ok": r2["status"] == "input_error" and any(e.get("code") == "case_json_error" for e in r2["errors"]),
                       "status": r2["status"]})

        # 3) 缺输入目录
        r3 = bootstrap_result(str(tmp / "nonexistent"), str(tmp / "out3"), str(tmp / "work3"))
        checks.append({"case": "missing_input", "ok": r3["status"] == "insufficient_evidence",
                       "status": r3["status"]})

        # 4) 超大文件跳过
        big = tmp / "big"
        big.mkdir()
        (big / "case.json").write_text('{"id":"big-case"}', encoding="utf-8")
        with open(big / "huge.txt", "wb") as f:
            f.seek(MAX_FILE_BYTES + 10)
            f.write(b"x")
        r4 = bootstrap_result(str(big), str(tmp / "out4"), str(tmp / "work4"))
        skipped = any(x.get("kind") == "oversize_skipped" for x in r4.get("degradations", []))
        checks.append({"case": "oversize_file", "ok": skipped, "status": r4["status"]})

        # 5) 最小可运行案例全流程
        mini = tmp / "mini"
        mini.mkdir()
        (mini / "case.json").write_text(json.dumps({"id": "mini-case", "output_contract": dict(DEFAULT_CONTRACT)}), encoding="utf-8")
        (mini / "source-cards").mkdir()
        (mini / "source-cards" / "src.md").write_text("材料内容：比表面积（specific surface area）。", encoding="utf-8")
        r5 = bootstrap_result(str(mini), str(tmp / "out5"), str(tmp / "work5"))
        out5 = tmp / "out5"
        write_json(out5 / "sources.json", {"case_id": "mini-case", "sources": [
            {"source_id": "S1", "title": "示例来源", "reading_status": "read"}]})
        write_json(out5 / "evidence.json", {"case_id": "mini-case", "evidence": [
            {"evidence_id": "E1", "source_id": "S1", "quote": "比表面积（specific surface area）",
             "locator": "source-cards/src.md:1", "term_ids": ["T1"]}]})
        write_json(out5 / "terms.json", {"case_id": "mini-case", "terms": [
            {"id": "T1", "zh": "比表面积", "en": "specific surface area", "subfield": "孔结构表征",
             "definition": "单位质量材料的总表面积", "usage_boundary": "多孔材料表征",
             "status": "collected", "evidence_ids": ["E1"]}]})
        write_json(out5 / "pending.json", {"case_id": "mini-case", "pending": []})
        write_json(out5 / "changes.json", {"case_id": "mini-case", "changes": []})
        write_json(out5 / "run-log.json", {"case_id": "mini-case", "started_at": now_iso(), "steps": [], "tools_used": [], "unfinished": []})
        write_text(out5 / "summary.md", "# 术语库建设摘要\n\n本案例仅用于最小自检，不构成正式成果。\n")
        vrep = validate_evidence(str(out5), str(tmp / "work5" / "material_index.json"), str(tmp / "work5"))
        crep = check_consistency(str(out5), None, str(tmp / "work5"), str(out5 / "result.json"))
        merged = merge_reports(str(out5 / "result.json"), str(tmp / "work5"))
        checks.append({"case": "minimal_flow", "ok": vrep["ok"] and crep["ok"] and merged["status"] == "complete",
                       "status": merged["status"]})

        # 6) 重复运行确定性
        write_json(out5 / "terms.json", {"case_id": "mini-case", "terms": [
            {"id": "T1", "zh": "比表面积", "en": "specific surface area", "subfield": "孔结构表征",
             "definition": "单位质量材料的总表面积", "usage_boundary": "多孔材料表征",
             "status": "collected", "evidence_ids": ["E1"]}]})
        merged2 = merge_reports(str(out5 / "result.json"), str(tmp / "work5"))
        checks.append({"case": "deterministic_rerun", "ok": merged2["status"] == "complete"})
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "checks": checks}
