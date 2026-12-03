#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cli.py -- thin command dispatcher for the deep-research skill.

Subcommands:
  discover   print the input inventory as JSON
  init       write an early valid result.json skeleton + run_state.json (P0 gate)
  append     append one typed record to the append-only ledger (--type/--file/--json)
  render     deterministically rebuild result.json from the ledger + run state
  report     emit report.md / evidence_map.json / decomposition.md / search_plan.md
  selfcheck  validate result.json, run quote integrity, print the coverage checklist

Common options (defaults match the runtime contract; also overridable by env):
  --input  INPUT_DIR   default /input  (env INPUT_DIR)
  --output OUTPUT_DIR  default /app/output  (env OUTPUT_DIR)
  --work   WORK_DIR    default /app/work  (env WORK_DIR)
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core as R


def add_common(parser):
    parser.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    parser.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    parser.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))


def out_path(args, name):
    return os.path.join(args.output, name)


def work_path(args, name):
    return os.path.join(args.work, name)


def load_state(args):
    obj, _, _ = R.load_json(work_path(args, "run_state.json"))
    return obj if isinstance(obj, dict) else {}


def cmd_discover(args):
    print(json.dumps(R.discover_input(args.input), ensure_ascii=False, indent=2))


def cmd_init(args):
    R.ensure_dir(args.output)
    R.ensure_dir(args.work)
    inv = R.discover_input(args.input)
    case_obj, errs, degs = None, [], []
    if inv.get("case_json"):
        case_obj, errs, degs = R.load_json(inv["case_json"])
    case_id = R.extract_case_id(case_obj) if isinstance(case_obj, dict) else ""
    contract = R.build_contract(case_obj if isinstance(case_obj, dict) else None)

    result_path = out_path(args, "result.json")
    summary = {
        "case_id": case_id,
        "contract_fields": sorted(contract.keys()),
        "wrote": False,
        "already_exists": False,
        "errors": [],
        "degradations": list(degs),
    }

    if os.path.exists(result_path):
        summary["already_exists"] = True
        existing, e2, _ = R.load_json(result_path)
        if not isinstance(existing, dict):
            result = R.new_skeleton(case_id, contract, note="repaired unreadable result.json")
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

    prior = load_state(args)
    started = prior.get("started_at") or R.epoch_now()
    state = {
        "case_id": case_id,
        "contract": contract,
        "inventory": inv,
        "started_at": started,
        "input_dir": args.input,
        "output_dir": args.output,
        "work_dir": args.work,
    }
    summary["errors"].extend(errs)
    summary["errors"].extend(R.write_json(work_path(args, "run_state.json"), state))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_append(args):
    errs, degs = [], []
    if args.file:
        rec, errs, degs = R.load_json(args.file)
    elif args.json:
        try:
            rec = json.loads(args.json)
        except json.JSONDecodeError as exc:
            rec, errs = None, ["inline JSON parse failed: %s" % exc]
    else:
        print(json.dumps({"ok": False, "errors": ["--file or --json is required"]},
                         ensure_ascii=False, indent=2))
        return

    if not isinstance(rec, dict):
        print(json.dumps({"ok": False, "errors": errs or ["record is not a JSON object"],
                          "degradations": degs}, ensure_ascii=False, indent=2))
        return
    if args.type and not rec.get("type"):
        rec["type"] = args.type

    ok, errs2, degs2 = R.append_ledger(args.work, rec)
    print(json.dumps({
        "ok": ok,
        "type": rec.get("type"),
        "errors": errs + errs2,
        "degradations": degs + degs2,
    }, ensure_ascii=False, indent=2))


def cmd_render(args):
    R.ensure_dir(args.output)
    R.ensure_dir(args.work)
    state = load_state(args)
    contract = state.get("contract") or {}
    case_id = state.get("case_id") or ""
    records, degs = R.load_ledger(args.work)
    result = R.project(case_id, contract, records, started_at=state.get("started_at"))
    result.setdefault("degradations", []).extend(degs)
    # Deduplicate consecutive identical render events to keep the log bounded.
    log = result.get("change_log", [])
    detail = "deterministic projection of %d ledger records" % len(records)
    if not (log and log[-1].get("action") == "render" and log[-1].get("detail") == detail):
        log.append({"ts": R.iso_now(), "action": "render", "detail": detail})
    errs = R.write_json(out_path(args, "result.json"), result)
    print(json.dumps({
        "ok": not errs,
        "records": len(records),
        "status": result["status"],
        "errors": errs,
        "degradations": degs,
    }, ensure_ascii=False, indent=2))


def cmd_report(args):
    R.ensure_dir(args.output)
    result, errs, degs = R.load_json(out_path(args, "result.json"))
    if not isinstance(result, dict):
        result = R.new_skeleton("", {})
    errs.extend(R.write_text(out_path(args, "report.md"), R.build_report(result)))
    errs.extend(R.write_text(out_path(args, "decomposition.md"), R.build_decomposition_md(result)))
    errs.extend(R.write_text(out_path(args, "search_plan.md"), R.build_search_plan_md(result)))
    emap = R.build_evidence_map(result, args.input, args.work)
    errs.extend(R.write_json(out_path(args, "evidence_map.json"), emap))
    print(json.dumps({"ok": not errs, "errors": errs, "degradations": degs},
                     ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    R.ensure_dir(args.output)
    result, errs, degs = R.load_json(out_path(args, "result.json"))
    if not isinstance(result, dict):
        result = R.new_skeleton("", {})
        errs.append("result.json missing or unparseable during selfcheck")
    contract = load_state(args).get("contract") or {}
    issues = R.validate(result, contract)
    emap = R.build_evidence_map(result, args.input, args.work)
    for item in emap["quote_integrity"]["failed"]:
        sev = "warn" if item.get("status") == "source_unreadable" else "error"
        issues.append((sev, "V11", "quote integrity %s: %s" % (item.get("id"), item.get("status"))))
    checks = R.checklist(issues)
    errs.extend(R.write_text(out_path(args, "selfcheck.md"), R.build_selfcheck_md(issues, checks, emap)))

    for name, desc, passed in checks:
        print("- [%s] %s：%s" % ("x" if passed else " ", name, desc))
    n_err = sum(1 for i in issues if i[0] == "error")
    n_warn = sum(1 for i in issues if i[0] == "warn")
    print("结论: %s (%d errors, %d warnings)" % ("PASS" if n_err == 0 else "FAIL", n_err, n_warn))
    if degs:
        print("degradations: %d" % len(degs))


def build_parser():
    parser = argparse.ArgumentParser(description="deep-research ledger runtime")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="print input inventory")
    add_common(p)
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("init", help="write skeleton result.json + run_state.json")
    add_common(p)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("append", help="append one ledger record")
    add_common(p)
    p.add_argument("--type", choices=list(R.RECORD_TYPES), help="record type override")
    p.add_argument("--file", help="path to a JSON record file")
    p.add_argument("--json", help="inline JSON record")
    p.set_defaults(func=cmd_append)

    p = sub.add_parser("render", help="rebuild result.json from the ledger")
    add_common(p)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("report", help="emit report.md + evidence_map.json + work notes")
    add_common(p)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("selfcheck", help="validate result.json and run quote integrity")
    add_common(p)
    p.set_defaults(func=cmd_selfcheck)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
