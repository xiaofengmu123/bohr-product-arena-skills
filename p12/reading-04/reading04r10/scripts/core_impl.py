# -*- coding: utf-8 -*-
"""sci-multi-doc-compare 核心引擎。

设计取舍（相对通用 PDF 版式解析 Skill 的差异）：
- 中间表示是「逐篇 document_record -> 统一 comparison_matrix」的两级结构，
  而不是「版式块 -> 单文档全文」的单文档结构；
- 校验顺序是「抽取 -> 对齐 -> 可比性判定 -> 冲突归因 -> 结构校验」，
  可比性判定发生在任何定量合成之前；
- 所有函数纯数据进出：无文件 I/O、无随机数、无全局可变状态，同输入必同输出。

本模块只用 Python 标准库。
"""
from __future__ import annotations

import datetime
import re

# ---------- 状态常量 ----------
OK = "ok"
PARTIAL = "partial"
INSUFFICIENT = "insufficient_evidence"
INPUT_ERROR = "input_error"
ALLOWED_STATUS = (OK, PARTIAL, INSUFFICIENT, INPUT_ERROR)

REPORTED = "reported"
NOT_REPORTED = "not_reported"
CONFLICT = "source_conflict"
EXTRACTION_FAILED = "extraction_failed"
ALLOWED_CELL_STATUS = (REPORTED, NOT_REPORTED, CONFLICT, EXTRACTION_FAILED)

# 组织方 revision v2 明确要求的可比性维度
COMPARABILITY_DIMS = ("task", "metric", "units", "material", "pollutant", "budget")

# ---------- 统一字段字典（与 references/field_dictionary.md 保持一致） ----------
# comparability_dimension 非空表示该字段参与六维可比性判定。
FIELD_DEFS = [
    {"id": "paper_title", "group": "identity", "label": "论文标题", "type": "text", "comparability_dimension": None, "required": True},
    {"id": "authors", "group": "identity", "label": "作者", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "year", "group": "identity", "label": "发表年份", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "venue", "group": "identity", "label": "发表刊物/会议", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "doi", "group": "identity", "label": "DOI", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "research_object", "group": "scope", "label": "研究对象/材料体系", "type": "text", "comparability_dimension": None, "required": True},
    {"id": "research_task", "group": "scope", "label": "研究任务/目标", "type": "text", "comparability_dimension": "task", "required": True},
    {"id": "dataset_source", "group": "data", "label": "数据来源/合成方式", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "dataset_version", "group": "data", "label": "数据集版本", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "sample_size", "group": "data", "label": "样本量/重复数", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "split_method", "group": "data", "label": "数据划分/分组方式", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "method", "group": "method", "label": "方法/模型/工艺", "type": "text", "comparability_dimension": None, "required": True},
    {"id": "baseline", "group": "method", "label": "基线/对照设置", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "material", "group": "method", "label": "材料/吸附剂/催化剂", "type": "text", "comparability_dimension": "material", "required": False},
    {"id": "pollutant", "group": "method", "label": "污染物/染料/目标物", "type": "text", "comparability_dimension": "pollutant", "required": False},
    {"id": "conditions", "group": "method", "label": "实验条件(pH/温度/时间/浓度)", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "metric", "group": "metric", "label": "评价指标", "type": "text", "comparability_dimension": "metric", "required": True},
    {"id": "metric_value", "group": "metric", "label": "指标数值", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "unit", "group": "metric", "label": "单位", "type": "text", "comparability_dimension": "units", "required": False},
    {"id": "metric_spec", "group": "metric", "label": "指标口径/公式/定义", "type": "text", "comparability_dimension": None, "required": False},
    {"id": "budget", "group": "metric", "label": "预算/用量/剂量/成本", "type": "text", "comparability_dimension": "budget", "required": False},
    {"id": "main_conclusion", "group": "conclusion", "label": "主要结论", "type": "text", "comparability_dimension": None, "required": True},
    {"id": "conclusion_direction", "group": "conclusion", "label": "结论方向(positive/negative/neutral/mixed)", "type": "enum", "comparability_dimension": None, "required": False},
    {"id": "conclusion_strength", "group": "conclusion", "label": "结论强度(strong/moderate/weak)", "type": "enum", "comparability_dimension": None, "required": False},
    {"id": "limitation", "group": "conclusion", "label": "局限性", "type": "text", "comparability_dimension": None, "required": False},
]

FIELD_INDEX = {f["id"]: f for f in FIELD_DEFS}
FIELD_IDS = [f["id"] for f in FIELD_DEFS]
COMPARABILITY_FIELDS = [f["id"] for f in FIELD_DEFS if f.get("comparability_dimension")]


def utcnow_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def empty_cell(status=NOT_REPORTED):
    """构造一个空证据单元格：value/status/locator/quote/unit/dataset/metric_spec/note。"""
    return {
        "value": None,
        "status": status,
        "locator": None,
        "quote": None,
        "unit": None,
        "dataset": None,
        "metric_spec": None,
        "note": None,
    }


def coerce_cell(cell):
    """把外部填写的单元格规整为已知键、合法状态的证据单元格（丢弃未知键）。"""
    if not isinstance(cell, dict):
        return empty_cell()
    out = empty_cell()
    for key in out:
        if key in cell:
            out[key] = cell[key]
    if out["status"] not in ALLOWED_CELL_STATUS:
        out["status"] = NOT_REPORTED
    return out


def normalize(value):
    """归一化取值，仅用于确定性比较；原始记录不做任何改写。"""
    if value is None:
        return None
    text = str(value).replace("\u00a0", " ")
    text = re.sub(r"\s+", " ", text).strip().lower()
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)  # 去千分位逗号
    return text


def build_matrix_skeleton(doc_ids):
    """按统一字段字典与文档 id 建立空矩阵。"""
    documents = [{"source_document_id": str(d), "document_file": None} for d in doc_ids]
    rows = []
    for field in FIELD_DEFS:
        cells = {str(d): empty_cell() for d in doc_ids}
        rows.append({
            "field_id": field["id"],
            "group": field["group"],
            "label": field["label"],
            "type": field["type"],
            "comparability_dimension": field.get("comparability_dimension"),
            "required": field.get("required", False),
            "cells": cells,
        })
    return {"field_defs": FIELD_DEFS, "documents": documents, "rows": rows}


def align_records(records, doc_ids):
    """两级对齐的第 2 级：把逐篇 document_record 对齐进统一矩阵。

    records: {source_document_id: {"document_file": ..., "extraction": {field_id: cell}}}
    """
    matrix = build_matrix_skeleton(doc_ids)
    file_map = {}
    for doc_id in doc_ids:
        rec = records.get(str(doc_id))
        if isinstance(rec, dict):
            file_map[str(doc_id)] = rec.get("document_file")
    for entry in matrix["documents"]:
        entry["document_file"] = file_map.get(entry["source_document_id"])
    for row in matrix["rows"]:
        field_id = row["field_id"]
        for doc_id in doc_ids:
            rec = records.get(str(doc_id))
            extraction = rec.get("extraction", {}) if isinstance(rec, dict) else {}
            row["cells"][str(doc_id)] = coerce_cell(extraction.get(field_id))
    return matrix


def test_comparability(matrix):
    """六维可比性判定：同维字段取 reported 且非空的值做一致性检查。"""
    dimensions = {}
    for row in matrix["rows"]:
        dim = row.get("comparability_dimension")
        if not dim:
            continue
        cells = row["cells"]
        reported = {
            doc_id: cell
            for doc_id, cell in cells.items()
            if cell.get("status") == REPORTED and normalize(cell.get("value")) not in (None, "")
        }
        missing = sorted(set(cells) - set(reported))
        if len(reported) < 2:
            verdict = "insufficient"
        else:
            distinct = {normalize(cell.get("value")) for cell in reported.values()}
            verdict = "comparable" if len(distinct) == 1 else "noncomparable"
        if verdict == "comparable":
            basis = "reported values are identical"
        elif verdict == "noncomparable":
            basis = "reported values differ across documents"
        else:
            basis = "fewer than two documents report this dimension"
        dimensions[dim] = {
            "field_id": row["field_id"],
            "verdict": verdict,
            "reported_in": sorted(reported),
            "missing_in": missing,
            "values": {doc_id: reported[doc_id].get("value") for doc_id in sorted(reported)},
            "basis": basis,
        }
    return {"dimensions": dimensions, "synthesis_gate": synthesis_gate(dimensions)}


def synthesis_gate(dimensions):
    """合成门控：material/pollutant 不可比即禁止定量合成（不混合不同数据集/染料）。"""
    noncomparable = sorted(d for d, v in dimensions.items() if v["verdict"] == "noncomparable")
    insufficient = sorted(d for d, v in dimensions.items() if v["verdict"] == "insufficient")
    hard = [d for d in ("material", "pollutant") if dimensions.get(d, {}).get("verdict") == "noncomparable"]
    if hard or noncomparable:
        verdict = "blocked"
        pooling = "not_allowed"
    elif insufficient:
        verdict = "restricted"
        pooling = "partial"
    else:
        verdict = "allowed"
        pooling = "allowed"
    if hard:
        reason = "material 或 pollutant 取值不同，禁止混合不同数据集/染料；不可比维度：" + ", ".join(noncomparable)
    elif noncomparable:
        reason = "存在取值不同的可比性维度：" + ", ".join(noncomparable)
    elif insufficient:
        reason = "存在报告不足的可比性维度：" + ", ".join(insufficient)
    else:
        reason = "六维可比性均一致或满足比较前提"
    return {
        "verdict": verdict,
        "quantitative_pooling": pooling,
        "noncomparable_dimensions": noncomparable,
        "insufficient_dimensions": insufficient,
        "reason": reason,
    }


def detect_conflicts(matrix):
    """冲突检测：同一字段在多篇文档中均 reported 但归一化取值不同。"""
    conflicts = []
    for row in matrix["rows"]:
        cells = row["cells"]
        reported = {
            doc_id: cell
            for doc_id, cell in cells.items()
            if cell.get("status") == REPORTED and normalize(cell.get("value")) not in (None, "")
        }
        if len(reported) < 2:
            continue
        groups = {}
        for doc_id, cell in reported.items():
            groups.setdefault(normalize(cell.get("value")), []).append(doc_id)
        if len(groups) > 1:
            conflicts.append({
                "field_id": row["field_id"],
                "kind": "value_mismatch",
                "across": sorted(reported),
                "values": [
                    {
                        "source_document_id": doc_id,
                        "value": cells[doc_id].get("value"),
                        "locator": cells[doc_id].get("locator"),
                        "quote": cells[doc_id].get("quote"),
                    }
                    for doc_id in sorted(reported)
                ],
                "candidate_attribution": {
                    "dimension": row.get("comparability_dimension") or row["field_id"],
                    "explanation": None,
                },
            })
    return conflicts


def make_skeleton(case_id, contract_fields, doc_ids=None):
    """构建 result.json 骨架；doc_ids 为空时 comparison_matrix 置 None。"""
    now = utcnow_iso()
    result = {
        "case_id": str(case_id),
        "status": PARTIAL,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "limitations": [],
        "runtime": {"started_at": now, "updated_at": now},
        "comparison_matrix": build_matrix_skeleton(doc_ids) if doc_ids else None,
        "comparability": None,
        "conflicts": [],
        "change_log": [{"at": now, "event": "bootstrap", "detail": "落盘 result.json 骨架（partial）"}],
    }
    for key in contract_fields:
        result.setdefault(key, None)
    return result


def validate_result(result, contract_fields=None):
    """校验 result.json 结构与证据完整性；返回 (errors, warnings)。"""
    errors, warnings = [], []
    if not isinstance(result, dict):
        return ["result 不是 JSON 对象"], []
    if not result.get("case_id"):
        errors.append("缺少 case_id")
    if result.get("status") not in ALLOWED_STATUS:
        errors.append("status 非法: %r" % (result.get("status"),))
    for key in (contract_fields or []):
        if key not in result:
            errors.append("缺少 output_contract 字段: %s" % key)
    for key in ("sources", "change_log"):
        if not isinstance(result.get(key), list):
            errors.append("%s 必须是数组" % key)
    uncertainty = result.get("uncertainty") or {}
    for key in ("not_reported", "conflicts", "low_confidence"):
        if not isinstance(uncertainty.get(key), list):
            errors.append("uncertainty.%s 必须是数组" % key)
    matrix = result.get("comparison_matrix")
    if isinstance(matrix, dict):
        if not isinstance(matrix.get("rows"), list):
            errors.append("comparison_matrix.rows 必须是数组")
        else:
            for row in matrix["rows"]:
                for doc_id, cell in (row.get("cells") or {}).items():
                    if cell.get("status") == REPORTED:
                        if not cell.get("quote"):
                            warnings.append("%s@%s 已 reported 但缺逐字 quote" % (row.get("field_id"), doc_id))
                        if not cell.get("locator"):
                            warnings.append("%s@%s 已 reported 但缺 locator" % (row.get("field_id"), doc_id))
    return errors, warnings
