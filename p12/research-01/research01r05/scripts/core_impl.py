#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — standard-library helpers for the deep-research runtime.

This module is the output-contract-completeness backbone:
  * robust input discovery with encoding fallback and a size limit,
  * recursive output_contract extraction and leaf-path enumeration,
  * echo_contract(), which reproduces every contract field with a typed
    default (null / [] / {}), never renaming or dropping unknown keys,
  * ensure_contract_alignment(), which re-aligns any result with the contract
    while preserving filled content,
  * deterministic deep-merge with changed-path tracking (change_log),
  * evidence-map assembly with verbatim quote re-sourcing,
  * contract-compliance validation consumed by `selfcheck`.

Nothing here prints to stdout or exits the process; main.py owns the CLI.
"""

import copy
import json
import os
import re
import shutil
import subprocess
import time

# ---------------------------------------------------------------- constants

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
VALID_STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

CONTRACT_KEYS = (
    "output_contract", "output_schema", "result_schema",
    "outputContract", "output-contract",
)
CASE_ID_KEYS = ("case_id", "caseId", "id", "armiId")

TEXT_EXTS = {
    ".md", ".txt", ".csv", ".json", ".jsonl", ".xml", ".html", ".htm",
    ".tex", ".bib", ".yaml", ".yml", ".rst", ".tsv",
}
BINARY_EXTS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
    ".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls",
}
MAX_TEXT_BYTES = 2 * 1024 * 1024
_WS_RE = re.compile(r"\s+")
_MISSING = object()

DEFAULT_CONTRACT = {
    "research_product": {
        "type": "synthesis",
        "question": "",
        "summary": "",
        "conclusions": [],
    },
    "evidence_matrix": [],
    "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
}

META_KEYS = (
    "sources", "change_log", "errors", "degradations",
    "limitations", "pending_human", "runtime_seconds",
)


# ---------------------------------------------------------------- time / fs

def epoch_now():
    return time.time()


def iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def ensure_dir(path):
    if path and not os.path.isdir(path):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass
    return path


def read_text(path):
    """Return (decoded_text_or_None, degradation_note_or_None)."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        return None, "cannot read %s: %s" % (path, exc)
    if len(data) > MAX_TEXT_BYTES:
        data = data[:MAX_TEXT_BYTES]
        note = "truncated >2MB: %s" % path
    else:
        note = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = data.decode(enc)
            return text, note
        except (UnicodeDecodeError, ValueError):
            continue
    return data.decode("latin-1", errors="replace"), "undecodable, latin-1 replace: %s" % path


def load_json(path):
    """Return (obj_or_None, errors, degradations)."""
    errors, degradations = [], []
    if not path or not os.path.isfile(path):
        return None, ["missing file: %s" % path], degradations
    text, deg = read_text(path)
    if deg:
        degradations.append(deg)
    if text is None:
        return None, ["cannot read %s" % path], degradations
    try:
        return json.loads(text), errors, degradations
    except ValueError as exc:
        errors.append("bad JSON %s: %s" % (path, exc))
        return None, errors, degradations


def write_json(path, obj):
    try:
        ensure_dir(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return []
    except OSError as exc:
        return ["write failed %s: %s" % (path, exc)]


def write_text(path, text):
    try:
        ensure_dir(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return []
    except OSError as exc:
        return ["write failed %s: %s" % (path, exc)]


def load_run_state(path):
    obj, _e, _d = load_json(path)
    return obj if isinstance(obj, dict) else None


# ---------------------------------------------------------------- discovery

def discover_input(input_dir):
    inv = {
        "exists": False, "total_files": 0,
        "case_json": None, "task_md": None,
        "materials": [], "text_files": [], "binary_files": [], "dirs": [],
    }
    if not os.path.isdir(input_dir):
        return inv
    inv["exists"] = True
    files = []
    for root, dirs, names in os.walk(input_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        inv["dirs"].append(os.path.relpath(root, input_dir).replace("\\", "/"))
        for n in sorted(names):
            p = os.path.join(root, n)
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            files.append((rel, p))
    inv["total_files"] = len(files)
    case_candidates = []
    for rel, p in files:
        base = os.path.basename(rel).lower()
        ext = os.path.splitext(base)[1]
        if base == "case.json":
            if inv["case_json"] is None:
                inv["case_json"] = rel
        elif base == "task.md":
            if inv["task_md"] is None:
                inv["task_md"] = rel
        else:
            if ext in TEXT_EXTS:
                inv["text_files"].append(rel)
            elif ext in BINARY_EXTS:
                inv["binary_files"].append(rel)
            inv["materials"].append(rel)
        if base.endswith(".json") and "case" in base and base != "case.json":
            case_candidates.append(rel)
    if inv["case_json"] is None and case_candidates:
        inv["case_json"] = sorted(case_candidates)[0]
    return inv


# ---------------------------------------------------------------- contract

def extract_case_id(case_obj):
    if not isinstance(case_obj, dict):
        return ""
    for key in CASE_ID_KEYS:
        v = case_obj.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(v)
    return ""


def build_contract(case_obj):
    """Return (contract_dict, source_key_or_None)."""
    if isinstance(case_obj, dict):
        for key in CONTRACT_KEYS:
            v = case_obj.get(key)
            if isinstance(v, dict):
                return copy.deepcopy(v), key
            if isinstance(v, list):
                # A list contract is rare; preserve its items under a
                # deterministic "items" wrapper so nothing is lost.
                return {"items": copy.deepcopy(v)}, key
    return copy.deepcopy(DEFAULT_CONTRACT), None


def echo_contract(contract):
    """Reproduce the contract structure with typed defaults: dict -> recurse,
    list -> [], scalar -> null. Unknown keys are kept verbatim."""
    if isinstance(contract, dict):
        return {k: echo_contract(v) for k, v in contract.items()}
    if isinstance(contract, list):
        return []
    return None


def contract_leaves(contract):
    """Return a deterministic list of (path, kind) for every structural leaf.
    kind is one of dict | list | scalar."""
    out = []

    def walk(node, prefix):
        if isinstance(node, dict):
            if not node:
                out.append((prefix, "dict"))
                return
            for k in sorted(node.keys()):
                p = k if not prefix else prefix + "." + k
                walk(node[k], p)
        elif isinstance(node, list):
            out.append((prefix, "list"))
        else:
            out.append((prefix, "scalar"))

    walk(contract, "")
    return out


def _get_path(obj, path):
    cur = obj
    for part in path.split("."):
        if part == "":
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_filled(value):
    if value is _MISSING or value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def check_contract_compliance(result, contract):
    """Return (ok, missing_paths, type_mismatches, leaf_report)."""
    missing, mismatches = [], []
    leaves = contract_leaves(contract)
    for path, kind in leaves:
        node = _get_path(result, path)
        if node is _MISSING:
            missing.append(path)
            continue
        if kind == "dict" and not isinstance(node, dict):
            mismatches.append((path, "expected dict, got %s" % type(node).__name__))
        elif kind == "list" and not isinstance(node, list):
            mismatches.append((path, "expected list, got %s" % type(node).__name__))
        elif kind == "scalar" and isinstance(node, (dict, list)):
            mismatches.append((path, "expected scalar, got %s" % type(node).__name__))
    report = []
    for path, kind in leaves:
        val = _get_path(result, path)
        report.append({
            "path": path, "kind": kind,
            "filled": _is_filled(val),
            "type": type(val).__name__ if val is not _MISSING else "missing",
        })
    return (not missing and not mismatches), missing, mismatches, report


# ---------------------------------------------------------------- merge / align

def deep_merge(base, payload):
    """Merge payload into base. Dicts merge recursively; lists and scalars are
    replaced by the payload value (None clears)."""
    if isinstance(base, dict) and isinstance(payload, dict):
        out = copy.deepcopy(base)
        for k, v in payload.items():
            if k in out and isinstance(out[k], dict) and isinstance(v, dict):
                out[k] = deep_merge(out[k], v)
            else:
                out[k] = copy.deepcopy(v)
        return out
    return copy.deepcopy(payload)


def changed_paths(before, after):
    paths = set()

    def walk(a, b, prefix):
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b)):
                p = k if not prefix else prefix + "." + k
                if k not in a or k not in b:
                    paths.add(p)
                else:
                    walk(a[k], b[k], p)
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                paths.add(prefix if prefix else "<root>")
                return
            for i, (x, y) in enumerate(zip(a, b)):
                p = (prefix + "[" + str(i) + "]") if prefix else "[" + str(i) + "]"
                walk(x, y, p)
        else:
            if a != b:
                paths.add(prefix if prefix else "<root>")

    walk(before, after, "")
    return sorted(paths)


def ensure_meta(result):
    """Guarantee the standard meta fields without clobbering contract data."""
    if not isinstance(result, dict):
        result = {}
    result.setdefault("case_id", "")
    if result.get("status") not in VALID_STATUSES:
        result["status"] = STATUS_PARTIAL
    result.setdefault("sources", [])
    if not isinstance(result.get("uncertainty"), dict):
        result["uncertainty"] = {"conflicts": [], "biases": [], "gaps": [], "undetermined": []}
    else:
        for k in ("conflicts", "biases", "gaps", "undetermined"):
            result["uncertainty"].setdefault(k, [])
    result.setdefault("change_log", [])
    result.setdefault("errors", [])
    result.setdefault("degradations", [])
    result.setdefault("limitations", [])
    result.setdefault("pending_human", [])
    result.setdefault("runtime_seconds", 0)
    return result


def new_skeleton(case_id, contract, note=""):
    result = echo_contract(contract)
    result["case_id"] = case_id or ""
    result["status"] = STATUS_PARTIAL
    result = ensure_meta(result)
    if note:
        result.setdefault("change_log", []).append({
            "ts": iso_now(), "action": "skeleton",
            "field_paths": ["<skeleton>"], "detail": note,
        })
    return result


def ensure_contract_alignment(result, contract, case_id):
    """Re-align result with the contract: missing leaves get typed defaults,
    filled content is preserved, unknown keys are never dropped."""
    if not isinstance(result, dict):
        result = {}
    out = deep_merge(echo_contract(contract), result)
    out["case_id"] = case_id or out.get("case_id", "")
    out = ensure_meta(out)
    return out


# ---------------------------------------------------------------- evidence

def _norm(s):
    if not isinstance(s, str):
        return ""
    return _WS_RE.sub(" ", s).strip()


def extract_source_text(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXTS:
        text, err = read_text(path)
        return text or "", err or ""
    if ext == ".pdf":
        exe = shutil.which("pdftotext")
        if not exe:
            return "", "pdftotext not available"
        try:
            cp = subprocess.run(
                [exe, "-layout", path, "-"],
                capture_output=True, text=True, timeout=30,
            )
        except Exception as exc:  # noqa: BLE001 - degrade, never crash
            return "", "pdftotext failed: %s" % exc
        if cp.returncode != 0:
            return cp.stdout or "", "pdftotext exit %s: %s" % (
                cp.returncode, (cp.stderr or "")[:200])
        return cp.stdout or "", ""
    return "", "no text extractor for %s" % ext


def verify_quote(source, quote, input_dir):
    """Return (status, note) where status is verified | unverified | unknown."""
    quote_norm = _norm(quote)
    if not quote_norm:
        return "unverified", "empty quote"
    if not source:
        return "unknown", "no source path"
    path = os.path.join(input_dir, source.replace("/", os.sep))
    if not os.path.isfile(path):
        return "unknown", "source not found: %s" % source
    text, err = extract_source_text(path)
    if err:
        return "unknown", err
    if not text:
        return "unknown", "empty extracted text"
    hay = _norm(text)
    return ("verified" if quote_norm in hay else "unverified",
            "quote %s in %s" % ("found" if quote_norm in hay else "not found", source))


def build_evidence_map(result, input_dir):
    em = result.get("evidence_matrix") if isinstance(result, dict) else []
    if not isinstance(em, list):
        em = []
    conclusion_index = {}
    source_index = {}
    rows = []
    for i, e in enumerate(em):
        if not isinstance(e, dict):
            continue
        eid = e.get("id") or ("E%d" % (i + 1))
        for cid in e.get("conclusion_ids") or []:
            conclusion_index.setdefault(str(cid), []).append(eid)
        src = e.get("source")
        if src:
            source_index.setdefault(str(src), []).append(eid)
        status, note = verify_quote(src, e.get("quote"), input_dir)
        rows.append({
            "id": eid, "status": status,
            "verified": status == "verified", "note": note,
        })
    summary = {"verified": 0, "unverified": 0, "unknown": 0, "failed": []}
    for r in rows:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
        if r["status"] == "unverified":
            summary["failed"].append(r["id"])
    return {
        "conclusion_index": conclusion_index,
        "source_index": source_index,
        "quote_integrity": {"summary": summary, "rows": rows},
    }


# ---------------------------------------------------------------- reports

def build_contract_report(result, contract):
    ok, missing, mismatches, leaves = check_contract_compliance(result, contract)
    return {
        "case_id": result.get("case_id", ""),
        "status": result.get("status"),
        "contract_leaf_count": len(leaves),
        "compliance": ok,
        "missing_paths": missing,
        "type_mismatches": mismatches,
        "leaves": leaves,
        "change_log_entries": len(result.get("change_log") or []),
    }


def _md_list(items):
    if not items:
        return "（无）\n"
    return "\n".join("- %s" % _norm(str(x)) for x in items) + "\n"


def build_report_md(result, report):
    lines = []
    lines.append("# 深度研究报告（输出契约完整版）")
    lines.append("")
    lines.append("- case_id: `%s`" % result.get("case_id", ""))
    lines.append("- status: `%s`" % result.get("status", ""))
    lines.append("- runtime_seconds: `%s`" % result.get("runtime_seconds", 0))
    lines.append("- 契约对齐: `%s`（叶子字段 %d 个）" % (
        "compliance" if report.get("compliance") else "NOT_COMPLIANT",
        report.get("contract_leaf_count", 0)))
    lines.append("")
    rp = result.get("research_product")
    lines.append("## 研究产物")
    if isinstance(rp, dict):
        lines.append("- type: `%s`" % rp.get("type"))
        lines.append("- question: %s" % _norm(rp.get("question")) or "（未给出）")
        lines.append("- summary: %s" % _norm(rp.get("summary")) or "（未给出）")
    else:
        lines.append("（无）")
    lines.append("")
    lines.append("## 结论")
    concl = (rp.get("conclusions") if isinstance(rp, dict) else None) or []
    if isinstance(concl, list) and concl:
        for c in concl:
            if isinstance(c, dict):
                lines.append("- %s: %s（strength=%s，evidence=%s）" % (
                    c.get("id"), _norm(c.get("text")) or "（空）",
                    c.get("strength"), ",".join(map(str, c.get("evidence_ids") or []))))
    else:
        lines.append("（无）")
    lines.append("")
    lines.append("## 证据矩阵（%d 行）" % len(result.get("evidence_matrix") or []))
    for e in (result.get("evidence_matrix") or []):
        if isinstance(e, dict):
            loc = e.get("locator")
            if isinstance(loc, dict):
                loc = "%s: %s" % (loc.get("unit_type"), loc.get("unit_id"))
            lines.append("- %s | %s | %s | judgment=%s" % (
                e.get("id"), e.get("source"), loc, e.get("judgment")))
    lines.append("")
    un = result.get("uncertainty") if isinstance(result.get("uncertainty"), dict) else {}
    lines.append("## 不确定性")
    lines.append("- conflicts:")
    lines.append(_md_list(un.get("conflicts")))
    lines.append("- gaps:")
    lines.append(_md_list(un.get("gaps")))
    lines.append("- undetermined:")
    lines.append(_md_list(un.get("undetermined")))
    lines.append("")
    lines.append("## 限制与待办")
    lines.append("- limitations:")
    lines.append(_md_list(result.get("limitations")))
    lines.append("- pending_human:")
    lines.append(_md_list(result.get("pending_human")))
    lines.append("- errors:")
    lines.append(_md_list(result.get("errors")))
    lines.append("- degradations:")
    lines.append(_md_list(result.get("degradations")))
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- checks

def _nested(obj, path):
    cur = obj
    for p in path:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def run_checks(result, contract):
    checks = []

    def add(cid, name, ok, detail=""):
        checks.append({"id": cid, "name": name, "pass": bool(ok), "detail": detail})

    add("V1", "result.json 可解析为对象", isinstance(result, dict))
    status = result.get("status") if isinstance(result, dict) else None
    add("V2", "status 合法", status in VALID_STATUSES, "status=%r" % status)
    add("V3", "case_id 字段存在", "case_id" in result, "case_id=%r" % result.get("case_id"))

    ok, missing, mismatches, leaves = check_contract_compliance(result, contract)
    add("V4", "output_contract 字段逐一对齐", ok,
        "leaves=%d missing=%s mismatch=%s" % (len(leaves), len(missing), len(mismatches)))

    concl = _nested(result, ["research_product", "conclusions"]) or []
    ev_ids = set()
    for e in (result.get("evidence_matrix") or []):
        if isinstance(e, dict) and e.get("id"):
            ev_ids.add(str(e["id"]))
    resolvable = True
    total = len(concl) if isinstance(concl, list) else 0
    if isinstance(concl, list):
        for c in concl:
            if not isinstance(c, dict):
                continue
            for eid in (c.get("evidence_ids") or []):
                if str(eid) not in ev_ids:
                    resolvable = False
    add("V5", "结论 evidence_ids 可解析", resolvable,
        "conclusions=%d evidence_ids=%d" % (total, len(ev_ids)))

    ev = result.get("evidence_matrix") or []
    ok_v6 = True
    failing = []
    for i, e in enumerate(ev):
        if not isinstance(e, dict):
            continue
        loc = e.get("locator")
        if isinstance(loc, dict):
            has_loc = bool(_norm(loc.get("unit_type")) and _norm(loc.get("unit_id")))
        elif isinstance(loc, str):
            has_loc = bool(_norm(loc))
        else:
            has_loc = False
        quote_ok = bool(_norm(e.get("quote")))
        if not (has_loc and quote_ok):
            ok_v6 = False
            failing.append(e.get("id") or ("E%d" % (i + 1)))
    add("V6", "证据矩阵 locator+quote 完整", ok_v6,
        "rows=%d failing=%s" % (len(ev), failing[:5]))

    un = result.get("uncertainty") if isinstance(result.get("uncertainty"), dict) else {}
    conflicts = un.get("conflicts") or []
    ok_v7 = isinstance(conflicts, list) and all(
        isinstance(c, dict) and all(k in c for k in ("source_a", "source_b", "issue", "resolution"))
        for c in conflicts)
    add("V7", "冲突证据结构化并列", ok_v7,
        "conflicts=%d" % (len(conflicts) if isinstance(conflicts, list) else -1))

    gaps = un.get("gaps") if isinstance(un, dict) else None
    pending = result.get("pending_human") or []
    has_gap_info = (isinstance(gaps, list) and len(gaps) > 0) or (isinstance(pending, list) and len(pending) > 0)
    detail8 = "gaps=%s pending=%s" % (
        len(gaps) if isinstance(gaps, list) else "-",
        len(pending) if isinstance(pending, list) else "-")
    ok_v8 = True
    if status in (STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR) and not has_gap_info:
        ok_v8 = False
        detail8 += "（status 非 ok 但未显式写明缺口）"
    add("V8", "研究空白已显式记录", ok_v8, detail8)

    cl = result.get("change_log") or []
    ok_v9 = isinstance(cl, list) and len(cl) > 0 and all(
        isinstance(x, dict) and x.get("ts") and x.get("action") for x in cl)
    add("V9", "change_log 完整可审计", ok_v9, "entries=%d" % len(cl))

    add("V10", "runtime_seconds 存在", isinstance(result.get("runtime_seconds"), (int, float)),
        str(result.get("runtime_seconds")))
    return checks


def build_selfcheck_md(checks, result):
    lines = ["# 自检报告（输出契约完整版）", ""]
    lines.append("- case_id: `%s`" % result.get("case_id", ""))
    lines.append("- status: `%s`" % result.get("status", ""))
    lines.append("")
    lines.append("| 编号 | 检查项 | 结果 | 说明 |")
    lines.append("|---|---|---|---|")
    for c in checks:
        lines.append("| %s | %s | %s | %s |" % (
            c["id"], c["name"],
            "PASS" if c["pass"] else "FAIL",
            _norm(c["detail"])))
    verdict = "PASS" if all(c["pass"] for c in checks) else "FAIL"
    lines.append("")
    lines.append("结论: %s" % verdict)
    lines.append("")
    return "\n".join(lines)
