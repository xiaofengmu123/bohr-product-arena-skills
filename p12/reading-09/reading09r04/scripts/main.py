#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator CLI for the literature-knowledge-graph Skill.

Standard library only.  Run from the Skill root directory so that the
relative path `scripts/main.py` matches the commands documented in SKILL.md.

Subcommands:
  init       discover inputs and write a valid partial result.json skeleton
             (call this FIRST, within the first three minutes).
  check      validate draft JSONL files without writing outputs.
  assemble   validate, export artifacts and write final result.json.  Idempotent.
  finalize   same as assemble, plus a compact pass/fail self-check.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as C  # noqa: E402


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="literature-knowledge-graph Skill orchestrator")
    p.add_argument("--input", default="/input",
                   help="input directory (default: /input)")
    p.add_argument("--output", default="/app/output",
                   help="output directory (default: /app/output)")
    p.add_argument("--work", default="/app/work",
                   help="draft/work directory (default: /app/work)")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("init", help="write partial result skeleton")
    sub.add_parser("check", help="validate drafts only, no writes")
    sub.add_parser("assemble", help="validate + export + write result.json")
    sub.add_parser("finalize", help="assemble + print self-check")
    return p


def cmd_init(args):
    C.ensure_dir(args.output)
    C.ensure_dir(args.work)
    case_id, contract_keys = C.load_case(args.input)
    found = C.discover_inputs(args.input)
    skeleton = C.make_skeleton(case_id, contract_keys)
    C.write_json(os.path.join(args.output, "result.json"), skeleton)
    state = {
        "case_id": case_id,
        "contract_keys": contract_keys,
        "inputs": found,
        "started_at": C.now_iso(),
        "budget": {"seconds": 900, "model_requests": 64,
                   "tokens_per_response": 16384},
    }
    C.write_json(os.path.join(args.work, "state.json"), state)
    print(f"init ok: case_id={case_id!r} contract_keys={contract_keys} "
          f"inputs={len(found)} skeleton=result.json state=state.json")


def cmd_check(args):
    result, report = C.run_pipeline(args.input, args.output, args.work,
                                    write_outputs=False)
    errs = report.get("errors", [])
    warns = report.get("warnings", [])
    bad = report.get("bad_jsonl_lines", [])
    print(f"check: status={result.get('status')!r} "
          f"ERRORS={len(errs)} WARNINGS={len(warns)} bad_jsonl={len(bad)}")
    for e in errs[:20]:
        print("  E", e.get("item"), e.get("field"), e.get("message"))
    for w in warns[:20]:
        print("  W", w.get("item"), w.get("field"), w.get("message"))
    for b in bad[:10]:
        print("  BAD", b.get("file"), b.get("line"), b.get("error"))
    return 0


def cmd_assemble(args):
    result, report = C.run_pipeline(args.input, args.output, args.work,
                                    write_outputs=True)
    errs = report.get("errors", [])
    warns = report.get("warnings", [])
    bad = report.get("bad_jsonl_lines", [])
    counts = report.get("counts", {})
    print(f"assemble ok: case_id={result.get('case_id')!r} "
          f"status={result.get('status')!r} "
          f"nodes={counts.get('nodes')} edges={counts.get('edges')} "
          f"alignments={counts.get('alignments')} queries={counts.get('queries')} "
          f"ERRORS={len(errs)} WARNINGS={len(warns)} bad_jsonl={len(bad)}")
    return 0


def evaluate_selfcheck(result, report, found):
    checks = []
    def ch(name, ok, note=""):
        checks.append({"name": name, "ok": bool(ok), "note": note})
    nodes = result.get("graph", {}).get("nodes", [])
    edges = result.get("graph", {}).get("edges", [])
    aligns = result.get("alignments", [])
    queries = result.get("queries", [])
    sids = {n.get("source_id") for n in nodes if isinstance(n, dict)}
    ch("two_sources_in_graph", len(sids) >= 2,
       f"distinct source_id count={len(sids)}")
    substantive = [x for x in nodes + edges
                   if isinstance(x, dict)
                   and x.get("source_id") and x.get("paragraph_id") and x.get("quote")]
    ch("all_substantive_evidence_bound",
       len(substantive) == len([x for x in nodes + edges if isinstance(x, dict)]),
       f"{len(substantive)}/{len([x for x in nodes + edges if isinstance(x, dict)])} with locator+quote")
    ch("no_page_like_paragraph_id",
       not any(C._page_like(x.get("paragraph_id") or "")
               for x in nodes + edges if isinstance(x, dict)))
    ch("at_least_3_queries", len(queries) >= 3,
       f"queries={len(queries)}")
    ch("queries_have_evidence_or_unknown",
       all((isinstance(q, dict) and (q.get("evidence") or q.get("unknown")))
           for q in queries))
    ch("alignments_decided",
       all(isinstance(a, dict) and a.get("decision") in C.ALLOWED_ALIGN_DECISIONS
           for a in aligns))
    ch("merge_has_basis",
       all(isinstance(a, dict) and (a.get("decision") != "merge" or a.get("basis"))
           for a in aligns))
    ch("no_errors", not report.get("errors"), f"errors={len(report.get('errors') or [])}")
    ch("no_fabricated_status", result.get("status") in C.ALLOWED_STATUS)
    ch("materials_discovered", C.has_material(found))
    return checks


def cmd_finalize(args):
    result, report = C.run_pipeline(args.input, args.output, args.work,
                                    write_outputs=True)
    found = C.discover_inputs(args.input)
    checks = evaluate_selfcheck(result, report, found)
    passed = sum(1 for c in checks if c["ok"])
    print(f"finalize: status={result.get('status')!r} "
          f"selfcheck={passed}/{len(checks)}")
    for c in checks:
        print(f"  [{'x' if c['ok'] else ' '}] {c['name']}: {c['note']}")
    # write the self-check result alongside the result for auditability
    C.write_json(os.path.join(args.work, "selfcheck.json"),
                 {"passed": passed, "total": len(checks), "checks": checks,
                  "ts": C.now_iso()})
    return 0


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "assemble":
        return cmd_assemble(args)
    if args.command == "finalize":
        return cmd_finalize(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
