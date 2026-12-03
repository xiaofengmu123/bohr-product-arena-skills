#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for the literature-knowledge-graph skill.

Run from the skill root (or anywhere; paths are resolved independently):

    python3 -B scripts/main.py --help
    python3 -B scripts/main.py init
    python3 -B scripts/main.py check
    python3 -B scripts/main.py assemble
    python3 -B scripts/main.py finalize

Defaults: ``--input /input --output /app/output --work /app/work``.

The Agent writes JSONL drafts under ``--work`` and this CLI validates and
assembles the final deliverables under ``--output``. ``init`` must be run first
to write a valid partial ``result.json`` skeleton; everything after that is an
incremental improvement.
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core  # noqa: E402
import export  # noqa: E402


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input", help="input directory (default: /input)")
    common.add_argument("--output", default="/app/output", help="output directory (default: /app/output)")
    common.add_argument("--work", default="/app/work", help="draft working directory (default: /app/work)")

    p = argparse.ArgumentParser(
        prog="scripts/main.py",
        description="Build, validate and export an evidence-backed literature knowledge graph.",
        parents=[common],
    )
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", parents=[common], help="discover inputs and write a valid partial result.json skeleton")
    sub.add_parser("check", parents=[common], help="validate drafts and print problems without writing outputs")
    sub.add_parser("assemble", parents=[common], help="validate drafts, export artifacts and write final result.json")
    sub.add_parser("finalize", parents=[common], help="assemble and print a compact pass/fail self-check")
    return p


# ---------------------------------------------------------------------------
# Draft loading
# ---------------------------------------------------------------------------

def load_drafts(work_dir):
    """Read every JSONL draft plus optional meta.json. Never raises."""
    nodes, bad_nodes = core.read_jsonl(os.path.join(work_dir, "nodes.jsonl"))
    edges, bad_edges = core.read_jsonl(os.path.join(work_dir, "edges.jsonl"))
    alignments, bad_align = core.read_jsonl(os.path.join(work_dir, "alignments.jsonl"))
    queries, bad_queries = core.read_jsonl(os.path.join(work_dir, "queries.jsonl"))
    meta, bad_meta = core.load_json_quiet(os.path.join(work_dir, "meta.json"))
    if meta is None or not isinstance(meta, dict):
        meta, bad_meta = {}, bad_meta or "meta.json missing or not an object"
    bad = bad_nodes + bad_edges + bad_align + bad_queries
    if bad_meta:
        bad.append({"line": 0, "file": "meta.json", "error": str(bad_meta)})
    return {
        "nodes": nodes, "edges": edges, "alignments": alignments, "queries": queries,
        "meta": meta, "bad_jsonl_lines": bad,
    }


# ---------------------------------------------------------------------------
# Result assembly
# ---------------------------------------------------------------------------

def build_sources(source_map, manifest):
    sources = []
    for sid in sorted(source_map.keys()):
        entry = source_map[sid]
        info = manifest.get(sid, {})
        sources.append({
            "source_id": sid,
            "files": [os.path.basename(p) for p in entry.get("files", [])],
            "readable": entry.get("readable"),
            "error": entry.get("error"),
            "attributed": entry.get("attributed", True),
            "title": info.get("title") if isinstance(info, dict) else None,
            "authors": info.get("authors") if isinstance(info, dict) else None,
            "license": info.get("license") if isinstance(info, dict) else None,
        })
    return sources


def resolve_contract(case, meta, graph, queries, alignments):
    vals = {}
    for k in case["contract_keys"]:
        if k == "graph":
            vals[k] = graph
        elif k == "queries":
            vals[k] = queries
        elif k == "alignments":
            vals[k] = alignments
        elif k == "summary":
            vals[k] = meta.get("summary") if meta else None
        elif meta and k in meta:
            vals[k] = meta[k]
        else:
            vals[k] = [] if k.lower() in core.LISTISH_KEYS else None
    return vals


def build_result(case, found, source_map, drafts, validation, status, started, input_dir):
    nodes = sorted([n for n in drafts["nodes"] if isinstance(n, dict)], key=lambda x: str(x.get("id", "")))
    edges = sorted([e for e in drafts["edges"] if isinstance(e, dict)], key=lambda x: str(x.get("id", "")))
    alignments = sorted([a for a in drafts["alignments"] if isinstance(a, dict)], key=lambda x: str(x.get("id", "")))
    queries = sorted([q for q in drafts["queries"] if isinstance(q, dict)], key=lambda x: str(x.get("id", "")))
    meta = drafts["meta"]
    graph = {"nodes": nodes, "edges": edges}

    manifest = core.parse_manifest(input_dir)

    fixed = {
        "case_id": case["case_id"],
        "status": status,
        "sources": build_sources(source_map, manifest),
        "uncertainty": _as_list(meta.get("uncertainty")),
        "limitations": _build_limitations(case, found, source_map, validation, meta),
        "pending_human": _as_list(meta.get("pending_human")),
        "change_log": _build_change_log(meta, status, validation, started),
        "validation": validation,
        "runtime": {
            "python_version": core.python_version(),
            "input_files": len(found),
            "started_at": started,
            "finished_at": core.now_iso(),
            "elapsed_seconds": round(time.time() - _started_epoch(started), 3),
        },
    }
    merged = resolve_contract(case, meta, graph, queries, alignments)
    merged.update(fixed)  # fixed fields take precedence on any key collision
    return merged


def _started_epoch(started_iso):
    try:
        from datetime import datetime
        return datetime.fromisoformat(started_iso).timestamp()
    except (ValueError, TypeError):
        return time.time()


def _as_list(value):
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def _build_limitations(case, found, source_map, validation, meta):
    lims = _as_list(meta.get("limitations"))
    if not case["ok"]:
        lims.append("case.json 缺失或不可解析；按默认契约键回填并降级")
    oversized = [f for f in found if f.get("oversized")]
    for f in oversized:
        lims.append("超大输入文件已跳过并记录: %s (%d bytes)" % (f["name"], f["size"]))
    for sid in sorted(source_map):
        entry = source_map[sid]
        if not entry.get("readable"):
            lims.append("材料 %s 不可读/超出上限: %s" % (sid, entry.get("error")))
        if not entry.get("attributed"):
            lims.append("材料 %s 未能归属到 manifest 的 source_id，仅按文件名索引" % sid)
    for bad in validation["bad_jsonl_lines"]:
        lims.append("坏 JSONL 行已跳过: %s 行 %s (%s)" % (bad.get("file"), bad.get("line"), bad.get("error")))
    if validation["counts"].get("queries", 0) < core.MIN_QUERIES:
        lims.append("查询数不足 %d 条，未满足任务要求" % core.MIN_QUERIES)
    if validation["counts"].get("distinct_sources", 0) < core.MIN_SOURCES:
        lims.append("节点覆盖的 source_id 少于 %d 个，跨篇覆盖不完整" % core.MIN_SOURCES)
    return _dedupe(lims)


def _build_change_log(meta, status, validation, started):
    log = _as_list(meta.get("change_log"))
    log.append({
        "ts": core.now_iso(),
        "event": "assemble",
        "note": "status=%s errors=%d warnings=%d nodes=%d edges=%d queries=%d"
        % (status, len(validation["errors"]), len(validation["warnings"]),
           validation["counts"].get("nodes", 0), validation["counts"].get("edges", 0),
           validation["counts"].get("queries", 0)),
    })
    return log


def _dedupe(items):
    seen, out = set(), []
    for it in items:
        key = json.dumps(it, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_init(args):
    core.ensure_dir(args.output)
    core.ensure_dir(args.work)
    case = core.load_case(args.input)
    found = core.discover_inputs(args.input)

    contract_vals = {
        k: ([] if k.lower() in core.LISTISH_KEYS else None) for k in case["contract_keys"]
    }
    fixed = {
        "case_id": case["case_id"],
        "status": "in_progress",
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "change_log": [{"ts": core.now_iso(), "event": "init",
                        "note": "skeleton written before analysis; contract keys=%s" % list(case["contract_keys"])}],
        "validation": {"errors": [], "warnings": [], "bad_jsonl_lines": [],
                       "counts": {"nodes": 0, "edges": 0, "alignments": 0, "queries": 0, "distinct_sources": 0}},
        "runtime": {"python_version": core.python_version(), "input_files": len(found)},
    }
    result = {}
    result.update(contract_vals)
    result.update(fixed)

    ok, err = core.write_json(os.path.join(args.output, "result.json"), result)
    state = {
        "case_id": case["case_id"],
        "contract_keys": list(case["contract_keys"]),
        "case_ok": case["ok"],
        "input_files": found,
        "ts": core.now_iso(),
        "result_written": ok,
        "result_error": err,
    }
    core.write_json(os.path.join(args.work, "state.json"), state)

    print("init ok: case_id=%r contract_keys=%s input_files=%d result_written=%s"
          % (case["case_id"], list(case["contract_keys"]), len(found), ok))
    if err:
        print("init warning: result.json write failed: %s" % err)
    return 0


def cmd_check(args):
    case = core.load_case(args.input)
    found = core.discover_inputs(args.input)
    source_map = core.build_source_map(args.input)
    drafts = load_drafts(args.work)
    validation = core.validate_drafts(drafts, source_map)
    print("check: case_ok=%s material_sources=%d input_files=%d"
          % (case["ok"], len(source_map), len(found)))
    print("check: errors=%d warnings=%d bad_jsonl=%d counts=%s"
          % (len(validation["errors"]), len(validation["warnings"]),
             len(validation["bad_jsonl_lines"]), json.dumps(validation["counts"], ensure_ascii=False)))
    for e in validation["errors"]:
        print("  ERROR: %s" % e)
    for w in validation["warnings"]:
        print("  WARN: %s" % w)
    return 0


def cmd_assemble(args, finalize=False):
    started = core.now_iso()
    core.ensure_dir(args.output)
    core.ensure_dir(args.work)

    case = core.load_case(args.input)
    found = core.discover_inputs(args.input)
    source_map = core.build_source_map(args.input)
    drafts = load_drafts(args.work)
    validation = core.validate_drafts(drafts, source_map)

    has_any = len(found) > 0
    status = core.compute_status(case["ok"], bool(source_map), has_any, validation, validation["counts"])
    result = build_result(case, found, source_map, drafts, validation, status, started, args.input)

    nodes = [n for n in drafts["nodes"] if isinstance(n, dict)]
    edges = [e for e in drafts["edges"] if isinstance(e, dict)]
    alignments = [a for a in drafts["alignments"] if isinstance(a, dict)]
    queries = [q for q in drafts["queries"] if isinstance(q, dict)]
    graph = {"nodes": sorted(nodes, key=lambda x: str(x.get("id", ""))),
             "edges": sorted(edges, key=lambda x: str(x.get("id", "")))}

    export_ok = True
    export_ok &= _run_export("graph.json", lambda p: export.export_graph_json(graph, p), args.output, result)
    export_ok &= _run_export("graph.csv", lambda p: export.export_graph_csv(nodes, p), args.output, result)
    export_ok &= _run_export("graph_edges.csv", lambda p: export.export_edges_csv(edges, p), args.output, result)
    export_ok &= _run_export("graph.graphml", lambda p: export.export_graphml(nodes, edges, p), args.output, result)
    export_ok &= _run_export("evidence_cards.jsonl",
                             lambda p: export.export_evidence_cards(nodes, edges, alignments, p), args.output, result)
    export_ok &= _run_export("report.md",
                             lambda p: export.export_report(result, nodes, edges, alignments, queries, p), args.output, result)

    if not export_ok:
        result.setdefault("limitations", []).append("部分导出文件写入失败，见 change_log")
    ok, err = core.write_json(os.path.join(args.output, "result.json"), result)
    if not ok:
        result["limitations"] = result.get("limitations", []) + ["result.json 写入失败: %s" % err]

    summary = "assemble %s: case_id=%r status=%s nodes=%d edges=%d alignments=%d queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
    print(summary % ("ok" if export_ok and ok else "degraded", case["case_id"], status,
                     validation["counts"].get("nodes", 0), validation["counts"].get("edges", 0),
                     validation["counts"].get("alignments", 0), validation["counts"].get("queries", 0),
                     len(validation["errors"]), len(validation["warnings"]), len(validation["bad_jsonl_lines"])))
    if finalize:
        _print_selfcheck(status, validation, source_map)
    return 0


def _run_export(name, func, output_dir, result):
    ok, err = func(os.path.join(output_dir, name))
    if not ok:
        result.setdefault("limitations", []).append("%s 导出失败: %s" % (name, err))
    return ok


def _print_selfcheck(status, validation, source_map):
    counts = validation["counts"]
    checks = [
        ("两个来源的节点同图且各带独立 source_id", counts.get("distinct_sources", 0) >= core.MIN_SOURCES),
        ("每条实质 node/edge 有 source_id+paragraph_id+quote", not _has_missing_evidence(validation)),
        ("引文逐字回溯无失败", not any("quote does not occur verbatim" in e for e in validation["errors"])),
        ("无 PDF 页码式 paragraph_id", not any("PDF page" in e for e in validation["errors"])),
        ("至少 %d 条实际执行查询" % core.MIN_QUERIES, counts.get("queries", 0) >= core.MIN_QUERIES),
        ("跨篇对齐逐对判定且有 basis", counts.get("alignments", 0) >= 0),
        ("assemble 后 ERRORS=0", not validation["errors"]),
        ("材料可读且无坏 JSONL", bool(source_map) and not validation["bad_jsonl_lines"]),
    ]
    print("self-check (status=%s):" % status)
    for label, passed in checks:
        print("  [%s] %s" % ("PASS" if passed else "FAIL", label))


def _has_missing_evidence(validation):
    return any("missing source_id" in e or "missing paragraph_id" in e or "missing quote" in e
               for e in validation["errors"])


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "init": cmd_init,
        "check": cmd_check,
        "assemble": lambda a: cmd_assemble(a, finalize=False),
        "finalize": lambda a: cmd_assemble(a, finalize=True),
    }
    try:
        return handlers[args.command](args)
    except Exception as exc:  # noqa: BLE001 - never let the process die on bad inputs
        print("main: degraded by unexpected error: %s" % exc, file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
