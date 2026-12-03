#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — CLI entry for the de-hedging revision skill (pure standard library).

Subcommands and their place in the 900s / 64-request budget are documented in
SKILL.md. This script produces no scientific content; it only bootstraps the
skeleton, validates evidence, checks consistency, merges reports and self-tests.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="De-hedging revision skill: bootstrap / evidence / check / merge / selfcheck",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="first-3-minutes: write partial result skeleton + material index")
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")

    p = sub.add_parser("evidence", help="validate evidence records (locator + verbatim quotes)")
    p.add_argument("--result", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--work", default="/app/work")

    p = sub.add_parser("check", help="consistency / protect-list / honesty check")
    p.add_argument("--result", required=True)
    p.add_argument("--index", default=None)
    p.add_argument("--work", default="/app/work")

    p = sub.add_parser("merge", help="merge reports back into result.json")
    p.add_argument("--result", required=True)
    p.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="minimal fixture self-check, exit code 0 = pass")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        rep = core_impl.validate_evidence(args.result, args.index, args.work)
        core_impl.write_json(os.path.join(args.work, "evidence_report.json"), rep)
        _p(rep)
    elif args.cmd == "check":
        idx = args.index or os.path.join(args.work, "material_index.json")
        rep = core_impl.check_consistency(args.result, idx, args.work)
        core_impl.write_json(os.path.join(args.work, "check_report.json"), rep)
        _p(rep)
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
