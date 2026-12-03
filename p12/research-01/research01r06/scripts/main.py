#!/usr/bin/env python3
"""main.py — deep-research skill runtime CLI (standard library only).

Subcommands:
  discover    print the input inventory as JSON
  skeleton    write an early valid result.json + /app/work/run_state.json
  plan        scaffold the structured intermediate representations under work/
  merge       deep-merge a payload JSON into result.json (safe incremental update)
  finalize    assemble result.json / evidence_map.json / report.md and copy IRs
  selfcheck   validate result.json and print the coverage checklist verdict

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
    summary = {"case_id": case_id, "contract_fields": sorted(contract.keys()),
               "wrote": False, "already_exists": False, "errors": [], "degradations": []}

    if os.path.exists(result_path):
        summary["already_exists"] = True
        existing, _e2, _d2 = R.load_json(result_path)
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


def cmd_plan(args):
    """Scaffold the structured intermediate representations (the package's core)."""
    R.ensure_dir(args.work)
    targets = {
        "plan.json": R.new_plan(),
        "figure_model.json": R.new_figure_model(),
    }
    summary = {"intermediates": {}, "errors": []}
    for name, obj in targets.items():
        path = work_path(args, name)
        if os.path.exists(path):
            summary["intermediates"][name] = "kept_existing"
        else:
            errs = R.write_json(path, obj)
            summary["intermediates"][name] = "created" if not errs else "write_failed"
            summary["errors"].extend(errs)
    for name in ("evidence_cards.jsonl", "trace.jsonl"):
        path = work_path(args, name)
        if not os.path.exists(path):
            errs = R.write_text(path, "")
            summary["intermediates"][name] = "created" if not errs else "write_failed"
            summary["errors"].extend(errs)
        else:
            summary["intermediates"][name] = "kept_existing"
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_merge(args):
    result_path = out_path(args, "result.json")
    payload, errs, degs = R.load_json(args.payload)
    if not isinstance(payload, dict):
        print(json.dumps({"ok": False, "errors": errs or ["payload not a JSON object"],
                          "degradations": degs}, ensure_ascii=False, indent=2))
        return

    result, _e2, _d2 = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        contract = state.get("contract") or copy.deepcopy(R.DEFAULT_RESULT.get("contract", {}))
        if not contract:
            contract = R.build_contract(payload)
        result = R.new_skeleton(state.get("case_id") or R.extract_case_id(payload),
                                contract, note="created during merge")

    result = R.deep_merge(result, payload)
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "merge",
        "detail": "merged payload %s" % os.path.basename(args.payload),
    })
    errs.extend(R.write_json(result_path, result))
    print(json.dumps({"ok": not errs, "errors": errs,
                      "degradations": degs + _d2}, ensure_ascii=False, indent=2))


def cmd_finalize(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        contract = state.get("contract") or {}
        result = R.new_skeleton(state.get("case_id") or "",
                                contract, note="created during finalize")

    state = _load_run_state(args) or {}
    started = float(state.get("started_at", R.epoch_now()))
    result.setdefault("runtime_seconds",
                      round(max(0.0, R.epoch_now() - started), 1))

    # --- consume the structured intermediate representations -----------------
    cards = R.read_jsonl(work_path(args, "evidence_cards.jsonl"))
    if cards and not result.get("evidence_matrix"):
        result["evidence_matrix"] = [c for c in cards if isinstance(c, dict)]
        result.setdefault("change_log", []).append({
            "ts": R.iso_now(), "action": "finalize",
            "detail": "rebuilt evidence_matrix from evidence_cards.jsonl (n=%d)"
                      % len(result["evidence_matrix"]),
        })
    if not result.get("sources"):
        seen = []
        for e in result.get("evidence_matrix", []):
            src = e.get("source") if isinstance(e, dict) else None
            if src and src not in seen:
                seen.append(src)
        result["sources"] = [{"source": s, "type": "material"} for s in seen]

    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "finalize",
        "detail": "assembled report + evidence_map + intermediate representations",
    })
    agg = R.aggregate_work(args.work)
    emap = R.build_evidence_map(result, args.input)

    errs.extend(R.write_json(result_path, result))
    errs.extend(R.write_json(out_path(args, "evidence_map.json"), emap))
    errs.extend(R.write_text(out_path(args, "report.md"),
                             R.build_report(result, emap, agg)))

    # copy editable intermediate representations into the output for audit
    for name in ("plan.json", "figure_model.json", "evidence_cards.jsonl",
                 "trace.jsonl", "decomposition.md", "search_plan.md"):
        src = work_path(args, name)
        if os.path.isfile(src):
            try:
                shutil.copyfile(src, out_path(args, name))
            except OSError as exc:
                errs.append("copy failed for %s: %s" % (name, exc))

    print(json.dumps({
        "ok": not errs, "errors": errs, "degradations": degs,
        "aggregate": agg,
        "quote_integrity": emap["quote_integrity"],
    }, ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        print("结论: FAIL — result.json missing or unparseable")
        print(json.dumps({"errors": errs, "degradations": degs},
                         ensure_ascii=False, indent=2))
        return
    report = R.validate(result, args.input, args.work)
    verdict = "PASS" if report["ok"] else "FAIL"
    print("结论: %s" % verdict)
    for c in report["checks"]:
        mark = "[x]" if c["passed"] else "[ ]"
        print("  %s %s — %s" % (mark, c["name"], c["detail"]))
    qi = report.get("evidence_map", {}).get("quote_integrity", {})
    print(json.dumps({
        "quote_integrity": {k: v for k, v in qi.items() if k != "total"},
        "quote_integrity_total": qi.get("total"),
        "errors": report["errors"],
    }, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="deep-research skill runtime (intermediate-representation variant)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fn in (("discover", cmd_discover), ("skeleton", cmd_skeleton),
                     ("plan", cmd_plan), ("merge", cmd_merge),
                     ("finalize", cmd_finalize), ("selfcheck", cmd_selfcheck)):
        sp = sub.add_parser(name)
        add_common(sp)
        if name == "merge":
            sp.add_argument("--payload", required=True)
        sp.set_defaults(_fn=fn)

    args = parser.parse_args(argv)
    args._fn(args)


if __name__ == "__main__":
    main()
