#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — Phase 0.

Discover /input, read case.json + task.md, and write the first legal
result.json skeleton plus the planning intermediate representation
(plan.json) and a working manifest. Never crashes on bad input; always
writes a legal partial result.

Pure standard library. Deterministic apart from wall-clock timestamps.
"""
import argparse
import datetime
import hashlib
import json
import os
import sys

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def read_text_robust(path, max_bytes=MAX_FILE_BYTES):
    """Read a file as text, tolerating BOM and common encodings."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(max_bytes + 1)
    except OSError as exc:
        return None, "read_error:%s" % exc
    if len(data) > max_bytes:
        return None, "too_large"
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("latin-1", errors="replace"), "latin-1"


def sniff_kind(path):
    """Classify a file without trusting the extension alone."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return "unreadable"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image"
    text = head.decode("latin-1", errors="ignore").lstrip("\ufeff \t\r\n")
    low = text.lower()
    if low.startswith("<?xml") or (path.lower().endswith(".xml")):
        return "xml"
    if low.startswith("{"):
        return "json"
    if path.lower().endswith(".md"):
        return "md"
    return "other"


def discover(root):
    """Walk the input tree; return a list of dicts for usable files."""
    items = []
    if not os.path.isdir(root):
        return items
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            kind = sniff_kind(full)
            rel = os.path.relpath(full, root).replace("\\", "/")
            items.append({
                "path": full,
                "rel": rel,
                "name": name,
                "size": size,
                "kind": kind,
                "skipped": size > MAX_FILE_BYTES,
            })
    return items


def parse_case_json(items):
    """Return (case_id, output_contract_fields, raw_contract, errors, json_obj)."""
    errors = []
    case_obj = None
    for it in items:
        if it["name"].lower() == "case.json" and it["kind"] == "json":
            text, status = read_text_robust(it["path"])
            if status.startswith("read_error"):
                errors.append("case.json unreadable: %s" % status)
                continue
            if status == "too_large":
                errors.append("case.json too large, skipped")
                continue
            try:
                case_obj = json.loads(text)
            except (ValueError, TypeError) as exc:
                errors.append("case.json invalid JSON: %s" % exc)
            break
    if case_obj is None:
        return None, ["answer"], None, errors, None

    case_id = None
    for key in ("case_id", "id", "armiId"):
        val = case_obj.get(key)
        if isinstance(val, str) and val:
            case_id = val
            break
    if case_id is None:
        case_id = "case-unknown"

    contract = case_obj.get("output_contract")
    fields = []
    raw_contract = contract
    if isinstance(contract, dict):
        fields = list(contract.keys())
    elif isinstance(contract, list):
        for entry in contract:
            if isinstance(entry, str):
                fields.append(entry)
            elif isinstance(entry, dict):
                for k in ("name", "field", "key"):
                    if isinstance(entry.get(k), str):
                        fields.append(entry[k])
                        break
    if not fields:
        fields = ["answer"]
    return case_id, fields, raw_contract, errors, case_obj


def infer_mathml(items):
    """Whether any xml file actually carries MathML math nodes."""
    for it in items:
        if it["kind"] != "xml" or it["skipped"]:
            continue
        text, status = read_text_robust(it["path"])
        if status.startswith("read_error") or status == "too_large":
            continue
        if "<math" in text or "MathML" in text:
            return True
    return False


def build_skeleton(case_id, fields, items, errors):
    """Build the deterministic result skeleton."""
    reserved = {"case_id", "status", "formulas", "variables", "derivations",
                "verification", "artifacts", "sources", "uncertainty",
                "pending_human", "errors", "degradations", "limitations",
                "change_log"}
    result = {}
    # Contract fields first, original key names, unknown values null/[].
    for f in fields:
        result[f] = None
    result["case_id"] = case_id
    result["status"] = "partial"
    result["formulas"] = []
    result["variables"] = []
    result["derivations"] = []
    result["verification"] = []
    result["artifacts"] = {
        "plan": "plan.json",
        "formula_model": "formula_model.json",
        "symbol_table": "symbol_table.json",
        "derivation_model": "derivation_model.json",
        "verification_model": "verification_model.json",
        "report": "report.md",
    }
    result["sources"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["errors"] = list(errors)
    result["degradations"] = []
    result["limitations"] = []
    result["change_log"] = [{
        "t": now_iso(), "step": "bootstrap",
        "detail": "skeleton written (%d contract fields)" % len(fields),
    }]
    # Sanity: reserved keys win in the unlikely event of a name collision.
    for key in reserved:
        result.setdefault(key, None)
    return result


def build_plan(case_id, fields, items, has_mathml):
    """Planning intermediate representation (the verifiability backbone)."""
    materials = []
    for it in items:
        materials.append({
            "rel": it["rel"], "kind": it["kind"], "size": it["size"],
            "skipped": it["skipped"],
            "note": "too_large" if it["skipped"] else "",
        })
    return {
        "schema": "formula-plan/1.0",
        "case_id": case_id,
        "created_at": now_iso(),
        "contract_fields": fields,
        "has_mathml": has_mathml,
        "materials": materials,
        "evidence_policy": {
            "locator_format": "file#source_id | file:pN.colN.bN",
            "provenance_levels": ["source", "context", "common"],
            "quote_required": True,
            "conflict_tag": "source_conflict",
        },
        "phase_plan": [
            {"phase": 0, "window": "0-3min", "requests": 4, "out": "skeleton + plan"},
            {"phase": 1, "window": "3-10min", "requests": 16, "out": "formula_model + symbol_table"},
            {"phase": 2, "window": "10-14min", "requests": 36, "out": "semantics + derivations + verification"},
            {"phase": 3, "window": "14-14.5min", "requests": 6, "out": "selftest + report"},
            {"phase": 4, "window": "14.5-15min", "requests": 2, "out": "finalize"},
        ],
        "targets": {
            "formula_ids": [], "symbol_ids": [], "derivation_ids": [], "verification_ids": [],
        },
        "assumptions": [],
        "degradation_notes": [],
    }


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def write_scaffolds(output_dir, case_id):
    """Pre-write valid empty scaffolds for every declared artifact, so no
    declared product is ever missing after Phase 0."""
    t = now_iso()
    scaffolds = {
        "formula_model.json": {"schema": "formula-model/1.0", "created_at": t,
                                "formula_count": 0, "formulas": [], "errors": []},
        "symbol_table.json": {"schema": "symbol-table/1.0", "created_at": t, "symbols": []},
        "derivation_model.json": {"schema": "derivation-model/1.0", "created_at": t, "steps": []},
        "verification_model.json": {"schema": "verification-model/1.0", "created_at": t,
                                    "records": []},
    }
    for name, obj in scaffolds.items():
        write_json(os.path.join(output_dir, name), obj)
    report = os.path.join(output_dir, "report.md")
    if not os.path.isfile(report):
        with open(report, "w", encoding="utf-8") as fh:
            fh.write("# 处理报告（骨架）\n\n- case_id: %s\n- 状态：partial 骨架已落盘，等待增量填充。\n\n"
                     "本文件在阶段 2 由 Agent 补全：公式清单、变量表摘要、推导与核验结论、局限与待人工项。\n" % case_id)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Phase 0 bootstrap: discover input and write a legal skeleton.")
    ap.add_argument("--input", default=DEFAULT_INPUT)
    ap.add_argument("--output", default=DEFAULT_OUTPUT)
    ap.add_argument("--work", default=DEFAULT_WORK)
    args = ap.parse_args(argv)

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    items = discover(args.input)
    case_id, fields, raw_contract, errors, case_obj = parse_case_json(items)
    has_mathml = infer_mathml(items)

    # Determine the honest initial status.
    if not os.path.isdir(args.input) or not items:
        status = "input_error" if os.path.isdir(args.input) is False else "insufficient_evidence"
        if status == "input_error":
            errors.append("input directory missing: %s" % args.input)
        else:
            errors.append("input directory empty")
    elif case_obj is None:
        status = "input_error"
        if not any(e.startswith("case.json invalid") for e in errors):
            errors.append("case.json missing or invalid")
    else:
        status = "partial"

    result = build_skeleton(case_id, fields, items, errors)
    result["status"] = status

    plan = build_plan(case_id, fields, items, has_mathml)
    if errors:
        plan["degradation_notes"] = list(errors)

    manifest = {
        "case_id": case_id,
        "created_at": now_iso(),
        "input": args.input,
        "files": items,
        "output_contract": raw_contract if raw_contract is not None else {"answer": None},
    }

    write_json(os.path.join(args.output, "result.json"), result)
    write_json(os.path.join(args.output, "plan.json"), plan)
    write_json(os.path.join(args.work, "manifest.json"), manifest)
    write_scaffolds(args.output, case_id)

    print("bootstrap ok: status=%s case_id=%s files=%d contract_fields=%d has_mathml=%s"
          % (status, case_id, len(items), len(fields), has_mathml))
    return 0


if __name__ == "__main__":
    sys.exit(main())
