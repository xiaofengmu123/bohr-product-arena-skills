#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py —— 阶段 0：发现输入、解析任务书、落盘 result.json 骨架。

用途：
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

行为（确定性、无随机成分）：
    1. 扫描输入目录，识别 case.json / comparison-workorder.json / task.md 与语料文档；
    2. 解析任务书，提取 case_id、output_contract 字段、文档清单与字段定义；
    3. 写入一版合法的 result.json 骨架（所有契约字段先置 null/[]），并写 manifest.json。
任何输入异常都返回退出码 0 并写出合法骨架（诚实降级），不抛未捕获异常。
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

VERSION = "1.0.0"
SCRIPT = "bootstrap.py"

# 统一字段字典（workorder 未给字段定义时的缺省值）。
DEFAULT_FIELDS = {
    "study_object": {
        "label": "研究对象",
        "definition": "论文研究的具体对象/体系/人群",
        "value_rule": "取摘要或方法节首个明确对象表述，含物种/材料/人群界定",
    },
    "data_source": {
        "label": "数据来源",
        "definition": "数据集/语料/实验样本来源",
        "value_rule": "含数据集名称、版本、样本量、划分方式",
    },
    "method": {
        "label": "方法设置",
        "definition": "核心方法与模型/基线",
        "value_rule": "含模型名、基线、关键超参与训练/处理流程",
    },
    "conditions": {
        "label": "实验条件",
        "definition": "对照设置、环境或处理条件",
        "value_rule": "含对照组、剂量、温度、时间等可对齐条件",
    },
    "metric": {
        "label": "评价指标",
        "definition": "主要评价指标及计算口径",
        "value_rule": "含指标名、计算口径、单位",
    },
    "conclusion": {
        "label": "主要结论",
        "definition": "结论方向与强度",
        "value_rule": "保留方向（正/负/无差异）与强度表述，不放大",
    },
    "limitations": {
        "label": "局限性",
        "definition": "作者自述局限或适用范围",
        "value_rule": "取 discussion/limitations 原文，无则 not_reported",
    },
}

# 可比性六维（v2 合同明确要求逐维判定后才允许定量综合）。
COMPARABILITY_DIMS = ["task", "metric", "units", "material", "pollutant", "budget"]

VALID_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")

TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".json", ".csv", ".tsv", ".xml", ".html"}

# 任务元信息文件（不是语料文档，不进比较矩阵）。
TASK_META_FILES = {
    "case.json",
    "task.md",
    "comparison-workorder.json",
    "comparison_workorder.json",
    "output_contract.json",
}


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_bytes(path, limit=2 * 1024 * 1024):
    """读取文件字节；超过 limit 返回 None（超限跳过）。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    if size > limit:
        return None
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def read_text_robust(path):
    """按 utf-8-sig 容错读取文本；失败返回 None。"""
    data = read_bytes(path)
    if data is None:
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def read_json_robust(path):
    """容错读取 JSON；坏 JSON 返回 None。"""
    text = read_text_robust(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def is_pdf(path):
    head = read_bytes(path, limit=64)
    return bool(head) and head.startswith(b"%PDF-")


def scan_input(input_dir):
    """扫描输入目录，返回 (files, manifest_documents)。"""
    files = []
    documents = []
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            lower = name.lower()
            kind = "other"
            if is_pdf(full):
                kind = "pdf"
            elif lower.endswith(tuple(TEXT_EXTENSIONS)):
                kind = "text"
            files.append({"path": full, "rel": rel, "name": name, "kind": kind})
            is_task_meta = name.lower() in TASK_META_FILES
            if kind in ("pdf", "text") and not is_task_meta:
                documents.append({"path": full, "rel": rel, "kind": kind})
    return files, documents


def find_first(files, *basenames):
    for b in basenames:
        for f in files:
            if f["name"] == b:
                return f
    return None


def _as_str(v):
    if v is None:
        return None
    if isinstance(v, str):
        return v
    return str(v)


def _contract_fields_from(obj):
    """从任意结构里提取 output_contract 字段名（保序去重）。"""
    fields = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, dict):
                fields.extend(_contract_fields_from(v))
            else:
                fields.append(k)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                if "key" in item and isinstance(item["key"], str):
                    fields.append(item["key"])
                elif "name" in item and isinstance(item["name"], str):
                    fields.append(item["name"])
                else:
                    fields.extend(_contract_fields_from(item))
            elif isinstance(item, str):
                fields.append(item)
    return fields


def _ordered_unique(items):
    seen = set()
    out = []
    for x in items:
        if x is not None and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def parse_workorder(files, input_dir):
    """解析任务书：优先 comparison-workorder.json，回退 case.json / task.md。"""
    result = {
        "source": None,
        "case_id": None,
        "workorder_id": None,
        "contract_fields": [],
        "document_ids": [],
        "fields": None,
    }
    wo_file = find_first(files, "comparison-workorder.json")
    case_file = find_first(files, "case.json")
    task_file = find_first(files, "task.md")

    wo = None
    source_file = None
    if wo_file is not None:
        wo = read_json_robust(wo_file["path"])
        if wo is not None:
            source_file = wo_file
            result["source"] = "comparison-workorder.json"
    if wo is None and case_file is not None:
        wo = read_json_robust(case_file["path"])
        if wo is not None:
            source_file = case_file
            result["source"] = "case.json"

    if isinstance(wo, dict):
        result["case_id"] = _as_str(wo.get("case_id") or wo.get("caseId") or wo.get("id"))
        result["workorder_id"] = _as_str(
            wo.get("workorder_id") or wo.get("workorderId") or wo.get("task_id")
        )
        # output_contract：优先取显式键，否则整表字段。
        oc = wo.get("output_contract") or wo.get("outputContract") or wo.get("contract")
        if isinstance(oc, dict):
            result["contract_fields"] = _ordered_unique(list(oc.keys()))
        elif isinstance(oc, list):
            result["contract_fields"] = _ordered_unique(_contract_fields_from(oc))
        # 文档清单。
        docs = wo.get("documents") or wo.get("corpus") or wo.get("papers") or wo.get("sources")
        if isinstance(docs, list):
            for d in docs:
                if isinstance(d, dict):
                    did = d.get("source_document_id") or d.get("document_id") or d.get("id") or d.get("file")
                    if did is not None:
                        result["document_ids"].append(_as_str(did))
                elif isinstance(d, str):
                    result["document_ids"].append(d)
        result["document_ids"] = _ordered_unique(result["document_ids"])
        # 字段定义（字段字典）。
        fd = wo.get("fields") or wo.get("field_definitions") or wo.get("comparison_fields") or wo.get("dimensions")
        if isinstance(fd, dict):
            result["fields"] = fd
        elif isinstance(fd, list):
            tmp = {}
            for item in fd:
                if isinstance(item, dict) and ("key" in item or "name" in item):
                    k = item.get("key") or item.get("name")
                    tmp[_as_str(k)] = {kk: vv for kk, vv in item.items() if kk not in ("key", "name")}
                elif isinstance(item, str):
                    tmp[item] = {}
            if tmp:
                result["fields"] = tmp

    # 字段定义缺失时用缺省字典。
    if not result["fields"]:
        result["fields"] = DEFAULT_FIELDS

    # case_id 兜底：从文件名/工作目录推导不靠谱，保留 None 交给调用方标记。
    if result["case_id"] is None and isinstance(wo, dict):
        for key in ("case_id", "caseId", "challenge_id", "challengeId"):
            if wo.get(key):
                result["case_id"] = _as_str(wo.get(key))
                break

    # 任务说明文件存在性。
    result["task_file"] = task_file["rel"] if task_file else None
    return result, wo, source_file


def build_skeleton(parsed, documents, contract_fields, status, errors, degradations):
    """构造 result.json 骨架。"""
    fields = parsed["fields"] or DEFAULT_FIELDS
    field_keys = list(fields.keys())

    # 契约字段缺省 answer；未知字段全部保留为空值。
    contract = {}
    for k in contract_fields:
        contract[k] = None
    if not contract:
        contract = {"answer": None}

    comparability = {}
    for dim in COMPARABILITY_DIMS:
        comparability[dim] = {
            "comparable": None,
            "basis": None,
            "evidence": {},
            "note": None,
        }

    evidence_map = {}
    for fk in field_keys:
        evidence_map[fk] = {}

    skeleton = {
        "case_id": parsed["case_id"],
        "workorder_id": parsed["workorder_id"],
        "status": status,
        "task_source": parsed["source"],
        "task_file": parsed["task_file"],
    }
    skeleton.update(contract)
    skeleton.update({
        "comparison_matrix": {
            "field_definitions": fields,
            "rows": [],
            "comparability": comparability,
            "synthesis_decision": {
                "allowed": None,
                "reason": None,
                "comparable_subset": [],
                "excluded": [],
            },
        },
        "consistency": {
            "judgments": [],
            "conflicts": [],
        },
        "evidence_map": evidence_map,
        "sources": [],
        "uncertainty": {
            "not_reported": [],
            "conflicts": [],
            "low_confidence": [],
        },
        "pending_human": [],
        "limitations": [],
        "errors": errors,
        "degradations": degradations,
        "runtime": {
            "script": SCRIPT,
            "version": VERSION,
            "started_at": _utc_now(),
        },
        "change_log": [
            {
                "at": _utc_now(),
                "step": "bootstrap",
                "action": "skeleton",
                "note": "阶段 0 落盘结果骨架；字段值待增量填充",
            }
        ],
    })
    return skeleton


def write_json(path, obj):
    """确定性写 JSON：UTF-8、无 BOM、排序键、两空格缩进。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def run(input_dir, output_dir, work_dir):
    errors = []
    degradations = []
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    files, documents = scan_input(input_dir)
    if not files:
        errors.append("empty_input_directory")

    parsed, wo, source_file = parse_workorder(files, input_dir)

    contract_fields = parsed["contract_fields"]
    status = "partial"

    # 降级判定。
    if wo is None and not files:
        status = "insufficient_evidence"
        degradations.append("no_workorder_and_no_input")
    elif wo is None:
        status = "input_error"
        errors.append("workorder_missing_or_bad_json")
    elif parsed["case_id"] is None:
        degradations.append("case_id_missing")
    if len(documents) < 2:
        status = "insufficient_evidence" if status != "input_error" else status
        degradations.append("fewer_than_two_corpus_documents")
        parsed["uncertainty_note"] = "single_paper_summary_does_not_satisfy_comparison"

    skeleton = build_skeleton(parsed, documents, contract_fields, status, errors, degradations)

    # 语料文档记入 sources（每篇一个占位，未提取 quote）。
    for d in documents:
        skeleton["sources"].append({
            "source_document_id": os.path.splitext(os.path.basename(d["rel"]))[0],
            "type": d["kind"],
            "path": d["rel"],
            "locator": None,
            "quote": None,
        })

    if len(documents) < 2:
        skeleton["uncertainty"]["not_reported"].append(
            "corpus_documents: found %d; at least 2 required for comparison" % len(documents)
        )

    result_path = os.path.join(output_dir, "result.json")
    try:
        write_json(result_path, skeleton)
    except OSError as exc:
        # 写盘失败：最小合法产物。
        minimal = {
            "case_id": parsed["case_id"],
            "status": "input_error",
            "limitations": ["result_write_failed: %s" % exc],
            "sources": [],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "change_log": [{"at": _utc_now(), "step": "bootstrap", "action": "minimal_fallback"}],
        }
        write_json(result_path, minimal)

    manifest = {
        "generated_by": SCRIPT,
        "version": VERSION,
        "case_id": parsed["case_id"],
        "workorder_id": parsed["workorder_id"],
        "task_source": parsed["source"],
        "contract_fields": contract_fields,
        "field_keys": list((parsed["fields"] or DEFAULT_FIELDS).keys()),
        "documents": documents,
        "files": files,
        "errors": errors,
        "degradations": degradations,
    }
    try:
        write_json(os.path.join(work_dir, "manifest.json"), manifest)
    except OSError:
        pass

    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="发现输入并落盘 result.json 骨架（阶段 0）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("--input", default="/input", help="输入目录")
    ap.add_argument("--output", default="/app/output", help="产物目录")
    ap.add_argument("--work", default="/app/work", help="临时工作目录")
    args = ap.parse_args(argv)
    return run(args.input, args.output, args.work)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # 兜底：任何异常也尝试落最小合法产物。
        try:
            out = os.environ.get("BOOTSTRAP_OUTPUT", "/app/output")
            os.makedirs(out, exist_ok=True)
            minimal = {
                "case_id": None,
                "status": "input_error",
                "limitations": ["uncaught_exception: %s" % exc],
                "sources": [],
                "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
                "change_log": [{"at": _utc_now(), "step": "bootstrap", "action": "crash_fallback"}],
            }
            write_json(os.path.join(out, "result.json"), minimal)
        except Exception:
            pass
        sys.exit(0)
