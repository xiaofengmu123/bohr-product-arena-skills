#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 多文档比较 Skill 的早落盘脚手架。

职责：
  1. 扫描输入目录，识别 case.json / task.md / comparison-workorder.json 与语料 PDF/图片；
  2. 读取 output_contract 与论文清单；
  3. 立即写出一份合法的 partial result.json 骨架（前 3 分钟早落盘的核心），
     以及 /app/work/manifest.json；
  4. 对缺文件、坏 JSON、坏编码等情况诚实降级，绝不留下空产物。

仅依赖 Python 标准库。运行结果确定性（排序、固定键序、无随机成分）。
"""

import argparse
import json
import os
import sys
import time

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
COMPARABILITY_DIMS = ("task", "metric", "units", "material", "pollutant", "budget")
DEFAULT_FIELDS = [
    "task", "material", "pollutant", "dataset", "method",
    "conditions", "metric", "units", "budget", "conclusion", "limitations",
]
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log(msg):
    print(msg, file=sys.stderr)


def _empty_cell(doc_id, field):
    return {
        "field": field,
        "value": None,
        "unit": None,
        "metric_def": None,
        "source_document_id": doc_id,
        "paragraph_id": None,
        "page": None,
        "locator": None,
        "quote": None,
        "extraction_status": "not_reported",
    }


def _read_text(path):
    """utf-8-sig 容错读取；二进制内容不读入内存。"""
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def _is_pdf(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


def _is_image(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return False
    return head[:8] == b"\x89PNG\r\n\x1a\n" or head[:3] == b"\xff\xd8\xff"


def _load_json(path, errors, degradations):
    """容错 JSON 读取；坏 JSON/坏编码返回 None 并记录。"""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        errors.append("bad_json:%s:%s" % (os.path.basename(path), exc))
        degradations.append("skipped_bad_json:%s" % os.path.basename(path))
        return None
    except Exception as exc:  # noqa: BLE001 — 降级兜底，不允许进程崩溃
        errors.append("read_error:%s:%s" % (os.path.basename(path), exc))
        degradations.append("skipped_unreadable:%s" % os.path.basename(path))
        return None


def _walk_files(input_dir):
    files = []
    if not os.path.isdir(input_dir):
        return files
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        for name in sorted(names):
            files.append(os.path.join(root, name))
    return files


def _discover(input_dir, errors, degradations):
    """识别 case.json / task.md / workorder / 语料文档。"""
    case_path = task_path = workorder_path = None
    docs = []
    for path in _walk_files(input_dir):
        base = os.path.basename(path)
        if base == "case.json" and case_path is None:
            case_path = path
            continue
        if base == "task.md" and task_path is None:
            task_path = path
            continue
        if base == "comparison-workorder.json" and workorder_path is None:
            workorder_path = path
            continue
        if _is_pdf(path):
            size = os.path.getsize(path)
            if size > MAX_FILE_BYTES:
                degradations.append("skipped_oversize:%s" % base)
                continue
            docs.append({"path": path, "kind": "pdf", "bytes": size})
            continue
        if _is_image(path):
            docs.append({"path": path, "kind": "image", "bytes": os.path.getsize(path)})
            continue
        if base.lower().endswith((".md", ".txt", ".json")):
            docs.append({"path": path, "kind": "text", "bytes": os.path.getsize(path)})
    return case_path, task_path, workorder_path, docs


def _find_workorder(files):
    """兼容 workorder 可能用别的文件名：按字段识别。"""
    for path in files:
        base = os.path.basename(path)
        if base == "comparison-workorder.json":
            return path
        if base.lower().endswith(".json"):
            data = _load_json(path, [], [])
            if isinstance(data, dict) and any(
                k in data for k in ("source_document_id", "papers", "documents", "corpus", "compare_fields")
            ):
                return path
    return None


def _paper_ids(workorder):
    """从 workorder 提取 source_document_id 清单（多种键兼容）。"""
    ids = []
    if not isinstance(workorder, dict):
        return ids
    for key in ("papers", "documents", "corpus"):
        items = workorder.get(key)
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict) and it.get("source_document_id"):
                    ids.append(str(it["source_document_id"]))
                elif isinstance(it, str):
                    ids.append(it)
    # 顶层直接给出清单
    direct = workorder.get("source_document_id")
    if isinstance(direct, list):
        ids.extend(str(x) for x in direct)
    elif direct is not None:
        ids.append(str(direct))
    # 去重保序
    seen, out = set(), []
    for i in ids:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _output_contract_fields(case):
    """从 case.json 提取 output_contract 的字段名；缺省为 answer。"""
    if isinstance(case, dict):
        oc = case.get("output_contract")
        if isinstance(oc, dict):
            return list(oc.keys())
        if isinstance(oc, list):
            return [str(x) for x in oc]
    return ["answer"]


def _build_skeleton(case, workorder, docs, errors, degradations, case_bad=False, case_missing=False):
    now = _now()
    case_id = ""
    status = "partial"
    limitations = []

    if case_bad:
        status = "input_error"
        limitations.append("bad_case_json")
    elif case_missing and not docs:
        status = "insufficient_evidence"
        limitations.append("empty_input")
    elif isinstance(case, dict) and case.get("case_id") is not None:
        case_id = str(case["case_id"])
    else:
        status = "input_error"
        limitations.append("missing_case_id")

    fields = _output_contract_fields(case)
    contract = {f: None for f in fields}

    paper_ids = _paper_ids(workorder)
    if not paper_ids and status == "partial":
        status = "insufficient_evidence"
        limitations.append("missing_paper_list")

    # 可比性六项初值：全部 unreported
    comparability = {d: {"verdict": "unreported", "reason": "pending", "papers": list(paper_ids)} for d in COMPARABILITY_DIMS}

    matrix = []
    for doc_id in paper_ids:
        row = {
            "source_document_id": doc_id,
            "cells": [_empty_cell(doc_id, f) for f in DEFAULT_FIELDS],
        }
        matrix.append(row)

    result = {
        "case_id": case_id,
        "status": status,
        **contract,
        "comparison_matrix": matrix,
        "comparability": comparability,
        "consistency": {
            "verdict": "unreported",
            "pairs": [],
            "attributions": [],
            "rationale": "pending",
        },
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
        "runtime": {"bootstrap_at": now, "phase": 0, "python": sys.version.split()[0]},
        "change_log": [
            {"at": now, "phase": 0, "action": "bootstrap_partial_skeleton", "detail": "早落盘 partial 骨架"}
        ],
    }
    return result


def _build_manifest(case_path, task_path, workorder_path, docs, result):
    return {
        "case_path": case_path,
        "task_path": task_path,
        "workorder_path": workorder_path,
        "documents": docs,
        "case_id": result["case_id"],
        "status": result["status"],
        "fields": DEFAULT_FIELDS,
        "paper_ids": [row["source_document_id"] for row in result["comparison_matrix"]],
        "created_at": result["runtime"]["bootstrap_at"],
    }


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="多文档比较 Skill 早落盘脚手架：写 partial result.json 骨架与 manifest.json"
    )
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--output", default="/app/output", help="产物目录（默认 /app/output）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    args = parser.parse_args(argv)

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    errors, degradations = [], []
    files = _walk_files(args.input)
    case_path, task_path, workorder_path, docs = _discover(args.input, errors, degradations)

    if workorder_path is None:
        workorder_path = _find_workorder(files)

    case = _load_json(case_path, errors, degradations) if case_path else None
    case_bad = case_path is not None and case is None
    case_missing = case_path is None
    workorder = _load_json(workorder_path, errors, degradations) if workorder_path else None

    # workorder 缺失属材料不足，但仍落盘合法骨架
    if workorder is None and not docs:
        degradations.append("missing_workorder_and_corpus")

    result = _build_skeleton(case, workorder, docs, errors, degradations,
                             case_bad=case_bad, case_missing=case_missing)
    manifest = _build_manifest(case_path, task_path, workorder_path, docs, result)

    out_result = os.path.join(args.output, "result.json")
    out_manifest = os.path.join(args.work, "manifest.json")
    _write_json(out_result, result)
    _write_json(out_manifest, manifest)

    log("bootstrap: status=%s case_id=%r papers=%d docs=%d" %
        (result["status"], result["case_id"], len(result["comparison_matrix"]), len(docs)))
    log("wrote %s" % out_result)
    log("wrote %s" % out_manifest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
