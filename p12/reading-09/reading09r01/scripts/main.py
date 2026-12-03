#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for the literature-knowledge-graph Skill.

Run from the Skill root directory. Standard library only. The Agent drives the
pipeline through four subcommands:

  init       Discover inputs and write a valid partial result.json skeleton
             FIRST, within the first minutes of the run (before reading papers).
  check      Validate the draft JSONL files without writing outputs.
  assemble   Validate + export all artifacts and write result.json.
  finalize   Same as assemble, plus a compact pass/fail self-check summary.

Defaults: --input /input  --output /app/output  --work /app/work
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as C  # noqa: E402

COMMON = argparse.ArgumentParser(add_help=False)
COMMON.add_argument("--input", default=C.DEFAULT_INPUT,
                    help="input directory (default /input)")
COMMON.add_argument("--output", default=C.DEFAULT_OUTPUT,
                    help="output directory (default /app/output)")
COMMON.add_argument("--work", default=C.DEFAULT_WORK,
                    help="draft/work directory (default /app/work)")


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Literature knowledge-graph Skill orchestrator (evidence-first).")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", parents=[COMMON],
                   help="write a valid partial result skeleton immediately")
    sub.add_parser("check", parents=[COMMON],
                   help="validate draft JSONL files, no output written")
    sub.add_parser("assemble", parents=[COMMON],
                   help="validate + export artifacts + write result.json")
    sub.add_parser("finalize", parents=[COMMON],
                   help="assemble + print self-check summary")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "init":
        skeleton, state = C.init_skeleton(args.input, args.output, args.work)
        print("init ok: case_id=%r contract_keys=%d input_files=%d status=%s"
              % (skeleton.get("case_id"), len(state.get("contract_keys") or []),
                 len(state.get("input_files") or []), skeleton.get("status")))
        return 0

    if args.command == "check":
        result = C.assemble(args.input, args.output, args.work, export=False)
        val = result.get("validation") or {}
        print("check ok: case_id=%r status=%r nodes=%d edges=%d alignments=%d "
              "queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
              % (result.get("case_id"), result.get("status"),
                 len(result.get("graph", {}).get("nodes", [])),
                 len(result.get("graph", {}).get("edges", [])),
                 len(result.get("alignments") or []),
                 len(result.get("queries") or []),
                 len(val.get("errors") or []),
                 len(val.get("warnings") or []),
                 len(val.get("bad_jsonl_lines") or [])))
        return 0

    label = "assemble" if args.command == "assemble" else "finalize"
    result, summary = C.finalize(args.input, args.output, args.work, label=label)
    print(summary)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # never let a failure crash the harness
        print("main.py crashed: %s" % exc, file=sys.stderr)
        sys.exit(0)
