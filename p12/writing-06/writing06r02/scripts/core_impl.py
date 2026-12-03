#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared implementation for the de-hedging revision skill (pure standard library).

Responsibilities:
  - discover inputs and materials (BOM / encoding tolerant)
  - resolve case id and echo the output_contract keys verbatim
  - bootstrap an early partial result skeleton (first-3-minutes rule)
  - validate evidence records (locator + verbatim quotes)
  - check consistency / protect-list / honesty
  - merge reports back into result.json
  - run a minimal fixture self-check (exit code 0 = pass)

No third-party imports. Deterministic: repeated runs on the same input produce
the same structure (only timestamps change).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time

MAX_FILE_CHARS = 2_000_000

STATUSES = ("complete", "partial", "insufficient_evidence", "input_error", "failed")

ALLOWED_CLASSIFICATIONS = (
    "removed_unfounded_doubt",
    "removed_overclaim_denial",
    "removed_empty_concession",
    "strengthened",
    "kept_qualification",
    "no_change",
)

# Words that hint an edit may touch a necessary scientific boundary. Used only
# to raise a manual-review warning; the skill never auto-deletes on this basis.
PROTECT_HINTS = (
    "非随机", "non-random", "nonrandom", "阴性", "negative", "null", "无显著",
    "无差异", "no difference", "no significant", "限制", "limitation", "样本量",
    "sample size", "混杂", "confound", "亚组", "subgroup",
)

DEFAULT_CONTRACT = {
    "result": {"type": "object", "fields": ["text", "revision_notes"]},
    "evidence": {"type": "array"},
    "uncertainties": {"type": "array"},
}

FIXED_TOP_KEYS = ("sources", "uncertainties", "pending_human", "change_log", "errors", "degradations")


def ts():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def load_text(path, max_chars=MAX_FILE_CHARS):
    """Return (text, status); status in {ok, missing, too_large, unreadable, undecodable}."""
    if not path or not os.path.isfile(path):
        return None, "missing"
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, "unreadable"
    if size > max_chars:
        return None, "too_large"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), "ok"
        except (UnicodeDecodeError, UnicodeError, LookupError):
            continue
    return None, "undecodable"


def load_json(path, default=None):
    if default is None:
        default = {}
    text, status = load_text(path)
    if status != "ok" or not text:
        return default
    for candidate in (text, text.lstrip("\ufeff").strip()):
        try:
            return json.loads(candidate)
        except (ValueError, TypeError):
            continue
    return default


def write_json(path, obj):
    path = os.path.abspath(path)
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def discover_input(input_dir):
    """Scan without assuming fixed file names or keys."""
    found = {"case": None, "task": None, "materials": []}
    if not input_dir or not os.path.isdir(input_dir):
        return found
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for name in files:
            low = name.lower()
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            if low == "case.json":
                found["case"] = {"path": full, "rel": rel, "name": name}
            elif low in ("task.md", "task.txt"):
                found["task"] = {"path": full, "rel": rel, "name": name}
            elif low.endswith((".md", ".txt", ".json", ".csv", ".tsv", ".pdf")):
                found["materials"].append({"path": full, "rel": rel, "name": name})
    return found


def resolve_case_id(case_json, case_entry):
    for key in ("id", "case_id", "caseId"):
        val = case_json.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, (int, float)):
            return str(val)
    if case_entry and case_entry.get("name"):
        return case_entry["name"]
    return "unknown"


def default_for(spec):
    if isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        if "array" in t or "list" in t:
            return []
        if "string" in t or "text" in t:
            return ""
        if "object" in t or "map" in t or "json" in t:
            return {}
        if "number" in t or "int" in t or "float" in t:
            return None
    return None


def resolve_contract(case_json):
    oc = case_json.get("output_contract")
    if isinstance(oc, dict):
        return dict(oc)
    if isinstance(oc, list):  # tolerate [{"key": ..., "type": ...}, ...]
        out = {}
        for item in oc:
            if isinstance(item, dict) and item.get("key"):
                out[item["key"]] = item
        return out
    return dict(DEFAULT_CONTRACT)


def bootstrap_result(input_dir, output_dir, work_dir):
    """First-3-minutes skeleton: a valid partial result no matter what is present."""
    started = ts()
    errors = []
    degradations = []
    discovered = discover_input(input_dir)

    case_path = discovered["case"]["path"] if discovered["case"] else None
    case_json = load_json(case_path, {}) if case_path else {}
    case_id = resolve_case_id(case_json, discovered["case"])
    contract = resolve_contract(case_json)

    result = {"case_id": case_id}
    for key, spec in contract.items():
        result[key] = default_for(spec)

    # Ensure the mandated deliverable shape regardless of contract quirks.
    if not isinstance(result.get("result"), dict):
        prev = result.get("result")
        result["result"] = {"text": "" if prev is None else str(prev)}
    result.setdefault("result", {})
    result["result"].setdefault("text", "")
    result["result"].setdefault("revision_notes", "")
    result.setdefault("evidence", [])
    result.setdefault("uncertainties", [])
    for key in FIXED_TOP_KEYS:
        result.setdefault(key, [])

    if case_path is None:
        errors.append("no case.json found under %s" % input_dir)
    if not discovered["materials"]:
        errors.append("no material files found under %s" % input_dir)
    if errors:
        result["status"] = "insufficient_evidence"
    else:
        result["status"] = "partial"

    if isinstance(result.get("change_log"), list):
        result["change_log"].append({
            "ts": started, "step": "init",
            "note": "bootstrap skeleton; %d material(s), case=%s" % (len(discovered["materials"]), case_id),
        })
    result["errors"] = errors
    result["degradations"] = degradations
    result["runtime"] = {"started": started}

    # Material index (verbatim-quote store, filled incrementally by the agent).
    index = {
        "case_id": case_id,
        "materials": [],
        "claims": [],
        "protect_list": [],
        "conflicts": [],
        "gaps": [],
    }
    for m in discovered["materials"]:
        text, status = load_text(m["path"])
        index["materials"].append({
            "name": m["name"], "rel": m["rel"], "status": status,
            "chars": len(text) if text else 0,
        })
        if status != "ok":
            degradations.append("material %s unreadable: %s" % (m["name"], status))

    if case_path is not None:
        _, cstat = load_text(case_path)
        if cstat != "ok":
            degradations.append("case.json unreadable: %s" % cstat)

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(output_dir, "result.json"), result)
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case_id,
        "contract": contract,
        "discovered": {k: (v["rel"] if v else None) for k, v in discovered.items() if k != "materials"},
        "material_count": len(discovered["materials"]),
    })
    return result


def validate_evidence(result_path, index_path, work_dir):
    """Every evidence item must be traceable (locator + verbatim quotes)."""
    result = load_json(result_path, {})
    index = load_json(index_path, {})
    evidence = result.get("evidence") or []
    issues = []
    warnings = []

    if not isinstance(evidence, list):
        return {"ok": False, "issues": ["evidence is not a list"], "warnings": [],
                "evidence_count": 0, "dangling_markers": []}

    seen = set()
    for i, item in enumerate(evidence):
        if not isinstance(item, dict):
            issues.append("evidence[%d] is not an object" % i)
            continue
        cid = item.get("change_id")
        if not cid:
            issues.append("evidence[%d] missing change_id" % i)
        elif cid in seen:
            issues.append("duplicate change_id %s" % cid)
        else:
            seen.add(cid)
        cls = item.get("classification")
        if cls not in ALLOWED_CLASSIFICATIONS:
            issues.append("evidence[%s] bad classification %r" % (cid, cls))
        if not (item.get("locator") or "").strip():
            issues.append("evidence[%s] missing locator" % cid)
        if not (item.get("original_quote") or "").strip():
            issues.append("evidence[%s] missing original_quote" % cid)
        if "revised" not in item:
            issues.append("evidence[%s] missing revised" % cid)
        if not ((item.get("basis_quote") or "").strip() or (item.get("basis_locator") or "").strip()):
            issues.append("evidence[%s] missing material basis" % cid)
        if isinstance(cls, str) and cls.startswith("removed_"):
            blob = (item.get("original_quote") or "").lower()
            for hint in PROTECT_HINTS:
                if hint.lower() in blob:
                    warnings.append(
                        "evidence[%s] removed text contains protect-hint %r; manual review" % (cid, hint))
                    break

    res_obj = result.get("result")
    text = (res_obj.get("text") or "") if isinstance(res_obj, dict) else ""
    markers = set(re.findall(r"\[S:([^\]]+)\]", text or ""))
    claim_ids = {c.get("claim_id") for c in (index.get("claims") or []) if isinstance(c, dict)}
    dangling = sorted(markers - claim_ids)
    for mid in dangling:
        warnings.append("dangling [S:%s] not defined in index claims" % mid)

    return {"ok": not issues, "issues": issues, "warnings": warnings,
            "evidence_count": len(evidence), "dangling_markers": dangling}


def check_consistency(result_path, index_path, work_dir):
    result = load_json(result_path, {})
    issues = []
    warnings = []

    for key in ("case_id", "result", "evidence", "status"):
        if key not in result:
            issues.append("missing top-level key %s" % key)

    if result.get("status") not in STATUSES:
        issues.append("invalid status %r" % result.get("status"))

    res_obj = result.get("result")
    if not isinstance(res_obj, dict) or not (res_obj.get("text") or "").strip():
        if result.get("status") == "complete":
            issues.append("status=complete but result.text is empty")

    for key in FIXED_TOP_KEYS:
        if key not in result:
            warnings.append("missing recommended top-level key %s" % key)

    if not result.get("change_log"):
        warnings.append("empty change_log")

    text = (res_obj.get("text") or "") if isinstance(res_obj, dict) else ""
    pending = set(re.findall(r"\[(待确认|缺失|冲突待确认|无法解析|待核)[^\]]*\]", text or ""))
    if pending and not result.get("uncertainties"):
        warnings.append("text has pending markers but uncertainties is empty")

    for item in (result.get("evidence") or []):
        if not isinstance(item, dict):
            continue
        if (item.get("classification") or "").startswith("removed_"):
            blob = (item.get("original_quote") or "").lower()
            for hint in PROTECT_HINTS:
                if hint.lower() in blob:
                    warnings.append("evidence[%s] may touch protected boundary; verify" % item.get("change_id"))
                    break

    return {"ok": not issues, "issues": issues, "warnings": warnings,
            "status": result.get("status")}


def merge_reports(result_path, work_dir):
    """Fold evidence/check reports back into result.json; promote status only when clean."""
    result = load_json(result_path, {})
    evidence = load_json(os.path.join(work_dir, "evidence_report.json"), {})
    check = load_json(os.path.join(work_dir, "check_report.json"), {})

    result.setdefault("sources", [])
    result.setdefault("uncertainties", [])
    result.setdefault("pending_human", [])

    for item in (evidence.get("issues") or []):
        entry = {"type": "evidence_gap", "detail": item}
        if entry not in result["uncertainties"]:
            result["uncertainties"].append(entry)
    for item in (check.get("warnings") or []):
        entry = {"type": "review", "detail": item}
        if entry not in result["uncertainties"]:
            result["uncertainties"].append(entry)

    ev_ok = not (evidence.get("issues") or [])
    chk_ok = not (check.get("issues") or [])
    res_obj = result.get("result")
    has_text = bool((res_obj.get("text") or "").strip()) if isinstance(res_obj, dict) else False
    if ev_ok and chk_ok and has_text and result.get("status") == "partial":
        result["status"] = "complete"

    if isinstance(result.get("change_log"), list):
        result["change_log"].append({
            "ts": ts(), "step": "merge",
            "note": "merged reports; status=%s" % result.get("status"),
        })

    write_json(result_path, result)
    return result


def selfcheck():
    """Minimal fixture exercising the whole pipeline; deterministic except for timestamps."""
    tmp = tempfile.mkdtemp(prefix="dehedge_selfcheck_")
    report = {"checks": []}

    def ok(name, cond):
        report["checks"].append({"name": name, "ok": bool(cond)})

    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(os.path.join(inp, "materials"))
        write_json(os.path.join(inp, "case.json"), {
            "id": "C01",
            "output_contract": {
                "result": {"type": "object", "fields": ["text"]},
                "evidence": {"type": "array"},
                "uncertainties": {"type": "array"},
            },
        })
        with open(os.path.join(inp, "materials", "draft.md"), "w", encoding="utf-8") as fh:
            fh.write("# Draft\n\nThis finding may apply to all cases, but we cannot conclude that.\n")
        with open(os.path.join(inp, "materials", "record.md"), "w", encoding="utf-8") as fh:
            fh.write("non-random design; n=120; no significant difference in subgroup.\n")

        r = bootstrap_result(inp, out, work)
        ok("bootstrap partial", r.get("status") == "partial")
        ok("case id echoed", load_json(os.path.join(out, "result.json"), {}).get("case_id") == "C01")

        r2 = load_json(os.path.join(out, "result.json"), {})
        r2["result"]["text"] = "The finding was observed in n=120 (non-random design)."
        r2["evidence"] = [{
            "change_id": "C01",
            "classification": "removed_overclaim_denial",
            "locator": "draft.md#para1",
            "original_quote": "may apply to all cases, but we cannot conclude that",
            "revised": "was observed in n=120",
            "basis_quote": "non-random design; n=120",
            "basis_locator": "record.md#L1",
            "rationale": "overclaim-then-deny removed, scope stated once",
        }]
        r2["status"] = "partial"
        r2["change_log"] = [{"ts": ts(), "step": "init", "note": "x"}]
        write_json(os.path.join(out, "result.json"), r2)
        write_json(os.path.join(work, "material_index.json"), {
            "claims": [{"claim_id": "S1", "locator": "record.md#L1", "quote": "n=120"}],
            "protect_list": [],
        })

        ev = validate_evidence(os.path.join(out, "result.json"), os.path.join(work, "material_index.json"), work)
        chk = check_consistency(os.path.join(out, "result.json"), os.path.join(work, "material_index.json"), work)
        write_json(os.path.join(work, "evidence_report.json"), ev)
        write_json(os.path.join(work, "check_report.json"), chk)
        merged = merge_reports(os.path.join(out, "result.json"), work)

        ok("evidence pass", ev.get("ok") is True)
        ok("check pass", chk.get("ok") is True)
        ok("merge promotes complete", merged.get("status") == "complete")

        empty_in = os.path.join(tmp, "empty")
        os.makedirs(empty_in)
        re2 = bootstrap_result(empty_in, os.path.join(tmp, "o2"), os.path.join(tmp, "w2"))
        ok("empty input honest", re2.get("status") == "insufficient_evidence")

        bad_in = os.path.join(tmp, "bad")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        re3 = bootstrap_result(bad_in, os.path.join(tmp, "o3"), os.path.join(tmp, "w3"))
        ok("bad json no crash", re3.get("status") in STATUSES)

        report["ok"] = all(c["ok"] for c in report["checks"])
    except Exception as exc:  # noqa: BLE001
        report["ok"] = False
        report["error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return report
