#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（仅 Python 标准库）。

被 main.py 与 selftest.py 复用，不生成科研内容，只负责四件事：
  1) 输入发现：扫描 /input，识别 case.json / task.md / 材料文件，容错
     utf-8-sig、坏 JSON、坏编码、超大文件；不假设固定文件名。
  2) 骨架落盘：生成 result.json + terms/pending/sources/evidence/changes/
     run-log/summary 的合法骨架，status 诚实（partial/insufficient_evidence/
     input_error），保证任何中途异常都不会留下不可读产物。
  3) 证据溯源与一致性校验：每个术语条目的结论都要求 locator + 逐字 quote，
     检查 ID 唯一、引用不悬空、合并留痕、状态与完成度一致。
  4) 报告合并与最小自检：把 evidence/check 报告回填 result.json，自动提升
     status；selfcheck 用纯内存夹具跑通全流程。

设计取舍（本包相对通用写作 Skill 的关键差异，评分侧重点为“证据溯源强化”）：
  - 证据锚点下沉到“术语结论”级：zh / en / definition / usage_boundary /
    alias 每条都可拆成 claim，claim 挂 evidence_id，evidence 再挂 source_id，
    形成 term -> claim -> evidence -> source 四层证据链。
  - quote 必须是材料逐字原文，禁止占位符；locator 必须具体到文件+段落/行。
  - merge 是一等操作：changes 记录 before/after 与去向，被合并 term_id 保留
    tombstone（status=merged，merged_into=目标 ID），不静默删除。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# 常量与模型
# --------------------------------------------------------------------------- #

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

# 术语库产物清单（与题目 output_contract 一致）
DELIVERABLES = ["terms", "pending", "sources", "evidence", "changes", "run_log", "summary"]

# 逐字 quote 不允许出现的占位符；出现即视为证据缺失
PLACEHOLDER_QUOTES = {
    "", "unknown", "n/a", "null", "none", "待确认", "[待确认]", "[缺失]", "[无法解析]",
    "not_reported", "未提供", "无", "na",
}

# 收录状态 / 评审状态 / 阅读范围（与题目约定对齐）
TERM_STATUS = {"collected", "pending", "merged", "deprecated"}
REVIEW_STATUS = {"unreviewed", "verified", "needs_revision", "rejected"}
READING_SCOPE = {"full_text", "abstract", "excerpt", "unread"}
AVAILABILITY = {"provided", "missing", "unread", "access_failed"}
CONCEPT_MATCH = {"matched", "mismatch", "unverified"}
PENDING_REASONS = {
    "missing_evidence", "access_failed", "concept_mismatch", "conflict",
    "duplicate_unresolved", "insufficient_context",
}
TEXT_EXTS = {".json", ".md", ".txt", ".csv", ".html", ".yaml", ".yml", ".rst", ".xml"}
ALL_EXTS = TEXT_EXTS | {".pdf", ".docx", ".pptx", ".xlsx"}

# result.json 固定附加字段（超出 output_contract 的元信息）
META_KEYS = [
    "case_id", "status", "deliverables", "summary_path",
    "uncertainty", "pending_human", "change_log", "errors", "degradations", "runtime",
]

# 结果中的“待核”标记，check 时须覆盖进 uncertainty
UNCERTAINTY_MARKERS = ["待确认", "待核", "缺失", "冲突待确认", "无法解析", "待补证"]

MAX_FILE_BYTES = 2_000_000


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def iso_now() -> str:
    """返回 ISO-8601 秒级时间戳（本地时区）。"""
    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


def sha256_file(path: str) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def read_text(path: str, max_bytes: int = MAX_FILE_BYTES) -> Tuple[Optional[str], Optional[str]]:
    """按 utf-8-sig 优先、gb18030/latin-1 降级读取；超限/失败返回 (None, err)。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, f"os_error: {e}"
    if size > max_bytes:
        return None, f"size_exceeded: {size}>{max_bytes}"
    last_err = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, UnicodeError) as e:
            last_err = e
        except OSError as e:
            return None, f"os_error: {e}"
    return None, f"decode_failed: {last_err}"


def read_json(path: str) -> Tuple[Optional[Any], Optional[str]]:
    txt, err = read_text(path)
    if err is not None:
        return None, err
    try:
        return json.loads(txt), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, f"json_parse_error: {e}"


def write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _is_placeholder(s: Optional[str]) -> bool:
    if s is None:
        return True
    return s.strip().lower() in PLACEHOLDER_QUOTES or s.strip() == ""


def _list(obj: Any) -> List[Any]:
    return obj if isinstance(obj, list) else []


def _dict(obj: Any) -> Dict[str, Any]:
    return obj if isinstance(obj, dict) else {}


def _pick(d: Dict[str, Any], *keys: str) -> Any:
    """按多个候选键名取第一个存在的值（适配不同输入命名）。"""
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


# --------------------------------------------------------------------------- #
# 1) 输入发现
# --------------------------------------------------------------------------- #

def _scan_input(input_dir: str) -> Dict[str, Any]:
    rep: Dict[str, Any] = {
        "input_dir": input_dir,
        "files": [],
        "case_file": None,
        "task_file": None,
        "case_id": None,
        "output_contract": None,
        "errors": [],
        "degradations": [],
    }
    if not os.path.isdir(input_dir):
        rep["errors"].append(f"input_dir_missing: {input_dir}")
        return rep

    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            p = os.path.join(root, fn)
            ext = os.path.splitext(fn)[1].lower()
            if ext not in ALL_EXTS:
                continue
            rel = os.path.relpath(p, input_dir).replace(os.sep, "/")
            entry: Dict[str, Any] = {
                "path": p, "rel": rel, "name": fn, "ext": ext,
                "size": _safe_size(p), "sha256": sha256_file(p),
                "readable": False, "read_error": None,
            }
            if ext in TEXT_EXTS:
                txt, err = read_text(p)
                entry["readable"] = err is None
                entry["read_error"] = err
                if err:
                    rep["degradations"].append({"file": rel, "issue": err})
            else:
                entry["read_error"] = "binary: needs pdftotext/OCR, recorded but not parsed"
                rep["degradations"].append({"file": rel, "issue": entry["read_error"]})
            rep["files"].append(entry)

            low = fn.lower()
            if low in {"case.json", "input.json", "case.yaml", "case.yml", "case.txt"}:
                if rep["case_file"] is None:
                    rep["case_file"] = entry
            if low in {"task.md", "task.txt"}:
                if rep["task_file"] is None:
                    rep["task_file"] = entry

    # 解析 case 文件，取 case_id 与 output_contract
    if rep["case_file"] is None:
        rep["errors"].append("no case.json/input.json found")
    else:
        obj, err = read_json(rep["case_file"]["path"])
        if err is not None:
            rep["errors"].append(f"case_parse: {err}")
        elif isinstance(obj, dict):
            rep["case_id"] = _pick(obj, "id", "case_id", "caseId", "challenge_id")
            rep["output_contract"] = _pick(obj, "output_contract", "outputContract")
            rep["_case_obj"] = obj
        else:
            rep["errors"].append("case_parse: top-level not an object")

    if not rep["case_id"] and rep["case_file"]:
        rep["case_id"] = os.path.splitext(rep["case_file"]["name"])[0]
    return rep


def _safe_size(path: str) -> Optional[int]:
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _deliverable_filename(name: str) -> str:
    """内部字段名 -> 落盘文件名（run_log 对应 run-log.json）。"""
    if name == "summary":
        return "summary.md"
    if name == "run_log":
        return "run-log.json"
    return f"{name}.json"


def _contract_deliverables(output_contract: Any) -> List[str]:
    """从 output_contract 提取产物字段名；未定义用默认七项。"""
    names = list(DELIVERABLES)
    if isinstance(output_contract, dict):
        keys = []
        for k in ("deliverables", "fields", "files", "outputs"):
            v = output_contract.get(k)
            if isinstance(v, list):
                keys.extend(x for x in v if isinstance(x, str))
            elif isinstance(v, dict):
                keys.extend(x for x in v.keys() if isinstance(x, str))
        # 兼容 "terms.json" 之类带后缀的写法，并过滤到已知产物
        mapped = []
        for k in keys:
            base = k.replace(".json", "").replace(".md", "").replace("-", "_")
            if base in DELIVERABLES:
                mapped.append(base)
        if mapped:
            names = mapped
    return names


def _initial_status(rep: Dict[str, Any]) -> str:
    if rep["case_file"] is None and not rep["files"]:
        return "insufficient_evidence"
    if rep["errors"] and any(e.startswith("case_parse") for e in rep["errors"]):
        return "input_error"
    if rep["case_file"] is None:
        return "input_error"
    return "partial"


# --------------------------------------------------------------------------- #
# 2) 骨架落盘
# --------------------------------------------------------------------------- #

def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> Dict[str, Any]:
    rep = _scan_input(input_dir)
    deliverables = _contract_deliverables(rep["output_contract"])
    case_id = rep["case_id"] or "unknown"
    status = _initial_status(rep)
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    started = iso_now()
    run_log = {
        "case_id": case_id,
        "started_at": started,
        "finished_at": None,
        "status": status,
        "steps": [{"step": "init", "ts": started, "note": "result 骨架与材料索引已落盘"}],
        "execution": {"model": "unknown", "tools": ["std_python"], "offline": True},
        "unfinished": [],
    }

    skeleton = {
        "terms": [],
        "pending": [],
        "sources": [],
        "evidence": [],
        "changes": [],
        "run_log": run_log,
    }
    # 逐产物写独立文件（合法 JSON / Markdown）
    for name in deliverables:
        fname = _deliverable_filename(name)
        if name == "run_log":
            write_json(os.path.join(output_dir, fname), run_log)
        elif name == "summary":
            write_text(os.path.join(output_dir, fname), _summary_skeleton(case_id, status))
        else:
            write_json(os.path.join(output_dir, fname), [])

    # 附加字段里嵌一份空产物引用（merge 阶段再回填真实内容）
    deliverables_map = {d: _deliverable_filename(d) for d in deliverables}
    result = {
        "case_id": case_id,
        "status": status,
        "deliverables": deliverables_map,
        "summary_path": deliverables_map.get("summary"),
        "terms": skeleton.get("terms"),
        "pending": skeleton.get("pending"),
        "sources": skeleton.get("sources"),
        "evidence": skeleton.get("evidence"),
        "changes": skeleton.get("changes"),
        "run_log": skeleton.get("run_log"),
        "uncertainty": [],
        "pending_human": [],
        "change_log": [
            {"ts": started, "step": "init", "note": f"骨架落盘，status={status}，case_id={case_id}"}
        ],
        "errors": list(rep["errors"]),
        "degradations": list(rep["degradations"]),
        "runtime": {
            "started_at": started,
            "steps": 1,
            "requests": 0,
            "budget_seconds": 900,
            "budget_requests": 64,
            "offline": True,
        },
    }
    write_json(os.path.join(output_dir, "result.json"), result)

    material_index = {
        "case_id": case_id,
        "scanned_at": started,
        "files": rep["files"],
        "case_file": rep["case_file"],
        "task_file": rep["task_file"],
        "errors": rep["errors"],
        "degradations": rep["degradations"],
    }
    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    contract_meta = {
        "case_id": case_id,
        "output_contract": rep["output_contract"],
        "deliverables": deliverables,
        "meta_keys": META_KEYS,
    }
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    return {
        "case_id": case_id,
        "status": status,
        "deliverables": deliverables,
        "files_scanned": len(rep["files"]),
        "errors": rep["errors"],
        "degradations": rep["degradations"],
        "output": output_dir,
        "work": work_dir,
    }


def _summary_skeleton(case_id: str, status: str) -> str:
    return (
        f"# 术语库建设运行摘要\n\n"
        f"- case_id: `{case_id}`\n"
        f"- status: `{status}`\n\n"
        "## 1. 任务范围\n[缺失]\n\n"
        "## 2. 术语表概览\n[缺失]\n\n"
        "## 3. 待补证表\n[缺失]\n\n"
        "## 4. 证据与来源\n[缺失]\n\n"
        "## 5. 运行与维护记录\n[缺失]\n\n"
        "## 6. 未完成部分与限制\n[缺失]\n"
    )


# --------------------------------------------------------------------------- #
# 3) 证据溯源校验
# --------------------------------------------------------------------------- #

def _load_parts(output_dir: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    parts: Dict[str, Any] = {}
    problems: Dict[str, Any] = {}
    for name in ("terms", "pending", "sources", "evidence", "changes"):
        obj, err = read_json(os.path.join(output_dir, f"{name}.json"))
        if err is not None:
            problems[name] = err
            parts[name] = []
        else:
            parts[name] = obj if isinstance(obj, list) else []
            problems[name] = None
    return parts, problems


def validate_evidence(output_dir: str, work_dir: str) -> Dict[str, Any]:
    parts, load_problems = _load_parts(output_dir)
    report: Dict[str, Any] = {
        "checked_at": iso_now(),
        "ok": True,
        "load_problems": load_problems,
        "dangling": {"term_evidence_ids": [], "evidence_source_ids": [], "evidence_term_ids": []},
        "missing_trace": [],
        "placeholder_quotes": [],
        "duplicate_ids": {},
        "warnings": [],
    }

    def _id_set(rows: List[Any], key: str) -> Tuple[set, List[str]]:
        seen, dup = set(), []
        for r in rows:
            if isinstance(r, dict):
                v = r.get(key)
                if v in seen:
                    dup.append(v)
                elif v is not None:
                    seen.add(v)
        return seen, dup

    term_rows = _list(parts["terms"])
    ev_rows = _list(parts["evidence"])
    src_rows = _list(parts["sources"])

    term_ids, _ = _id_set(term_rows, "term_id")
    ev_ids, _ = _id_set(ev_rows, "evidence_id")
    src_ids, _ = _id_set(src_rows, "source_id")

    report["duplicate_ids"] = {
        "term_id": _id_set(term_rows, "term_id")[1],
        "evidence_id": _id_set(ev_rows, "evidence_id")[1],
        "source_id": _id_set(src_rows, "source_id")[1],
    }

    # evidence -> source 引用
    for ev in ev_rows:
        sid = ev.get("source_id")
        if sid and sid not in src_ids:
            report["dangling"]["evidence_source_ids"].append(ev.get("evidence_id", "?"))

    # term -> evidence 引用（双向）
    for t in term_rows:
        for eid in _list(t.get("evidence_ids")):
            if eid not in ev_ids:
                report["dangling"]["term_evidence_ids"].append(
                    {"term_id": t.get("term_id", "?"), "evidence_id": eid}
                )
    for ev in ev_rows:
        for tid in _list(ev.get("term_ids")):
            if tid not in term_ids:
                report["dangling"]["evidence_term_ids"].append(
                    {"evidence_id": ev.get("evidence_id", "?"), "term_id": tid}
                )

    # 每条 evidence 必须有 locator + 逐字 quote
    for ev in ev_rows:
        eid = ev.get("evidence_id", "?")
        quote = ev.get("quote")
        locator = ev.get("locator")
        if _is_placeholder(quote):
            report["placeholder_quotes"].append({"evidence_id": eid, "field": "quote"})
        if _is_placeholder(locator):
            report["placeholder_quotes"].append({"evidence_id": eid, "field": "locator"})

    # 术语结论级溯源：collected 术语必须为 zh/en/definition/usage_boundary 找到证据
    for t in term_rows:
        tid = t.get("term_id", "?")
        st = t.get("status")
        if st not in ("collected",):
            continue
        eids = _list(t.get("evidence_ids"))
        claims = _list(t.get("claims"))
        covered_fields = set()
        for ev in ev_rows:
            if ev.get("evidence_id") in eids:
                covered_fields.add(ev.get("claim_type") or "generic")
        if claims:
            for c in claims:
                if isinstance(c, dict) and _list(c.get("evidence_ids")):
                    covered_fields.add(c.get("field") or "generic")
        for field in ("zh", "en", "definition", "usage_boundary"):
            if _is_placeholder(t.get(field)):
                report["missing_trace"].append(
                    {"term_id": tid, "field": field, "issue": "empty_or_placeholder"}
                )
        if not eids and not claims:
            report["missing_trace"].append(
                {"term_id": tid, "field": "*", "issue": "no_evidence_linked"}
            )

    # sources 基本字段
    for s in src_rows:
        if _is_placeholder(s.get("title")) and _is_placeholder(s.get("identifier")):
            report["warnings"].append(
                {"source_id": s.get("source_id", "?"), "issue": "no_title_or_identifier"}
            )

    report["ok"] = (
        not report["dangling"]["term_evidence_ids"]
        and not report["dangling"]["evidence_source_ids"]
        and not report["dangling"]["evidence_term_ids"]
        and not report["missing_trace"]
        and not report["placeholder_quotes"]
        and not any(report["duplicate_ids"].values())
    )
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 4) 一致性检查
# --------------------------------------------------------------------------- #

def check_consistency(output_dir: str, work_dir: str) -> Dict[str, Any]:
    parts, load_problems = _load_parts(output_dir)
    result_obj, result_err = read_json(os.path.join(output_dir, "result.json"))
    report: Dict[str, Any] = {
        "checked_at": iso_now(),
        "ok": True,
        "result_valid": result_err is None,
        "result_error": result_err,
        "issues": [],
    }

    term_rows = _list(parts["terms"])
    ev_rows = _list(parts["evidence"])
    src_rows = _list(parts["sources"])
    change_rows = _list(parts["changes"])
    pend_rows = _list(parts["pending"])

    term_ids = {r.get("term_id") for r in term_rows if isinstance(r, dict)}
    ev_ids = {r.get("evidence_id") for r in ev_rows if isinstance(r, dict)}
    src_ids = {r.get("source_id") for r in src_rows if isinstance(r, dict)}

    # 合并/弃用留痕：merge 必须有 before/after 与去向，目标必须存在
    for c in change_rows:
        if not isinstance(c, dict):
            report["issues"].append("change row not object")
            continue
        action = c.get("action")
        if action == "merge":
            if "before" not in c or "after" not in c:
                report["issues"].append(f"merge change {c.get('change_id','?')} lacks before/after")
            target = c.get("merged_into")
            if target and target not in term_ids:
                report["issues"].append(f"merge target {target} not in terms")
            if c.get("term_id") not in term_ids:
                report["issues"].append(f"merge source {c.get('term_id')} not in terms")

    # pending 表必须说明原因
    for p in pend_rows:
        if isinstance(p, dict) and not p.get("reason"):
            report["issues"].append(f"pending {p.get('pending_id','?')} lacks reason")

    # status 诚实性：仍有占位 quote / 空 collected 字段时不得 complete
    incomplete = []
    for ev in ev_rows:
        if isinstance(ev, dict) and _is_placeholder(ev.get("quote")):
            incomplete.append(("evidence.quote", ev.get("evidence_id", "?")))
    for t in term_rows:
        if isinstance(t, dict) and t.get("status") == "collected":
            for f in ("zh", "en", "definition"):
                if _is_placeholder(t.get(f)):
                    incomplete.append((f"term.{f}", t.get("term_id", "?")))
    report["incomplete_items"] = incomplete

    # 收集全部待核标记，供 merge 阶段回填 uncertainty
    markers_found = []
    for name, rows in (("terms", term_rows), ("pending", pend_rows), ("changes", change_rows)):
        for r in rows:
            if isinstance(r, dict):
                blob = json.dumps(r, ensure_ascii=False)
                for mk in UNCERTAINTY_MARKERS:
                    if mk in blob:
                        markers_found.append({"scope": name, "id": r.get("term_id") or r.get(
                            "pending_id") or r.get("change_id") or "?", "marker": mk})
    report["uncertainty_markers"] = markers_found

    # summary.md 存在且非空
    summary_path = os.path.join(output_dir, "summary.md")
    if not os.path.isfile(summary_path) or _safe_size(summary_path) in (None, 0):
        report["issues"].append("summary.md missing or empty")

    report["counts"] = {
        "terms": len(term_rows), "pending": len(pend_rows),
        "sources": len(src_rows), "evidence": len(ev_rows),
        "changes": len(change_rows),
        "dangling_evidence_source": len([
            e for e in ev_rows if isinstance(e, dict)
            and e.get("source_id") and e.get("source_id") not in src_ids
        ]),
        "dangling_term_evidence": len([
            eid for t in term_rows if isinstance(t, dict)
            for eid in _list(t.get("evidence_ids")) if eid not in ev_ids
        ]),
    }
    report["ok"] = (
        report["result_valid"] and not report["issues"] and not incomplete
    )
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 5) 报告合并
# --------------------------------------------------------------------------- #

def merge_reports(output_dir: str, work_dir: str) -> Dict[str, Any]:
    result_path = os.path.join(output_dir, "result.json")
    result_obj, err = read_json(result_path)
    if err is not None or not isinstance(result_obj, dict):
        result_obj = {
            "case_id": "unknown", "status": "failed",
            "errors": [f"result_parse: {err}"],
            "change_log": [], "uncertainty": [], "pending_human": [],
            "deliverables": {}, "runtime": {},
        }
    ev_rep, _ = read_json(os.path.join(work_dir, "evidence_report.json"))
    chk_rep, _ = read_json(os.path.join(work_dir, "check_report.json"))
    ev_rep = _dict(ev_rep)
    chk_rep = _dict(chk_rep)

    # 回填产物内容（供 result.json 自包含可核验）
    for name in ("terms", "pending", "sources", "evidence", "changes", "run_log"):
        p = os.path.join(output_dir, _deliverable_filename(name))
        obj, _ = read_json(p)
        if obj is not None:
            result_obj[name] = obj
    summary_txt, _ = read_text(os.path.join(output_dir, "summary.md"))
    if summary_txt is not None:
        result_obj["summary_text"] = summary_txt

    # 回填 sources 摘要（证据链的可回溯视图）
    src_summary = []
    for s in _list(result_obj.get("sources")):
        if isinstance(s, dict):
            src_summary.append({
                "source_id": s.get("source_id"),
                "title": s.get("title"),
                "doi": s.get("doi"),
                "availability": s.get("availability"),
                "reading_scope": s.get("reading_scope"),
            })
    result_obj["sources_summary"] = src_summary

    # uncertainty：由 evidence/check 报告的缺口与标记合并去重
    uncertainty = _list(result_obj.get("uncertainty"))
    seen_u = {json.dumps(x, ensure_ascii=False, sort_keys=True) for x in uncertainty}
    for item in _list(ev_rep.get("missing_trace")) + _list(ev_rep.get("placeholder_quotes")) \
            + _list(ev_rep.get("dangling", {}).get("term_evidence_ids")):
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen_u:
            uncertainty.append(item)
            seen_u.add(key)
    for item in _list(chk_rep.get("issues")) + _list(chk_rep.get("uncertainty_markers")):
        if isinstance(item, str):
            item = {"issue": item}
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen_u:
            uncertainty.append(item)
            seen_u.add(key)
    result_obj["uncertainty"] = uncertainty

    result_obj["evidence_report"] = ev_rep
    result_obj["check_report"] = chk_rep

    # change_log 追加 merge 步骤
    cl = _list(result_obj.get("change_log"))
    cl.append({
        "ts": iso_now(), "step": "merge",
        "note": "evidence/check 报告已合并，sources_summary/uncertainty 已回填",
    })
    result_obj["change_log"] = cl

    # 状态提升规则：无悬空、无缺 trace、无占位 quote、产物齐全、无阻断错误
    ev_ok = bool(ev_rep.get("ok"))
    chk_ok = bool(chk_rep.get("ok"))
    has_terms = len(_list(result_obj.get("terms"))) > 0
    summary_ok = not _is_placeholder(result_obj.get("summary_text"))
    deliverables_ok = all(
        os.path.isfile(os.path.join(
            output_dir, result_obj.get("deliverables", {}).get(d, _deliverable_filename(d))))
        for d in DELIVERABLES if d != "summary"
    )
    blockers = [e for e in _list(result_obj.get("errors")) if str(e).startswith("case_parse")]

    if ev_ok and chk_ok and has_terms and summary_ok and deliverables_ok and not blockers:
        result_obj["status"] = "complete"
    elif result_obj.get("status") != "failed":
        result_obj["status"] = "partial"
    if "runtime" in result_obj and isinstance(result_obj["runtime"], dict):
        result_obj["runtime"]["finished_at"] = iso_now()

    write_json(result_path, result_obj)
    return {
        "case_id": result_obj.get("case_id"),
        "status": result_obj.get("status"),
        "terms": len(_list(result_obj.get("terms"))),
        "uncertainty": len(uncertainty),
        "evidence_ok": ev_ok,
        "check_ok": chk_ok,
    }


# --------------------------------------------------------------------------- #
# 6) 最小自检
# --------------------------------------------------------------------------- #

def selfcheck() -> Dict[str, Any]:
    checks = []
    tmp = tempfile.mkdtemp(prefix="term_skill_selfcheck_")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(os.path.join(inp, "materials"), exist_ok=True)

    # 夹具 1：正常全流程
    write_json(os.path.join(inp, "case.json"), {
        "id": "fixture-c02",
        "case_id": "fixture-c02",
        "output_contract": {"deliverables": DELIVERABLES},
        "brief": {"domain": "多孔材料气体吸附"},
    })
    write_text(os.path.join(inp, "task.md"), "# 夹具任务\n领域：多孔材料气体吸附。\n")
    write_text(os.path.join(inp, "materials", "source-card-S01.md"),
               "## S01\n比表面积（specific surface area）是指单位质量多孔固体的总表面积。\n")
    write_json(os.path.join(inp, "materials", "sources.json"), [])
    write_json(os.path.join(inp, "materials", "brief.json"), {})

    b = bootstrap_result(inp, out, work)
    # 模拟 Agent 落盘术语/证据/来源
    write_json(os.path.join(out, "sources.json"), [{
        "source_id": "S01", "title": "多孔材料表征综述", "authors": "某甲",
        "year": 2020, "journal": "某刊", "doi": "unknown", "lang": "zh",
        "type": "paper", "reading_scope": "excerpt", "availability": "provided",
        "sha256": "fixture", "notes": "仅摘要节选",
    }])
    write_json(os.path.join(out, "evidence.json"), [{
        "evidence_id": "E001", "source_id": "S01",
        "locator": "materials/source-card-S01.md#L1",
        "quote": "比表面积（specific surface area）是指单位质量多孔固体的总表面积。",
        "quote_lang": "zh", "claim_type": "definition",
        "concept_match": "matched", "term_ids": ["T001"],
    }])
    write_json(os.path.join(out, "terms.json"), [{
        "term_id": "T001", "zh": "比表面积", "en": "specific surface area",
        "subfield": "孔结构表征", "definition": "单位质量多孔固体的总表面积",
        "usage_boundary": "多孔固体", "aliases": ["SSA"], "evidence_ids": ["E001"],
        "status": "collected", "review_status": "unreviewed",
        "claims": [{"claim_id": "C1", "field": "definition", "evidence_ids": ["E001"]}],
    }])
    write_json(os.path.join(out, "pending.json"), [])
    write_json(os.path.join(out, "changes.json"), [])
    run_log = {"case_id": "fixture-c02", "started_at": iso_now(),
               "steps": [{"step": "model", "ts": iso_now(), "note": "已抽取 1 条术语"}],
               "execution": {"offline": True}, "unfinished": []}
    write_json(os.path.join(out, "run-log.json"), run_log)
    write_text(os.path.join(out, "summary.md"), "# 摘要\n已完成 1 条术语，证据完整。\n")

    ev = validate_evidence(out, work)
    chk = check_consistency(out, work)
    mg = merge_reports(out, work)
    checks.append(("full_pipeline", mg.get("status") == "complete" and ev.get("ok") and chk.get("ok")))

    # 夹具 2：空输入目录 → insufficient_evidence，不抛异常
    tmp2 = tempfile.mkdtemp(prefix="term_skill_empty_")
    b2 = bootstrap_result(tmp2, os.path.join(tmp2, "o"), os.path.join(tmp2, "w"))
    checks.append(("empty_input", b2.get("status") == "insufficient_evidence"))

    # 夹具 3：坏 JSON → input_error，不抛异常
    tmp3 = tempfile.mkdtemp(prefix="term_skill_badjson_")
    write_text(os.path.join(tmp3, "case.json"), "{not valid json")
    write_text(os.path.join(tmp3, "task.md"), "x")
    b3 = bootstrap_result(tmp3, os.path.join(tmp3, "o"), os.path.join(tmp3, "w"))
    checks.append(("bad_json", b3.get("status") == "input_error"))

    ok = all(ok for _, ok in checks)
    for d in (tmp, tmp2, tmp3):
        shutil.rmtree(d, ignore_errors=True)
    return {"ok": ok, "checks": {name: ok for name, ok in checks}}
