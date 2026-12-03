#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for the literature knowledge-graph Skill.

Run from the Skill root directory (all paths are resolved relative to the
current working directory). Standard library only.

Subcommands
-----------
init        Discover inputs and write a valid partial ``result.json`` skeleton
            plus a ``state.json`` budget plan. Call FIRST, within 3 minutes.
check       Validate draft JSONL files without writing any output.
assemble    Validate, canonicalise merges, export all artifacts and write the
            final ``result.json``. Idempotent; safe to call repeatedly.
finalize    ``assemble`` + a compact self-check summary.
checkpoint  Record a phase transition / note in ``state.json`` (budget tracking).
status      Print elapsed time, remaining budget and a validation summary.
selftest    Run ``scripts/selftest.py`` (synthetic end-to-end robustness test).

Defaults: --input /input  --output /app/output  --work /app/work
Budget:   --budget 900 (seconds)  --max-requests 64
"""

import argparse
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as C  # noqa: E402


DEFAULT_BUDGET_S = 900
DEFAULT_MAX_REQUESTS = 64

# Phase plan: the 900 s / 64 request budget, front-loaded with an early
# partial-result skeleton. The Agent must have a legal result.json on disk
# before 180 s; every later step only improves it incrementally.
PHASE_PLAN = [
    {"phase": "phase0_skeleton", "start_s": 0, "end_s": 180, "requests": "0-2",
     "goal": "scan /input, read case.json, run init, land partial result.json"},
    {"phase": "phase1_build", "start_s": 180, "end_s": 360, "requests": "4-10",
     "goal": "read task.md+manifest+material index, append nodes/edges JSONL"},
    {"phase": "phase2_align_query", "start_s": 360, "end_s": 660,
     "requests": "20-40",
     "goal": "cross-paper alignments + >=3 executed queries + meta.json"},
    {"phase": "phase3_validate_export", "start_s": 660, "end_s": 840,
     "requests": "2-5",
     "goal": "check -> fix -> assemble (export all artifacts)"},
    {"phase": "phase4_selftest", "start_s": 840, "end_s": 900, "requests": "0-2",
     "goal": "run selftest / checklist, write limitations, finalize"},
]


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _state_path(work_dir):
    return os.path.join(work_dir, "state.json")


def _read_state(work_dir):
    return C.load_json(_state_path(work_dir)) or {}


def _elapsed(state):
    started = state.get("started_at")
    if not started:
        return None
    try:
        return time.time() - datetime.fromisoformat(started).timestamp()
    except (ValueError, OSError):
        return None


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_init(args):
    C.ensure_dir(args.output)
    C.ensure_dir(args.work)
    case_id, contract_keys, case_present, case_ok = C.load_case(args.input)
    found = C.discover_inputs(args.input)

    skeleton = {
        "case_id": case_id,
        "status": "in_progress",
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "change_log": [{
            "ts": C.now_iso(), "event": "init",
            "note": "skeleton written before analysis; partial by design",
        }],
    }
    for key in contract_keys:
        skeleton[key] = [] if key.lower() in C.LISTISH_KEYS else None

    C.write_json(os.path.join(args.output, "result.json"), skeleton)

    state = {
        "case_id": case_id,
        "started_at": C.now_iso(),
        "budget_seconds": args.budget,
        "max_requests": args.max_requests,
        "phase_plan": PHASE_PLAN,
        "last_phase": "phase0_skeleton",
        "input_files": found,
        "log": [{"ts": C.now_iso(), "event": "init",
                 "note": f"case_id={case_id} contract_keys={contract_keys}"}],
    }
    C.write_json(_state_path(args.work), state)

    print(f"init ok: case_id='{case_id}' contract_keys={contract_keys} "
          f"input_files={len(found)}")
    print("legal partial result.json written to "
          f"{os.path.join(args.output, 'result.json')}")


def cmd_check(args):
    v = C.run_validation(args.input, args.work)
    status = C.resolve_status(v["case_present"], v["case_ok"], len(v["nodes"]),
                              len(v["corpus"]["paragraphs"]), v["errors"],
                              len(v["bad_jsonl"]))
    print(f"check: status='{status}' nodes={len(v['nodes'])} "
          f"edges={len(v['edges'])} alignments={len(v['alignments'])} "
          f"queries={len(v['queries'])}")
    print(f"       ERRORS={len(v['errors'])} WARNINGS={len(v['warnings'])} "
          f"bad_jsonl={len(v['bad_jsonl'])}")
    for msg in v["errors"]:
        print(f"  E: {msg}")
    for msg in v["warnings"]:
        print(f"  W: {msg}")


def cmd_assemble(args):
    state = _read_state(args.work)
    summary = C.assemble(args.input, args.output, args.work,
                         budget_seconds=args.budget,
                         max_requests=args.max_requests,
                         started_at=state.get("started_at"))
    print("assemble ok: case_id='{case_id}' status='{status}' nodes={nodes} "
          "edges={edges} alignments={alignments} queries={queries} "
          "ERRORS={errors} WARNINGS={warnings} bad_jsonl={bad_jsonl}".format(
              **summary))


def cmd_finalize(args):
    cmd_assemble(args)
    print("finalize: self-check summary")
    result = C.load_json(os.path.join(args.output, "result.json")) or {}
    status = result.get("status")
    contract = {k: v for k, v in result.items()
                if k not in ("case_id", "status", "sources", "uncertainty",
                             "limitations", "pending_human", "change_log",
                             "validation", "runtime")}
    checks = {
        "case_id_present": bool(result.get("case_id")),
        "status_valid": status in C.STATUSES,
        "contract_keys_filled": all(k in result for k in contract),
        "graph_nonempty": isinstance(result.get("graph"), dict)
        and bool(result.get("graph", {}).get("nodes")),
        "queries_at_least_3": len(result.get("queries", [])) >= 3,
        "no_errors": not result.get("validation", {}).get("errors"),
    }
    for name, passed in checks.items():
        print(f"  [{'x' if passed else ' '}] {name}")
    print("finalize done")


def cmd_checkpoint(args):
    state = _read_state(args.work)
    if not state:
        print("checkpoint: no state.json; run init first")
        return
    state.setdefault("log", [])
    state["last_phase"] = args.phase
    state["log"].append({
        "ts": C.now_iso(), "event": "checkpoint", "phase": args.phase,
        "note": args.note or "",
    })
    C.write_json(_state_path(args.work), state)
    elapsed = _elapsed(state)
    if elapsed is not None:
        remaining = max(0, args.budget - elapsed)
        print(f"checkpoint: phase='{args.phase}' elapsed={elapsed:.0f}s "
              f"remaining_budget={remaining:.0f}s max_requests={args.max_requests}")
    else:
        print(f"checkpoint: phase='{args.phase}'")


def cmd_status(args):
    state = _read_state(args.work)
    if not state:
        print("status: no state.json (run init first)")
        return
    elapsed = _elapsed(state)
    budget = state.get("budget_seconds", args.budget)
    remaining = None if elapsed is None else max(0, budget - elapsed)
    print(f"status: case_id='{state.get('case_id')}' "
          f"last_phase='{state.get('last_phase')}'")
    if remaining is not None:
        print(f"        elapsed={elapsed:.0f}s remaining={remaining:.0f}s "
              f"budget={budget}s max_requests={state.get('max_requests', args.max_requests)}")
    v = C.run_validation(args.input, args.work)
    print(f"        nodes={len(v['nodes'])} edges={len(v['edges'])} "
          f"alignments={len(v['alignments'])} queries={len(v['queries'])} "
          f"ERRORS={len(v['errors'])} WARNINGS={len(v['warnings'])}")
    for msg in v["errors"][:5]:
        print(f"  E: {msg}")


def cmd_selftest(args):
    selftest = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "selftest.py")
    if not os.path.isfile(selftest):
        print("selftest: scripts/selftest.py not found")
        return
    import subprocess
    code = subprocess.call([sys.executable, "-B", selftest,
                            "--budget", str(args.budget),
                            "--max-requests", str(args.max_requests)])
    print(f"selftest exit code: {code}")
    sys.exit(code)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--output", default="/app/output")
    common.add_argument("--work", default="/app/work")
    common.add_argument("--budget", type=int, default=DEFAULT_BUDGET_S)
    common.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)

    parser = argparse.ArgumentParser(
        description="Literature knowledge-graph Skill orchestrator",
        parents=[common])
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("init", parents=[common], help="write partial skeleton")
    sub.add_parser("check", parents=[common], help="validate drafts, no write")
    sub.add_parser("assemble", parents=[common], help="validate + export")
    sub.add_parser("finalize", parents=[common], help="assemble + self-check")
    cp = sub.add_parser("checkpoint", parents=[common],
                        help="record a phase transition")
    cp.add_argument("phase")
    cp.add_argument("note", nargs="?", default="")
    sub.add_parser("status", parents=[common], help="budget + validation")
    sub.add_parser("selftest", parents=[common], help="run robustness self-test")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {
        "init": cmd_init,
        "check": cmd_check,
        "assemble": cmd_assemble,
        "finalize": cmd_finalize,
        "checkpoint": cmd_checkpoint,
        "status": cmd_status,
        "selftest": cmd_selftest,
    }
    if args.command not in handlers:
        build_parser().print_help()
        return 1
    handlers[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
