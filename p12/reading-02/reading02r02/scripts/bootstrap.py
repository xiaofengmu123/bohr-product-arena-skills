#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — discover /input, build manifest, and write an early partial result.

Deterministic, pure standard library. The point of this script is the "early
checkpoint" contract: within the first 3 minutes of the 900s budget it writes a
valid result.json skeleton so that any later failure still leaves a usable
deliverable. It never fabricates data: unknown fields stay null and missing
material is reported honestly.

Usage:
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""

import argparse
import datetime
import hashlib
import json
import os
import sys

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
MAX_FILE = 2 * 1024 * 1024  # soft limit: skip larger files and record why
IMAGE_TYPES = {"png", "jpeg", "gif", "webp", "tiff"}
TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xls"}


def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _sniff(head):
    """Return a coarse type from leading magic bytes, or None."""
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "gif"
    if head.startswith(b"RIFF") and len(head) >= 12 and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return "tiff"
    if head.startswith(b"PK\x03\x04"):
        return "zip_office"
    return None


def _decode_text(data):
    """Decode bytes as text with BOM/encoding tolerance. Returns str or None."""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, ValueError):
            continue
    return None


def _text_type(name, data):
    """Classify a non-binary file by content and extension."""
    text = _decode_text(data)
    if text is None:
        return "binary"
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            json.loads(text)
            return "json"
        except (ValueError, TypeError):
            pass
    ext = os.path.splitext(name)[1].lower()
    if ext in TABLE_EXT:
        return "table"
    if ext in (".md", ".markdown"):
        return "md"
    if ext in (".txt", ".log"):
        return "text"
    return "text"


def _walk(input_root, errors):
    """Yield (relpath, fullpath, size) for every regular file under input_root."""
    if not os.path.isdir(input_root):
        errors.append("input_root_missing:" + input_root)
        return
    for dirpath, dirnames, filenames in os.walk(input_root):
        dirnames.sort()
        filenames.sort()
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, input_root).replace("\\", "/")
            try:
                size = os.path.getsize(full)
            except OSError:
                errors.append("stat_failed:" + rel)
                continue
            yield rel, full, size


def discover(input_root):
    """Scan input_root and return (manifest, errors, degradations)."""
    errors = []
    degradations = []
    manifest = {
        "input_root": input_root,
        "generated_at": _utcnow(),
        "case_file": None,
        "task_file": None,
        "case_id": None,
        "output_contract": None,
        "contract_missing": True,
        "primary_image": None,
        "images": [],
        "tables": [],
        "pdfs": [],
        "office": [],
        "other_files": [],
        "skipped": [],
        "all_files": [],
    }
    for rel, full, size in _walk(input_root, errors):
        if size > MAX_FILE:
            manifest["skipped"].append({"path": rel, "reason": "too_large", "size": size})
            continue
        try:
            with open(full, "rb") as fh:
                data = fh.read()
        except OSError:
            errors.append("read_failed:" + rel)
            continue
        ftype = _sniff(data[:16]) or _text_type(os.path.basename(rel), data)
        entry = {"path": rel, "size": size, "type": ftype, "sha256": hashlib.sha256(data).hexdigest()}
        manifest["all_files"].append(entry)
        base = os.path.basename(rel).lower()
        if ftype in IMAGE_TYPES:
            manifest["images"].append(rel)
        elif ftype == "pdf":
            manifest["pdfs"].append(rel)
        elif ftype == "zip_office":
            manifest["office"].append(rel)
        elif ftype == "table" or os.path.splitext(rel)[1].lower() in TABLE_EXT:
            manifest["tables"].append(rel)
        else:
            manifest["other_files"].append(rel)
        if base == "case.json" and manifest["case_file"] is None:
            manifest["case_file"] = rel
        elif base == "task.md" and manifest["task_file"] is None:
            manifest["task_file"] = rel

    # Parse case.json (utf-8-sig tolerant).
    if manifest["case_file"]:
        full = os.path.join(input_root, manifest["case_file"])
        try:
            with open(full, "rb") as fh:
                data = fh.read()
            text = _decode_text(data)
            case = json.loads(text)
            manifest["case_id"] = case.get("case_id") or case.get("id")
            manifest["output_contract"] = case.get("output_contract")
            manifest["contract_missing"] = "output_contract" not in case
        except Exception as exc:  # noqa: BLE001 - report and continue
            errors.append("case_json_parse_failed:" + type(exc).__name__)

    # Primary image heuristic: prefer figure-like names, else largest image.
    if manifest["images"]:
        def key(rel):
            low = os.path.basename(rel).lower()
            named = any(k in low for k in ("fig", "figure", "chart", "plot", "graph", "\u56fe"))
            size = 0
            for e in manifest["all_files"]:
                if e["path"] == rel:
                    size = e["size"]
                    break
            return (0 if named else 1, -size)
        manifest["primary_image"] = sorted(manifest["images"], key=key)[0]
    return manifest, errors, degradations


def contract_fields(output_contract):
    """Return the list of field names to echo from output_contract."""
    if isinstance(output_contract, dict):
        return list(output_contract.keys())
    if isinstance(output_contract, list):
        return [str(x) for x in output_contract]
    if isinstance(output_contract, str) and output_contract.strip():
        return [output_contract.strip()]
    return ["answer"]


def build_skeleton(manifest, errors, degradations):
    """Return an honest early result.json skeleton (never empty)."""
    if manifest["case_file"] is None:
        status = "input_error"
    elif any(e.startswith("case_json_parse_failed") for e in errors):
        status = "input_error"
    elif not manifest["images"] and not manifest["tables"] and not manifest["pdfs"]:
        status = "insufficient_evidence"
    else:
        status = "partial"

    result = {
        "case_id": str(manifest["case_id"]) if manifest["case_id"] is not None else "unknown",
        "status": status,
        "figures": [],
        "tables": [],
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{"t": _utcnow(), "action": "bootstrap", "detail": "early partial skeleton"}],
        "errors": list(errors),
        "degradations": list(degradations),
        "limitations": [],
        "runtime": {"started_at": _utcnow(), "phase": "0_skeleton"},
    }
    for field in contract_fields(manifest["output_contract"]):
        result[field] = None
    if "answer" not in result:
        result["answer"] = None
    return result


def _write_json(path, obj, fallback_dir):
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return path, None
    except OSError as exc:
        if fallback_dir is None or path.startswith(fallback_dir):
            return None, str(exc)
        alt = os.path.join(fallback_dir, os.path.basename(path))
        try:
            with open(alt, "w", encoding="utf-8") as fh:
                json.dump(obj, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            return alt, None
        except OSError as exc2:
            return None, str(exc2)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Discover input and write an early result skeleton.")
    ap.add_argument("--input", default="/input", help="input directory (default /input)")
    ap.add_argument("--output", default="/app/output", help="output directory (default /app/output)")
    ap.add_argument("--work", default="/app/work", help="scratch directory (default /app/work)")
    args = ap.parse_args(argv)

    manifest, errors, degradations = discover(args.input)
    result = build_skeleton(manifest, errors, degradations)

    manifest_path, merr = _write_json(os.path.join(args.work, "manifest.json"), manifest, args.work)
    result_path, rerr = _write_json(os.path.join(args.output, "result.json"), result, args.output)
    if rerr:
        result_path, rerr = _write_json(os.path.join(args.output, "result.json"), result, args.work)

    summary = {
        "manifest": manifest_path,
        "result": result_path,
        "status": result["status"],
        "manifest_error": merr,
        "result_error": rerr,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
