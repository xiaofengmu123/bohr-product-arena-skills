#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication reading Skill — CLI entry point (stdlib only).

Thin wrapper over ``core_impl``. Subcommands:
    discover   scan /input, record case/task/material files -> work/input_manifest.json
    skeleton   write a valid partial result.json early and deterministically
    index      build a locator-addressed evidence corpus -> work/evidence_corpus.jsonl
    extract    deterministic sentence/candidate pre-extraction -> work/candidates.jsonl
    finalize   assemble agent-authored assertions into a deterministic result.json
    validate   check result.json against contract and self-check rules

Default paths: --input /input --output /app/output --work /app/work
"""
import argparse
import json
import os
import sys

from core_impl import (
    TOOL_VERSION, CANONICAL_CONTRACT,
    build_corpus, build_candidates, build_skeleton,
    compute_run_id, deep_find, find_case_id, load_jsonl,
    normalize_contract, scan_input, finalize, validate, write_json, write_jsonl,
    _read_case,
)


def _common_args(p):
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")


def cmd_discover(args):
    os.makedirs(args.work, exist_ok=True)
    manifest = scan_input(args.input)
    write_json(os.path.join(args.work, "input_manifest.json"), manifest)
    print(json.dumps({"files": len(manifest["materials"]),
                      "cases": len(manifest["case_files"]),
                      "tasks": len(manifest["task_files"]),
                      "warnings": len(manifest["warnings"])}, ensure_ascii=False))
    return 0


def cmd_skeleton(args):
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    case = _read_case(args.input)
    case_id = find_case_id(case) if case else None
    if not case_id:
        case_id = "case-" + compute_run_id(args.input)[:12]
    contract_raw, _ = deep_find(case or {},
                                {"output_contract", "outputcontract", "output_schema"})
    fields = normalize_contract(contract_raw) if contract_raw is not None else dict(CANONICAL_CONTRACT)
    result = build_skeleton(case_id, fields, compute_run_id(args.input))
    write_json(os.path.join(args.output, "result.json"), result)
    print("skeleton written: %s (%d contract fields)" % (case_id, len(fields)))
    return 0


def cmd_index(args):
    os.makedirs(args.work, exist_ok=True)
    manifest = scan_input(args.input)
    corpus, warnings = build_corpus(args.input, manifest["materials"])
    write_jsonl(os.path.join(args.work, "evidence_corpus.jsonl"), corpus)
    write_json(os.path.join(args.work, "index_warnings.json"),
               {"warnings": warnings, "entry_count": len(corpus)})
    print("indexed %d evidence entries, %d warnings" % (len(corpus), len(warnings)))
    return 0


def cmd_extract(args):
    os.makedirs(args.work, exist_ok=True)
    corpus = load_jsonl(os.path.join(args.work, "evidence_corpus.jsonl"))
    candidates = build_candidates(corpus)
    write_jsonl(os.path.join(args.work, "candidates.jsonl"), candidates)
    print("extracted %d candidate sentences" % len(candidates))
    return 0


def cmd_finalize(args):
    ok, msg = finalize(args.input, args.output, args.work)
    print(msg)
    return 0 if ok else 1


def cmd_validate(args):
    issues = validate(args.input, args.output, args.work)
    for it in issues:
        print("[%s] %s: %s" % (it["severity"], it["check"], it["detail"]))
    has_error = any(i["severity"] == "error" for i in issues)
    return 1 if has_error else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Nanopublication reading Skill runtime v%s (deterministic, stdlib only)" % TOOL_VERSION)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="scan input directory")
    _common_args(p)
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("skeleton", help="write partial result.json skeleton")
    _common_args(p)
    p.set_defaults(func=cmd_skeleton)

    p = sub.add_parser("index", help="build evidence corpus")
    _common_args(p)
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("extract", help="sentence/candidate pre-extraction")
    _common_args(p)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("finalize", help="assemble assertions into result.json")
    _common_args(p)
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("validate", help="self-check result.json")
    _common_args(p)
    p.set_defaults(func=cmd_validate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
