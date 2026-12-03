#!/usr/bin/env python3
"""core_impl.py — deterministic deep-research runtime helpers (standard library only).

Design goals
------------
* Robust: every I/O path degrades gracefully. None of the helpers below raises
  on bad input, bad encoding, bad JSON, missing files, oversized files, or
  write failures; they return ``(value, errors, degradations)`` instead.
* Atomic: JSON artefacts are written to a temp file and ``os.replace``'d, so a
  crash at any moment leaves either the old valid file or the new valid file,
  never a half-written one.
* Deterministic: no randomness, no wall-clock dependence inside content
  (change_log timestamps are the only monotonic metadata), stable IDs.
"""

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

# Default byte budget for reading a single text file before truncation.
MAX_READ_BYTES = 2 * 1024 * 1024  # 2 MiB

# Extensions treated as directly readable text (decoded with fallback chain).
TEXT_EXTS = {
    ".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html",
    ".htm", ".tex", ".bib", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".log", ".rst", ".py", ".ts", ".js",
}

# Extensions that are source documents requiring an extractor (PDF etc.).
BINARY_DOC_EXTS = {".pdf", ".docx", ".pptx", ".xlsx", ".odt", ".rtf"}

# Key names that may carry the output contract inside case.json.
CONTRACT_KEYS = (
    "output_contract", "outputContract", "output_schema", "outputSchema",
    "result_schema", "resultSchema",
)

# Key names that may carry the case identifier inside case.json.
CASE_ID_KEYS = ("case_id", "caseId", "id", "armiId")

# Core result keys that must always be present in result.json, even when the
# task's output_contract does not mention them.
CORE_RESULT_KEYS = (
    "case_id", "status", "research_product", "evidence_matrix", "uncertainty",
    "sources", "pending_human", "change_log", "limitations", "errors",
    "degradations", "runtime_seconds",
)

DEFAULT_UNCERTAINTY = {"conflicts": [], "biases": [], "gaps": [], "undetermined": []}


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def epoch_now():
    return time.time()


def iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# Filesystem helpers (non-raising)
# ---------------------------------------------------------------------------

def ensure_dir(path):
    """Create directory tree. Returns list of error strings (empty on success)."""
    if not path:
        return []
    try:
        os.makedirs(path, exist_ok=True)
        return []
    except OSError as e:
        return ["cannot create directory %s: %s" % (path, e)]


def write_json(path, obj):
    """Atomically write a JSON file. Returns list of error strings."""
    d = os.path.dirname(os.path.abspath(path))
    errs = ensure_dir(d)
    if errs:
        return errs
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=d)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp = None
        return []
    except (OSError, ValueError, TypeError) as e:
        return ["write failed for %s: %s" % (path, e)]
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def write_text(path, text):
    """Atomically write a UTF-8 text file. Returns list of error strings."""
    d = os.path.dirname(os.path.abspath(path))
    errs = ensure_dir(d)
    if errs:
        return errs
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".txt", dir=d)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp = None
        return []
    except OSError as e:
        return ["write failed for %s: %s" % (path, e)]
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Reading helpers (encoding fallback + truncation)
# ---------------------------------------------------------------------------

def read_text(path, max_bytes=MAX_READ_BYTES):
    """Read a text file with encoding fallback and byte-capped truncation.

    Returns ``(text_or_none, errors, degradations)``. Never raises.
    """
    errors, degradations = [], []
    if not path or not os.path.isfile(path):
        return None, ["file not found: %s" % path], degradations
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, ["cannot stat %s: %s" % (path, e)], degradations
    if size > max_bytes:
        degradations.append(
            "file %s is %d bytes, exceeds %d-byte read cap; first %d bytes read"
            % (path, size, max_bytes, max_bytes))

    text = None
    last_err = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                text = f.read(max_bytes)
            break
        except UnicodeDecodeError as e:
            last_err = e
            continue
        except OSError as e:
            last_err = e
            break
    if text is None:
        return None, ["cannot decode %s: %s" % (path, last_err)], degradations
    return text, errors, degradations


def load_json(path):
    """Load a JSON file tolerantly. Returns ``(obj_or_none, errors, degradations)``."""
    if not path or not os.path.isfile(path):
        return None, ["file not found: %s" % path], []
    text, errors, degradations = read_text(path)
    if text is None:
        return None, errors, degradations
    try:
        return json.loads(text), errors, degradations
    except json.JSONDecodeError as e:
        return None, errors + ["bad JSON in %s: %s" % (path, e)], degradations


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def discover_input(input_dir):
    """Scan the input tree and return a declarative inventory (never raises).

    The inventory is a plain dict:
      exists, total_files, total_bytes, largest_file, case_json, task_md,
      materials (list of {path, size, ext, kind}), degradations, errors.
    """
    inv = {
        "exists": False,
        "total_files": 0,
        "total_bytes": 0,
        "largest_file": None,
        "largest_bytes": 0,
        "case_json": None,
        "task_md": None,
        "materials": [],
        "degradations": [],
        "errors": [],
    }
    if not input_dir or not os.path.isdir(input_dir):
        inv["errors"].append("input directory not found or not a directory: %s" % input_dir)
        return inv
    inv["exists"] = True

    files = []
    for root, dirs, names in os.walk(input_dir):
        # Skip version-control and hidden caches: they are not research material.
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in (".git", "__pycache__", "node_modules")]
        for name in names:
            if name.startswith("."):
                continue
            p = os.path.join(root, name)
            if os.path.islink(p):
                inv["degradations"].append("symlink skipped: %s" % p)
                continue
            files.append(p)

    # Sort for deterministic output regardless of filesystem order.
    files.sort()
    inv["total_files"] = len(files)

    case_candidates = []
    for p in files:
        try:
            size = os.path.getsize(p)
        except OSError as e:
            inv["errors"].append("cannot stat %s: %s" % (p, e))
            continue
        inv["total_bytes"] += size
        if size > inv["largest_bytes"]:
            inv["largest_bytes"] = size
            inv["largest_file"] = p
        if size > MAX_READ_BYTES:
            inv["degradations"].append(
                "oversized file %s (%d bytes > %d cap); will be truncated on read"
                % (p, size, MAX_READ_BYTES))

        ext = os.path.splitext(p)[1].lower()
        base = os.path.basename(p).lower()
        rel = os.path.relpath(p, input_dir)

        if base == "case.json":
            inv["case_json"] = p
        elif base == "task.md" or base == "task.txt":
            inv["task_md"] = p
        elif ext == ".json" and ("case" in base):
            case_candidates.append(p)
        else:
            kind = "document" if ext in (BINARY_DOC_EXTS | TEXT_EXTS) else "other"
            inv["materials"].append({"path": rel, "abs_path": p, "size": size,
                                     "ext": ext, "kind": kind})

    # Fallbacks: pick a case-like JSON if no exact case.json exists.
    if inv["case_json"] is None and case_candidates:
        inv["case_json"] = sorted(case_candidates)[0]
    if inv["task_md"] is None:
        for p in files:
            if os.path.basename(p).lower() in ("task.md", "task.txt", "readme.md"):
                inv["task_md"] = p
                break

    inv["materials"].sort(key=lambda m: m["path"])
    return inv


# ---------------------------------------------------------------------------
# Contract / case-id extraction
# ---------------------------------------------------------------------------

def extract_case_id(obj):
    """Best-effort case id extraction; '' when absent. Never raises."""
    if not isinstance(obj, dict):
        return ""
    for key in CASE_ID_KEYS:
        v = obj.get(key)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v).strip()
    return ""


def _default_for_type(type_str):
    t = str(type_str or "").strip().lower()
    if t in ("string", "str", "text"):
        return ""
    if t in ("number", "integer", "int", "float", "numeric"):
        return 0
    if t in ("array", "list"):
        return []
    if t in ("object", "dict", "map"):
        return {}
    if t in ("boolean", "bool"):
        return False
    return None


def build_contract(obj):
    """Extract the output_contract field names from case.json.

    Returns a dict ``field_name -> default_value``. Unknown or malformed
    contracts degrade to an empty dict (core fields are still always added).
    Never raises.
    """
    if not isinstance(obj, dict):
        return {}
    contract = {}
    for key in CONTRACT_KEYS:
        raw = obj.get(key)
        if raw is None:
            continue
        fields = _contract_fields(raw)
        if fields:
            for name, default in fields.items():
                contract.setdefault(name, default)
        break  # first recognised contract key wins
    return contract


def _contract_fields(raw):
    """Normalise several plausible contract shapes into {name: default}."""
    fields = {}
    if isinstance(raw, dict):
        # JSON-schema style: {"properties": {...}, "required": [...]}
        if isinstance(raw.get("properties"), dict):
            props = raw["properties"]
            required = set(raw.get("required") or [])
            for name, spec in props.items():
                if isinstance(spec, dict):
                    fields[name] = spec.get("default", _default_for_type(spec.get("type")))
                else:
                    fields[name] = None
            for name in required:
                fields.setdefault(name, None)
            return fields
        # Flat mapping: {field_name: "type"} or {field_name: {"type", "default"}}
        for name, spec in raw.items():
            if name.startswith("$") or name in ("properties", "required", "type", "title",
                                                "description", "additionalProperties"):
                continue
            if isinstance(spec, dict):
                fields[name] = spec.get("default", _default_for_type(spec.get("type")))
            elif isinstance(spec, str) and not spec.startswith("#"):
                fields[name] = _default_for_type(spec)
            else:
                fields[name] = None
        return fields
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                fields[item] = None
            elif isinstance(item, dict) and item.get("name"):
                fields[item["name"]] = item.get("default", None)
        return fields
    if isinstance(raw, str):
        # A comma/newline-separated field list.
        for name in re.split(r"[,\n\s]+", raw):
            name = name.strip()
            if name:
                fields[name] = None
        return fields
    return fields


# ---------------------------------------------------------------------------
# Result skeleton / merge
# ---------------------------------------------------------------------------

def new_skeleton(case_id, contract, note=""):
    """Build a valid partial result.json (core fields + contract fields)."""
    result = {}
    result["case_id"] = case_id or ""
    # Fill task contract fields first so unknown keys are preserved verbatim.
    for name, default in (contract or {}).items():
        result[name] = copy.deepcopy(default)
    # Core fields win on name collision: they must always be honest and present.
    result["case_id"] = case_id or ""
    result["status"] = STATUS_PARTIAL
    result["research_product"] = {
        "type": None,
        "question": "",
        "summary": "",
        "conclusions": [],
    }
    result["evidence_matrix"] = []
    result["uncertainty"] = copy.deepcopy(DEFAULT_UNCERTAINTY)
    result["sources"] = []
    result["pending_human"] = []
    result["change_log"] = [{
        "ts": iso_now(), "action": "skeleton",
        "detail": note or "initial partial skeleton",
    }]
    result["limitations"] = []
    result["errors"] = []
    result["degradations"] = []
    result["runtime_seconds"] = 0
    return result


def deep_merge(base, patch):
    """Recursively merge ``patch`` into ``base`` (dicts merged, others replaced)."""
    if not isinstance(base, dict) or not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def append_change_log(result, action, detail):
    log = result.setdefault("change_log", [])
    if not isinstance(log, list):
        log = []
        result["change_log"] = log
    log.append({"ts": iso_now(), "action": action, "detail": detail})
    return result


# ---------------------------------------------------------------------------
# Source-text extraction (for verbatim quote verification)
# ---------------------------------------------------------------------------

def _normalise(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def extract_source_text(path):
    """Return source text for a material file, or None with a reason string.

    Handles plain text directly and PDFs via ``pdftotext`` when available.
    Never raises.
    """
    if not path or not os.path.isfile(path):
        return None, "missing source file %s" % path
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXTS:
        text, errs, _degs = read_text(path)
        if text is None:
            return None, "; ".join(errs) if errs else "unreadable"
        return text, None
    if ext == ".pdf":
        exe = shutil.which("pdftotext")
        if not exe:
            return None, "pdftotext not available for %s" % path
        try:
            proc = subprocess.run(
                [exe, "-layout", path, "-"],
                capture_output=True, timeout=120, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            return None, "pdftotext failed for %s: %s" % (path, e)
        if proc.returncode != 0:
            return None, "pdftotext exit %d for %s" % (proc.returncode, path)
        try:
            return proc.stdout.decode("utf-8", errors="replace"), None
        except Exception as e:  # noqa: BLE001 - defensive decode guard
            return None, "cannot decode pdftotext output for %s: %s" % (path, e)
    return None, "no extractor for %s (%s)" % (path, ext or "no ext")


def verify_quote(source_text, quote):
    """Return 'verified', 'failed' or 'unverifiable' for a quote vs source text.

    The check is strict: the whole quote, after whitespace normalisation, must
    appear verbatim in the source. Quotes should be copied from the same
    extraction that produced the source text (e.g. ``pdftotext -layout``), so a
    full-substring match is expected and no fuzzy fallback is applied.
    """
    q = _normalise(quote)
    if not q:
        return "unverifiable"
    if source_text is None:
        return "unverifiable"
    if q in _normalise(source_text):
        return "verified"
    return "failed"


# ---------------------------------------------------------------------------
# Evidence map / report / validation
# ---------------------------------------------------------------------------

def resolve_source_path(source_ref, input_dir):
    if not source_ref or not input_dir:
        return None
    candidates = []
    if not os.path.isabs(source_ref):
        candidates.append(os.path.join(input_dir, source_ref))
    candidates.append(source_ref)
    base = os.path.basename(source_ref)
    if base != source_ref and input_dir:
        # Walk to find a basename match (useful when the model records a relative
        # path that differs slightly from discovery's spelling).
        for root, _dirs, names in os.walk(input_dir):
            if base in names:
                candidates.append(os.path.join(root, base))
                break
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def build_evidence_map(result, input_dir):
    """Build evidence_map.json: conclusion/subquestion/source indexes + quote
    integrity with verbatim re-verification against the actual sources."""
    ematrix = result.get("evidence_matrix") or []
    if not isinstance(ematrix, list):
        ematrix = []
    concls = (result.get("research_product") or {}).get("conclusions") or []
    if not isinstance(concls, list):
        concls = []

    conclusion_index = {}
    for c in concls:
        if isinstance(c, dict) and c.get("id"):
            conclusion_index[str(c["id"])] = [str(e) for e in (c.get("evidence_ids") or [])]

    subquestion_index = {}
    source_index = {}
    records = []
    verified = failed = unverifiable = 0

    for e in ematrix:
        if not isinstance(e, dict):
            continue
        eid = str(e.get("id") or "")
        sq = str(e.get("subquestion") or "")
        src = str(e.get("source") or "")
        quote = str(e.get("quote") or "")

        subquestion_index.setdefault(sq, []).append(eid) if sq else None
        source_index.setdefault(src, []).append(eid) if src else None

        source_path = resolve_source_path(src, input_dir)
        source_text = None
        reason = None
        if source_path:
            source_text, reason = extract_source_text(source_path)
        else:
            reason = "source not found under %s" % input_dir
        integrity = verify_quote(source_text, quote)
        if integrity == "verified":
            verified += 1
        elif integrity == "failed":
            failed += 1
        else:
            unverifiable += 1
        records.append({
            "id": eid,
            "subquestion": sq,
            "source": src,
            "quote": quote,
            "quote_integrity": integrity,
            "source_matched": bool(source_path),
            "extract_note": reason,
        })

    return {
        "case_id": result.get("case_id", ""),
        "conclusion_index": conclusion_index,
        "subquestion_index": subquestion_index,
        "source_index": source_index,
        "evidence_records": records,
        "quote_integrity": {
            "total": verified + failed + unverifiable,
            "verified": verified,
            "failed": failed,
            "unverifiable": unverifiable,
        },
    }


def build_report(result):
    """Render a human-readable report.md from result.json."""
    rp = result.get("research_product") or {}
    concls = rp.get("conclusions") or []
    ematrix = result.get("evidence_matrix") or []
    unct = result.get("uncertainty") or {}

    lines = []
    lines.append("# 深度研究复核报告")
    lines.append("")
    lines.append("- case_id: `%s`" % (result.get("case_id", "")))
    lines.append("- status: `%s`" % (result.get("status", "")))
    lines.append("- runtime_seconds: %s" % (result.get("runtime_seconds", 0)))
    lines.append("")
    lines.append("## 1. 研究问题")
    lines.append("")
    lines.append(str(rp.get("question") or "（未填写）"))
    lines.append("")
    lines.append("## 2. 综合结论摘要")
    lines.append("")
    lines.append(str(rp.get("summary") or "（未填写）"))
    lines.append("")
    lines.append("## 3. 结论清单")
    lines.append("")
    if concls:
        for c in concls:
            if not isinstance(c, dict):
                continue
            lines.append("- **%s**（强度 %s）%s" % (
                c.get("id", "?"), c.get("strength", "?"), c.get("text", "")))
            lines.append("  证据: %s" % ", ".join(str(x) for x in (c.get("evidence_ids") or [])))
    else:
        lines.append("（暂无结论；材料不足时应写 `insufficient_evidence` 状态。）")
    lines.append("")
    lines.append("## 4. 证据矩阵")
    lines.append("")
    if ematrix:
        for e in ematrix:
            if not isinstance(e, dict):
                continue
            loc = e.get("locator") or {}
            unit = "%s %s" % (loc.get("unit_type", "?"), loc.get("unit_id", "?"))
            lines.append("- **%s** | %s | %s → %s（%s）" % (
                e.get("id", "?"), e.get("subquestion", "?"), e.get("source", "?"),
                unit, e.get("judgment", "?")))
            lines.append("  > %s" % (e.get("quote") or "（无逐字引用）"))
    else:
        lines.append("（暂无证据；任何结论都必须有 locator + 逐字 quote。）")
    lines.append("")
    lines.append("## 5. 不确定性")
    lines.append("")
    lines.append("- conflicts: %d 条" % len(unct.get("conflicts") or []))
    lines.append("- biases: %d 条" % len(unct.get("biases") or []))
    lines.append("- gaps: %d 条" % len(unct.get("gaps") or []))
    lines.append("- undetermined: %d 条" % len(unct.get("undetermined") or []))
    for conflict in (unct.get("conflicts") or []):
        if isinstance(conflict, dict):
            lines.append("  - 冲突: %s vs %s — %s" % (
                conflict.get("source_a", "?"), conflict.get("source_b", "?"),
                conflict.get("issue", "")))
    lines.append("")
    lines.append("## 6. 研究空白与待人工确认")
    lines.append("")
    for gap in (result.get("pending_human") or []):
        lines.append("- %s" % gap)
    for gap in (unct.get("gaps") or []):
        lines.append("- %s" % gap)
    lines.append("")
    lines.append("## 7. 局限、错误与降级")
    lines.append("")
    for lim in (result.get("limitations") or []):
        lines.append("- 局限: %s" % lim)
    for err in (result.get("errors") or []):
        lines.append("- 错误: %s" % err)
    for deg in (result.get("degradations") or []):
        lines.append("- 降级: %s" % deg)
    lines.append("")
    return "\n".join(lines) + "\n"


def validate_result(result, input_dir=None):
    """Run the self-check suite. Returns a list of item dicts.

    Each item: {"code", "level" ("PASS"/"FAIL"/"WARN"), "message"}.
    """
    items = []

    def add(code, level, message):
        items.append({"code": code, "level": level, "message": message})

    if not isinstance(result, dict):
        add("V0", "FAIL", "result.json is not a JSON object")
        return items
    add("V1", "PASS", "result.json parses as a JSON object")

    case_id = result.get("case_id", "")
    if str(case_id).strip():
        add("V2", "PASS", "case_id present: %s" % case_id)
    else:
        add("V2", "WARN", "case_id empty (allowed only when the input truly has none)")

    status = result.get("status", "")
    if status in STATUSES:
        add("V3", "PASS", "status is valid enum: %s" % status)
    else:
        add("V3", "FAIL", "status %r not in %s" % (status, STATUSES))

    # Core fields present.
    missing_core = [k for k in CORE_RESULT_KEYS if k not in result]
    if missing_core:
        add("V4", "FAIL", "missing core fields: %s" % ", ".join(missing_core))
    else:
        add("V4", "PASS", "all %d core fields present" % len(CORE_RESULT_KEYS))

    rp = result.get("research_product") or {}
    concls = rp.get("conclusions") or []
    if not isinstance(concls, list):
        add("V5", "FAIL", "research_product.conclusions is not a list")
        concls = []

    ematrix = result.get("evidence_matrix") or []
    if not isinstance(ematrix, list):
        add("V6", "FAIL", "evidence_matrix is not a list")
        ematrix = []

    evidence_ids = set()
    for e in ematrix:
        if isinstance(e, dict) and e.get("id"):
            evidence_ids.add(str(e["id"]))

    # Every conclusion's evidence must resolve into evidence_matrix.
    dangling = []
    if concls:
        for c in concls:
            if not isinstance(c, dict):
                continue
            cid = c.get("id", "?")
            refs = [str(x) for x in (c.get("evidence_ids") or [])]
            bad = [r for r in refs if r not in evidence_ids]
            if bad:
                dangling.append("%s -> %s" % (cid, ", ".join(bad)))
    if dangling:
        add("V7", "FAIL", "conclusions reference evidence not in matrix: %s" % "; ".join(dangling))
    else:
        add("V7", "PASS", "all conclusion evidence_ids resolve into evidence_matrix")

    if status in (STATUS_OK, STATUS_PARTIAL) and not concls:
        add("V8", "WARN", "status=%s but no conclusions recorded" % status)
    elif concls:
        add("V8", "PASS", "%d conclusions recorded" % len(concls))
    else:
        add("V8", "PASS", "no conclusions; consistent with status=%s" % status)

    # Evidence rows must carry locator + quote.
    missing_evidence_anchor = []
    for e in ematrix:
        if not isinstance(e, dict):
            continue
        eid = e.get("id", "?")
        loc = e.get("locator") or {}
        ok_loc = isinstance(loc, dict) and loc.get("unit_type") and loc.get("unit_id")
        ok_quote = bool(str(e.get("quote") or "").strip())
        if not (ok_loc and ok_quote):
            missing_evidence_anchor.append(str(eid))
    if missing_evidence_anchor:
        add("V9", "FAIL", "evidence rows missing locator+quote: %s" % ", ".join(missing_evidence_anchor))
    else:
        add("V9", "PASS", "all evidence rows carry locator + verbatim quote")

    # Unreferenced evidence (waste / dead rows).
    if ematrix:
        referenced = set()
        for c in concls:
            if isinstance(c, dict):
                referenced.update(str(x) for x in (c.get("evidence_ids") or []))
        orphan = [eid for eid in evidence_ids if eid not in referenced]
        if orphan:
            add("V10", "WARN", "evidence rows not referenced by any conclusion: %s" % ", ".join(sorted(orphan)))
        else:
            add("V10", "PASS", "every evidence row is referenced by a conclusion")

    unct = result.get("uncertainty") or {}
    for key in ("conflicts", "biases", "gaps", "undetermined"):
        if key not in unct:
            add("V11", "FAIL", "uncertainty.%s missing" % key)
    if all(k in unct for k in ("conflicts", "biases", "gaps", "undetermined")):
        add("V11", "PASS", "uncertainty has all four sections")

    for key in ("sources", "pending_human", "change_log", "limitations", "errors", "degradations"):
        if key not in result or not isinstance(result.get(key), list):
            add("V12", "FAIL", "%s missing or not a list" % key)
    if all(k in result and isinstance(result.get(k), list)
           for k in ("sources", "pending_human", "change_log", "limitations", "errors", "degradations")):
        add("V12", "PASS", "sources/pending_human/change_log/limitations/errors/degradations present as lists")

    # Conflict records must be structured (source_a/source_b/issue/resolution).
    for conflict in (unct.get("conflicts") or []):
        if isinstance(conflict, dict):
            if not all(k in conflict for k in ("source_a", "source_b", "issue", "resolution")):
                add("V13", "WARN", "conflict record missing source_a/source_b/issue/resolution: %s" % conflict)

    # Quote integrity against real sources (only when input_dir available).
    if input_dir and ematrix:
        emap = build_evidence_map(result, input_dir)
        qi = emap.get("quote_integrity", {})
        if qi.get("failed", 0) > 0:
            add("V14", "FAIL", "quote integrity: %d failed verbatim match (see evidence_map.json)"
                % qi.get("failed", 0))
        else:
            add("V14", "PASS", "quote integrity: %d verified, %d unverifiable, 0 failed"
                % (qi.get("verified", 0), qi.get("unverifiable", 0)))
    else:
        add("V14", "WARN", "quote integrity not checked (no input_dir or no evidence)")

    return items
