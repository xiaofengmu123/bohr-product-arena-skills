#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compare.py — 比较矩阵构建、六轴可比性判定与 result.json 组装。

只依赖 Python 标准库。语义抽取由 Agent 完成并以 extracts.jsonl 交给本脚本；
本脚本负责机械对齐、单位归一、可比性分类与契约回填，不编造数值。

用法:
    python3 -B scripts/compare.py --input /input --output /app/output --work /app/work
可选:
    --extracts PATH  提取记录 JSONL（缺省 /app/work/extracts.jsonl）
    --answers PATH   output_contract 字段答案 JSON（缺省 /app/work/answers.json）
"""

import argparse
import json
import os
import re
import sys

try:
    import bootstrap
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import bootstrap

# 字段字典规范名（详见 references/field-dictionary.md）
CANONICAL_FIELDS = (
    "task", "object", "material", "pollutant", "data_source", "method",
    "conditions", "budget", "metric", "metric_value", "units",
    "conclusion", "limitation",
)
COMPARABILITY_AXES = ("task", "metric", "units", "material", "pollutant", "budget")
RESULT_FIELDS = ("object", "data_source", "method", "conditions",
                 "metric", "conclusion", "limitation")

# 单位归一：键为归一后的形式（小写、去空格、上标与乘号已规整），值为规范单位
_UNIT_MAP = {
    "mg/l": "mg/l", "mgl-1": "mg/l", "mg*l-1": "mg/l", "mgl": "mg/l",
    "g/l": "g/l", "gl-1": "g/l", "g*l-1": "g/l",
    "ug/l": "ug/l", "ugl-1": "ug/l", "ug*l-1": "ug/l",
    "ng/l": "ng/l", "ngl-1": "ng/l",
    "mg/g": "mg/g", "mgg-1": "mg/g", "mg*g-1": "mg/g",
    "g/g": "g/g", "gg-1": "g/g",
    "umol/l": "umol/l", "umoll-1": "umol/l", "umol*l-1": "umol/l",
    "mmol/l": "mmol/l", "mmoll-1": "mmol/l",
    "mol/l": "mol/l", "moll-1": "mol/l",
    "um": "umol/l", "mm": "mmol/l", "m": "mol/l",
    "ppm": "ppm", "ppb": "ppb", "ppt": "ppt",
    "%": "%", "percent": "%", "pct": "%",
    "mg": "mg", "g": "g", "ug": "ug", "kg": "kg",
    "l": "l", "ml": "ml",
    "h": "h", "hour": "h", "min": "min", "s": "s",
    "mg/min": "mg/min", "mg/min-1": "mg/min",
    "m2/g": "m2/g", "m2g-1": "m2/g", "m2*g-1": "m2/g",
    "cm3/g": "cm3/g", "cm3g-1": "cm3/g",
    "k": "k", "c": "c", "nm": "nm",
}

# 数值等价的单位集合（仅收录无需物质摩尔质量即可无损换算的组合）
UNIT_EQUIV_GROUPS = (
    {"g/l", "mg/ml"},   # 1 g/L = 1 mg/mL
    {"mg/l", "ug/ml"},  # 1 mg/L = 1 ug/mL
)


def canonical_unit(raw):
    """把原始单位字符串归一为规范单位；无法识别时保留规整后的字面值。"""
    if raw is None:
        return None
    key = str(raw).strip().lower()
    key = key.replace("\u207b\u00b9", "-1").replace("\u207b", "-")
    key = key.replace("\u00b9", "1").replace("\u00b2", "2").replace("\u00b3", "3")
    key = key.replace("\u03bc", "u").replace("\u00b5", "u")
    key = key.replace("\u00b7", "*").replace("·", "*")
    key = key.replace("\u00a0", " ").replace(" ", "").replace("\u2212", "-")
    key = key.replace("\u2013", "-").replace("\u2014", "-")
    key = re.sub(r"[*xX]+", "*", key)
    key = re.sub(r"[.]$", "", key)
    if key in _UNIT_MAP:
        return _UNIT_MAP[key]
    key2 = re.sub(r"\*?l-1$", "/l", key)
    if key2 in _UNIT_MAP:
        return _UNIT_MAP[key2]
    return key2 or None


def units_comparable(unit_list):
    """判定一组（去重后）规范单位是否可比。返回 (status, reason, detail)。"""
    canons = sorted(set(u for u in unit_list if u))
    if not canons:
        return "unreported", "no_units_reported", []
    if len(canons) == 1:
        return "comparable", "same_unit", list(canons)
    for grp in UNIT_EQUIV_GROUPS:
        if set(canons) <= grp:
            return "comparable", "known_equivalent_units", list(canons)
    return "noncomparable", "units_differ", list(canons)


def group_by_doc(extracts):
    by_doc = {}
    order = []
    for rec in extracts:
        if not isinstance(rec, dict):
            continue
        doc = rec.get("source_document_id") or rec.get("document_id") or "doc-unknown"
        if doc not in by_doc:
            by_doc[doc] = []
            order.append(doc)
        by_doc[doc].append(rec)
    for doc in order:
        by_doc[doc].sort(key=lambda r: (r.get("field") or "", r.get("paragraph_id") or ""))
    return by_doc, order


def cell_from_rec(rec):
    return {
        "status": rec.get("status") or "reported",
        "value": rec.get("value"),
        "unit": rec.get("unit"),
        "paragraph_id": rec.get("paragraph_id"),
        "page": rec.get("page"),
        "quote": rec.get("quote"),
        "source": rec.get("source", "pdf-text"),
        "notes": rec.get("notes"),
    }


def build_matrix(by_doc, doc_order):
    rows = []
    for field in CANONICAL_FIELDS:
        row = {"field": field, "cells": {}}
        for doc in doc_order:
            recs = [r for r in by_doc.get(doc, []) if r.get("field") == field]
            if not recs:
                row["cells"][doc] = {"status": "not_reported", "value": None, "unit": None}
                continue
            variants = {}
            for r in recs:
                variants.setdefault((r.get("value"), r.get("unit")), []).append(r)
            if len(variants) == 1:
                r = recs[0]
                row["cells"][doc] = cell_from_rec(r)
                if len(recs) > 1:
                    row["cells"][doc]["duplicate_count"] = len(recs)
            else:
                row["cells"][doc] = {
                    "status": "conflict",
                    "value": None,
                    "unit": None,
                    "variants": [cell_from_rec(rr) for rr in recs],
                }
        rows.append(row)
    return rows


def _discrete_compare(by_doc, doc_order, field):
    """离散字段（task/material/pollutant/...）的跨文档可比性判定。"""
    per_doc = {}
    for doc in doc_order:
        recs = [r for r in by_doc.get(doc, []) if r.get("field") == field]
        vals = sorted(set(str(r.get("value")).strip()
                          for r in recs if r.get("value") not in (None, "")))
        per_doc[doc] = vals
    reported = {d: v for d, v in per_doc.items() if v}
    missing = [d for d, v in per_doc.items() if not v]
    if not reported:
        return {"status": "unreported", "reason": "no_values_reported",
                "missing": missing}
    distinct = sorted(set(tuple(v) for v in reported.values()))
    detail = {d: v for d, v in reported.items()}
    if len(distinct) == 1:
        return {"status": "comparable", "reason": "same_value",
                "detail": detail, "missing": missing}
    # 跨文档值不一致 => 不可比，但逐文档给出各自取值，便于归因
    return {"status": "noncomparable", "reason": "values_differ",
            "detail": detail, "missing": missing}


def _units_compare(by_doc, doc_order):
    per_doc = {}
    for doc in doc_order:
        recs = [r for r in by_doc.get(doc, []) if r.get("field") == "units"]
        raw = [r.get("unit") or r.get("value") for r in recs]
        per_doc[doc] = [canonical_unit(v) for v in raw if canonical_unit(v)]
    reported = {d: v for d, v in per_doc.items() if v}
    missing = [d for d, v in per_doc.items() if not v]
    if not reported:
        return {"status": "unreported", "reason": "no_units_reported", "missing": missing}
    status, reason, detail = units_comparable(
        [u for vals in reported.values() for u in vals])
    out = {"status": status, "reason": reason, "detail": detail, "missing": missing}
    if status == "noncomparable":
        out["by_document"] = {d: sorted(set(v)) for d, v in reported.items()}
    return out


def build_comparability(by_doc, doc_order):
    out = {}
    for axis in COMPARABILITY_AXES:
        if axis == "units":
            out[axis] = _units_compare(by_doc, doc_order)
        else:
            out[axis] = _discrete_compare(by_doc, doc_order, axis)
    return out


def build_conclusions(by_doc, doc_order, comparability):
    per_doc = {}
    for doc in doc_order:
        recs = [r for r in by_doc.get(doc, [])
                if r.get("field") == "conclusion"
                and r.get("status") not in ("not_reported", "extraction_failed")]
        dirs = sorted(set(r.get("direction") or "unstated" for r in recs))
        per_doc[doc] = dirs or ["unreported"]
    explicit = set()
    for d, dirs in per_doc.items():
        explicit.update(x for x in dirs if x in
                        ("positive", "negative", "mixed", "neutral"))
    if not explicit:
        status = "unreported"
    elif "positive" in explicit and "negative" in explicit:
        status = "conflict"
    elif explicit == {"positive"}:
        status = "consistent_positive"
    elif explicit == {"negative"}:
        status = "consistent_negative"
    elif explicit == {"neutral"}:
        status = "consistent_neutral"
    elif "mixed" in explicit:
        status = "partial_mixed"
    else:
        status = "partial"
    differing_axes = [a for a, v in comparability.items()
                      if v.get("status") in ("noncomparable", "conflict")]
    if differing_axes:
        synthesis_allowed = False
        note = "六轴中存在不可比项，禁止跨文献数值合并，仅做定性并置。"
    elif status == "unreported":
        synthesis_allowed = False
        note = "无可报告的结论或数值，不进行定量综合。"
    else:
        synthesis_allowed = True
        note = "六轴均可比或未报告，允许在可比子集内进行定量综合。"
    return {
        "status": status,
        "by_document": per_doc,
        "differing_axes": differing_axes,
        "synthesis_allowed": synthesis_allowed,
        "note": note,
    }


def build_sources(extracts):
    out = []
    seen = set()
    for r in extracts:
        if not isinstance(r, dict):
            continue
        q = r.get("quote")
        if not q:
            continue
        key = (r.get("source_document_id"), r.get("paragraph_id"), q)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "source_document_id": r.get("source_document_id"),
            "paragraph_id": r.get("paragraph_id"),
            "page": r.get("page"),
            "field": r.get("field"),
            "quote": q,
            "source": r.get("source", "pdf-text"),
            "type": r.get("type", "text"),
        })
    out.sort(key=lambda s: (s["source_document_id"] or "",
                            s["field"] or "",
                            s["paragraph_id"] or ""))
    return out


def build_uncertainty(matrix, by_doc, doc_order):
    not_reported, conflicts, low_confidence = [], [], []
    for row in matrix:
        field = row["field"]
        for doc in doc_order:
            cell = row["cells"].get(doc, {})
            st = cell.get("status")
            if st == "not_reported":
                not_reported.append("%s.%s" % (doc, field))
            elif st == "conflict":
                conflicts.append("%s.%s" % (doc, field))
            elif st in ("low_confidence", "extraction_failed"):
                low_confidence.append("%s.%s" % (doc, field))
    for doc in doc_order:
        for r in by_doc.get(doc, []):
            if r.get("status") in ("low_confidence", "extraction_failed"):
                key = "%s.%s" % (doc, r.get("field"))
                if key not in low_confidence:
                    low_confidence.append(key)
    return {
        "not_reported": sorted(not_reported),
        "conflicts": sorted(conflicts),
        "low_confidence": sorted(low_confidence),
    }


def load_jsonl(path):
    if not path or not os.path.isfile(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8-sig") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                obj = json.loads(line)
            except ValueError as e:
                obj = {"status": "extraction_failed", "value": None,
                       "notes": "bad_jsonl_line_%d:%s" % (i, e)}
            if isinstance(obj, dict):
                out.append(obj)
    return out


def load_answers(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            obj = json.load(f)
    except (ValueError, OSError):
        return None
    return obj if isinstance(obj, dict) else None


def assemble(manifest, matrix, comparability, conclusions, sources,
             uncertainty, answers, errors, degradations, limitations, doc_order):
    contract_keys = manifest.get("contract_keys") or ["answer"]
    result = {}
    result["case_id"] = manifest.get("case_id") or ""
    for k in contract_keys:
        if isinstance(answers, dict) and k in answers and answers[k] is not None:
            result[k] = answers[k]
        elif k == "answer":
            result["answer"] = {
                "comparison_matrix": matrix,
                "comparability": comparability,
                "conclusions": conclusions,
                "sources": sources,
            }
        else:
            result[k] = None
    result["status"] = _derive_status(manifest, matrix, doc_order)
    result["comparison_matrix"] = matrix
    result["comparability"] = comparability
    result["conclusions"] = conclusions
    result["sources"] = sources
    result["uncertainty"] = uncertainty
    result["pending_human"] = []
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = limitations
    result["runtime"] = {
        "started_at": manifest.get("created_at"),
        "stage": "compare",
        "finished_at": bootstrap.now_iso(),
    }
    return result


def _derive_status(manifest, matrix, doc_order):
    base = manifest.get("status")
    if base in ("input_error", "insufficient_evidence"):
        return base
    if not doc_order:
        return "insufficient_evidence"
    by_field = {row["field"]: row for row in matrix}
    total = len(doc_order) * len(RESULT_FIELDS)
    reported = sum(
        1 for field in RESULT_FIELDS for doc in doc_order
        if by_field.get(field, {}).get("cells", {}).get(doc, {}).get("status") == "reported"
    )
    if total and reported == total:
        return "ok"
    # 语料存在但抽取不完整：诚实标注 partial（材料不缺失，只是尚未取齐）
    return "partial"


def run(input_dir, output_dir, work_dir, extracts_path=None, answers_path=None):
    manifest_path = os.path.join(work_dir, "manifest.json")
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except (ValueError, OSError):
            manifest = None
    else:
        manifest = None
    if not isinstance(manifest, dict):
        # 未跑 bootstrap 时兜底重建
        manifest, _ = bootstrap.build_skeleton(input_dir, output_dir, work_dir)

    if extracts_path is None:
        extracts_path = os.path.join(work_dir, "extracts.jsonl")
    if answers_path is None:
        answers_path = os.path.join(work_dir, "answers.json")

    extracts = load_jsonl(extracts_path)
    answers = load_answers(answers_path)

    errors = list(manifest.get("errors") or [])
    degradations = list(manifest.get("degradations") or [])
    limitations = []

    if not extracts:
        degradations.append("extracts_missing_or_empty:%s" % extracts_path)
    invalid = [r for r in extracts if r.get("status") == "extraction_failed"]
    if invalid:
        limitations.append("some_extraction_records_failed")

    doc_order = manifest.get("corpus_ids") or []
    by_doc, order = group_by_doc(extracts)
    for d in order:
        if d not in doc_order:
            doc_order.append(d)
    doc_order = [d for d in doc_order if d]

    matrix = build_matrix(by_doc, doc_order)
    comparability = build_comparability(by_doc, doc_order)
    conclusions = build_conclusions(by_doc, doc_order, comparability)
    sources = build_sources(extracts)
    uncertainty = build_uncertainty(matrix, by_doc, doc_order)

    # 未报告来源（workorder 指定的文档/字段但 extracts 没覆盖）
    for n in manifest.get("not_reported") or []:
        if n not in uncertainty["not_reported"]:
            uncertainty["not_reported"].append(n)

    result = assemble(manifest, matrix, comparability, conclusions, sources,
                      uncertainty, answers, errors, degradations, limitations,
                      doc_order)

    # 保留已有 change_log 并追加
    prev_log = []
    old_result_path = os.path.join(output_dir, "result.json")
    if os.path.isfile(old_result_path):
        try:
            with open(old_result_path, "r", encoding="utf-8") as f:
                prev_log = (json.load(f).get("change_log") or [])
        except (ValueError, OSError):
            prev_log = []
    result["change_log"] = prev_log + [{
        "ts": bootstrap.now_iso(),
        "event": "compare_assembled",
        "extracts": len(extracts),
        "documents": len(doc_order),
    }]

    out_path = os.path.join(output_dir, "result.json")
    ok = bootstrap.safe_write_json(out_path, result, result, minimal=True)
    print("compare: status=%s docs=%d extracts=%d synthesis_allowed=%s -> %s"
          % (result["status"], len(doc_order), len(extracts),
             conclusions.get("synthesis_allowed"),
             "ok" if ok else "fallback"))
    return 0 if ok else 2


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="构建比较矩阵、六轴可比性判定并组装 result.json")
    ap.add_argument("--input", default=bootstrap.DEFAULT_INPUT)
    ap.add_argument("--output", default=bootstrap.DEFAULT_OUTPUT)
    ap.add_argument("--work", default=bootstrap.DEFAULT_WORK)
    ap.add_argument("--extracts", default=None)
    ap.add_argument("--answers", default=None)
    args = ap.parse_args(argv)
    return run(args.input or bootstrap.DEFAULT_INPUT,
               args.output or bootstrap.DEFAULT_OUTPUT,
               args.work or bootstrap.DEFAULT_WORK,
               args.extracts, args.answers)


if __name__ == "__main__":
    sys.exit(main())
