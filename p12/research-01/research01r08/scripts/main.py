#!/usr/bin/env python3
"""main.py — rubric-aligned deep-research skill CLI (standard library only).

Subcommands:
  discover    print the input inventory as JSON
  skeleton    write an early valid result.json + /app/work/run_state.json
  merge       deep-merge a payload JSON into result.json (safe incremental update)
  finalize    assemble result.json, report.md, evidence_map.json; copy work notes
  selfcheck   validate result.json and print the rubric-mapped checklist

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
    contract = R.build_contract(case_obj) if isinstance(case_obj, dict) else {}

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
        existing, e2, _ = R.load_json(result_path)
        if not isinstance(existing, dict):
            result = R.new_skeleton(case_id, contract, note="repaired unreadable result.json")
            summary["errors"].extend(R.write_json(result_path, result))
            summary["wrote"] = True
    else:
        note = "skeleton before research begins"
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
        print(json.dumps({"ok": False,
                          "errors": errs or ["payload not a JSON object"],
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
    print(json.dumps({"ok": not errs, "errors": errs,
                      "degradations": degs + _d2}, ensure_ascii=False, indent=2))


def _render_report(result):
    rp = result.get("research_product") or {}
    lines = []
    lines.append("# 深度研究结果：%s" % (result.get("case_id") or "(未提供 case_id)"))
    lines.append("")
    lines.append("- 状态：`%s`" % result.get("status"))
    lines.append("- 任务类型：`%s`" % result.get("task_type"))
    lines.append("- 研究问题：%s" % (result.get("research_question") or rp.get("question") or "（未填写）"))
    lines.append("- 运行时长：%.1f 秒" % (result.get("runtime_seconds") or 0.0))
    lines.append("")
    lines.append("## 综合结论")
    lines.append("")
    lines.append(rp.get("summary") or "（尚未填写综合结论）")
    lines.append("")
    conclusions = rp.get("conclusions") or []
    if conclusions:
        lines.append("### 结论清单")
        lines.append("")
        for c in conclusions:
            lines.append("- **%s**（%s）：%s　→ 证据 %s" % (
                c.get("id"), c.get("strength", "inferred"), c.get("text"),
                ", ".join(map(str, c.get("evidence_ids") or []))))
    lines.append("")
    uncertainty = result.get("uncertainty") or {}
    conflicts = uncertainty.get("conflicts") or []
    if conflicts:
        lines.append("## 冲突证据")
        lines.append("")
        for c in conflicts:
            lines.append("- %s vs %s：%s → 处理：%s" % (
                c.get("source_a"), c.get("source_b"), c.get("issue"), c.get("resolution")))
    gaps = uncertainty.get("gaps") or []
    pending = result.get("pending_human") or []
    if gaps or pending:
        lines.append("")
        lines.append("## 研究空白与待办")
        lines.append("")
        for g in gaps:
            lines.append("- 空白：%s（依据：%s）" % (g.get("description"), g.get("basis")))
        for p in pending:
            lines.append("- 待人工：%s（原因：%s）" % (p.get("item"), p.get("reason")))
    sources = result.get("sources") or []
    if sources:
        lines.append("")
        lines.append("## 来源")
        lines.append("")
        for s in sources:
            if isinstance(s, dict):
                lines.append("- %s" % (s.get("source") or s.get("path") or json.dumps(s, ensure_ascii=False)))
            else:
                lines.append("- %s" % s)
    limits = result.get("limitations") or []
    if limits:
        lines.append("")
        lines.append("## 限制")
        lines.append("")
        for l in limits:
            lines.append("- %s" % l)
    return "\n".join(lines) + "\n"


def cmd_finalize(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        state = _load_run_state(args) or {}
        result = R.new_skeleton(
            state.get("case_id") or "",
            state.get("contract") or {},
            note="created during finalize")
    state = _load_run_state(args) or {}
    started = float(state.get("started_at", R.epoch_now()))
    result.setdefault("runtime_seconds", round(max(0.0, R.epoch_now() - started), 1))
    result.setdefault("change_log", []).append({
        "ts": R.iso_now(), "action": "finalize", "detail": "assembled report + evidence_map",
    })

    emap = R.build_evidence_map(result, args.input, args.work)
    errs.extend(R.write_json(result_path, result))
    errs.extend(R.write_json(out_path(args, "evidence_map.json"), emap))
    errs.extend(R.write_json(out_path(args, "report.md"), _render_report(result)))

    # Copy the agent's work notes into the output tree for reproducibility.
    for name in ("decomposition.md", "search_plan.md", "evidence_cards.jsonl",
                 "tool_trace.jsonl", "payload.json"):
        src = work_path(args, name)
        if os.path.isfile(src):
            try:
                with open(src, "r", encoding="utf-8", errors="replace") as fh:
                    data = fh.read()
                with open(out_path(args, name), "w", encoding="utf-8") as fh:
                    fh.write(data)
            except OSError as exc:
                errs.append("copy work note %s failed: %s" % (name, exc))
    print(json.dumps({"ok": not errs, "errors": errs, "degradations": degs,
                      "evidence_map": out_path(args, "evidence_map.json")},
                     ensure_ascii=False, indent=2))


def cmd_selfcheck(args):
    result_path = out_path(args, "result.json")
    result, errs, degs = R.load_json(result_path)
    if not isinstance(result, dict):
        print(json.dumps({"passed": False, "failures": ["result.json unreadable or not an object"],
                          "errors": errs}, ensure_ascii=False, indent=2))
        return
    state = _load_run_state(args) or {}
    contract = state.get("contract") or {}
    report = R.validate(result, contract, args.input, args.work)
    print("自检清单（对应评分维度）")
    print("=" * 60)
    for c in report["checks"]:
        mark = "PASS" if c["pass"] is True else ("FAIL" if c["pass"] is False else "SKIP")
        print("  [%s] %s: %s  %s" % (mark, c["id"], c["label"],
                                      ("-- " + str(c["detail"])) if c["detail"] else ""))
    print("-" * 60)
    print("结论: %s" % ("PASS" if report["passed"] else "FAIL"))
    print("六类要点覆盖:")
    for k, v in (report["rubric_coverage"] or {}).items():
        print("  %s: %s" % (k, "covered" if v.get("covered") else "not covered"))
    if report["failures"]:
        print("失败项:")
        for f in report["failures"]:
            print("  - %s" % f)
    # Exit code 0 regardless of PASS/FAIL so the harness never crashes on a
    # research-content gap; the PASS/FAIL line is the machine-readable verdict.
    sys.stdout.flush()


def build_parser():
    parser = argparse.ArgumentParser(prog="main.py",
                                     description="rubric-aligned deep-research runtime")
    sub = parser.add_subparsers(dest="command", required=True)
    p_discover = sub.add_parser("discover", help="print input inventory")
    add_common(p_discover)
    p_skeleton = sub.add_parser("skeleton", help="write early valid result.json skeleton")
    add_common(p_skeleton)
    p_merge = sub.add_parser("merge", help="merge a payload JSON into result.json")
    add_common(p_merge)
    p_merge.add_argument("--payload", required=True, help="path to payload JSON")
    p_finalize = sub.add_parser("finalize", help="assemble report.md + evidence_map.json")
    add_common(p_finalize)
    p_selfcheck = sub.add_parser("selfcheck", help="validate result.json")
    add_common(p_selfcheck)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {
        "discover": cmd_discover,
        "skeleton": cmd_skeleton,
        "merge": cmd_merge,
        "finalize": cmd_finalize,
        "selfcheck": cmd_selfcheck,
    }
    handlers[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
