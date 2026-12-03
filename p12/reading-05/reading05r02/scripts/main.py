#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py -- orchestrator for the formula-reading Skill.

Subcommands (all standard library only, deterministic, relative-path safe):

  bootstrap  phase 0/1: discover /input, write a *valid partial* result.json
             skeleton within the first minutes, then deterministically convert
             any MathML XML (source-formulas.xml / publisher-source.xml) to
             LaTeX so the "recognise exactly" layer is already complete before
             any model reasoning is spent.
  extract    re-run the deterministic MathML -> LaTeX inventory into editable
             artifacts (formulas.json, formulas.tex, variables.json) and
             refresh result.json `sources`.
  finalize   stamp runtime, back-fill any missing contract fields, and run the
             built-in verify (exit code 0 only when the result is valid).
  verify     validate /app/output/result.json against the output contract.

Exit codes: 0 = ok; 1 = verification/usage error.  No exception is allowed to
leave an empty artifact behind: bootstrap always writes a legal skeleton.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mathml2latex  # noqa: E402

VERSION = "1.0.0"
BUDGET = {"seconds": 900, "model_requests": 64, "tokens_per_response": 16384}
MAX_FILE_BYTES = 2 * 1024 * 1024
RESERVED_KEYS = {
    "case_id", "status", "version", "output_contract", "fields", "sources",
    "uncertainty", "pending_human", "change_log", "errors", "degradations",
    "runtime",
}
ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def utc_ts() -> float:
    return time.time()


def log_change(result: dict, event: str, detail: str = "") -> None:
    entry = {"ts": now_iso(), "event": event, "detail": detail}
    result.setdefault("change_log", []).append(entry)


def load_json(path: str):
    """Read JSON with BOM/encoding tolerance; return None on any failure."""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return None


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def read_text(path: str, cap: int = 200_000) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(cap)
    except Exception:
        return ""


def file_kind(name: str, head: bytes) -> str:
    low = name.lower()
    if low.endswith(".json") and "case" in low:
        return "case_json"
    if low.endswith(".md"):
        return "markdown"
    if low.endswith(".xml"):
        return "xml"
    if low.endswith(".pdf") or head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG"):
        return "image_png"
    if head.startswith(b"\xff\xd8"):
        return "image_jpeg"
    if low.endswith((".tex", ".txt")):
        return "text"
    return "other"


def discover(input_dir: str) -> dict:
    """Scan /input recursively; never assume fixed names. Returns inventory."""
    inventory = {
        "files": [],
        "case_json": None,
        "task_md": None,
        "xml": [],
        "pdf": [],
        "images": [],
        "skipped": [],
        "degradations": [],
    }
    if not os.path.isdir(input_dir):
        inventory["degradations"].append("input_dir_missing:%s" % input_dir)
        return inventory
    for root, _dirs, names in os.walk(input_dir):
        _dirs.sort()  # deterministic traversal across runs
        for name in sorted(names):
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                inventory["degradations"].append("stat_error:%s" % exc)
                continue
            if size > MAX_FILE_BYTES:
                inventory["skipped"].append({"path": path, "reason": "too_large"})
                continue
            head = b""
            try:
                with open(path, "rb") as fh:
                    head = fh.read(8)
            except OSError as exc:
                inventory["degradations"].append("read_error:%s:%s" % (path, exc))
                continue
            kind = file_kind(name, head)
            rec = {"path": path, "name": name, "size": size, "kind": kind}
            inventory["files"].append(rec)
            if kind == "case_json" and inventory["case_json"] is None:
                inventory["case_json"] = path
            elif kind == "markdown" and "task" in name and inventory["task_md"] is None:
                inventory["task_md"] = path
            elif kind == "xml":
                inventory["xml"].append(path)
            elif kind == "pdf":
                inventory["pdf"].append(path)
            elif kind.startswith("image_"):
                inventory["images"].append(path)
    return inventory


def load_contract(case: dict):
    """Return (field_names, raw_contract). Missing contract defaults to ['answer']."""
    if not isinstance(case, dict):
        return ["answer"], {}
    oc = case.get("output_contract")
    if oc is None:
        return ["answer"], {}
    if isinstance(oc, dict):
        if "fields" in oc and isinstance(oc["fields"], list):
            fields = []
            for item in oc["fields"]:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict):
                    fields.append(item.get("name") or item.get("key") or item.get("field") or "")
            return [f for f in fields if f], oc
        return list(oc.keys()), oc
    if isinstance(oc, list):
        fields = []
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                fields.append(item.get("name") or item.get("key") or item.get("field") or "")
        return [f for f in fields if f], {"fields": oc}
    return ["answer"], {}


def case_id_of(case, case_path) -> str:
    if isinstance(case, dict):
        for key in ("case_id", "id", "caseId"):
            if isinstance(case.get(key), str) and case.get(key):
                return case[key]
    if case_path:
        return os.path.splitext(os.path.basename(case_path))[0]
    return "unknown"


def build_skeleton(case_id: str, fields, raw_contract, started: float) -> dict:
    result = {
        "case_id": case_id,
        "status": "partial",
        "version": VERSION,
        "output_contract": raw_contract,
        "fields": {},
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "runtime": {
            "started_at": now_iso(),
            "started_epoch": round(started, 3),
            "budget": dict(BUDGET),
            "finished_at": None,
            "elapsed_seconds": None,
        },
    }
    for f in fields:
        result["fields"][f] = {"value": None, "status": "not_reported", "evidence": []}
        if f not in RESERVED_KEYS:
            result[f] = None
    return result


def build_formula_sources(xml_files) -> tuple:
    """Deterministically parse XML, returning (sources, inventory_records)."""
    records = mathml2latex.parse_dir(xml_files)
    sources = []
    for rec in records:
        if rec.get("error"):
            continue
        for f in rec["formulas"]:
            loc = "%s#%s" % (rec["file"], f["source_id"] or ("math[%d]" % f["index"]))
            sources.append({
                "locator": loc,
                "page": None,
                "type": "mathml",
                "quote": f["raw_mathml"],
                "latex": f["latex"],
                "identifiers": f["identifiers"],
            })
    return sources, records


def write_formula_artifacts(out_dir: str, records) -> list:
    """Write editable, reusable artifacts; returns paths written."""
    paths = []
    clean = []
    for rec in records:
        if rec.get("error"):
            clean.append(rec)
            continue
        formulas = []
        for f in rec["formulas"]:
            formulas.append({
                "source_id": f["source_id"],
                "latex": f["latex"],
                "identifiers": f["identifiers"],
                "numbers": f["numbers"],
                "latex_issues": f["latex_issues"],
                "raw_mathml": f["raw_mathml"],
            })
        clean.append({"file": rec["file"], "count": rec["count"], "formulas": formulas})
    fjson = os.path.join(out_dir, "formulas.json")
    write_json(fjson, clean)
    paths.append(fjson)

    ftex = os.path.join(out_dir, "formulas.tex")
    lines = [
        "% Generated deterministic MathML -> LaTeX inventory (no semantic edits).",
        "\\documentclass{article}",
        "\\usepackage{amsmath,amssymb}",
        "\\begin{document}",
    ]
    n = 0
    for rec in clean:
        for f in rec.get("formulas", []):
            n += 1
            loc = f["source_id"] or "math[%d]" % n
            lines.append("%% [%d] %s" % (n, loc))
            lines.append("\\begin{equation}")
            lines.append(f["latex"])
            lines.append("\\end{equation}")
    lines.append("\\end{document}")
    with open(ftex, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    paths.append(ftex)

    # Variable table skeleton from cross-formula identifiers.
    var_map = {}
    for rec in clean:
        for f in rec.get("formulas", []):
            loc = "%s#%s" % (rec["file"], f["source_id"] or ("math[%d]" % f["index"]))
            for ident in f["identifiers"]:
                var_map.setdefault(ident, {
                    "symbol": ident,
                    "first_formula": loc,
                    "definition": None,
                    "units": None,
                    "value_range": None,
                    "status": "not_reported",
                    "evidence": [],
                })
    vjson = os.path.join(out_dir, "variables.json")
    write_json(vjson, sorted(var_map.values(), key=lambda d: d["symbol"]))
    paths.append(vjson)
    return paths


def cmd_bootstrap(args) -> int:
    started = utc_ts()
    inventory = discover(args.input)
    case = None
    if inventory["case_json"]:
        case = load_json(inventory["case_json"])
    fields, raw_contract = load_contract(case)
    case_id = case_id_of(case, inventory["case_json"])
    result = build_skeleton(case_id, fields, raw_contract, started)

    if inventory["degradations"]:
        result["degradations"].extend(inventory["degradations"])
    for rec in inventory["skipped"]:
        result["degradations"].append("skipped:%s:%s" % (rec["path"], rec["reason"]))

    # Status inference for the skeleton.
    if case is None:
        result["status"] = "input_error"
        result["errors"].append("case_json_missing_or_invalid")
        result["pending_human"].append("provide a valid /input/case.json")
    elif not inventory["files"]:
        result["status"] = "insufficient_evidence"
        result["uncertainty"]["not_reported"].append("no_input_materials")
    else:
        result["status"] = "partial"

    # Deterministic MathML conversion right now (phase 0/1 value, no model cost).
    if inventory["xml"]:
        sources, records = write_bootstrap_extract(args, result, inventory["xml"])
        log_change(result, "extract_deterministic", "%d formula(s) from %d XML file(s)" % (
            sum(r["count"] for r in records if not r.get("error")), len(inventory["xml"])))
    else:
        result["uncertainty"]["not_reported"].append(
            "no_xml_mathml: derivation/recomputation branch must stay partial/insufficient")
        log_change(result, "bootstrap", "no MathML XML found; skeleton only")

    # Manifest (agent-facing inventory, kept in work dir).
    os.makedirs(args.work, exist_ok=True)
    manifest = {
        "case_id": case_id,
        "inventory": inventory,
        "contract_fields": fields,
        "status": result["status"],
    }
    write_json(os.path.join(args.work, "manifest.json"), manifest)

    log_change(result, "bootstrap", "valid partial skeleton written")
    write_json(os.path.join(args.output, "result.json"), result)
    _print_phase("bootstrap", result)
    return 0


def write_bootstrap_extract(args, result: dict, xml_files) -> tuple:
    sources, records = build_formula_sources(xml_files)
    result["sources"].extend(sources)
    if args.output:
        write_formula_artifacts(args.output, records)
    return sources, records


def cmd_extract(args) -> int:
    inventory = discover(args.input)
    result_path = os.path.join(args.output, "result.json")
    result = load_json(result_path)
    if result is None:
        result = build_skeleton(case_id_of(None, inventory["case_json"]), ["answer"], {},
                                utc_ts())
        result["status"] = "input_error"
        result["errors"].append("result_json_missing_for_extract")

    if not inventory["xml"]:
        result["uncertainty"].setdefault("not_reported", []).append(
            "no_xml_mathml_found_in_extract")
        write_json(result_path, result)
        _print_phase("extract", result)
        return 0

    sources, records = build_formula_sources(inventory["xml"])
    # Replace only deterministic formula sources; keep agent-added text sources.
    result["sources"] = [s for s in result.get("sources", []) if s.get("type") != "mathml"]
    result["sources"].extend(sources)
    paths = write_formula_artifacts(args.output, records)
    log_change(result, "extract", "artifacts: %s" % ", ".join(os.path.basename(p) for p in paths))
    write_json(result_path, result)
    _print_phase("extract", result)
    return 0


def verify_result(result: dict, fields) -> list:
    """Return a list of problem strings (empty = valid)."""
    problems = []
    if not isinstance(result, dict):
        return ["result_not_object"]
    if not isinstance(result.get("case_id"), str) or not result["case_id"]:
        problems.append("missing_case_id")
    if result.get("status") not in ALLOWED_STATUS:
        problems.append("invalid_status")
    for f in fields:
        if f not in result:
            problems.append("missing_contract_field:%s" % f)
    if not isinstance(result.get("sources"), list):
        problems.append("sources_not_list")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict):
                problems.append("source_%d_not_object" % i)
                continue
            if not s.get("locator") or not (s.get("quote") or s.get("latex")):
                problems.append("source_%d_missing_evidence" % i)
    uc = result.get("uncertainty")
    if not isinstance(uc, dict) or not {"not_reported", "conflicts", "low_confidence"}.issubset(uc):
        problems.append("uncertainty_incomplete")
    if not isinstance(result.get("change_log"), list):
        problems.append("change_log_missing")
    return problems


def cmd_verify(args) -> int:
    result_path = os.path.join(args.output, "result.json")
    result = load_json(result_path)
    if result is None:
        print("FAIL: result.json missing or invalid JSON")
        return 1
    inventory = discover(args.input)
    case = load_json(inventory["case_json"]) if inventory["case_json"] else None
    fields, _ = load_contract(case)
    problems = verify_result(result, fields)
    for p in problems:
        print("PROBLEM:", p)
    print("verify:", "ok" if not problems else "failed", "| fields=%d | sources=%d" % (
        len(fields), len(result.get("sources", []))))
    return 0 if not problems else 1


def cmd_finalize(args) -> int:
    result_path = os.path.join(args.output, "result.json")
    result = load_json(result_path)
    if result is None:
        print("FAIL: no result.json to finalize")
        return 1
    inventory = discover(args.input)
    case = load_json(inventory["case_json"]) if inventory["case_json"] else None
    fields, raw_contract = load_contract(case)

    # Back-fill contract fields the agent left untouched (never silently drop).
    result.setdefault("fields", {})
    for f in fields:
        result["fields"].setdefault(f, {"value": None, "status": "not_reported", "evidence": []})
        if f not in RESERVED_KEYS and f not in result:
            result[f] = None

    result.setdefault("sources", [])
    result.setdefault("uncertainty", {"not_reported": [], "conflicts": [], "low_confidence": []})
    result.setdefault("pending_human", [])
    result.setdefault("change_log", [])
    result.setdefault("errors", [])
    result.setdefault("degradations", [])

    rt = result.setdefault("runtime", {})
    rt["finished_at"] = now_iso()
    rt["elapsed_seconds"] = round(utc_ts() - rt.get("started_epoch", utc_ts()), 3)
    rt["budget"] = dict(BUDGET)

    log_change(result, "finalize", "stamped runtime and back-filled contract fields")
    write_json(result_path, result)

    problems = verify_result(result, fields)
    for p in problems:
        print("PROBLEM:", p)
    print("finalize:", "ok" if not problems else "failed", "| status=%s" % result.get("status"))
    return 0 if not problems else 1


def _print_phase(name: str, result: dict) -> None:
    print("%s: status=%s case=%s fields=%d sources=%d" % (
        name, result.get("status"), result.get("case_id"),
        len(result.get("fields", {})), len(result.get("sources", []))))


def _add_paths(p):
    p.add_argument("--input", default="/input", help="runtime input dir")
    p.add_argument("--output", default="/app/output", help="final artifact dir")
    p.add_argument("--work", default="/app/work", help="temporary work dir")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Formula-reading Skill orchestrator.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    _add_paths(sub.add_parser("bootstrap", help="phase 0/1: valid partial skeleton + deterministic extract"))
    _add_paths(sub.add_parser("extract", help="re-run MathML->LaTeX inventory"))
    _add_paths(sub.add_parser("finalize", help="back-fill, stamp runtime, verify"))
    _add_paths(sub.add_parser("verify", help="validate result.json"))
    args = ap.parse_args(argv)

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    return {
        "bootstrap": cmd_bootstrap,
        "extract": cmd_extract,
        "finalize": cmd_finalize,
        "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
