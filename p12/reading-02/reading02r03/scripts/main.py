#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py -- deterministic orchestrator for the sci-chart-reading Skill.

Subcommands
-----------
  bootstrap   Scan the input directory, parse case.json (tolerantly), write a
              legal partial result.json skeleton plus /app/work/manifest.json.
              Call this FIRST, within the first 3 minutes, so an exception can
              never leave an empty deliverable behind.
  finalize    Merge /app/work/analysis.json + evidence.json into result.json,
              filling every output_contract field verbatim (unknown keys kept,
              missing values stay null) and appending a change_log entry.
  verify      Validate result.json against case.json and the schema; prints a
              report and exits non-zero on problems.

Determinism
-----------
JSON is written with sort_keys=True, ensure_ascii=False, indent=2 and a single
trailing newline, so the same input produces byte-identical output on every
run. change_log records a step index and a sha256 content digest -- never
wall-clock time -- so repeated runs do not diverge. Wall-clock runtime is
recorded separately by the evaluation platform.

Pure Python standard library. Run with relative paths from the skill root:

  python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py finalize --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py verify   --input /input --output /app/output --work /app/work
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

VERSION = "1.0.0"
SKILL_NAME = "sci-chart-reading"
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
DEFAULT_CONTRACT = {"answer": None}

_MAGICS = {
    b"%PDF-": "pdf",
    b"\x89PNG\r\n\x1a\n": "png",
    b"\xff\xd8\xff": "jpeg",
    b"GIF87a": "gif",
    b"GIF89a": "gif",
    b"II*\x00": "tiff",
    b"MM\x00*": "tiff",
}


def _read_text(path):
    data = Path(path).read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    elif data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path):
    """Tolerant JSON read; returns (obj_or_None, error_or_None)."""
    try:
        return json.loads(_read_text(path)), None
    except Exception as exc:  # noqa: BLE001 - report any parse failure
        return None, "%s: %s" % (path, exc)


def dump_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def stable_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(dump_json(obj), encoding="utf-8")
    os.replace(str(tmp), str(p))


def sniff(path):
    """Return a coarse file type by magic bytes, else 'text'/'unknown'."""
    try:
        head = Path(path).open("rb").read(16)
    except OSError:
        return "unknown"
    for magic, kind in _MAGICS.items():
        if head.startswith(magic):
            return kind
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    low = head.lower()
    if b"<?xml" in low or b"<svg" in low:
        return "svg"
    try:
        head.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary"


def scan_input(input_dir):
    files = []
    d = Path(input_dir)
    if not d.is_dir():
        return files
    for p in sorted(d.rglob("*")):
        if p.is_file():
            files.append({
                "path": str(p),
                "rel": str(p.relative_to(d)),
                "size": p.stat().st_size,
                "type": sniff(p),
            })
    return files


def find_case_file(files):
    for f in files:
        if Path(f["rel"]).name.lower() == "case.json":
            return Path(f["path"])
    return None


def default_uncertainty():
    return {"not_reported": [], "conflicts": [], "low_confidence": [], "gaps": []}


def build_skeleton(case_id, status, contract, limitations, errors, degradations,
                   step, action, digest, note):
    result = {"case_id": case_id, "status": status}
    for k in contract:
        result[k] = None
    result.update({
        "chart": None,
        "tables": [],
        "conclusions": [],
        "sources": [],
        "uncertainty": default_uncertainty(),
        "pending_human": [],
        "change_log": [{"step": step, "action": action, "digest": digest, "note": note}],
        "runtime": {"skill": SKILL_NAME, "version": VERSION, "deterministic": True},
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
    })
    return result


def bootstrap(input_dir, output_dir, work_dir):
    out = Path(output_dir)
    wk = Path(work_dir)
    out.mkdir(parents=True, exist_ok=True)
    wk.mkdir(parents=True, exist_ok=True)

    files = scan_input(input_dir)
    case = None
    contract = dict(DEFAULT_CONTRACT)
    case_id = "unknown"
    status = "partial"
    limitations, errors, degradations = [], [], []

    if not Path(input_dir).is_dir():
        status = "input_error"
        limitations.append("missing_input_dir")
    elif not files:
        status = "insufficient_evidence"
        limitations.append("empty_input_dir")

    case_path = find_case_file(files)
    if case_path is None:
        if status == "partial":
            status = "insufficient_evidence"
        limitations.append("missing_case_json")
    else:
        obj, err = load_json(case_path)
        if err:
            status = "input_error"
            errors.append(err)
            limitations.append("invalid_case_json")
        else:
            case = obj
            case_id = str(obj.get("case_id") or "unknown")
            c = obj.get("output_contract")
            if isinstance(c, dict) and c:
                contract = dict(c)
            else:
                limitations.append("missing_output_contract_defaulted_to_answer")

    manifest = {
        "case_id": case_id,
        "files": files,
        "contract_keys": sorted(contract.keys()),
        "limitations": limitations,
        "degradations": degradations,
        "errors": errors,
    }
    write_json(wk / "manifest.json", manifest)
    write_json(wk / "worklog.json", {"entries": []})

    result = build_skeleton(
        case_id, status, contract, limitations, errors, degradations,
        step=0, action="bootstrap", digest=stable_hash(dump_json(manifest)),
        note="partial skeleton written within first 3 minutes; contract fields defaulted to null",
    )
    write_json(out / "result.json", result)
    print("bootstrap: case_id=%s status=%s files=%d contract_fields=%d"
          % (case_id, status, len(files), len(contract)))
    return 0


def infer_status(result, contract):
    filled = [k for k in contract if result.get(k) not in (None, "", [], {})]
    if not filled and not result.get("chart") and not result.get("conclusions"):
        return "insufficient_evidence"
    if len(filled) < len(contract) or not result.get("chart"):
        return "partial"
    return "ok"


def finalize(input_dir, output_dir, work_dir):
    out = Path(output_dir)
    wk = Path(work_dir)
    files = scan_input(input_dir)
    case = None
    case_path = find_case_file(files)
    if case_path is not None:
        obj, err = load_json(case_path)
        if not err and isinstance(obj, dict):
            case = obj
    contract = dict(DEFAULT_CONTRACT)
    case_id = "unknown"
    if case:
        case_id = str(case.get("case_id") or "unknown")
        c = case.get("output_contract")
        if isinstance(c, dict) and c:
            contract = dict(c)

    analysis, a_err = load_json(wk / "analysis.json")
    evidence, e_err = load_json(wk / "evidence.json")

    manifest, m_err = load_json(wk / "manifest.json")
    if not isinstance(manifest, dict):
        manifest = {}
    limitations = list(manifest.get("limitations", []))
    errors = list(manifest.get("errors", []))
    degradations = list(manifest.get("degradations", []))
    bootstrap_digest = stable_hash(dump_json(manifest))

    if a_err:
        limitations.append("missing_or_invalid_analysis_json")
        errors.append(a_err)
    if e_err:
        limitations.append("missing_or_invalid_evidence_json")
        errors.append(e_err)

    result = {"case_id": case_id, "status": "partial"}
    for k in contract:
        result[k] = None
    result["chart"] = None
    result["tables"] = []
    result["conclusions"] = []
    result["uncertainty"] = default_uncertainty()
    result["pending_human"] = []

    if isinstance(analysis, dict):
        ac = analysis.get("contract")
        if isinstance(ac, dict):
            for k in contract:
                if k in ac:
                    result[k] = ac[k]
        result["chart"] = analysis.get("chart")
        result["tables"] = analysis.get("tables") or []
        result["conclusions"] = analysis.get("conclusions") or []
        if isinstance(analysis.get("uncertainty"), dict):
            u = default_uncertainty()
            u.update(analysis["uncertainty"])
            result["uncertainty"] = u
        result["pending_human"] = analysis.get("pending_human") or []
        result["status"] = infer_status(result, contract)

    if isinstance(evidence, list):
        result["sources"] = evidence
    elif isinstance(evidence, dict) and isinstance(evidence.get("sources"), list):
        result["sources"] = evidence["sources"]
    else:
        result["sources"] = []

    # change_log is rebuilt deterministically (bootstrap + finalize entries);
    # it never accumulates from a previous finalize run, so repeat runs agree.
    result["change_log"] = [
        {"step": 0, "action": "bootstrap", "digest": bootstrap_digest,
         "note": "partial skeleton written within first 3 minutes; contract fields defaulted to null"},
        {"step": 1, "action": "finalize",
         "digest": stable_hash(dump_json(analysis if isinstance(analysis, dict) else {})),
         "note": "merged analysis.json + evidence.json; contract fields filled"},
    ]
    result["runtime"] = {"skill": SKILL_NAME, "version": VERSION, "deterministic": True}
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = limitations

    write_json(out / "result.json", result)
    print("finalize: case_id=%s status=%s sources=%d change_log=%d"
          % (case_id, result["status"], len(result["sources"]), len(result["change_log"])))
    return 0


def verify(input_dir, output_dir, work_dir):
    out = Path(output_dir)
    result, err = load_json(out / "result.json")
    if err:
        print("VERIFY FAIL: result.json is not valid JSON:", err)
        return 1
    if not isinstance(result, dict):
        print("VERIFY FAIL: result.json top level is not an object")
        return 1

    problems = []
    files = scan_input(input_dir)
    case_path = find_case_file(files)
    contract = dict(DEFAULT_CONTRACT)
    if case_path is not None:
        case, cerr = load_json(case_path)
        if not cerr and isinstance(case, dict):
            c = case.get("output_contract")
            if isinstance(c, dict) and c:
                contract = dict(c)

    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in result:
            problems.append("missing top-level key %s" % k)
    if result.get("status") not in STATUSES:
        problems.append("invalid status %r" % result.get("status"))
    for k in contract:
        if k not in result:
            problems.append("missing output_contract field %s" % k)

    sources = result.get("sources")
    if not isinstance(sources, list):
        problems.append("sources must be a list")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
                problems.append("sources[%d] missing locator/quote" % i)

    u = result.get("uncertainty")
    if not isinstance(u, dict):
        problems.append("uncertainty must be an object")
    else:
        for k in ("not_reported", "conflicts", "low_confidence"):
            if not isinstance(u.get(k), list):
                problems.append("uncertainty.%s must be a list" % k)

    cl = result.get("change_log")
    if not isinstance(cl, list) or not cl:
        problems.append("change_log must be a non-empty list")
    else:
        for e in cl:
            if not isinstance(e, dict) or "step" not in e or "action" not in e:
                problems.append("change_log entry missing step/action")
                break

    if problems:
        print("VERIFY FAIL")
        for p in problems:
            print("  -", p)
        return 1
    print("VERIFY OK: case_id=%s status=%s contract_fields=%d sources=%d change_log=%d"
          % (result.get("case_id"), result.get("status"), len(contract),
             len(result.get("sources", [])), len(result.get("change_log", []))))
    return 0


def main(argv):
    ap = argparse.ArgumentParser(
        prog="main.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version",
                    version="%(prog)s " + VERSION)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--output", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bootstrap", parents=[common],
                   help="write partial result.json skeleton + manifest")
    sub.add_parser("finalize", parents=[common],
                   help="merge analysis.json + evidence.json into result.json")
    sub.add_parser("verify", parents=[common],
                   help="validate result.json against the schema")
    args = ap.parse_args(argv)

    if args.cmd == "bootstrap":
        return bootstrap(args.input, args.output, args.work)
    if args.cmd == "finalize":
        return finalize(args.input, args.output, args.work)
    if args.cmd == "verify":
        return verify(args.input, args.output, args.work)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
