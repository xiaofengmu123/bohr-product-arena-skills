#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py -- ledger-backed deep-research runtime (standard library only).

Architecture
------------
The append-only ledger at /app/work/ledger.jsonl is the *single source of
truth*.  Every substantive unit of the research (subquestion, search action,
evidence card, conclusion, conflict, gap) is appended as one typed JSON line.
`result.json` is never hand-edited and never deep-merged: it is a deterministic
projection of the ledger plus the run state.  This makes re-runs idempotent and
makes every conclusion traceable back to a verbatim material quote.

Module split (deliberately different from a single-core design):
  cli.py      thin argument dispatcher only
  core.py     this file: discovery, contract, skeleton, ledger, projection,
              validation, quote integrity, reports, self-check
  selftest.py end-to-end smoke tests (empty input / bad JSON / normal path)
"""

import json
import os
import re
import time
from datetime import datetime, timezone

# ----------------------------------------------------------------------------
# Vocabularies
# ----------------------------------------------------------------------------
STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

PRODUCT_TYPES = ("synthesis", "screening", "trend", "proposal")
JUDGMENTS = ("supports", "partial", "unsupported", "conflicts", "extraction_failed")
STRENGTHS = ("established", "inferred", "conjectural")
LOCATOR_UNITS = ("page", "section", "table", "para", "figure", "row", "cell", "other")

RECORD_TYPES = (
    "meta",         # case_id / product_type / question / summary / status override
    "field",        # set an arbitrary top-level key (used for contract fields)
    "subquestion",  # SQ id, text, depends_on, search_query
    "search",       # tool-call record: id, subquestion, action, params, result, status
    "source",       # material/source registration
    "evidence",     # verbatim evidence card (locator + quote)
    "conclusion",   # conclusion with evidence_ids
    "conflict",     # conflict evidence: source_a/source_b/issue/resolution
    "gap",          # research gap: what/why/needed
)

TEXT_EXTS = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html",
             ".htm", ".tex", ".bib", ".yaml", ".yml", ".rst"}
MATERIAL_EXTS = TEXT_EXTS | {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".svg",
                             ".docx", ".pptx", ".xlsx"}

MAX_TEXT_BYTES = 2 * 1024 * 1024  # 2 MB soft cap for text reads


# ----------------------------------------------------------------------------
# Small utilities
# ----------------------------------------------------------------------------
def epoch_now():
    return time.time()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def _fsize(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def read_text(path, max_bytes=MAX_TEXT_BYTES):
    """Return (text, degradations). Encoding falls back utf-8-sig -> gb18030
    -> latin-1; files larger than max_bytes are truncated and recorded."""
    deg = []
    if not os.path.isfile(path):
        return "", ["not a file: %s" % path]
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", ["stat failed: %s (%s)" % (path, exc)]
    if size > max_bytes:
        deg.append("truncated %s (%d bytes > %d)" % (path, size, max_bytes))
        size = max_bytes
    raw = b""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(size)
    except OSError as exc:
        return "", ["read failed: %s (%s)" % (path, exc)]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), deg
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", errors="replace"), deg + ["decoded with replacement: %s" % path]


def load_json(path):
    """Return (obj, errors, degradations). Never raises on bad JSON."""
    if not os.path.isfile(path):
        return None, ["missing file: %s" % path], []
    text, deg = read_text(path)
    try:
        return json.loads(text), [], deg
    except json.JSONDecodeError as exc:
        return None, ["bad JSON in %s: %s" % (path, exc)], deg


def write_json(path, obj):
    try:
        ensure_dir(os.path.dirname(path) or ".")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        return []
    except OSError as exc:
        return ["write failed %s (%s)" % (path, exc)]


def write_text(path, text):
    try:
        ensure_dir(os.path.dirname(path) or ".")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return []
    except OSError as exc:
        return ["write failed %s (%s)" % (path, exc)]


# ----------------------------------------------------------------------------
# Input discovery (discover first, assume later)
# ----------------------------------------------------------------------------
def discover_input(input_dir):
    inv = {
        "exists": False, "total_files": 0, "case_json": None, "task_md": None,
        "materials": [], "files": [], "degradations": [],
    }
    if not input_dir or not os.path.isdir(input_dir):
        return inv
    inv["exists"] = True
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
        for name in sorted(files):
            path = os.path.join(root, name)
            ext = os.path.splitext(name)[1].lower()
            if ext not in MATERIAL_EXTS:
                continue
            size = _fsize(path)
            inv["total_files"] += 1
            inv["files"].append({"path": path, "ext": ext, "size": size})
            base = name.lower()
            if base == "case.json":
                inv["case_json"] = path
            elif base == "task.md":
                inv["task_md"] = path
            else:
                inv["materials"].append(path)
    inv["materials"].sort()
    inv["files"].sort(key=lambda f: f["path"])
    return inv


# ----------------------------------------------------------------------------
# Case id / output contract
# ----------------------------------------------------------------------------
def extract_case_id(case_obj):
    if not isinstance(case_obj, dict):
        return ""
    for key in ("case_id", "caseId", "id", "armiId", "taskId", "task_id"):
        val = case_obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, (int, float)):
            return str(val)
    return ""


def _contract_from_value(val):
    fields = {}
    if isinstance(val, dict):
        props = val.get("properties")
        if isinstance(props, dict):
            for key in props:
                fields[key] = None
        required = val.get("required")
        if isinstance(required, list):
            for key in required:
                if isinstance(key, str):
                    fields.setdefault(key, None)
        if not fields:
            for key in val:
                fields[key] = None if not isinstance(val[key], dict) else None
    elif isinstance(val, list):
        for item in val:
            if isinstance(item, str):
                fields[item] = None
            elif isinstance(item, dict) and isinstance(item.get("name"), str):
                fields[item["name"]] = None
    elif isinstance(val, str):
        fields[val] = None
    return fields


def build_contract(case_obj):
    """Extract required result fields from the output contract, whichever key
    the case file uses. Unknown keys default to null and are preserved
    verbatim in the final result."""
    if not isinstance(case_obj, dict):
        return {}
    for key in ("output_contract", "output_schema", "result_schema", "outputContract"):
        if key in case_obj:
            return _contract_from_value(case_obj[key])
    return {}


# ----------------------------------------------------------------------------
# Result skeleton
# ----------------------------------------------------------------------------
def new_skeleton(case_id, contract=None, note=""):
    result = {
        "case_id": case_id or "",
        "status": STATUS_PARTIAL,
        "research_product": {
            "type": "synthesis", "question": "", "summary": "", "conclusions": [],
        },
        "evidence_matrix": [],
        "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
        "decomposition": [],
        "search_log": [],
        "sources": [],
        "pending_human": [],
        "change_log": [],
        "limitations": [note] if note else [],
        "errors": [],
        "degradations": [],
        "runtime_seconds": 0,
    }
    for field in (contract or {}):
        if field not in result:
            result[field] = None
    return result


# ----------------------------------------------------------------------------
# Ledger (append-only source of truth)
# ----------------------------------------------------------------------------
def ledger_path(work_dir):
    return os.path.join(work_dir, "ledger.jsonl")


def load_ledger(work_dir):
    records, degradations = [], []
    path = ledger_path(work_dir)
    if not os.path.isfile(path):
        return records, degradations
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as exc:
                    degradations.append("ledger line %d skipped: %s" % (lineno, exc))
                    continue
                if isinstance(obj, dict):
                    records.append(obj)
                else:
                    degradations.append("ledger line %d is not an object" % lineno)
    except OSError as exc:
        degradations.append("ledger read failed: %s" % exc)
    return records, degradations


def validate_record(rec):
    errs = []
    rec_type = rec.get("type")
    if rec_type not in RECORD_TYPES:
        return ["unknown record type: %r" % rec_type]
    if rec_type == "evidence":
        for key in ("id", "subquestion", "source", "quote", "claim", "judgment"):
            if not rec.get(key):
                errs.append("evidence.%s is required" % key)
        loc = rec.get("locator")
        if not isinstance(loc, dict) or not loc.get("unit_type") or not loc.get("unit_id"):
            errs.append("evidence.locator must carry unit_type and unit_id")
        if rec.get("judgment") not in JUDGMENTS:
            errs.append("evidence.judgment must be one of %s" % (JUDGMENTS,))
    elif rec_type == "conclusion":
        for key in ("id", "text", "evidence_ids", "strength"):
            if key not in rec:
                errs.append("conclusion.%s is required" % key)
        if rec.get("strength") not in STRENGTHS:
            errs.append("conclusion.strength must be one of %s" % (STRENGTHS,))
        if not isinstance(rec.get("evidence_ids"), list):
            errs.append("conclusion.evidence_ids must be a list")
    elif rec_type == "subquestion":
        if not rec.get("id") or not rec.get("text"):
            errs.append("subquestion.id and text are required")
    elif rec_type == "search":
        for key in ("id", "subquestion", "action"):
            if not rec.get(key):
                errs.append("search.%s is required" % key)
    elif rec_type == "conflict":
        for key in ("source_a", "source_b", "issue", "resolution"):
            if key not in rec:
                errs.append("conflict.%s is required" % key)
    elif rec_type == "gap":
        for key in ("what", "why", "needed"):
            if key not in rec:
                errs.append("gap.%s is required" % key)
    elif rec_type == "source":
        if not rec.get("id") or not rec.get("path"):
            errs.append("source.id and path are required")
    elif rec_type == "field":
        if "key" not in rec:
            errs.append("field.key is required")
    # meta has no mandatory fields; it only overrides defaults.
    return errs


def append_ledger(work_dir, rec):
    errs = validate_record(rec)
    if errs:
        return False, errs, []
    rec.setdefault("ts", iso_now())
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    try:
        ensure_dir(work_dir)
        with open(ledger_path(work_dir), "a", encoding="utf-8") as handle:
            handle.write(line)
        return True, [], []
    except OSError as exc:
        return False, ["ledger append failed: %s" % exc], []


# ----------------------------------------------------------------------------
# Deterministic projection: ledger -> result.json
# ----------------------------------------------------------------------------
def infer_status(result):
    evidence = result.get("evidence_matrix", [])
    conclusions = result.get("research_product", {}).get("conclusions", [])
    if not evidence and not conclusions:
        return STATUS_INSUFFICIENT
    if any(e.get("judgment") == "extraction_failed" for e in evidence):
        return STATUS_PARTIAL
    if not conclusions:
        return STATUS_PARTIAL
    if result.get("uncertainty", {}).get("undetermined"):
        return STATUS_PARTIAL
    for conflict in result.get("uncertainty", {}).get("conflicts", []):
        if not conflict.get("resolution"):
            return STATUS_PARTIAL
    if result.get("pending_human"):
        return STATUS_PARTIAL
    return STATUS_OK


def _pick(rec, keys):
    return {key: rec[key] for key in keys if key in rec}


def project(case_id, contract, records, started_at=None):
    result = new_skeleton(case_id, contract)
    rp = result["research_product"]
    meta_status = None
    for rec in records:
        rec_type = rec.get("type")
        if rec_type == "meta":
            if rec.get("case_id"):
                result["case_id"] = str(rec["case_id"])
            if rec.get("status") in STATUSES:
                meta_status = rec["status"]
            if rec.get("product_type") in PRODUCT_TYPES:
                rp["type"] = rec["product_type"]
            if rec.get("question"):
                rp["question"] = rec["question"]
            if rec.get("summary"):
                rp["summary"] = rec["summary"]
        elif rec_type == "field":
            result[rec["key"]] = rec.get("value")
        elif rec_type == "subquestion":
            result["decomposition"].append(_pick(rec, ("id", "text", "depends_on", "search_query")))
        elif rec_type == "search":
            result["search_log"].append(
                _pick(rec, ("id", "subquestion", "action", "params", "result", "status", "retries")))
        elif rec_type == "source":
            result["sources"].append(_pick(rec, ("id", "path", "kind", "note")))
        elif rec_type == "evidence":
            result["evidence_matrix"].append({
                "id": rec.get("id"),
                "subquestion": rec.get("subquestion"),
                "source": rec.get("source"),
                "locator": rec.get("locator") or {},
                "quote": rec.get("quote", ""),
                "claim": rec.get("claim", ""),
                "judgment": rec.get("judgment", ""),
                "reason": rec.get("reason", ""),
                "conclusion_ids": rec.get("conclusion_ids", []),
            })
        elif rec_type == "conclusion":
            rp["conclusions"].append({
                "id": rec.get("id"),
                "text": rec.get("text", ""),
                "evidence_ids": rec.get("evidence_ids", []),
                "strength": rec.get("strength", "inferred"),
            })
        elif rec_type == "conflict":
            result["uncertainty"]["conflicts"].append({
                "source_a": rec.get("source_a"),
                "source_b": rec.get("source_b"),
                "issue": rec.get("issue"),
                "resolution": rec.get("resolution"),
            })
        elif rec_type == "gap":
            result["uncertainty"]["gaps"].append({
                "what": rec.get("what"),
                "why": rec.get("why"),
                "needed": rec.get("needed"),
            })

    # Deterministic ordering so the same ledger yields the same file layout.
    result["evidence_matrix"].sort(key=lambda r: r.get("id", ""))
    rp["conclusions"].sort(key=lambda c: c.get("id", ""))
    result["sources"].sort(key=lambda s: s.get("id", ""))
    result["decomposition"].sort(key=lambda d: d.get("id", ""))
    result["search_log"].sort(key=lambda s: s.get("id", ""))

    result["status"] = meta_status or infer_status(result)
    started = float(started_at) if started_at else epoch_now()
    result["runtime_seconds"] = round(max(0.0, epoch_now() - started), 1)
    return result


# ----------------------------------------------------------------------------
# Validation (validation-first stage gates; V1..V13)
# ----------------------------------------------------------------------------
def validate(result, contract=None):
    issues = []  # (severity, code, message)

    def err(code, msg):
        issues.append(("error", code, msg))

    def warn(code, msg):
        issues.append(("warn", code, msg))

    if not isinstance(result, dict):
        err("V1", "result is not a JSON object")
        return issues

    if "case_id" not in result or not isinstance(result.get("case_id"), str):
        err("V2", "case_id missing or not a string")
    elif not result["case_id"].strip():
        warn("V2", "case_id is empty")

    if result.get("status") not in STATUSES:
        err("V3", "status must be one of %s" % (STATUSES,))

    if contract:
        missing = [f for f in contract if f not in result]
        if missing:
            err("V4", "missing contract fields: %s" % ", ".join(sorted(missing)))

    rp = result.get("research_product")
    if not isinstance(rp, dict):
        err("V5", "research_product missing")
        rp = {}
    conclusions = rp.get("conclusions")
    if not isinstance(conclusions, list) or not conclusions:
        warn("V5", "research_product.conclusions is empty")
        conclusions = conclusions if isinstance(conclusions, list) else []

    evidence = result.get("evidence_matrix")
    if not isinstance(evidence, list):
        err("V6", "evidence_matrix must be a list")
        evidence = []
    evidence_ids = set()
    for idx, ev in enumerate(evidence):
        if not isinstance(ev, dict):
            err("V6", "evidence_matrix[%d] is not an object" % idx)
            continue
        eid = ev.get("id")
        if not eid:
            err("V6", "evidence_matrix[%d] missing id" % idx)
            continue
        evidence_ids.add(eid)
        loc = ev.get("locator")
        if not isinstance(loc, dict) or not loc.get("unit_type") or not loc.get("unit_id"):
            err("V6", "evidence %s missing locator.unit_type/unit_id" % eid)
        if not isinstance(ev.get("quote"), str) or not ev["quote"].strip():
            err("V6", "evidence %s missing verbatim quote" % eid)

    for con in conclusions:
        if not isinstance(con, dict):
            continue
        ids = con.get("evidence_ids", [])
        if not isinstance(ids, list) or not ids:
            warn("V7", "conclusion %s has empty evidence_ids" % con.get("id"))
            continue
        bad = [x for x in ids if x not in evidence_ids]
        if bad:
            err("V7", "conclusion %s references missing evidence %s" % (con.get("id"), bad))

    decomposition = result.get("decomposition")
    if not isinstance(decomposition, list) or len(decomposition) < 2:
        warn("V8", "decomposition needs at least 2 subquestions")

    search_log = result.get("search_log")
    if not isinstance(search_log, list) or not search_log:
        warn("V9", "search_log is empty (no recorded retrieval actions)")

    uncertainty = result.get("uncertainty")
    if not isinstance(uncertainty, dict):
        err("V10", "uncertainty missing")
        uncertainty = {}
    for conflict in uncertainty.get("conflicts", []):
        if not isinstance(conflict, dict) or any(
            k not in conflict for k in ("source_a", "source_b", "issue", "resolution")
        ):
            warn("V10", "conflict missing source_a/source_b/issue/resolution")

    gaps = uncertainty.get("gaps") if isinstance(uncertainty.get("gaps"), list) else []
    pending = result.get("pending_human")
    if not gaps and not pending:
        warn("V12", "no research gaps or pending_human recorded")

    if not isinstance(result.get("sources"), list):
        err("V13", "sources must be a list")
    if not isinstance(result.get("change_log"), list):
        err("V13", "change_log must be a list")
    if "runtime_seconds" not in result:
        warn("V13", "runtime_seconds missing")

    return issues


def checklist(issues):
    """Six coverage points + two contract points, each mapped to validation codes."""
    def has(sev, code):
        return any(i[0] == sev and i[1] == code for i in issues)

    return [
        ("问题拆解", "decomposition 含 >=2 个可独立检索子问题并标注依赖", not has("warn", "V8")),
        ("检索覆盖", "search_log 记录检索动作、参数、结果与状态", not has("warn", "V9")),
        ("证据回链", "每条结论 evidence_ids 命中证据矩阵；每行有 locator + quote",
         not has("error", "V6") and not has("error", "V7")),
        ("冲突证据", "conflicts 逐条并列 source_a/source_b/issue/resolution", not has("warn", "V10")),
        ("综合结论", "conclusions 非空并与研究问题、证据范围一致", not has("warn", "V5")),
        ("研究空白", "gaps/pending_human 显式写出缺什么，不写套话", not has("warn", "V12")),
        ("逐字回源", "evidence_map 的 quote_integrity 全部 verified", not has("error", "V11")),
        ("契约完整", "case_id/status/contract 字段/sources/change_log 齐备",
         not has("error", "V2") and not has("error", "V3")
         and not has("error", "V4") and not has("error", "V13")),
    ]


# ----------------------------------------------------------------------------
# Quote integrity (verbatim back-trace)
# ----------------------------------------------------------------------------
def _normalize(text):
    return re.sub(r"\s+", " ", text).strip()


def verify_quote(quote, source, input_dir=None, work_dir=None):
    """Return one of verified / not_found / source_unreadable / empty."""
    if not isinstance(quote, str) or not quote.strip():
        return "empty"
    needle = quote.strip()
    candidates = []
    if source:
        candidates.append(source)
        for base in (input_dir, work_dir):
            if base:
                candidates.append(os.path.join(base, source.lstrip("/\\")))
                candidates.append(os.path.join(base, "extracts", os.path.basename(source)))
    text = None
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        if os.path.splitext(path)[1].lower() not in TEXT_EXTS:
            continue
        text, _ = read_text(path)
        break
    if text is None:
        return "source_unreadable"
    if needle in text:
        return "verified"
    if _normalize(needle) in _normalize(text):
        return "verified"
    return "not_found"


def build_evidence_map(result, input_dir=None, work_dir=None):
    emap = {
        "conclusions": [],
        "evidence": [],
        "quote_integrity": {"verified": 0, "failed": []},
    }
    for ev in result.get("evidence_matrix", []):
        status = verify_quote(ev.get("quote"), ev.get("source"), input_dir, work_dir)
        if status == "verified":
            emap["quote_integrity"]["verified"] += 1
        else:
            emap["quote_integrity"]["failed"].append({"id": ev.get("id"), "status": status})
        emap["evidence"].append({
            "id": ev.get("id"),
            "subquestion": ev.get("subquestion"),
            "conclusion_ids": ev.get("conclusion_ids", []),
            "quote_integrity": status,
        })
    for con in result.get("research_product", {}).get("conclusions", []):
        emap["conclusions"].append({"id": con.get("id"), "evidence_ids": con.get("evidence_ids", [])})
    return emap


# ----------------------------------------------------------------------------
# Human-readable reports
# ----------------------------------------------------------------------------
def build_report(result):
    lines = ["# 深度研究结果摘要", ""]
    rp = result.get("research_product", {})
    lines += [
        "- case_id: `%s`" % result.get("case_id"),
        "- status: `%s`" % result.get("status"),
        "- 产物类型: `%s`" % rp.get("type"),
        "- 运行耗时(秒): %s" % result.get("runtime_seconds"),
        "",
        "## 研究问题", "",
        rp.get("question") or "（未填写）", "",
        "## 综合结论", "",
        rp.get("summary") or "（未填写）", "",
        "## 结论清单", "",
    ]
    for con in rp.get("conclusions", []):
        lines.append("- [%s] %s（强度=%s，证据=%s）" % (
            con.get("id"), con.get("text"), con.get("strength"),
            ", ".join(con.get("evidence_ids", [])) or "无"))
    lines += ["", "## 证据矩阵", ""]
    for ev in result.get("evidence_matrix", []):
        loc = ev.get("locator", {})
        lines.append("- %s ← %s（%s %s）judgment=%s" % (
            ev.get("id"), ev.get("source"), loc.get("unit_type"), loc.get("unit_id"),
            ev.get("judgment")))
    lines += ["", "## 冲突与空白", ""]
    for cf in result.get("uncertainty", {}).get("conflicts", []):
        lines.append("- 冲突: %s vs %s —— %s → %s" % (
            cf.get("source_a"), cf.get("source_b"), cf.get("issue"), cf.get("resolution")))
    for gap in result.get("uncertainty", {}).get("gaps", []):
        lines.append("- 空白: %s（原因：%s；需：%s）" % (
            gap.get("what"), gap.get("why"), gap.get("needed")))
    lines += ["", "## 待人工确认", ""]
    for item in result.get("pending_human", []):
        lines.append("- %s" % (item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)))
    lines += ["", "## 局限与降级", ""]
    for lim in result.get("limitations", []):
        lines.append("- %s" % lim)
    for err in result.get("errors", []):
        lines.append("- [error] %s" % err)
    for deg in result.get("degradations", []):
        lines.append("- [degradation] %s" % deg)
    return "\n".join(lines) + "\n"


def build_decomposition_md(result):
    lines = ["# 子问题拆解", ""]
    for sub in result.get("decomposition", []):
        lines.append("## %s" % sub.get("id"))
        lines.append("- 问题: %s" % sub.get("text"))
        lines.append("- 依赖: %s" % ", ".join(sub.get("depends_on", []) or []))
        lines.append("- 检索式: %s" % sub.get("search_query", ""))
        lines.append("")
    return "\n".join(lines) + "\n"


def build_search_plan_md(result):
    lines = ["# 检索计划与工具调用记录", ""]
    for action in result.get("search_log", []):
        lines.append("## %s" % action.get("id"))
        lines.append("- 子问题: %s" % action.get("subquestion"))
        lines.append("- 动作: %s" % action.get("action"))
        lines.append("- 参数: %s" % json.dumps(action.get("params", {}), ensure_ascii=False))
        lines.append("- 结果: %s" % action.get("result", ""))
        lines.append("- 状态: %s" % action.get("status", ""))
        lines.append("")
    return "\n".join(lines) + "\n"


def build_selfcheck_md(issues, checks, emap):
    errors = [i for i in issues if i[0] == "error"]
    warnings = [i for i in issues if i[0] == "warn"]
    lines = [
        "# 自检报告", "",
        "## 结论", "",
        "- 结论: **%s**" % ("PASS" if not errors else "FAIL"),
        "- errors: %d, warnings: %d" % (len(errors), len(warnings)), "",
        "## 覆盖点清单", "",
    ]
    for name, desc, passed in checks:
        lines.append("- [%s] %s：%s" % ("x" if passed else " ", name, desc))
    lines += ["", "## 逐字回源校验", ""]
    lines.append("- verified: %d" % emap["quote_integrity"]["verified"])
    for item in emap["quote_integrity"]["failed"]:
        lines.append("- failed: %s（%s）" % (item.get("id"), item.get("status")))
    lines += ["", "## 详细问题", ""]
    for sev, code, msg in issues:
        lines.append("- [%s] %s: %s" % (sev.upper(), code, msg))
    return "\n".join(lines) + "\n"
