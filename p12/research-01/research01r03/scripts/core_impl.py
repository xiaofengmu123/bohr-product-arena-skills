#!/usr/bin/env python3
"""core_impl.py — deterministic deep-research scaffolding library.

Standard library only. This module holds the heavy lifting so that
scripts/main.py stays a thin CLI wrapper (kept well under 30 KB).

Design goals (the "self-check & determinism" variant):
  * input discovery never assumes fixed filenames or keys;
  * tolerant text / JSON reading (BOM, gb18030/latin-1 fallback, 2 MB cap);
  * output_contract fields are backfilled verbatim with null/[] for missing values;
  * canonical serialization (sort_keys) + atomic writes + content hash make the
    same input produce the same result content on every run;
  * evidence / conclusion ids are sha256-stable (order-independent);
  * a self-check engine maps automated checks to the six scoring dimensions.
"""

import copy
import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

JUDGMENTS = ("supports", "partial", "unsupported", "conflicts", "extraction_failed")
STRENGTHS = ("established", "inferred", "conjectural")

TEXT_EXTENSIONS = {
    ".md", ".txt", ".csv", ".json", ".jsonl", ".xml", ".html", ".htm",
    ".tex", ".bib", ".tsv", ".yaml", ".yml", ".log",
}
MATERIAL_EXTENSIONS = TEXT_EXTENSIONS | {
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
    ".docx", ".pptx", ".xlsx", ".rtf", ".odt",
}

MAX_TEXT_BYTES = 2 * 1024 * 1024  # 2 MB per text/JSON file
ID_HEX_LEN = 12

# The research fields the benchmark's output requirements name.  When
# case.json carries no explicit output_contract, these act as the default
# contract so that result.json always exposes the research product, the
# evidence matrix and the uncertainty block.
DEFAULT_CONTRACT = {
    "research_product": {"type": None, "question": "", "summary": "", "conclusions": []},
    "evidence_matrix": [],
    "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
    "sources": [],
    "pending_human": [],
}


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def epoch_now():
    return time.time()


def iso_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Hashing / deterministic ids
# ---------------------------------------------------------------------------

def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def stable_id(prefix, *parts):
    """Order-independent deterministic id: prefix + first hex of sha256."""
    joined = "\x1f".join(_norm(p) for p in parts)
    return prefix + sha256_hex(joined)[:ID_HEX_LEN]


def _norm(value):
    if value is None:
        return ""
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_norm(v) for v in value) + "]"
    return str(value)


# ---------------------------------------------------------------------------
# Filesystem / JSON / text
# ---------------------------------------------------------------------------

def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)


def canonical_json(obj):
    """Deterministic serialization: sorted keys, no ASCII escaping, 2-space."""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json(path, obj):
    """Atomic, deterministic JSON write. Returns a list of error strings."""
    try:
        directory = os.path.dirname(path)
        if directory:
            ensure_dir(directory)
        text = canonical_json(obj)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory or ".", text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        return []
    except Exception as exc:  # noqa: BLE001 - we degrade, never crash
        return ["write failed for %s: %s" % (path, exc)]


def _read_bytes_capped(path, cap):
    with open(path, "rb") as fh:
        return fh.read(cap)


def _decode_bytes(raw, path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), []
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("latin-1", errors="replace"), [
        "could not decode %s (utf-8/gb18030); used latin-1 with replacement" % path
    ]


def read_text(path):
    """Tolerant text read: returns (text, errors, degradations)."""
    errors, degradations = [], []
    try:
        size = os.path.getsize(path)
        if size > MAX_TEXT_BYTES:
            degradations.append("text file %s truncated to 2MB (%d bytes total)" % (path, size))
        raw = _read_bytes_capped(path, MAX_TEXT_BYTES)
    except Exception as exc:  # noqa: BLE001
        return "", ["cannot read %s: %s" % (path, exc)], []
    text, derrs = _decode_bytes(raw, path)
    degradations.extend(derrs)
    return text, errors, degradations


def load_json(path):
    """Tolerant JSON read: returns (obj_or_None, errors, degradations)."""
    if not os.path.exists(path):
        return None, ["file not found: %s" % path], []
    text, errs, degradations = read_text(path)
    if errs:
        return None, errs, degradations
    try:
        return json.loads(text), [], degradations
    except Exception as exc:  # noqa: BLE001
        return None, ["bad JSON in %s: %s" % (path, exc)], degradations


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def _safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _is_case_json(path):
    base = os.path.basename(path).lower()
    if base == "case.json":
        return True
    if not base.endswith(".json"):
        return False
    obj, _errs, _degs = load_json(path)
    if isinstance(obj, dict):
        for key in ("case_id", "caseId", "armiId", "output_contract",
                    "output_schema", "result_schema", "outputContract"):
            if key in obj:
                return True
    return False


def _is_task_md(path):
    base = os.path.basename(path).lower()
    if base == "task.md":
        return True
    return base.endswith(".md") and "task" in base


def discover_input(input_dir):
    """Recursively scan the input directory; never assume fixed names."""
    inv = {
        "input_dir": input_dir,
        "exists": False,
        "total_files": 0,
        "case_json": None,
        "task_md": None,
        "materials": [],
        "unknown": [],
    }
    if not os.path.isdir(input_dir):
        return inv
    inv["exists"] = True
    all_files = []
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            all_files.append((full, rel, name))
    # first pass: exact / conventional names
    for full, rel, name in all_files:
        if inv["case_json"] is None and name.lower() == "case.json":
            inv["case_json"] = full
        if inv["task_md"] is None and name.lower() == "task.md":
            inv["task_md"] = full
    # fallback pass: content / name heuristics
    for full, rel, name in all_files:
        if inv["case_json"] is None and name.lower().endswith(".json") and _is_case_json(full):
            inv["case_json"] = full
        if inv["task_md"] is None and _is_task_md(full):
            inv["task_md"] = full
    for full, rel, name in all_files:
        ext = os.path.splitext(name)[1].lower()
        entry = {"path": full, "rel": rel, "name": name, "size": _safe_size(full), "ext": ext}
        inv["total_files"] += 1
        if full in (inv["case_json"], inv["task_md"]):
            continue
        if ext in MATERIAL_EXTENSIONS:
            inv["materials"].append(entry)
        else:
            inv["unknown"].append(entry)
    return inv


# ---------------------------------------------------------------------------
# Contract handling
# ---------------------------------------------------------------------------

def extract_case_id(case_obj):
    if not isinstance(case_obj, dict):
        return ""
    for key in ("case_id", "caseId", "id", "armiId"):
        value = case_obj.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()
    return ""


def build_contract(case_obj):
    """Return the output contract dict, or the default research contract."""
    if isinstance(case_obj, dict):
        for key in ("output_contract", "output_schema", "result_schema", "outputContract"):
            value = case_obj.get(key)
            if isinstance(value, dict):
                return copy.deepcopy(value)
    return copy.deepcopy(DEFAULT_CONTRACT)


def fill(spec):
    """Fill a contract leaf with its missing value: null or []."""
    if isinstance(spec, dict):
        return {k: fill(v) for k, v in spec.items()}
    if isinstance(spec, list):
        return []
    return None


def ensure_shape(existing, spec):
    """Add contract-specified keys without clobbering richer defaults."""
    if isinstance(spec, dict):
        if not isinstance(existing, dict):
            existing = {}
        for key, value in spec.items():
            if key not in existing:
                existing[key] = fill(value)
            else:
                existing[key] = ensure_shape(existing[key], value)
        return existing
    if isinstance(spec, list):
        return existing if isinstance(existing, list) else []
    return existing if existing is not None else None


def new_skeleton(case_id, contract, note=""):
    """Build the early valid partial result. Contract keys are kept verbatim."""
    result = {
        "case_id": case_id,
        "status": STATUS_PARTIAL,
        "research_product": {"type": None, "question": "", "summary": "", "conclusions": []},
        "evidence_matrix": [],
        "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
        "sources": [],
        "change_log": [],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime_seconds": 0.0,
    }
    for key, spec in (contract or {}).items():
        result[key] = ensure_shape(result.get(key), spec)
    result["run_manifest"] = {
        "contract_fields": sorted((contract or {}).keys()),
        "id_scheme": "sha256-stable-%d" % ID_HEX_LEN,
        "deterministic_ids": True,
    }
    result["change_log"] = [{"seq": 0, "ts": iso_now(), "action": "skeleton", "detail": note}]
    return result


def build_skeleton(inv, case_obj, case_id, contract, errors=None, degradations=None):
    """Early valid skeleton whose status reflects the inventory honestly."""
    if not inv.get("exists") or inv.get("total_files") == 0:
        note = "empty input directory; no materials found"
    else:
        note = "skeleton before research begins"
    result = new_skeleton(case_id, contract, note=note)
    result["errors"] = list(errors or [])
    result["degradations"] = list(degradations or [])
    if not inv.get("exists") or inv.get("total_files") == 0:
        result["status"] = STATUS_INSUFFICIENT
        result.setdefault("limitations", []).append(
            "no case.json/task.md/materials found under %s" % inv.get("input_dir", ""))
        result.setdefault("pending_human", []).append(
            "provide the case input files and materials under /input")
    elif inv.get("case_json") and not isinstance(case_obj, dict):
        result["status"] = STATUS_INPUT_ERROR
        result.setdefault("limitations", []).append(
            "case.json present but unparseable; contract fields fall back to defaults")
    return result


def deep_merge(base, payload):
    """Merge a payload into base. Lists merge by id where possible."""
    if not isinstance(base, dict) or not isinstance(payload, dict):
        return copy.deepcopy(payload)
    for key, value in payload.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            base[key] = deep_merge(base[key], value)
        elif key in base and isinstance(base[key], list) and isinstance(value, list):
            base[key] = _merge_lists(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _merge_lists(existing, incoming):
    out = [copy.deepcopy(x) for x in existing]
    index = {}
    for i, item in enumerate(out):
        if isinstance(item, dict) and item.get("id"):
            index[item["id"]] = i
    for item in incoming:
        item = copy.deepcopy(item)
        if isinstance(item, dict) and item.get("id") and item["id"] in index:
            out[index[item["id"]]] = item
        else:
            out.append(item)
            if isinstance(item, dict) and item.get("id"):
                index[item["id"]] = len(out) - 1
    return out


def append_change(result, action, detail):
    change_log = result.setdefault("change_log", [])
    seq = max([e.get("seq", -1) for e in change_log if isinstance(e, dict)] or [-1]) + 1
    change_log.append({"seq": seq, "ts": iso_now(), "action": action, "detail": detail})
    return result


def append_change_once(result, action, detail):
    """Append a change entry only if an identical action+detail is absent."""
    for entry in result.get("change_log", []):
        if isinstance(entry, dict) and entry.get("action") == action \
                and entry.get("detail") == detail:
            return result
    return append_change(result, action, detail)


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------

def compute_input_fingerprint(input_dir):
    inv = discover_input(input_dir)
    if not inv["exists"] or inv["total_files"] == 0:
        return sha256_hex(b"empty-input")
    rows = []
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            try:
                data = _read_bytes_capped(full, 8 * 1024 * 1024)
            except Exception:  # noqa: BLE001
                data = b""
            rows.append("%s\x1f%s" % (rel, sha256_hex(data)))
    return sha256_hex(("\n".join(rows)).encode("utf-8"))


def canonical_projection(result):
    """Time-independent projection used for the determinism content hash."""
    proj = copy.deepcopy(result)
    proj.pop("runtime_seconds", None)
    manifest = proj.get("run_manifest")
    if isinstance(manifest, dict):
        for key in ("content_sha256", "result_sha256", "finalized_at",
                    "generated_at", "selfcheck_ts", "input_fingerprint"):
            manifest.pop(key, None)
    change_log = proj.get("change_log")
    if isinstance(change_log, list):
        for entry in change_log:
            if isinstance(entry, dict):
                entry.pop("ts", None)
    return proj


def content_sha256(result):
    return sha256_hex(canonical_json(canonical_projection(result)).encode("utf-8"))


def _sort_key(item):
    if isinstance(item, dict):
        return str(item.get("id") or item.get("path") or "")
    return str(item)


def _dedup_by_id(items):
    seen, out = set(), []
    for item in items:
        key = item.get("id") if isinstance(item, dict) else str(item)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(item)
    return out


def normalize_result(result):
    """Canonical, order-independent layout of every content collection."""
    r = copy.deepcopy(result)
    rp = r.get("research_product")
    if isinstance(rp, dict):
        conclusions = [c for c in rp.get("conclusions", []) if isinstance(c, dict)]
        rp["conclusions"] = sorted(conclusions, key=_sort_key)
        r["research_product"] = rp
    evidence = [e for e in r.get("evidence_matrix", []) if isinstance(e, dict)]
    evidence = sorted(evidence, key=lambda e: (
        str(e.get("source", "")),
        _locator_str(e),
        str(e.get("id", "")),
    ))
    r["evidence_matrix"] = _dedup_by_id(evidence)
    sources = sorted([s for s in r.get("sources", []) if isinstance(s, dict)],
                     key=lambda s: str(s.get("path", "")))
    r["sources"] = _dedup_by_id(sources)
    uncertainty = r.get("uncertainty")
    if isinstance(uncertainty, dict):
        for list_key in ("conflicts", "gaps", "biases", "undetermined"):
            uncertainty[list_key] = sorted(
                uncertainty.get(list_key, []), key=_sort_key
            )
        r["uncertainty"] = uncertainty
    r["errors"] = sorted(set(str(x) for x in r.get("errors", [])))
    r["degradations"] = sorted(set(str(x) for x in r.get("degradations", [])))
    r["limitations"] = sorted(set(str(x) for x in r.get("limitations", [])))
    r["pending_human"] = sorted(set(str(x) for x in r.get("pending_human", [])))
    change_log = r.get("change_log", [])
    seen_log = set()
    deduped = []
    for entry in change_log:
        if not isinstance(entry, dict):
            deduped.append(entry)
            continue
        key = (entry.get("seq"), entry.get("action"), entry.get("detail"))
        if key in seen_log:
            continue
        seen_log.add(key)
        deduped.append(entry)
    r["change_log"] = sorted(
        deduped, key=lambda e: e.get("seq", -1) if isinstance(e, dict) else -1
    )
    return r


def finalize_result(result, input_dir, started_at=None):
    """Normalize content and stamp the run manifest with determinism hashes."""
    r = normalize_result(result)
    manifest = r.setdefault("run_manifest", {})
    manifest.setdefault("contract_fields", [])
    manifest.setdefault("id_scheme", "sha256-stable-%d" % ID_HEX_LEN)
    manifest.setdefault("deterministic_ids", True)
    manifest["serialization"] = "sort_keys-ensure_ascii_false"
    manifest["input_fingerprint"] = compute_input_fingerprint(input_dir)
    if started_at is not None:
        r["runtime_seconds"] = round(max(0.0, epoch_now() - float(started_at)), 1)
    else:
        r.setdefault("runtime_seconds", 0.0)
    manifest["content_sha256"] = content_sha256(r)
    return r


# ---------------------------------------------------------------------------
# Evidence map & verbatim quote verification
# ---------------------------------------------------------------------------

def _locator_str(evidence):
    loc = evidence.get("locator")
    if isinstance(loc, dict):
        return "%s:%s" % (loc.get("unit_type", ""), loc.get("unit_id", ""))
    return str(loc or "")


def _normalize_ws(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _contains_quote(text, quote):
    return _normalize_ws(quote) in _normalize_ws(text)


def _source_text(source, input_dir, work_dir, cache):
    if source in cache:
        return cache[source]
    candidates = []
    if source:
        if os.path.isabs(source):
            candidates.append(source)
        else:
            candidates.append(os.path.join(input_dir, source))
    base = os.path.basename(source or "").replace("\\", "/")
    stem = os.path.splitext(base)[0]
    for directory in (work_dir, os.path.join(work_dir, "texts")):
        if not directory:
            continue
        candidates.append(os.path.join(directory, base + ".txt"))
        candidates.append(os.path.join(directory, stem + ".txt"))
        candidates.append(os.path.join(directory, base))
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        ext = os.path.splitext(path)[1].lower()
        if ext == ".pdf":
            continue  # PDF needs the harness text tool; expect a .txt sibling
        text, _errs, _degs = read_text(path)
        if text:
            cache[source] = text
            return text
    cache[source] = None
    return None


def verify_quotes(result, input_dir, work_dir):
    """Check every quote appears verbatim in its source (whitespace-normalized)."""
    per_evidence = []
    cache = {}
    for evidence in result.get("evidence_matrix", []):
        quote = (evidence.get("quote") or "").strip()
        source = evidence.get("source") or ""
        eid = evidence.get("id") or stable_id("E", source, _locator_str(evidence))
        if not quote:
            per_evidence.append({
                "evidence_id": eid, "status": "failed", "reason": "empty quote",
            })
            continue
        text = _source_text(source, input_dir, work_dir, cache)
        if text is None:
            per_evidence.append({
                "evidence_id": eid, "status": "unverifiable",
                "reason": "source not readable as text (PDF without text layer, "
                         "missing file, or unsupported format): %s" % source,
            })
            continue
        if _contains_quote(text, quote):
            per_evidence.append({
                "evidence_id": eid, "status": "verified", "reason": "",
            })
        else:
            per_evidence.append({
                "evidence_id": eid, "status": "failed",
                "reason": "quote not found verbatim in %s" % source,
            })
    return {"per_evidence": per_evidence}


def _ids(items):
    return {x.get("id") for x in items if isinstance(x, dict) and x.get("id")}


def build_evidence_map(result, input_dir, work_dir):
    """Fine-grained indexes: conclusion / subquestion / source + quote integrity."""
    conclusions = result.get("research_product", {}).get("conclusions", [])
    evidence = result.get("evidence_matrix", [])
    evidence_ids = _ids(evidence)
    conclusion_ids = _ids(conclusions)
    emap = {
        "schema": "evidence_map v3",
        "conclusions": [],
        "subquestions": {},
        "sources": {},
        "quote_integrity": {"verified": [], "failed": [], "unverifiable": [], "checks": []},
        "unlinked_evidence": [],
        "unlinked_conclusions": [],
    }
    for conclusion in conclusions:
        linked = [e for e in (conclusion.get("evidence_ids") or []) if e in evidence_ids]
        emap["conclusions"].append({
            "id": conclusion.get("id"),
            "text": conclusion.get("text"),
            "strength": conclusion.get("strength"),
            "evidence_ids": linked,
        })
    for item in evidence:
        subquestion = item.get("subquestion") or "(none)"
        emap["subquestions"].setdefault(subquestion, []).append(item.get("id"))
        source = item.get("source") or "(none)"
        emap["sources"].setdefault(source, []).append(item.get("id"))
    verification = verify_quotes(result, input_dir, work_dir)
    for check in verification["per_evidence"]:
        status = check["status"]
        emap["quote_integrity"][status].append(check["evidence_id"])
        emap["quote_integrity"]["checks"].append(check)
    for conclusion in conclusions:
        if not any(e in evidence_ids for e in (conclusion.get("evidence_ids") or [])):
            emap["unlinked_conclusions"].append(conclusion.get("id"))
    for item in evidence:
        if not any(c in conclusion_ids for c in (item.get("conclusion_ids") or [])):
            emap["unlinked_evidence"].append(item.get("id"))
    return emap


# ---------------------------------------------------------------------------
# Self-check engine
# ---------------------------------------------------------------------------

def run_selfcheck(result, input_dir, work_dir):
    checks = []

    def check(cid, name, ok, detail):
        checks.append({
            "id": cid, "name": name,
            "status": "pass" if ok else "fail",
            "detail": detail,
        })

    def present(key):
        return isinstance(result, dict) and key in result

    # V1: parseable JSON object (guaranteed by loader, re-checked here)
    check("V1", "result_is_object", isinstance(result, dict),
          "result.json is a JSON object" if isinstance(result, dict) else "not a JSON object")
    if not isinstance(result, dict):
        return _selfcheck_report(checks, work_dir)

    # V2: case_id field
    check("V2", "case_id_present", "case_id" in result,
          "case_id present" if "case_id" in result else "missing case_id")

    # V3: contract fields backfilled verbatim
    contract_fields = (result.get("run_manifest", {}) or {}).get("contract_fields", [])
    missing = [k for k in contract_fields if k not in result]
    check("V3", "contract_fields_present", not missing,
          "all output_contract fields present" if not missing
          else "missing contract fields: %s" % ", ".join(missing))

    # V4: valid status enum
    check("V4", "status_valid", result.get("status") in STATUSES,
          "status=%s" % result.get("status")
          if result.get("status") in STATUSES else "invalid status=%r" % result.get("status"))

    # V5: required extra fields
    extras = ["status", "sources", "uncertainty", "change_log"]
    missing_extra = [k for k in extras if not present(k)]
    check("V5", "extra_fields_present", not missing_extra,
          "status/sources/uncertainty/change_log present" if not missing_extra
          else "missing: %s" % ", ".join(missing_extra))

    conclusions = (result.get("research_product", {}) or {}).get("conclusions", [])
    evidence = result.get("evidence_matrix", [])
    evidence_ids = _ids(evidence)
    conclusion_ids = _ids(conclusions)

    # V6: conclusions exist and carry text (required for ok/partial)
    status = result.get("status")
    need_conclusions = status in (STATUS_OK, STATUS_PARTIAL)
    nonempty = [c for c in conclusions if isinstance(c, dict) and (c.get("text") or "").strip()]
    if need_conclusions:
        check("V6", "conclusions_present", bool(nonempty),
              "%d conclusions with text" % len(nonempty) if nonempty
              else "no conclusions with text while status=%s" % status)
    else:
        check("V6", "conclusions_present", True,
              "skipped: status=%s may legitimately have no conclusions" % status)

    # V7: bidirectional evidence <-> conclusion integrity
    dangling_conclusion = [
        c.get("id") for c in conclusions
        if not any(e in evidence_ids for e in (c.get("evidence_ids") or []))
    ]
    dangling_evidence = [
        e.get("id") for e in evidence
        if not any(c in conclusion_ids for c in (e.get("conclusion_ids") or []))
    ]
    check("V7", "evidence_conclusion_linked",
          not dangling_conclusion and not dangling_evidence,
          "all conclusions and evidence cross-linked"
          if not dangling_conclusion and not dangling_evidence
          else "unlinked conclusions=%s; unlinked evidence=%s" % (
              dangling_conclusion, dangling_evidence))

    # V8: every evidence row carries locator + verbatim quote + valid judgment
    malformed = []
    for e in evidence:
        loc = e.get("locator")
        loc_ok = isinstance(loc, dict) and loc.get("unit_type") and loc.get("unit_id")
        quote_ok = bool((e.get("quote") or "").strip())
        judgment_ok = e.get("judgment") in JUDGMENTS
        if not (loc_ok and quote_ok and judgment_ok):
            malformed.append(e.get("id") or _locator_str(e))
    check("V8", "evidence_rows_complete", not malformed,
          "every evidence row has locator+quote+judgment" if not malformed
          else "malformed evidence rows: %s" % malformed)

    # V9: quote integrity (verbatim back-source)
    verification = verify_quotes(result, input_dir, work_dir)
    failed = [v["evidence_id"] for v in verification["per_evidence"] if v["status"] == "failed"]
    unverifiable = [v["evidence_id"] for v in verification["per_evidence"] if v["status"] == "unverifiable"]
    check("V9", "quote_verbatim", not failed,
          "all quotes found verbatim in sources" if not failed
          else "quotes not found verbatim: %s" % failed)
    check("V10", "unverifiable_sources", not unverifiable,
          "no unverifiable sources" if not unverifiable
          else "unverifiable (missing/PDF-without-text-layer): %s" % unverifiable)

    # V11: conflicts carry both sources, the issue and a resolution
    conflicts = (result.get("uncertainty", {}) or {}).get("conflicts", [])
    bad_conflicts = [
        c.get("id") or str(c) for c in conflicts
        if not (isinstance(c, dict) and c.get("source_a") and c.get("source_b")
                and c.get("issue") and "resolution" in c)
    ]
    check("V11", "conflicts_structured", not bad_conflicts,
          "conflicts carry source_a/source_b/issue/resolution" if not bad_conflicts
          else "conflicts missing fields: %s" % bad_conflicts)

    # V12: determinism — input fingerprint and content hash match a fresh recompute
    manifest = result.get("run_manifest", {}) or {}
    stored_fp = manifest.get("input_fingerprint")
    fresh_fp = compute_input_fingerprint(input_dir)
    fp_ok = bool(stored_fp) and stored_fp == fresh_fp
    stored_hash = manifest.get("content_sha256")
    fresh_hash = content_sha256(result)
    hash_ok = bool(stored_hash) and stored_hash == fresh_hash
    check("V12", "determinism", fp_ok and hash_ok,
          "input_fingerprint and content_sha256 match recompute"
          if fp_ok and hash_ok
          else "fingerprint_ok=%s hash_ok=%s" % (fp_ok, hash_ok))

    # V13: gaps are concrete (specific basis), not boilerplate
    gaps = (result.get("uncertainty", {}) or {}).get("gaps", [])
    concrete = []
    for g in gaps:
        text = (g.get("text") or "") if isinstance(g, dict) else str(g or "")
        basis = (g.get("basis") or "") if isinstance(g, dict) else ""
        if text.strip() and (basis or len(text) > 20):
            concrete.append(g.get("id") if isinstance(g, dict) else None)
    if status == STATUS_INSUFFICIENT:
        pending = result.get("pending_human", [])
        check("V13", "gaps_concrete", bool(pending) or bool(concrete),
              "gaps/pending_human identify concrete gaps"
              if (pending or concrete) else "status=insufficient_evidence but no concrete gaps listed")
    else:
        check("V13", "gaps_concrete", True,
              "gaps documented (%d concrete)" % len(concrete))

    # V14: decomposition & search plan artifacts exist for reproducibility
    artifacts = [
        os.path.join(work_dir, "decomposition.md"),
        os.path.join(work_dir, "search_plan.md"),
    ]
    present_artifacts = [os.path.basename(p) for p in artifacts if os.path.isfile(p)]
    check("V14", "plan_artifacts", bool(present_artifacts),
          "work artifacts present: %s" % present_artifacts
          if present_artifacts else "decomposition.md/search_plan.md not found in work dir")

    return _selfcheck_report(checks, work_dir)


def _selfcheck_report(checks, work_dir):
    blocking_ids = {"V1", "V2", "V3", "V4", "V5", "V7", "V8", "V9", "V12"}
    failures = [c for c in checks if c["status"] == "fail" and c["id"] in blocking_ids]
    warnings = [c for c in checks if c["status"] == "fail" and c["id"] not in blocking_ids]
    verdict = "FAIL" if failures else "PASS"
    return {
        "verdict": verdict,
        "blocking_failures": [c["id"] for c in failures],
        "quality_warnings": [c["id"] for c in warnings],
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# Human-readable reports
# ---------------------------------------------------------------------------

def build_report_md(result):
    lines = []
    rp = result.get("research_product", {}) or {}
    lines.append("# 深度研究报告")
    lines.append("")
    lines.append("- case_id: `%s`" % result.get("case_id", ""))
    lines.append("- status: `%s`" % result.get("status", ""))
    lines.append("- product type: `%s`" % (rp.get("type") or "未确定"))
    lines.append("- runtime_seconds: %s" % result.get("runtime_seconds", 0.0))
    lines.append("")
    lines.append("## 研究问题")
    lines.append("")
    lines.append(rp.get("question") or "（未填写）")
    lines.append("")
    lines.append("## 综合结论")
    lines.append("")
    lines.append(rp.get("summary") or "（未填写）")
    lines.append("")
    lines.append("## 结论清单")
    lines.append("")
    for c in rp.get("conclusions", []):
        strength = c.get("strength", "inferred")
        lines.append("- **[%s]** %s" % (c.get("id", "?"), c.get("text", "")))
        lines.append("  - 强度: `%s`；证据: %s" % (
            strength, ", ".join(c.get("evidence_ids", []) or ["(无)"])))
    lines.append("")
    lines.append("## 证据矩阵")
    lines.append("")
    for e in result.get("evidence_matrix", []):
        loc = e.get("locator") or {}
        unit = "%s %s" % (loc.get("unit_type", ""), loc.get("unit_id", ""))
        lines.append("- **[%s]** `%s` @ `%s`" % (e.get("id", "?"), e.get("source", ""), unit))
        lines.append("  - 逐字引用: > %s" % e.get("quote", ""))
        lines.append("  - 判断: `%s`" % e.get("judgment", ""))
    lines.append("")
    lines.append("## 不确定性与冲突")
    lines.append("")
    u = result.get("uncertainty", {}) or {}
    lines.append("### 冲突")
    for c in u.get("conflicts", []):
        lines.append("- %s vs %s: %s → %s" % (
            c.get("source_a", ""), c.get("source_b", ""),
            c.get("issue", ""), c.get("resolution", "")))
    lines.append("### 空白")
    for g in u.get("gaps", []):
        text = g.get("text", "") if isinstance(g, dict) else str(g)
        lines.append("- %s" % text)
    lines.append("### 无法确定")
    for item in u.get("undetermined", []):
        lines.append("- %s" % (item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)))
    lines.append("")
    lines.append("## 待人工确认")
    for item in result.get("pending_human", []):
        lines.append("- %s" % item)
    lines.append("")
    lines.append("## 来源")
    for s in result.get("sources", []):
        lines.append("- `%s` (%s)" % (s.get("path", ""), s.get("kind", "")))
    lines.append("")
    return "\n".join(lines) + "\n"


def build_selfcheck_md(report):
    lines = []
    lines.append("# 自检报告（selfcheck）")
    lines.append("")
    lines.append("- 结论: **%s**" % report.get("verdict", "?"))
    lines.append("- 阻断失败: %s" % (", ".join(report.get("blocking_failures", [])) or "无"))
    lines.append("- 质量警告: %s" % (", ".join(report.get("quality_warnings", [])) or "无"))
    lines.append("")
    lines.append("| ID | 检查项 | 结果 | 说明 |")
    lines.append("|-|-|-|-|")
    for c in report.get("checks", []):
        mark = "✅" if c["status"] == "pass" else "❌"
        lines.append("| %s | %s | %s | %s |" % (c["id"], c["name"], mark, c["detail"]))
    lines.append("")
    return "\n".join(lines) + "\n"
