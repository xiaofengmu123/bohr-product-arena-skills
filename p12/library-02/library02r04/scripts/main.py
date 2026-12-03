#!/usr/bin/env python3
"""main.py — sci-library-organizer 编排入口（仅标准库）。

承诺：
  1. 启动后立即写 /app/output/result.json 的 partial 骨架（前 3 分钟硬要求），
     之后只做增量改进；任何中断都至少留下一份合法 JSON。
  2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写回滚清单。
  3. 绝不编造元数据：缺证据写 not_reported，进入 limitations/pending_human。

用法:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,year] [--apply]

依赖 scripts/core_impl.py（同目录，仅标准库）。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

import core_impl as ci

__version__ = "1.1.0"

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}
EXTRAS = ("status", "sources", "uncertainty", "limitations", "pending_human",
          "change_log", "errors", "degradations", "runtime")
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")


# --------------------------------------------------------------------------- #
# 契约读取与结果骨架
# --------------------------------------------------------------------------- #

def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_contract(case):
    if isinstance(case, dict):
        return (case.get("output_contract") or case.get("outputContract")
                or case.get("output_schema") or case.get("result_contract")
                or case.get("contract"))
    return None


def normalize_contract(contract):
    if isinstance(contract, dict) and contract:
        return list(contract.keys()), contract
    if isinstance(contract, list) and contract:
        keys = [k if isinstance(k, str) else str(k) for k in contract]
        return keys, {k: None for k in keys}
    return list(DEFAULT_CONTRACT.keys()), DEFAULT_CONTRACT


def placeholder(v):
    if isinstance(v, dict):
        return {k: placeholder(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def empty_data(status="partial"):
    return {
        "library": {
            "inventory": [], "catalog": [], "hierarchy": [],
            "metadata": {}, "versions": [], "knowledge_index": {},
            "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                             "claims": [], "by_subject": {}, "conflicts": []},
        },
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "conflicts": []},
        "operations": [],
        "failures": {"skipped": [], "conflicts": [], "permission_errors": [],
                     "duplicates": [], "recoveries": []},
        "status": status,
        "sources": [],
        "uncertainty": {},
        "limitations": [],
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "runtime": {},
    }


def build_result(case_id, contract, data):
    keys, cmap = normalize_contract(contract)
    result = {"case_id": case_id}
    for key in keys:
        result[key] = data.get(key, placeholder(cmap.get(key)))
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in EXTRAS:
        if extra in data:
            result.setdefault(extra, data[extra])
    return result


# --------------------------------------------------------------------------- #
# 编排
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据可溯源、可复核、可回滚。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（模型补充）")
    ap.add_argument("--hierarchy", default="document_type",
                    help="目录层级维度，逗号分隔（document_type/year/topic/type）")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    t0 = time.time()
    pdftotext = ci.find_pdftotext()
    runtime = {"started_at": ci.now_iso(), "python_version": sys.version.split()[0],
               "argv": list(argv or sys.argv[1:]), "apply": bool(args.apply),
               "pdftotext": bool(pdftotext)}

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    work_text = os.path.join(args.work, "text")
    os.makedirs(work_text, exist_ok=True)

    degradations = []
    errors = []

    # 1) 读契约与 task
    case_path = os.path.join(args.input, "case.json")
    case = read_json(case_path)
    input_missing = not os.path.isdir(args.input)
    case_id = "unknown"
    contract = None
    task_text = ""
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id") or case.get("challenge_id")
                   or case.get("armiId") or "unknown")
        contract = read_contract(case)
    if not isinstance(contract, (dict, list)) or not contract:
        contract = DEFAULT_CONTRACT
    if os.path.isfile(case_path):
        if case is None:
            degradations.append({"source": "case.json",
                                 "reason": "unreadable or invalid JSON; fallback to default contract"})
    else:
        degradations.append({"source": "case.json",
                             "reason": "not found; fallback to default contract"})
    task_path = args.task or os.path.join(args.input, "task.md")
    if os.path.isfile(task_path):
        task_text, _enc, _trunc, _errs = ci.read_text_file(task_path)
    else:
        degradations.append({"source": "task.md", "reason": "not found"})

    # 2) 立即落骨架（前 3 分钟硬性要求的第一道保障）
    data = empty_data("partial")
    data["runtime"] = runtime
    data["change_log"].append({"ts": ci.now_iso(), "event": "partial_skeleton_written",
                               "note": "first honest deliverable before analysis"})
    ci.write_json(os.path.join(args.output, "result.json"), build_result(case_id, contract, data))
    ci.write_json(os.path.join(args.work, "inventory.json"),
                  {"case_id": case_id, "files": [], "runtime": runtime})

    # 3) 读 decisions（模型补充，可选）
    decisions = {}
    if args.decisions and os.path.isfile(args.decisions):
        d = read_json(args.decisions)
        if isinstance(d, dict):
            decisions = d
        else:
            degradations.append({"source": "decisions.json", "reason": "unreadable or invalid"})
    elif args.decisions:
        degradations.append({"source": "decisions.json", "reason": "not found"})

    hierarchy = [h.strip() for h in args.hierarchy.split(",") if h.strip()]
    if isinstance(decisions.get("hierarchy"), list) and decisions["hierarchy"]:
        hierarchy = [str(h).strip() for h in decisions["hierarchy"] if str(h).strip()]
    if not hierarchy:
        hierarchy = ["document_type"]

    # 4) 盘点 + 分析
    files, walk_err = ci.walk_input(args.input)
    decision_files = decisions.get("files") if isinstance(decisions.get("files"), dict) else {}
    analyzed = []
    for entry in files:
        try:
            analyzed.append(ci.analyze_file(entry, work_text, decision_files.get(entry["relpath"])))
        except Exception as e:  # 单文件异常不拖垮整批
            errors.append({"source": entry["relpath"], "kind": "analyze_error", "detail": repr(e)})

    analyzed.sort(key=lambda r: r["source"])
    by_source = {r["source"]: r for r in analyzed}

    # 5) 去重 / 版本 / 目标路径（干跑必做，apply 才复制）
    dup_of = ci.group_duplicates(analyzed)
    version_pairs = ci.assign_version_groups(analyzed)
    version_of = {}
    for rec, gid in version_pairs:
        version_of.setdefault(gid, []).append(rec)

    catalog = []
    operations = []
    failures = {"skipped": [], "conflicts": [], "permission_errors": [],
                "duplicates": [], "recoveries": []}
    hashes = {}
    permissions = {}
    used_names = {}
    created_files = []
    copied = 0

    def _allocate_name(doc_type, meta, filename):
        key = (doc_type, filename.lower())
        n = used_names.get(key, 0) + 1
        used_names[key] = n
        if n == 1:
            return filename
        stem, ext = os.path.splitext(filename)
        return f"{stem}-{n}{ext}"

    for rec in analyzed:
        if rec["source"] in dup_of:
            failures["duplicates"].append({
                "source": rec["source"], "duplicate_of": dup_of[rec["source"]],
                "sha256": rec["sha256"],
            })
            catalog.append({
                "source": rec["source"], "document_type": rec["document_type"],
                "dest_path": None, "disposition": "duplicate",
                "duplicate_of": dup_of[rec["source"]], "sha256": rec["sha256"],
                "metadata": rec["metadata"], "tags": rec["tags"],
                "classification_confidence": rec["classification_confidence"],
                "classification_basis": rec["classification_basis"],
            })
            continue

        if rec["document_type"] == "task_control":
            catalog.append({
                "source": rec["source"], "document_type": "task_control",
                "dest_path": None, "disposition": "task_metadata",
                "sha256": rec["sha256"], "metadata": rec["metadata"], "tags": [],
                "classification_confidence": "high",
                "classification_basis": "filename:task_control",
            })
            operations.append({
                "op": "skip", "source": rec["source"], "dest": None,
                "sha256": rec["sha256"], "disposition": "task_metadata",
                "reason": "task control file; inventoried but not organized",
            })
            if rec["sha256"]:
                hashes.setdefault(rec["sha256"], []).append(rec["source"])
            permissions[rec["source"]] = rec["permissions"]
            continue

        original_stem = os.path.splitext(os.path.basename(rec["source"]))[0]
        filename = ci.build_filename(rec["metadata"], rec["extension"], original_stem)
        filename = _allocate_name(rec["document_type"], rec["metadata"], filename)
        dest_rel = ci.compute_dest_path(rec["document_type"], rec["metadata"],
                                        hierarchy, filename)
        disposition = "planned"
        reason = "dry_run" if not args.apply else "copied"
        target_abs = None
        if args.apply:
            target_abs = os.path.normpath(os.path.join(args.output, "library", dest_rel))
            try:
                os.makedirs(os.path.dirname(target_abs), exist_ok=True)
                if os.path.exists(target_abs):
                    disposition = "already_present"
                    reason = "target exists; not overwritten (idempotent)"
                else:
                    shutil.copy2(rec["abspath"], target_abs)
                    disposition = "copied"
                    copied += 1
                    created_files.append(dest_rel)
            except OSError as e:
                disposition = "failed"
                reason = str(e)
                failures["permission_errors"].append({
                    "source": rec["source"], "dest": dest_rel, "reason": reason,
                })
        catalog.append({
            "source": rec["source"], "document_type": rec["document_type"],
            "dest_path": dest_rel, "disposition": disposition,
            "sha256": rec["sha256"], "metadata": rec["metadata"], "tags": rec["tags"],
            "classification_confidence": rec["classification_confidence"],
            "classification_basis": rec["classification_basis"],
        })
        operations.append({
            "op": "copy" if args.apply else "plan", "source": rec["source"],
            "dest": dest_rel, "sha256": rec["sha256"],
            "disposition": disposition, "reason": reason,
        })
        if rec["sha256"]:
            hashes.setdefault(rec["sha256"], []).append(rec["source"])
        permissions[rec["source"]] = rec["permissions"]

    # 6) 证据映射：统一分配 claim_id（确定性排序）
    claims = []
    by_subject = {}
    cid = 0
    for rec in analyzed:
        for c in rec["claims"]:
            cid += 1
            claim = {
                "claim_id": f"c{cid:04d}", "subject": rec["source"],
                "field": c["field"], "value": c["value"], "basis": c["basis"],
                "locator": c["locator"], "quote": c["quote"], "method": c["method"],
                "confidence": c["confidence"], "verified": c["basis"] == "decisions",
                "note": c.get("note", ""),
            }
            claims.append(claim)
            by_subject.setdefault(rec["source"], []).append(claim["claim_id"])

    sources = []
    seen_src = set()
    for rec in analyzed:
        key = (rec["sha256"], rec["source"])
        if key in seen_src:
            continue
        seen_src.add(key)
        sources.append({
            "source": rec["source"], "sha256": rec["sha256"],
            "locator": rec["source"], "media_type": rec["media_type"],
        })

    versions = []
    for gid in sorted(version_of):
        members = []
        for rec in sorted(version_of[gid], key=lambda r: r["source"]):
            members.append({
                "source": rec["source"], "doi": rec["metadata"].get("doi"),
                "arxiv": rec["metadata"].get("arxiv"), "year": rec["metadata"].get("year"),
                "role": "candidate", "basis": "content_key",
            })
        versions.append({"group": gid, "members": members})

    # 7) 不确定性 / limitations / pending_human（本版侧重点）
    all_limitations = []
    for rec in analyzed:
        all_limitations.extend(rec["limitations"])
    degradations.extend(
        {"source": r["source"], "kind": d["kind"], "detail": d["detail"]}
        for r in analyzed for d in r["degradations"]
    )

    missing = {k: 0 for k in ("title", "authors", "year", "journal", "doi", "arxiv", "keywords")}
    low_conf = 0
    no_text = 0
    unclassified = 0
    for rec in analyzed:
        m = rec["metadata"]
        for k in missing:
            if m.get(k) in (ci.NOT_REPORTED, None, ""):
                missing[k] += 1
        if rec["classification_confidence"] == "low":
            low_conf += 1
        if rec["media_type"] == "pdf" and rec["has_text_layer"] is False:
            no_text += 1
        if rec["document_type"] in ("other",) :
            unclassified += 1
    pending = []
    _doc_types = {"journal_article", "preprint", "conference_paper", "thesis",
                  "scanned_document", "unreadable_pdf"}
    for rec in analyzed:
        if rec["source"] in dup_of:
            continue
        if rec["document_type"] not in _doc_types:
            continue
        m = rec["metadata"]
        missing_core = [k for k in ("title", "authors", "year", "doi")
                        if m.get(k) in (ci.NOT_REPORTED, None)]
        if missing_core:
            pending.append({
                "source": rec["source"],
                "reason": "missing core fields: " + ",".join(missing_core),
                "suggested_action": "inspect original and fill decisions.json with locator+quote",
            })
    pending.sort(key=lambda x: x["source"])

    uncertainty = {
        "unclassified_files": unclassified,
        "missing_fields": missing,
        "low_confidence_files": low_conf,
        "no_text_layer_files": no_text,
        "unverified_claims": sum(1 for c in claims if not c["verified"]),
        "has_source_conflict": False,
        "conflicts": [],
        "pending_human_items": len(pending),
    }

    # 8) status 判定（诚实）
    if input_missing:
        status = "input_error"
    elif not analyzed:
        status = "insufficient_evidence"
    elif errors or failures["permission_errors"] or pending or unclassified:
        status = "partial"
    else:
        status = "ok"

    runtime["finished_at"] = ci.now_iso()
    runtime["duration_seconds"] = round(time.time() - t0, 3)

    data = {
        "library": {
            "inventory": [{
                "source": r["source"], "sha256": r["sha256"], "size": r["size"],
                "mtime": r["mtime"], "islink": r["islink"],
                "symlink_target": r["symlink_target"], "extension": r["extension"],
                "media_type": r["media_type"], "permissions": r["permissions"],
                "encoding": r["encoding"], "truncated": r["truncated"],
                "has_text_layer": r["has_text_layer"],
                "document_type": r["document_type"],
                "classification_confidence": r["classification_confidence"],
                "classification_basis": r["classification_basis"],
                "metadata": r["metadata"], "tags": r["tags"],
            } for r in analyzed],
            "catalog": catalog,
            "hierarchy": hierarchy,
            "metadata": {"by_source": {r["source"]: r["metadata"] for r in analyzed},
                         "schema": "title/authors/year/journal/doi/arxiv/keywords"},
            "versions": versions,
            "knowledge_index": {
                "document_types": _count_by(analyzed, "document_type"),
                "tags": _count_tags(analyzed),
                "by_hash": {h: sorted(s) for h, s in hashes.items()},
            },
            "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                             "claims": claims, "by_subject": by_subject, "conflicts": []},
        },
        "evidence": {"hashes": hashes, "permissions": permissions,
                     "locators": [{"source": r["source"], "locator": r["source"],
                                   "sha256": r["sha256"]} for r in analyzed],
                     "conflicts": []},
        "operations": operations,
        "failures": failures,
        "status": status,
        "sources": sources,
        "uncertainty": uncertainty,
        "limitations": all_limitations,
        "pending_human": pending,
        "change_log": [
            {"ts": ci.now_iso(), "event": "inventory_complete",
             "note": f"{len(analyzed)} files inventoried"},
            {"ts": ci.now_iso(), "event": "organization_planned",
             "note": f"{len(catalog)} catalog entries, {len(versions)} version groups"},
            {"ts": ci.now_iso(), "event": "finalized",
             "note": f"status={status}; apply={bool(args.apply)}; copied={copied}"},
        ],
        "errors": errors,
        "degradations": degradations,
        "runtime": runtime,
    }

    # 9) 落最终结果与工作产物
    ci.write_json(os.path.join(args.output, "result.json"), build_result(case_id, contract, data))
    ci.write_json(os.path.join(args.work, "inventory.json"), data["library"]["inventory"])
    ci.write_json(os.path.join(args.work, "organization.json"),
                  {"catalog": catalog, "versions": versions, "hierarchy": hierarchy})
    if args.apply:
        ci.write_json(os.path.join(args.work, "rollback.json"),
                      {"created_files": sorted(created_files), "note": "delete these under /app/output/library to roll back"})

    print(json.dumps({"case_id": case_id, "status": status, "files": len(analyzed),
                      "claims": len(claims), "copied": copied, "apply": bool(args.apply)},
                     ensure_ascii=False))
    return 0


def _count_by(analyzed, field):
    out = {}
    for r in analyzed:
        v = r.get(field)
        out[v] = out.get(v, 0) + 1
    return {str(k): v for k, v in sorted(out.items(), key=lambda kv: str(kv[0]))}


def _count_tags(analyzed):
    out = {}
    for r in analyzed:
        for t in r.get("tags", []):
            out[t] = out.get(t, 0) + 1
    return dict(sorted(out.items()))


if __name__ == "__main__":
    raise SystemExit(main())
