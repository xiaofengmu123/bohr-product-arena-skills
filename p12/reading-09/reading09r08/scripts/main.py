#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for the literature-knowledge-graph Skill.

Run from the Skill root directory. Standard library only.

Subcommands
-----------
init       Discover inputs and write a valid partial ``result.json`` skeleton.
           Call this FIRST, within the first minutes of a run.
assemble   Read the Agent's draft JSONL files, validate, export artifacts,
           and write the final ``result.json``. Idempotent; safe to re-run.
finalize   Same as assemble, then print a compact pass/fail self-check.
check      Validate the drafts without writing outputs (exit 0).
selftest   Run robustness scenarios and artifact validation (exit 0 = all pass).

Defaults: --input /input  --output /app/output  --work /app/work
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core  # noqa: E402


def _default(name, value):
    return os.environ.get("SKILL_%s" % name.upper()) or value


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Build an evidence-bound literature knowledge graph from "
                    "a batch of papers; validate and export reviewable artifacts.",
    )
    p.add_argument("command", nargs="?", default="check",
                   choices=["init", "check", "assemble", "finalize", "selftest"],
                   help="operation to run (default: check)")
    p.add_argument("--input", default=_default("input", "/input"),
                   help="input directory (default: /input)")
    p.add_argument("--output", default=_default("output", "/app/output"),
                   help="output directory (default: /app/output)")
    p.add_argument("--work", default=_default("work", "/app/work"),
                   help="working/draft directory (default: /app/work)")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "selftest":
        import selftest
        return selftest.run()
    if args.command == "init":
        return core.cmd_init(args.input, args.output, args.work)
    if args.command == "check":
        return core.cmd_check(args.input, args.work)
    if args.command == "assemble":
        return core.cmd_assemble(args.input, args.output, args.work)
    if args.command == "finalize":
        return core.cmd_finalize(args.input, args.output, args.work)
    return 0


if __name__ == "__main__":
    sys.exit(main())
