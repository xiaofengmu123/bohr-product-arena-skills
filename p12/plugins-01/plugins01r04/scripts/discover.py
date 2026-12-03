"""Input discovery and robust text/JSON loading.

Standard library only. Designed to never crash on malformed input: BOM,
bad encodings, and broken JSON all degrade gracefully and are recorded.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

CAP_BYTES = 2 * 1024 * 1024  # per-file cap; larger files are skipped

TEXT_EXTS = {
    ".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".bib", ".tex", ".log", ".rst",
}


def read_text(path, cap_bytes: int = CAP_BYTES):
    """Read a file as text, stripping a UTF-8 BOM and falling back across
    encodings. Returns (text_or_None, encoding_or_None, errors_list).
    """
    errors = []
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        return None, None, [f"stat failed: {exc}"]
    if size > cap_bytes:
        return None, None, [f"skipped: {size} bytes exceeds cap {cap_bytes}"]
    try:
        data = p.read_bytes()
    except OSError as exc:
        return None, None, [f"read failed: {exc}"]
    if data[:3] == b"\xef\xbb\xbf":
        data = data[3:]
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), enc, errors
        except UnicodeDecodeError as exc:
            errors.append(f"{enc} decode failed: {exc}")
    # latin-1 is a total function on bytes, so this line is unreachable;
    # kept for clarity.
    return None, None, errors + ["no encoding succeeded"]


def load_json(path, cap_bytes: int = CAP_BYTES):
    """Load a JSON file tolerantly. Returns (obj_or_None, errors_list)."""
    text, _enc, errs = read_text(path, cap_bytes)
    if text is None:
        return None, errs
    try:
        return json.loads(text), errs
    except json.JSONDecodeError as exc:
        return None, errs + [
            f"bad JSON at line {exc.lineno} col {exc.colno}: {exc.msg}"
        ]
    except ValueError as exc:
        return None, errs + [f"JSON error: {exc}"]


def _entry(root: Path, p: Path):
    try:
        rel = p.relative_to(root).as_posix()
    except ValueError:
        rel = p.name
    return {
        "path": str(p),
        "rel": rel,
        "size": p.stat().st_size,
        "name": p.name,
        "lower": p.name.lower(),
    }


def discover(root):
    """Recursively scan an input directory without assuming fixed names.

    Returns an inventory dict; callers must not assume keys exist beyond
    those documented here. `case` and `task` are single entries or None;
    `materials` is a list of everything else.
    """
    root = Path(root)
    inv = {
        "root": str(root),
        "exists": root.exists(),
        "files": [],
        "case": None,
        "task": None,
        "materials": [],
        "degradations": [],
    }
    if not root.exists():
        inv["degradations"].append(f"input dir not found: {root}")
        return inv
    try:
        found = sorted(p for p in root.rglob("*") if p.is_file())
    except OSError as exc:
        inv["degradations"].append(f"scan failed: {exc}")
        return inv
    for p in found:
        entry = _entry(root, p)
        inv["files"].append(entry)
        if entry["lower"] == "case.json":
            if inv["case"] is None:
                inv["case"] = entry
            else:
                inv["degradations"].append(f"duplicate case.json; using {entry['path']}")
        elif entry["lower"] == "task.md":
            if inv["task"] is None:
                inv["task"] = entry
            else:
                inv["degradations"].append(f"duplicate task.md; using {entry['path']}")
        else:
            inv["materials"].append(entry)
    if inv["case"] is None:
        inv["degradations"].append("case.json not found under input")
    if inv["task"] is None:
        inv["degradations"].append("task.md not found under input")
    return inv


def load_text_items(inv):
    """Read every material file into a list of {rel, path, encoding, kind, text}.

    Unreadable or oversized files are skipped and appended to `inv["degradations"]`.
    """
    items = []
    for entry in inv["materials"]:
        text, enc, errs = read_text(entry["path"])
        if text is None:
            inv["degradations"].extend(errs)
            continue
        ext = Path(entry["path"]).suffix.lower()
        items.append({
            "rel": entry["rel"],
            "path": entry["path"],
            "encoding": enc,
            "kind": "text" if ext in TEXT_EXTS else "other",
            "size": entry["size"],
            "text": text,
        })
    return items


def infer_contract(case_obj):
    """Find an output_contract in a case object under any common key name."""
    if not isinstance(case_obj, dict):
        return None, None
    for key in ("output_contract", "contract", "output_schema", "result_schema"):
        val = case_obj.get(key)
        if isinstance(val, dict):
            return val, key
    return None, None
