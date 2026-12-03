#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Formula-reading skill orchestrator.

Responsibilities (kept thin; the formula engine lives in formulas.py):
  1. discover inputs without assuming fixed filenames/key names;
  2. read /input/case.json tolerantly, extract case_id + output_contract;
  3. write a legal partial result.json skeleton *immediately* (phase 0), then
     improve incrementally -- no exception ever leaves an empty artifact;
  4. run the MathML -> Formula IR pipeline on discovered XML, merge results;
  5. write editable artifacts (formulas.json, symbols.json, publisher_text.txt,
     report.md) under /app/output/;
  6. verify the final result.json on demand.

Invocation is always relative to the skill root:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

import formulas

DEFAULTS = {"input": "/input", "output": "/app/output", "work": "/app/work"}
MAX_FILE_BYTES = 2 * 1024 * 1024
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log(result, event, detail=""):
    result.setdefault("change_log", [])
    result["change_log"].append({
        "time": now_iso(),
        "event": event,
        "detail": detail,
    })


def add_degradation(result, text):
    result.setdefault("degradations", [])
    if text not in result["degradations"]:
        result["degradations"].append(text)


def add_limitation(result, text):
    result.setdefault("limitations", [])
    if text not in result["limitations"]:
        result["limitations"].append(text)


def add_error(result, text):
    result.setdefault("errors", [])
    if text not in result["errors"]:
        result["errors"].append(text)


def default_for_contract(key):
    """Pick a null default for an unknown output_contract field."""
    k = key.lower()
    if k.endswith("s") or any(w in k for w in
                             ("list", "table", "steps", "fields", "formula",
                              "variable", "derivation", "check", "verification",
                              "answer", "source", "evidence", "items", "symbols")):
        return []
    return None


# --------------------------------------------------------------------------
# Input discovery
# --------------------------------------------------------------------------
def _read_head(path, n=8):
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def _kind_of(path):
    head = _read_head(path)
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC):
        return "image"
    if head.lstrip().startswith((b"<", b"\xef\xbb\xbf<")):
        return "xml"
    return "text"


def discover(input_dir):
    """Return manifest dict with lists of discovered files, never assuming names."""
    files = []
    for base, _dirs, names in os.walk(input_dir):
        for name in names:
            path = os.path.join(base, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            files.append({
                "path": path,
                "rel": os.path.relpath(path, input_dir),
                "name": name,
                "size": size,
                "kind": _kind_of(path),
                "skipped": size > MAX_FILE_BYTES,
            })
    return files


def find_case_file(input_dir, files):
    for f in files:
        if f["name"] == "case.json" and not f["skipped"]:
            return f["path"]
    # fallback: any *.json that looks like a case definition
    for f in files:
        if f["name"].lower().endswith(".json") and not f["skipped"]:
            return f["path"]
    return None


def read_case(input_dir):
    """Read case.json tolerantly. Returns (case_json, errors, files, case_issue).

    case_issue is None (ok), 'missing' (no case.json), or 'bad' (bad JSON /
    non-object), so callers can pick an honest status.
    """
    files = discover(input_dir)
    errors = []
    case_issue = None
    case_path = find_case_file(input_dir, files)
    case_json = {}
    if case_path is None:
        errors.append("no case.json found under %s" % input_dir)
        case_issue = "missing"
        return case_json, errors, files, case_issue
    try:
        with open(case_path, "r", encoding="utf-8-sig", errors="replace") as f:
            raw = f.read()
        case_json = json.loads(raw) if raw.strip() else {}
        if not isinstance(case_json, dict):
            case_json = {"_raw": case_json}
            errors.append("case.json is not a JSON object; wrapped under _raw")
            case_issue = "bad"
    except ValueError as exc:
        errors.append("bad JSON in %s: %s" % (case_path, exc))
        case_json = {}
        case_issue = "bad"
    return case_json, errors, files, case_issue


def extract_case_id(case_json, input_dir):
    for key in ("case_id", "caseId", "id", "armiId", "challenge_id"):
        v = case_json.get(key)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v)
    # fall back to challenge_id embedded in task.md if present
    task_path = os.path.join(input_dir, "task.md")
    try:
        with open(task_path, "r", encoding="utf-8-sig", errors="replace") as f:
            m = re.search(r"challenge_id[:：]\s*`?([A-Za-z0-9._-]+)", f.read())
        if m:
            return "case-" + m.group(1)
    except OSError:
        pass
    return "unknown-case"


def extract_contract(case_json):
    contract = case_json.get("output_contract")
    if isinstance(contract, dict) and contract:
        return dict(contract)
    if isinstance(contract, list):
        return {str(k): None for k in contract}
    return {"answer": None}


# --------------------------------------------------------------------------
# Result assembly
# --------------------------------------------------------------------------
def build_skeleton(case_id, contract, status="partial"):
    result = {
        "case_id": case_id,
        "status": status,
    }
    for key in contract:
        result[key] = default_for_contract(key)
    result.update({
        "formulas": [],
        "variables": [],
        "verification": [],
        "sources": [],
        "uncertainty": {
            "not_reported": [],
            "conflicts": [],
            "low_confidence": [],
        },
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "limitations": [],
        "change_log": [],
        "runtime": {
            "started": now_iso(),
            "finished": None,
            "elapsed_seconds": None,
        },
    })
    return result


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def merge_formula_results(result, xml_results, formulas_file):
    """Fold Formula IR into result.json + editable artifacts."""
    all_formulas = []
    for path, items in xml_results:
        if isinstance(items, dict):  # error dict
            continue
        for it in items:
            if isinstance(it, dict):
                it = dict(it)
                it["source_file"] = os.path.basename(path)
                all_formulas.append(it)
    result["formulas"] = all_formulas

    # variable table: union of symbols, keyed by (token, role)
    symbols = {}
    for f in all_formulas:
        for s in f.get("symbols", []):
            key = (s["token"], s["role"])
            if key not in symbols:
                symbols[key] = dict(s)
    result["variables"] = list(symbols.values())

    # light merge into matching output_contract fields
    for key in result:
        kl = key.lower()
        if key in ("case_id", "status", "sources", "uncertainty", "change_log",
                   "formulas", "variables", "verification", "errors",
                   "degradations", "limitations", "pending_human", "runtime"):
            continue
        if "formula" in kl and result[key] in (None, []):
            result[key] = [f["latex"] for f in all_formulas]
        elif ("variable" in kl or "symbol" in kl) and result[key] in (None, []):
            result[key] = result["variables"]

    # editable artifacts
    write_json(os.path.join(os.path.dirname(formulas_file), "formulas.json"),
               all_formulas)
    write_json(os.path.join(os.path.dirname(formulas_file), "symbols.json"),
               result["variables"])
    return result


def finalize_runtime(result):
    started = result.get("runtime", {}).get("started")
    result.setdefault("runtime", {})["finished"] = now_iso()
    try:
        if started:
            s = time.mktime(time.strptime(started, "%Y-%m-%dT%H:%M:%SZ"))
            result["runtime"]["elapsed_seconds"] = round(time.time() - s, 2)
    except (ValueError, OverflowError):
        result["runtime"]["elapsed_seconds"] = None
    return result


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="Formula-reading skill orchestrator")
    ap.add_argument("--input", default=DEFAULTS["input"])
    ap.add_argument("--output", default=DEFAULTS["output"])
    ap.add_argument("--work", default=DEFAULTS["work"])
    ap.add_argument("--skeleton-only", action="store_true",
                    help="phase 0: write result skeleton only")
    ap.add_argument("--verify", action="store_true",
                    help="validate an existing result.json and exit")
    args = ap.parse_args(argv)

    for d in (args.input, args.output, args.work):
        os.makedirs(d, exist_ok=True)

    result_path = os.path.join(args.output, "result.json")

    if args.verify:
        if not os.path.exists(result_path):
            print("verify: result.json not found", file=sys.stderr)
            return 1
        with open(result_path, "r", encoding="utf-8") as f:
            result = json.load(f)
        problems = formulas.verify_result(result)
        for p in problems:
            print("verify:", p)
        print("verify: %d problem(s)" % len(problems))
        return 1 if problems else 0

    t0 = time.time()
    case_json, read_errors, files, case_issue = read_case(args.input)
    case_id = extract_case_id(case_json, args.input)
    contract = extract_contract(case_json)

    if case_issue == "bad":
        status = "input_error"
    elif case_issue == "missing":
        status = "insufficient_evidence"
    else:
        status = "partial"
    result = build_skeleton(case_id, contract, status=status)
    for e in read_errors:
        add_error(result, e)
    if case_issue == "missing":
        add_uncertainty_not_reported(
            result, "no case.json / task definition available in /input")
    log(result, "skeleton_written",
        "contract keys: %s" % (",".join(contract.keys()) if contract else "answer"))
    write_json(result_path, result)

    if args.skeleton_only:
        finalize_runtime(result)
        write_json(result_path, result)
        print("skeleton written:", result_path)
        return 0

    # phase 1: formula extraction from MathML XML
    xml_files = [f for f in files
                 if f["kind"] == "xml" and not f["skipped"]
                 and "formula" in f["name"].lower()]
    # also accept publisher XML only if no formula subset exists
    if not xml_files:
        xml_files = [f for f in files
                     if f["kind"] == "xml" and not f["skipped"]]

    xml_results = []
    for f in xml_files:
        try:
            if "source-formulas" in f["name"].lower() or "formula" in f["name"].lower():
                formulas_list, _ = formulas.process_xml_file(f["path"])
            else:
                formulas_list = []  # publisher XML: used for definitions, not structure
                try:
                    formulas_list, _ = formulas.process_xml_file(f["path"])
                except Exception:  # noqa: BLE001
                    formulas_list = []
            xml_results.append((f["path"], formulas_list))
            n = len(formulas_list) if isinstance(formulas_list, list) else 0
            log(result, "formulas_extracted",
                "%s: %d formula(s)" % (f["name"], n))
        except Exception as exc:  # noqa: BLE001
            add_error(result, "%s: %s" % (f["name"], exc))
            add_limitation(result, "xml_parse_failed:%s" % f["name"])

    if not any(isinstance(v, list) and v for _, v in xml_results):
        add_limitation(result,
                       "no_structural_formula_representation: MathML formula "
                       "subset missing; derivation/replay cannot be reconstructed. "
                       "Report partial/insufficient_evidence, never fabricate.")
        add_uncertainty_not_reported(result,
            "no MathML formula nodes available for structural reconstruction")

    merge_formula_results(result, xml_results, result_path)

    # publisher-source.xml -> plain text for symbol definition search
    for f in files:
        if f["kind"] == "xml" and "publisher-source" in f["name"].lower() \
                and not f["skipped"]:
            try:
                with open(f["path"], "r", encoding="utf-8-sig", errors="replace") as fh:
                    raw = fh.read()
                plain = formulas.xml_to_plain_text(raw)
                write_text(os.path.join(args.output, "publisher_text.txt"), plain)
                result["publisher_text_chars"] = len(plain)
                log(result, "publisher_text_extracted",
                    "%s: %d chars" % (f["name"], len(plain)))
            except Exception as exc:  # noqa: BLE001
                add_error(result, "%s: %s" % (f["name"], exc))

    # phase 2/3 marker: agent fills the rest; verification runs on demand
    for f in files:
        if f["kind"] == "pdf" and not f["skipped"]:
            result.setdefault("pdf_inputs", []).append(f["rel"])

    status_hint = "ok"
    if result.get("limitations") or result.get("errors"):
        status_hint = "partial"
    # never upgrade an insufficient_evidence / input_error status, and never
    # silently claim "ok" when structural formula material is missing.
    if result.get("status") not in ("input_error", "insufficient_evidence"):
        if any(isinstance(v, list) and v for _, v in xml_results):
            result["status"] = status_hint
        else:
            result["status"] = "insufficient_evidence"

    finalize_runtime(result)
    write_json(result_path, result)

    print("result written:", result_path)
    print("status:", result["status"], "| formulas:",
          len(result["formulas"]), "| variables:", len(result["variables"]))
    return 0


def add_uncertainty_not_reported(result, text):
    result.setdefault("uncertainty", {})
    result["uncertainty"].setdefault("not_reported", [])
    if text not in result["uncertainty"]["not_reported"]:
        result["uncertainty"]["not_reported"].append(text)


if __name__ == "__main__":
    sys.exit(main())
