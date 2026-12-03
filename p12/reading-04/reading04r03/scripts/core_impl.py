# -*- coding: utf-8 -*-
"""core_impl.py — 多文档比较与整合的确定性核心逻辑。

只依赖 Python 标准库。设计原则：
1. 确定性：不读挂钟、不用随机数，任何 dict/list 都以固定键序序列化，
   同一输入两次运行产生逐字节一致的产物。
2. 可复核：每个字段值都要求 locator + quote + paragraph_id。
3. 可降级：缺失、冲突、提取失败分别用 status 四态与 uncertainty 三数组记录。

本文件被 main.py 与 selftest.py 以相对导入方式复用，不单独执行。
"""

import copy
import json
import re

SCHEMA_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# 字段字典：共同字段的统一定义。references/field_dictionary.md 是它的可读版本。
# 字段分为「门控字段」（决定两篇论文能否定量合并）与「普通字段」（逐格记录）。
# ---------------------------------------------------------------------------
FIELD_DICTIONARY = {
    "task": {
        "label": "任务类型",
        "definition": "论文针对的比较/处理任务类型（如光催化降解、吸附去除、催化还原）。",
        "aliases": ["task", "任务", "研究任务", "objective"],
        "is_gate": True,
        "kind": "text",
    },
    "object": {
        "label": "研究对象",
        "definition": "被研究或被去除的对象（污染物、染料或反应体系）。",
        "aliases": ["object", "对象", "研究对象", "target"],
        "is_gate": False,
        "kind": "text",
    },
    "pollutant": {
        "label": "污染物",
        "definition": "具体污染物或染料名称，规范化到同一拼写后逐格对照。",
        "aliases": ["pollutant", "污染物", "dye", "contaminant", "target_pollutant"],
        "is_gate": True,
        "kind": "text",
    },
    "material": {
        "label": "材料",
        "definition": "所用吸附、催化或去除材料及其配方，含掺杂/负载信息。",
        "aliases": ["material", "材料", "adsorbent", "catalyst", "sorbent", "photocatalyst"],
        "is_gate": True,
        "kind": "text",
    },
    "method": {
        "label": "方法",
        "definition": "去除/合成/表征方法与关键设置（批次、光源、反应器类型）。",
        "aliases": ["method", "方法", "technique", "procedure"],
        "is_gate": False,
        "kind": "text",
    },
    "conditions": {
        "label": "实验条件",
        "definition": "pH、温度、投加量、初始浓度、时间、光源波长/功率等。",
        "aliases": ["conditions", "条件", "experimental_conditions", "parameters"],
        "is_gate": False,
        "kind": "text",
    },
    "metric": {
        "label": "评价指标口径",
        "definition": "报告的性能指标口径（去除率、吸附容量、速率常数、量子产率等）。",
        "aliases": ["metric", "指标", "performance_indicator", "indicator"],
        "is_gate": True,
        "kind": "text",
    },
    "units": {
        "label": "单位",
        "definition": "结果指标的单位，必须与口径一起记录，不得只留裸数值。",
        "aliases": ["units", "单位", "unit"],
        "is_gate": True,
        "kind": "unit",
    },
    "result": {
        "label": "主要结果值",
        "definition": "主要定量结果（数值 + 单位），随口径与条件记录。",
        "aliases": ["result", "结果", "outcome", "value", "reported_value"],
        "is_gate": False,
        "kind": "quantity",
    },
    "budget": {
        "label": "投加量/成本预算",
        "definition": "材料投加量或成本预算，用于判断两篇论文是否在相近剂量口径下可比。",
        "aliases": ["budget", "投加量", "dosage", "cost", "预算", "loading"],
        "is_gate": True,
        "kind": "quantity",
    },
    "data_source": {
        "label": "数据来源",
        "definition": "数据集、样本、合成批次与版本，随值记录以防混用不同来源。",
        "aliases": ["data_source", "数据", "dataset", "source", "sample"],
        "is_gate": False,
        "kind": "text",
    },
    "conclusion": {
        "label": "主要结论",
        "definition": "结论方向与强度（正向/负向/混合），不把强度误读为方向。",
        "aliases": ["conclusion", "结论", "finding"],
        "is_gate": False,
        "kind": "text",
    },
    "limitations": {
        "label": "局限性",
        "definition": "论文自述局限、适用边界与作者声明的不能外推之处。",
        "aliases": ["limitations", "局限", "limits", "caveats"],
        "is_gate": False,
        "kind": "text",
    },
}

GATE_FIELDS = ["task", "metric", "units", "material", "pollutant", "budget"]
CORE_FIELDS = list(FIELD_DICTIONARY.keys())
# 单元格四态：reported / not_reported / source_conflict / extraction_failed
CELL_STATUS_VALUES = {"reported", "not_reported", "source_conflict", "extraction_failed"}
RESULT_STATUS_VALUES = {"ok", "partial", "insufficient_evidence", "input_error"}

# 常见单位规范化表（键：小写无空格原文；值：规范单位）。
_UNIT_CANONICAL = {
    "%": "percent", "percent": "percent", "percentage": "percent",
    "mg/g": "mg_per_g", "mg g-1": "mg_per_g", "mg.g-1": "mg_per_g", "mg/gm": "mg_per_g",
    "g/l": "g_per_l", "g l-1": "g_per_l", "g/l⁻¹": "g_per_l",
    "mg/l": "mg_per_l", "mg l-1": "mg_per_l", "mg/dm3": "mg_per_l", "mg/dm³": "mg_per_l",
    "mol/l": "mol_per_l", "mol l-1": "mol_per_l",
    "min": "min", "mins": "min", "minute": "min", "minutes": "min",
    "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
    "nm": "nm", "µm": "um", "μm": "um", "um": "um",
    "ph": "ph",
    "°c": "deg_c", "c": "deg_c", "℃": "deg_c",
    "k": "kelvin",
    "mg": "mg", "g": "g",
}


def _canonical_unit(raw):
    if raw is None:
        return None
    key = str(raw).strip().lower().replace("µ", "u").replace("μ", "u").replace("℃", "c")
    key = re.sub(r"\s+", " ", key)
    if key in _UNIT_CANONICAL:
        return _UNIT_CANONICAL[key]
    key2 = key.replace(" ", "")
    if key2 in _UNIT_CANONICAL:
        return _UNIT_CANONICAL[key2]
    return None


def parse_quantity(raw):
    """尽力把 '95%'、'120 mg/g'、'1.5 g/L'、'30 min' 解析为 {value, unit, raw}。

    仅用于可比性门控与规范化提示，失败返回 None，绝不猜测。
    """
    if raw is None:
        return None
    s = str(raw).strip().replace("µ", "u").replace("μ", "u")
    if not s:
        return None
    m = re.match(
        r"^\s*(?:~|≈|<=|≥|≤|>=|<|>)?\s*"
        r"(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)"
        r"\s*(.*?)\s*$",
        s,
    )
    if not m:
        return None
    try:
        value = float(m.group(1))
    except ValueError:
        return None
    unit_raw = m.group(2).strip()
    unit = _canonical_unit(unit_raw)
    if unit is None and unit_raw:
        unit = re.sub(r"\s+", "_", unit_raw.lower())
    return {"value": value, "unit": unit, "raw": raw}


def empty_cell():
    return {
        "status": "not_reported",
        "value": None,
        "normalized_value": None,
        "unit": None,
        "dataset": None,
        "metric_definition": None,
        "evidence": [],
    }


def evidence_entry(paragraph_id=None, locator=None, quote=None, page=None):
    return {"paragraph_id": paragraph_id, "locator": locator, "quote": quote, "page": page}


def normalize_cell(field_key, cell):
    """按字段类型补 normalized_value，已有值不覆盖（尊重 Agent 显式规范化）。"""
    cell = dict(cell)
    cell.setdefault("status", "not_reported")
    cell.setdefault("value", None)
    cell.setdefault("normalized_value", None)
    cell.setdefault("unit", None)
    cell.setdefault("dataset", None)
    cell.setdefault("metric_definition", None)
    cell.setdefault("evidence", [])
    if cell.get("normalized_value") not in (None, ""):
        return cell
    kind = FIELD_DICTIONARY.get(field_key, {}).get("kind", "text")
    raw = cell.get("value")
    if kind == "unit":
        unit = _canonical_unit(raw)
        if unit:
            cell["normalized_value"] = unit
            if cell.get("unit") in (None, ""):
                cell["unit"] = unit
        elif raw is not None:
            cell["normalized_value"] = re.sub(r"\s+", " ", str(raw)).strip().lower()
    elif kind == "quantity":
        q = parse_quantity(raw)
        if q is not None:
            cell["normalized_value"] = ("%s:%g" % (q["unit"], q["value"])) if q["unit"] else ("%g" % q["value"])
            if cell.get("unit") in (None, "") and q["unit"]:
                cell["unit"] = q["unit"]
        elif raw is not None:
            cell["normalized_value"] = re.sub(r"\s+", " ", str(raw)).strip().lower()
    else:  # text
        if raw is not None:
            cell["normalized_value"] = re.sub(r"\s+", " ", str(raw)).strip().lower()
    return cell


def _sorted_evidence(evidence):
    items = [e for e in (evidence or []) if isinstance(e, dict)]
    return sorted(items, key=lambda e: (str(e.get("locator") or ""), str(e.get("quote") or "")))


def build_matrix(extractions):
    """把 Agent 填好的 extractions 规范化为确定性 comparison_matrix。"""
    rows = []
    for doc in (extractions or {}).get("documents", []):
        if not isinstance(doc, dict):
            continue
        cells = {}
        for f in CORE_FIELDS:
            raw = (doc.get("cells") or {}).get(f)
            cell = normalize_cell(f, raw) if isinstance(raw, dict) else empty_cell()
            cell["evidence"] = _sorted_evidence(cell.get("evidence"))
            cells[f] = cell
        rows.append({
            "source_document_id": doc.get("source_document_id"),
            "title": doc.get("title"),
            "cells": cells,
        })
    rows.sort(key=lambda r: str(r.get("source_document_id") or ""))
    return {
        "schema_version": SCHEMA_VERSION,
        "field_dictionary": FIELD_DICTIONARY,
        "rows": rows,
    }


def gate_signature(row):
    """六项门控字段的归一化签名；不可比/未报告用状态作占位，绝不合并。"""
    parts = []
    for f in GATE_FIELDS:
        cell = row.get("cells", {}).get(f) or empty_cell()
        nv = cell.get("normalized_value")
        if nv in (None, ""):
            parts.append("%s:%s" % (f, cell.get("status", "not_reported")))
        else:
            parts.append("%s:%s" % (f, nv))
    return tuple(parts)


def check_comparability(matrix):
    """两级对齐的第二级：按六项门控字段判定可比 / 可比子集 / 不可比。"""
    rows = matrix.get("rows", [])
    all_docs = [r["source_document_id"] for r in rows]
    groups = {}
    order = []
    for row in rows:
        sig = gate_signature(row)
        if sig not in groups:
            groups[sig] = []
            order.append(sig)
        groups[sig].append(row["source_document_id"])

    per_field = {}
    for f in GATE_FIELDS:
        by_value = {}
        for row in rows:
            cell = row.get("cells", {}).get(f) or empty_cell()
            nv = cell.get("normalized_value") or cell.get("status", "not_reported")
            by_value.setdefault(nv, []).append(row["source_document_id"])
        reported = {k: v for k, v in by_value.items()
                    if not str(k).endswith("not_reported")
                    and not str(k).endswith("extraction_failed")}
        per_field[f] = {
            "verdict": "aligned" if len(reported) <= 1 else "divergent",
            "distinct_values": sorted(str(k) for k in reported.keys()),
            "documents_by_value": reported,
        }

    group_table = []
    for i, sig in enumerate(order, 1):
        group_table.append({
            "group_id": "g%d" % i,
            "documents": groups[sig],
            "gate_signature": dict(zip(GATE_FIELDS, list(sig))),
        })

    def _sig_has_evidence(sig):
        # 至少一项门控字段有 reported 值，才算可比候选；全空签名不得判为 comparable。
        return any(not p.endswith(":not_reported") and not p.endswith(":extraction_failed") for p in sig)

    comparable_subsets = [groups[sig] for sig in order
                          if len(groups[sig]) >= 2 and _sig_has_evidence(sig)]
    isolated = [d for d in all_docs if not any(d in s for s in comparable_subsets)]

    if not comparable_subsets:
        verdict = "noncomparable"
    elif len(comparable_subsets) == 1 and len(comparable_subsets[0]) == len(all_docs):
        verdict = "comparable"
    else:
        verdict = "comparable_subset"

    return {
        "gate_fields": GATE_FIELDS,
        "verdict": verdict,
        "comparable_subsets": comparable_subsets,
        "isolated_documents": isolated,
        "group_table": group_table,
        "per_field": per_field,
        "do_not_pool": isolated,
    }


def detect_conflicts(matrix, comparable_subsets):
    """在可比子集内发现结论方向或结果值的分歧，交由 Agent 归因。"""
    conflicts = []
    for subset in comparable_subsets:
        for field in ("conclusion", "result"):
            by_value = {}
            for row in matrix.get("rows", []):
                if row["source_document_id"] not in subset:
                    continue
                cell = row.get("cells", {}).get(field) or empty_cell()
                if cell.get("status") != "reported":
                    continue
                nv = cell.get("normalized_value") or str(cell.get("value"))
                by_value.setdefault(nv, []).append(row["source_document_id"])
            reported = {k: sorted(v) for k, v in by_value.items() if v}
            if len(reported) >= 2:
                conflicts.append({
                    "id": "conflict-%d" % (len(conflicts) + 1),
                    "field": field,
                    "kind": "conclusion_difference" if field == "conclusion" else "result_difference",
                    "documents": sorted({d for v in reported.values() for d in v}),
                    "values": reported,
                    "cause": None,
                    "explanation": None,
                    "attribution_status": "unattributed",
                })
    return conflicts


def validate_evidence(matrix):
    """核对每个 reported 单元格都有 paragraph_id + locator + quote。"""
    issues = []
    for row in matrix.get("rows", []):
        for f in CORE_FIELDS:
            cell = row.get("cells", {}).get(f) or empty_cell()
            if cell.get("status") != "reported":
                continue
            evs = cell.get("evidence") or []
            if not evs:
                issues.append({"document": row["source_document_id"], "field": f,
                               "issue": "reported_without_evidence"})
                continue
            for ev in evs:
                if not ev.get("locator") or not ev.get("quote"):
                    issues.append({"document": row["source_document_id"], "field": f,
                                   "issue": "evidence_missing_locator_or_quote"})
                if not ev.get("paragraph_id"):
                    issues.append({"document": row["source_document_id"], "field": f,
                                   "issue": "evidence_missing_paragraph_id"})
    return issues


def collect_sources(matrix):
    """从各单元格证据聚合去重后的顶层 sources 数组。"""
    seen = set()
    out = []
    for row in matrix.get("rows", []):
        for f in CORE_FIELDS:
            cell = row.get("cells", {}).get(f) or empty_cell()
            for ev in cell.get("evidence", []):
                key = (str(row["source_document_id"]), str(ev.get("locator") or ""), str(ev.get("quote") or ""))
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "source_document_id": row["source_document_id"],
                    "paragraph_id": ev.get("paragraph_id"),
                    "locator": ev.get("locator"),
                    "quote": ev.get("quote"),
                    "page": ev.get("page"),
                })
    out.sort(key=lambda s: (str(s.get("source_document_id") or ""), str(s.get("locator") or "")))
    return out


def _cell_md(cell):
    st = cell.get("status", "not_reported")
    val = cell.get("value")
    if st == "not_reported":
        return "—"
    if st == "extraction_failed":
        return "✗ 提取失败"
    if st == "source_conflict":
        return "⚠ 冲突"
    text = "" if val is None else str(val)
    if cell.get("unit"):
        text = text + (" " + str(cell["unit"]) if text else str(cell["unit"]))
    return (text[:120] + "…") if len(text) > 120 else text


def build_report(case_id, status, matrix, comparability, conflicts, uncertainty):
    lines = []
    lines.append("# 多文档比较报告 — %s" % case_id)
    lines.append("")
    lines.append("- 状态：`%s`" % status)
    lines.append("- 文档数：%d" % len(matrix.get("rows", [])))
    lines.append("- 可比性判定：`%s`" % comparability.get("verdict"))
    lines.append("")
    lines.append("## 1. 可比性门控（六项）")
    lines.append("")
    lines.append("| 门控字段 | 判定 | 去重后的归一取值 |")
    lines.append("|---|---|---|")
    for f in GATE_FIELDS:
        pf = comparability.get("per_field", {}).get(f, {})
        vals = pf.get("distinct_values") or []
        lines.append("| %s（%s） | %s | %s |" % (
            FIELD_DICTIONARY[f]["label"], f, pf.get("verdict", ""),
            "; ".join(vals) if vals else "（无 reported 值）"))
    lines.append("")
    lines.append("## 2. 逐格对照表")
    lines.append("")
    header = ["source_document_id"] + CORE_FIELDS
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + " --- |" * len(header))
    for row in matrix.get("rows", []):
        cells = [str(row["source_document_id"])]
        for f in CORE_FIELDS:
            cells.append(_cell_md(row.get("cells", {}).get(f) or empty_cell()))
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("## 3. 冲突与分歧")
    lines.append("")
    if not conflicts:
        lines.append("无可比子集内的结论方向冲突或结果值分歧。")
    for c in conflicts:
        lines.append("- **%s**（`%s`）：文档 %s；取值 %s；归因=%s；解释=%s" % (
            c["field"], c["kind"], ", ".join(c["documents"]),
            "; ".join("%s→%s" % (k, ", ".join(v)) for k, v in c["values"].items()),
            c.get("cause") or "未归因", c.get("explanation") or "—"))
    lines.append("")
    lines.append("## 4. 未报告与低置信")
    lines.append("")
    if uncertainty.get("not_reported"):
        lines.append("- 未报告：")
        for it in uncertainty["not_reported"]:
            lines.append("  - %s" % json.dumps(it, ensure_ascii=False))
    if uncertainty.get("low_confidence"):
        lines.append("- 低置信：")
        for it in uncertainty["low_confidence"]:
            lines.append("  - %s" % json.dumps(it, ensure_ascii=False))
    if not uncertainty.get("not_reported") and not uncertainty.get("low_confidence"):
        lines.append("无。")
    lines.append("")
    return "\n".join(lines)


def build_csv(matrix):
    import io
    buf = io.StringIO()
    import csv
    writer = csv.writer(buf, lineterminator="\n")
    header = ["source_document_id", "field", "status", "value", "unit", "locator", "paragraph_id", "quote"]
    writer.writerow(header)
    for row in matrix.get("rows", []):
        for f in CORE_FIELDS:
            cell = row.get("cells", {}).get(f) or empty_cell()
            evs = cell.get("evidence") or []
            first = evs[0] if evs else {}
            writer.writerow([
                row["source_document_id"], f, cell.get("status"),
                cell.get("value") if cell.get("value") is not None else "",
                cell.get("unit") or "",
                first.get("locator") or "",
                first.get("paragraph_id") or "",
                first.get("quote") or "",
            ])
    return buf.getvalue()


def verify_result(result, contract):
    """核对 result.json 是否符合输出契约，返回 (ok, errors)。"""
    errors = []
    if not isinstance(result, dict):
        return False, ["result is not an object"]
    if not result.get("case_id"):
        errors.append("missing case_id")
    if result.get("status") not in RESULT_STATUS_VALUES:
        errors.append("invalid status: %r" % result.get("status"))
    for k in (contract or {}):
        if k not in result:
            errors.append("missing contract field: %s" % k)
    if not isinstance(result.get("sources"), list):
        errors.append("sources must be a list")
    u = result.get("uncertainty") or {}
    for k in ("not_reported", "conflicts", "low_confidence"):
        if not isinstance(u.get(k), list):
            errors.append("uncertainty.%s must be a list" % k)
    if not isinstance(result.get("change_log"), list):
        errors.append("change_log must be a list")
    if "comparison_matrix" not in result:
        errors.append("missing comparison_matrix")
    return (len(errors) == 0), errors


# ---------------------------------------------------------------------------
# 确定性序列化：递归排序键，保证字节级一致。
# ---------------------------------------------------------------------------
def _stable(obj):
    if isinstance(obj, dict):
        return {str(k): _stable(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, list):
        return [_stable(v) for v in obj]
    if isinstance(obj, float):
        # 规范化 NaN/Inf，避免不同 Python 输出不一致。
        import math
        if math.isnan(obj):
            return None
        if math.isinf(obj):
            return "Infinity" if obj > 0 else "-Infinity"
        return obj
    return obj


def stable_dumps(obj):
    return json.dumps(_stable(obj), ensure_ascii=False, indent=2)
