# -*- coding: utf-8 -*-
"""main.py — 多文档比较 Skill 的确定性入口。

用法（相对路径，从 Skill 根目录调用）：
  python3 -B scripts/main.py --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --mode scaffold  --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --mode finalize --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --mode verify   --output /app/output --work /app/work

流程约定：
  scaffold  → 立即落盘 result.json 骨架（status=partial）与 extractions.json 模板；
  Agent 阅读原文后填写 extractions.json；
  finalize  → 构建矩阵、门控、冲突检测、报告/CSV/证据图，落盘最终 result.json；
  verify    → 只校验 result.json 是否符合契约，退出码 0/1。

只依赖标准库。不读挂钟、不用随机，同一输入两次运行产物逐字节一致。
"""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as C

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
WORKORDER_NAMES = ("comparison-workorder.json", "case.json", "workorder.json")
TASKMD_NAMES = ("task.md",)
MAX_MATERIAL_BYTES = 50 * 1024 * 1024  # 材料读取上限，超过仅记录不读全文

STATIC_RUNTIME = {
    "budget_seconds": 900,
    "budget_requests": 64,
    "response_tokens": 16384,
    "script_schema_version": C.SCHEMA_VERSION,
}


# ---------------------------------------------------------------------------
# 发现与解析
# ---------------------------------------------------------------------------
def _read_head(path, n=8):
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def is_pdf(path):
    return _read_head(path, 5).startswith(PDF_MAGIC)


def is_image(path):
    head = _read_head(path, 8)
    return head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC)


def discover(input_dir):
    root = Path(input_dir)
    if not root.is_dir():
        return []
    return sorted([p for p in root.rglob("*") if p.is_file()], key=lambda p: str(p).replace("\\", "/"))


def classify(files):
    workorder = None
    task_md = None
    materials = []
    others = []
    for p in files:
        name = p.name.lower()
        if name in WORKORDER_NAMES and workorder is None:
            workorder = p
        elif name in TASKMD_NAMES and task_md is None:
            task_md = p
        elif is_pdf(p):
            materials.append(p)
        elif is_image(p):
            materials.append(p)
        else:
            others.append(p)
    # 若 workorder 未按文件名命中，则在 others 中找含 workorder/case 的 json
    if workorder is None:
        for p in others:
            if p.suffix.lower() == ".json" and re.search(r"(workorder|case)", p.name.lower()):
                workorder = p
                break
    return workorder, task_md, materials, others


def read_json(path):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        return None, "read_error: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
            return json.loads(text), None
        except UnicodeDecodeError:
            continue
        except json.JSONDecodeError as exc:
            return None, "bad_json: %s" % exc
    return None, "bad_encoding"


def sha256_of(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def parse_docs_spec(workorder):
    """尽量宽地解析 workorder 中声明的文档列表，返回 [{id, path}]。"""
    spec = (workorder or {}).get("documents") or (workorder or {}).get("corpus") or (workorder or {}).get("materials") or []
    out = []
    if isinstance(spec, list):
        for it in spec:
            if isinstance(it, str):
                out.append({"id": it, "path": it})
            elif isinstance(it, dict):
                out.append({
                    "id": it.get("id") or it.get("source_document_id") or it.get("name"),
                    "path": it.get("path") or it.get("file") or it.get("filename") or it.get("name"),
                })
    return out


def assign_doc_ids(materials, docs_spec):
    """给材料文件分配稳定的 source_document_id。

    先按 workorder 声明的 basename 精确匹配；未匹配者按排序用 doc-01/02 依次编号。
    """
    by_basename = {}
    used = set()
    assigned = []
    for it in docs_spec:
        p = str(it.get("path") or "")
        base = os.path.basename(p).lower()
        iid = it.get("id")
        if base and iid and base not in by_basename:
            by_basename[base] = iid

    for p in materials:
        base = p.name.lower()
        if base in by_basename:
            assigned.append((p, by_basename[base]))
            used.add(by_basename[base])
        else:
            assigned.append((p, None))

    counter = 1
    for i, (p, iid) in enumerate(assigned):
        if iid is None:
            while True:
                candidate = "doc-%02d" % counter
                counter += 1
                if candidate not in used:
                    assigned[i] = (p, candidate)
                    used.add(candidate)
                    break
    return assigned


def fallback_case_id(input_dir):
    """在无 workorder 时给出确定性非空 case_id，保证 result.json 永远有 case_id。"""
    name = str(Path(input_dir).name).strip()
    if name and name.lower() not in ("input", ".", ""):
        return "case-" + re.sub(r"[^A-Za-z0-9_-]+", "-", name)[:64]
    return "unknown-case"


def parse_workorder(workorder_path, input_dir=None):
    """返回 (case_id, contract, docs_spec, workorder, error)。error 非空时降级。"""
    if workorder_path is None or not Path(workorder_path).is_file():
        return fallback_case_id(input_dir or "/input"), None, [], {}, "missing_workorder"
    data, err = read_json(workorder_path)
    if err:
        return fallback_case_id(input_dir or "/input"), None, [], {}, err
    if not isinstance(data, dict):
        return fallback_case_id(input_dir or "/input"), None, [], {}, "workorder_not_object"
    case_id = data.get("case_id") or data.get("id") or data.get("challenge_id")
    if not case_id:
        case_id = Path(workorder_path).stem
    contract = data.get("output_contract")
    if not isinstance(contract, dict):
        contract = {}
    if not contract:
        contract = {"answer": None}
    docs_spec = parse_docs_spec(data)
    return str(case_id), contract, docs_spec, data, None


def read_task_md(task_md_path):
    if task_md_path is None or not Path(task_md_path).is_file():
        return None
    try:
        return Path(task_md_path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None


# ---------------------------------------------------------------------------
# scaffold：立即落盘骨架
# ---------------------------------------------------------------------------
def scaffold(input_dir, output_dir, work_dir):
    output_dir = Path(output_dir)
    work_dir = Path(work_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    files = discover(input_dir)
    workorder_path, task_md_path, materials, _ = classify(files)
    case_id, contract, docs_spec, workorder, w_err = parse_workorder(workorder_path, input_dir)
    task_text = read_task_md(task_md_path)

    # 材料清单（含来源 id、哈希、尺寸、类型）
    assigned = assign_doc_ids(materials, docs_spec)
    manifest_docs = []
    errors = []
    degradations = []
    for p, iid in assigned:
        size = p.stat().st_size if p.exists() else None
        item = {
            "source_document_id": iid,
            "path": str(p),
            "rel_path": str(p).replace("\\", "/"),
            "type": "pdf" if is_pdf(p) else ("image" if is_image(p) else "other"),
            "bytes": size,
            "sha256": sha256_of(p),
        }
        if size is not None and size > MAX_MATERIAL_BYTES:
            degradations.append({"item": iid, "issue": "oversized_material", "detail": str(size)})
        manifest_docs.append(item)

    if w_err:
        errors.append(w_err)

    status = "input_error" if (w_err and w_err.startswith("bad_json")) else ("insufficient_evidence" if w_err else "partial")

    # 原样保留 workorder 自带的字段定义/比较维度，供 Agent 对照（未知键不丢弃）
    workorder_fields = None
    if isinstance(workorder, dict):
        workorder_fields = (workorder.get("field_definitions")
                            or workorder.get("fields")
                            or workorder.get("comparison_dimensions")
                            or workorder.get("schema"))

    manifest = {
        "case_id": case_id,
        "workorder_path": str(workorder_path) if workorder_path else None,
        "task_md_path": str(task_md_path) if task_md_path else None,
        "input_dir": str(input_dir),
        "documents": manifest_docs,
        "errors": errors,
        "degradations": degradations,
        "workorder_field_definitions": workorder_fields,
        "schema_version": C.SCHEMA_VERSION,
    }

    # extractions 模板：每个文档 × 每个字段的空单元格
    extractions = {
        "case_id": case_id,
        "documents": [
            {
                "source_document_id": d["source_document_id"],
                "title": None,
                "cells": {f: C.empty_cell() for f in C.CORE_FIELDS},
            }
            for d in manifest_docs
        ],
    }

    result = build_skeleton(case_id, status, contract, manifest, errors, degradations, w_err)

    write_json(work_dir / "manifest.json", manifest)
    write_json(work_dir / "extractions.json", extractions)
    write_json(output_dir / "result.json", result)
    return result, manifest, extractions


def build_skeleton(case_id, status, contract, manifest, errors, degradations, w_err):
    result = {"case_id": case_id, "status": status}
    # output_contract 原样回填（缺值给 null/[]），未知字段保留
    for k, v in (contract or {"answer": None}).items():
        result[k] = v if v is not None else None
    result.update({
        "comparison_matrix": {"schema_version": C.SCHEMA_VERSION, "field_dictionary": C.FIELD_DICTIONARY, "rows": []},
        "comparability": {"gate_fields": C.GATE_FIELDS, "verdict": "noncomparable",
                          "comparable_subsets": [], "isolated_documents": [],
                          "group_table": [], "per_field": {}, "do_not_pool": []},
        "conflicts": [],
        "conclusions": {"synthesis": None, "consistency": "not_assessed"},
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{"step": 0, "action": "write_skeleton", "status": status}],
        "errors": list(errors),
        "degradations": list(degradations),
        "limitations": [],
        "runtime": dict(STATIC_RUNTIME),
    })
    if w_err:
        result["limitations"].append({"issue": "workorder_unavailable", "detail": w_err})
    return result


# ---------------------------------------------------------------------------
# finalize：读取 extractions，构建最终产物
# ---------------------------------------------------------------------------
def finalize(input_dir, output_dir, work_dir):
    output_dir = Path(output_dir)
    work_dir = Path(work_dir)
    manifest_path = work_dir / "manifest.json"
    extr_path = work_dir / "extractions.json"

    manifest = read_json(manifest_path)[0] or {}
    case_id = manifest.get("case_id") or "unknown"
    files = discover(input_dir)
    workorder_path, _, _, _ = classify(files)
    if workorder_path is None and manifest.get("workorder_path"):
        workorder_path = Path(manifest["workorder_path"])
    _, contract, _, _, w_err = parse_workorder(workorder_path, input_dir)

    extractions, e_err = read_json(extr_path)
    if e_err or not isinstance(extractions, dict):
        extractions = {"documents": []}
        e_err = e_err or "extractions_unavailable"

    matrix = C.build_matrix(extractions)
    comparability = C.check_comparability(matrix)
    conflicts = C.detect_conflicts(matrix, comparability.get("comparable_subsets", []))
    evidence_issues = C.validate_evidence(matrix)
    sources = C.collect_sources(matrix)

    uncertainty = build_uncertainty(matrix, conflicts, evidence_issues)
    status = decide_status(matrix, contract, evidence_issues, w_err, e_err, manifest)

    # 结论综合：在可比子集内给出方向判断，不可比时不强合并
    synthesis = synthesize(matrix, comparability)

    result = {
        "case_id": case_id,
        "status": status,
    }
    for k, v in (contract or {"answer": None}).items():
        result[k] = v if v is not None else None
    result.update({
        "comparison_matrix": matrix,
        "comparability": comparability,
        "conflicts": conflicts,
        "conclusions": synthesis,
        "sources": sources,
        "uncertainty": uncertainty,
        "pending_human": build_pending(matrix, evidence_issues, comparability),
        "change_log": [
            {"step": 0, "action": "write_skeleton", "status": "partial"},
            {"step": 1, "action": "build_matrix", "status": status},
            {"step": 2, "action": "comparability_gate", "verdict": comparability["verdict"]},
            {"step": 3, "action": "finalize", "status": status},
        ],
        "errors": list(manifest.get("errors") or []) + ([e_err] if e_err else []),
        "degradations": list(manifest.get("degradations") or []),
        "limitations": build_limitations(manifest, evidence_issues, comparability, w_err, e_err),
        "runtime": dict(STATIC_RUNTIME),
    })

    write_json(output_dir / "result.json", result)
    write_text(output_dir / "report.md", C.build_report(case_id, status, matrix, comparability, conflicts, uncertainty))
    write_text(output_dir / "comparison_matrix.csv", C.build_csv(matrix))
    write_json(output_dir / "evidence_map.json", {"case_id": case_id, "sources": sources})

    ok, verrors = C.verify_result(result, contract)
    if not ok:
        # 仍写盘（骨架已落，不能留空），但用退出码通知 Agent 修复
        sys.stderr.write("verify failed: %s\n" % "; ".join(verrors))
        return result, False, verrors
    return result, True, []


def build_uncertainty(matrix, conflicts, evidence_issues):
    not_reported = []
    low_confidence = []
    for row in matrix.get("rows", []):
        for f in C.CORE_FIELDS:
            cell = row.get("cells", {}).get(f) or C.empty_cell()
            if cell.get("status") == "not_reported":
                not_reported.append({"source_document_id": row["source_document_id"], "field": f})
            elif cell.get("status") == "low_confidence":
                low_confidence.append({"source_document_id": row["source_document_id"], "field": f})
    return {
        "not_reported": not_reported,
        "conflicts": conflicts,
        "low_confidence": low_confidence,
    }


def decide_status(matrix, contract, evidence_issues, w_err, e_err, manifest):
    docs = manifest.get("documents") or []
    if not docs:
        return "insufficient_evidence"
    if w_err or e_err:
        return "partial"
    if evidence_issues:
        return "partial"
    n_reported = sum(
        1 for row in matrix.get("rows", [])
        for cell in (row.get("cells") or {}).values()
        if cell.get("status") == "reported"
    )
    if n_reported == 0:
        return "insufficient_evidence"
    return "ok"


def build_pending(matrix, evidence_issues, comparability):
    pending = []
    for it in evidence_issues:
        pending.append({"type": "evidence_gap", "detail": it})
    if comparability.get("verdict") == "noncomparable":
        pending.append({"type": "human_judgement", "detail": "六项门控字段均无法形成可比子集，需人工确认是否调整字段口径"})
    return pending


def build_limitations(manifest, evidence_issues, comparability, w_err, e_err):
    lims = []
    if w_err:
        lims.append({"issue": "workorder_unavailable", "detail": w_err})
    if e_err:
        lims.append({"issue": "extractions_unavailable", "detail": e_err})
    for it in evidence_issues:
        lims.append({"issue": "evidence_gap", "detail": it})
    if comparability.get("verdict") == "noncomparable":
        lims.append({"issue": "not_comparable", "detail": "无可比子集，未做定量合并"})
    return lims


def synthesize(matrix, comparability):
    subsets = comparability.get("comparable_subsets", [])
    if not subsets:
        return {"synthesis": None, "consistency": "not_assessed",
                "basis": "no_comparable_subset"}
    by_subsets = []
    for subset in subsets:
        directions = []
        for row in matrix.get("rows", []):
            if row["source_document_id"] not in subset:
                continue
            cell = row.get("cells", {}).get("conclusion") or C.empty_cell()
            if cell.get("status") == "reported" and cell.get("value"):
                directions.append(str(cell["value"]))
        distinct = sorted(set(d.lower() for d in directions))
        if len(distinct) <= 1:
            consistency = "consistent"
        else:
            consistency = "divergent"
        by_subsets.append({"documents": subset, "consistency": consistency,
                           "conclusion_directions": sorted(set(directions))})
    if len(by_subsets) == 1:
        return {"synthesis": by_subsets[0]["consistency"], "consistency": by_subsets[0]["consistency"],
                "subsets": by_subsets}
    return {"synthesis": "mixed", "consistency": "mixed", "subsets": by_subsets}


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------
def verify(output_dir, work_dir):
    work_dir = Path(work_dir)
    result, err = read_json(Path(output_dir) / "result.json")
    if err:
        sys.stderr.write("read result.json failed: %s\n" % err)
        return False, [err]
    manifest = read_json(work_dir / "manifest.json")[0] or {}
    files = discover(manifest.get("input_dir") or "/input")
    workorder_path, _, _, _ = classify(files)
    if workorder_path is None and manifest.get("workorder_path"):
        workorder_path = Path(manifest["workorder_path"])
    _, contract, _, _, _ = parse_workorder(workorder_path, manifest.get("input_dir") or "/input")
    ok, verrors = C.verify_result(result, contract)
    return ok, verrors


# ---------------------------------------------------------------------------
# 写盘工具（统一稳定序列化）
# ---------------------------------------------------------------------------
def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(C.stable_dumps(obj) + "\n", encoding="utf-8")


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def parse_args(argv):
    p = argparse.ArgumentParser(description="多文档比较 Skill 确定性入口")
    p.add_argument("--input", default="/input", help="输入目录")
    p.add_argument("--output", default="/app/output", help="输出目录")
    p.add_argument("--work", default="/app/work", help="工作目录")
    p.add_argument("--mode", choices=["scaffold", "finalize", "verify", "auto"], default="auto")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.mode == "scaffold":
        scaffold(args.input, args.output, args.work)
        return 0
    if args.mode == "verify":
        ok, verrors = verify(args.output, args.work)
        if not ok:
            sys.stderr.write("verify failed: %s\n" % "; ".join(verrors))
        return 0 if ok else 1
    if args.mode == "finalize":
        _, ok, verrors = finalize(args.input, args.output, args.work)
        if not ok:
            sys.stderr.write("finalize wrote output but verify failed: %s\n" % "; ".join(verrors))
            return 1
        return 0
    # auto：有 extractions 则 finalize，否则 scaffold（都先保证骨架已落盘）
    extr = Path(args.work) / "extractions.json"
    if extr.is_file():
        _, ok, verrors = finalize(args.input, args.output, args.work)
        return 0 if ok else 1
    scaffold(args.input, args.output, args.work)
    return 0


if __name__ == "__main__":
    sys.exit(main())
