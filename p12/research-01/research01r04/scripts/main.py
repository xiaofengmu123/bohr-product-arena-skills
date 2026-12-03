#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — bounded deep-research skill runtime CLI (standard library only).

Subcommands
-----------
  discover      print the input inventory as JSON
  skeleton      write an early valid result.json + run_state.json (do this first)
  merge         deep-merge a full payload JSON into result.json (incremental)
  ingest-cards  append evidence cards from a JSONL file into evidence_matrix
  finalize      assemble result.json, report.md, evidence_map.json; copy notes
  selfcheck     validate result.json and write selfcheck.md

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
    obj, _e, _d = R.load_json(work_path(args, "run_state.json"))
    return obj if isinstance(obj, dict) else None


def _skeleton_payload(case_id, contract, note):
    return R.new_skeleton(case_id, contract, note=note)


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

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
    contract = R.build_contract(case_obj) if isinstance(case_obj, dict) else copy.deepcopy(R.DEFAULT_CONTRACT)

    result_path = out_path(args, "result.json")
    summary = {"case_id": case_id, "contract_fields": sorted(contract.keys()),
               "wrote": False, "already_exists": False,
               "errors": [], "degradations": []}

    if os.path.exists(result_path):
        summary["already_exists"] = True
        existing, e2, _d2 = R.load_json(result_path)
        if not isinstance(existing, dict):
            result = _skeleton_payload(case_id, contract, note="repaired unreadable result.json")
            summary["errors"].extend(R.write_json(result_path, result))
            summary["wrote"] = not summary["errors"]
    else:
        note = "skeleton before research begins"
        if not inv["exists"] or inv["total_files"] == 0:
            note = "empty input directory; no materials found"
        result = _skeleton_payload(case_id, contract, note=note)
        result["errors"] = list(errs)
        result["degradations"] = list(degs)
        if not inv["exists"] or inv["total_files"] == 0:
            result["status"] = R.STATUS_INSUFFICIENT
            result["limitations"].append({
                "id": "lim_empty_input",
                "scope": "input",
                "reason": "no case.json/task.md/materials found under %s" % args.input,
                "impact": "no evidence can be collected",
                "mitigation": "await input or mark insufficient_evidence",
            })
        elif inv.get("case_json") and not isinstance(case_obj, dict):
            result["status"] = R.STATUS_INPUT_ERROR
            result["limitations"].append({
                "id": "lim_bad_case_json",
                "scope": "input",
                "reason": "case.json present but unparseable",
                "impact": "output_contract fields fall back to defaults",
                "mitigation": "repair or re-supply case.json",
            })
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
        print(json.dumps({"ok": False,
                          "errors": errs or ["payload not a JSON object"],
                          "degradations": degs}, ensure_ascii=False, indent=2))
        return

    result, _e2, _d2 = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        contract = state.get("contract") or copy.deepcopy(R.DEFAULT_CONTRACT)
        case_id = state.get("case_id") or R.extract_case_id(payload)
        result = _skeleton_payload(case_id, contract, note="created during merge")

    result = R.deep_merge(result, payload)
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "merge",
        "detail": "merged payload %s" % os.path.basename(args.payload),
    })
    errs.extend(R.write_json(result_path, result))
    print(json.dumps({"ok": not errs, "errors": errs,
                      "degradations": degs + _d2}, ensure_ascii=False, indent=2))


def cmd_ingest_cards(args):
    """Append evidence cards (JSONL) into result.json evidence_matrix."""
    result_path = out_path(args, "result.json")
    result, errs, _d = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        result = _skeleton_payload(state.get("case_id") or "",
                                   state.get("contract") or copy.deepcopy(R.DEFAULT_CONTRACT),
                                   note="created during ingest-cards")

    cards, read_errs, degs = [], [], []
    if os.path.isfile(args.cards):
        with open(args.cards, "r", encoding="utf-8-sig") as handle:
            for line_no, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as exc:
                    read_errs.append("bad JSONL line %d in %s: %s" % (line_no, args.cards, exc))
                    continue
                if isinstance(obj, dict):
                    cards.append(obj)

    matrix = result.setdefault("evidence_matrix", [])
    seen = {ev.get("id") for ev in matrix if isinstance(ev, dict)}
    added = 0
    for card in cards:
        cid = card.get("id")
        if not cid or cid in seen:
            continue
        card.setdefault("quote_integrity", None)
        matrix.append(card)
        seen.add(cid)
        added += 1

    result.setdefault("errors", []).extend(read_errs)
    result.setdefault("degradations", []).extend(degs)
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "ingest_cards",
        "detail": "ingested %d new evidence cards from %s" % (added, os.path.basename(args.cards)),
    })
    errs.extend(R.write_json(result_path, result))
    print(json.dumps({"ok": not errs, "added": added, "seen": len(seen),
                      "errors": errs + read_errs, "degradations": degs},
                     ensure_ascii=False, indent=2))


def cmd_finalize(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        result = _skeleton_payload(
            state.get("case_id") or "",
            state.get("contract") or copy.deepcopy(R.DEFAULT_CONTRACT),
            note="created during finalize")
    state = _load_run_state(args) or {}
    try:
        started = float(state.get("started_at", R.epoch_now()))
    except (TypeError, ValueError):
        started = R.epoch_now()
    result.setdefault("runtime_seconds", round(max(0.0, R.epoch_now() - started), 1))
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "finalize",
        "detail": "assembled report.md + evidence_map.json",
    })

    emap = R.build_evidence_map(result, args.input, args.work)
    errs.extend(R.write_json(result_path, result))
    errs.extend(R.write_json(out_path(args, "evidence_map.json"), emap))
    errs.extend(R.write_text(out_path(args, "report.md"), R.build_report(result)))

    for note_name in ("decomposition.md", "search_plan.md", "evidence_cards.jsonl"):
        src = work_path(args, note_name)
        if os.path.isfile(src):
            dst = out_path(args, note_name)
            try:
                with open(src, "r", encoding="utf-8-sig") as fh:
                    content = fh.read()
                errs.extend(R.write_text(dst, content))
            except OSError as exc:
                errs.append("cannot copy %s: %s" % (src, exc))

    print(json.dumps({"ok": not errs, "errors": errs, "degradations": degs,
                      "runtime_seconds": result.get("runtime_seconds")},
                     ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    result_path = out_path(args, "result.json")
    result, errs, _d = R.load_json(result_path)
    if not isinstance(result, dict):
        result = {"case_id": "", "status": R.STATUS_INPUT_ERROR}
    ok, checks = R.validate(result, args.input, args.work)
    text = R.build_selfcheck_text(ok, checks)
    errs.extend(R.write_text(out_path(args, "selfcheck.md"), text))
    print(text.rstrip())
    print("exit: %s" % ("PASS" if ok else "FAIL"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="print input inventory")
    add_common(p)
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("skeleton", help="write early valid result.json + run_state")
    add_common(p)
    p.set_defaults(func=cmd_skeleton)

    p = sub.add_parser("merge", help="deep-merge a payload into result.json")
    add_common(p)
    p.add_argument("--payload", required=True)
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("ingest-cards", help="append JSONL evidence cards")
    add_common(p)
    p.add_argument("--cards", required=True)
    p.set_defaults(func=cmd_ingest_cards)

    p = sub.add_parser("finalize", help="assemble final artifacts")
    add_common(p)
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("selfcheck", help="validate result.json")
    add_common(p)
    p.set_defaults(func=cmd_selfcheck)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
