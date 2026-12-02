#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrator for the literature-knowledge-graph Skill.

Run from the Skill root directory (paths below are resolved relative to the
current working directory). Standard library only.

Subcommands:
  init       Discover inputs and write a valid partial result.json skeleton.
             Call this FIRST, within the first minutes of the run.
  assemble   Read the Agent's draft JSONL files, validate, export artifacts,
             and write the final result.json. Safe to call repeatedly.
  finalize   Same as assemble but also prints a compact pass/fail self-check.
  check      Validate the draft files without writing outputs (exit 0).

Defaults: --input /input  --output /app/output  --work /app/work
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import graph as G  # noqa: E402
import export as X  # noqa: E402


DEFAULT_CONTRACT_KEYS = ["graph", "queries", "alignments", "summary"]
LISTISH_KEYS = {"nodes", "edges", "queries", "alignments", "sources", "uncertainty",
                "change_log", "errors", "limitations", "evidence", "pending_human",
                "degradations"}
MAX_FILE_BYTES = 8 * 1024 * 1024


def now_iso():
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def classify(name):
    n = name.lower()
    if n == "case.json":
        return "case"
    if n in ("task.md", "task.txt"):
        return "task"
    if n == "corpus-manifest.json":
        return "manifest"
    if n == "material.json":
        return "material_index"
    if n == "primary-material.json":
        return "primary"
    if n == "secondary-material.json":
        return "secondary"
    if n == "primary-publisher.xml":
        return "primary_xml"
    if n == "secondary-publisher.xml":
        return "secondary_xml"
    if n == "resources.yaml" or n.endswith("resources.yaml"):
        return "resources"
    if n.endswith(".pdf"):
        return "pdf"
    if n.endswith(".json"):
        return "json"
    if n.endswith(".xml"):
        return "xml"
    if n.endswith(".md"):
        return "markdown"
    return "other"


def discover_inputs(input_dir):
    found = []
    if not os.path.isdir(input_dir):
        return found
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            path = os.path.join(root, fn)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            found.append({
                "name": fn,
                "path": path,
                "kind": classify(fn),
                "size": size,
                "rel": os.path.relpath(path, input_dir),
            })
    return found


def load_case(input_dir):
    """Return (case_id, contract_keys). Never raises."""
    case_path = os.path.join(input_dir, "case.json")
    case_id = None
    keys = list(DEFAULT_CONTRACT_KEYS)
    if os.path.isfile(case_path):
        try:
            case = G.load_json(case_path)
        except Exception:
            case = None
        if isinstance(case, dict):
            case_id = (case.get("case_id") or case.get("id")
                       or case.get("caseId") or case.get("challenge_id"))
            contract = case.get("output_contract") or case.get("outputContract")
            if isinstance(contract, dict):
                keys = [k for k in contract.keys()]
            elif isinstance(contract, list):
                keys = [k for k in contract if isinstance(k, str)]
            if not keys:
                keys = list(DEFAULT_CONTRACT_KEYS)
    return case_id, keys


# ---------------------------------------------------------------------------
# JSONL reading
# ---------------------------------------------------------------------------

def read_jsonl(path):
    items, bad = [], []
    if not os.path.isfile(path):
        return items, bad
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            bad.append({"line": i, "error": str(exc)})
    return items, bad


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------

def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

def cmd_init(args):
    input_dir, output_dir, work_dir = args.input, args.output, args.work
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    case_id, contract_keys = load_case(input_dir)
    found = discover_inputs(input_dir)

    skeleton = {
        "case_id": case_id,
        "status": "in_progress",
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "change_log": [{"ts": now_iso(), "event": "init",
                        "note": "skeleton written before analysis"}],
    }
    for k in contract_keys:
        skeleton[k] = [] if k.lower() in LISTISH_KEYS else None

    state = {
        "case_id": case_id,
        "contract_keys": contract_keys,
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "started_at": now_iso(),
        "files": found,
    }

    write_json(os.path.join(work_dir, "state.json"), state)
    write_json(os.path.join(output_dir, "result.json"), skeleton)
    print("init ok: case_id=%r contract_keys=%r files=%d"
          % (case_id, contract_keys, len(found)))
    for f in found:
        if f["kind"] in ("case", "manifest", "material_index", "primary", "secondary"):
            print("  found [%s] %s" % (f["kind"], f["path"]))


# ---------------------------------------------------------------------------
# assemble
# ---------------------------------------------------------------------------

def load_manifest_aliases(found):
    """Map source identifiers (DOI/id/source_id/url) to 'primary'/'secondary'.

    The corpus manifest may be a list or a dict with a 'papers'/'documents'
    list, or a dict keyed by 'primary'/'secondary'. Order in a plain list is
    taken as [primary, secondary]; an explicit kind/role/source_id in an entry
    overrides the positional guess. Returns {norm_key: kind}.
    """
    aliases = {}
    mf = next((f for f in found if f["kind"] == "manifest"), None)
    if not mf:
        return aliases
    try:
        doc = G.load_json(mf["path"])
    except Exception:
        return aliases
    entries = []
    if isinstance(doc, list):
        entries = doc
    elif isinstance(doc, dict):
        for key in ("papers", "documents", "items", "entries", "sources"):
            if isinstance(doc.get(key), list):
                entries = doc[key]
                break
        else:
            for k in ("primary", "secondary"):
                if isinstance(doc.get(k), dict):
                    entries.append(doc[k])
    for i, e in enumerate(entries):
        kind = "primary" if i == 0 else ("secondary" if i == 1 else None)
        if isinstance(e, dict):
            ek = e.get("kind") or e.get("role") or e.get("source_id")
            if ek in ("primary", "secondary"):
                kind = ek
            for key in ("doi", "id", "source_id", "url", "DOI"):
                v = e.get(key)
                if isinstance(v, str) and v:
                    aliases[G._norm_key(v)] = kind
    return aliases


def load_material_paragraph_index(found):
    """Build {source_key: {norm_paragraph_id: text}} with alias keys.

    Each material document is registered under its own kind ('primary'/
    'secondary') plus any document-level ids (source_id/doi/id) and any
    manifest alias that resolves to the same kind, so nodes keyed by DOI or by
    'primary'/'secondary' both verify.
    """
    aliases = load_manifest_aliases(found)
    index = {}
    for f in found:
        if f["kind"] not in ("primary", "secondary"):
            continue
        try:
            doc = G.load_json(f["path"])
        except Exception:
            continue
        kind = f["kind"]
        para = G.build_paragraph_index(doc)
        keys = {kind}
        if isinstance(doc, dict):
            for k in ("source_id", "doi", "id", "DOI"):
                v = doc.get(k)
                if isinstance(v, str) and v:
                    keys.add(G._norm_key(v))
        for alias, alias_kind in aliases.items():
            if alias_kind == kind:
                keys.add(alias)
        for k in keys:
            index[k] = para
    return index


def cmd_assemble(args):
    input_dir, output_dir, work_dir = args.input, args.output, args.work
    ensure_dir(output_dir)
    ensure_dir(work_dir)

    case_id, contract_keys = load_case(input_dir)
    found = discover_inputs(input_dir)

    nodes, bad_n = read_jsonl(os.path.join(work_dir, "nodes.jsonl"))
    edges, bad_e = read_jsonl(os.path.join(work_dir, "edges.jsonl"))
    aligns, bad_a = read_jsonl(os.path.join(work_dir, "alignments.jsonl"))
    queries, bad_q = read_jsonl(os.path.join(work_dir, "queries.jsonl"))

    meta = {}
    meta_path = os.path.join(work_dir, "meta.json")
    if os.path.isfile(meta_path):
        try:
            meta = G.load_json(meta_path)
        except Exception:
            meta = {}

    # material texts for verbatim-quote verification
    para_index = load_material_paragraph_index(found)

    issues = G.validate_graph(nodes, edges, aligns, queries)
    issues += G.verify_quotes_against_materials(nodes, edges, aligns, para_index)

    bad_total = len(bad_n) + len(bad_e) + len(bad_a) + len(bad_q)
    for b in (bad_n + bad_e + bad_a + bad_q):
        issues.append({"level": "error", "where": "jsonl", "id": None,
                       "message": "bad JSONL line %s: %s" % (b.get("line"), b.get("error"))})

    n_errors = len(G.errors_only(issues))
    n_warn = len(G.warnings_only(issues))

    status = meta.get("status")
    if status not in G.STATUS:
        if not nodes and not edges and not (found and any(f["kind"] in ("primary", "secondary")
                                                         for f in found)):
            status = "insufficient_evidence"
        elif n_errors:
            status = "partial"
        else:
            status = "partial" if not nodes or not edges else "ok"

    # contract fields: values come from meta.contract if the Agent filled them,
    # otherwise default to the assembled graph structures where names match.
    contract_values = meta.get("contract") if isinstance(meta.get("contract"), dict) else {}
    result = {
        "case_id": case_id or meta.get("case_id"),
        "status": status,
        "sources": meta.get("sources") or _build_sources(found),
        "uncertainty": meta.get("uncertainty") or [],
        "limitations": meta.get("limitations") or [],
        "change_log": (meta.get("change_log") or []) + [
            {"ts": now_iso(), "event": "assemble",
             "note": "nodes=%d edges=%d alignments=%d queries=%d errors=%d warnings=%d"
                     % (len(nodes), len(edges), len(aligns), len(queries), n_errors, n_warn)}],
        "graph": {"nodes": nodes, "edges": edges,
                  "node_count": len(nodes), "edge_count": len(edges)},
        "alignments": aligns,
        "queries": queries,
        "summary": meta.get("summary"),
        "validation": {
            "errors": n_errors,
            "warnings": n_warn,
            "issues": issues,
            "bad_jsonl_lines": bad_total,
        },
    }

    # ensure every contract key is present and verbatim-named
    for k in contract_keys:
        if k in result:
            continue
        if k in contract_values:
            result[k] = contract_values[k]
        elif k in ("graph",):
            result[k] = result["graph"]
        elif k in ("alignments", "queries", "summary", "sources", "uncertainty",
                   "limitations", "change_log"):
            result[k] = result[k]
        else:
            result[k] = contract_values.get(k, [] if k.lower() in LISTISH_KEYS else None)

    write_json(os.path.join(output_dir, "result.json"), result)

    # editable / machine-checkable exports
    X.write_graph_json(os.path.join(output_dir, "graph.json"), nodes, edges)
    X.write_graph_csv(os.path.join(output_dir, "graph.csv"), nodes, edges)
    X.write_graph_graphml(os.path.join(output_dir, "graph.graphml"), nodes, edges)
    X.write_evidence_cards(os.path.join(output_dir, "evidence_cards.jsonl"),
                           nodes, edges, aligns)
    X.write_report(os.path.join(output_dir, "report.md"), result, nodes, edges,
                   aligns, queries, issues)

    print("assemble ok: case_id=%r status=%r nodes=%d edges=%d alignments=%d "
          "queries=%d ERRORS=%d WARNINGS=%d bad_jsonl=%d"
          % (result["case_id"], status, len(nodes), len(edges), len(aligns),
             len(queries), n_errors, n_warn, bad_total))
    for i in issues:
        if i.get("level") == "error":
            print("  [error] %s id=%s: %s" % (i.get("where"), i.get("id"), i.get("message")))
    return result


def _build_sources(found):
    return [{"name": f["name"], "kind": f["kind"], "size": f["size"]}
            for f in found if f["kind"] in ("case", "task", "manifest", "material_index",
                                            "primary", "secondary", "primary_xml",
                                            "secondary_xml", "resources")]


def cmd_check(args):
    work_dir = args.work
    nodes, bad_n = read_jsonl(os.path.join(work_dir, "nodes.jsonl"))
    edges, bad_e = read_jsonl(os.path.join(work_dir, "edges.jsonl"))
    aligns, bad_a = read_jsonl(os.path.join(work_dir, "alignments.jsonl"))
    queries, bad_q = read_jsonl(os.path.join(work_dir, "queries.jsonl"))
    issues = G.validate_graph(nodes, edges, aligns, queries)
    n_err = len(G.errors_only(issues))
    n_warn = len(G.warnings_only(issues))
    print("check: nodes=%d edges=%d alignments=%d queries=%d ERRORS=%d WARNINGS=%d "
          "bad_jsonl=%d"
          % (len(nodes), len(edges), len(aligns), len(queries), n_err, n_warn,
             len(bad_n) + len(bad_e) + len(bad_a) + len(bad_q)))
    for i in issues:
        print("  [%s] %s id=%s: %s" % (i.get("level"), i.get("where"), i.get("id"),
                                       i.get("message")))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        description="Literature knowledge-graph Skill orchestrator")
    p.add_argument("--input", default="/input", help="input dir (default /input)")
    p.add_argument("--output", default="/app/output", help="output dir (default /app/output)")
    p.add_argument("--work", default="/app/work", help="work dir (default /app/work)")
    sub = p.add_subparsers(dest="command")

    # allow the same flags after the subcommand as well, without clobbering
    # values already given before it
    def add_common(sp):
        sp.add_argument("--input", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        sp.add_argument("--output", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        sp.add_argument("--work", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    for name, hlp in (("init", "discover inputs and write result skeleton"),
                      ("assemble", "validate drafts and write final result"),
                      ("finalize", "assemble + print compact pass/fail"),
                      ("check", "validate drafts without writing")):
        sp = sub.add_parser(name, help=hlp)
        add_common(sp)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        cmd_init(args)
    elif args.command == "assemble":
        cmd_assemble(args)
    elif args.command == "finalize":
        result = cmd_assemble(args)
        if isinstance(result, dict):
            v = result.get("validation") or {}
            ok = v.get("errors", 0) == 0
            print("SELF-CHECK: %s (errors=%s warnings=%s)"
                  % ("PASS" if ok else "FAIL", v.get("errors", 0), v.get("warnings", 0)))
    elif args.command == "check":
        cmd_check(args)
    else:
        parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
