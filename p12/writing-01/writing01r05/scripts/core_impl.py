#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — shared, deterministic implementation for the academic paper
writing skill. Pure Python standard library only (no third-party imports).

Design goals
------------
1. Robust input discovery with tolerant decoding: BOM, bad JSON, bad encoding,
   empty directory, oversized files, and missing case.json all degrade to a
   legal, honest result instead of crashing.
2. Contract-first output: the runtime /input/case.json may declare an
   ``output_contract`` (dict or list form). Every declared field is echoed
   field-by-field into result.json, backfilled with a typed default when absent,
   and the alignment itself is recorded in ``contract_alignment``. This is the
   core differentiator of this skill: result.json is *driven by* the contract,
   not by a hard-coded field list.
3. Evidence traceability: every [S:claim] marker must resolve to a material
   index entry carrying a locator + verbatim quote; every [C:key] marker must
   resolve to a defined citation. Dangling markers and untraceable claims are
   reported, never silently dropped.
4. Change records: every mutation to result.json goes through append_change_log
   so the manuscript and the result stay auditable.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone

MARK_SRC = re.compile(r"\[S:([A-Za-z0-9_\-\.]+)\]")
MARK_CIT = re.compile(r"\[C:([A-Za-z0-9_\-\.]+)\]")
UNCERTAINTY_TAGS = ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]")

MAX_FILE_BYTES = 2_000_000
MAX_PREVIEW_CHARS = 600

DEFAULT_CONTRACT = {
    "deliverable": {"description": "主可编辑产物路径", "type": "string"},
    "fact_source_map": {"description": "事实-来源映射", "type": "list"},
    "version_limits": {"description": "版本/边界/修改差异", "type": "list"},
}

FIXED_FIELDS = [
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "runtime", "contract_alignment",
]

TEXT_EXTENSIONS = {".md", ".txt", ".csv", ".tsv", ".json", ".xml", ".html",
                  ".tex", ".bib", ".rst", ".yaml", ".yml", ".log"}
TEXT_REQUIRES_PARSER = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx",
                        ".odt", ".rtf"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp",
                    ".svg", ".webp"}

COMMON_SECTIONS = [
    ("摘要", "abstract"), ("引言", "introduction"), ("方法", "methods"),
    ("结果", "results"), ("讨论", "discussion"), ("结论", "conclusion"),
    ("参考文献", "references"), ("致谢", "acknowledgements"),
    ("利益冲突", "conflict_of_interest"), ("数据可得性", "data_availability"),
    ("作者贡献", "author_contributions"),
]


# --------------------------------------------------------------------------- #
# Small IO helpers
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path: str, max_bytes: int = MAX_FILE_BYTES):
    """Return (text, error). Tries utf-8-sig, utf-8, latin-1; never raises."""
    if not os.path.isfile(path):
        return "", "file_not_found: %s" % path
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return "", "stat_failed: %s" % exc
    if size > max_bytes:
        return "", "file_too_large: %d bytes > %d" % (size, max_bytes)
    raw = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                raw = fh.read()
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError as exc:
            return "", "read_failed: %s" % exc
    if raw is None:
        return "", "decode_failed: tried utf-8-sig/utf-8/latin-1"
    return raw, None


def read_json(path: str):
    """Return (obj_or_None, error_or_None)."""
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json: %s" % exc
    except ValueError as exc:
        return None, "bad_json: %s" % exc


def write_text(path: str, text: str):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path: str, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def append_change_log(result: dict, step: str, note: str):
    log = result.setdefault("change_log", [])
    if not isinstance(log, list):
        log = []
        result["change_log"] = log
    log.append({"ts": now_iso(), "step": step, "note": note})


# --------------------------------------------------------------------------- #
# Input discovery
# --------------------------------------------------------------------------- #
def list_input_files(input_dir: str):
    """Return a sorted list of file metadata dicts, never raising."""
    files = []
    if not os.path.isdir(input_dir):
        return files
    for root, dirs, names in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules")]
        for name in sorted(names):
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            ext = os.path.splitext(name)[1].lower()
            files.append({"path": rel, "abs": full, "name": name,
                          "ext": ext, "size_bytes": size})
    return files


def classify_kind(ext: str) -> str:
    if ext == ".pdf":
        return "pdf"
    if ext in TEXT_EXTENSIONS:
        return "text"
    if ext in TEXT_REQUIRES_PARSER:
        return "office"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    return "other"


def build_material_index(input_dir: str, case_id: str) -> dict:
    index = {
        "case_id": case_id,
        "generated_at": now_iso(),
        "materials": [],
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
    }
    for meta in list_input_files(input_dir):
        if meta["name"] in ("result.json",):
            continue
        kind = classify_kind(meta["ext"])
        entry = {
            "path": meta["path"],
            "name": meta["name"],
            "size_bytes": meta["size_bytes"],
            "kind": kind,
            "parse_status": "indexed",
            "locator_hint": "file:%s" % meta["path"],
            "line_count": None,
            "preview": None,
        }
        if kind == "text" and meta["size_bytes"] <= MAX_FILE_BYTES:
            text, err = read_text(meta["abs"])
            if err:
                entry["parse_status"] = "unreadable"
                entry["parse_error"] = err
            else:
                lines = text.splitlines()
                entry["line_count"] = len(lines)
                entry["preview"] = text[:MAX_PREVIEW_CHARS]
                entry["locator_hint"] = "file:%s#L1-L%d" % (meta["path"], len(lines))
        elif kind in ("pdf", "office", "image"):
            entry["parse_status"] = "needs_parser"
            entry["parse_hint"] = ("use pdftotext / pdftoppm / OCR / office-renderer; "
                                   "do not infer content from the file name or label")
        index["materials"].append(entry)
    return index


def _first_present(case: dict, keys):
    for key in keys:
        if key in case and case[key] not in (None, ""):
            return case[key]
    return None


def extract_case_meta(input_dir: str):
    """Return dict with case_id, output_contract (raw), task_text, errors, paths."""
    meta = {"case_id": None, "output_contract": None, "task_text": "",
            "errors": [], "case_path": None, "task_path": None}
    candidates = list_input_files(input_dir)
    case_json = None
    for c in candidates:
        if c["name"].lower() in ("case.json", "case.jsonld", "input.json"):
            case_json = c["abs"]
            meta["case_path"] = c["path"]
            break
    if case_json is None:
        json_files = [c for c in candidates if c["ext"] == ".json"]
        if json_files:
            case_json = json_files[0]["abs"]
            meta["case_path"] = json_files[0]["path"]
    if case_json is None:
        meta["errors"].append("no case.json found under %s" % input_dir)
    else:
        case, err = read_json(case_json)
        if err:
            meta["errors"].append("case.json unreadable: %s" % err)
        elif not isinstance(case, dict):
            meta["errors"].append("case.json root is not a JSON object")
        else:
            meta["case_id"] = _first_present(case, ["id", "case_id", "caseId", "challenge_id"])
            meta["output_contract"] = _first_present(
                case, ["output_contract", "output_contracts", "contract",
                       "result_contract", "outputContract"])
            if meta["output_contract"] is None:
                meta["errors"].append(
                    "case.json has no output_contract field; using defaults")

    for c in candidates:
        if c["name"].lower() in ("task.md", "task.txt", "readme.md", "readme.txt"):
            meta["task_path"] = c["path"]
            text, err = read_text(c["abs"])
            if err:
                meta["errors"].append("task file unreadable: %s" % err)
            else:
                meta["task_text"] = text
            break

    if meta["case_id"] is None:
        for c in candidates:
            if c["name"].lower() == "case.json":
                meta["case_id"] = "case-" + os.path.splitext(c["name"])[0]
                break
        if meta["case_id"] is None:
            meta["case_id"] = "unknown-case"
    return meta


# --------------------------------------------------------------------------- #
# Contract alignment (core differentiator)
# --------------------------------------------------------------------------- #
def normalize_contract(raw):
    """Normalize any output_contract shape into a list of field specs.

    Accepted shapes:
      * dict: {field: "description"} or {field: {type, description, ...}}
      * list: [field, ...] or [{"field": ..., ...}, ...]
      * None/empty -> DEFAULT_CONTRACT specs.
    """
    specs = []
    if isinstance(raw, dict) and raw:
        for key, val in raw.items():
            spec = {"field": str(key), "type": "any", "description": "",
                    "required": True}
            if isinstance(val, str):
                spec["description"] = val
            elif isinstance(val, dict):
                for k in ("type", "description", "required", "default"):
                    if k in val:
                        spec[k] = val[k]
            specs.append(spec)
    elif isinstance(raw, list) and raw:
        for item in raw:
            if isinstance(item, str):
                specs.append({"field": item, "type": "any", "description": "",
                              "required": True})
            elif isinstance(item, dict) and "field" in item:
                s = {"field": item["field"], "type": item.get("type", "any"),
                     "description": item.get("description", ""),
                     "required": item.get("required", True)}
                specs.append(s)
            elif isinstance(item, dict):
                for k, v in item.items():
                    specs.append({"field": str(k), "type": "any",
                                  "description": str(v) if isinstance(v, str) else "",
                                  "required": True})
    if not specs:
        specs = [{"field": k, "type": v.get("type", "any"),
                  "description": v.get("description", ""), "required": True}
                 for k, v in DEFAULT_CONTRACT.items()]
    seen, out = set(), []
    for s in specs:
        field = s.get("field")
        if field and field not in seen:
            seen.add(field)
            out.append(s)
    return out


def _kind(value):
    if value is None:
        return "null"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    return "string"


def default_for(spec: dict):
    t = str(spec.get("type") or "any").lower()
    if t in ("list", "array"):
        return []
    if t in ("dict", "object", "map"):
        return {}
    if t in ("number", "integer", "float"):
        return None
    if t == "bool":
        return None
    return None


def align_contract(result: dict, specs):
    """Echo every contract field into result; record alignment. Mutates result."""
    alignment = []
    for spec in specs:
        field = spec.get("field")
        if field is None:
            continue
        present = field in result and result[field] is not None
        if not present:
            result[field] = default_for(spec)
        alignment.append({
            "field": field,
            "declared_in_contract": True,
            "present_before_align": present,
            "backfilled": not present,
            "type": spec.get("type", "any"),
            "value_kind": _kind(result.get(field)),
            "required": bool(spec.get("required", True)),
            "description": spec.get("description", ""),
        })
    result["contract_alignment"] = alignment
    return alignment


def build_result_skeleton(case_id: str, specs):
    result = {"case_id": case_id, "status": "partial"}
    for spec in specs:
        result[spec["field"]] = default_for(spec)
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["change_log"] = []
    result["errors"] = []
    result["degradations"] = []
    result["runtime"] = {"started_at": now_iso(), "updated_at": now_iso(), "steps": []}
    align_contract(result, specs)
    return result


# --------------------------------------------------------------------------- #
# Evidence validation
# --------------------------------------------------------------------------- #
def validate_evidence(draft_path: str, index_path: str, work_dir: str):
    draft, d_err = read_text(draft_path)
    index, i_err = read_json(index_path)
    report = {
        "generated_at": now_iso(),
        "draft_path": draft_path,
        "draft_readable": d_err is None,
        "draft_error": d_err,
        "index_readable": i_err is None,
        "index_error": i_err,
        "dangling_src": [], "dangling_cit": [],
        "missing_trace": [], "unused_claims": [], "unused_citations": [],
        "dangling_src_count": 0, "dangling_cit_count": 0,
        "missing_trace_count": 0,
    }
    if d_err:
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report
    if i_err or not isinstance(index, dict):
        report["index_error"] = report["index_error"] or "index not an object"
        write_json(os.path.join(work_dir, "evidence_report.json"), report)
        return report

    claims = index.get("claims") or []
    citations = index.get("citations") or []
    claims_by_id = {}
    for c in claims:
        if isinstance(c, dict) and c.get("claim_id"):
            claims_by_id[str(c["claim_id"])] = c
    citations_by_id = {}
    for c in citations:
        if isinstance(c, dict) and c.get("ref_id"):
            citations_by_id[str(c["ref_id"])] = c

    src_marks = MARK_SRC.findall(draft)
    cit_marks = MARK_CIT.findall(draft)
    src_used = sorted(set(src_marks))
    cit_used = sorted(set(cit_marks))

    report["dangling_src"] = [m for m in src_used if m not in claims_by_id]
    report["dangling_cit"] = [m for m in cit_used if m not in citations_by_id]
    report["missing_trace"] = [
        cid for cid, c in claims_by_id.items()
        if not (c.get("locator") and str(c["locator"]).strip()
                and c.get("quote") and str(c["quote"]).strip())
    ]
    report["unused_claims"] = [cid for cid in claims_by_id if cid not in src_used]
    report["unused_citations"] = [cid for cid in citations_by_id if cid not in cit_used]
    report["dangling_src_count"] = len(report["dangling_src"])
    report["dangling_cit_count"] = len(report["dangling_cit"])
    report["missing_trace_count"] = len(report["missing_trace"])
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# Consistency checks
# --------------------------------------------------------------------------- #
def _numbered(text, pat):
    nums = [int(m) for m in re.findall(pat, text) if m.isdigit()]
    return sorted(set(nums))


def _continuity(nums):
    """Return (ok, missing, duplicated)."""
    if not nums:
        return True, [], []
    expected = set(range(1, max(nums) + 1))
    present = set(nums)
    missing = sorted(expected - present)
    dup = sorted(n for n in present if nums.count(n) > 1)
    return not missing, missing, dup


def check_consistency(draft_path: str, index_path, work_dir: str, result_path=None):
    draft, d_err = read_text(draft_path)
    index, i_err = read_json(index_path) if index_path else (None, None)
    report = {
        "generated_at": now_iso(),
        "draft_readable": d_err is None,
        "draft_error": d_err,
        "sections_present": [], "sections_missing": [],
        "figures": [], "figure_continuity_ok": True, "figure_missing": [],
        "tables": [], "table_continuity_ok": True, "table_missing": [],
        "uncertainty_tags_found": {},
        "uncertainty_uncovered": [],
        "citations_defined": [], "citations_used": [], "citations_undefined_used": [],
        "contract_fields": [],
    }
    if d_err:
        write_json(os.path.join(work_dir, "check_report.json"), report)
        return report

    # Section presence.
    low = draft.lower()
    for zh, en in COMMON_SECTIONS:
        if zh in draft or en in low:
            report["sections_present"].append(zh)
        else:
            report["sections_missing"].append(zh)

    # Figure / table numbering continuity.
    report["figures"] = _numbered(draft, r"(?:图|Figure\s*|Fig\.\s*)(\d+)")
    report["tables"] = _numbered(draft, r"(?:表|Table\s*|Tab\.\s*)(\d+)")
    f_ok, f_miss, _ = _continuity(report["figures"])
    t_ok, t_miss, _ = _continuity(report["tables"])
    report["figure_continuity_ok"] = f_ok
    report["figure_missing"] = f_miss
    report["table_continuity_ok"] = t_ok
    report["table_missing"] = t_miss

    # Uncertainty tags coverage.
    for tag in UNCERTAINTY_TAGS:
        report["uncertainty_tags_found"][tag] = draft.count(tag)

    # Citation definitions: reference-section lines shaped like "[C:key] text".
    cit_defined = re.findall(r"\[C:([A-Za-z0-9_\-\.]+)\]\s*\S", draft)
    cit_used = sorted(set(MARK_CIT.findall(draft)))
    report["citations_defined"] = sorted(set(cit_defined))
    report["citations_used"] = cit_used
    report["citations_undefined_used"] = [k for k in cit_used if k not in set(cit_defined)]

    # Contract alignment if a result.json was supplied.
    if result_path and os.path.isfile(result_path):
        result, r_err = read_json(result_path)
        if not r_err and isinstance(result, dict):
            meta_path = os.path.join(work_dir, "contract_meta.json")
            meta, m_err = read_json(meta_path)
            specs = normalize_contract(meta.get("output_contract")) if (not m_err and meta) else None
            if specs:
                for spec in specs:
                    f = spec.get("field")
                    report["contract_fields"].append({
                        "field": f,
                        "present_in_result": f in result and result.get(f) is not None,
                        "value_kind": _kind(result.get(f)),
                    })
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------- #
# Merge & status upgrade
# --------------------------------------------------------------------------- #
def decide_status(prev, result, evidence, check, specs):
    if prev in ("input_error", "failed"):
        return prev
    if prev == "insufficient_evidence":
        has_evidence = bool(result.get("sources") or result.get("fact_source_map")
                            or result.get("uncertainty"))
        if not has_evidence:
            return "insufficient_evidence"
    deliverable_field = specs[0]["field"] if specs else "deliverable"
    has_deliverable = result.get(deliverable_field) not in (None, "", [])
    clean = (evidence.get("dangling_src_count", 0) == 0
             and evidence.get("dangling_cit_count", 0) == 0
             and evidence.get("missing_trace_count", 0) == 0
             and not check.get("citations_undefined_used"))
    if has_deliverable and clean:
        return "complete"
    return "partial"


def merge_reports(result_path: str, work_dir: str):
    result, r_err = read_json(result_path)
    if r_err or not isinstance(result, dict):
        return {"ok": False, "error": r_err or "result.json unreadable"}
    meta, m_err = read_json(os.path.join(work_dir, "contract_meta.json"))
    specs = normalize_contract(meta.get("output_contract")) if (not m_err and meta) else None
    if specs is None:
        specs = normalize_contract(None)

    evidence, e_err = read_json(os.path.join(work_dir, "evidence_report.json"))
    check, c_err = read_json(os.path.join(work_dir, "check_report.json"))
    if e_err:
        evidence = {}
    if c_err:
        check = {}

    align_contract(result, specs)

    # Backfill sources from the material index (claims -> locator + quote).
    index, i_err = read_json(os.path.join(work_dir, "material_index.json"))
    if not i_err and isinstance(index, dict):
        src_map = []
        for c in index.get("claims") or []:
            src_map.append({
                "claim_id": c.get("claim_id"),
                "locator": c.get("locator"),
                "quote": c.get("quote"),
                "kind": c.get("kind"),
            })
        result["sources"] = src_map
        for c in index.get("citations") or []:
            result["sources"].append({
                "ref_id": c.get("ref_id"),
                "locator": c.get("locator"),
                "quote": c.get("citation"),
            })

    # Record uncertainty for every tag found in the draft but not yet covered.
    found_tags = {k: v for k, v in (check.get("uncertainty_tags_found") or {}).items() if v}
    existing = {u.get("marker") for u in result.get("uncertainty", []) if isinstance(u, dict)}
    for tag in found_tags:
        if tag not in existing:
            result.setdefault("uncertainty", []).append(
                {"marker": tag, "status": "open", "note": "draft contains this marker; resolve or keep as limitation"})

    prev_status = result.get("status", "partial")
    new_status = decide_status(prev_status, result, evidence, check, specs)
    result["status"] = new_status
    runtime = result.setdefault("runtime", {})
    runtime["updated_at"] = now_iso()
    runtime.setdefault("steps", []).append({"step": "merge", "ts": now_iso()})
    append_change_log(result, "merge",
                      "aligned %d contract fields; evidence dangling_src=%d dangling_cit=%d missing_trace=%d; status=%s"
                      % (len(specs), evidence.get("dangling_src_count", 0),
                         evidence.get("dangling_cit_count", 0),
                         evidence.get("missing_trace_count", 0), new_status))
    write_json(result_path, result)
    return {"ok": True, "status": new_status, "contract_fields": len(specs)}


# --------------------------------------------------------------------------- #
# Bootstrap (init)
# --------------------------------------------------------------------------- #
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    meta = extract_case_meta(input_dir)
    case_id = meta["case_id"] or "unknown-case"
    specs = normalize_contract(meta["output_contract"])
    result = build_result_skeleton(case_id, specs)

    # Empty / broken input degrades honestly.
    if not list_input_files(input_dir):
        result["status"] = "insufficient_evidence"
        result.setdefault("uncertainty", []).append(
            {"marker": "[无法解析]", "status": "open",
             "note": "no input files found under %s" % input_dir})
    elif meta["errors"]:
        result["status"] = "input_error" if not meta["case_id"] or not meta["output_contract"] else "partial"
        result["errors"] = list(meta["errors"])
        result.setdefault("degradations", []).extend(meta["errors"])

    index = build_material_index(input_dir, case_id)
    write_json(os.path.join(work_dir, "material_index.json"), index)
    write_json(os.path.join(work_dir, "contract_meta.json"),
               {"case_id": case_id, "output_contract": meta["output_contract"],
                "contract_specs": specs, "task_path": meta.get("task_path"),
                "case_path": meta.get("case_path")})
    write_json(os.path.join(output_dir, "result.json"), result)
    append_change_log(result, "init",
                      "skeleton written; materials=%d; contract_fields=%d"
                      % (len(index["materials"]), len(specs)))
    write_json(os.path.join(output_dir, "result.json"), result)
    return {"case_id": case_id, "status": result["status"],
            "materials": len(index["materials"]),
            "contract_fields": len(specs),
            "output": os.path.join(output_dir, "result.json")}


# --------------------------------------------------------------------------- #
# Self-check fixture
# --------------------------------------------------------------------------- #
def selfcheck():
    steps = []
    with tempfile.TemporaryDirectory() as tmp:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        os.makedirs(out)
        os.makedirs(work)

        case = {
            "id": "selfcheck-case",
            "output_contract": {
                "deliverable": "主可编辑稿件路径",
                "fact_source_map": {"type": "list", "description": "事实-来源映射"},
                "version_limits": {"type": "list"},
                "revision_note": {"type": "string"},
            },
        }
        write_json(os.path.join(inp, "case.json"), case)
        write_text(os.path.join(inp, "task.md"), "# 学术论文写作\n写一份六章节稿。\n")
        write_text(os.path.join(inp, "material.txt"), "n=32; mean=1.7; sd=0.4\n")

        bootstrap_result(inp, out, work)
        steps.append("init")

        draft = ("# 摘要\n本研究样本量 n=32 [S:s1]。\n\n"
                 "# 引言\n相关研究见 [C:ref1]。\n\n"
                 "# 方法\n# 结果\n# 讨论\n# 结论\n\n"
                 "## 参考文献\n[C:ref1] Author A. Title. J 2020;1:1. DOI unknown\n")
        write_text(os.path.join(out, "manuscript.md"), draft)
        index = build_material_index(inp, "selfcheck-case")
        index["claims"] = [{"claim_id": "s1", "locator": "file:material.txt#L1",
                            "quote": "n=32", "kind": "sample_size"}]
        index["citations"] = [{"ref_id": "ref1", "authors": "Author A", "year": "2020",
                               "title": "Title", "journal": "J", "doi": "unknown",
                               "locator": "material.txt#L1", "citation": "Author A. Title. J 2020;1:1."}]
        write_json(os.path.join(work, "material_index.json"), index)
        steps.append("index")

        ev = validate_evidence(os.path.join(out, "manuscript.md"),
                               os.path.join(work, "material_index.json"), work)
        assert ev["dangling_src_count"] == 0, ev
        assert ev["dangling_cit_count"] == 0, ev
        assert ev["missing_trace_count"] == 0, ev
        steps.append("evidence")

        chk = check_consistency(os.path.join(out, "manuscript.md"),
                                os.path.join(work, "material_index.json"), work,
                                result_path=os.path.join(out, "result.json"))
        assert chk["citations_undefined_used"] == [], chk
        steps.append("check")

        # Mark the deliverable present so the pipeline can reach "complete".
        res, _ = read_json(os.path.join(out, "result.json"))
        res["deliverable"] = "manuscript.md"
        res["revision_note"] = "self-check fixture"
        write_json(os.path.join(out, "result.json"), res)

        merged = merge_reports(os.path.join(out, "result.json"), work)
        assert merged.get("ok"), merged
        assert merged.get("status") == "complete", merged
        steps.append("merge")

        final, f_err = read_json(os.path.join(out, "result.json"))
        assert f_err is None
        assert final["case_id"] == "selfcheck-case"
        for field in ("deliverable", "fact_source_map", "version_limits", "revision_note"):
            assert field in final, field
        assert final["contract_alignment"], "contract_alignment missing"
        assert final["change_log"], "change_log missing"
        steps.append("verify")

    return {"ok": True, "steps": steps, "status": final["status"]}
