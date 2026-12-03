#!/usr/bin/env python3
"""core_impl.py — deterministic runtime core for the deep-research evidence skill.

Standard library only. Imported by scripts/main.py and scripts/selftest.py.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
VALID_STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

MAX_FILE_BYTES = 2 * 1024 * 1024

TEXT_EXTS = {
    ".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html", ".htm",
    ".tex", ".bib", ".yaml", ".yml", ".rst", ".log",
}
PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
OFFICE_EXTS = {".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".odt", ".ods", ".odp"}

CASE_ID_KEYS = (
    "case_id", "caseId", "id", "armiId", "challenge_id", "challengeId",
    "taskId", "task_id",
)
CONTRACT_KEYS = (
    "output_contract", "output_schema", "result_schema", "outputContract",
    "outputSchema", "resultSchema", "result_contract",
)


def epoch_now():
    return time.time()


def iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
    return path


def detect_kind(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in PDF_EXTS:
        return "pdf"
    if ext in TEXT_EXTS:
        return "text"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in OFFICE_EXTS:
        return "office"
    return "other"


def read_text(path, max_bytes=MAX_FILE_BYTES):
    errors, degradations = [], []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            data = fh.read(max_bytes)
        if size > len(data):
            degradations.append("truncated to %d bytes: %s" % (max_bytes, path))
        for enc in ("utf-8-sig", "gb18030", "latin-1"):
            try:
                return data.decode(enc), errors, degradations
            except (UnicodeDecodeError, LookupError):
                continue
        text = data.decode("utf-8", errors="replace")
        degradations.append("decoded with replacement characters: %s" % path)
        return text, errors, degradations
    except OSError as exc:
        errors.append("read failed %s: %s" % (path, exc))
        return "", errors, degradations


def load_json(path):
    text, errors, degradations = read_text(path)
    if errors:
        return None, errors, degradations
    try:
        return json.loads(text), errors, degradations
    except (ValueError, TypeError) as exc:
        errors.append("bad json %s: %s" % (path, exc))
        return None, errors, degradations


def write_json(path, obj):
    errors = []
    try:
        ensure_dir(os.path.dirname(path))
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except OSError as exc:
        errors.append("write failed %s: %s" % (path, exc))
    return errors


def discover_input(input_dir):
    inv = {
        "input_dir": input_dir,
        "exists": os.path.isdir(input_dir),
        "total_files": 0,
        "case_json": None,
        "task_md": None,
        "files": [],
        "errors": [],
        "degradations": [],
    }
    if not inv["exists"]:
        inv["errors"].append("input dir does not exist: %s" % input_dir)
        return inv
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            try:
                st = os.stat(full)
            except OSError as exc:
                inv["errors"].append("stat failed %s: %s" % (full, exc))
                continue
            if not os.path.isfile(full):
                continue
            kind = detect_kind(name)
            inv["files"].append({
                "path": full, "rel": rel, "kind": kind,
                "bytes": st.st_size, "degraded": st.st_size > MAX_FILE_BYTES,
            })
            inv["total_files"] += 1
            base = name.lower()
            if base == "case.json" and inv["case_json"] is None:
                inv["case_json"] = full
            elif base == "task.md" and inv["task_md"] is None:
                inv["task_md"] = full
            if st.st_size > MAX_FILE_BYTES:
                inv["degradations"].append("oversized file %s (%d bytes)" % (rel, st.st_size))
    return inv


def extract_case_id(case_obj):
    if not isinstance(case_obj, dict):
        return ""
    for key in CASE_ID_KEYS:
        val = case_obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def build_contract(case_obj):
    if not isinstance(case_obj, dict):
        return {}
    for key in CONTRACT_KEYS:
        val = case_obj.get(key)
        if isinstance(val, dict) and val:
            return dict(val)
        if isinstance(val, list):
            out = {}
            for item in val:
                if isinstance(item, str):
                    out[item] = None
                elif isinstance(item, dict) and item.get("name"):
                    out[item["name"]] = item
            if out:
                return out
    return {}


def default_for_field(spec):
    if isinstance(spec, dict):
        t = (spec.get("type") or spec.get("kind") or "").lower()
        if t in ("array", "list", "sequence"):
            return []
        if t in ("object", "dict", "map"):
            return {}
        if t in ("string", "str", "text"):
            return ""
        if t in ("number", "integer", "float", "boolean", "bool"):
            return None
        if "properties" in spec:
            return {}
        if "items" in spec:
            return []
        return None
    if isinstance(spec, list):
        return []
    return None


def new_skeleton(case_id, contract, note=None):
    result = {}
    for key, spec in contract.items():
        result[key] = default_for_field(spec)
    result.update({
        "case_id": case_id,
        "status": STATUS_PARTIAL,
        "research_product": {
            "type": "synthesis", "question": "", "summary": "",
            "conclusions": [],
        },
        "evidence_matrix": [],
        "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
        "sources": [],
        "change_log": [],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime_seconds": 0,
    })
    if note:
        result["change_log"] = [{"ts": iso_now(), "action": "skeleton", "detail": note}]
    return result


def deep_merge(base, patch):
    if isinstance(base, dict) and isinstance(patch, dict):
        out = dict(base)
        for key, val in patch.items():
            if key in out and isinstance(out[key], dict) and isinstance(val, dict):
                out[key] = deep_merge(out[key], val)
            else:
                out[key] = copy.deepcopy(val)
        return out
    return copy.deepcopy(patch)


def normalize_text(text):
    if text is None:
        return ""
    text = str(text)
    text = (text.replace("\u00a0", " ")
            .replace("\u2019", "'").replace("\u2018", "'")
            .replace("\u201c", '"').replace("\u201d", '"')
            .replace("\u2013", "-").replace("\u2014", "-"))
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def quote_hash(quote):
    return "sha256:" + hashlib.sha256(normalize_text(quote).encode("utf-8")).hexdigest()[:16]


def verify_quote(quote, text):
    nq = normalize_text(quote)
    if not nq:
        return {
            "verified": False, "method": "normalized_substring_match",
            "matched_in": None, "match_offset": None, "note": "empty quote",
        }
    nt = normalize_text(text)
    idx = nt.find(nq)
    if idx >= 0:
        return {
            "verified": True, "method": "normalized_substring_match",
            "matched_in": None, "match_offset": idx, "note": "",
        }
    return {
        "verified": False, "method": "normalized_substring_match",
        "matched_in": None, "match_offset": None,
        "note": "quote not found in extracted text (whitespace-normalized)",
    }


def extracted_candidates(source, work_dir):
    rel = source.replace("\\", "/")
    safe = re.sub(r"[/\\]+", "__", rel)
    lower = safe.lower()
    if lower.endswith(".pdf"):
        safe = safe[:-4] + ".txt"
    elif lower.endswith((".docx", ".doc", ".pptx", ".xlsx", ".html", ".htm")):
        safe = safe + ".txt"
    cands = []
    if work_dir:
        cands.append(os.path.join(work_dir, "extracted", safe))
        cands.append(os.path.join(work_dir, "extracted", safe + ".txt"))
    return cands


def source_text_candidates(source, input_dir, work_dir):
    cands = []
    if source:
        if os.path.isabs(source) and os.path.isfile(source):
            cands.append(source)
        else:
            cands.append(os.path.join(input_dir, source))
    if work_dir:
        cands.extend(extracted_candidates(source, work_dir))
    return cands


def build_evidence_map(result, input_dir, work_dir=None):
    evidence = result.get("evidence_matrix") or []
    records = []
    conclusion_index = {}
    subquestion_index = {}
    source_index = {}
    verified_count = 0
    failed_ids = []

    for sq in result.get("subquestions") or []:
        if isinstance(sq, dict) and sq.get("id"):
            subquestion_index.setdefault(sq["id"], {
                "question": sq.get("question", ""),
                "dependencies": sq.get("dependencies", []),
                "parallel_group": sq.get("parallel_group"),
                "evidence_ids": [],
            })

    for row in evidence:
        if not isinstance(row, dict):
            continue
        eid = row.get("id") or ("E%d" % (len(records) + 1))
        source = row.get("source", "")
        quote = row.get("quote", "")
        locator = row.get("locator")
        if not isinstance(locator, dict):
            locator = {}
        text, matched_in = "", None
        for cand in source_text_candidates(source, input_dir, work_dir):
            if os.path.isfile(cand):
                t, _errs, _degs = read_text(cand)
                if t:
                    text, matched_in = t, cand
                    break
        vi = verify_quote(quote, text)
        vi["matched_in"] = matched_in
        if vi.get("verified"):
            verified_count += 1
        else:
            failed_ids.append(eid)
        locator.setdefault("quote_hash", quote_hash(quote))
        record = {
            "id": eid,
            "subquestion": row.get("subquestion", ""),
            "source": source,
            "locator": locator,
            "quote": quote,
            "claim": row.get("claim", ""),
            "judgment": row.get("judgment", "unspecified"),
            "conclusion_ids": row.get("conclusion_ids", []),
            "quote_integrity": vi,
        }
        records.append(record)

        sqid = row.get("subquestion")
        if sqid:
            subquestion_index.setdefault(sqid, {
                "question": "", "dependencies": [], "parallel_group": None,
                "evidence_ids": [],
            })
            subquestion_index[sqid]["evidence_ids"].append(eid)
        src_key = source or "(unknown)"
        source_index.setdefault(src_key, {
            "evidence_ids": [], "kind": detect_kind(src_key),
        })
        source_index[src_key]["evidence_ids"].append(eid)
        for cid in row.get("conclusion_ids") or []:
            conclusion_index.setdefault(cid, {"evidence_ids": []})
            conclusion_index[cid]["evidence_ids"].append(eid)

    for c in (result.get("research_product") or {}).get("conclusions") or []:
        cid = c.get("id")
        if not cid:
            continue
        entry = conclusion_index.setdefault(cid, {"evidence_ids": []})
        entry["text"] = c.get("text", "")
        entry["strength"] = c.get("strength", "inferred")

    return {
        "case_id": result.get("case_id", ""),
        "conclusion_index": conclusion_index,
        "subquestion_index": subquestion_index,
        "source_index": source_index,
        "evidence_records": records,
        "quote_integrity": {
            "verified": verified_count,
            "failed": len(failed_ids),
            "failed_ids": failed_ids,
            "total": len(records),
        },
    }


def apply_quote_degradation(result, emap):
    """Downgrade a conclusion whose evidence all failed verbatim verification."""
    failed = set(emap.get("quote_integrity", {}).get("failed_ids") or [])
    if not failed:
        return result, []
    verified_by_cid = {}
    for rec in emap.get("evidence_records") or []:
        for cid in rec.get("conclusion_ids") or []:
            verified_by_cid.setdefault(cid, False)
            verified_by_cid[cid] = verified_by_cid[cid] or bool(rec.get("quote_integrity", {}).get("verified"))
    notes = []
    for c in (result.get("research_product") or {}).get("conclusions") or []:
        cid = c.get("id")
        if not cid:
            continue
        evs = c.get("evidence_ids") or []
        all_failed = evs and not verified_by_cid.get(cid, False)
        if all_failed and c.get("strength") == "established":
            c["strength"] = "inferred"
            notes.append("C 结论 %s 证据无法逐字回源，强度由 established 降为 inferred" % cid)
    if notes:
        result.setdefault("change_log", []).append({
            "ts": iso_now(), "action": "quote-degradation", "detail": "; ".join(notes),
        })
    return result, notes


def build_report(result):
    lines = ["# 深度研究复核报告", ""]
    lines.append("- case_id: %s" % result.get("case_id", ""))
    lines.append("- status: %s" % result.get("status", ""))
    rp = result.get("research_product") or {}
    lines.append("- 产物类型: %s" % rp.get("type", ""))
    lines.append("")
    lines.append("## 研究问题")
    lines.append("")
    lines.append(str(rp.get("question", "")) or "（未填写）")
    lines.append("")
    lines.append("## 综合结论")
    lines.append("")
    lines.append(str(rp.get("summary", "")) or "（未填写）")
    lines.append("")
    lines.append("## 结论列表")
    lines.append("")
    for c in rp.get("conclusions") or []:
        lines.append("- **%s**（%s）: %s  [证据: %s]" % (
            c.get("id"), c.get("strength", ""), c.get("text", ""),
            ", ".join(c.get("evidence_ids") or [])))
    lines.append("")
    lines.append("## 证据矩阵")
    lines.append("")
    for row in result.get("evidence_matrix") or []:
        loc = row.get("locator") or {}
        lines.append("- **%s**（%s, %s %s）: %s → %s" % (
            row.get("id"), row.get("source", ""),
            loc.get("unit_type", ""), loc.get("unit_id", ""),
            (row.get("quote") or "")[:80], row.get("judgment", "")))
    lines.append("")
    lines.append("## 不确定性")
    lines.append("")
    uc = result.get("uncertainty") or {}
    lines.append("### 冲突")
    for item in uc.get("conflicts") or []:
        lines.append("- %s vs %s：%s（%s）" % (
            item.get("source_a", ""), item.get("source_b", ""),
            item.get("issue", ""), item.get("status", "")))
    lines.append("### 研究空白")
    for g in uc.get("gaps") or []:
        lines.append("- %s" % g)
    lines.append("### 待人工确认")
    for p in result.get("pending_human") or []:
        lines.append("- %s" % p)
    lines.append("")
    lines.append("## 限制")
    for lim in result.get("limitations") or []:
        lines.append("- %s" % lim)
    lines.append("")
    return "\n".join(lines) + "\n"


def run_selfcheck(result, contract, input_dir, work_dir):
    checks = []

    def add(cid, label, ok, detail=""):
        checks.append({"id": cid, "label": label, "ok": bool(ok), "detail": detail})

    add("V1", "result.json 可解析为 JSON 对象", isinstance(result, dict))
    add("V2", "case_id 字段存在", isinstance(result, dict) and "case_id" in result)
    status = result.get("status") if isinstance(result, dict) else None
    add("V3", "status 取值合法", status in VALID_STATUSES, "status=%s" % status)

    missing_contract = [k for k in contract if k not in result] if isinstance(result, dict) else list(contract)
    add("V4", "output_contract 字段全部回填", not missing_contract,
        "missing=%s" % (", ".join(missing_contract) or "无"))

    rp = result.get("research_product") if isinstance(result, dict) else None
    conclusions = (rp or {}).get("conclusions") or []
    add("V5", "research_product.conclusions 非空", len(conclusions) > 0,
        "count=%d" % len(conclusions))

    evidence = result.get("evidence_matrix") or []
    eids = {row.get("id") for row in evidence if isinstance(row, dict)}
    bad_concl = []
    for c in conclusions:
        evs = c.get("evidence_ids") or []
        if not evs or not all(e in eids for e in evs):
            bad_concl.append(c.get("id", "?"))
    add("V6", "每条结论 evidence_ids 命中证据矩阵", not bad_concl,
        "bad=%s" % (", ".join(bad_concl) or "无"))

    no_loc, no_quote = [], []
    for row in evidence:
        loc = row.get("locator") or {}
        if not (loc.get("unit_type") and loc.get("unit_id")):
            no_loc.append(row.get("id", "?"))
        if not (row.get("quote") or "").strip():
            no_quote.append(row.get("id", "?"))
    add("V7", "每条证据带 locator.unit_type + unit_id", not no_loc,
        "bad=%s" % (", ".join(no_loc) or "无"))
    add("V8", "每条证据带非空逐字 quote", not no_quote,
        "bad=%s" % (", ".join(no_quote) or "无"))

    emap = build_evidence_map(result, input_dir, work_dir)
    failed = emap.get("quote_integrity", {}).get("failed_ids") or []
    add("V9", "逐字回源校验全部 verified", not failed,
        "failed=%s" % (", ".join(failed) or "无"))

    conflicts = (result.get("uncertainty") or {}).get("conflicts") or []
    bad_conf = [i for i, item in enumerate(conflicts)
                if not (item.get("source_a") and item.get("source_b") and item.get("issue"))]
    add("V10", "冲突证据逐条并列 source_a/source_b/issue", not bad_conf,
        "bad_index=%s" % (bad_conf or "无"))

    uc = result.get("uncertainty") or {}
    gaps = uc.get("gaps") or []
    pending = result.get("pending_human") or []
    add("V11", "研究空白/待人工确认显式写出", bool(gaps) or bool(pending),
        "gaps=%d pending=%d" % (len(gaps), len(pending)))

    add("V12", "sources 与 change_log 字段存在",
        "sources" in result and "change_log" in result)

    decomp_ok = os.path.isfile(os.path.join(work_dir, "decomposition.md")) if work_dir else False
    plan_ok = os.path.isfile(os.path.join(work_dir, "search_plan.md")) if work_dir else False
    add("V13", "decomposition.md / search_plan.md 已生成", decomp_ok and plan_ok,
        "decomposition=%s search_plan=%s" % (decomp_ok, plan_ok))

    return {"checks": checks, "emap": emap,
            "passed": sum(1 for c in checks if c["ok"]), "total": len(checks)}


def format_selfcheck(report):
    lines = []
    for c in report["checks"]:
        mark = "PASS" if c["ok"] else "FAIL"
        detail = (" — " + c["detail"]) if c["detail"] else ""
        lines.append("[%s] %s %s%s" % (mark, c["id"], c["label"], detail))
    lines.append("")
    all_ok = report["passed"] == report["total"]
    lines.append("结论: %s" % ("PASS" if all_ok else "FAIL"))
    lines.append("通过 %d/%d 项" % (report["passed"], report["total"]))
    return "\n".join(lines) + "\n"
