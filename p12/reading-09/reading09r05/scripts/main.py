#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI entry point for the ``evidence-bound-literature-graph`` Skill.

Run from the Skill root directory::

    python3 -B scripts/main.py --help
    python3 -B scripts/main.py init
    python3 -B scripts/main.py inspect
    python3 -B scripts/main.py check
    python3 -B scripts/main.py assemble
    python3 -B scripts/main.py finalize

Standard library only. The deterministic machinery lives in ``core_impl.py``;
this file is a thin argument/dispatch layer.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as C  # noqa: E402


def _add_io_args(p):
    p.add_argument("--input", default=C.DEFAULT_INPUT,
                   help="input directory (default %s)" % C.DEFAULT_INPUT)
    p.add_argument("--output", default=C.DEFAULT_OUTPUT,
                   help="output directory (default %s)" % C.DEFAULT_OUTPUT)
    p.add_argument("--work", default=C.DEFAULT_WORK,
                   help="scratch directory (default %s)" % C.DEFAULT_WORK)


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Evidence-bound literature knowledge graph Skill orchestrator.",
    )
    _add_io_args(p)
    sub = p.add_subparsers(dest="command", required=True)

    commands = {
        "init": "discover inputs and write a valid partial result.json skeleton",
        "inspect": "print discovered inputs and the expanded output contract",
        "check": "validate draft files without writing outputs",
        "assemble": "validate, export artifacts, and write the final result.json",
        "finalize": "assemble then print the self-check summary",
    }
    for name, help_ in commands.items():
        sp = sub.add_parser(name, help=help_)
        _add_io_args(sp)
    return p


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # --help / argparse usage error
        return int(exc.code or 0)
    if args.command == "init":
        return C.cmd_init(args)
    if args.command == "inspect":
        return C.cmd_inspect(args)
    if args.command == "check":
        return C.cmd_check(args)
    if args.command == "assemble":
        return C.cmd_assemble(args)
    if args.command == "finalize":
        return C.cmd_finalize(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
