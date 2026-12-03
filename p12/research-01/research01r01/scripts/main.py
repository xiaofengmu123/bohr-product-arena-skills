#!/usr/bin/env python3
"""main.py — deep-research skill runtime CLI (standard library only).

Subcommands:
  discover    print the input inventory as JSON
  skeleton    write an early valid result.json + /app/work/run_state.json
  merge       deep-merge a payload JSON into result.json (incremental update)
  finalize    assemble result.json, report.md, evidence_map.json; copy work notes
  selfcheck   validate result.json and print the coverage checklist

Common options (defaults match the runtime contract):
  --input  INPUT_DIR   default /input
  --output OUTPUT_DIR  default /app/output
  --work   WORK_DIR    default /app/work
"""

import argparse
import copy
import json
import os
import shutil
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError, OSError):
        pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as R


def add_common(parser):
    parser.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    parser.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    parser.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))


def out_path(args, name):
    return os.path.join(args.output, name)


def work_path(args, name):
    return os.path.join(args.work, name)


def _run_state(args, case_id, contract, inv):
    return {
        "case_id": case_id,
        "contract": contract,
        "inventory": inv,
        "started_at": R.epoch_now(),
        "input_dir": args.input,
        "output_dir": args.output,
        "work_dir": args.work,
    }


def _load_run_state(args):
    obj, _, _ = R.load_json(work_path(args, "run_state.json"))
    return obj if isinstance(obj, dict) else None


def cmd_discover(args):
    print(json.dumps(R.discover_input(args.input), ensure_ascii=False, indent=2))


def cmd_skeleton(args):
    R.ensure_dir(args.output)
    R.ensure_dir(args.work)
    inv = R.discover_input(args.input)
    case_obj, errs, degs = (None, [], [])
    if inv.get("case_json"):
        case_obj, errs, degs = R.load_json(inv["case_json"])
    case_id = R.extract_case_id(case_obj) if isinstance(case_obj, dict) else ""
    contract = R.build_contract(case_obj if isinstance(case_obj, dict) else None)

    result_path = out_path(args, "result.json")
    summary = {
        "case_id": case_id,
        "contract_fields": sorted(contract.keys()),
        "wrote": False, "already_exists": False,
        "errors": [], "degradations": [],
    }

    if os.path.exists(result_path):
        summary["already_exists"] = True
        existing, e2, _ = R.load_json(result_path)
        if not isinstance(existing, dict):
            result = R.new_skeleton(case_id, contract,
                                    note="repaired unreadable result.json")
            summary["errors"].extend(R.write_json(result_path, result))
            summary["wrote"] = True
    else:
        note = "skeleton before research begins"
        if not inv["exists"] or inv["total_files"] == 0:
            note = "empty input directory; no materials found"
        result = R.new_skeleton(case_id, contract, note=note)
        result["errors"] = list(errs)
        result["degradations"] = list(degs)
        if not inv["exists"] or inv["total_files"] == 0:
            result["status"] = R.STATUS_INSUFFICIENT
            result.setdefault("limitations", []).append(
                "no case.json/task.md/materials found under %s" % args.input)
        elif inv.get("case_json") and not isinstance(case_obj, dict):
            result["status"] = R.STATUS_INPUT_ERROR
            result.setdefault("limitations", []).append(
                "case.json present but unparseable; contract fields fall back to defaults")
        summary["errors"].extend(R.write_json(result_path, result))
        summary["wrote"] = not summary["errors"]

    state = _run_state(args, case_id, contract, inv)
    summary["errors"].extend(errs)
    summary["degradations"].extend(degs)
    summary["errors"].extend(R.write_json(work_path(args, "run_state.json"), state))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_merge(args):
    result_path = out_path(args, "result.json")
    payload, errs, degs = R.load_json(args.payload)
    if not isinstance(payload, dict):
        print(json.dumps({
            "ok": False,
            "errors": errs or ["payload not a JSON object"],
            "degradations": degs,
        }, ensure_ascii=False, indent=2))
        return

    result, _e2, _d2 = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        contract = state.get("contract") or copy.deepcopy({})
        case_id = state.get("case_id") or R.extract_case_id(payload)
        result = R.new_skeleton(case_id, contract, note="created during merge")

    result = R.deep_merge(result, payload)
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "merge",
        "detail": "merged payload %s" % os.path.basename(args.payload),
    })
    errs.extend(R.write_json(result_path, result))
    print(json.dumps({"ok": not errs, "errors": errs,
                      "degradations": degs + _d2}, ensure_ascii=False, indent=2))


def _copy_work_notes(args):
    copied = []
    for name in ("decomposition.md", "search_plan.md", "tool_calls.jsonl",
                 "evidence_cards.jsonl"):
        src = work_path(args, name)
        if os.path.isfile(src):
            dst = out_path(args, name)
            try:
                shutil.copyfile(src, dst)
                copied.append(name)
            except OSError as exc:
                pass
    return copied


def cmd_finalize(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        result = R.new_skeleton(state.get("case_id") or "",
                                state.get("contract") or {},
                                note="created during finalize")
    state = _load_run_state(args) or {}
    started = float(state.get("started_at", R.epoch_now()))
    result.setdefault("runtime_seconds", round(max(0.0, R.epoch_now() - started), 1))
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "finalize",
        "detail": "assembled report + evidence_map",
    })

    emap = R.build_evidence_map(result, args.input, args.work)
    result, degraded = R.apply_quote_degradation(result, emap)
    if degraded:
        emap = R.build_evidence_map(result, args.input, args.work)

    errs.extend(R.write_json(result_path, result))
    errs.extend(R.write_json(out_path(args, "evidence_map.json"), emap))

    state_contract = state.get("contract") or R.build_contract(result)
    sc_report = R.run_selfcheck(result, state_contract, args.input, args.work)
    sc_text = "# 自检报告\n\n" + R.format_selfcheck(sc_report)
    try:
        R.ensure_dir(args.output)
        with open(out_path(args, "selfcheck.md"), "w", encoding="utf-8") as fh:
            fh.write(sc_text)
    except OSError as exc:
        errs.append("write selfcheck.md failed: %s" % exc)

    report = R.build_report(result)
    try:
        R.ensure_dir(args.output)
        with open(out_path(args, "report.md"), "w", encoding="utf-8") as fh:
            fh.write(report)
    except OSError as exc:
        errs.append("write report.md failed: %s" % exc)

    copied = _copy_work_notes(args)
    print(json.dumps({
        "ok": not errs, "errors": errs, "degradations": degs,
        "quote_integrity": emap.get("quote_integrity"),
        "degraded_conclusions": degraded, "copied_notes": copied,
    }, ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    result, errs, degs = R.load_json(out_path(args, "result.json"))
    if not isinstance(result, dict):
        result = {}
        errs.append("result.json missing or unparseable")
    state = _load_run_state(args) or {}
    contract = state.get("contract") or R.build_contract(result)
    report = R.run_selfcheck(result, contract, args.input, args.work)
    print(R.format_selfcheck(report))
    if errs:
        print("加载告警: %s" % "; ".join(errs))
    # Reliability: always exit 0 so a partial artifact never crashes the harness.
    sys.exit(0)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="main.py", description="deep-research evidence skill runtime CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="print input inventory")
    add_common(p)
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("skeleton", help="write early partial result.json + run_state")
    add_common(p)
    p.set_defaults(func=cmd_skeleton)

    p = sub.add_parser("merge", help="deep-merge a payload JSON into result.json")
    add_common(p)
    p.add_argument("--payload", required=True, help="path to payload JSON")
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("finalize", help="assemble report.md + evidence_map.json")
    add_common(p)
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("selfcheck", help="validate and print checklist")
    add_common(p)
    p.set_defaults(func=cmd_selfcheck)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
