#!/usr/bin/env python3
"""main.py — deep-research skill runtime CLI (standard library only).

Subcommands
  discover   print the input inventory as JSON
  skeleton   write an early valid result.json + /app/work/run_state.json
  phase      record a phase transition / request usage in the run ledger
  status     print elapsed time, remaining budget and current phase
  merge      deep-merge a payload JSON into result.json (safe incremental update)
  finalize   assemble result.json, report.md, evidence_map.json; copy notes
  selfcheck  validate result.json and print the coverage checklist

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
        "requests_used": 0,
        "progress": [],
        "input_dir": args.input,
        "output_dir": args.output,
        "work_dir": args.work,
        "budget": {"seconds": R.TOTAL_BUDGET_S, "requests": R.TOTAL_REQUESTS,
                   "phase_plan": R.PHASE_PLAN, "reserve_requests": R.RESERVE_REQUESTS},
    }


def _load_run_state(args):
    obj, _, _ = R.load_json(work_path(args, "run_state.json"))
    return obj if isinstance(obj, dict) else None


def _record(args, action, detail):
    state = _load_run_state(args) or {}
    state.setdefault("progress", []).append({"ts": R.iso_now(), "action": action,
                                             "detail": detail})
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
    summary = {"case_id": case_id, "contract_fields": sorted(contract.keys()),
               "wrote": False, "already_exists": False, "errors": [], "degradations": []}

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

    state = _run_state(args, case_id, contract, inv)
    prior = _load_run_state(args)
    if prior:
        state["started_at"] = prior.get("started_at", state["started_at"])
        state["requests_used"] = prior.get("requests_used", 0)
        state["progress"] = prior.get("progress", [])
        state["current_phase"] = prior.get("current_phase", "")
    summary["errors"].extend(errs)
    summary["degradations"].extend(degs)
    summary["errors"].extend(R.write_json(work_path(args, "run_state.json"), state))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_phase(args):
    state = _load_run_state(args) or {}
    phase = args.phase.upper()
    note = args.note or next((p["goal"] for p in R.PHASE_PLAN if p["phase"] == phase), "")
    state.setdefault("progress", []).append({
        "ts": R.iso_now(), "phase": phase, "note": note,
    })
    if args.requests is not None:
        state["requests_used"] = max(int(args.requests), state.get("requests_used", 0))
    state["current_phase"] = phase
    R.write_json(work_path(args, "run_state.json"), state)
    elapsed = max(0.0, R.epoch_now() - float(state.get("started_at", R.epoch_now())))
    print(json.dumps({
        "phase": phase, "elapsed_s": round(elapsed, 1),
        "remaining_s": round(max(0.0, R.TOTAL_BUDGET_S - elapsed), 1),
        "requests_used": state.get("requests_used", 0),
        "remaining_requests": R.TOTAL_REQUESTS - int(state.get("requests_used", 0)),
    }, ensure_ascii=False, indent=2))


def cmd_status(args):
    state = _load_run_state(args) or {}
    elapsed = max(0.0, R.epoch_now() - float(state.get("started_at", R.epoch_now())))
    print(json.dumps({
        "case_id": state.get("case_id", ""),
        "current_phase": state.get("current_phase", ""),
        "elapsed_s": round(elapsed, 1),
        "remaining_s": round(max(0.0, R.TOTAL_BUDGET_S - elapsed), 1),
        "requests_used": state.get("requests_used", 0),
        "remaining_requests": R.TOTAL_REQUESTS - int(state.get("requests_used", 0)),
        "progress": state.get("progress", []),
    }, ensure_ascii=False, indent=2))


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
        contract = state.get("contract") or copy.deepcopy({})
        case_id = state.get("case_id") or R.extract_case_id(payload)
        result = R.new_skeleton(case_id, contract, note="created during merge")

    result = R.deep_merge(result, payload)
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "merge",
        "detail": "merged payload %s" % os.path.basename(args.payload),
    })
    errs.extend(R.write_json(result_path, result))
    _record(args, "merge", os.path.basename(args.payload))
    print(json.dumps({"ok": not errs, "errors": errs,
                      "degradations": degs + _d2}, ensure_ascii=False, indent=2))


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
        "ts": R.iso_now(), "action": "finalize", "detail": "assembled report + evidence_map",
    })

    errs.extend(R.assemble_matrix_from_cards(result, args.work))
    emap = R.build_evidence_map(result, args.input, args.work)
    errs.extend(R.write_json(result_path, result))
    errs.extend(R.write_json(out_path(args, "evidence_map.json"), emap))
    errs.extend(R.write_text(out_path(args, "report.md"), R.build_report(result, emap)))

    for name in ("decomposition.md", "search_plan.md", "evidence_cards.jsonl"):
        src = work_path(args, name)
        if os.path.isfile(src):
            with open(src, "r", encoding="utf-8-sig", errors="replace") as fh:
                errs.extend(R.write_text(out_path(args, name), fh.read()))
    _record(args, "finalize", "report + evidence_map + notes copied")
    print(json.dumps({"ok": not errs, "errors": errs, "degradations": degs},
                     ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        report = {
            "problems": ["result.json missing or not a JSON object: %s" % result_path],
            "checklist": {},
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print("结论: FAIL")
        return

    validation = R.validate_result(result, args.input, args.work)
    lines = ["# Self-check", ""]
    labels = [
        ("case_id", "case_id 已回填"),
        ("status_valid", "status 属于合法枚举"),
        ("conclusions", "research_product.conclusions 非空"),
        ("evidence_matrix", "evidence_matrix 非空"),
        ("conclusion_backrefs", "每条结论 evidence_ids 命中证据矩阵"),
        ("evidence_fields", "每条证据含 source + locator + 逐字 quote + subquestion"),
        ("quote_integrity", "逐字 quote 回源校验无 failed"),
        ("conflicts_structured", "冲突证据含 source_a/source_b/issue"),
        ("gaps_specific", "研究空白非套话"),
        ("contract_echoed", "output_contract 全部字段原样回填"),
    ]
    for key, label in labels:
        ok = validation["checklist"].get(key, False)
        lines.append("- [%s] %s" % ("x" if ok else " ", label))
    for key, ok in validation["checklist"].get("artifact_files", {}).items():
        lines.append("- [%s] work artifact: %s" % ("x" if ok else " ", key))
    lines.append("")
    lines.append("## Problems")
    lines.append("")
    if validation["problems"]:
        for p in validation["problems"]:
            lines.append("- %s" % p)
    else:
        lines.append("- (none)")
    unverifiable = validation["checklist"].get("quote_unverifiable", [])
    if unverifiable:
        lines.append("")
        lines.append("## Warnings (not failing)")
        lines.append("")
        lines.append("- 无法逐字回源的 quote（无文本层/未缓存，需人工复核）: %s"
                     % ", ".join(str(x) for x in unverifiable))
    lines.append("")
    lines.append("结论: %s" % ("PASS" if not validation["problems"] else "FAIL"))
    text = "\n".join(lines) + "\n"

    if not errs:
        errs.extend(R.write_text(out_path(args, "selfcheck.md"), text))
    print(text)
    print("结论: %s" % ("PASS" if not validation["problems"] else "FAIL"))
    if errs:
        print("write errors:", errs)


def build_parser():
    parser = argparse.ArgumentParser(prog="main.py", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    add_common(sub.add_parser("discover"))
    add_common(sub.add_parser("skeleton"))
    add_common(sub.add_parser("status"))
    p_phase = sub.add_parser("phase")
    add_common(p_phase)
    p_phase.add_argument("phase", help="phase label, e.g. P1")
    p_phase.add_argument("--note", default="")
    p_phase.add_argument("--requests", type=int, default=None,
                         help="cumulative model requests used so far")
    p_merge = sub.add_parser("merge")
    add_common(p_merge)
    p_merge.add_argument("--payload", required=True, help="path to payload JSON")
    add_common(sub.add_parser("finalize"))
    add_common(sub.add_parser("selfcheck"))
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {
        "discover": cmd_discover, "skeleton": cmd_skeleton, "status": cmd_status,
        "phase": cmd_phase, "merge": cmd_merge, "finalize": cmd_finalize,
        "selfcheck": cmd_selfcheck,
    }
    handlers[args.cmd](args)


if __name__ == "__main__":
    main()
