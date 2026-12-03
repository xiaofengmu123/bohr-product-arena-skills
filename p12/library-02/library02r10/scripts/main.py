#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-library-organizer orchestration entry point (stdlib only).

Usage:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--facts /app/work/facts.json] \
        [--hierarchy document_type,topic] [--apply]

Promises:
  1. Writes a legal /app/output/result.json skeleton immediately (status=partial),
     so any later interruption still leaves a usable artifact.
  2. Never mutates /input; apply is copy-only with a rollback manifest.
  3. Never fabricates authors/years/DOIs; every conclusion carries locator+quote.

Depends on core.py in the same directory. Both files use only the stdlib.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

__version__ = "2.0.0"


EXTRAS = ("status", "sources", "uncertainty", "change_log",
          "pending_human", "errors", "degradations", "runtime")


def empty_data(status="partial"):
    return {
        "library": {"catalog": [], "hierarchy": {}, "metadata": {},
                    "version_groups": [], "duplicates": [], "summary": {}},
        "evidence": {"manifest": [], "claims": [], "conflicts": [], "hashes": {}},
        "operations": [],
        "failures": {"skipped": [], "conflicts": [], "permission_errors": [],
                     "duplicates": [], "recoveries": []},
        "status": status,
        "sources": [],
        "uncertainty": {},
        "change_log": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "runtime": {},
    }


def read_case(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    case = core.read_json(case_path)
    case_id, contract, degradations = "unknown", None, []
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id") or
                   case.get("challenge_id") or case.get("caseId") or
                   case.get("armiId") or "unknown")
        contract = core.find_contract(case)
    if os.path.isfile(case_path):
        if case is None:
            degradations.append({"source": "case.json",
                                 "reason": "unreadable or invalid JSON; fallback to default contract"})
    else:
        degradations.append({"source": "case.json",
                             "reason": "not found; fallback to default contract"})
    if not isinstance(contract, (dict, list)) or not contract:
        contract = core.DEFAULT_CONTRACT
    return case_id, contract, degradations


def run(input_dir, output_dir, work_dir, task_path=None, facts_path=None,
        hierarchy="document_type,topic", apply=False, argv=None):
    t0 = time.time()
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(os.path.join(work_dir, "text"), exist_ok=True)

    runtime = {
        "started_at": core.now_iso(),
        "python_version": sys.version.split()[0],
        "argv": list(argv or sys.argv[1:]),
        "apply": bool(apply),
        "pdftotext": bool(core.find_pdftotext()),
        "schema_version": core.SCHEMA_VERSION,
    }
    change_log = []
    degradations = []
    errors = []

    # 1) read contract
    case_id, contract, case_degs = read_case(input_dir)
    degradations.extend(case_degs)

    input_missing = not os.path.isdir(input_dir)
    status = "input_error" if input_missing else "partial"

    # 2) immediate skeleton (the hard "first 3 minutes" guarantee)
    data = empty_data(status)
    data["runtime"] = runtime
    data["change_log"] = [{
        "time": core.now_iso(), "event": "skeleton_written", "status": status,
        "note": "partial skeleton before any analysis"}]
    data["degradations"] = list(degradations)
    data["errors"] = list(errors)
    core.write_json(os.path.join(output_dir, "result.json"),
                    core.build_result(case_id, contract, data))

    if input_missing:
        data["errors"].append({"source": "input",
                               "reason": "input directory missing"})
        data["change_log"].append({"time": core.now_iso(),
                                   "event": "input_error", "status": "input_error"})
        core.write_json(os.path.join(output_dir, "result.json"),
                        core.build_result(case_id, contract, data))
        return data

    # 3) build manifest
    manifest = core.build_manifest(input_dir)
    change_log.append({"time": core.now_iso(), "event": "manifest_built",
                       "files": len(manifest["files"]), "dirs": len(manifest["dirs"])})
    if not manifest["files"]:
        data["status"] = "insufficient_evidence"
        data["change_log"] = change_log
        data["degradations"] = degradations
        data["errors"] = errors
        data["runtime"] = runtime
        data["uncertainty"] = {"total_files": 0}
        data["change_log"].append({"time": core.now_iso(),
                                   "event": "insufficient_evidence",
                                   "status": "insufficient_evidence"})
        core.write_json(os.path.join(output_dir, "result.json"),
                        core.build_result(case_id, contract, data))
        return data

    # 4) extract text layers (pdftotext for PDFs, plain read for text files)
    pdftotext = core.find_pdftotext()
    if not pdftotext:
        degradations.append({"source": "pdftotext",
                             "reason": "not found; PDF text layer unavailable"})
    for rec in manifest["files"]:
        rec["_text"] = core.manifest_text(input_dir, rec, work_dir, pdftotext)
    core.write_json(os.path.join(work_dir, "manifest.json"), manifest)

    # 5) load agent facts and build the declarative plan
    facts_obj, facts_err = core.load_facts(facts_path)
    if facts_err:
        degradations.append({"source": "facts.json", "reason": facts_err})
    hierarchy_dims = [d.strip() for d in hierarchy.split(",") if d.strip()]
    plan = core.build_plan(manifest, facts_obj, hierarchy_dims, case_id)
    core.write_json(os.path.join(work_dir, "plan.json"), plan)

    # 6) apply (copy-only)
    operations = []
    rollback = []
    if apply and manifest["files"]:
        library_dir = os.path.join(output_dir, "library")
        os.makedirs(library_dir, exist_ok=True)
        operations, rollback = core.apply_plan(plan, input_dir, library_dir)
        core.write_json(os.path.join(work_dir, "rollback.json"),
                        {"created": rollback, "library_dir": library_dir})
        change_log.append({"time": core.now_iso(), "event": "applied",
                           "copied": sum(1 for o in operations if o["action"] == "copied")})
    else:
        for e in plan["entries"]:
            operations.append({
                "action": "planned", "rel_path": e["rel_path"],
                "sha256": e["sha256"], "target_path": e["target_path"],
                "state": "planned", "duplicate_of": e.get("duplicate_of"),
                "note": "dry-run; run with --apply to copy"})

    # 7) assemble the full report
    catalog = core.build_catalog(plan)
    metadata_map = {e["rel_path"]: e["metadata"] for e in plan["entries"]}
    dupes = [{"rel_path": e["rel_path"], "duplicate_of": e["duplicate_of"]}
             for e in plan["entries"] if e.get("duplicate_of")]

    library = {
        "catalog": catalog,
        "hierarchy": core.build_hierarchy(plan),
        "metadata": metadata_map,
        "version_groups": plan["version_groups"],
        "duplicates": dupes,
        "summary": {
            "total_files": len(manifest["files"]),
            "total_dirs": len(manifest["dirs"]),
            "document_types": _tally([e["document_type"] for e in plan["entries"]]),
            "duplicate_files": len(dupes),
            "version_groups": len(plan["version_groups"]),
            "bytes": sum(e["size_bytes"] or 0 for e in plan["entries"]),
        },
    }
    manifest_entries = []
    for rec in manifest["files"]:
        item = {k: v for k, v in rec.items() if k != "_text"}
        txt = rec.get("_text") or {}
        item["text"] = {k: v for k, v in txt.items() if k != "head"}
        manifest_entries.append(item)
    evidence = {
        "manifest": manifest_entries,
        "claims": plan["claims"],
        "conflicts": plan["conflicts"],
        "hashes": plan["hashes"],
    }
    failures = {
        "skipped": [o for o in operations if o["action"] in ("skip", "failed")],
        "conflicts": plan["conflicts"],
        "permission_errors": [e["rel_path"] for e in plan["entries"]
                              if not e["permissions"]["readable"]],
        "duplicates": dupes,
        "recoveries": rollback,
    }

    status = core.compute_status(plan, manifest, degradations, errors)
    if apply and failures["skipped"]:
        status = "partial"

    result_data = {
        "library": library,
        "evidence": evidence,
        "operations": operations,
        "failures": failures,
        "status": status,
        "sources": [
            {"source": rec["rel_path"], "sha256": rec["sha256"],
             "locator": rec["rel_path"], "media_type": rec["media_type"],
             "size_bytes": rec["size_bytes"]}
            for rec in manifest["files"]
        ],
        "uncertainty": core.build_uncertainty(plan, manifest, facts_obj),
        "change_log": change_log + [{"time": core.now_iso(),
                                     "event": "result_written", "status": status}],
        "pending_human": plan["pending"],
        "errors": errors,
        "degradations": degradations,
        "runtime": dict(runtime, finished_at=core.now_iso(),
                        elapsed_seconds=round(time.time() - t0, 3)),
    }
    core.write_json(os.path.join(output_dir, "result.json"),
                    core.build_result(case_id, contract, result_data))
    return result_data


def _tally(values):
    out = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：盘点、分类、命名、去重、版本，证据可溯源可回滚。")
    ap.add_argument("--input", default="/input", help="input directory (default /input)")
    ap.add_argument("--output", default="/app/output", help="output directory (default /app/output)")
    ap.add_argument("--work", default="/app/work", help="work directory (default /app/work)")
    ap.add_argument("--task", default=None, help="task.md path (default <input>/task.md)")
    ap.add_argument("--facts", default=None, help="facts.json path with agent annotations")
    ap.add_argument("--hierarchy", default="document_type,topic",
                    help="directory dimensions, comma separated (document_type/topic/year/type)")
    ap.add_argument("--apply", action="store_true", help="copy files into output/library (default dry-run)")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args = ap.parse_args(argv)

    task_path = args.task or (os.path.join(args.input, "task.md")
                              if os.path.isfile(os.path.join(args.input, "task.md")) else None)
    run(args.input, args.output, args.work, task_path=task_path,
        facts_path=args.facts, hierarchy=args.hierarchy, apply=args.apply,
        argv=argv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
