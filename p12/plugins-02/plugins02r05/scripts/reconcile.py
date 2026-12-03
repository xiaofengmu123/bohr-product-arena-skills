"""Scenario A: literature-screening reconciliation.

Standard library only. Merge two screeners' independent include/exclude
records by record id, flag disagreements, and emit editable artifacts.

Public API:
    detect(records) -> bool   # whether records look like screening decisions
    normalize_decision(raw) -> str | None
    reconcile(records, meta) -> dict   # merged view + counts + disagreements
"""

import csv
import io
import json
import os
import re

ALLOWED_DECISIONS = ("include", "exclude", "discuss")

_INCLUDE_EXACT = {"include", "in", "keep", "yes", "y", "accept", "relevant", "1",
                  "留", "保留", "纳入"}
_EXCLUDE_EXACT = {"exclude", "out", "reject", "no", "n", "irrelevant", "drop", "0",
                  "剔除", "排除", "舍"}
_DISCUSS_EXACT = {"discuss", "maybe", "uncertain", "unsure", "partial", "?",
                  "讨论", "待定", "不确定"}

_ID_KEYS = ("record_id", "id", "ref", "refid", "ref_id", "paper_id", "paperid", "pmid", "doi",
            "编号", "文献编号", "序号")
_DECISION_KEYS = ("decision", "verdict", "include", "label", "judge", "judgement",
                  "judgment", "screen", "筛选", "判断", "决定", "结论")
_REASON_KEYS = ("reason", "note", "notes", "rationale", "comment", "comments",
                "justification", "说明", "理由", "备注", "批注")
_SCREENER_KEYS = ("screener", "reviewer", "member", "person", "author", "annotator",
                  "member_id", "成员", "评审人", "筛选人")


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def normalize_decision(raw):
    """Map an arbitrary decision string to include/exclude/discuss, or None."""
    text = _as_text(raw)
    if not text:
        return None
    low = text.strip().lower()
    if low in _INCLUDE_EXACT:
        return "include"
    if low in _EXCLUDE_EXACT:
        return "exclude"
    if low in _DISCUSS_EXACT:
        return "discuss"
    # Contains-based fallbacks for mixed phrases like "include (最终)".
    if any(word in low for word in ("include", "纳入", "保留")):
        return "include"
    if any(word in low for word in ("exclude", "排除", "剔除")):
        return "exclude"
    if any(word in low for word in ("discuss", "讨论", "不确定", "待定")):
        return "discuss"
    return None


def _pick(row, keys, default=""):
    """First non-empty value among candidate keys, case-insensitively."""
    lowered = {str(k).strip().lower(): k for k in row.keys()}
    for key in keys:
        if key in lowered and _as_text(row.get(lowered[key])):
            return _as_text(row.get(lowered[key]))
    return default


def _rows_from_json(data):
    """Normalize parsed JSON into a list of row dicts."""
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for key in ("records", "items", "entries", "screening", "results", "rows", "data"):
            if key in data and isinstance(data[key], list):
                return [r for r in data[key] if isinstance(r, dict)]
        # dict keyed by record_id: {"id1": {...}, "id2": {...}}
        if all(isinstance(v, dict) for v in data.values()) and data:
            out = []
            for k, v in data.items():
                row = dict(v)
                row.setdefault("record_id", k)
                out.append(row)
            return out
    return []


def _rows_from_csv(text):
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    return [r for r in reader if any(_as_text(v) for v in r.values())]


def _rows_from_markdown(text):
    """Parse a GitHub-flavored markdown table into list of row dicts."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("|")]
    rows = []
    if not lines:
        return rows
    header_cells = [c.strip() for c in lines[0].strip("|").split("|")]
    data_lines = [ln for ln in lines[1:] if not re.fullmatch(r"[\s|:\-]+", ln)]
    for ln in data_lines:
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) != len(header_cells):
            cells = (cells + [""] * len(header_cells))[: len(header_cells)]
        rows.append(dict(zip(header_cells, cells)))
    return rows


def _record_id(row, fallback_index):
    rid = _pick(row, _ID_KEYS, "")
    if rid:
        return rid
    return "row-%d" % fallback_index


def parse_records_file(path):
    """Parse one material file into (records, meta). Never raises."""
    meta = {"path": path, "role": "unknown", "records": 0, "error": None}
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        meta["error"] = "unreadable: %s" % exc
        return [], meta
    if size > 2 * 1024 * 1024:
        meta["error"] = "oversize (%d bytes, >2MB skipped)" % size
        return [], meta

    text = None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            meta["error"] = "bad encoding, read with replacement"
        except OSError as exc:
            meta["error"] = "unreadable: %s" % exc
            return [], meta
    except OSError as exc:
        meta["error"] = "unreadable: %s" % exc
        return [], meta

    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".json":
            rows = _rows_from_json(json.loads(text))
        elif ext in (".csv", ".tsv", ".txt"):
            rows = _rows_from_csv(text)
        elif ext == ".md":
            rows = _rows_from_markdown(text)
            if not rows:  # fall back: maybe a CSV/TSV paste inside markdown
                rows = _rows_from_csv(text)
        else:
            rows = _rows_from_csv(text) or _rows_from_markdown(text)
    except (json.JSONDecodeError, csv.Error) as exc:
        meta["error"] = "parse error: %s" % exc
        return [], meta

    records = []
    for idx, row in enumerate(rows, start=1):
        decision = normalize_decision(_pick(row, _DECISION_KEYS, ""))
        if decision is None and not _pick(row, _ID_KEYS, ""):
            continue  # not a screening record
        records.append({
            "record_id": _record_id(row, idx),
            "decision": decision or "unknown",
            "raw_decision": _pick(row, _DECISION_KEYS, ""),
            "reason": _pick(row, _REASON_KEYS, ""),
            "screener": _pick(row, _SCREENER_KEYS, "unnamed"),
            "source": os.path.basename(path),
            "locator": "%s#record-%d" % (os.path.basename(path), idx),
        })
    meta["records"] = len(records)
    # Infer role by filename hints
    name = os.path.basename(path).lower()
    if "a" in name or "screener_a" in name or "member_a" in name or "reviewer_a" in name:
        meta["role"] = "screener_a"
    elif "b" in name or "screener_b" in name or "member_b" in name or "reviewer_b" in name:
        meta["role"] = "screener_b"
    return records, meta


def detect(records):
    """Return True if a meaningful share of records carry decisions."""
    if not records:
        return False
    decided = sum(1 for r in records if r["decision"] in ALLOWED_DECISIONS)
    return decided >= 1


def reconcile(records, metas):
    """Merge records by record_id and flag disagreements.

    Returns a dict with merged rows, disagreement rows, and counts.
    """
    by_id = {}
    for rec in records:
        by_id.setdefault(rec["record_id"], []).append(rec)

    merged, disagreements, singles, conflicts = [], [], [], []
    for rid in sorted(by_id.keys()):
        items = by_id[rid]
        decisions = sorted({it["decision"] for it in items})
        if len(items) == 1:
            it = items[0]
            merged.append(_merged_row(rid, it, it, "single"))
            singles.append(rid)
            continue
        # two or more items
        if len(decisions) == 1:
            merged.append(_merged_row(rid, items[0], items[0], "agreed"))
        elif "unknown" in decisions and len([d for d in decisions if d != "unknown"]) == 1:
            known = next(d for d in decisions if d != "unknown")
            merged.append(_merged_row(rid, items[0], items[0], "single_known"))
            singles.append(rid)
        else:
            row = _merged_row(rid, items[0], items[0], "disagreement")
            row["reasons"] = [
                {"screener": it["screener"], "decision": it["decision"],
                 "reason": it["reason"], "locator": it["locator"]}
                for it in items
            ]
            merged.append(row)
            disagreements.append(row)
            conflicts.append(rid)

    counts = {
        "total_records": len(records),
        "unique_ids": len(by_id),
        "agreed": sum(1 for m in merged if m["status"] == "agreed"),
        "single": len(singles),
        "disagreements": len(disagreements),
        "single_known": sum(1 for m in merged if m["status"] == "single_known"),
    }
    return {
        "merged": merged,
        "disagreements": disagreements,
        "conflict_ids": conflicts,
        "single_ids": singles,
        "counts": counts,
        "metas": metas,
    }


def _merged_row(rid, first, second, status):
    decision = first["decision"] if status != "disagreement" else "discuss"
    if status == "disagreement":
        decision = "discuss"
    return {
        "record_id": rid,
        "final_decision": decision,
        "status": status,
        "decision_a": first["decision"],
        "decision_b": second["decision"],
        "reason_a": first["reason"],
        "reason_b": second["reason"],
        "screener_a": first["screener"],
        "screener_b": second["screener"],
    }
