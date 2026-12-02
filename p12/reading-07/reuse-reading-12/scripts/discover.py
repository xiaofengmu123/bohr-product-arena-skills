#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Input discovery for the literature-data-cleaning Skill.

Scans an input directory recursively, classifies files, reads case.json /
task.md, and writes an inventory + extracted output_contract so the calling
Agent (and the cleaning pipeline) knows exactly what material is available.

Usage:
  python3 -B scripts/discover.py --input /input --work /app/work --output /app/output

Exit code is always 0; problems are recorded inside inventory.json instead of
crashing the harness.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

TABLE_EXTS = {".csv", ".tsv", ".txt", ".tab"}
JSON_EXTS = {".json", ".jsonl"}
PDF_EXTS = {".pdf"}
DOC_EXTS = {".md", ".txt", ".html", ".xml"}
OFFICE_EXTS = {".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".svg"}


def classify_file(name):
    ext = os.path.splitext(name)[1].lower()
    base = name.lower()
    if base == "case.json" or base == "input.json":
        return "case"
    if base in ("task.md", "task.txt", "task.json"):
        return "task"
    if ext in JSON_EXTS:
        return "json"
    if ext in TABLE_EXTS:
        return "table"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in OFFICE_EXTS:
        return "office"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in DOC_EXTS:
        return "document"
    return "other"


def scan_input(root):
    files = []
    if not os.path.isdir(root):
        return files, ["input directory does not exist: %s" % root]
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root)
            if os.path.islink(full):
                continue
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            files.append({
                "path": full,
                "rel": rel.replace(os.sep, "/"),
                "name": fn,
                "type": classify_file(fn),
                "size": size,
            })
    return files, []


def load_case(files, root):
    case_path = None
    task_path = None
    for f in files:
        if f["type"] == "case" and case_path is None:
            case_path = f["path"]
        if f["type"] == "task" and task_path is None:
            task_path = f["path"]
    case_obj, case_error = None, None
    task_text, task_error = None, None
    if case_path:
        case_obj, case_error = lib.read_json(case_path)
    if task_path:
        res = lib.read_text(task_path)
        task_text = res.get("text")
        task_error = res.get("error")
    contract = lib.extract_output_contract(case_obj, task_text)
    return {
        "case_path": case_path,
        "task_path": task_path,
        "case_error": case_error,
        "task_error": task_error,
        "output_contract": contract,
        "case_id": _find_case_id(case_obj, case_path),
    }


def _find_case_id(case_obj, case_path):
    if isinstance(case_obj, dict):
        for k in ("case_id", "caseId", "id"):
            if case_obj.get(k):
                return str(case_obj[k])
    if case_path:
        return os.path.splitext(os.path.basename(case_path))[0]
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Discover input files and output_contract for the cleaning Skill.")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    args = ap.parse_args(argv)

    t0 = time.time()
    files, scan_errors = scan_input(args.input)
    case_info = load_case(files, args.input)

    inventory = {
        "skill": "literature-data-cleaning",
        "version": lib.VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "input_dir": args.input,
        "n_files": len(files),
        "files": files,
        "scan_errors": scan_errors,
        "case": case_info,
        "runtime_seconds": round(time.time() - t0, 3),
    }

    os.makedirs(args.work, exist_ok=True)
    out_path = os.path.join(args.work, "inventory.json")
    err = lib.write_json(inventory, out_path)
    if err:
        print("[discover] WARN could not write inventory: %s" % err, file=sys.stderr)
    else:
        print("[discover] wrote %s" % out_path)

    by_type = {}
    for f in files:
        by_type[f["type"]] = by_type.get(f["type"], 0) + 1
    print("[discover] %d file(s) in %s: %s" % (
        len(files), args.input,
        ", ".join("%s=%d" % (k, by_type[k]) for k in sorted(by_type)) or "none"))
    if case_info["output_contract"] is not None:
        if isinstance(case_info["output_contract"], dict):
            print("[discover] output_contract fields: %s" %
                  ", ".join(sorted(case_info["output_contract"].keys())))
        else:
            print("[discover] output_contract found (non-dict: %s)" %
                  type(case_info["output_contract"]).__name__)
    else:
        print("[discover] no explicit output_contract found")
    if scan_errors:
        for e in scan_errors:
            print("[discover] WARN %s" % e, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
