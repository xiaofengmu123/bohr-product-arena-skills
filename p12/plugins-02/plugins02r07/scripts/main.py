#!/usr/bin/env python3
"""research-collab-plugin: deterministic scaffold / finalize / evidence scan.

Standard-library only. Typical workflow (see SKILL.md):
    python3 scripts/main.py scaffold                 # write result.json skeleton + state.json
    python3 scripts/main.py evidence                 # scan materials -> evidence candidates
    python3 scripts/main.py set --patch '{...}'      # incrementally fill analysis fields
    python3 scripts/main.py finalize                 # write final result.json + evidence_map.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

MAX_FILE_BYTES = 2 * 1024 * 1024
VALID_STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

# Ordered contract keys: keep stable so repeated runs diff cleanly.
DIMENSION_SPECS = {
    "problem": ("shared_goal", "friction_point", "research_impact"),
    "rationale": ("existing_tools", "dsh_value"),
    "capability": ("handoff", "reuse"),
    "reliability": ("attribution", "reproducibility"),
    "usage": ("collaborator_record",),
    "improvement": ("before", "after", "measured_gain"),
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def empty_dimension(field: str) -> dict:
    obj = {k: None for k in DIMENSION_SPECS[field]}
    obj["evidence"] = []
    return obj


def empty_state(case_id: str | None = None) -> dict:
    state = {
        "case_id": case_id,
        "status": "partial",
        "scenario": None,
        "inputs": [],
        "problem": empty_dimension("problem"),
        "rationale": empty_dimension("rationale"),
        "capability": empty_dimension("capability"),
        "reliability": empty_dimension("reliability"),
        "usage": empty_dimension("usage"),
        "improvement": empty_dimension("improvement"),
        "deliverables": [],
        "sources": [],
        "uncertainty": [],
        "change_log": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "evidence_candidates": [],
        "contract_fields": {},
        "case_invalid": False,
        "runtime": {"started_at": utcnow(), "finished_at": None, "seconds": None},
    }
    return state


def read_text(path: Path) -> tuple[str | None, str | None]:
    """Read a text file tolerating BOM / bad encoding / size cap.

    Returns (text, error). error is None on success.
    """
    try:
        size = path.stat().st_size
    except OSError as exc:
        return None, f"stat failed: {exc}"
    if size > MAX_FILE_BYTES:
        return None, f"file exceeds {MAX_FILE_BYTES} bytes, skipped"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, f"read failed: {exc}"
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "undecodable, replaced"


def discover_inputs(input_dir: Path, state: dict) -> list[Path]:
    """Discover readable text/material files under input_dir (not recursive into work/output)."""
    hits: list[Path] = []
    if not input_dir.is_dir():
        state["errors"].append(f"input dir missing: {input_dir}")
        return hits
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file():
            continue
        if any(part in {"work", "output"} for part in p.parts):
            continue
        if p.suffix.lower() not in {".json", ".md", ".csv", ".txt", ".yaml", ".yml", ".tsv"}:
            continue
        text, err = read_text(p)
        rel = str(p.relative_to(input_dir)).replace("\\", "/")
        if err:
            state["degradations"].append(f"{rel}: {err}")
            if text is None:
                continue
        hits.append(p)
        state["inputs"].append(rel)
    return hits


def load_json(path: Path, state: dict) -> dict | None:
    text, err = read_text(path)
    if err:
        state["errors"].append(f"{path.name}: {err}")
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        state["errors"].append(f"{path.name}: invalid JSON: {exc}")
        return None


def extract_case_id(data: dict | None, input_dir: Path, state: dict) -> str:
    if isinstance(data, dict):
        for key in ("id", "challenge_id", "case_id", "armiId"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    # Fall back to a challenge_id line in task.md.
    for p in sorted(input_dir.rglob("*.md")):
        text, _ = read_text(p)
        if not text:
            continue
        m = re.search(r"challenge[_-]?id[:\s`]+([A-Za-z0-9._-]+)", text)
        if m:
            return m.group(1)
    # Last resort: fingerprint of discovered input names.
    names = "|".join(state["inputs"])
    if names:
        return "in-" + hashlib.sha1(names.encode("utf-8")).hexdigest()[:12]
    state["errors"].append("no case_id derivable and no inputs found")
    return "unknown"


def public_result(state: dict) -> dict:
    """Project state.json onto the public result.json contract."""
    keys = [
        "case_id", "status",
        "problem", "rationale", "capability", "reliability", "usage", "improvement",
        "deliverables", "sources", "uncertainty", "change_log",
        "pending_human", "errors", "degradations", "runtime",
    ]
    result = {k: state.get(k) for k in keys}
    # Echo output_contract keys verbatim: missing values -> null, unknown keys kept.
    for k, v in (state.get("contract_fields") or {}).items():
        if k not in result:
            result[k] = v if isinstance(v, (str, int, float, bool, list)) else None
    result["status"] = compute_status(state, result)
    return result


def compute_status(state: dict, result: dict) -> str:
    if state.get("case_invalid"):
        return "input_error"
    if not state.get("inputs"):
        return "insufficient_evidence"  # empty input directory
    if not result.get("case_id") or result.get("case_id") == "unknown":
        return "input_error"
    dims_filled = 0
    for field, keys in DIMENSION_SPECS.items():
        if all(_dim_text(result, field, k) for k in keys):
            dims_filled += 1
    has_deliverables = bool(result.get("deliverables"))
    if dims_filled == len(DIMENSION_SPECS) and has_deliverables:
        return "ok"
    if dims_filled > 0 or any(_dim_has_evidence(result, f) for f in DIMENSION_SPECS):
        return "partial"
    return "insufficient_evidence"


def _dim_text(result: dict, field: str, key: str) -> str:
    val = (result.get(field) or {}).get(key)
    return str(val).strip() if isinstance(val, str) else ""


def _dim_has_evidence(result: dict, field: str) -> bool:
    return bool((result.get(field) or {}).get("evidence"))


def deep_merge(base: dict, patch: dict) -> dict:
    """Merge patch into base recursively; lists are replaced, dicts merged."""
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_state(work_dir: Path) -> dict:
    sp = work_dir / "state.json"
    if sp.is_file():
        text, _ = read_text(sp)
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                pass
    return empty_state()


def cmd_scaffold(args) -> int:
    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    state = empty_state()
    state["change_log"].append({"time": utcnow(), "action": "scaffold", "reason": "write result skeleton"})

    discover_inputs(input_dir, state)
    case_json = input_dir / "case.json"
    data = None
    if case_json.is_file():
        data = load_json(case_json, state)
        if data is None:
            state["case_invalid"] = True
            state["degradations"].append("case.json unreadable; contract keys kept null")
    state["case_id"] = extract_case_id(data, input_dir, state)

    # Record output_contract keys so they are echoed verbatim into result.json.
    state["contract_fields"] = {}
    if isinstance(data, dict) and isinstance(data.get("output_contract"), dict):
        state["contract_fields"] = data["output_contract"]

    write_json(work_dir / "state.json", state)
    write_json(output_dir / "result.json", public_result(state))
    print(json.dumps({"action": "scaffold", "case_id": state["case_id"],
                      "inputs": state["inputs"], "status": public_result(state)["status"]},
                     ensure_ascii=False))
    return 0


def cmd_set(args) -> int:
    work_dir = Path(args.work)
    state = load_state(work_dir)
    patch_text = args.patch
    if patch_text.startswith("@"):
        patch_path = Path(patch_text[1:])
        text, err = read_text(patch_path)
        if err or text is None:
            print(f"error: cannot read patch file {patch_path}: {err}", file=sys.stderr)
            return 2
        patch_text = text
    try:
        patch = json.loads(patch_text)
    except json.JSONDecodeError as exc:
        print(f"error: patch is not valid JSON: {exc}", file=sys.stderr)
        return 2
    if not isinstance(patch, dict):
        print("error: patch must be a JSON object", file=sys.stderr)
        return 2
    state = deep_merge(state, patch)
    state["change_log"].append({"time": utcnow(), "action": "set", "reason": "incremental field update"})
    write_json(work_dir / "state.json", state)
    # Keep result.json in sync so a mid-run crash still leaves a current partial.
    write_json(Path(args.output) / "result.json", public_result(state))
    print(json.dumps({"action": "set", "status": public_result(state)["status"]}, ensure_ascii=False))
    return 0


def cmd_evidence(args) -> int:
    input_dir = Path(args.input)
    work_dir = Path(args.work)
    state = load_state(work_dir)
    candidates: list[dict] = []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in {".md", ".txt", ".csv", ".tsv"}:
            continue
        text, _ = read_text(p)
        if not text:
            continue
        rel = str(p.relative_to(input_dir)).replace("\\", "/")
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if 20 <= len(stripped) <= 600:
                candidates.append({"locator": f"{rel}#L{lineno}", "quote": stripped})
    state["evidence_candidates"] = candidates[:5000]
    write_json(work_dir / "state.json", state)
    write_json(work_dir / "evidence_candidates.json", candidates[:5000])
    print(json.dumps({"action": "evidence", "candidates": len(candidates[:5000])}, ensure_ascii=False))
    return 0


def cmd_finalize(args) -> int:
    work_dir = Path(args.work)
    output_dir = Path(args.output)
    state = load_state(work_dir)
    if state.get("case_id") is None:
        input_dir = Path(args.input)
        data = load_json(input_dir / "case.json", state) if (input_dir / "case.json").is_file() else None
        state["case_id"] = extract_case_id(data, input_dir, state)

    result = public_result(state)
    state["status"] = result["status"]
    state["runtime"]["finished_at"] = utcnow()
    try:
        started = datetime.fromisoformat(state["runtime"]["started_at"])
        finished = datetime.fromisoformat(state["runtime"]["finished_at"])
        state["runtime"]["seconds"] = round((finished - started).total_seconds(), 1)
    except (ValueError, TypeError):
        state["runtime"]["seconds"] = None
    result["runtime"] = state["runtime"]
    result["status"] = state["status"]

    # Derived evidence map: union of per-dimension evidence + explicit sources.
    evidence_map = {"case_id": state["case_id"], "entries": []}
    seen = set()
    for field in DIMENSION_SPECS:
        for ev in (state.get(field) or {}).get("evidence") or []:
            if not isinstance(ev, dict):
                continue
            key = json.dumps(ev, ensure_ascii=False, sort_keys=True)
            if key not in seen:
                evidence_map["entries"].append({"field": field, **ev})
                seen.add(key)
    for ev in state.get("sources") or []:
        if isinstance(ev, dict):
            evidence_map["entries"].append({"field": "sources", **ev})

    write_json(output_dir / "result.json", result)
    write_json(output_dir / "evidence_map.json", evidence_map)
    write_json(work_dir / "state.json", state)

    # Self-check.
    checks = {
        "case_id_present": bool(result.get("case_id")),
        "status_valid": result.get("status") in VALID_STATUSES,
        "contract_keys_present": all(k in result for k in public_result(empty_state())),
        "evidence_no_empty_quotes": all(ev.get("quote") for ev in evidence_map["entries"]),
    }
    report = {"action": "finalize", "status": result["status"],
              "evidence_entries": len(evidence_map["entries"]), "checks": checks}
    print(json.dumps(report, ensure_ascii=False))
    return 0 if all(checks.values()) else 1


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input", help="input dir (default /input)")
    common.add_argument("--output", default="/app/output", help="output dir (default /app/output)")
    common.add_argument("--work", default="/app/work", help="work dir (default /app/work)")

    p = argparse.ArgumentParser(prog="main.py", description="research-collab-plugin orchestrator",
                                parents=[common])
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("scaffold", help="discover inputs, write result.json skeleton + state.json",
                   parents=[common])
    sp = sub.add_parser("set", help="merge a JSON patch into state.json", parents=[common])
    sp.add_argument("--patch", required=True, help="JSON object to deep-merge")
    sub.add_parser("evidence", help="scan materials for verbatim evidence candidates",
                   parents=[common])
    sub.add_parser("finalize", help="write final result.json + evidence_map.json and self-check",
                   parents=[common])
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "finalize":
        return cmd_finalize(args)
    if args.cmd == "set":
        return cmd_set(args)
    if args.cmd == "evidence":
        return cmd_evidence(args)
    # Default: scaffold.
    return cmd_scaffold(args)


if __name__ == "__main__":
    sys.exit(main())
