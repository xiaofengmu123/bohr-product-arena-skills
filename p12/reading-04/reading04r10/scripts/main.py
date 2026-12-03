# -*- coding: utf-8 -*-
"""sci-multi-doc-compare 入口：发现输入、脚手架、对齐、可比性判定、落盘、校验。

只做确定性、机械性的工作；语义抽取（读 PDF、填字段、写归因）由 Agent 按 SKILL.md 完成。
脚本只用 Python 标准库，路径统一用相对/参数传入。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as core

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB，超限跳过并记录

CONTROL_NAMES = {"case.json", "task.md", "comparison-workorder.json", "workorder.json"}
WORKORDER_NAMES = {"comparison-workorder.json", "workorder.json"}
CORPUS_EXTS = (".pdf", ".txt", ".md", ".text")


def scan_input(input_dir):
    """扫描输入目录，返回相对路径与大小的文件清单（不抛异常）。"""
    found = []
    if not os.path.isdir(input_dir):
        return found
    for root, dirs, names in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, input_dir).replace("\\", "/")
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            found.append({"path": path, "rel": rel, "name": name, "size": size})
    return found


def read_json(path):
    """读 JSON，返回 (data, error)；坏 JSON / 坏编码 / 超大文件均不抛异常。"""
    try:
        if not os.path.isfile(path):
            return None, "missing:%s" % path
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None, "file_too_large:%s" % path
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle), None
    except Exception as exc:  # noqa: BLE001
        return None, "bad_json:%s:%s" % (path, exc)


def write_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    return path


def write_text(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def is_pdf(path):
    try:
        with open(path, "rb") as handle:
            return handle.read(5) == b"%PDF-"
    except OSError:
        return False


def is_image(path):
    try:
        with open(path, "rb") as handle:
            head = handle.read(12)
    except OSError:
        return False
    return head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8")


def find_case(files):
    for item in files:
        if item["name"].lower() == "case.json":
            return item
    return None


def find_workorder(files):
    for item in files:
        if item["name"].lower() in WORKORDER_NAMES:
            return item
    return None


def corpus_files(files):
    """语料候选：PDF/文本/图片，排除控制文件与 JSON/YAML 元数据。"""
    skip_names = CONTROL_NAMES
    out = []
    for item in files:
        name_low = item["name"].lower()
        if name_low in skip_names:
            continue
        if name_low.endswith((".json", ".yaml", ".yml")):
            continue
        out.append(item)
    return out


def extract_doc_list(workorder):
    """容忍不同键名地从工作单提取文档清单。"""
    if not isinstance(workorder, dict):
        return []
    for key in ("documents", "papers", "corpus", "docs", "sources", "inputs"):
        value = workorder.get(key)
        if isinstance(value, list):
            return value
    out = []

    def walk(node):
        if isinstance(node, dict):
            has_id = any(k in node for k in ("source_document_id", "document_id", "id"))
            has_file = any(k in node for k in ("file", "path", "filename", "document_file"))
            if has_id and has_file:
                out.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(workorder)
    return out


def resolve_doc_path(input_dir, files, ref):
    if not ref:
        return None
    base = os.path.basename(str(ref).replace("\\", "/"))
    ref_norm = str(ref).replace("\\", "/")
    for item in files:
        if item["rel"] == ref_norm or item["name"] == base:
            return item["path"]
    for item in files:
        if item["name"].endswith(base) or base in item["name"]:
            return item["path"]
    return None


def discover_docs(input_dir, files, workorder):
    docs, errors = [], []
    workorder_docs = extract_doc_list(workorder) if isinstance(workorder, dict) else []
    seen_paths = set()
    for index, entry in enumerate(workorder_docs):
        if not isinstance(entry, dict):
            continue
        doc_id = entry.get("source_document_id") or entry.get("document_id") or entry.get("id") or ("doc%d" % (index + 1))
        ref = entry.get("file") or entry.get("path") or entry.get("filename") or entry.get("document_file")
        path = resolve_doc_path(input_dir, files, ref)
        if path:
            seen_paths.add(path)
        else:
            errors.append("doc_file_not_found:%s" % (ref or doc_id))
        kept = {k: entry.get(k) for k in ("task", "metric", "units", "material", "pollutant", "budget") if k in entry}
        docs.append({"source_document_id": str(doc_id), "file": path, "workorder_entry": kept})
    for item in corpus_files(files):
        if item["size"] > MAX_FILE_BYTES:
            errors.append("skipped_too_large:%s" % item["rel"])
            continue
        if item["path"] in seen_paths:
            continue
        name_low = item["name"].lower()
        if is_pdf(item["path"]) or name_low.endswith(CORPUS_EXTS):
            stem = os.path.splitext(item["name"])[0]
            docs.append({
                "source_document_id": "doc-" + re.sub(r"[^0-9a-zA-Z_-]+", "-", stem),
                "file": item["path"],
                "workorder_entry": {},
            })
            seen_paths.add(item["path"])
    return dedupe_ids(docs), errors


def dedupe_ids(docs):
    used = {}
    for doc in docs:
        base = str(doc["source_document_id"] or "doc")
        count = used.get(base, 0)
        used[base] = count + 1
        doc["source_document_id"] = base if count == 0 else "%s-%d" % (base, count)
    return docs


def parse_case(case_file):
    case_id, contract, extra, errors = "unknown", ["answer"], None, []
    if not case_file:
        errors.append("case.json_missing")
        return case_id, contract, extra, errors
    data, err = read_json(case_file["path"])
    if err:
        errors.append(err)
        return case_id, contract, extra, errors
    if not isinstance(data, dict):
        errors.append("case.json_not_object")
        return case_id, contract, extra, errors
    case_id = data.get("case_id") or data.get("id") or data.get("caseId") or "unknown"
    raw_contract = data.get("output_contract")
    if raw_contract is None:
        contract = ["answer"]
    elif isinstance(raw_contract, dict):
        contract = list(raw_contract.keys())
    elif isinstance(raw_contract, str):
        contract = [raw_contract]
    elif isinstance(raw_contract, list):
        contract = [str(k) for k in raw_contract]
    else:
        contract = ["answer"]
    extra = {k: v for k, v in data.items() if k not in ("case_id", "id", "caseId", "output_contract")}
    return str(case_id), contract, extra, errors


def safe_name(text):
    return re.sub(r"[^0-9a-zA-Z_-]+", "-", str(text)) or "doc"


def run_scaffold(args):
    files = scan_input(args.input)
    case_file = find_case(files)
    workorder_file = find_workorder(files)
    case_id, contract, extra, errors = parse_case(case_file)
    workorder, workorder_err = None, "comparison-workorder.json_missing"
    if workorder_file:
        workorder, workorder_err = read_json(workorder_file["path"])
    if workorder_err and workorder_err != "comparison-workorder.json_missing":
        errors.append(workorder_err)
    docs, doc_errors = discover_docs(args.input, files, workorder)
    errors.extend(doc_errors)
    doc_ids = [doc["source_document_id"] for doc in docs]
    result = core.make_skeleton(case_id, contract, doc_ids=doc_ids or None)
    result["errors"] = errors[:]
    result["degradations"] = [{
        "input": args.input,
        "documents_found": len(docs),
        "workorder_present": bool(workorder_file),
    }]
    if extra:
        result["case_meta"] = extra
    if not doc_ids:
        result["status"] = core.INSUFFICIENT
        result["uncertainty"]["not_reported"].append("corpus_documents")
        result["change_log"].append({"at": core.utcnow_iso(), "event": "insufficient", "detail": "未发现可比对语料文档"})
    if case_file is None:
        result["change_log"].append({"at": core.utcnow_iso(), "event": "input_error", "detail": "case.json 缺失，缺省契约 answer"})
    try:
        write_json(os.path.join(args.output, "result.json"), result)
    except OSError as exc:
        print("scaffold: 写入 /app/output/result.json 失败: %s" % exc)
        return 1
    manifest = {
        "case_id": case_id,
        "contract_fields": contract,
        "documents": docs,
        "created_at": core.utcnow_iso(),
        "input": args.input,
        "errors": errors,
    }
    write_json(os.path.join(args.work, "manifest.json"), manifest)
    write_json(os.path.join(args.work, "field_dictionary.json"), core.FIELD_DEFS)
    write_json(os.path.join(args.work, "matrix_skeleton.json"), result["comparison_matrix"] or core.build_matrix_skeleton([]))
    for doc in docs:
        record = {
            "source_document_id": doc["source_document_id"],
            "document_file": doc["file"],
            "extraction": {field_id: core.empty_cell() for field_id in core.FIELD_IDS},
        }
        write_json(os.path.join(args.work, "document_record_%s.json" % safe_name(doc["source_document_id"])), record)
    print("scaffold ok: case_id=%s documents=%d contract=%s" % (case_id, len(docs), ",".join(contract)))
    return 0


def collect_records(work_dir):
    records, errors = {}, []
    if os.path.isdir(work_dir):
        for name in sorted(os.listdir(work_dir)):
            if name.startswith("document_record_") and name.endswith(".json"):
                record, err = read_json(os.path.join(work_dir, name))
                if err:
                    errors.append(err)
                    continue
                if isinstance(record, dict) and record.get("source_document_id"):
                    records[str(record["source_document_id"])] = record
    return records, errors


def apply_overrides(comparability, overrides):
    if not isinstance(overrides, dict):
        return
    for field_id, override in overrides.items():
        if not isinstance(override, dict):
            continue
        for dim_info in comparability["dimensions"].values():
            if dim_info.get("field_id") == field_id:
                for key in ("verdict", "basis", "reported_in", "missing_in"):
                    if override.get(key) is not None:
                        dim_info[key] = override[key]


def apply_attributions(conflicts, attributions):
    if not isinstance(attributions, list):
        return
    for conflict in conflicts:
        for attr in attributions:
            if isinstance(attr, dict) and attr.get("field_id") == conflict["field_id"]:
                if attr.get("explanation") is not None:
                    conflict["candidate_attribution"]["explanation"] = attr["explanation"]
                if attr.get("dimension"):
                    conflict["candidate_attribution"]["dimension"] = attr["dimension"]


def compute_status(result):
    matrix = result.get("comparison_matrix")
    if not isinstance(matrix, dict):
        return core.INSUFFICIENT
    all_cells = [cell for row in matrix.get("rows", []) for cell in (row.get("cells") or {}).values()]
    reported = sum(1 for cell in all_cells if cell.get("status") in (core.REPORTED, core.CONFLICT))
    failed = sum(1 for cell in all_cells if cell.get("status") == core.EXTRACTION_FAILED)
    required_cells = [
        cell for row in matrix.get("rows", []) if row.get("required")
        for cell in (row.get("cells") or {}).values()
    ]
    required_missing = sum(1 for cell in required_cells if cell.get("status") not in (core.REPORTED, core.CONFLICT))
    if reported == 0:
        return core.INSUFFICIENT
    if required_missing or failed or result.get("errors"):
        return core.PARTIAL
    return core.OK


def summarize_uncertainty(matrix, conflicts):
    not_reported, low_confidence = [], []
    for row in matrix.get("rows", []):
        field_id = row["field_id"]
        for doc_id, cell in (row.get("cells") or {}).items():
            if cell.get("status") == core.NOT_REPORTED:
                not_reported.append("%s@%s" % (field_id, doc_id))
            elif cell.get("status") == core.EXTRACTION_FAILED:
                low_confidence.append("%s@%s" % (field_id, doc_id))
    return {
        "not_reported": not_reported,
        "conflicts": sorted({c["field_id"] for c in conflicts}),
        "low_confidence": low_confidence,
    }


def build_report(result):
    matrix = result.get("comparison_matrix") or {}
    docs = matrix.get("documents") or []
    rows = matrix.get("rows") or []
    gate = (result.get("comparability") or {}).get("synthesis_gate") or {}
    lines = [
        "# 多文档比较报告",
        "",
        "- case_id: %s" % result.get("case_id"),
        "- status: %s" % result.get("status"),
        "- 文档数: %d；字段数: %d" % (len(docs), len(rows)),
        "",
        "## 合成门控",
        "",
        "- 判定: %s；定量合成: %s" % (gate.get("verdict"), gate.get("quantitative_pooling")),
        "- 理由: %s" % gate.get("reason"),
        "",
        "## 比较矩阵",
        "",
    ]
    header = "| 字段 | " + " | ".join(doc.get("source_document_id", "?") for doc in docs) + " |"
    lines.append(header)
    lines.append("|" + "---|" * (len(docs) + 1))
    for row in rows:
        values = []
        for doc in docs:
            cell = (row.get("cells") or {}).get(doc.get("source_document_id"), {})
            value = cell.get("value")
            if value in (None, ""):
                value = "–(%s)" % (cell.get("status") or "?")
            values.append(str(value).replace("|", "\\|").replace("\n", " "))
        lines.append("| %s | " % row.get("label", row.get("field_id")) + " | ".join(values) + " |")
    lines.append("")
    if result.get("conflicts"):
        lines.append("## 冲突与归因")
        lines.append("")
        for conflict in result["conflicts"]:
            explanation = (conflict.get("candidate_attribution") or {}).get("explanation") or "未归因"
            lines.append("- %s：%s" % (conflict["field_id"], explanation))
        lines.append("")
    lines.append("> 本报告由脚本自动生成，权威数据以 result.json 为准。")
    return "\n".join(lines) + "\n"


def run_finalize(args):
    result, err = read_json(os.path.join(args.output, "result.json"))
    manifest, _ = read_json(os.path.join(args.work, "manifest.json"))
    records, record_errors = collect_records(args.work)
    doc_ids = [doc["source_document_id"] for doc in (manifest or {}).get("documents") or []]
    for record_id in records:
        if record_id not in doc_ids:
            doc_ids.append(record_id)
    if result is None or not isinstance(result, dict):
        contract = (manifest or {}).get("contract_fields") or ["answer"]
        result = core.make_skeleton((manifest or {}).get("case_id") or "unknown", contract, doc_ids=doc_ids or None)
    matrix = core.align_records(records, doc_ids)
    comparability = core.test_comparability(matrix)
    overrides, _ = read_json(os.path.join(args.work, "comparability_overrides.json"))
    apply_overrides(comparability, overrides)
    comparability["synthesis_gate"] = core.synthesis_gate(comparability["dimensions"])
    conflicts = core.detect_conflicts(matrix)
    attributions, _ = read_json(os.path.join(args.work, "conflict_attributions.json"))
    apply_attributions(conflicts, attributions)
    result["comparison_matrix"] = matrix
    result["comparability"] = comparability
    result["conflicts"] = conflicts
    result["uncertainty"] = summarize_uncertainty(matrix, conflicts)
    result["errors"] = list(set((result.get("errors") or []) + record_errors))
    result["status"] = compute_status(result)
    result["runtime"]["updated_at"] = core.utcnow_iso()
    result["change_log"].append({"at": core.utcnow_iso(), "event": "finalize", "detail": "两级对齐、可比性判定、冲突检测完成"})
    try:
        write_json(os.path.join(args.output, "result.json"), result)
        write_json(os.path.join(args.output, "comparison_matrix.json"), matrix)
        write_text(os.path.join(args.output, "report.md"), build_report(result))
    except OSError as exc:
        print("finalize: 写入输出失败: %s" % exc)
        return 1
    errors, warnings = core.validate_result(result, (manifest or {}).get("contract_fields") or ["answer"])
    for warning in warnings:
        print("warning:", warning)
    for error in errors:
        print("error:", error)
    print("finalize ok: status=%s documents=%d conflicts=%d" % (result["status"], len(doc_ids), len(conflicts)))
    return 1 if errors else 0


def run_verify(args):
    result, err = read_json(os.path.join(args.output, "result.json"))
    if err:
        print("verify failed: %s" % err)
        return 1
    manifest, _ = read_json(os.path.join(args.work, "manifest.json"))
    contract = (manifest or {}).get("contract_fields") or ["answer"]
    errors, warnings = core.validate_result(result, contract)
    for warning in warnings:
        print("warning:", warning)
    if errors:
        for error in errors:
            print("error:", error)
        return 1
    print("verify ok: status=%s case_id=%s" % (result.get("status"), result.get("case_id")))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="sci-multi-doc-compare 多文档比较工作台")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("mode", nargs="?", default="auto", choices=["auto", "scaffold", "finalize", "verify"])
    args = parser.parse_args(argv)
    try:
        os.makedirs(args.output, exist_ok=True)
        os.makedirs(args.work, exist_ok=True)
    except OSError as exc:
        print("无法创建输出/工作目录: %s" % exc)
        return 1
    if args.mode == "scaffold":
        return run_scaffold(args)
    if args.mode == "verify":
        return run_verify(args)
    if args.mode == "finalize":
        return run_finalize(args)
    rc = run_scaffold(args)
    if rc != 0:
        return rc
    return run_finalize(args)


if __name__ == "__main__":
    sys.exit(main())
