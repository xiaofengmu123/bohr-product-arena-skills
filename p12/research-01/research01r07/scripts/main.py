#!/usr/bin/env python3
"""main.py — deep-research skill runtime CLI (standard library only).

Subcommands
-----------
  discover    print the input inventory as JSON (exit 0 always)
  skeleton    write an early valid partial result.json + run_state.json
  merge       deep-merge a payload JSON into result.json (safe incremental update)
  finalize    assemble result.json + report.md + evidence_map.json; copy work notes
  selfcheck   validate result.json and print the coverage checklist
  trace       append one tool-call record to /app/work/run_trace.jsonl

Common options (defaults match the runtime contract):
  --input  INPUT_DIR   default /input
  --output OUTPUT_DIR  default /app/output
  --work   WORK_DIR    default /app/work

Exit-code contract
------------------
* 0: completed (including every *data* degradation — a valid partial/insufficient
     product was still written).
* 2: usage error (unknown subcommand, malformed --payload path).
* 1: internal catastrophic error only (no valid product could be produced).
"""

import argparse
import copy
import json
import os
import sys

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
    obj, _errs, _degs = R.load_json(work_path(args, "run_state.json"))
    return obj if isinstance(obj, dict) else None


def cmd_discover(args):
    print(json.dumps(R.discover_input(args.input), ensure_ascii=False, indent=2))


def cmd_skeleton(args):
    errs = R.ensure_dir(args.output)
    errs += R.ensure_dir(args.work)
    if errs:
        print(json.dumps({"ok": False, "errors": errs}, ensure_ascii=False, indent=2))
        return 1

    inv = R.discover_input(args.input)
    case_obj, case_errs, case_degs = (None, [], [])
    if inv.get("case_json"):
        case_obj, case_errs, case_degs = R.load_json(inv["case_json"])
    case_id = R.extract_case_id(case_obj) if isinstance(case_obj, dict) else ""
    contract = R.build_contract(case_obj if isinstance(case_obj, dict) else None)

    result_path = out_path(args, "result.json")
    summary = {
        "case_id": case_id,
        "contract_fields": sorted(contract.keys()),
        "wrote": False,
        "already_exists": False,
        "errors": [],
        "degradations": list(case_degs) + list(inv.get("degradations", [])),
    }

    if os.path.exists(result_path):
        # Incremental rule: never destroy an existing valid result. Repair only
        # when it is unreadable.
        summary["already_exists"] = True
        existing, e2, d2 = R.load_json(result_path)
        summary["degradations"] += d2
        if not isinstance(existing, dict):
            result = R.new_skeleton(case_id, contract, note="repaired unreadable result.json")
            result["errors"] = list(case_errs) + list(e2)
            result["degradations"] = summary["degradations"]
            werrs = R.write_json(result_path, result)
            summary["errors"] += werrs
            summary["wrote"] = not werrs
    else:
        note = "skeleton before research begins"
        if not inv["exists"] or inv["total_files"] == 0:
            note = "empty input directory; no materials found"
        result = R.new_skeleton(case_id, contract, note=note)
        result["errors"] = list(case_errs) + list(inv.get("errors", []))
        result["degradations"] = summary["degradations"]
        if not inv["exists"] or inv["total_files"] == 0:
            result["status"] = R.STATUS_INSUFFICIENT
            result.setdefault("limitations", []).append(
                "no case.json/task.md/materials found under %s" % args.input)
        elif inv.get("case_json") and not isinstance(case_obj, dict):
            result["status"] = R.STATUS_INPUT_ERROR
            result.setdefault("limitations", []).append(
                "case.json present but unparseable; contract fields fall back to core defaults")
        werrs = R.write_json(result_path, result)
        summary["errors"] += werrs
        summary["wrote"] = not werrs

    state = _run_state(args, case_id, contract, inv)
    summary["errors"] += list(case_errs)
    summary["errors"] += R.write_json(work_path(args, "run_state.json"), state)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_merge(args):
    payload, errs, degs = R.load_json(args.payload)
    if not isinstance(payload, dict):
        print(json.dumps({"ok": False,
                          "errors": errs or ["payload is not a JSON object"],
                          "degradations": degs}, ensure_ascii=False, indent=2))
        return 0  # data degradation, not a crash; the existing result is untouched

    result_path = out_path(args, "result.json")
    result, e2, d2 = R.load_json(result_path)
    if not isinstance(result, dict):
        # Self-heal from run_state so a merge never needs a fresh skeleton blindly.
        state = _load_run_state(args) or {}
        contract = state.get("contract") or copy.deepcopy({})
        case_id = state.get("case_id") or R.extract_case_id(payload)
        result = R.new_skeleton(case_id, contract, note="created during merge (self-heal)")

    result = R.deep_merge(result, payload)
    R.append_change_log(result, "merge",
                        "merged payload %s" % os.path.basename(args.payload))
    werrs = R.write_json(result_path, result)
    print(json.dumps({"ok": not werrs, "errors": errs + e2 + werrs,
                      "degradations": degs + d2}, ensure_ascii=False, indent=2))
    return 0 if not werrs else 1


def cmd_finalize(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        result = R.new_skeleton(
            state.get("case_id") or "",
            state.get("contract") or copy.deepcopy({}),
            note="created during finalize (self-heal)")
    state = _load_run_state(args) or {}
    started = float(state.get("started_at", R.epoch_now()))
    result["runtime_seconds"] = round(max(0.0, R.epoch_now() - started), 1)
    R.append_change_log(result, "finalize", "assembled report + evidence_map; copied work notes")

    emap = R.build_evidence_map(result, args.input)
    report = R.build_report(result)

    werrs = R.write_json(result_path, result)
    werrs += R.write_json(out_path(args, "evidence_map.json"), emap)
    werrs += R.write_text(out_path(args, "report.md"), report)

    # Copy editable work notes into the output directory for reproducibility.
    for name in ("decomposition.md", "search_plan.md", "evidence_cards.jsonl",
                 "run_trace.jsonl", "selfcheck.md"):
        src = work_path(args, name)
        if os.path.isfile(src):
            try:
                with open(src, "rb") as f:
                    data = f.read()
                R.write_text(out_path(args, name), data.decode("utf-8", errors="replace"))
            except OSError as e:
                werrs += ["cannot copy work note %s: %s" % (name, e)]

    print(json.dumps({"ok": not werrs, "errors": errs + werrs,
                      "degradations": degs,
                      "outputs": [p for p in os.listdir(args.output)
                                  if os.path.isfile(os.path.join(args.output, p))]},
                     ensure_ascii=False, indent=2))
    return 0 if not werrs else 1


def cmd_selfcheck(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        print("FAIL: result.json missing or not a JSON object at %s" % result_path)
        for e in errs:
            print("  error: %s" % e)
        return 1
    items = R.validate_result(result, args.input)
    fails = [i for i in items if i["level"] == "FAIL"]
    warns = [i for i in items if i["level"] == "WARN"]

    print("Self-check items:")
    for i in items:
        print("  [%s] %s %s" % (i["level"], i["code"], i["message"]))
    print("")
    print("Summary: %d PASS, %d WARN, %d FAIL" % (
        sum(1 for i in items if i["level"] == "PASS"), len(warns), len(fails)))
    if fails:
        print("结论: FAIL (%d errors)" % len(fails))
    else:
        print("结论: PASS")
    print("degradations: %d, load errors: %d" % (len(degs), len(errs)))
    return 0 if not fails else 1


def cmd_trace(args):
    errs = R.ensure_dir(args.work)
    record = {
        "ts": R.iso_now(),
        "kind": args.kind,
        "step": args.step,
        "action": args.action,
        "input": args.trace_input,
        "result": args.trace_result,
        "status": args.status,
        "detail": args.detail,
    }
    path = work_path(args, "run_trace.jsonl")
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as e:
        errs += ["cannot append trace: %s" % e]
    print(json.dumps({"ok": not errs, "errors": errs, "trace_path": path},
                     ensure_ascii=False, indent=2))
    return 0 if not errs else 1


def build_parser():
    parser = argparse.ArgumentParser(prog="main.py", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("discover", help="print input inventory")
    add_common(p)
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("skeleton", help="write early valid result.json + run_state")
    add_common(p)
    p.set_defaults(func=cmd_skeleton)

    p = sub.add_parser("merge", help="deep-merge a payload into result.json")
    add_common(p)
    p.add_argument("--payload", required=True, help="path to payload JSON")
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("finalize", help="assemble report + evidence_map; copy notes")
    add_common(p)
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("selfcheck", help="validate result.json")
    add_common(p)
    p.set_defaults(func=cmd_selfcheck)

    p = sub.add_parser("trace", help="append one tool-call record")
    add_common(p)
    p.add_argument("--kind", default="tool_call")
    p.add_argument("--step", default="")
    p.add_argument("--action", default="")
    p.add_argument("--trace-input", default="")
    p.add_argument("--trace-result", default="")
    p.add_argument("--status", default="ok")
    p.add_argument("--detail", default="")
    p.set_defaults(func=cmd_trace)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
