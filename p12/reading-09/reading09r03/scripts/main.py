#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for the literature-knowledge-graph Skill.

Run from the Skill root directory (relative paths below). Standard library only.

Subcommands
-----------
init       Discover inputs and write a valid partial result.json skeleton plus
           empty draft files. Call this FIRST, within the first minutes.
check      Validate the draft files without writing outputs.
assemble   Read drafts, validate, export artifacts and write result.json.
           Deterministic: same drafts + inputs -> byte-identical outputs.
finalize   Same as assemble, then print a compact pass/fail self-check.

Defaults: --input /input  --output /app/output  --work /app/work
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as CI  # noqa: E402


DRAFT_NAMES = ("nodes", "edges", "alignments", "queries")
BUDGET_SECONDS = 900
BUDGET_REQUESTS = 64


# ---------------------------------------------------------------------------
# Argument handling
# ---------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        prog="scripts/main.py",
        description="Deterministic literature knowledge-graph builder.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input", help="input directory (default /input)")
    common.add_argument("--output", default="/app/output", help="output directory (default /app/output)")
    common.add_argument("--work", default="/app/work", help="work directory (default /app/work)")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", parents=[common],
                   help="write deterministic result skeleton and empty drafts")
    sub.add_parser("check", parents=[common],
                   help="validate drafts without writing outputs")
    sub.add_parser("assemble", parents=[common],
                   help="validate, export and write final result.json")
    sub.add_parser("finalize", parents=[common],
                   help="assemble then print self-check summary")
    return p


# ---------------------------------------------------------------------------
# Draft loading
# ---------------------------------------------------------------------------

def load_drafts(work_dir):
    data = {}
    bad_lines = []
    for name in DRAFT_NAMES:
        items, bad = CI.read_jsonl(os.path.join(work_dir, name + ".jsonl"))
        data[name] = items
        bad_lines.extend(bad)
    meta = CI.load_json(os.path.join(work_dir, "meta.json"), default={})
    if not isinstance(meta, dict):
        meta = {}
    return data, meta, bad_lines


def draft_hashes(work_dir):
    out = []
    for name in DRAFT_NAMES:
        path = os.path.join(work_dir, name + ".jsonl")
        try:
            raw = open(path, "rb").read()
        except OSError:
            raw = b""
        out.append({"name": name + ".jsonl", "sha256": CI.sha256_hex(raw)})
    meta_path = os.path.join(work_dir, "meta.json")
    try:
        raw = open(meta_path, "rb").read()
    except OSError:
        raw = b""
    out.append({"name": "meta.json", "sha256": CI.sha256_hex(raw)})
    return out


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_init(args):
    CI.ensure_dir(args.output)
    CI.ensure_dir(args.work)
    case_id, keys = CI.load_case(args.input)
    found = CI.discover_inputs(args.input)
    materials = CI.load_materials(args.input, found)
    sources = CI.build_sources(materials, found)

    skeleton = {"case_id": case_id, "status": "in_progress"}
    for k in keys:
        skeleton[str(k)] = [] if str(k).lower() in CI.LISTISH_KEYS else None
    skeleton.update({
        "sources": sources,
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "change_log": [{"seq": 0, "event": "init",
                        "note": "deterministic skeleton written before analysis"}],
        "validation": {"errors": [], "warnings": [], "bad_jsonl_lines": [],
                       "deterministic": True, "build_hash": None},
        "runtime": {"budget_seconds": BUDGET_SECONDS,
                    "budget_model_requests": BUDGET_REQUESTS},
    })
    CI.write_json(os.path.join(args.output, "result.json"), skeleton)

    meta_path = os.path.join(args.work, "meta.json")
    if not os.path.exists(meta_path):
        meta = {
            "case_id": case_id,
            "status": "in_progress",
            "summary": None,
            "uncertainty": [],
            "limitations": [],
            "pending_human": [],
            "sources": sources,
            "change_log": skeleton["change_log"],
            "contract": {},
        }
        CI.write_json(meta_path, meta)
    for name in DRAFT_NAMES:
        path = os.path.join(args.work, name + ".jsonl")
        if not os.path.exists(path):
            CI.write_jsonl(path, [])
    state = {
        "case_id": case_id,
        "contract_keys": [str(k) for k in keys],
        "input_files": [{"name": f["name"], "kind": f["kind"], "size": f["size"],
                         "sha256": f["sha256"]} for f in found],
        "budget": {"seconds": BUDGET_SECONDS, "model_requests": BUDGET_REQUESTS},
    }
    CI.write_json(os.path.join(args.work, "state.json"), state)
    print("init ok: case_id=%r contract_keys=%s inputs=%d" % (case_id, [str(k) for k in keys],
                                                               len(found)))
    return 0


def _collect_inputs(args):
    found = CI.discover_inputs(args.input)
    materials = CI.load_materials(args.input, found)
    case_id, keys = CI.load_case(args.input)
    return found, materials, case_id, keys


def cmd_check(args):
    found, materials, case_id, keys = _collect_inputs(args)
    data, meta, bad_lines = load_drafts(args.work)
    errors, warnings = CI.validate(data["nodes"], data["edges"], data["alignments"],
                                   data["queries"], materials)
    print("check: case_id=%r nodes=%d edges=%d alignments=%d queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
          % (case_id, len(data["nodes"]), len(data["edges"]), len(data["alignments"]),
             len(data["queries"]), len(errors), len(warnings), len(bad_lines)))
    for e in errors:
        print("  ERROR %s" % (e,))
    for w in warnings:
        print("  WARN  %s" % (w,))
    return 0


def cmd_assemble(args, finalize=False):
    found, materials, case_id, keys = _collect_inputs(args)
    data, meta, bad_lines = load_drafts(args.work)
    errors, warnings = CI.validate(data["nodes"], data["edges"], data["alignments"],
                                   data["queries"], materials)
    result = CI.assemble_result(case_id, keys, data["nodes"], data["edges"],
                                data["alignments"], data["queries"], meta,
                                materials, found, errors, warnings, bad_lines,
                                draft_hashes=draft_hashes(args.work))
    artifacts = CI.export_all(result, args.output)
    CI.write_json(os.path.join(args.output, "result.json"), result)

    graph = result.get("graph", {"nodes": [], "edges": []})
    print("assemble %s: case_id=%r status=%r nodes=%d edges=%d alignments=%d queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d build_hash=%s"
          % ("ok" if not errors else "partial", case_id, result.get("status"),
             len(graph.get("nodes", [])), len(graph.get("edges", [])),
             len(result.get("alignments", [])), len(result.get("queries", [])),
             len(errors), len(warnings), len(bad_lines),
             result.get("validation", {}).get("build_hash", "")))
    if finalize:
        _print_selfcheck(result, errors, warnings)
    return 0


def _print_selfcheck(result, errors, warnings):
    checks = []
    checks.append(("errors empty", len(errors) == 0))
    checks.append(("warnings empty", len(warnings) == 0))
    checks.append(("deterministic flag", bool(result.get("validation", {}).get("deterministic"))))
    checks.append(("build hash present", bool(result.get("validation", {}).get("build_hash"))))
    checks.append(("artifacts listed", bool(result.get("artifacts"))))
    print("selfcheck:")
    for label, ok in checks:
        print("  [%s] %s" % ("PASS" if ok else "FAIL", label))


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "assemble":
        return cmd_assemble(args, finalize=False)
    if args.command == "finalize":
        return cmd_assemble(args, finalize=True)
    parser.error("unknown command: %s" % args.command)
    return 2


if __name__ == "__main__":
    sys.exit(main())
