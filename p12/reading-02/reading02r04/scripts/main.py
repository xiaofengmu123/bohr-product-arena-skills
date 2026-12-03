#!/usr/bin/env python3
"""sci-chart-reading bootstrap / orchestration / verify.

Bootstrap (default mode):
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work

Verify (final-check mode):
    python3 -B scripts/main.py --verify \
        --input /input/case.json --output /app/output/result.json

Standard library only. Deterministic: same input -> same skeleton.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

VERSION = "1.0.0"
STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
ALLOWED_STATUS = {STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR}

# Size limits: text files skip above text_limit; binary (pdf/image) above binary_limit.
TEXT_LIMIT = 2_000_000        # 2 MB
BINARY_LIMIT = 25_000_000     # 25 MB

TEXT_EXTENSIONS = {".json", ".md", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".xml", ".log"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
PDF_EXTENSIONS = {".pdf"}


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_head(path: str, n: int = 8) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def sniff_type(path: str) -> str:
    head = read_head(path, 8)
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image"
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in PDF_EXTENSIONS:
        return "pdf"
    if ext in TEXT_EXTENSIONS:
        return "text"
    return "unknown"


def discover(input_dir: str):
    """Return (files, errors). files = list of dicts with path/name/rel/type/size/skipped."""
    files = []
    errors = []
    if not os.path.isdir(input_dir):
        return files, [{"item": "input_dir_missing", "detail": input_dir}]
    for root, _dirs, names in os.walk(input_dir):
        names = sorted(names)
        for name in names:
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
            except OSError as exc:
                errors.append({"item": "stat_failed", "path": full, "detail": str(exc)})
                continue
            ftype = sniff_type(full)
            limit = BINARY_LIMIT if ftype in ("pdf", "image") else TEXT_LIMIT
            skipped = size > limit
            files.append({
                "path": full,
                "name": name,
                "rel": os.path.relpath(full, input_dir),
                "type": ftype,
                "size": size,
                "skipped": skipped,
                "limit": limit,
            })
    return files, errors


def find_case_json(files) -> dict | None:
    for f in files:
        if f["name"].lower() == "case.json" and not f["skipped"]:
            return f
    # fallback: any file literally named case.json in subdirs
    for f in files:
        if f["name"].lower() == "case.json":
            return f
    return None


def load_text(path: str) -> str:
    """Read text with utf-8-sig; fall back to utf-8 with replacement, then latin-1."""
    raw = b""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def parse_json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return None


def extract_case_id(case) -> str:
    if isinstance(case, dict):
        for key in ("case_id", "caseId", "id", "task_id"):
            val = case.get(key)
            if isinstance(val, str) and val:
                return val
            if isinstance(val, (int, float)):
                return str(val)
    return ""


def field_default(spec) -> object:
    """Infer a safe default for an output_contract field spec."""
    if spec is None:
        return None
    hint = ""
    if isinstance(spec, str):
        hint = spec.lower()
    elif isinstance(spec, dict):
        hint = " ".join(str(v).lower() for v in spec.values())
        if spec.get("type"):
            hint += " " + str(spec["type"]).lower()
    elif isinstance(spec, (list, tuple)):
        return []
    if any(k in hint for k in ("array", "list", "[]", "sequence", "多", "表", "数组")):
        return []
    return None


def extract_contract_fields(case):
    """Return ordered list of (field_name, default) from output_contract."""
    fields = []
    if isinstance(case, dict):
        oc = case.get("output_contract")
    else:
        oc = None
    if isinstance(oc, dict):
        if "fields" in oc and isinstance(oc["fields"], (list, tuple)):
            for item in oc["fields"]:
                if isinstance(item, str):
                    fields.append((item, None))
                elif isinstance(item, dict):
                    name = item.get("name") or item.get("key") or item.get("field") or item.get("id")
                    if name:
                        fields.append((str(name), field_default(item)))
        else:
            for key, spec in oc.items():
                fields.append((str(key), field_default(spec)))
    elif isinstance(oc, (list, tuple)):
        for item in oc:
            if isinstance(item, str):
                fields.append((item, None))
            elif isinstance(item, dict):
                name = item.get("name") or item.get("key") or item.get("field") or item.get("id")
                if name:
                    fields.append((str(name), field_default(item)))
    if not fields:
        fields.append(("answer", None))
    return fields


def build_skeleton(case_id: str, fields, status: str, start_iso: str) -> dict:
    result = {"case_id": case_id, "status": status}
    for name, default in fields:
        if name not in result:
            result[name] = default
    result["figures"] = []
    result["tables"] = []
    result["sources"] = []
    result["uncertainty"] = {
        "not_reported": [],
        "conflicts": [],
        "low_confidence": [],
    }
    result["pending_human"] = []
    result["change_log"] = [
        {"time": start_iso, "action": "bootstrap", "detail": "skeleton written", "version": VERSION}
    ]
    result["errors"] = []
    result["degradations"] = []
    result["limitations"] = []
    result["runtime"] = {
        "started_at": start_iso,
        "finished_at": None,
        "duration_s": None,
        "script": "main.py",
        "version": VERSION,
    }
    return result


def add_log_entry(result: dict, action: str, detail: str, time_iso: str) -> None:
    result.setdefault("change_log", []).append(
        {"time": time_iso, "action": action, "detail": detail}
    )


def finalize_runtime(result: dict, start_iso: str, finish_iso: str) -> None:
    rt = result.setdefault("runtime", {})
    rt["finished_at"] = finish_iso
    if start_iso:
        try:
            start = datetime.datetime.fromisoformat(start_iso)
            finish = datetime.datetime.fromisoformat(finish_iso)
            rt["duration_s"] = max(0.0, round((finish - start).total_seconds(), 3))
        except ValueError:
            rt["duration_s"] = None


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def write_manifest(work_dir: str, files, errors, case_id: str, start_iso: str) -> str:
    os.makedirs(work_dir, exist_ok=True)
    manifest = {
        "case_id": case_id,
        "generated_at": start_iso,
        "files": files,
        "errors": errors,
        "version": VERSION,
    }
    path = os.path.join(work_dir, "manifest.json")
    write_json(path, manifest)
    return path


def bootstrap(input_dir: str, output_dir: str, work_dir: str) -> dict:
    start_iso = now_iso()
    files, discover_errors = discover(input_dir)
    result = None
    degradations = []
    errors = list(discover_errors)

    case_file = find_case_json(files)
    case = None
    case_id = ""
    fields = [("answer", None)]

    # Material = non-metadata inputs (pdf/image or text other than case.json/task.md).
    metadata_names = {"case.json", "task.md"}
    material_files = [
        f for f in files
        if not f["skipped"]
        and (f["type"] in ("pdf", "image")
             or (f["type"] == "text" and f["name"].lower() not in metadata_names))
    ]

    if case_file is None:
        if not files:
            # Empty input directory: nothing to work with at all.
            status = STATUS_INSUFFICIENT
            errors.append({"item": "empty_input", "detail": "/input contains no files"})
        elif not material_files:
            status = STATUS_INSUFFICIENT
            errors.append({"item": "case_json_missing", "detail": "/input/case.json not found"})
        else:
            status = STATUS_INPUT_ERROR
            errors.append({"item": "case_json_missing", "detail": "/input/case.json not found but material files present"})
    elif case_file.get("skipped"):
        status = STATUS_INPUT_ERROR
        errors.append({"item": "case_json_skipped", "detail": f"case.json over size limit ({case_file['size']} > {case_file['limit']})"})
    else:
        text = load_text(case_file["path"])
        if not text:
            status = STATUS_INPUT_ERROR
            errors.append({"item": "case_json_unreadable", "path": case_file["rel"]})
        else:
            case = parse_json(text)
            if case is None:
                status = STATUS_INPUT_ERROR
                errors.append({"item": "case_json_bad_json", "path": case_file["rel"]})
            else:
                case_id = extract_case_id(case)
                fields = extract_contract_fields(case)
                if not material_files:
                    status = STATUS_INSUFFICIENT
                    degradations.append("no usable material files found")
                else:
                    status = STATUS_PARTIAL

    result = build_skeleton(case_id, fields, status, start_iso)
    result["errors"] = errors
    result["degradations"] = degradations
    if degradations:
        add_log_entry(result, "degrade", "; ".join(degradations), start_iso)

    finish_iso = now_iso()
    finalize_runtime(result, start_iso, finish_iso)

    write_json(os.path.join(output_dir, "result.json"), result)
    write_manifest(work_dir, files, errors, case_id, start_iso)
    return result


def verify_case(result: dict) -> list:
    """Return list of problem strings (empty means pass)."""
    problems = []
    if not isinstance(result, dict):
        return ["result is not a JSON object"]
    if not isinstance(result.get("case_id"), str) or not result["case_id"]:
        problems.append("case_id missing or not a non-empty string")
    if result.get("status") not in ALLOWED_STATUS:
        problems.append(f"status must be one of {sorted(ALLOWED_STATUS)}, got {result.get('status')!r}")
    if not isinstance(result.get("sources"), list):
        problems.append("sources missing or not a list")
    uc = result.get("uncertainty")
    if not isinstance(uc, dict):
        problems.append("uncertainty missing or not an object")
    else:
        for key in ("not_reported", "conflicts", "low_confidence"):
            if key not in uc or not isinstance(uc[key], list):
                problems.append(f"uncertainty.{key} missing or not a list")
    if not isinstance(result.get("change_log"), list):
        problems.append("change_log missing or not a list")
    for key in ("pending_human", "errors", "degradations", "limitations"):
        if key not in result or not isinstance(result[key], list):
            problems.append(f"{key} missing or not a list")
    if "figures" not in result or not isinstance(result.get("figures"), list):
        problems.append("figures missing or not a list")
    if "tables" not in result or not isinstance(result.get("tables"), list):
        problems.append("tables missing or not a list")
    return problems


def verify(result_path: str, case_path: str | None) -> tuple[bool, list]:
    problems = []
    if not os.path.isfile(result_path):
        return False, ["result.json not found at " + result_path]
    text = load_text(result_path)
    result = parse_json(text)
    if result is None:
        return False, ["result.json is not valid JSON"]
    problems.extend(verify_case(result))
    # Cross-check output_contract fields when case.json available.
    if case_path and os.path.isfile(case_path):
        case = parse_json(load_text(case_path))
        if isinstance(case, dict):
            for name, _default in extract_contract_fields(case):
                if name not in result:
                    problems.append(f"output_contract field {name!r} missing from result")
        else:
            problems.append("case.json is not valid JSON (skipped contract cross-check)")
    return (len(problems) == 0), problems


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="sci-chart-reading bootstrap and verify (stdlib only).",
    )
    p.add_argument("--input", default="/input", help="input directory (default /input)")
    p.add_argument("--output", default="/app/output", help="output directory (default /app/output)")
    p.add_argument("--work", default="/app/work", help="work directory (default /app/work)")
    p.add_argument("--verify", action="store_true", help="verify result.json instead of bootstrapping")
    p.add_argument("--case", default=None, help="case.json path for verify cross-check (default /input/case.json)")
    p.add_argument("--version", action="version", version=VERSION)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.verify:
        case_path = args.case or os.path.join(args.input, "case.json")
        result_path = args.output if args.output.endswith(".json") else os.path.join(args.output, "result.json")
        ok, problems = verify(result_path, case_path)
        if ok:
            print("verify: OK")
            return 0
        for prob in problems:
            print("verify: FAIL - " + prob)
        return 1
    bootstrap(args.input, args.output, args.work)
    print(f"bootstrap: wrote {os.path.join(args.output, 'result.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
