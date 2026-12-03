#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compare.py — 阶段 2/3：归一记录校验 + 比较矩阵 + 可比性检验 + 冲突归因 + result.json 合并

模型在阶段 1 把逐篇归一记录写入 /app/work/documents.json，随后调用本脚本，
由脚本确定性地完成四件事（对应题目四问）：
  - 对得齐：校验所有文档是否落在同一字段字典上，生成 comparison_matrix.json；
  - 填得准：每个 reported 单元格必须带 locator + 逐字 quote（unit 随值记录），否则判 extraction_failed；
  - 说得清：对 task/metric/units/material/pollutant/budget 逐轴做可比性检验，冲突按“哪个轴不同”归因；
  - 查得回：生成 evidence_map.json（单元格 → 来源定位的倒排索引）。

用法：
    python3 -B scripts/compare.py --input /input --work /app/work --output /app/output

只依赖标准库；重复运行结果一致（无随机成分）。
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

SKILL_NAME = "sci-doc-compare"
SCHEMA_VERSION = "2.0.0"

FIELD_STATUSES = {"reported", "not_reported", "low_confidence", "extraction_failed"}
# 可比性轴与字段字典的映射（与 bootstrap.py 一致）。
COMPARABILITY_AXES = [
    {"key": "task", "label": "任务/目标", "source_fields": ["dataset", "method"]},
    {"key": "metric", "label": "评价口径", "source_fields": ["metric"]},
    {"key": "units", "label": "单位", "source_fields": ["metric", "conclusion"]},
    {"key": "material", "label": "材料/对象", "source_fields": ["object"]},
    {"key": "pollutant", "label": "污染物", "source_fields": ["object"]},
    {"key": "budget", "label": "预算/规模", "source_fields": ["condition"]},
]
REQUIRED_FIELDS = ["object", "dataset", "method", "metric", "conclusion"]


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_json_safe(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return json.loads(fh.read())
    except (OSError, json.JSONDecodeError):
        return None


def write_json(path: Path, obj: dict) -> str | None:
    import os
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
        return None
    except OSError as exc:
        return f"write_failed:{path}:{exc}"


def norm(s: object) -> str:
    """归一化：小写、去空白，用于可比性判定的粗略对齐。"""
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def load_documents(work_dir: Path) -> dict | None:
    """读取 /app/work/documents.json（模型逐篇抽取产物）。"""
    path = work_dir / "documents.json"
    return read_json_safe(path)


def validate_document(doc: dict, idx: int) -> list[str]:
    """校验单篇记录，返回错误列表。"""
    errors: list[str] = []
    doc_id = doc.get("source_document_id")
    if not doc_id:
        errors.append(f"documents[{idx}]: 缺 source_document_id")
    fields = doc.get("fields")
    if not isinstance(fields, dict):
        errors.append(f"documents[{idx}] ({doc_id}): 缺 fields 对象")
        return errors
    for fkey in REQUIRED_FIELDS:
        cell = fields.get(fkey)
        if cell is None:
            errors.append(f"documents[{idx}] ({doc_id}): 缺必需字段 {fkey}")
            continue
        if not isinstance(cell, dict):
            errors.append(f"documents[{idx}] ({doc_id}): 字段 {fkey} 不是对象")
            continue
        status = cell.get("status", "reported")
        if status not in FIELD_STATUSES:
            errors.append(f"documents[{idx}] ({doc_id}): 字段 {fkey} 状态非法 {status!r}")
        if status == "reported":
            value = cell.get("value")
            if value in (None, "", []):
                errors.append(f"documents[{idx}] ({doc_id}): 字段 {fkey} 标 reported 但缺 value")
            if not str(cell.get("locator", "")).strip():
                errors.append(f"documents[{idx}] ({doc_id}): 字段 {fkey} reported 但缺 locator")
            if not str(cell.get("quote", "")).strip():
                errors.append(f"documents[{idx}] ({doc_id}): 字段 {fkey} reported 但缺逐字 quote")
    return errors


def build_matrix(documents: list[dict]) -> list[dict]:
    """把逐篇记录装配为对齐矩阵（行=文档，列=统一字段）。"""
    matrix = []
    for doc in documents:
        row = {
            "source_document_id": doc.get("source_document_id", ""),
            "title": doc.get("title", ""),
            "file": doc.get("file", ""),
            "paragraph_id": doc.get("paragraph_id", doc.get("locator", "")),
            "fields": doc.get("fields", {}),
            "results": doc.get("results", []),
            "status": doc.get("status", "ok"),
        }
        matrix.append(row)
    return matrix


def axis_value(doc: dict, axis: dict) -> str | None:
    """从文档取某可比性轴的值：优先显式 comparability 块，否则从字段派生。"""
    comp = doc.get("comparability")
    if isinstance(comp, dict) and comp.get(axis["key"]) not in (None, ""):
        return str(comp[axis["key"]])
    fields = doc.get("fields", {})
    for fkey in axis.get("source_fields", []):
        cell = fields.get(fkey)
        if isinstance(cell, dict) and cell.get("value") not in (None, ""):
            # 指标/结论轴同时记录单位，单位不匹配也属不同口径。
            if fkey in ("metric", "conclusion") and cell.get("unit"):
                return f"{cell.get('value')} [{cell.get('unit')}]"
            return str(cell.get("value"))
    return None


def test_comparability(documents: list[dict]) -> dict:
    """逐轴做可比性检验，返回 axes 报告 + 冲突归因骨架。"""
    axes_report = []
    conflicts = []
    for axis in COMPARABILITY_AXES:
        values = {}
        for doc in documents:
            v = axis_value(doc, axis)
            nv = norm(v)
            if nv:
                values[doc.get("source_document_id", "?")] = {"raw": v, "norm": nv}
        distinct = sorted({item["norm"] for item in values.values() if item["norm"]})
        missing = [d.get("source_document_id") for d in documents
                   if norm(axis_value(d, axis)) == ""]
        state = "comparable"
        if len(values) == 0:
            state = "unknown"
        elif len(distinct) > 1:
            state = "noncomparable"
            groups: dict[str, list[str]] = {}
            for doc_id, item in values.items():
                groups.setdefault(item["norm"], []).append(doc_id)
            conflicts.append({
                "axis": axis["key"],
                "label": axis["label"],
                "state": "differs",
                "groups": [
                    {"value": norm_key, "documents": doc_ids, "raw_values": [
                        values[d]["raw"] for d in doc_ids if d in values]}
                    for norm_key, doc_ids in sorted(groups.items())
                ],
                "attribution_hint": f"差异来自 {axis['label']}（{', '.join(axis['source_fields'])}）不一致，"
                                    "合并前须先对齐或缩小可比子集。",
            })
        axes_report.append({
            "axis": axis["key"],
            "label": axis["label"],
            "state": state,
            "distinct_values": distinct,
            "missing": missing,
            "source_fields": axis["source_fields"],
        })
    return {"axes": axes_report, "conflicts": conflicts}


def compare_conclusions(documents: list[dict], axes_conflicts: list[dict]) -> dict:
    """比较各文档的主要结论取值，判定一致/部分一致/冲突，并给出归因线索。"""
    rows = []
    for doc in documents:
        cell = (doc.get("fields") or {}).get("conclusion")
        if isinstance(cell, dict):
            rows.append({
                "source_document_id": doc.get("source_document_id", ""),
                "value": cell.get("value"),
                "unit": cell.get("unit"),
                "locator": cell.get("locator"),
                "quote": cell.get("quote"),
                "status": cell.get("status", "reported"),
            })
        else:
            rows.append({
                "source_document_id": doc.get("source_document_id", ""),
                "value": None, "unit": None, "locator": None, "quote": None,
                "status": "not_reported",
            })
    normed = [norm(f"{r.get('value')} [{r.get('unit')}]") for r in rows]
    distinct = sorted({n for n in normed if n and n.strip() not in ("[]", "[None]")})
    reported = [r for r in rows if r.get("status") == "reported"]
    if not reported:
        consensus = "insufficient_evidence"
    elif len(distinct) == 1:
        consensus = "一致"
    elif len(distinct) < len(reported):
        consensus = "部分一致"
    else:
        consensus = "冲突"
    differing_axes = [c["axis"] for c in axes_conflicts]
    unexplained = (len(distinct) > 1) and not differing_axes
    return {
        "consensus": consensus,
        "rows": rows,
        "differing_axes": differing_axes,
        "unexplained": unexplained,
        "note": (
            "结论取值存在差异但可比轴未检测到分歧，可能来自未对齐的样本/方法细节/评价口径，需人工复核。"
            if unexplained else None
        ),
    }


def build_evidence_map(documents: list[dict]) -> dict:
    """倒排索引：cell_key -> [来源定位]，用于“查得回”。"""
    index: dict[str, list[dict]] = {}
    for doc in documents:
        doc_id = doc.get("source_document_id", "")
        for fkey, cell in doc.get("fields", {}).items():
            if not isinstance(cell, dict):
                continue
            loc = cell.get("locator")
            quote = cell.get("quote")
            if not loc and not quote:
                continue
            key = f"{doc_id}::{fkey}"
            index.setdefault(key, []).append({
                "source_document_id": doc_id,
                "field": fkey,
                "locator": loc,
                "quote": quote,
                "page": cell.get("page"),
                "type": cell.get("type", "text"),
            })
        for res in doc.get("results", []):
            if not isinstance(res, dict):
                continue
            key = f"{doc_id}::result::{res.get('metric', '?')}"
            index.setdefault(key, []).append({
                "source_document_id": doc_id,
                "field": "result",
                "metric": res.get("metric"),
                "locator": res.get("locator"),
                "quote": res.get("quote"),
            })
    return index


def aggregate_uncertainty(documents: list[dict]) -> dict:
    """汇总 not_reported / conflicts / low_confidence。"""
    not_reported, low_conf = [], []
    for doc in documents:
        doc_id = doc.get("source_document_id", "")
        for fkey, cell in doc.get("fields", {}).items():
            if not isinstance(cell, dict):
                continue
            status = cell.get("status", "reported")
            if status == "not_reported":
                not_reported.append(f"{doc_id}::{fkey}")
            elif status == "low_confidence":
                low_conf.append(f"{doc_id}::{fkey}::{cell.get('note', 'low_confidence')}")
            elif status == "extraction_failed":
                low_conf.append(f"{doc_id}::{fkey}::extraction_failed")
    return {"not_reported": not_reported, "conflicts": [], "low_confidence": low_conf}


def aggregate_sources(documents: list[dict]) -> list[dict]:
    """汇总 sources（去重）。"""
    seen: set[tuple] = set()
    out = []
    for doc in documents:
        doc_id = doc.get("source_document_id", "")
        for fkey, cell in doc.get("fields", {}).items():
            if not isinstance(cell, dict):
                continue
            loc, quote = str(cell.get("locator", "")).strip(), str(cell.get("quote", "")).strip()
            if not loc or not quote:
                continue
            key = (doc_id, fkey, loc, quote)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "source_document_id": doc_id,
                "field": fkey,
                "locator": loc,
                "quote": quote,
                "page": cell.get("page"),
                "type": cell.get("type", "text"),
            })
        for res in doc.get("results", []):
            if not isinstance(res, dict):
                continue
            loc, quote = str(res.get("locator", "")).strip(), str(res.get("quote", "")).strip()
            if not loc or not quote:
                continue
            key = (doc_id, "result", loc, quote)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "source_document_id": doc_id,
                "field": "result",
                "metric": res.get("metric"),
                "locator": loc,
                "quote": quote,
            })
    return out


def write_report(output_dir: Path, documents: list[dict], comp: dict) -> str | None:
    """写人类可读摘要 report.md。"""
    lines = ["# 多文档比较与整合摘要", ""]
    lines.append("> 本报告由 scripts/compare.py 自动生成；结论以 result.json 与逐字 quote 为准。")
    lines.append("")
    lines.append("## 语料")
    for doc in documents:
        lines.append(f"- **{doc.get('source_document_id', '?')}**：{doc.get('title', '') or doc.get('file', '')}")
    lines.append("")
    lines.append("## 可比性检验")
    for axis in comp["axes"]:
        lines.append(f"- {axis['label']}（{axis['axis']}）：{axis['state']}；缺失={len(axis['missing'])}")
    lines.append("")
    lines.append("## 冲突与归因")
    if comp["conflicts"]:
        for c in comp["conflicts"]:
            lines.append(f"- 轴「{c['label']}」不一致：{c['attribution_hint']}")
    else:
        lines.append("- 各可比轴未检测到取值冲突（需人工复核语义方向）。")
    lines.append("")
    lines.append("## 复核方式")
    lines.append("逐格回溯见 /app/work/evidence_map.json；冲突明细见 /app/work/conflicts.json。")
    text = "\n".join(lines) + "\n"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "report.md").write_text(text, encoding="utf-8", newline="\n")
        return None
    except OSError as exc:
        return f"report_write_failed:{exc}"


def merge_result(result_path: Path, documents: list[dict], comp: dict, concl: dict,
                 uncer: dict, sources: list[dict], valid_errors: list[str]) -> dict:
    """把比较结果合并进 result.json（增量改进，不清空已填字段）。"""
    result = read_json_safe(result_path) or {
        "case_id": "", "status": "partial", "comparison": {},
        "sources": [], "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "change_log": [], "errors": [], "degradations": [],
    }
    comparison = result.setdefault("comparison", {})
    comparison["schema_version"] = SCHEMA_VERSION
    comparison["matrix"] = build_matrix(documents)
    comparison["synthesis"] = {
        "comparable_subset": [d.get("source_document_id") for d in documents
                              if d.get("status") == "ok"],
        "noncomparable": [d.get("source_document_id") for d in documents
                          if d.get("status") != "ok"],
        "consensus": concl["consensus"],
        "conclusion_comparison": concl["rows"],
        "conflict_attribution": comp["conflicts"],
        "unexplained_conflict": concl["unexplained"],
    }
    comparison["comparability"] = comp["axes"]
    result["sources"] = sources
    # 冲突汇总写入 uncertainty.conflicts。
    uncer["conflicts"] = [c["axis"] for c in comp["conflicts"]]
    for key in ("not_reported", "conflicts", "low_confidence"):
        result.setdefault("uncertainty", {}).setdefault(key, [])
        existing = set(result["uncertainty"].get(key, []))
        for item in uncer.get(key, []):
            if item not in existing:
                result["uncertainty"][key].append(item)
    for e in valid_errors:
        if e not in result.setdefault("errors", []):
            result["errors"].append(e)
    # 状态：全部文档 ok、无可比性冲突、结论无未解释冲突 → ok；否则 partial。
    all_ok = all(d.get("status") == "ok" for d in documents)
    no_conflict = len(comp["conflicts"]) == 0 and not valid_errors and not concl["unexplained"]
    result["status"] = "ok" if (all_ok and no_conflict) else "partial"
    result.setdefault("change_log", []).append({
        "at": _now(), "event": "compare:装配矩阵与可比性检验，docs=%d conflicts=%d errors=%d"
        % (len(documents), len(comp["conflicts"]), len(valid_errors)),
    })
    return result


def run(input_dir: Path, work_dir: Path, output_dir: Path) -> int:
    docs_obj = load_documents(work_dir)
    if not docs_obj:
        # 模型尚未写入 documents.json：不动已落盘骨架，只记录状态。
        result_path = output_dir / "result.json"
        result = read_json_safe(result_path)
        if result is not None:
            result.setdefault("errors", []).append("documents.json 缺失，比较阶段未产生矩阵。")
            result.setdefault("change_log", []).append({
                "at": _now(), "event": "compare:documents.json 缺失，跳过矩阵装配"})
            result["status"] = "partial"
            write_json(result_path, result)
        print("[compare] 未发现 /app/work/documents.json，保持 partial 骨架。", file=sys.stderr)
        return 0

    documents = docs_obj.get("documents", [])
    if not isinstance(documents, list):
        documents = []
    documents = [d for d in documents if isinstance(d, dict)]

    valid_errors: list[str] = []
    for i, doc in enumerate(documents):
        valid_errors.extend(validate_document(doc, i))

    comp = test_comparability(documents)
    concl = compare_conclusions(documents, comp["conflicts"])
    matrix = build_matrix(documents)
    evidence = build_evidence_map(documents)
    uncer = aggregate_uncertainty(documents)
    sources = aggregate_sources(documents)

    # 中间产物（本版核心）：全部落到 work 目录，可被他人复核/复用。
    write_json(work_dir / "comparison_matrix.json", {
        "schema_version": SCHEMA_VERSION, "documents": matrix, "comparability": comp["axes"],
    })
    write_json(work_dir / "evidence_map.json", {
        "schema_version": SCHEMA_VERSION, "index": evidence,
    })
    write_json(work_dir / "conflicts.json", {
        "schema_version": SCHEMA_VERSION, "conflicts": comp["conflicts"],
    })

    # 合并进 result.json。
    result = merge_result(output_dir / "result.json", documents, comp, concl,
                          uncer, sources, valid_errors)
    if concl["unexplained"]:
        result.setdefault("pending_human", [])
        msg = "结论取值冲突但可比轴未检测到分歧，需人工复核隐藏变量与口径。"
        if msg not in result["pending_human"]:
            result["pending_human"].append(msg)
    err = write_json(output_dir / "result.json", result)
    if err:
        print("[compare] 写 result.json 失败：%s" % err, file=sys.stderr)
        return 2

    # 人类可读摘要。
    write_report(output_dir, documents, comp)

    print("[compare] docs=%d fields_matrix=%d conflicts=%d errors=%d status=%s"
          % (len(documents), len(matrix), len(comp["conflicts"]), len(valid_errors), result["status"]))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="compare.py",
        description="比较矩阵装配、可比性检验与冲突归因（阶段 2/3，仅标准库）。",
    )
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    parser.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    args = parser.parse_args(argv)
    try:
        return run(Path(args.input), Path(args.work), Path(args.output))
    except Exception as exc:  # noqa: BLE001
        print("[compare] 致命异常：%r" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
