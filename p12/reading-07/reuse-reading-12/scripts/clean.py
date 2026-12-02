#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic cleaning pipeline for literature extraction records.

Reads tabular / JSON extraction records from the input directory, applies the
numbered rule set (field mapping -> value/unit parsing -> unit conversion ->
synonym normalization -> duplicate detection -> anomaly/missing reporting),
and writes statistics-ready tables plus a traceable change log and an honest
result.json skeleton. It never fabricates a value: unresolved units, conflicts
and missing cells are listed as pending_human.

Usage:
  python3 -B scripts/clean.py --input /input --work /app/work --output /app/output

The first thing the Skill must do at runtime is run this script, so that a
valid partial result.json lands on disk within the first minutes; the calling
Agent then improves it incrementally (see SKILL.md).
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

SKIP_NAMES = {"case.json", "input.json", "task.json", "task.md",
              "cleaning_config.json", "config.json"}

# Rule identifiers (documented in references/rules.md)
R_FIELD = "R-001-field_mapping"
R_VALUE = "R-002-value_parsing"
R_UNIT_RESOLVE = "R-003-unit_resolution"
R_UNIT_CONVERT = "R-004-unit_conversion"
R_ENTITY_SYN = "R-005-entity_synonym"
R_METRIC_SYN = "R-006-metric_synonym"
R_DUP = "R-007-exact_duplicate"
R_CONFLICT = "R-008-conflict_detection"
R_MISSING = "R-009-missing_detection"
R_RANGE = "R-010-out_of_range"
R_ENCODING = "R-011-encoding_fallback"
R_UNMAPPED = "R-012-unmapped_field"

ANNOTATED_COLUMNS = [
    "row_id", "source", "locator", "entity_raw", "entity", "metric_raw",
    "metric", "value_raw", "unit_raw", "kind", "operator", "value_si",
    "unit_si", "formula", "confidence", "needs_human", "context", "method",
    "tool", "notes", "file", "line", "merge_key", "conflict_key",
    "duplicate_of", "flag", "issues",
]

CLEANED_COLUMNS = [
    "row_id", "source", "locator", "entity", "metric", "value_raw", "unit_raw",
    "kind", "operator", "value_si", "unit_si", "formula", "confidence",
    "needs_human", "context", "method", "tool", "notes", "duplicate_row_ids",
    "issues",
]

CHANGE_COLUMNS = [
    "row_id", "rule_id", "field", "before", "after", "reason", "formula",
    "confidence", "needs_human", "source_locator",
]


def load_config(input_dir, explicit=None):
    cfg = {}
    candidates = []
    if explicit:
        candidates.append(explicit)
    for name in ("cleaning_config.json", "config.json"):
        candidates.append(os.path.join(input_dir, name))
    for p in candidates:
        if p and os.path.isfile(p):
            obj, err = lib.read_json(p)
            if err is None and isinstance(obj, dict):
                cfg = obj
                cfg["_config_path"] = p
                break
    return cfg


def merged_tables(cfg):
    field_aliases = dict(lib.FIELD_ALIASES)
    entity_syn = dict(lib.ENTITY_SYNONYMS)
    metric_syn = dict(lib.METRIC_SYNONYMS)
    units = dict(lib.UNIT_TABLE)
    ranges = {}
    if isinstance(cfg.get("field_aliases"), dict):
        for k, v in cfg["field_aliases"].items():
            if isinstance(v, list):
                field_aliases[str(k)] = [str(x) for x in v]
    if isinstance(cfg.get("entity_synonyms"), dict):
        for k, v in cfg["entity_synonyms"].items():
            if isinstance(v, list):
                entity_syn[str(k)] = [str(x) for x in v]
    if isinstance(cfg.get("metric_synonyms"), dict):
        for k, v in cfg["metric_synonyms"].items():
            if isinstance(v, list):
                metric_syn[str(k)] = [str(x) for x in v]
    if isinstance(cfg.get("units"), dict):
        for k, v in cfg["units"].items():
            if isinstance(v, (list, tuple)) and len(v) >= 3:
                note = str(v[3]) if len(v) > 3 else ""
                units[str(k)] = (str(v[0]), v[1], str(v[2]), note)
            elif isinstance(v, dict):
                units[str(k)] = (v.get("category", "other"), v.get("factor"),
                                 v.get("si_symbol", str(k)), v.get("note", ""))
    if isinstance(cfg.get("allowed_ranges"), dict):
        for k, v in cfg["allowed_ranges"].items():
            if isinstance(v, (list, tuple)) and len(v) >= 2:
                ranges[lib.canonical_key(k)] = (v[0], v[1])
    return field_aliases, entity_syn, metric_syn, units, ranges


def map_headers_with(headers, field_aliases):
    normalized = {lib._norm_header(h): h for h in headers}
    mapping = {}
    used = set()
    for field, aliases in field_aliases.items():
        for alias in aliases:
            key = lib._norm_header(alias)
            if key in normalized and key not in used:
                mapping[field] = normalized[key]
                used.add(key)
                break
    unmapped = [h for h in headers if lib._norm_header(h) not in used]
    return mapping, unmapped


def cell(row, mapping, field):
    h = mapping.get(field)
    if h is None:
        return ""
    v = row.get(h, "")
    return "" if v is None else str(v).strip()


def resolve_unit_resolution(u, units):
    """Resolve a unit using the merged unit table (config overrides lib)."""
    if not u:
        return None
    return lib.resolve_unit_with_table(u, units)


def clean_quantity_with(value_cell, unit_cell, units):
    parsed = lib.parse_value_cell(value_cell)
    unit_hint = unit_cell or ""
    if not str(unit_hint).strip() and parsed.get("tail"):
        unit_hint = parsed["tail"]
    resolution = resolve_unit_resolution(unit_hint, units) if str(unit_hint).strip() else None
    error = None
    if resolution is not None and resolution.get("error"):
        error = resolution["error"]

    numbers = None
    if parsed["kind"] in ("single", "inequality", "uncertainty", "range"):
        raw_nums = parsed.get("numbers") or ([parsed.get("number")] if parsed.get("number") else [])
        floats = []
        for n in raw_nums:
            f = lib._to_float(n)
            if f is None:
                floats = None
                break
            floats.append(f)
        numbers = floats

    si_values, formula = None, None
    if numbers and resolution is not None:
        si_values, formula = lib.convert_numbers(numbers, resolution)

    decimals = None
    if parsed["kind"] == "single":
        decimals = lib._count_decimals(parsed.get("number", ""))
    elif parsed["kind"] in ("range", "uncertainty", "inequality") and parsed.get("numbers"):
        decimals = max(lib._count_decimals(n) for n in parsed["numbers"])

    needs_human = bool(error) or (resolution is not None and resolution.get("needs_context")) \
        or parsed["kind"] in ("text", "below_limit") \
        or (resolution is None and str(unit_hint).strip())
    confidence = "exact"
    if error:
        confidence = "unknown"
    elif needs_human:
        confidence = "ambiguous"
    elif resolution is None:
        confidence = "unitless"

    return {
        "kind": parsed["kind"], "operator": parsed.get("operator"),
        "raw_value": lib.normalize_text(str(value_cell)) if value_cell is not None else "",
        "raw_unit": lib.normalize_text(str(unit_cell)) if unit_cell is not None else "",
        "numbers": numbers, "unit_resolution": resolution, "si_values": si_values,
        "si_unit": resolution.get("si_unit") if resolution else None,
        "formula": formula, "decimals": decimals, "confidence": confidence,
        "needs_human": needs_human, "error": error,
    }


def read_data_file(path, ftype):
    if ftype == "json":
        return lib.read_json_records(path)
    return lib.read_table(path)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Clean literature extraction records into traceable tables.")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--config", default=None)
    args = ap.parse_args(argv)

    t0 = time.time()
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    files, scan_errors = _scan(args.input)
    cfg = load_config(args.input, args.config)
    field_aliases, entity_syn, metric_syn, units, ranges = merged_tables(cfg)

    case_obj = None
    task_text = None
    case_id = None
    contract = None
    degradations = []
    for f in files:
        if f["type"] == "case":
            case_obj, case_err = lib.read_json(f["path"])
            if case_err:
                degradations.append("case file %s: %s" % (f["rel"], case_err))
            case_id = _find_case_id(case_obj, f["path"])
        if f["type"] == "task":
            res = lib.read_text(f["path"])
            task_text = res.get("text")
            if res.get("error"):
                degradations.append("task file %s: %s" % (f["rel"], res["error"]))
    contract = lib.extract_output_contract(case_obj, task_text)
    if case_id is None and isinstance(cfg, dict):
        case_id = cfg.get("case_id")

    data_files = [f for f in files
                  if f["type"] in ("table", "json")
                  and os.path.basename(f["path"]).lower() not in SKIP_NAMES]

    annotated = []
    change_log = []
    pending_human = []
    errors = []
    unmapped_by_file = {}
    mapping_by_file = {}
    unit_conversion_list = []
    unit_conv_seen = set()
    synonym_list = []
    missing_rows = []
    text_rows = []
    below_limit_rows = []
    unknown_unit_rows = []
    out_of_range_rows = []
    missing_count = 0
    text_count = 0
    unknown_unit_count = 0
    out_of_range_count = 0

    for f in data_files:
        ftype = f["type"]
        if ftype == "json":
            rows, err = lib.read_json_records(f["path"])
            if err:
                errors.append({"file": f["path"], "error": err})
                degradations.append("skipped %s: %s" % (f["rel"], err))
                continue
            if not rows:
                headers = []
                meta = {"delimiter": None, "encoding": "utf-8", "n_rows": 0,
                        "error": None}
                degradations.append("skipped %s: no records in JSON" % f["rel"])
            else:
                headers = sorted({k for r in rows if isinstance(r, dict) for k in r})
                rows = [dict(r) if isinstance(r, dict) else {"value": r} for r in rows]
                meta = {"delimiter": None, "encoding": "utf-8", "n_rows": len(rows),
                        "error": None}
        else:
            headers, rows, meta = lib.read_table(f["path"])

        if meta.get("error"):
            errors.append({"file": f["path"], "error": meta["error"]})
            degradations.append("skipped %s: %s" % (f["rel"], meta["error"]))
            continue
        if not rows:
            continue

        mapping, unmapped = map_headers_with(headers, field_aliases)
        mapping_by_file[f["rel"]] = mapping
        if unmapped:
            unmapped_by_file[f["rel"]] = unmapped
        file_stem = os.path.splitext(os.path.basename(f["path"]))[0]

        for idx, row in enumerate(rows, start=1):
            rec = {
                "row_id": cell(row, mapping, "row_id") or ("%s#L%d" % (file_stem, idx)),
                "source": cell(row, mapping, "source"),
                "locator": cell(row, mapping, "locator"),
                "entity_raw": cell(row, mapping, "entity"),
                "metric_raw": cell(row, mapping, "metric"),
                "value_raw": cell(row, mapping, "value"),
                "unit_raw": cell(row, mapping, "unit"),
                "context": cell(row, mapping, "context"),
                "method": cell(row, mapping, "method"),
                "tool": cell(row, mapping, "tool"),
                "notes": cell(row, mapping, "notes"),
                "file": f["rel"],
                "line": idx,
            }

            entity, e_changed = lib.apply_synonym(rec["entity_raw"], entity_syn)
            metric, m_changed = lib.apply_synonym(rec["metric_raw"], metric_syn)
            q = clean_quantity_with(rec["value_raw"], rec["unit_raw"], units)

            issues = []
            row_ref = {
                "row_id": rec["row_id"], "source": rec["source"],
                "locator": rec["locator"], "entity": entity,
                "entity_raw": rec["entity_raw"], "metric": metric,
                "metric_raw": rec["metric_raw"], "value_raw": rec["value_raw"],
                "unit_raw": rec["unit_raw"], "file": rec["file"], "line": rec["line"],
            }
            if q["kind"] == "missing":
                missing_count += 1
                issues.append("missing")
                missing_rows.append(row_ref)
            if q["kind"] == "text":
                text_count += 1
                issues.append("non_numeric_text")
                text_rows.append(row_ref)
            if q["kind"] == "below_limit":
                issues.append("below_limit")
                below_limit_rows.append(row_ref)
            if q["error"]:
                unknown_unit_count += 1
                issues.append(q["error"])
                unknown_unit_rows.append(dict(row_ref, error=q["error"]))
            if q.get("unit_resolution") and q["unit_resolution"].get("needs_context"):
                note = q["unit_resolution"].get("note") or q["raw_unit"]
                issues.append("unit_needs_context:%s" % note)

            range_key = lib.canonical_key(metric)
            if range_key in ranges and q["numbers"]:
                lo, hi = ranges[range_key]
                vals = [v for v in q["numbers"] if v is not None]
                if vals and (min(vals) < lo or max(vals) > hi):
                    out_of_range_count += 1
                    issues.append("out_of_range [%s, %s]" % (lo, hi))
                    out_of_range_rows.append(dict(row_ref, lo=lo, hi=hi))

            if e_changed:
                change_log.append(_change(rec, R_ENTITY_SYN, "entity",
                                          rec["entity_raw"], entity,
                                          "synonym normalization", "", "exact", False))
                synonym_list.append({"field": "entity", "before": rec["entity_raw"],
                                     "after": entity, "row_id": rec["row_id"]})
            if m_changed:
                change_log.append(_change(rec, R_METRIC_SYN, "metric",
                                          rec["metric_raw"], metric,
                                          "synonym normalization", "", "exact", False))
                synonym_list.append({"field": "metric", "before": rec["metric_raw"],
                                     "after": metric, "row_id": rec["row_id"]})
            if q["numbers"] is not None and q["si_values"] is not None \
                    and q["formula"] and q["confidence"] in ("exact", "ambiguous"):
                change_log.append(_change(
                    rec, R_UNIT_CONVERT, "value", rec["value_raw"],
                    _fmt(q["si_values"], q["decimals"]),
                    "unit conversion %s -> %s" % (rec["unit_raw"] or "(unitless)",
                                                  q["si_unit"] or ""),
                    q["formula"], q["confidence"], q["needs_human"]))
                conv_key = (rec["unit_raw"], q["si_unit"], q["formula"])
                if conv_key not in unit_conv_seen:
                    unit_conv_seen.add(conv_key)
                    unit_conversion_list.append({
                        "unit_raw": rec["unit_raw"], "si_unit": q["si_unit"],
                        "category": (q["unit_resolution"] or {}).get("category"),
                        "formula": q["formula"], "example_row_id": rec["row_id"],
                    })
            if q["kind"] == "missing":
                change_log.append(_change(rec, R_MISSING, "value", "", "",
                                          "missing value detected", "", "exact", False))

            si_display = _fmt(q["si_values"], q["decimals"]) if q["si_values"] is not None else ""
            q_sig = lib.quantity_sig(q)
            merge_key = lib.build_merge_key(
                rec["source"], rec["locator"], entity, metric, q_sig,
                rec["context"], rec["method"])
            conflict_key = lib.build_conflict_key(
                rec["source"], entity, metric, rec["context"], rec["method"])
            row_out = {
                "row_id": rec["row_id"], "source": rec["source"],
                "locator": rec["locator"], "entity_raw": rec["entity_raw"],
                "entity": entity, "metric_raw": rec["metric_raw"], "metric": metric,
                "value_raw": rec["value_raw"], "unit_raw": rec["unit_raw"],
                "kind": q["kind"], "operator": q.get("operator") or "",
                "value_si": si_display, "unit_si": q["si_unit"] or "",
                "formula": q["formula"] or "", "confidence": q["confidence"],
                "needs_human": "yes" if q["needs_human"] else "",
                "context": rec["context"], "method": rec["method"],
                "tool": rec["tool"], "notes": rec["notes"],
                "file": rec["file"], "line": rec["line"],
                "merge_key": merge_key,
                "conflict_key": conflict_key,
                "duplicate_of": "", "flag": "", "issues": "; ".join(issues),
                "_rec": rec, "_q_sig": q_sig,
            }
            if q["needs_human"]:
                pending_human.append({
                    "row_id": rec["row_id"], "source_locator": rec["locator"],
                    "reason": "; ".join(issues) or "needs_human",
                    "value_raw": rec["value_raw"], "unit_raw": rec["unit_raw"],
                    "entity": entity, "metric": metric,
                    "file": rec["file"], "line": rec["line"],
                })
            annotated.append(row_out)

    # ---- duplicate detection (exact duplicates) ----
    merge_groups = {}
    for r in annotated:
        merge_groups.setdefault(r["merge_key"], []).append(r)
    duplicates = []
    for mk, grp in merge_groups.items():
        if len(grp) > 1:
            keep = grp[0]
            removed_ids = []
            for extra in grp[1:]:
                extra["duplicate_of"] = keep["row_id"]
                extra["flag"] = "duplicate_record"
                removed_ids.append(extra["row_id"])
                change_log.append(_change(
                    extra["_rec"], R_DUP, "row", extra["row_id"], keep["row_id"],
                    "exact duplicate record merged into %s" % keep["row_id"],
                    "", "exact", False))
            if removed_ids:
                duplicates.append({"kept_row_id": keep["row_id"],
                                   "removed_row_ids": removed_ids,
                                   "merge_key": mk})

    # ---- conflict / equivalence detection (same context) ----
    conflict_groups = {}
    for r in annotated:
        if r["duplicate_of"]:
            continue
        conflict_groups.setdefault(r["conflict_key"], []).append(r)
    conflicts = []
    equivalences = []
    for ck, grp in conflict_groups.items():
        if len(grp) <= 1:
            continue
        rows_info = [{"row_id": r["row_id"], "value_raw": r["value_raw"],
                      "unit_raw": r["unit_raw"], "value_si": r["value_si"],
                      "unit_si": r["unit_si"], "locator": r["locator"],
                      "entity": r["entity"], "metric": r["metric"],
                      "file": r["file"], "line": r["line"]} for r in grp]
        sigs = {r["_q_sig"] for r in grp}
        if len(sigs) > 1:
            conflicts.append({"conflict_key": ck, "kind": "source_conflict",
                              "rows": rows_info})
            for r in grp:
                r["flag"] = _add_flag(r["flag"], "source_conflict_candidate")
                pending_human.append({
                    "row_id": r["row_id"], "source_locator": r["locator"],
                    "reason": "source conflict: same context, different value",
                    "value_raw": r["value_raw"], "unit_raw": r["unit_raw"],
                    "entity": r["entity"], "metric": r["metric"],
                    "file": r["file"], "line": r["line"],
                })
        else:
            equivalences.append({"conflict_key": ck, "kind": "value_equivalent",
                                 "rows": rows_info})
            for r in grp:
                r["flag"] = _add_flag(r["flag"], "value_equivalent_candidate")
                pending_human.append({
                    "row_id": r["row_id"], "source_locator": r["locator"],
                    "reason": "equivalent value across rows; verify duplicate vs independent experiment",
                    "value_raw": r["value_raw"], "unit_raw": r["unit_raw"],
                    "entity": r["entity"], "metric": r["metric"],
                    "file": r["file"], "line": r["line"],
                })

    # ---- unmapped fields to change log ----
    for rel, cols in unmapped_by_file.items():
        for c in cols:
            change_log.append({
                "row_id": "", "rule_id": R_UNMAPPED, "field": c,
                "before": c, "after": "", "reason": "unmapped field kept as extra",
                "formula": "", "confidence": "exact", "needs_human": "yes",
                "source_locator": rel,
            })

    def write_rows(path, columns, rows):
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
                w.writeheader()
                for r in rows:
                    w.writerow({k: r.get(k, "") for k in columns})
            os.replace(tmp, path)
            return None
        except OSError as e:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return str(e)

    annotated_path = os.path.join(args.output, "rows_annotated.csv")
    err1 = write_rows(annotated_path, ANNOTATED_COLUMNS, annotated)

    cleaned_rows = []
    for r in annotated:
        if r["flag"] in ("duplicate_record",) or r["duplicate_of"]:
            continue
        dup_ids = [d["removed_row_ids"] for d in duplicates if d["kept_row_id"] == r["row_id"]]
        cleaned_rows.append({
            "row_id": r["row_id"], "source": r["source"], "locator": r["locator"],
            "entity": r["entity"], "metric": r["metric"],
            "value_raw": r["value_raw"], "unit_raw": r["unit_raw"],
            "kind": r["kind"], "operator": r["operator"],
            "value_si": r["value_si"], "unit_si": r["unit_si"],
            "formula": r["formula"], "confidence": r["confidence"],
            "needs_human": r["needs_human"], "context": r["context"],
            "method": r["method"], "tool": r["tool"], "notes": r["notes"],
            "duplicate_row_ids": ",".join(dup_ids[0]) if dup_ids else "",
            "issues": r["issues"],
        })
    cleaned_path = os.path.join(args.output, "cleaned.csv")
    err2 = write_rows(cleaned_path, CLEANED_COLUMNS, cleaned_rows)

    change_path = os.path.join(args.output, "change_log.csv")
    err3 = write_rows(change_path, CHANGE_COLUMNS, change_log)

    pending_md = _render_pending_md(pending_human)
    pending_path = os.path.join(args.output, "pending_human.md")
    err4 = lib.write_text(pending_md, pending_path)

    if contract is None:
        contract_fields = {f: None for f in lib.DEFAULT_CONTRACT_FIELDS}
    elif isinstance(contract, dict):
        contract_fields = {str(k): None for k in contract}
    elif isinstance(contract, list):
        contract_fields = {}
        for item in contract:
            if isinstance(item, str):
                contract_fields[item] = None
            elif isinstance(item, dict) and item.get("name"):
                contract_fields[str(item["name"])] = None
    else:
        contract_fields = {f: None for f in lib.DEFAULT_CONTRACT_FIELDS}

    anomalies_report = {
        "missing": missing_rows,
        "non_numeric_text": text_rows,
        "below_limit": below_limit_rows,
        "unknown_units": unknown_unit_rows,
        "out_of_range": out_of_range_rows,
        "conflicts": conflicts,
    }
    filled = {
        "cleaned_table": cleaned_rows,
        "field_mapping": {"mapping": mapping_by_file,
                          "unmapped_fields": unmapped_by_file},
        "unit_conversions": unit_conversion_list,
        "synonym_normalization": synonym_list,
        "duplicates": duplicates,
        "anomalies": anomalies_report,
        "change_log": change_log,
        "sources": [],
        "uncertainty": [],
    }

    n_data_rows = len(annotated)
    has_issues = bool(errors or pending_human or scan_errors or degradations
                      or missing_count or text_count or unknown_unit_count
                      or out_of_range_count or conflicts)
    if not data_files:
        status = "insufficient_evidence"
    elif n_data_rows == 0:
        status = "input_error" if errors else "insufficient_evidence"
    elif has_issues:
        status = "partial"
    else:
        status = "ok"

    summary = {
        "input_files": len(files),
        "data_files": len(data_files),
        "data_rows": n_data_rows,
        "cleaned_rows": len(cleaned_rows),
        "duplicate_groups": len(duplicates),
        "duplicate_rows_removed": sum(len(d["removed_row_ids"]) for d in duplicates),
        "conflict_groups": len(conflicts),
        "equivalent_groups": len(equivalences),
        "pending_human_items": len(pending_human),
        "missing_cells": missing_count,
        "non_numeric_text_cells": text_count,
        "unknown_units": unknown_unit_count,
        "out_of_range_cells": out_of_range_count,
        "unmapped_fields_by_file": unmapped_by_file,
    }

    result = {}
    result["case_id"] = case_id
    for k in contract_fields:
        result[k] = filled.get(k, None)
    result["status"] = status
    result["summary"] = summary
    result["output_contract"] = contract if contract is not None \
        else list(lib.DEFAULT_CONTRACT_FIELDS)
    result["cleaning"] = {
        "summary": summary,
        "field_mapping": filled["field_mapping"],
        "unit_conversions": filled["unit_conversions"],
        "synonym_normalization": filled["synonym_normalization"],
        "duplicates": duplicates,
        "conflicts": conflicts,
        "equivalences": equivalences,
        "anomalies": filled["anomalies"],
        "pending_human": pending_human,
        "unmapped_fields": unmapped_by_file,
    }
    result["change_log"] = change_log
    result["pending_human"] = pending_human
    result["sources"] = []
    result["uncertainty"] = []
    result["errors"] = errors
    result["degradations"] = degradations + scan_errors
    result["runtime"] = {
        "seconds": round(time.time() - t0, 3),
        "script": "clean.py",
        "skill_version": lib.VERSION,
    }
    result["artifacts"] = [
        {"path": "cleaned.csv", "kind": "csv", "description": "deduplicated, normalized table"},
        {"path": "rows_annotated.csv", "kind": "csv", "description": "all rows with cleaning annotations"},
        {"path": "change_log.csv", "kind": "csv", "description": "row-level change record"},
        {"path": "pending_human.md", "kind": "md", "description": "items needing human/model confirmation"},
    ]

    result_path = os.path.join(args.output, "result.json")
    err5 = lib.write_json(result, result_path)

    io_errors = [e for e in (err1, err2, err3, err4, err5) if e]
    if io_errors:
        print("[clean] WARN write errors: %s" % "; ".join(io_errors), file=sys.stderr)

    print("[clean] status=%s rows=%d cleaned=%d dups=%d conflicts=%d equivalences=%d pending=%d" % (
        status, n_data_rows, len(cleaned_rows), len(duplicates),
        len(conflicts), len(equivalences), len(pending_human)))
    print("[clean] wrote %s" % result_path)
    return 0


def _scan(root):
    if not os.path.isdir(root):
        return [], ["input directory does not exist: %s" % root]
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            if os.path.islink(full):
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            ext = os.path.splitext(fn)[1].lower()
            base = fn.lower()
            ftype = "other"
            if base in ("case.json", "input.json"):
                ftype = "case"
            elif base in ("task.md", "task.txt", "task.json"):
                ftype = "task"
            elif ext in (".csv", ".tsv", ".tab"):
                ftype = "table"
            elif ext in (".json", ".jsonl"):
                ftype = "json"
            elif ext == ".txt":
                ftype = "table" if base not in SKIP_NAMES else "other"
            elif ext == ".pdf":
                ftype = "pdf"
            elif ext in (".docx", ".pptx", ".xlsx"):
                ftype = "office"
            else:
                ftype = "other"
            files.append({"path": full, "rel": rel, "name": fn, "type": ftype,
                          "size": _safe_size(full)})
    return files, []


def _safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _find_case_id(case_obj, case_path):
    if isinstance(case_obj, dict):
        for k in ("case_id", "caseId", "id"):
            if case_obj.get(k):
                return str(case_obj[k])
    if case_path:
        return os.path.splitext(os.path.basename(case_path))[0]
    return None


def _fmt(values, decimals):
    s = lib.format_si(values, decimals)
    if not s:
        return ""
    if len(s) == 1:
        return s[0]
    return "; ".join(s)


def _change(rec, rule_id, field, before, after, reason, formula, confidence, needs_human):
    return {
        "row_id": rec.get("row_id", ""),
        "rule_id": rule_id,
        "field": field,
        "before": before if before is not None else "",
        "after": after if after is not None else "",
        "reason": reason,
        "formula": formula or "",
        "confidence": confidence,
        "needs_human": "yes" if needs_human else "",
        "source_locator": rec.get("locator", ""),
    }


def _add_flag(current, flag):
    if current:
        return current + ";" + flag
    return flag


def _render_pending_md(items):
    lines = ["# Pending human confirmation", ""]
    if not items:
        lines.append("None.")
        return "\n".join(lines)
    lines.append("The following rows could not be resolved automatically and must "
                 "be confirmed by the operator/model against the source material "
                 "before being treated as facts.")
    lines.append("")
    lines.append("| row_id | file | line | source_locator | entity | metric | value | unit | reason |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for it in items:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            it.get("row_id", ""), it.get("file", ""), it.get("line", ""),
            it.get("source_locator", ""), it.get("entity", ""), it.get("metric", ""),
            it.get("value_raw", ""), it.get("unit_raw", ""), it.get("reason", "")))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
