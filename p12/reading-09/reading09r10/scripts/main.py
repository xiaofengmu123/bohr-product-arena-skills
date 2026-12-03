#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Thin CLI entry for the provenance-ledger literature graph Skill.

Run from the Skill root directory.  All logic lives in core_impl.py.

Subcommands:
  init      Discover inputs and write a valid partial result.json skeleton.
            Call FIRST, within the first minutes of the run.
  check     Validate the draft ledger without writing any output (exit 0).
  assemble  Validate + derive + export all artifacts. Safe to run repeatedly.
  finalize  Same as assemble, plus a compact self-check summary.
  status    Print current ledger/skeleton state.

Defaults: --input /input  --output /app/output  --work /app/work
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as C  # noqa: E402


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Provenance-ledger literature knowledge graph Skill.",
    )
    p.add_argument("command", nargs="?", default="check",
                   choices=["init", "check", "assemble", "finalize", "status"],
                   help="operation to run (default: check)")
    p.add_argument("--input", default="/input",
                   help="input directory (default: /input)")
    p.add_argument("--output", default="/app/output",
                   help="output directory (default: /app/output)")
    p.add_argument("--work", default="/app/work",
                   help="work directory (default: /app/work)")
    return p


def cmd_status(args):
    state_path = os.path.join(args.work, "state.json")
    state = C.load_json(state_path) if os.path.isfile(state_path) else {}
    ledger_path = os.path.join(args.work, "ledger.jsonl")
    n = 0
    if os.path.isfile(ledger_path):
        n = len([ln for ln in C.read_text(ledger_path).splitlines() if ln.strip()])
    result_path = os.path.join(args.output, "result.json")
    result = C.load_json(result_path) if os.path.isfile(result_path) else {}
    print(json.dumps({
        "case_id": state.get("case_id"),
        "contract_keys": state.get("contract_keys"),
        "ledger_lines": n,
        "result_status": (result or {}).get("status"),
    }, ensure_ascii=False))
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    fn = {
        "init": C.cmd_init,
        "check": C.cmd_check,
        "assemble": C.cmd_assemble,
        "finalize": C.cmd_finalize,
        "status": cmd_status,
    }[args.command]
    return fn(args)


if __name__ == "__main__":
    sys.exit(main())
