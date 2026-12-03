#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — deterministic helpers for the bounded deep-research skill.

Design rules
------------
* Standard library only. No network access, no random seeds, no time-dependent
  content in the result except the runtime clock, so the same input twice
  produces the same layout and the same evidence identifiers.
* Every file operation is fault-tolerant: bad JSON, bad encoding, missing
  files and oversized files are recorded in `errors`/`degradations` instead of
  raising, so a partial deliverable always survives.
* All quote verification is *verbatim*: a quote is "verified" only when the
  normalized text appears literally in the resolved source text.
"""

import copy
import json
import os
import re
import time

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

MAX_TEXT_BYTES = 2 * 1024 * 1024  # 2 MB per text file

TEXT_EXTS = {
    ".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html",
    ".htm", ".tex", ".bib", ".yaml", ".yml", ".rst", ".log",
}
PDF_EXTS = {".pdf"}
OFFICE_EXTS = {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
SUPPORTED_EXTS = TEXT_EXTS | PDF_EXTS | OFFICE_EXTS | IMAGE_EXTS

DEFAULT_CONTRACT = {}

BOILERPLATE_GAPS = {
    "待补充", "需要更多研究", "资料不足", "尚需进一步研究", "尚需更多研究",
    "数据不足", "缺乏证据", "more research needed", "further research",
    "tbd", "n/a", "not available", "",
}


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def epoch_now():
    return time.time()


def iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# Filesystem helpers
# ---------------------------------------------------------------------------

def ensure_dir(path):
    if path:
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as exc:  # pragma: no cover - surfaced by caller
            return ["cannot create directory %s: %s" % (path, exc)]
    return []


def _slug(path, prefix="deg"):
    base = os.path.basename(path) or path
    safe = re.sub(r"[^0-9A-Za-z_.-]", "_", base)
    return "%s_%s" % (prefix, safe[:40])


def _decode(raw, path):
    """Decode bytes with graceful fallback; return (text, encoding_name)."""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def read_text(path, max_bytes=MAX_TEXT_BYTES):
    """Read a UTF-8 text file with fallback. Returns (text, errors, degradations)."""
    errors, degradations = [], []
    if not os.path.exists(path):
        return "", ["missing file: %s" % path], []
    if not os.path.isfile(path):
        return "", ["not a regular file: %s" % path], []
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", ["cannot stat %s: %s" % (path, exc)], []
    if size > max_bytes:
        degradations.append({
            "id": _slug(path),
            "path": path,
            "kind": "file_too_large",
            "detail": "size %d bytes > limit %d; only the first %d bytes inspected"
                      % (size, max_bytes, max_bytes),
            "impact": "content beyond the limit is not covered by quote checks",
        })
    try:
        with open(path, "rb") as handle:
            raw = handle.read(max_bytes)
    except OSError as exc:
        return "", ["cannot read %s: %s" % (path, exc)], degradations
    text, enc = _decode(raw, path)
    if enc in ("latin-1", "utf-8(replace)"):
        degradations.append({
            "id": _slug(path, "enc"),
            "path": path,
            "kind": "encoding_fallback",
            "detail": "decoded as %s" % enc,
            "impact": "non-ASCII characters may be mangled; quote checks use the fallback text",
        })
    return text, errors, degradations


def load_json(path):
    text, errors, degradations = read_text(path)
    if not text and errors:
        return None, errors, degradations
    try:
        return json.loads(text), errors, degradations
    except (json.JSONDecodeError, ValueError) as exc:
        return None, errors + ["bad JSON in %s: %s" % (path, exc)], degradations


def write_json(path, obj):
    try:
        ensure_dir(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, ensure_ascii=False, indent=2)
        return []
    except (OSError, TypeError) as exc:
        return ["cannot write %s: %s" % (path, exc)]


def write_text(path, text):
    try:
        ensure_dir(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return []
    except OSError as exc:
        return ["cannot write %s: %s" % (path, exc)]


# ---------------------------------------------------------------------------
# Input discovery (discover first, assume later)
# ---------------------------------------------------------------------------

def discover_input(input_dir):
    inv = {
        "input_dir": input_dir,
        "exists": os.path.isdir(input_dir),
        "total_files": 0,
        "case_json": None,
        "task_md": None,
        "materials": [],
        "supported": [],
        "unsupported": [],
    }
    if not inv["exists"]:
        return inv
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            inv["total_files"] += 1
            if name.lower() == "case.json":
                inv["case_json"] = full
                inv["supported"].append(rel)
                continue
            if name.lower() == "task.md":
                inv["task_md"] = full
                inv["supported"].append(rel)
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext in SUPPORTED_EXTS:
                inv["materials"].append(rel)
                inv["supported"].append(rel)
            else:
                inv["unsupported"].append(rel)
    return inv


# ---------------------------------------------------------------------------
# case_id / output contract
# ---------------------------------------------------------------------------

def extract_case_id(obj):
    if not isinstance(obj, dict):
        return ""
    for key in ("case_id", "caseId", "id", "armiId"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, (int, float)):
            return str(val)
    return ""


def build_contract(obj):
    """Extract the output contract dict from a case object, if present."""
    if not isinstance(obj, dict):
        return copy.deepcopy(DEFAULT_CONTRACT)
    for key in ("output_contract", "output_schema", "result_schema", "outputContract"):
        val = obj.get(key)
        if isinstance(val, dict) and val:
            return copy.deepcopy(val)
    return copy.deepcopy(DEFAULT_CONTRACT)


def _default_value(spec):
    """Default placeholder for a contract field, mirroring its declared shape."""
    if isinstance(spec, dict):
        typ = str(spec.get("type", "object")).lower()
        props = spec.get("properties")
        items = spec.get("items")
        if typ in ("array", "list"):
            return []
        if typ in ("object", "dict", "map", "record"):
            if isinstance(props, dict):
                return {k: _default_value(v) for k, v in props.items()}
            return {}
        return None
    if isinstance(spec, list):
        return []
    return None


def contract_defaults(contract):
    out = {}
    if isinstance(contract, dict):
        for key, spec in contract.items():
            out[key] = _default_value(spec)
    return out


# ---------------------------------------------------------------------------
# Skeleton result
# ---------------------------------------------------------------------------

def new_skeleton(case_id, contract, note=""):
    result = {
        "case_id": case_id,
        "status": STATUS_PARTIAL,
        "research_product": {
            "type": None,
            "question": "",
            "summary": "",
            "conclusions": [],
        },
        "evidence_matrix": [],
        "uncertainty": {
            "conflicts": [],
            "biases": [],
            "gaps": [],
            "undetermined": [],
        },
        "sources": [],
        "limitations": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"ts": iso_now(), "action": "skeleton", "detail": note}],
        "runtime_seconds": 0,
    }
    # Fill every contract key verbatim (unknown keys are preserved); standard
    # keys always win so status/sources/uncertainty/change_log remain present.
    for key, value in contract_defaults(contract).items():
        result.setdefault(key, value)
    return result


# ---------------------------------------------------------------------------
# Merge
# ---------------------------------------------------------------------------

def deep_merge(dst, src):
    if not isinstance(dst, dict) or not isinstance(src, dict):
        return copy.deepcopy(src)
    for key, value in src.items():
        if key in dst and isinstance(dst[key], dict) and isinstance(value, dict):
            deep_merge(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)
    return dst


# ---------------------------------------------------------------------------
# Verbatim quote verification
# ---------------------------------------------------------------------------

def _norm_ws(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def _resolve_source(src, search_dirs):
    """Return (path, extraction_note) for a source string, or (None, note)."""
    if not src:
        return None, "no source path"
    if os.path.isabs(src) and os.path.isfile(src):
        return src, ""
    for base in search_dirs:
        if not base:
            continue
        cand = os.path.join(base, src.replace("/", os.sep))
        if os.path.isfile(cand):
            return cand, ""
    # Fall back to a unique basename match under the search dirs.
    base_name = os.path.basename(src.replace("/", os.sep))
    matches = []
    for base in search_dirs:
        if not base or not os.path.isdir(base):
            continue
        for root, _dirs, files in os.walk(base):
            for name in files:
                if name == base_name:
                    matches.append(os.path.join(root, name))
    if len(matches) == 1:
        return matches[0], "resolved by unique basename match"
    return None, "source not resolvable"


def _verify_quote(evidence, input_dir, work_dir):
    """Classify a quote as verified / failed / not_applicable."""
    quote = (evidence.get("quote") or "").strip()
    if not quote:
        return "not_applicable"
    source = evidence.get("source") or ""
    search_dirs = [input_dir, work_dir, os.path.join(work_dir, "extract")]
    path, _note = _resolve_source(source, search_dirs)
    if not path:
        return "not_applicable"
    ext = os.path.splitext(path)[1].lower()
    if ext in PDF_EXTS:
        # stdlib cannot read the PDF text layer; try a sibling extracted .txt/.md
        stem = os.path.splitext(path)[0]
        for sub in (".txt", ".md", ".text"):
            if os.path.isfile(stem + sub):
                path = stem + sub
                break
        else:
            return "not_applicable"
    text, _errs, _degs = read_text(path)
    if not text:
        return "not_applicable"
    norm_q = _norm_ws(quote)
    norm_t = _norm_ws(text)
    return "verified" if norm_q in norm_t else "failed"


# ---------------------------------------------------------------------------
# Evidence map
# ---------------------------------------------------------------------------

def build_evidence_map(result, input_dir, work_dir):
    emap = {
        "case_id": result.get("case_id", ""),
        "generated_at": iso_now(),
        "subquestion_index": [],
        "conclusion_index": [],
        "source_index": [],
        "evidence_records": [],
        "quote_integrity": {"verified": 0, "failed": 0, "not_applicable": 0,
                            "failed_items": []},
    }
    sq_count = {}
    ev_matrix = result.get("evidence_matrix") or []
    for ev in ev_matrix:
        sq = (ev.get("subquestion") or "").strip()
        if sq:
            sq_count[sq] = sq_count.get(sq, 0) + 1
    emap["subquestion_index"] = [
        {"id": key, "evidence_count": count}
        for key, count in sorted(sq_count.items())
    ]
    rp = result.get("research_product") or {}
    for concl in rp.get("conclusions") or []:
        emap["conclusion_index"].append({
            "id": concl.get("id"),
            "text": concl.get("text"),
            "strength": concl.get("strength"),
            "evidence_ids": concl.get("evidence_ids") or [],
        })
    for src in result.get("sources") or []:
        if isinstance(src, dict):
            key = src.get("path") or src.get("id") or json.dumps(src, ensure_ascii=False)
            emap["source_index"].append({"key": key, "record": src})
    for ev in ev_matrix:
        rec = copy.deepcopy(ev)
        qi = _verify_quote(ev, input_dir, work_dir)
        rec["quote_integrity"] = qi
        emap["evidence_records"].append(rec)
        if qi == "verified":
            emap["quote_integrity"]["verified"] += 1
        elif qi == "failed":
            emap["quote_integrity"]["failed"] += 1
            emap["quote_integrity"]["failed_items"].append(ev.get("id"))
        else:
            emap["quote_integrity"]["not_applicable"] += 1
    return emap


# ---------------------------------------------------------------------------
# Validation (self-check)
# ---------------------------------------------------------------------------

def validate(result, input_dir, work_dir):
    checks = []

    def add(vid, name, ok, detail=""):
        checks.append({"id": vid, "name": name, "pass": bool(ok),
                       "detail": str(detail)})

    if not isinstance(result, dict):
        add("V1", "result.json parses to a JSON object", False, "not a dict")
        return False, checks
    add("V1", "result.json parses to a JSON object", True)

    add("V2", "case_id field present", "case_id" in result,
        "value=%r" % result.get("case_id"))
    add("V3", "status in allowed enum", result.get("status") in STATUSES,
        "value=%r" % result.get("status"))

    missing = [k for k in ("research_product", "evidence_matrix", "uncertainty",
                           "sources", "change_log") if k not in result]
    add("V4", "core keys present", not missing,
        "missing=%s" % ", ".join(missing) if missing else "ok")

    rp = result.get("research_product") or {}
    concl = rp.get("conclusions") or []
    add("V5", "conclusions non-empty", len(concl) > 0,
        "count=%d" % len(concl))

    ev_matrix = result.get("evidence_matrix") or []
    bad_ev = []
    for ev in ev_matrix:
        loc = ev.get("locator") or {}
        if not (loc.get("unit_type") and loc.get("unit_id")):
            bad_ev.append("%s:missing-locator" % ev.get("id"))
        if not (ev.get("quote") or "").strip():
            bad_ev.append("%s:empty-quote" % ev.get("id"))
    add("V6", "evidence rows carry locator + verbatim quote", not bad_ev,
        "; ".join(bad_ev[:6]) if bad_ev else "ok")

    ev_ids = {ev.get("id") for ev in ev_matrix}
    dangling = []
    for c in concl:
        for eid in c.get("evidence_ids") or []:
            if eid not in ev_ids:
                dangling.append("%s->%s" % (c.get("id"), eid))
    add("V7", "conclusion evidence_ids resolve to matrix", not dangling,
        "; ".join(dangling[:6]) if dangling else "ok")

    concl_ids = {c.get("id") for c in concl}
    dangling2 = []
    for ev in ev_matrix:
        for cid in ev.get("conclusion_ids") or []:
            if cid not in concl_ids:
                dangling2.append("%s->%s" % (ev.get("id"), cid))
    add("V8", "evidence conclusion_ids resolve to conclusions", not dangling2,
        "; ".join(dangling2[:6]) if dangling2 else "ok")

    unc = result.get("uncertainty") or {}
    conflicts = unc.get("conflicts") or []
    bad_conf = [c.get("id", "<id>") for c in conflicts
                if not (c.get("source_a") and c.get("source_b") and c.get("issue"))]
    add("V9", "conflicts carry source_a/source_b/issue", not bad_conf,
        "count=%d bad=%s" % (len(conflicts), bad_conf[:5]))

    gaps = unc.get("gaps") or []
    bad_gap = [g.get("id", "<id>") for g in gaps
               if _norm_ws(g.get("description") or "").lower() in BOILERPLATE_GAPS]
    add("V10", "gaps are specific, not boilerplate", not bad_gap,
        "count=%d bad=%s" % (len(gaps), bad_gap[:5]))

    verified = failed = n_a = 0
    failed_ids = []
    for ev in ev_matrix:
        qi = _verify_quote(ev, input_dir, work_dir)
        if qi == "verified":
            verified += 1
        elif qi == "failed":
            failed += 1
            failed_ids.append(ev.get("id"))
        else:
            n_a += 1
    add("V11", "quotes verified verbatim", failed == 0,
        "verified=%d failed=%d not_applicable=%d %s"
        % (verified, failed, n_a, failed_ids[:5]))

    deg = result.get("degradations") or []
    bad_deg = [d.get("id", "<id>") for d in deg
               if not isinstance(d, dict) or not d.get("kind")]
    add("V12", "degradations are structured records", not bad_deg,
        "count=%d" % len(deg))

    lim = result.get("limitations") or []
    bad_lim = [i for i, l in enumerate(lim) if not isinstance(l, dict)]
    add("V13", "limitations are structured records", not bad_lim,
        "count=%d" % len(lim))

    add("V14", "runtime_seconds present",
        isinstance(result.get("runtime_seconds"), (int, float)),
        "value=%r" % result.get("runtime_seconds"))

    ok = all(c["pass"] for c in checks)
    return ok, checks


# ---------------------------------------------------------------------------
# Human-readable report
# ---------------------------------------------------------------------------

def build_report(result):
    lines = [
        "# 深度研究报告",
        "",
        "- case_id: `%s`" % result.get("case_id", ""),
        "- status: `%s`" % result.get("status", ""),
        "- runtime_seconds: `%s`" % result.get("runtime_seconds", 0),
        "",
    ]
    rp = result.get("research_product") or {}
    lines += [
        "## 研究产物",
        "",
        "- type: `%s`" % rp.get("type"),
        "- question: %s" % rp.get("question"),
        "- summary: %s" % rp.get("summary"),
        "",
        "### 结论",
        "",
    ]
    for c in rp.get("conclusions") or []:
        lines.append("- **%s**（%s）%s — 证据 %s"
                     % (c.get("id"), c.get("strength"), c.get("text"),
                        ", ".join(c.get("evidence_ids") or [])))

    ev_matrix = result.get("evidence_matrix") or []
    if ev_matrix:
        lines += ["", "## 证据矩阵", ""]
        for ev in ev_matrix:
            loc = ev.get("locator") or {}
            lines.append("### %s" % ev.get("id"))
            lines.append("- subquestion: %s" % ev.get("subquestion"))
            lines.append("- source: %s @ %s %s"
                         % (ev.get("source"), loc.get("unit_type"), loc.get("unit_id")))
            lines.append("- quote: %s" % ev.get("quote"))
            lines.append("- claim: %s" % ev.get("claim"))
            lines.append("- judgment: %s" % ev.get("judgment"))
            lines.append("- conclusion_ids: %s" % ", ".join(ev.get("conclusion_ids") or []))

    unc = result.get("uncertainty") or {}
    lines += ["", "## 不确定性", ""]
    for key, title in (("conflicts", "冲突"), ("biases", "偏倚"),
                       ("gaps", "空白"), ("undetermined", "无法确定")):
        items = unc.get(key) or []
        lines.append("### %s（%d）" % (title, len(items)))
        for it in items:
            lines.append("- %s" % json.dumps(it, ensure_ascii=False))

    lim = result.get("limitations") or []
    if lim:
        lines += ["", "## 限制", ""]
        for l in lim:
            lines.append("- %s" % json.dumps(l, ensure_ascii=False))

    pending = result.get("pending_human") or []
    if pending:
        lines += ["", "## 待人工确认", ""]
        for p in pending:
            lines.append("- %s" % json.dumps(p, ensure_ascii=False))

    errors = result.get("errors") or []
    deg = result.get("degradations") or []
    if errors or deg:
        lines += ["", "## 运行异常记录", ""]
        for e in errors:
            lines.append("- [error] %s" % e)
        for d in deg:
            lines.append("- [degradation] %s" % json.dumps(d, ensure_ascii=False))

    return "\n".join(lines) + "\n"


def build_selfcheck_text(ok, checks):
    lines = ["# 自检报告", ""]
    for c in checks:
        mark = "PASS" if c["pass"] else "FAIL"
        lines.append("- [%s] %s — %s" % (mark, c["name"], c["detail"]))
    lines.append("")
    lines.append("结论: %s" % ("PASS" if ok else "FAIL"))
    return "\n".join(lines) + "\n"
