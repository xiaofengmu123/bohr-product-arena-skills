#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for the literature-graph-builder Skill.

Run from the Skill root (paths are resolved relative to this file for the
`core` import; --input/--output/--work default to the runtime contract).

Subcommands:
  init       Discover inputs and write a valid partial result.json skeleton.
             Call FIRST, within the first minutes of the run.
  check      Validate the draft JSONL files without writing outputs.
  assemble   Validate + export all artifacts + write final result.json.
  finalize   Same as assemble, then print a compact pass/fail self-check.

Defaults: --input /input  --output /app/output  --work /app/work
Standard library only.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core  # noqa: E402


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Build an evidence-bound literature knowledge graph.",
    )
    p.add_argument("command", choices=["init", "check", "assemble", "finalize"])
    p.add_argument("--input", default="/input", help="input directory")
    p.add_argument("--output", default="/app/output", help="output directory")
    p.add_argument("--work", default="/app/work", help="draft/work directory")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "init":
        core.init(args.input, args.output, args.work)
    elif args.command == "check":
        core.check(args.input, args.work)
    elif args.command == "assemble":
        core.assemble(args.input, args.output, args.work, finalize=False)
    elif args.command == "finalize":
        core.assemble(args.input, args.output, args.work, finalize=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
