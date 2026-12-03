#!/usr/bin/env python3
"""main.py — deep-research skill runtime CLI (standard library only).

Thin CLI wrapper; the heavy lifting lives in core_impl.py so this file
stays small. Subcommands:

  discover    print the input inventory as JSON
  skeleton    write an early valid result.json + /app/work/run_state.json
  merge       deep-merge a payload JSON into result.json (incremental)
  finalize    normalize result, stamp determinism hashes, write report +
              evidence_map, copy work notes into the output directory
  selfcheck   validate result.json and write selfcheck.md / selfcheck.json
  fingerprint print the input fingerprint (debug helper)

Common options (defaults match the runtime contract):
  --input  INPUT_DIR   default /input
  --output OUTPUT_DIR  default /app/output
  --work   WORK_DIR    default /app/work
"""

import argparse
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as R  # noqa: E402


def add_common(parser):
    parser.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    parser.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    parser.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))


def out_path(args, name):
    return os.path.join(args.output, name)


def work_path(args, name):
    return os.path.join(args.work, name)


def _load_run_state(args):
    obj, _errs, _degs = R.load_json(work_path(args, "run_state.json"))
    return obj if isinstance(obj, dict) else {}


def _save_run_state(args, case_id, contract, inv):
    state = {
        "case_id": case_id,
        "contract": contract,
        "contract_fields": sorted(contract.keys()),
        "inventory": inv,
        "started_at": R.epoch_now(),
        "input_dir": args.input,
        "output_dir": args.output,
        "work_dir": args.work,
    }
    R.write_json(work_path(args, "run_state.json"), state)
    return state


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
        "wrote": False,
        "already_exists": False,
        "errors": [],
        "degradations": [],
    }

    if os.path.exists(result_path):
        summary["already_exists"] = True
        existing, e2, _d2 = R.load_json(result_path)
        if not isinstance(existing, dict):
            result = R.new_skeleton(case_id, contract, note="repaired unreadable result.json")
            summary["errors"].extend(R.write_json(result_path, result))
            summary["wrote"] = True
    else:
        result = R.build_skeleton(inv, case_obj, case_id, contract,
                                  errors=errs, degradations=degs)
        summary["errors"].extend(R.write_json(result_path, result))
        summary["wrote"] = not summary["errors"]

    state = _save_run_state(args, case_id, contract, inv)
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
        contract = state.get("contract") or copy.deepcopy(R.DEFAULT_CONTRACT)
        case_id = state.get("case_id") or R.extract_case_id(payload)
        result = R.new_skeleton(case_id, contract, note="created during merge")

    # meta fields are managed by the pipeline, not by the payload
    payload = {k: v for k, v in payload.items()
               if k not in ("change_log", "runtime_seconds", "run_manifest", "case_id")}
    result = R.deep_merge(result, payload)
    R.append_change(result, "merge", "merged payload %s" % os.path.basename(args.payload))
    errs.extend(R.write_json(result_path, result))
    print(json.dumps({
        "ok": not errs,
        "errors": errs,
        "degradations": degs + _d2,
    }, ensure_ascii=False, indent=2))


def _copy_if_exists(src, dst):
    if os.path.isfile(src):
        try:
            R.ensure_dir(os.path.dirname(dst))
            with open(src, "rb") as fh_in, open(dst, "wb") as fh_out:
                fh_out.write(fh_in.read())
            return True
        except Exception as exc:  # noqa: BLE001
            return "copy failed %s -> %s: %s" % (src, dst, exc)
    return None


def cmd_finalize(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    state = _load_run_state(args) or {}
    if not isinstance(result, dict):
        contract = state.get("contract") or copy.deepcopy(R.DEFAULT_CONTRACT)
        result = R.new_skeleton(state.get("case_id") or "",
                                contract, note="created during finalize")
    started_at = state.get("started_at")
    R.append_change_once(result, "finalize", "assembled report + evidence_map + selfcheck")
    result = R.finalize_result(result, args.input, started_at=started_at)

    emap = R.build_evidence_map(result, args.input, args.work)
    errs.extend(R.write_json(result_path, result))
    errs.extend(R.write_json(out_path(args, "evidence_map.json"), emap))

    report_md = R.build_report_md(result)
    with open(out_path(args, "report.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(report_md)

    # self-check must run after finalize so it validates the stamped hashes
    report = R.run_selfcheck(result, args.input, args.work)
    errs.extend(R.write_json(out_path(args, "selfcheck.json"), report))
    with open(out_path(args, "selfcheck.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(R.build_selfcheck_md(report))

    # copy reproducible work notes into the output directory
    copies = [
        ("decomposition.md", "decomposition.md"),
        ("search_plan.md", "search_plan.md"),
        ("evidence_cards.jsonl", "evidence_cards.jsonl"),
        ("tool_calls.jsonl", "tool_calls.jsonl"),
    ]
    for work_name, out_name in copies:
        res = _copy_if_exists(work_path(args, work_name), out_path(args, out_name))
        if isinstance(res, str):
            errs.append(res)

    print(json.dumps({
        "ok": not errs,
        "verdict": report.get("verdict"),
        "blocking_failures": report.get("blocking_failures"),
        "quality_warnings": report.get("quality_warnings"),
        "errors": errs,
        "degradations": degs,
    }, ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    result, errs, degs = R.load_json(out_path(args, "result.json"))
    if not isinstance(result, dict):
        print(json.dumps({
            "verdict": "FAIL",
            "blocking_failures": ["V1"],
            "quality_warnings": [],
            "checks": [{"id": "V1", "name": "result_is_object", "status": "fail",
                        "detail": "result.json missing or unparseable"}],
            "errors": errs,
        }, ensure_ascii=False, indent=2))
        return
    report = R.run_selfcheck(result, args.input, args.work)
    errs.extend(R.write_json(out_path(args, "selfcheck.json"), report))
    with open(out_path(args, "selfcheck.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(R.build_selfcheck_md(report))
    print(json.dumps({
        "verdict": report.get("verdict"),
        "blocking_failures": report.get("blocking_failures"),
        "quality_warnings": report.get("quality_warnings"),
        "errors": errs,
        "degradations": degs,
    }, ensure_ascii=False, indent=2))


def cmd_fingerprint(args):
    print(R.compute_input_fingerprint(args.input))


def build_parser():
    parser = argparse.ArgumentParser(
        description="Deterministic deep-research skill runtime")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (
        ("discover", cmd_discover),
        ("skeleton", cmd_skeleton),
        ("merge", cmd_merge),
        ("finalize", cmd_finalize),
        ("selfcheck", cmd_selfcheck),
        ("fingerprint", cmd_fingerprint),
    ):
        p = sub.add_parser(name)
        add_common(p)
        p.set_defaults(func=func)
    sub.choices["merge"].add_argument("--payload", required=True)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
