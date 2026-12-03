#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — deep-research skill runtime CLI (standard library only).

Subcommands:
  discover    print the input inventory as JSON
  skeleton    write an early valid result.json + /app/work/run_state.json
  merge       deep-merge a payload JSON into result.json (incremental, audited)
  finalize    assemble result.json, report.md, evidence_map.json, contract_report.json
  selfcheck   validate result.json, output_contract alignment, evidence, coverage

Common options (defaults match the runtime contract):
  --input   INPUT_DIR    default /input    (env INPUT_DIR)
  --output  OUTPUT_DIR   default /app/output (env OUTPUT_DIR)
  --work    WORK_DIR     default /app/work  (env WORK_DIR)
"""

import argparse
import copy
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as R


def add_common(parser):
    parser.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    parser.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    parser.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))


def result_path(args):
    return os.path.join(args.output, "result.json")


def work_path(args, name):
    return os.path.join(args.work, name)


def _state(args, case_id, contract, contract_key, inv):
    return {
        "case_id": case_id,
        "contract": contract,
        "contract_key": contract_key,
        "inventory": inv,
        "started_at": R.epoch_now(),
        "input_dir": args.input,
        "output_dir": args.output,
        "work_dir": args.work,
    }


def cmd_discover(args):
    print(json.dumps(R.discover_input(args.input), ensure_ascii=False, indent=2))


def cmd_skeleton(args):
    R.ensure_dir(args.output)
    R.ensure_dir(args.work)
    inv = R.discover_input(args.input)
    case_obj, errs, degs = None, [], []
    case_id, contract, contract_key = "", copy.deepcopy(R.DEFAULT_CONTRACT), None
    if inv.get("case_json"):
        case_obj, errs, degs = R.load_json(os.path.join(args.input, inv["case_json"]))
        if isinstance(case_obj, dict):
            case_id = R.extract_case_id(case_obj)
            contract, contract_key = R.build_contract(case_obj)

    rp = result_path(args)
    summary = {
        "case_id": case_id,
        "contract_key": contract_key,
        "contract_leaves": len(R.contract_leaves(contract)),
        "already_exists": False,
        "wrote": False,
        "errors": [],
        "degradations": [],
    }

    if os.path.isfile(rp):
        existing, e2, _d2 = R.load_json(rp)
        summary["errors"].extend(e2)
        if isinstance(existing, dict):
            summary["already_exists"] = True
            result = R.ensure_contract_alignment(existing, contract, case_id)
            summary["errors"].extend(R.write_json(rp, result))
            summary["wrote"] = not summary["errors"]
        else:
            result = R.new_skeleton(case_id, contract, note="repaired unreadable result.json")
            summary["errors"].extend(R.write_json(rp, result))
            summary["wrote"] = not summary["errors"]
    else:
        note = "early partial skeleton before research begins"
        if not inv["exists"] or inv["total_files"] == 0:
            note = "empty input directory; no materials found"
        result = R.new_skeleton(case_id, contract, note=note)
        if not inv["exists"] or inv["total_files"] == 0:
            result["status"] = R.STATUS_INSUFFICIENT
            result.setdefault("limitations", []).append(
                "no case.json/task.md/materials found under %s" % args.input)
        elif inv.get("case_json") and not isinstance(case_obj, dict):
            result["status"] = R.STATUS_INPUT_ERROR
            result.setdefault("limitations", []).append(
                "case.json present but unparseable; contract fields fall back to defaults")
        result["errors"] = list(errs)
        result["degradations"] = list(degs)
        summary["errors"].extend(R.write_json(rp, result))
        summary["wrote"] = not summary["errors"]

    state = _state(args, case_id, contract, contract_key, inv)
    summary["errors"].extend(errs)
    summary["degradations"].extend(degs)
    summary["errors"].extend(R.write_json(work_path(args, "run_state.json"), state))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_merge(args):
    payload, perrs, pdegs = R.load_json(args.payload)
    if not isinstance(payload, dict):
        print(json.dumps({
            "ok": False,
            "errors": perrs or ["payload not a JSON object"],
            "degradations": pdegs,
        }, ensure_ascii=False, indent=2))
        return

    rp = result_path(args)
    result, _e2, _d2 = R.load_json(rp)
    state = R.load_run_state(work_path(args, "run_state.json")) or {}
    contract = state.get("contract") if isinstance(state, dict) else None
    case_id = state.get("case_id") if isinstance(state, dict) else ""
    if not isinstance(result, dict):
        result = R.new_skeleton(
            case_id or R.extract_case_id(payload),
            contract if isinstance(contract, dict) else copy.deepcopy(R.DEFAULT_CONTRACT),
            note="created during merge")

    before = copy.deepcopy(result)
    result = R.deep_merge(result, payload)
    changed = R.changed_paths(before, result)
    if isinstance(contract, dict):
        result = R.ensure_contract_alignment(result, contract, case_id)
    else:
        result = R.ensure_meta(result)
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "merge",
        "detail": "merged payload %s (%d path(s) changed)" % (os.path.basename(args.payload), len(changed)),
        "field_paths": changed,
    })
    errs = R.write_json(rp, result)
    print(json.dumps({
        "ok": not errs,
        "errors": errs,
        "degradations": pdegs + _d2,
        "changed_paths": changed,
    }, ensure_ascii=False, indent=2))


def cmd_finalize(args):
    rp = result_path(args)
    result, errs, degs = R.load_json(rp)
    state = R.load_run_state(work_path(args, "run_state.json")) or {}
    contract = state.get("contract") if isinstance(state, dict) else None
    case_id = state.get("case_id") if isinstance(state, dict) else ""
    if not isinstance(result, dict):
        result = R.new_skeleton(
            case_id,
            contract if isinstance(contract, dict) else copy.deepcopy(R.DEFAULT_CONTRACT),
            note="created during finalize")
    if not isinstance(contract, dict):
        contract = copy.deepcopy(R.DEFAULT_CONTRACT)
    result = R.ensure_contract_alignment(result, contract, case_id)

    started = float(state.get("started_at", R.epoch_now()))
    result["runtime_seconds"] = round(max(0.0, R.epoch_now() - started), 1)
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "finalize",
        "detail": "assembled report + evidence_map + contract_report",
        "field_paths": ["runtime_seconds"],
    })
    errs.extend(R.write_json(rp, result))

    emap = R.build_evidence_map(result, args.input)
    errs.extend(R.write_json(os.path.join(args.output, "evidence_map.json"), emap))
    report = R.build_contract_report(result, contract)
    errs.extend(R.write_json(os.path.join(args.output, "contract_report.json"), report))
    errs.extend(R.write_text(os.path.join(args.output, "report.md"), R.build_report_md(result, report)))

    for name in ("decomposition.md", "search_plan.md", "evidence_cards.jsonl"):
        src = work_path(args, name)
        if os.path.isfile(src):
            try:
                shutil.copyfile(src, os.path.join(args.output, name))
            except OSError as exc:
                errs.append("copy %s failed: %s" % (name, exc))

    print(json.dumps({
        "ok": not errs,
        "errors": errs,
        "degradations": degs,
        "contract_compliance": report.get("compliance"),
        "contract_leaves": report.get("contract_leaf_count"),
    }, ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    rp = result_path(args)
    result, errs, _degs = R.load_json(rp)
    state = R.load_run_state(work_path(args, "run_state.json")) or {}
    contract = state.get("contract") if isinstance(state, dict) else None
    if not isinstance(result, dict):
        result = {}
    if not isinstance(contract, dict):
        contract = copy.deepcopy(R.DEFAULT_CONTRACT)
    checks = R.run_checks(result, contract)
    errs.extend(R.write_text(os.path.join(args.output, "selfcheck.md"),
                             R.build_selfcheck_md(checks, result)))
    verdict = "PASS" if all(c["pass"] for c in checks) else "FAIL"
    print("结论: %s" % verdict)
    print(json.dumps({"passed": verdict == "PASS", "checks": checks, "errors": errs},
                     ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("discover", help="print the input inventory")
    add_common(p)
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("skeleton", help="write an early valid result.json")
    add_common(p)
    p.set_defaults(func=cmd_skeleton)

    p = sub.add_parser("merge", help="deep-merge a payload into result.json")
    add_common(p)
    p.add_argument("--payload", required=True, help="path to payload JSON")
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("finalize", help="assemble report + evidence_map + contract_report")
    add_common(p)
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("selfcheck", help="validate result and print the checklist")
    add_common(p)
    p.set_defaults(func=cmd_selfcheck)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
