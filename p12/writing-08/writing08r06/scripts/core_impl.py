#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（纯 Python 标准库）。

被 scripts/main.py 与 scripts/selftest.py 复用。本模块只做"骨架、校验、合并、自检"，
不生成科研内容；术语抽取、概念核对、表述规范由运行 Skill 的 Agent 依据 SKILL.md 完成。

职责：
  1. 输入发现：扫描 /input，识别 case.json / task.md / 各类材料与来源卡；
  2. 容错读取：utf-8-sig → utf-8 → gb18030 → latin-1 回退，坏 JSON / 坏编码不崩溃；
  3. 骨架落盘：先写合法 result.json（status=partial）+ 中间表示
     plan.json / merge_model.json / material_manifest.json；
  4. 证据校验（evidence）：术语 → 证据 → 来源的 locator + 逐字 quote 闭环；
  5. 契约检查（check）：7 类产物齐备、ID 稳定唯一、关联无悬空；
  6. 报告合并（merge）：回填 sources / uncertainty / pending_human / change_log；
  7. 自检（selfcheck）：最小夹具全流程 + 空输入 + 坏 JSON 三类退化验证。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# 常量与契约
# --------------------------------------------------------------------------- #

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单材料 2MB 上限，超限跳过并记录

# 术语库题目的默认 output_contract：键 = result.json 顶层字段，值 = 落盘文件名。
# 注意：result.json 中 "sources" 保留给"证据溯源表"附加字段，来源库以
# "sources_library" 命名，磁盘文件仍按题面命名为 sources.json。
CONTRACT_FILES: Dict[str, str] = {
    "terms": "terms.json",
    "pending": "pending.json",
    "sources_library": "sources.json",
    "evidence": "evidence.json",
    "changes": "changes.json",
    "run_log": "run-log.json",
    "summary": "summary.md",
}
DEFAULT_CONTRACT_FIELDS = list(CONTRACT_FILES.keys())

VALID_STATUS = {
    "complete",
    "partial",
    "insufficient_evidence",
    "input_error",
    "failed",
}
VALID_READ_STATUS = {"read", "unread", "access_failed", "missing", "concept_mismatch"}

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #


def now_iso() -> str:
    """返回带时区偏移的 ISO 时间戳（本地时区）。"""
    tz = time.strftime("%z")
    return time.strftime("%Y-%m-%dT%H:%M:%S") + (tz[:3] + ":" + tz[3:] if len(tz) == 5 else tz)


def _decode_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def read_text(path: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """容错读取文本，返回 (text, error)。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return None, {"path": path, "error": "not_found"}
    except OSError as e:
        return None, {"path": path, "error": "read_error", "detail": str(e)}
    if len(raw) > MAX_FILE_BYTES:
        return None, {"path": path, "error": "too_large", "size": len(raw)}
    return _decode_bytes(raw), None


def read_json(path: str) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    """容错读取 JSON，返回 (data, error)；坏 JSON 返回 None + error，不抛异常。"""
    text, err = read_text(path)
    if err is not None:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, {"path": path, "error": "bad_json", "detail": str(e)}


def write_json(path: str, data: Any) -> None:
    """写 UTF-8 JSON（ensure_ascii=False，缩进 2）。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def sha256_file(path: str) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _classify(rel: str) -> str:
    name = os.path.basename(rel).lower()
    if name in ("case.json", "input.json"):
        return "task"
    if name == "task.md":
        return "task"
    if name == "existing-library.json":
        return "library"
    if name in ("existing-evidence.json", "evidence.json"):
        return "evidence"
    if name == "sources.json":
        return "sources"
    if name == "provenance.json":
        return "provenance"
    if name == "change-requests.json":
        return "change_requests"
    if name == "brief.json":
        return "brief"
    if "source-card" in rel.replace("\\", "/"):
        return "source_card"
    if name.endswith((".md", ".txt")):
        return "note"
    if name.endswith(".pdf"):
        return "pdf"
    return "other"


# --------------------------------------------------------------------------- #
# 输入发现与骨架
# --------------------------------------------------------------------------- #


def discover_input(input_dir: str) -> Dict[str, Any]:
    """递归扫描输入目录，生成材料清单（含大小与 SHA-256）。"""
    manifest: Dict[str, Any] = {
        "input_dir": input_dir,
        "files": [],
        "errors": [],
        "summary": {"total": 0, "by_kind": {}},
    }
    if not os.path.isdir(input_dir):
        manifest["errors"].append({"path": input_dir, "error": "input_dir_missing"})
        return manifest
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            p = os.path.join(root, name)
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            try:
                size = os.path.getsize(p)
            except OSError as e:
                manifest["errors"].append({"path": rel, "error": "stat_failed", "detail": str(e)})
                continue
            entry = {
                "path": rel,
                "size": size,
                "kind": _classify(rel),
                "sha256": sha256_file(p) if size <= MAX_FILE_BYTES else None,
                "skipped": size > MAX_FILE_BYTES,
            }
            manifest["files"].append(entry)
            manifest["summary"]["total"] += 1
            kind = entry["kind"]
            manifest["summary"]["by_kind"][kind] = manifest["summary"]["by_kind"].get(kind, 0) + 1
            if entry["skipped"]:
                manifest["errors"].append({"path": rel, "error": "too_large", "size": size})
    return manifest


def _read_case(input_dir: str) -> Tuple[Optional[Dict[str, Any]], str, Optional[Dict[str, Any]]]:
    """读取 case.json / input.json，返回 (case_dict, case_id, error)。"""
    for name in ("case.json", "input.json"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            data, err = read_json(p)
            if err is not None:
                return None, os.path.splitext(name)[0], err
            if isinstance(data, dict):
                case_id = data.get("id") or data.get("case_id") or os.path.splitext(name)[0]
                return data, str(case_id), None
    # 无 case.json：从文件名或目录名降级推断 case_id
    fallback = os.path.basename(os.path.abspath(input_dir)) or "unknown"
    return None, fallback, {"path": os.path.join(input_dir, "case.json"), "error": "not_found"}


def _infer_mode(manifest: Dict[str, Any]) -> str:
    kinds = {f["path"].lower() for f in manifest.get("files", [])}
    names = {os.path.basename(k) for k in kinds}
    if "change-requests.json" in names or ("existing-library.json" in names and "brief.json" not in names):
        return "maintain"
    if "brief.json" in names:
        return "build"
    if "existing-library.json" in names:
        return "audit"
    return "build"


def _contract_fields(case: Optional[Dict[str, Any]]) -> List[str]:
    """优先取 case.json 的 output_contract，缺省用术语库默认契约。"""
    if isinstance(case, dict):
        oc = case.get("output_contract") or case.get("outputContract")
        if isinstance(oc, list) and oc:
            return [str(x) for x in oc]
        if isinstance(oc, dict):
            return [str(k) for k in oc.keys()]
    return list(DEFAULT_CONTRACT_FIELDS)


def _contract_skeleton(fields: List[str]) -> Dict[str, Any]:
    skel: Dict[str, Any] = {}
    for f in fields:
        skel[f] = {
            "file": CONTRACT_FILES.get(f, f + ".json"),
            "entries": None,
            "status": "missing",
        }
    return skel


def bootstrap(input_dir: str, output_dir: str, work_dir: str) -> Dict[str, Any]:
    """Step 0：落盘 result.json 骨架 + 三个中间表示，供后续增量改进。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    manifest = discover_input(input_dir)
    case, case_id, case_err = _read_case(input_dir)
    fields = _contract_fields(case)
    mode = _infer_mode(manifest)

    errors: List[Dict[str, Any]] = list(manifest["errors"])
    if case_err is not None:
        errors.append(case_err)

    # 空输入 / 坏 JSON 的诚实降级
    if not manifest["files"]:
        status = "insufficient_evidence"
    elif case is None and case_err is not None and case_err.get("error") == "bad_json":
        status = "input_error"
    else:
        status = "partial"

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        **_contract_skeleton(fields),
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [
            {"ts": now_iso(), "step": "init", "note": "落盘 result.json 骨架（partial），建立中间表示"},
        ],
        "errors": errors,
        "degradations": [],
    }

    plan = {
        "case_id": case_id,
        "mode": mode,
        "domain": (case or {}).get("domain") if isinstance(case, dict) else None,
        "quantity_target": (case or {}).get("quantity_target") if isinstance(case, dict) else None,
        "concepts": [],
        "merge_groups": [],
        "unresolved": [],
        "created_at": now_iso(),
    }
    merge_model = {
        "case_id": case_id,
        "groups": [],
        "note": "归并决策模型：canonical_id 为保留条目，merged_ids 为并入项，逐条给依据",
        "created_at": now_iso(),
    }

    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "material_manifest.json"), manifest)
    write_json(os.path.join(work_dir, "plan.json"), plan)
    write_json(os.path.join(work_dir, "merge_model.json"), merge_model)
    # run-log.json 骨架（题面要求 7 类产物之一，先落空骨架）
    write_json(os.path.join(output_dir, "run-log.json"), {
        "case_id": case_id,
        "started_at": now_iso(),
        "ended_at": None,
        "steps": [
            {"ts": now_iso(), "step": "init", "note": "建立运行骨架"},
        ],
        "tools_used": [],
        "conditions": {"input_dir": input_dir, "output_dir": output_dir, "work_dir": work_dir},
        "unfinished": [],
    })
    return result


# --------------------------------------------------------------------------- #
# 证据溯源校验（evidence）
# --------------------------------------------------------------------------- #


def _list_or_empty(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    return []


def _dict_or_empty(data: Any) -> Dict[str, Any]:
    return data if isinstance(data, dict) else {}


def validate_evidence(output_dir: str, work_dir: str) -> Dict[str, Any]:
    """校验术语→证据→来源闭环：locator + 逐字 quote，无悬空、无重复 ID。"""
    terms, _ = read_json(os.path.join(output_dir, "terms.json"))
    evidence, _ = read_json(os.path.join(output_dir, "evidence.json"))
    sources_lib, _ = read_json(os.path.join(output_dir, "sources.json"))

    terms = _list_or_empty(terms)
    evidence = _list_or_empty(evidence)
    sources_lib = _list_or_empty(sources_lib)

    report: Dict[str, Any] = {
        "ok": False,
        "counts": {"terms": len(terms), "evidence": len(evidence), "sources": len(sources_lib)},
        "issues": [],
        "warnings": [],
        "dangling_refs": [],
        "orphan_evidence": [],
        "duplicate_ids": {},
        "trace": [],
    }

    term_ids = [t.get("id") for t in terms]
    ev_ids = [e.get("id") for e in evidence]
    src_ids = [s.get("id") for s in sources_lib]
    ev_index = {e.get("id"): e for e in evidence if e.get("id")}

    def _dup(seq: List[Any]) -> Dict[str, int]:
        seen: Dict[str, int] = {}
        for x in seq:
            if x is None:
                continue
            seen[str(x)] = seen.get(str(x), 0) + 1
        return {k: v for k, v in seen.items() if v > 1}

    dup_terms = _dup(term_ids)
    dup_ev = _dup(ev_ids)
    dup_src = _dup(src_ids)
    if dup_terms:
        report["duplicate_ids"]["terms"] = dup_terms
        report["issues"].append({"type": "duplicate_id", "where": "terms", "detail": dup_terms})
    if dup_ev:
        report["duplicate_ids"]["evidence"] = dup_ev
        report["issues"].append({"type": "duplicate_id", "where": "evidence", "detail": dup_ev})
    if dup_src:
        report["duplicate_ids"]["sources"] = dup_src
        report["issues"].append({"type": "duplicate_id", "where": "sources", "detail": dup_src})

    referenced_ev = set()
    for t in terms:
        tid = t.get("id")
        if t.get("status") == "pending":
            continue  # 待补证条目允许暂无证据
        eids = t.get("evidence_ids") or []
        if not eids:
            report["issues"].append({"type": "missing_evidence", "term_id": tid,
                                     "detail": "collected 条目缺少 evidence_ids"})
            continue
        for eid in eids:
            if eid not in ev_index:
                report["dangling_refs"].append({"term_id": tid, "evidence_id": eid})
                report["issues"].append({"type": "dangling_evidence_ref", "term_id": tid,
                                         "evidence_id": eid})
            else:
                referenced_ev.add(eid)

    for e in evidence:
        eid = e.get("id")
        problems = []
        if not (e.get("locator") and str(e.get("locator")).strip()):
            problems.append("missing_locator")
        quote = e.get("quote")
        if not (quote and str(quote).strip()):
            problems.append("missing_quote")
        src = e.get("source_id")
        if not src or src not in src_ids:
            problems.append("dangling_source_ref")
        if problems:
            report["issues"].append({"type": "evidence_incomplete", "evidence_id": eid,
                                     "problems": problems})
        if e.get("read_status") not in VALID_READ_STATUS:
            report["warnings"].append({"type": "invalid_read_status", "evidence_id": eid,
                                       "value": e.get("read_status")})

    for e in evidence:
        eid = e.get("id")
        if eid and eid not in referenced_ev:
            report["orphan_evidence"].append(eid)
            report["warnings"].append({"type": "orphan_evidence", "evidence_id": eid,
                                       "detail": "证据未被任何术语引用"})

    # 生成证据溯源表，供 merge 回填 result.json["sources"]
    for t in terms:
        for eid in (t.get("evidence_ids") or []):
            e = ev_index.get(eid)
            if e is None:
                continue
            report["trace"].append({
                "term_id": t.get("id"),
                "evidence_id": eid,
                "source_id": e.get("source_id"),
                "locator": e.get("locator"),
                "quote": e.get("quote"),
                "read_status": e.get("read_status"),
            })

    report["ok"] = len(report["issues"]) == 0
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 输出契约检查（check）
# --------------------------------------------------------------------------- #


def _count_entries(path: str, is_json: bool = True) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    if not os.path.isfile(path):
        return None, {"path": path, "error": "missing_file"}
    if not is_json:
        text, err = read_text(path)
        if err is not None:
            return None, err
        return (len(text.strip().splitlines()) if text else 0), None
    data, err = read_json(path)
    if err is not None:
        return None, err
    if isinstance(data, list):
        return len(data), None
    if isinstance(data, dict):
        return 1, None
    return None, None


def check_consistency(output_dir: str, work_dir: str,
                      result_path: Optional[str] = None) -> Dict[str, Any]:
    """检查 7 类产物齐备、JSON 合法、ID 稳定唯一、变更与待补证字段完整。"""
    report: Dict[str, Any] = {
        "ok": False,
        "issues": [],
        "warnings": [],
        "missing_files": [],
        "counts": {},
        "bad_files": [],
    }

    for field, fname in CONTRACT_FILES.items():
        path = os.path.join(output_dir, fname)
        is_json = fname.endswith(".json")
        n, err = _count_entries(path, is_json)
        report["counts"][field] = {"file": fname, "entries": n, "error": err}
        if err is not None:
            if err.get("error") == "missing_file":
                report["missing_files"].append(fname)
                report["issues"].append({"type": "missing_deliverable", "file": fname})
            else:
                report["bad_files"].append(fname)
                report["issues"].append({"type": "bad_file", "file": fname,
                                         "detail": err.get("error")})

    # 术语表 / 待补证表 / 证据 / 来源 / 变更的字段级校验
    terms, _ = read_json(os.path.join(output_dir, "terms.json"))
    pending, _ = read_json(os.path.join(output_dir, "pending.json"))
    changes, _ = read_json(os.path.join(output_dir, "changes.json"))
    run_log, _ = read_json(os.path.join(output_dir, "run-log.json"))

    for t in _list_or_empty(terms):
        tid = t.get("id")
        for req in ("zh", "en", "definition", "usage_boundary", "status"):
            if not (t.get(req) and str(t.get(req)).strip()):
                report["issues"].append({"type": "term_missing_field", "term_id": tid, "field": req})

    for p in _list_or_empty(pending):
        if not (p.get("reason") and str(p.get("reason")).strip()):
            report["issues"].append({"type": "pending_missing_reason", "pending_id": p.get("id")})

    for c in _list_or_empty(changes):
        cid = c.get("id")
        if "before" not in c or "after" not in c:
            report["issues"].append({"type": "change_missing_before_after", "change_id": cid})
        if not (c.get("reason") and str(c.get("reason")).strip()):
            report["issues"].append({"type": "change_missing_reason", "change_id": cid})

    steps = _dict_or_empty(run_log).get("steps")
    if not isinstance(steps, list) or not steps:
        report["issues"].append({"type": "run_log_missing_steps", "detail": "run-log.json 需记录执行步骤"})

    report["ok"] = len(report["issues"]) == 0
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# 报告合并（merge）
# --------------------------------------------------------------------------- #


def merge_reports(result_path: str, work_dir: str) -> Dict[str, Any]:
    """把 evidence/check 报告合并回 result.json，并诚实判定 status。"""
    result, rerr = read_json(result_path)
    if rerr is not None or not isinstance(result, dict):
        result = {"case_id": os.path.basename(result_path), "status": "failed", "errors": [rerr]}
    ev_rep, _ = read_json(os.path.join(work_dir, "evidence_report.json"))
    chk_rep, _ = read_json(os.path.join(work_dir, "check_report.json"))
    ev_rep = _dict_or_empty(ev_rep)
    chk_rep = _dict_or_empty(chk_rep)

    output_dir = os.path.dirname(os.path.abspath(result_path))
    result["sources"] = ev_rep.get("trace", [])

    uncertainty: List[Dict[str, Any]] = []
    for it in ev_rep.get("issues", []) + chk_rep.get("issues", []):
        uncertainty.append({"id": "U" + str(len(uncertainty) + 1).zfill(3),
                            "type": it.get("type"), "detail": it,
                            "status": "open"})
    result["uncertainty"] = uncertainty
    result["pending_human"] = [
        {"id": "P" + str(i + 1).zfill(3), "type": it.get("type"), "detail": it}
        for i, it in enumerate(ev_rep.get("issues", []) + chk_rep.get("issues", []))
    ]

    # 回填各产物条目数
    for field, fname in CONTRACT_FILES.items():
        if field not in result:
            continue
        info = chk_rep.get("counts", {}).get(field, {})
        result[field] = {
            "file": fname,
            "entries": info.get("entries"),
            "status": "ok" if info.get("error") is None else "missing",
        }

    # 状态判定
    if result.get("errors") and any(e.get("error") in ("bad_json", "input_dir_missing")
                                    for e in result.get("errors", [])):
        status = "input_error"
    elif not ev_rep.get("counts", {}).get("terms") and not ev_rep.get("counts", {}).get("evidence"):
        status = "insufficient_evidence"
    elif ev_rep.get("ok") and chk_rep.get("ok"):
        status = "complete"
    else:
        status = "partial"
    result["status"] = status

    log = result.setdefault("change_log", [])
    log.append({"ts": now_iso(), "step": "merge",
                "note": "合并 evidence/check 报告，status 判定为 %s" % status})

    write_json(result_path, result)
    return result


# --------------------------------------------------------------------------- #
# 自检（selfcheck）
# --------------------------------------------------------------------------- #


def _fixture_case(include_case: bool = True, bad_json: bool = False) -> str:
    """在临时目录构造最小夹具，返回其根路径。"""
    root = tempfile.mkdtemp(prefix="term_skill_selfcheck_")
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    wrk = os.path.join(root, "work")
    os.makedirs(inp)
    if include_case:
        if bad_json:
            with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
                f.write("{not valid json")
        else:
            write_json(os.path.join(inp, "case.json"), {
                "id": "C02", "domain": "多孔材料气体吸附", "quantity_target": 6,
                "output_contract": DEFAULT_CONTRACT_FIELDS,
            })
        write_text(os.path.join(inp, "task.md"), "# 术语库建表任务\n离线材料，禁止联网。\n")
        write_json(os.path.join(inp, "brief.json"), {
            "domain": "多孔材料气体吸附", "concepts": ["比表面积", "孔容", "孔径分布"],
        })
    return root


def _fixture_outputs(out: str) -> None:
    write_json(os.path.join(out, "terms.json"), [
        {"id": "T01", "zh": "比表面积", "en": "specific surface area",
         "subfield": "气体吸附", "definition": "单位质量样品的总表面积",
         "usage_boundary": "多用于 BET 法", "aliases": ["SSA"],
         "evidence_ids": ["E01"], "status": "collected", "review_status": "confirmed"},
    ])
    write_json(os.path.join(out, "pending.json"), [
        {"id": "P01", "zh": "微孔孔容", "en": "micropore volume",
         "reason": "材料间口径冲突", "evidence_ids": [], "status": "pending",
         "action": "补证后再收录"},
    ])
    write_json(os.path.join(out, "sources.json"), [
        {"id": "S01", "title": "示例文献", "authors": "Zhang", "year": 2024,
         "language": "zh", "doi": None, "kind": "paper"},
    ])
    write_json(os.path.join(out, "evidence.json"), [
        {"id": "E01", "source_id": "S01", "term_ids": ["T01"],
         "locator": "source-cards/S01.md#L3", "quote": "比表面积指单位质量样品所具有的总表面积。",
         "context": "BET 法定义", "read_status": "read", "read_range": "摘要与第 2 节"},
    ])
    write_json(os.path.join(out, "changes.json"), [
        {"id": "CH01", "term_id": "T01", "field": "en", "before": "SSA", "after": "specific surface area",
         "reason": "规范表达", "request_ref": "CR01", "ts": now_iso()},
    ])
    write_json(os.path.join(out, "run-log.json"), {
        "case_id": "C02", "started_at": now_iso(), "ended_at": now_iso(),
        "steps": [{"ts": now_iso(), "step": "init", "note": "x"}],
        "tools_used": ["scripts/main.py"], "conditions": {}, "unfinished": [],
    })
    write_text(os.path.join(out, "summary.md"),
               "# 建表摘要\n\ncase_id: C02\n- 收录 1 条，待补证 1 条。\n")


def selfcheck() -> Dict[str, Any]:
    """最小夹具全流程 + 空输入 + 坏 JSON 三类退化验证。"""
    checks: List[Dict[str, Any]] = []

    def run(include_case: bool, bad_json: bool) -> Dict[str, Any]:
        root = _fixture_case(include_case, bad_json)
        inp = os.path.join(root, "input")
        out = os.path.join(root, "output")
        wrk = os.path.join(root, "work")
        res = bootstrap(inp, out, wrk)
        if res.get("status") in ("complete", "partial"):
            _fixture_outputs(out)
            validate_evidence(out, wrk)
            check_consistency(out, wrk)
            final = merge_reports(os.path.join(out, "result.json"), wrk)
        else:
            final = res
        return {"status": final.get("status"), "case_id": final.get("case_id")}

    # 1) 正常夹具 → complete
    ok_case = run(True, False)
    checks.append({"name": "normal_fixture", "expected": "complete", "got": ok_case.get("status")})

    # 2) 空输入 → insufficient_evidence
    empty_case = run(False, False)
    checks.append({"name": "empty_input", "expected": "insufficient_evidence",
                   "got": empty_case.get("status")})

    # 3) 坏 JSON → input_error
    bad_case = run(True, True)
    checks.append({"name": "bad_json", "expected": "input_error", "got": bad_case.get("status")})

    all_ok = all(c.get("expected") == c.get("got") for c in checks)
    return {"ok": all_ok, "checks": checks}
