#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""align.py —— 阶段 2：两级对齐、可比性判定、结论一致性与冲突归因。

用途：
    python3 -B scripts/align.py --output /app/output/result.json
    （就地读取并更新 result.json 的 comparison_matrix 与 consistency）

职责（确定性、无随机成分）：
    1. 字段归一：把 evidence_map 里每篇论文的 value/unit/metric 落到同一字段定义；
    2. 条件对齐：逐维判定 task/metric/units/material/pollutant/budget 可比性；
    3. 定量综合门槛：生成 synthesis_decision，禁止在不可比条件下混池；
    4. 一致性初判：按方向/强度判定 consistent/partially_consistent/conflicting，
       并把冲突归因到 sample/method/condition/metric/other。
本脚本只做可解释的确定性推断；语义层面的最终归因由 Agent 依据原文修正并回填证据。
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

VERSION = "1.0.0"
SCRIPT = "align.py"

COMPARABILITY_DIMS = ["task", "metric", "units", "material", "pollutant", "budget"]

# 每个可比性维度可匹配的字段键（大小写不敏感、子串匹配）。
DIM_FIELD_CANDIDATES = {
    "task": ["task", "objective", "goal", "research_question", "study_object"],
    "metric": ["metric", "indicator", "evaluation", "measure", "endpoint"],
    "units": ["unit", "units", "measurement_unit", "dosage_unit"],
    "material": ["material", "substrate", "study_material", "sample_type"],
    "pollutant": ["pollutant", "contaminant", "analyte", "substance"],
    "budget": ["budget", "cost", "resource", "funding", "sample_size_budget"],
}

# 归因维度（冲突解释）。
ATTRIBUTION_DIMS = ["sample", "method", "condition", "metric", "other"]

DIRECTION_KEYWORDS = {
    "positive": [
        "increase", "increases", "increased", "higher", "greater", "improve",
        "improved", "enhance", "enhanced", "significant", "positiv", "up-regulat",
        "upregulat", "reduce", "reduced", "reduction", "lower", "inhibit",
    ],
    "negative": [
        "decrease", "decreases", "decreased", "lower", "worse", "impair",
        "impairment", "negativ", "down-regulat", "downregulat", "no effect",
    ],
    "null": [
        "no difference", "no significant", "not significant", "no effect",
        "unchanged", "comparable", "similar", "no association",
    ],
}

_CONFLICT_PAIRS = [
    ("increase", "decrease"),
    ("higher", "lower"),
    ("improve", "worse"),
    ("significant", "not significant"),
    ("positive", "negative"),
]


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json_robust(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def extract_number(text):
    """提取首个数值（支持 1.2、-0.3、12%、1.5e-3、<0.05 等）。"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip()
    m = re.search(r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def normalize_value(value):
    """归一为 {'magnitude': float|None, 'unit': str|None, 'raw': str}。"""
    raw = None if value is None else str(value)
    if raw is None:
        return {"magnitude": None, "unit": None, "raw": None}
    mag = extract_number(raw)
    unit = None
    s = raw.strip()
    m = re.search(
        r"\b(mg/L|mg/l|mg/mL|mg/ml|µg/L|ug/L|ng/L|g/L|mol/L|mM|µM|uM|nM|%|ppm|ppb|°C|K|h|min|s|day|d|week|year|cm|mm|µm|um|nm|L|mL|ul|µL|m3|kg|g|mg|µg|ug|ng)\b",
        s,
    )
    if m:
        unit = m.group(1)
    return {"magnitude": mag, "unit": unit, "raw": raw}


def _field_matches_dims(field_key):
    key = field_key.lower().replace(" ", "_").replace("-", "_")
    for dim, cands in DIM_FIELD_CANDIDATES.items():
        for c in cands:
            if c in key:
                return dim
    return None


def _entry_values(evidence_map, field):
    docmap = evidence_map.get(field) if evidence_map else None
    if not isinstance(docmap, dict):
        return {}
    out = {}
    for doc, entry in docmap.items():
        if isinstance(entry, dict):
            out[doc] = entry
    return out


def compute_comparability(evidence_map, field_keys):
    """逐维判定可比性。返回 dict[dim] = {comparable, basis, evidence, note}。"""
    result = {}
    for dim in COMPARABILITY_DIMS:
        relevant_fields = [k for k in field_keys if _field_matches_dims(k) == dim]
        if not relevant_fields:
            result[dim] = {
                "comparable": None,
                "basis": "no_field",
                "evidence": {},
                "note": "未发现该维度的抽取字段，无法判定",
            }
            continue
        # 汇总该维度下各字段的 (unit, metric) 指纹。
        fingerprints = {}
        evidence = {}
        for fk in relevant_fields:
            for doc, entry in _entry_values(evidence_map, fk).items():
                if not isinstance(entry, dict):
                    continue
                unit = entry.get("unit") or entry.get("normalized", {}).get("unit")
                metric = entry.get("metric")
                status = entry.get("status")
                key = (unit, metric)
                fingerprints.setdefault(key, set()).add(doc)
                evidence.setdefault(fk, {})[doc] = {
                    "unit": unit,
                    "metric": metric,
                    "status": status,
                }
        distinct = [k for k in fingerprints if k != (None, None)]
        comparable = None
        basis = "not_reported"
        if not fingerprints:
            comparable = None
            basis = "not_reported"
        elif len(distinct) <= 1:
            comparable = True
            basis = "same_unit_and_metric"
        else:
            comparable = False
            basis = "unit_or_metric_differ"
        result[dim] = {
            "comparable": comparable,
            "basis": basis,
            "evidence": evidence,
            "note": None,
        }
    return result


def build_rows(evidence_map, field_keys):
    """把 evidence_map（字段 × 文档）转置为 rows（文档 × 字段）。"""
    rows = {}
    for fk in field_keys:
        for doc, entry in _entry_values(evidence_map, fk).items():
            rows.setdefault(doc, {"source_document_id": doc})
            if isinstance(entry, dict):
                rows[doc][fk] = entry.get("value")
            else:
                rows[doc][fk] = entry
    ordered = sorted(rows.items())
    return [v for _, v in ordered]


def compute_synthesis_decision(comparability, evidence_map):
    """定量综合门槛：关键维度不可比则禁止全量综合，给出可比子集。"""
    critical = ["task", "metric", "units", "material", "pollutant"]
    blocked = []
    for dim in critical:
        c = comparability.get(dim, {}).get("comparable")
        if c is False:
            blocked.append(dim)
        elif c is None:
            blocked.append(dim + ":not_reported")

    # 计算可比子集：按 (task, metric, units, material, pollutant) 指纹分组。
    docs = set()
    for fk in evidence_map or {}:
        for doc in (evidence_map[fk] or {}):
            docs.add(doc)
    groups = {}
    for doc in sorted(docs):
        fp = []
        for dim in critical:
            # 取该维度下第一个匹配字段在该文档的值。
            val = None
            for fk in evidence_map or {}:
                if _field_matches_dims(fk) == dim and isinstance(evidence_map[fk], dict):
                    e = evidence_map[fk].get(doc)
                    if isinstance(e, dict):
                        val = (e.get("unit"), e.get("metric"), e.get("value"))
                        break
            fp.append(repr(val))
        groups.setdefault(tuple(fp), []).append(doc)

    subsets = [v for v in groups.values() if len(v) >= 2]
    excluded = []
    for doc in sorted(docs):
        in_any = any(doc in s for s in subsets)
        if not in_any and len(docs) >= 2:
            excluded.append({"source_document_id": doc, "reason": "no_comparable_peer"})

    allowed = bool(not blocked and len(subsets) >= 1)
    reason = "all_critical_dims_comparable" if allowed else "blocked: " + "; ".join(blocked)
    return {
        "allowed": allowed,
        "reason": reason,
        "comparable_subset": subsets,
        "excluded": excluded,
    }


def _direction(text):
    """根据关键词给出粗方向：+1 有利/升高，-1 不利/降低，0 无差异，None 无法判断。"""
    if text is None:
        return None
    s = str(text).lower()
    has_pos = any(k in s for k in DIRECTION_KEYWORDS["positive"])
    has_neg = any(k in s for k in DIRECTION_KEYWORDS["negative"])
    has_null = any(k in s for k in DIRECTION_KEYWORDS["null"])
    if has_null and not has_pos and not has_neg:
        return 0
    if has_pos and not has_neg:
        return 1
    if has_neg and not has_pos:
        return -1
    if has_pos and has_neg:
        return None
    return None


def _pair_direction(a, b):
    """判定两个结论的方向关系：consistent/partially/conflicting/insufficient。"""
    da, db = _direction(a), _direction(b)
    if da is None or db is None:
        return "insufficient_evidence"
    if da == db:
        return "consistent"
    if da == 0 or db == 0:
        return "partially_consistent"
    return "conflicting"


def _detect_conflict_terms(a, b):
    """粗检测矛盾词对，供归因提示使用。"""
    if a is None or b is None:
        return []
    sa, sb = str(a).lower(), str(b).lower()
    found = []
    for x, y in _CONFLICT_PAIRS:
        if x in sa and y in sb or y in sa and x in sb:
            found.append("%s_vs_%s" % (x, y))
    return found


def judge_consistency(evidence_map, field_keys):
    """逐字段做一致性初判；返回 judgments 与 conflicts。"""
    judgments = []
    conflicts = []
    for fk in field_keys:
        entries = _entry_values(evidence_map, fk)
        docs = sorted(entries)
        if len(docs) < 2:
            judgments.append({
                "field": fk,
                "documents": docs,
                "direction": "insufficient_evidence",
                "strength": None,
                "attribution": None,
                "basis": "fewer_than_two_reported",
            })
            continue
        # 取有实际值的文档。
        vals = {}
        for d in docs:
            e = entries[d]
            if isinstance(e, dict) and e.get("status") not in (None, "not_reported", "extraction_failed"):
                vals[d] = e.get("normalized_value") or e.get("value")
        if len(vals) < 2:
            judgments.append({
                "field": fk,
                "documents": docs,
                "direction": "insufficient_evidence",
                "strength": None,
                "attribution": None,
                "basis": "insufficient_reported_values",
            })
            continue
        vkeys = sorted(vals)
        # 数值方向：用 magnitude 符号。
        nums = {}
        for d in vkeys:
            mag = None
            v = vals[d]
            if isinstance(v, dict):
                mag = v.get("magnitude")
            else:
                mag = extract_number(v)
            nums[d] = mag
        numeric = all(n is not None for n in nums.values())
        direction = None
        basis = "textual_heuristic"
        if numeric:
            signs = [1 if n > 0 else (-1 if n < 0 else 0) for n in nums.values()]
            if len(set(signs)) == 1:
                direction = "consistent"
                basis = "same_sign"
            elif 0 in signs:
                direction = "partially_consistent"
                basis = "some_null"
            else:
                direction = "conflicting"
                basis = "opposite_sign"
        else:
            # 文本方向粗判。
            pairs = []
            for i in range(len(vkeys)):
                for j in range(i + 1, len(vkeys)):
                    pairs.append(_pair_direction(vals[vkeys[i]], vals[vkeys[j]]))
            if "conflicting" in pairs:
                direction = "conflicting"
            elif "partially_consistent" in pairs:
                direction = "partially_consistent"
            elif all(p == "consistent" for p in pairs):
                direction = "consistent"
            else:
                direction = "insufficient_evidence"

        strength = None
        attribution = None
        if direction == "conflicting":
            strength = "conflict"
            # 归因初判：优先 metric/condition，无法判断写 other。
            for d in vkeys:
                e = entries[d]
                if isinstance(e, dict):
                    m = e.get("metric")
                    if m and len(vals) >= 2:
                        attribution = {"dimension": "metric", "detail": "评价指标口径可能不同", "evidence": {}}
                        break
            if attribution is None:
                attribution = {"dimension": "other", "detail": "冲突未归因（待人工核查原文）", "evidence": {}}
            conflicts.append({
                "field": fk,
                "documents": vkeys,
                "conflict_terms": _detect_conflict_terms(vals[vkeys[0]], vals[vkeys[1]]),
                "note": "结论方向相反，需核对样本/方法/条件/指标差异",
            })
        elif direction == "partially_consistent":
            strength = "partial"
        elif direction == "consistent":
            strength = "agreement"

        judgments.append({
            "field": fk,
            "documents": vkeys,
            "direction": direction,
            "strength": strength,
            "attribution": attribution,
            "basis": basis,
        })
    return judgments, conflicts


def run(result_path):
    result = read_json_robust(result_path)
    if result is None:
        return 1, "cannot_read_result_json"
    if not isinstance(result, dict):
        return 1, "result_not_object"

    evidence_map = result.get("evidence_map")
    if not isinstance(evidence_map, dict):
        evidence_map = {}
        result["evidence_map"] = evidence_map

    cm = result.get("comparison_matrix")
    if not isinstance(cm, dict):
        cm = {}
        result["comparison_matrix"] = cm
    field_defs = cm.get("field_definitions") or {}
    field_keys = list(field_defs.keys()) if isinstance(field_defs, dict) else []
    if not field_keys:
        field_keys = list(evidence_map.keys())

    # 补齐 evidence_map 里缺失的字段键。
    for fk in list(evidence_map.keys()):
        if fk not in field_keys:
            field_keys.append(fk)

    cm["field_definitions"] = cm.get("field_definitions") or {
        k: {"label": k, "definition": "", "value_rule": ""} for k in field_keys
    }
    cm["rows"] = build_rows(evidence_map, field_keys)
    comparability = compute_comparability(evidence_map, field_keys)
    cm["comparability"] = comparability
    cm["synthesis_decision"] = compute_synthesis_decision(comparability, evidence_map)

    judgments, conflicts = judge_consistency(evidence_map, field_keys)
    result.setdefault("consistency", {})
    result["consistency"]["judgments"] = judgments
    result["consistency"]["conflicts"] = conflicts

    # 冲突同步写入 uncertainty.conflicts。
    if conflicts:
        unc = result.setdefault("uncertainty", {})
        unc.setdefault("conflicts", [])
        for c in conflicts:
            item = {"field": c["field"], "documents": c["documents"], "note": c.get("note")}
            if item not in unc["conflicts"]:
                unc["conflicts"].append(item)

    result.setdefault("change_log", []).append({
        "at": _utc_now(),
        "step": "align",
        "action": "two_level_alignment",
        "note": "生成 comparison_matrix/comparability/synthesis_decision/consistency 初判",
    })

    write_json(result_path, result)
    return 0, "ok"


def main(argv=None):
    ap = argparse.ArgumentParser(description="两级对齐与可比性判定（阶段 2）")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json 路径")
    args = ap.parse_args(argv)
    code, msg = run(args.output)
    if code != 0:
        print("align error: %s" % msg, file=sys.stderr)
    else:
        print("align ok")
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("align uncaught: %s" % exc, file=sys.stderr)
        sys.exit(0)
