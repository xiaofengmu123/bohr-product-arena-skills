#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compare.py —— 共同字段对齐、可比性门控与结论冲突归因。

职责（阶段 2）：
1. 读取 bootstrap 产出的 manifest.json、阶段 1 的逐篇抽取 extractions/*.json
   以及（可选的）Agent 归一化 plan.json。
2. 把每篇抽取对齐到同一套共同字段定义，逐格标注证据状态。
3. 以 task/metric/units/material/pollutant/budget 六项可比性门控分组，
   拒绝跨池合并（不池化不同数据集/染料），单篇不构成多文档比较。
4. 检测池内结论方向冲突，给出可核查的差异归因候选。
5. 显式化 not_reported / source_conflict / low_confidence / noncomparable。

仅依赖 Python 标准库。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

VERSION = "1.1.0"

# ---------------------------------------------------------------------------
# 共同字段字典（与 references/field-dictionary.md 保持一致）
# ---------------------------------------------------------------------------
COMMON_FIELDS = [
    {"id": "task", "label": "任务口径", "gate": True,
     "def": "比较所针对的任务或目标，如去除率、降解率、吸附容量、抗性。不同任务不可合并。"},
    {"id": "metric", "label": "评价指标", "gate": True,
     "def": "用于比较的指标名与定义，如去除率(%)、平衡吸附量 qe(mg/g)。指标口径不同不可合并。"},
    {"id": "units", "label": "单位", "gate": True,
     "def": "指标值的物理单位；单位不一致须先换算，换算不可行则标 noncomparable。"},
    {"id": "material", "label": "材料", "gate": True,
     "def": "研究对象材料/吸附剂/催化剂/系统名称与配方；不同材料只在可比子集内比较。"},
    {"id": "pollutant", "label": "污染物/染料", "gate": True,
     "def": "目标污染物或染料名称；不同污染物或染料不合并。"},
    {"id": "budget", "label": "用量/预算", "gate": True,
     "def": "投加量、剂量、成本或预算，含数值与单位；口径不同不可合并。"},
    {"id": "research_object", "label": "研究对象", "gate": False,
     "def": "被研究的系统、材料或过程的对象描述。"},
    {"id": "data_source", "label": "数据来源", "gate": False,
     "def": "数据集名称、版本、来源文献或数据采集方式。"},
    {"id": "sample", "label": "样本", "gate": False,
     "def": "样本量、规模、划分方式与对照设置。"},
    {"id": "method", "label": "方法", "gate": False,
     "def": "制备、实验或建模方法设置，含关键参数。"},
    {"id": "conditions", "label": "实验条件", "gate": False,
     "def": "温度、pH、时间、浓度、光照等实验条件。"},
    {"id": "main_conclusion", "label": "主要结论", "gate": False, "conclusion": True,
     "def": "主要结论，含方向（正/负/中性/混合）与强度。"},
    {"id": "limitations", "label": "局限", "gate": False,
     "def": "作者声明的局限、适用条件与未覆盖情形。"},
]

FIELD_BY_ID = {f["id"]: f for f in COMMON_FIELDS}
GATE_IDS = [f["id"] for f in COMMON_FIELDS if f.get("gate")]
CONCLUSION_FIELD = "main_conclusion"


def norm(value) -> str | None:
    """归一化用于可比性判定的取值。"""
    if value is None:
        return None
    s = str(value).strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s or None


def read_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def read_text(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8-sig")
    except Exception:
        return ""


def cell_status(cell, extraction_status: str) -> str:
    """逐格证据状态判定。

    reported: 有取值且有 quote 与（locator 或 paragraph_id）。
    low_confidence: 有取值但证据定位不完整。
    not_reported: 无取值。
    extraction_failed: 该篇抽取失败。
    """
    if extraction_status == "failed":
        return "extraction_failed"
    if not isinstance(cell, dict):
        return "not_reported"
    value = cell.get("value")
    if value is None or (isinstance(value, str) and not value.strip()) \
            or value == [] or value == {}:
        return "not_reported"
    has_quote = bool(cell.get("quote"))
    has_loc = bool(cell.get("locator") or cell.get("paragraph_id"))
    return "reported" if (has_quote and has_loc) else "low_confidence"


def load_workorder_question(workorder) -> str | None:
    """从 comparison-workorder.json 防御式提取问题/任务。"""
    if not isinstance(workorder, dict):
        return None
    for key in ("question", "task", "research_question", "prompt", "objective", "goal"):
        v = workorder.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    if isinstance(workorder.get("request"), dict):
        for key in ("question", "task", "objective"):
            v = workorder["request"].get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def iter_extractions(work_dir: Path):
    """遍历 extractions/*.json，返回 (source_document_id, data)。"""
    d = work_dir / "extractions"
    out = []
    if d.exists():
        for p in sorted(d.glob("*.json")):
            data = read_json(p)
            if not isinstance(data, dict):
                continue
            doc_id = data.get("source_document_id") or data.get("id") or p.stem
            out.append((str(doc_id), data))
    return out


def cell_value(data: dict, field_id: str):
    """从抽取数据中取某字段的 cell。"""
    fields = data.get("fields") or {}
    cell = fields.get(field_id)
    if cell is None:
        # 兼容把 main_conclusion 提升到顶层的写法。
        if field_id == CONCLUSION_FIELD and data.get("main_conclusion"):
            cell = data.get("main_conclusion")
    return cell


def build_matrix(extractions, plan=None):
    """逐篇对齐共同字段，返回 (rows, per_doc_signatures)。"""
    plan_fields = None
    if isinstance(plan, dict) and isinstance(plan.get("common_fields"), list):
        plan_fields = {f.get("id"): f for f in plan["common_fields"] if isinstance(f, dict)}

    rows = []
    signatures = {}
    for doc_id, data in extractions:
        status = str(data.get("extraction_status") or "ok")
        fields_out = {}
        for f in COMMON_FIELDS:
            fid = f["id"]
            cell = cell_value(data, fid)
            if not isinstance(cell, dict):
                cell = {"value": None}
            st = cell_status(cell, status)
            value = cell.get("value")
            unit = cell.get("unit")
            if fid in ("limitations",) and value is None and isinstance(data.get("limitations"), list):
                value = data.get("limitations")
                st = "reported" if value else "not_reported"
                cell = {"value": value}
            fields_out[fid] = {
                "label": f["label"],
                "value": value,
                "unit": unit,
                "quote": cell.get("quote"),
                "locator": cell.get("locator"),
                "paragraph_id": cell.get("paragraph_id"),
                "direction": cell.get("direction"),
                "strength": cell.get("strength"),
                "evidence_status": st,
            }
        sig = tuple(norm(fields_out[g]["value"]) for g in GATE_IDS)
        signatures[doc_id] = sig
        rows.append({
            "source_document_id": doc_id,
            "document_path": data.get("document_path"),
            "extraction_status": status,
            "fields": fields_out,
            "notes": data.get("notes"),
        })
    return rows, signatures


def group_pools(signatures: dict) -> dict:
    """按六项门控签名分组，得到可比池。"""
    pools = {}
    for doc_id, sig in signatures.items():
        pools.setdefault(sig, []).append(doc_id)
    ordered = []
    for i, (sig, docs) in enumerate(sorted(pools.items(), key=lambda kv: str(kv[0])), start=1):
        first_sig = signatures[docs[0]] if docs else None
        gate_sig = {GATE_IDS[j]: (first_sig[j] if first_sig is not None else None)
                    for j in range(len(GATE_IDS))}
        ordered.append({
            "pool_id": "pool-%d" % i,
            "documents": sorted(docs),
            "gate_signature": gate_sig,
            "synthesizable": len(docs) >= 2,
            "single_document": len(docs) == 1,
        })
    return ordered


def detect_conflicts(rows, pools):
    """在可比池内检测结论方向冲突，并给出差异归因候选。"""
    by_doc = {r["source_document_id"]: r for r in rows}
    conflicts = []
    for pool in pools:
        if not pool["synthesizable"]:
            continue
        docs = pool["documents"]
        directions = {}
        for did in docs:
            c = by_doc[did]["fields"].get(CONCLUSION_FIELD, {})
            d = norm(c.get("direction")) if isinstance(c, dict) else None
            directions.setdefault(d, []).append(did)
        distinct = [k for k in directions if k is not None]
        if len(distinct) > 1:
            detail = []
            for d in distinct:
                for did in directions[d]:
                    c = by_doc[did]["fields"][CONCLUSION_FIELD]
                    detail.append({
                        "source_document_id": did,
                        "direction": c.get("direction"),
                        "strength": c.get("strength"),
                        "quote": c.get("quote"),
                        "locator": c.get("locator"),
                        "paragraph_id": c.get("paragraph_id"),
                    })
            attribution = candidate_attribution(by_doc, docs)
            conflicts.append({
                "pool_id": pool["pool_id"],
                "field": CONCLUSION_FIELD,
                "documents": sorted(docs),
                "detail": detail,
                "candidate_attribution": attribution,
                "status": "source_conflict",
            })
    return conflicts


def candidate_attribution(by_doc, docs):
    """比较池内方法/条件/样本差异，作为冲突归因候选（不替代人工确认）。"""
    cands = []
    for fid in ("method", "conditions", "sample", "budget", "metric"):
        vals = set()
        for did in docs:
            v = norm(by_doc[did]["fields"].get(fid, {}).get("value"))
            if v is not None:
                vals.add(v)
        if len(vals) > 1:
            cands.append({"field": fid, "label": FIELD_BY_ID[fid]["label"], "distinct_values": sorted(vals)})
    return cands


def build_comparability(rows, signatures, pools):
    per_gate = {}
    for g in GATE_IDS:
        groups = {}
        for r in rows:
            v = norm(r["fields"][g]["value"])
            groups.setdefault(v, []).append(r["source_document_id"])
        reported = [gv for gv in groups if gv is not None]
        if not reported:
            status = "not_reported"
        elif len(reported) == 1:
            missing = groups.get(None, [])
            status = "comparable" if not missing else "partial"
        else:
            status = "conflict"
        distinct_values = [
            {"value": gv, "documents": sorted(docs)}
            for gv, docs in groups.items() if gv is not None
        ]
        per_gate[g] = {
            "label": FIELD_BY_ID[g]["label"],
            "status": status,
            "distinct_values": distinct_values,
            "not_reported_documents": sorted(groups.get(None, [])),
        }
    noncomparable = []
    for r in rows:
        sig = signatures[r["source_document_id"]]
        if sig.count(None) > 0:
            noncomparable.append({
                "source_document_id": r["source_document_id"],
                "reason": "gate values missing: %s" % [
                    GATE_IDS[j] for j in range(len(sig)) if sig[j] is None
                ],
            })
    return {
        "gates": GATE_IDS,
        "per_gate": per_gate,
        "pools": pools,
        "noncomparable_documents": noncomparable,
        "synthesis_rule": "仅在同一 pool 内定量综合；跨 pool 不合并；单篇 pool 只作单文档摘要，不构成多文档比较。",
    }


def build_sources(rows):
    """把每个 reported/low_confidence 单元格提升为可复核证据项。"""
    sources = []
    for r in rows:
        did = r["source_document_id"]
        for fid, cell in r["fields"].items():
            if cell.get("evidence_status") in ("reported", "low_confidence"):
                sources.append({
                    "source_document_id": did,
                    "field": fid,
                    "locator": cell.get("locator"),
                    "paragraph_id": cell.get("paragraph_id"),
                    "quote": cell.get("quote"),
                    "type": "cell",
                })
    return sources


def build_uncertainty(rows, conflicts):
    not_reported = []
    low_confidence = []
    for r in rows:
        did = r["source_document_id"]
        for fid, cell in r["fields"].items():
            if cell.get("evidence_status") == "not_reported":
                not_reported.append({"source_document_id": did, "field": fid,
                                     "label": FIELD_BY_ID[fid]["label"]})
            elif cell.get("evidence_status") == "low_confidence":
                low_confidence.append({"source_document_id": did, "field": fid,
                                       "label": FIELD_BY_ID[fid]["label"],
                                       "reason": "value present but quote/locator incomplete"})
    return {
        "not_reported": not_reported,
        "conflicts": conflicts,
        "low_confidence": low_confidence,
    }


def build_limitations(rows, pools, workorder_present, n_extractions, n_pdfs):
    lims = []
    if not workorder_present:
        lims.append({"code": "workorder_missing", "message": "comparison-workorder.json 缺失，比较维度与目标文档未能从任务书确认。"})
    if n_extractions < n_pdfs:
        lims.append({"code": "extraction_incomplete",
                     "message": "pdf=%d 但抽取档=%d，未抽取文档不参与矩阵。" % (n_pdfs, n_extractions)})
    if n_extractions < 2:
        lims.append({"code": "single_document", "message": "有效抽取文档 <2，无法构成多文档比较，仅输出逐篇摘要。"})
    for pool in pools:
        if pool["single_document"]:
            lims.append({"code": "noncomparable_pool",
                         "pool_id": pool["pool_id"],
                         "documents": pool["documents"],
                         "message": "门控签名独成一池，不可与其他池合并。"})
    for r in rows:
        failed = [fid for fid, c in r["fields"].items() if c["evidence_status"] == "extraction_failed"]
        if failed:
            lims.append({"code": "extraction_failed",
                         "source_document_id": r["source_document_id"],
                         "fields": failed,
                         "message": "该篇抽取失败，相关字段标 extraction_failed，不猜测补齐。"})
    return lims


def build_summary(rows, pools, conflicts, uncertainty):
    n_docs = len(rows)
    n_pools = len([p for p in pools if p["synthesizable"]])
    doc_ids = [r["source_document_id"] for r in rows]
    lines = [
        "多文档比较与整合结果：共 %d 篇文献（%s）。" % (n_docs, "、".join(doc_ids) if doc_ids else "无"),
    ]
    if n_pools:
        pool_desc = []
        for p in pools:
            if p["synthesizable"]:
                pool_desc.append("%s(%s)" % (p["pool_id"], "、".join(p["documents"])))
        lines.append("可比池 %d 个：%s；仅在池内做定量综合。" % (n_pools, "；".join(pool_desc)))
    else:
        lines.append("无可比池：未进行跨文档定量综合，避免池化不可比数据集或染料。")
    if conflicts:
        lines.append("检测到结论冲突 %d 处，已保留双方原文并给出差异归因候选。" % len(conflicts))
    nr = len(uncertainty["not_reported"])
    lc = len(uncertainty["low_confidence"])
    if nr or lc:
        lines.append("未报告字段 %d 项、低置信字段 %d 项，均未编造。" % (nr, lc))
    return "\n".join(lines)


def fill_contract_fields(result: dict, contract_fields: list, products: dict):
    """把计算结果映射回 output_contract 字段（未知字段保持原默认值）。"""
    mapping = {
        "answer": products["summary"],
        "summary": products["summary"],
        "comparison_matrix": products["matrix"],
        "matrix": products["matrix"],
        "comparison": result.get("comparison"),
        "conclusions": products["conclusions"],
        "conclusion": products["summary"],
        "conflicts": products["conflicts"],
        "uncertainty": result.get("uncertainty"),
        "sources": result.get("sources"),
    }
    for field in contract_fields:
        if field in mapping and mapping[field] is not None:
            result[field] = mapping[field]


def render_report_md(result: dict, rows, pools) -> str:
    lines = ["# 多文档比较与整合报告", ""]
    lines.append("- case_id: %s" % result.get("case_id"))
    lines.append("- status: %s" % result.get("status"))
    lines.append("- 问题: %s" % (result["comparison"].get("question") or "未提供"))
    lines.append("")
    lines.append("## 共同字段比较矩阵")
    lines.append("")
    headers = ["source_document_id"] + [f["id"] for f in COMMON_FIELDS]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("|" + "|".join(["---"] * len(headers)) + "|")
    for r in rows:
        vals = [r["source_document_id"]]
        for f in COMMON_FIELDS:
            c = r["fields"][f["id"]]
            v = c.get("value")
            if isinstance(v, list):
                v = "; ".join(str(x) for x in v)
            if v is None:
                v = "未报告"
            elif c.get("evidence_status") == "low_confidence":
                v = "%s (低置信)" % v
            vals.append(str(v).replace("|", "\\|")[:120])
        lines.append("| " + " | ".join(vals) + " |")
    lines.append("")
    lines.append("## 可比性")
    for p in pools:
        lines.append("- %s: %s（%s）" % (
            p["pool_id"], "、".join(p["documents"]),
            "可比" if p["synthesizable"] else "单篇，不可比"))
    lines.append("")
    lines.append("## 冲突")
    comp = result["comparison"]
    if comp.get("conflicts"):
        for c in comp["conflicts"]:
            lines.append("- pool=%s: 结论方向冲突，文档=%s" % (c["pool_id"], "、".join(c["documents"])))
    else:
        lines.append("- 未检出可比池内结论方向冲突。")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="compare.py", description="共同字段对齐、可比性门控与冲突归因。")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    args = parser.parse_args(argv)

    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)

    manifest = read_json(work_dir / "manifest.json") or {}
    result = read_json(output_dir / "result.json")
    if not isinstance(result, dict):
        # bootstrap 未运行过，重建最小骨架。
        result = {"case_id": "unknown", "status": "partial", "change_log": []}

    contract_fields = list(manifest.get("contract_fields") or [])
    if not contract_fields:
        contract_fields = ["answer"]

    workorder = read_json(input_dir / "comparison-workorder.json")
    plan = read_json(work_dir / "plan.json")
    question = None
    if isinstance(plan, dict) and isinstance(plan.get("question"), str):
        question = plan["question"]
    if not question:
        question = load_workorder_question(workorder)

    extractions = iter_extractions(work_dir)
    n_pdfs = len(manifest.get("pdfs") or [])
    if n_pdfs == 0:
        n_pdfs = len([f for f in (manifest.get("files") or []) if f.get("kind") == "pdf"])

    rows, signatures = build_matrix(extractions, plan)
    pools = group_pools(signatures)
    conflicts = detect_conflicts(rows, pools)
    comparability = build_comparability(rows, signatures, pools)
    sources = build_sources(rows)
    uncertainty = build_uncertainty(rows, conflicts)
    limitations = build_limitations(rows, pools, bool(workorder), len(extractions), n_pdfs)

    # 逐篇结论列表（供 conclusions 契约字段复用）。
    conclusions = []
    for r in rows:
        c = r["fields"].get(CONCLUSION_FIELD, {})
        conclusions.append({
            "source_document_id": r["source_document_id"],
            "direction": c.get("direction"),
            "strength": c.get("strength"),
            "value": c.get("value"),
            "quote": c.get("quote"),
            "locator": c.get("locator"),
            "paragraph_id": c.get("paragraph_id"),
        })

    n_valid = len(extractions)
    status = "partial"
    if n_valid >= 2 and any(p["synthesizable"] for p in pools):
        status = "ok" if not uncertainty["conflicts"] else "partial"
    elif n_valid == 0 and n_pdfs == 0:
        status = "insufficient_evidence"
    elif n_valid == 0:
        status = "insufficient_evidence"

    summary = build_summary(rows, pools, conflicts, uncertainty)

    # 组装 comparison 主产物。
    result["comparison"] = {
        "question": question,
        "source_documents": [r["source_document_id"] for r in rows],
        "common_fields": [{"id": f["id"], "label": f["label"], "definition": f["def"]} for f in COMMON_FIELDS],
        "matrix": rows,
        "comparability": comparability,
        "conflicts": conflicts,
        "synthesis": {
            "performed": any(p["synthesizable"] for p in pools),
            "pools": pools,
            "rule": comparability["synthesis_rule"],
        },
    }
    result["sources"] = sources
    result["uncertainty"] = uncertainty
    result["pending_human"] = build_pending_human(uncertainty, limitations)
    result["limitations"] = limitations
    result["errors"] = result.get("errors") or []
    result["degradations"] = result.get("degradations") or []
    result["status"] = status
    result["status_reason"] = {
        "ok": "已形成至少一个可比池且无结论方向冲突",
        "partial": "存在冲突或部分字段未报告",
        "insufficient_evidence": "无有效抽取或无可比池，不编造结论",
    }.get(status, "")

    products = {
        "summary": summary,
        "matrix": rows,
        "conclusions": conclusions,
        "conflicts": conflicts,
    }
    fill_contract_fields(result, contract_fields, products)

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    result["change_log"] = result.get("change_log") or []
    result["change_log"].append({
        "ts": now, "stage": "compare", "action": "comparison matrix and uncertainty assembled",
        "status": status, "documents": len(rows), "pools": len(pools),
    })
    result["runtime"] = result.get("runtime") or {}
    result["runtime"]["compare_version"] = VERSION
    result["runtime"]["compared_at"] = now

    # 落盘：result.json + 可编辑产物。
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "comparison_matrix.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "report.md").write_text(
        render_report_md(result, rows, pools), encoding="utf-8")

    print("compare: status=%s docs=%d pools=%d conflicts=%d" % (
        status, len(rows), len(pools), len(conflicts)))
    print("compare: not_reported=%d low_confidence=%d limitations=%d" % (
        len(uncertainty["not_reported"]), len(uncertainty["low_confidence"]), len(limitations)))
    return 0


def build_pending_human(uncertainty, limitations):
    items = []
    for c in uncertainty.get("conflicts", []):
        if not c.get("candidate_attribution"):
            items.append({"item": "conflict_attribution",
                          "pool_id": c.get("pool_id"),
                          "reason": "结论方向冲突且自动归因无候选，需人工核对样本/方法/条件/指标差异。"})
    for lim in limitations:
        if lim.get("code") in ("workorder_missing", "extraction_failed"):
            items.append({"item": lim.get("code"), "reason": lim.get("message")})
    return items


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print("compare: unexpected error: %s" % exc, file=sys.stderr)
        traceback.print_exc()
        sys.exit(2)
