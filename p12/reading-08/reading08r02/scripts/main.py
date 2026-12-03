#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopub 断言抽取运行时脚手架（仅依赖 Python 标准库）。

设计取向：阶段化时间预算 + 早落盘 + 增量合并。
  discover  扫描 /input，发现 case.json、task.md 与材料 -> work/input_manifest.json
  skeleton  读契约，T+0 即落盘合法 partial result.json 与阶段预算表（早落盘闸门）
  index     把材料切成带稳定 locator 的证据语料 -> work/evidence_corpus.jsonl
  merge     把一批断言增量合并进 result.json（自动核验 quote、去重、追来源）
  finalize  终检、写 report.md、定 status
  validate  校验 result.json 契约与断言 schema
  phase     登记阶段节点（时间预算跟踪）

缺省路径：--input /input --output /app/output --work /app/work
所有命令退出码：0 = 通过（含降级后的合法产物）；非 0 = 硬错误需修复。
共享助手见 core_impl.py。
"""
import argparse
import json
import os
import sys

from core_impl import (
    CANONICAL_CONTRACT, PHASE_PLAN, RESERVED_KEYS, STATUSES,
    append_phase_log, atomic_write_json, atomic_write_text, build_report,
    build_skeleton, chunk_text, compute_status, default_for, find_case_id,
    find_output_contract, index_pdf, load_corpus_index, load_manifest,
    merge_sources, normalize_contract, read_case, read_json, read_text,
    scan_input, utcnow, validate_assertion, verify_assertion,
    content_key, make_assertion_id,
)


def cmd_discover(args):
    work = args.work
    os.makedirs(work, exist_ok=True)
    manifest = scan_input(args.input)
    atomic_write_json(os.path.join(work, "input_manifest.json"), manifest)
    print(json.dumps({"case_files": manifest["case_files"],
                      "task_files": manifest["task_files"],
                      "materials": len(manifest["materials"]),
                      "warnings": len(manifest["warnings"])},
                     ensure_ascii=False))
    return 0


def cmd_skeleton(args):
    output, work = args.output, args.work
    for d in (output, work):
        os.makedirs(d, exist_ok=True)
    started_at = utcnow()

    manifest = load_manifest(work)
    if not isinstance(manifest, dict):
        manifest = scan_input(args.input)
        atomic_write_json(os.path.join(work, "input_manifest.json"), manifest)

    case, case_errs = read_case(manifest)
    errors, degradations = [], []
    for e in (case_errs or []):
        errors.append({"step": "skeleton", "reason": e["reason"],
                       "file": e["file"]})

    case_id = find_case_id(case) or "unknown"
    raw_contract = find_output_contract(case) if isinstance(case, dict) else None
    if raw_contract is None and case is not None:
        degradations.append({"step": "skeleton",
                             "reason": "output_contract_missing",
                             "action": "fallback_to_canonical_assertions"})
    contract = normalize_contract(raw_contract) if raw_contract is not None \
        else dict(CANONICAL_CONTRACT)

    no_input = (not (manifest or {}).get("case_files")
                and not (manifest or {}).get("task_files")
                and not (manifest or {}).get("materials"))
    status = "insufficient_evidence" if no_input else "partial"
    if case_errs and not isinstance(case, dict):
        status = "input_error"

    result = build_skeleton(case_id, contract, started_at)
    result["status"] = status
    result["errors"] = errors
    result["degradations"] = degradations
    if no_input:
        result["pending_human"].append(
            {"item": "input_empty", "note": "输入目录无 case.json/task.md/材料"})
    if status == "input_error":
        result["pending_human"].append(
            {"item": "case_json_unreadable",
             "note": "case.json 无法解析，需人工提供有效输入"})

    atomic_write_json(os.path.join(output, "result.json"), result)

    budget = {"started_at": started_at, "deadline_seconds": 900,
              "model_request_budget": 64, "current_phase": "startup",
              "phases": PHASE_PLAN}
    atomic_write_json(os.path.join(work, "budget.json"), budget)
    append_phase_log(work, started_at, "startup", "budget_plan_written",
                     "阶段预算已落盘：900s/64 请求；早落盘闸门已通过")
    print(json.dumps({"case_id": case_id, "status": status,
                      "contract_fields": sorted(contract.keys()),
                      "errors": len(errors),
                      "degradations": len(degradations)}, ensure_ascii=False))
    return 0


def cmd_phase(args):
    work = args.work
    os.makedirs(work, exist_ok=True)
    ts = utcnow()
    append_phase_log(work, ts, args.name, args.action or "", args.note or "")
    bp = os.path.join(work, "budget.json")
    if os.path.isfile(bp):
        b, _ = read_json(bp)
        if isinstance(b, dict):
            b["current_phase"] = args.name
            atomic_write_json(bp, b)
    print(json.dumps({"ts": ts, "phase": args.name}, ensure_ascii=False))
    return 0


def cmd_index(args):
    input_dir, work = args.input, args.work
    os.makedirs(work, exist_ok=True)
    manifest = load_manifest(work)
    if not isinstance(manifest, dict):
        manifest = scan_input(input_dir)
        atomic_write_json(os.path.join(work, "input_manifest.json"), manifest)

    corpus_path = os.path.join(work, "evidence_corpus.jsonl")
    summary_path = os.path.join(work, "index_summary.json")
    degradations, chunks = [], []

    for rel in (manifest or {}).get("materials", []):
        full = os.path.join((manifest or {}).get("root", input_dir), rel)
        if rel.lower().endswith(".pdf"):
            cs, deg = index_pdf(full, rel, work)
            if deg:
                degradations.append(deg)
            chunks.extend(cs)
        else:
            text, enc = read_text(full)
            if text is None:
                degradations.append({"file": rel, "reason": enc})
                continue
            chunks.extend(chunk_text(text, rel))

    chunks = sorted(chunks, key=lambda c: (c["file"], c.get("page") or 0,
                                           c["para"], c["part"]))
    with open(corpus_path, "w", encoding="utf-8") as f:
        for i, c in enumerate(chunks):
            c["chunk_id"] = "C-%04d" % (i + 1)
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    summary = {"generated_at": utcnow(), "n_chunks": len(chunks),
               "n_materials": len((manifest or {}).get("materials", [])),
               "materials": (manifest or {}).get("materials", []),
               "degradations": degradations,
               "locator_scheme": "file#p<页>.par<段> (PDF) | file#par<段> (文本)"}
    atomic_write_json(summary_path, summary)
    print(json.dumps({"n_chunks": len(chunks),
                      "degradations": len(degradations)}, ensure_ascii=False))
    return 0


def cmd_merge(args):
    output, work = args.output, args.work
    result_path = os.path.join(output, "result.json")
    result, err = read_json(result_path)
    if not isinstance(result, dict):
        print(json.dumps({"error": "result_missing", "reason": str(err)},
                         ensure_ascii=False))
        return 1

    batch, berr = read_json(args.batch)
    if berr is not None:
        print(json.dumps({"error": "batch_unreadable", "reason": berr},
                         ensure_ascii=False))
        return 1
    assertions = batch.get("assertions", []) if isinstance(batch, dict) else batch
    incoming_sources = batch.get("sources", []) if isinstance(batch, dict) else []
    if not isinstance(assertions, list):
        assertions = []

    corpus = load_corpus_index(work)
    target = result.setdefault("assertions", [])
    if not isinstance(target, list):
        result["assertions"] = []
        target = result["assertions"]

    existing_keys = {content_key(a) for a in target if isinstance(a, dict)}
    added, deduped, unverified = 0, 0, 0
    for a in assertions:
        if not isinstance(a, dict):
            continue
        issues = validate_assertion(a)
        if issues:
            a.setdefault("schema_issues", []).extend(issues)
        if not a.get("assertion_id"):
            a["assertion_id"] = make_assertion_id(a)
        verify_assertion(a, corpus)
        if not a.get("evidence", {}).get("verified"):
            unverified += 1
        key = content_key(a)
        if key in existing_keys:
            deduped += 1
            continue
        existing_keys.add(key)
        target.append(a)
        added += 1

    result["sources"] = merge_sources(result.get("sources") or [],
                                      incoming_sources)
    if isinstance(batch, dict) and batch.get("answer_summary"):
        result["answer_summary"] = batch["answer_summary"]
    result["change_log"].append({
        "ts": utcnow(), "step": "merge", "action": "batch_merged",
        "note": "added=%d deduped=%d unverified=%d batch=%s"
                % (added, deduped, unverified, os.path.basename(args.batch)),
    })
    if unverified:
        result["uncertainty"].append({
            "item": "unverified_quotes", "count": unverified,
            "note": "该批存在 quote 未逐字命中的断言，已标 verified=false，待人工复核",
        })
    atomic_write_json(result_path, result)
    print(json.dumps({"added": added, "deduped": deduped,
                      "unverified": unverified,
                      "total_assertions": len(target)}, ensure_ascii=False))
    return 0


def cmd_finalize(args):
    output, work = args.output, args.work
    result_path = os.path.join(output, "result.json")
    result, err = read_json(result_path)
    if not isinstance(result, dict):
        print(json.dumps({"error": "result_missing", "reason": str(err)},
                         ensure_ascii=False))
        return 1
    manifest, _ = load_manifest(work)
    status = args.status or compute_status(result, manifest)
    result["status"] = status
    atomic_write_text(os.path.join(output, "report.md"),
                      build_report(result, status))
    result["change_log"].append({
        "ts": utcnow(), "step": "finalize", "action": "finalized",
        "note": "status=%s；report.md 已写盘" % status,
    })
    atomic_write_json(result_path, result)
    print(json.dumps({"status": status,
                      "n_assertions": len(result.get("assertions") or [])},
                     ensure_ascii=False))
    return 0


def cmd_validate(args):
    output = args.output
    result_path = os.path.join(output, "result.json")
    result, err = read_json(result_path)
    summary = {"valid": False, "case_id": None, "status": None,
               "n_assertions": 0, "n_verified": 0, "n_unverified": 0,
               "missing_fields": [], "schema_issues": [], "reason": None}
    if not isinstance(result, dict):
        summary["reason"] = "result_missing_or_bad_json:" + str(err)
        print(json.dumps(summary, ensure_ascii=False))
        return 1

    summary["case_id"] = result.get("case_id")
    summary["status"] = result.get("status")
    hard_ok = (isinstance(result.get("case_id"), str) and result["case_id"]
               and result.get("status") in STATUSES)
    if not hard_ok:
        summary["reason"] = "missing_case_id_or_status"
        print(json.dumps(summary, ensure_ascii=False))
        return 1

    manifest, _ = load_manifest(args.work) if args.work else (None, None)
    case, _ = read_case(manifest) if manifest else (None, None)
    raw = find_output_contract(case) if isinstance(case, dict) else None
    contract = normalize_contract(raw) if raw is not None else dict(CANONICAL_CONTRACT)
    for k in contract:
        if k in RESERVED_KEYS:
            continue
        if k not in result:
            summary["missing_fields"].append(k)

    assertions = result.get("assertions") or []
    summary["n_assertions"] = len(assertions)
    for a in assertions:
        issues = validate_assertion(a)
        if issues:
            summary["schema_issues"].append(
                {"assertion_id": a.get("assertion_id"), "issues": issues})
        ev = a.get("evidence") or {} if isinstance(a, dict) else {}
        if ev.get("verified"):
            summary["n_verified"] += 1
        else:
            summary["n_unverified"] += 1

    summary["valid"] = True
    if args.strict and (summary["missing_fields"] or summary["schema_issues"]):
        summary["valid"] = False
        summary["reason"] = "strict_checks_failed"
        print(json.dumps(summary, ensure_ascii=False))
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py", description="Nanopub 断言抽取运行时脚手架（标准库）")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--output", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("discover", help="扫描输入目录", parents=[common])
    sub.add_parser("skeleton", help="早落盘 partial 结果与预算表", parents=[common])
    sub.add_parser("index", help="建立证据语料", parents=[common])
    sp = sub.add_parser("merge", help="增量合并一批断言", parents=[common])
    sp.add_argument("--batch", required=True)
    fp = sub.add_parser("finalize", help="终检与报告", parents=[common])
    fp.add_argument("--status", choices=sorted(STATUSES))
    vp = sub.add_parser("validate", help="校验 result.json", parents=[common])
    vp.add_argument("--strict", action="store_true")
    pp = sub.add_parser("phase", help="登记阶段节点", parents=[common])
    pp.add_argument("name")
    pp.add_argument("--action", default="")
    pp.add_argument("--note", default="")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    dispatch = {
        "discover": cmd_discover, "skeleton": cmd_skeleton, "index": cmd_index,
        "merge": cmd_merge, "finalize": cmd_finalize, "validate": cmd_validate,
        "phase": cmd_phase,
    }
    fn = dispatch.get(args.cmd)
    if fn is None:
        build_parser().print_help()
        return 2
    return fn(args)


if __name__ == "__main__":
    sys.exit(main())
