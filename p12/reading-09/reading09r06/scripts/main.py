#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for evidence-first-literature-kg.

Run from the Skill root directory (paths below resolve relative to the current
working directory). Standard library only.

Subcommands:
  init       Discover inputs and write a valid partial result.json skeleton plus
             plan.json and state.json. Call this FIRST, within the first minutes.
  check      Validate the draft files under --work without writing outputs (exit 0).
  assemble   Validate, deterministically assemble the graph from kg_model.json,
             execute queries, export artifacts, and write result.json. Idempotent.
  finalize   Same as assemble but also prints a compact pass/fail self-check.

Defaults: --input /input  --output /app/output  --work /app/work
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as C  # noqa: E402


DEFAULT_CONTRACT_KEYS = ["graph", "queries", "alignments", "summary"]
LISTISH_KEYS = {"nodes", "edges", "queries", "alignments", "sources", "uncertainty",
                "change_log", "errors", "warnings", "limitations", "evidence",
                "pending_human", "degradations", "candidates", "conflicts",
                "unresolved", "validated_relations", "canonical_entities",
                "alignment_decisions", "bad_jsonl_lines", "checkpoints"}

WORK_FILES = {
    "plan": "plan.json",
    "evidence": "evidence_records.jsonl",
    "model": "kg_model.json",
    "queries": "queries.jsonl",
    "meta": "meta.json",
    "state": "state.json",
}


def _work_path(work_dir, key):
    return os.path.join(work_dir, WORK_FILES[key])


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def load_work(work_dir):
    """Read all draft files; returns dict with lists and any bad JSONL lines."""
    out = {"plan": None, "evidence": [], "model": {}, "queries": [], "meta": {},
           "bad_lines": []}
    p = _work_path(work_dir, "plan")
    if os.path.isfile(p):
        try:
            obj = C.load_json(p)
            out["plan"] = obj if isinstance(obj, dict) else None
        except Exception:
            out["plan"] = None
    ev, bad = C.read_jsonl(_work_path(work_dir, "evidence"))
    out["evidence"] = ev
    out["bad_lines"] = bad
    m = _work_path(work_dir, "model")
    if os.path.isfile(m):
        try:
            obj = C.load_json(m)
            out["model"] = obj if isinstance(obj, dict) else {}
        except Exception:
            out["model"] = {}
    q, badq = C.read_jsonl(_work_path(work_dir, "queries"))
    out["queries"] = q
    out["bad_lines"] += badq
    mp = _work_path(work_dir, "meta")
    if os.path.isfile(mp):
        try:
            obj = C.load_json(mp)
            out["meta"] = obj if isinstance(obj, dict) else {}
        except Exception:
            out["meta"] = {}
    return out


def build_skeleton(case_id, contract_keys, input_dir, status="in_progress"):
    found = C.discover_inputs(input_dir)
    skeleton = {
        "case_id": case_id,
        "status": status,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": C.now_iso(), "event": "init",
                        "note": "skeleton written before analysis"}],
        "validation": {"errors": [], "warnings": [], "bad_jsonl_lines": []},
        "runtime": {"started_at": C.now_iso(), "input_files": len(found)},
    }
    for k in contract_keys:
        skeleton[k] = [] if k.lower() in LISTISH_KEYS else None
    return skeleton


def plan_skeleton(case_id, contract_keys, input_dir):
    found = C.discover_inputs(input_dir)
    manifest = C.load_manifest(input_dir)
    return {
        "case_id": case_id,
        "created": C.now_iso(),
        "budget": {"seconds_total": 900, "requests_total": 64,
                   "skeleton_by_minutes": 3,
                   "allocated": {"skeleton": {"s": 180, "req": 2},
                                 "evidence": {"s": 300, "req": 12},
                                 "modeling": {"s": 300, "req": 38},
                                 "check": {"s": 90, "req": 10},
                                 "selftest": {"s": 30, "req": 2}}},
        "contract_keys": contract_keys,
        "inputs": found,
        "corpus": manifest,
        "reading_plan": [],
        "entity_targets": ["researcher", "material", "method", "task", "metric", "conclusion"],
        "relation_targets": ["uses", "compares", "outperforms", "supports", "contradicts"],
        "query_seeds": [],
        "checkpoints": [],
    }


def cmd_init(args):
    ensure_dir(args.output)
    ensure_dir(args.work)
    case_id, contract_keys = C.load_case(args.input)
    if not contract_keys:
        contract_keys = list(DEFAULT_CONTRACT_KEYS)
    manifest = C.load_manifest(args.input)
    found = C.discover_inputs(args.input)
    has_material = any(f["kind"] in ("primary", "secondary", "material_index") for f in found)
    status = "in_progress" if has_material else "insufficient_evidence"
    skeleton = build_skeleton(case_id, contract_keys, args.input, status)
    for m in manifest:
        skeleton["sources"].append({
            "source_id": m.get("source_id"),
            "title": m.get("title"),
            "authors": m.get("authors"),
            "license": m.get("license"),
            "file": m.get("file"),
            "role": m.get("role"),
        })
    write_json(os.path.join(args.output, "result.json"), skeleton)
    write_json(_work_path(args.work, "plan"), plan_skeleton(case_id, contract_keys, args.input))
    write_json(_work_path(args.work, "state"), {
        "case_id": case_id, "contract_keys": contract_keys,
        "status": status, "step": "init", "ts": C.now_iso(),
    })
    print("init ok: case_id=%r status=%s files=%d contract=%d" %
          (case_id, status, len(found), len(contract_keys)))


def determine_status(model, evidence, has_material, errors):
    if errors:
        return "partial"
    if not has_material and not evidence and not (model.get("canonical_entities")
                                                  or model.get("validated_relations")):
        return "insufficient_evidence"
    return "ok"


def collect_limitations(errors, warnings, bad_lines, model, plan):
    lim = []
    for e in errors:
        lim.append("validation error: %s" % e)
    for w in warnings:
        lim.append("warning: %s" % w)
    for b in bad_lines:
        lim.append("bad JSONL %s line %s: %s" % (b.get("file"), b.get("line"), b.get("error")))
    for c in (model.get("conflicts") or []):
        lim.append("source conflict: %s" % json.dumps(c, ensure_ascii=False)[:200])
    for u in (model.get("unresolved") or []):
        lim.append("unresolved: %s" % json.dumps(u, ensure_ascii=False)[:200])
    if plan is None:
        lim.append("plan.json missing; extraction was not planned/reviewed")
    return lim


def cmd_check(args):
    work = load_work(args.work)
    manifest = C.load_manifest(args.input)
    by_key, by_pid = C.build_paragraph_index(args.input, manifest)
    e1, w1 = C.validate_evidence_records(work["evidence"], by_key, by_pid)
    e2, w2 = C.validate_graph_model(work["model"], by_key, by_pid)
    errs = e1 + e2
    warns = w1 + w2
    for b in work["bad_lines"]:
        errs.append("bad JSONL %s line %s: %s" % (b.get("file"), b.get("line"), b.get("error")))
    print("check: ERRORS=%d WARNINGS=%d bad_jsonl=%d" % (len(errs), len(warns), len(work["bad_lines"])))
    for e in errs:
        print("  E %s" % e)
    for w in warns:
        print("  W %s" % w)


def cmd_assemble(args):
    work = load_work(args.work)
    manifest = C.load_manifest(args.input)
    found = C.discover_inputs(args.input)
    has_material = any(f["kind"] in ("primary", "secondary", "material_index") for f in found)
    by_key, by_pid = C.build_paragraph_index(args.input, manifest)

    errs, warns = [], []
    e1, w1 = C.validate_evidence_records(work["evidence"], by_key, by_pid)
    errs += e1
    warns += w1
    e2, w2 = C.validate_graph_model(work["model"], by_key, by_pid)
    errs += e2
    warns += w2

    nodes, edges = C.assemble_graph(work["model"])
    queries = C.execute_queries(work["queries"], nodes, edges)
    e3 = C.validate_queries(work["queries"], nodes, edges)
    errs += e3
    for b in work["bad_lines"]:
        errs.append("bad JSONL %s line %s: %s" % (b.get("file"), b.get("line"), b.get("error")))
    if len(queries) < 3:
        warns.append("fewer than 3 executed queries (%d)" % len(queries))

    aligns = list(work["model"].get("alignment_decisions") or [])
    case_id, contract_keys = C.load_case(args.input)
    if not contract_keys:
        contract_keys = list(DEFAULT_CONTRACT_KEYS)

    limitations = collect_limitations(errs, warns, work["bad_lines"], work["model"], work["plan"])
    status = determine_status(work["model"], work["evidence"], has_material, errs)
    if case_id is None and not has_material:
        status = "insufficient_evidence"

    summary = {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "alignment_count": len(aligns),
        "query_count": len(queries),
        "source_ids": sorted({str(n.get("source_id")) for n in nodes if n.get("source_id")}),
        "entity_types": sorted({n.get("type") for n in nodes if n.get("type")}),
        "relation_types": sorted({e.get("type") for e in edges if e.get("type")}),
    }
    computed = {"graph": {"nodes": nodes, "edges": edges}, "queries": queries,
                "alignments": aligns, "summary": summary,
                "nodes": nodes, "edges": edges}

    result = {
        "case_id": case_id,
        "status": status,
        "sources": [{
            "source_id": m.get("source_id"), "title": m.get("title"),
            "authors": m.get("authors"), "license": m.get("license"),
            "file": m.get("file"), "role": m.get("role"),
        } for m in manifest],
        "uncertainty": list(work["meta"].get("uncertainty") or []) + \
                       [u for u in (work["model"].get("unresolved") or [])],
        "pending_human": list(work["meta"].get("pending_human") or []),
        "change_log": (work["meta"].get("change_log") or []) + [{
            "ts": C.now_iso(), "event": "assemble", "status": status,
            "nodes": len(nodes), "edges": len(edges), "queries": len(queries),
        }],
        "validation": {"errors": errs, "warnings": warns,
                       "bad_jsonl_lines": work["bad_lines"]},
        "limitations": limitations,
        "runtime": {"started_at": (work["plan"] or {}).get("created"),
                    "finished_at": C.now_iso()},
        "plan": work["plan"],
    }
    for k in contract_keys:
        result[k] = computed.get(k, [] if k.lower() in LISTISH_KEYS else None)

    report = C.render_report(case_id, status, nodes, edges, aligns, queries,
                             errs, warns, work["bad_lines"], limitations,
                             result["runtime"], result["sources"])
    ensure_dir(args.output)
    C.export_artifacts(args.output, nodes, edges, aligns, queries, work["model"],
                       work["evidence"], report)
    write_json(os.path.join(args.output, "result.json"), result)
    # Persist plan.json as a reviewable intermediate artifact in the output too.
    if work["plan"] is not None:
        write_json(os.path.join(args.output, "plan.json"), work["plan"])
    print("assemble ok: case_id=%r status=%s nodes=%d edges=%d alignments=%d queries=%d "
          "ERRORS=%d WARNINGS=%d bad_jsonl=%d" %
          (case_id, status, len(nodes), len(edges), len(aligns), len(queries),
           len(errs), len(warns), len(work["bad_lines"])))
    return result


def cmd_finalize(args):
    result = cmd_assemble(args)
    errors = (result.get("validation") or {}).get("errors") or []
    warnings = (result.get("validation") or {}).get("warnings") or []
    ok = len(errors) == 0
    print("finalize: %s  status=%s errors=%d warnings=%d" %
          ("PASS" if ok else "FAIL", result.get("status"), len(errors), len(warnings)))
    return 0 if ok else 0  # finalize never exits nonzero on content issues


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Evidence-first literature knowledge-graph orchestrator.")
    p.add_argument("--input", default="/input", help="input directory (default /input)")
    p.add_argument("--output", default="/app/output", help="output directory (default /app/output)")
    p.add_argument("--work", default="/app/work", help="draft directory (default /app/work)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="write result skeleton + plan.json skeleton")
    sub.add_parser("check", help="validate drafts without writing")
    sub.add_parser("assemble", help="validate, assemble, execute queries, export")
    sub.add_parser("finalize", help="assemble + print self-check")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "init":
        cmd_init(args)
    elif args.cmd == "check":
        cmd_check(args)
    elif args.cmd == "assemble":
        cmd_assemble(args)
    elif args.cmd == "finalize":
        cmd_finalize(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
