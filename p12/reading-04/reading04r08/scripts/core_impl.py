#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py —— sci-multidoc-compare 共享实现（仅 Python 标准库）。

本模块是 Skill 的确定性内核，被 main.py 与 selftest.py 复用。它负责：

  * 输入发现：扫描 /input，按魔数识别 PDF / 图片 / 工作单 / 任务文本；
  * 契约落盘：写出符合官方 result_shape 的 result.json 骨架
    （field_dictionary / matrix / comparability / synthesis / coverage
     ＋ case_id / status / sources / uncertainty / pending_human / change_log）；
  * 字段对齐：7 字段统一字典，所有文档落到同一套定义（对得齐）；
  * 可比性：task / metric / units / material / pollutant / budget 六轴
    前置检验，先对齐后综合（说得清）；
  * 冲突归因：结论一致 / 部分一致 / 冲突判定 + 归因到具体轴（查得回）；
  * 证据溯源：每格 locator + 逐字 quote，倒排索引可抽样复算。

只依赖标准库；无随机成分；同一输入两次运行结果一致。
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import os
import re
import sys
from pathlib import Path

SKILL_NAME = "sci-multidoc-compare"
SCHEMA_VERSION = "3.0.0"

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
CELL_STATUSES = ("reported", "not_reported", "low_confidence", "extraction_failed")

# case.json / workorder 未提供 output_contract 时的缺省契约字段。
DEFAULT_CONTRACT = {"answer": None}

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 >2MB 跳过并记录

# ---------------------------------------------------------------------------
# 统一字段字典（7 字段）。field_id 稳定，供 result.json 与 CSV 引用。
# ---------------------------------------------------------------------------
FIELD_DICTIONARY = [
    {
        "field_id": "F1", "key": "object", "domain": "object",
        "name": "研究对象/材料",
        "definition": "论文考察的研究对象、材料、污染物或系统；归一为同一实体名以支持逐格对照。",
        "allowed_units": [], "value_type": "text", "required": True,
        "extraction_rule": "取正文或摘要中的研究对象/材料/污染物表述；不同污染物、不同染料不合并。",
        "comparability_axes": ["material", "pollutant"],
    },
    {
        "field_id": "F2", "key": "dataset", "domain": "data",
        "name": "数据来源/数据集",
        "definition": "数据来源、数据集名称与版本、样本量、划分方式；来源与口径随值记录。",
        "allowed_units": [], "value_type": "text", "required": True,
        "extraction_rule": "记录数据集名+版本+样本量+划分方式；缺项逐项写 not_reported。",
        "comparability_axes": ["task"],
    },
    {
        "field_id": "F3", "key": "method", "domain": "method",
        "name": "方法设置",
        "definition": "核心方法、模型、基线与实验设置；区分方法本身与方法变体。",
        "allowed_units": [], "value_type": "text", "required": True,
        "extraction_rule": "抽取方法名与关键设置；同一方法不同变体分开记录，不擅自等同。",
        "comparability_axes": ["task"],
    },
    {
        "field_id": "F4", "key": "condition", "domain": "condition",
        "name": "实验条件/预算",
        "definition": "实验条件、对照设置、计算或实验预算、规模；随值记录以便对齐。",
        "allowed_units": [], "value_type": "text", "required": False,
        "extraction_rule": "记录条件与预算/规模量级；未报告标 not_reported。",
        "comparability_axes": ["budget"],
    },
    {
        "field_id": "F5", "key": "metric", "domain": "metric",
        "name": "评价指标",
        "definition": "评价指标名称与统计口径；单位必须随值记录。",
        "allowed_units": ["unit"], "value_type": "text", "required": True,
        "extraction_rule": "归一口径名（accuracy/F1/RMSE/去除率等）；单位随值；同名不同口径分开。",
        "comparability_axes": ["metric", "units"],
    },
    {
        "field_id": "F6", "key": "conclusion", "domain": "conclusion",
        "name": "主要结论/数值",
        "definition": "主要结论的方向、关系强度与关键数值；只转述原文，不外推。",
        "allowed_units": ["unit"], "value_type": "text|number", "required": True,
        "extraction_rule": "区分方向（显著/不显著、有效/无效）与强度（效应量、数值）；may/suggest 不写成事实。",
        "comparability_axes": ["metric", "units"],
    },
    {
        "field_id": "F7", "key": "limitation", "domain": "limitation",
        "name": "局限性",
        "definition": "作者自述或可识别的局限、边界与未覆盖条件；未报告则如实标注。",
        "allowed_units": [], "value_type": "text", "required": False,
        "extraction_rule": "优先取作者自述局限；无自述则 not_reported，不代写。",
        "comparability_axes": [],
    },
]
FIELD_KEYS = [f["key"] for f in FIELD_DICTIONARY]
FIELD_BY_KEY = {f["key"]: f for f in FIELD_DICTIONARY}

# ---------------------------------------------------------------------------
# 六可比性轴（concrete input interface, organizer revision v2）。
# ---------------------------------------------------------------------------
COMPARABILITY_AXES = [
    {
        "key": "task", "label": "任务/目标",
        "definition": "研究任务或目标是否同一",
        "source_fields": ["dataset", "method"],
        "attribution": "任务/方法差异",
    },
    {
        "key": "metric", "label": "评价口径",
        "definition": "评价指标名称与统计口径是否同一",
        "source_fields": ["metric"],
        "attribution": "评价口径差异",
    },
    {
        "key": "units", "label": "单位",
        "definition": "数值单位是否同一或可换算",
        "source_fields": ["metric", "conclusion"],
        "attribution": "评价口径差异",
    },
    {
        "key": "material", "label": "材料/对象",
        "definition": "材料或研究对象是否同一",
        "source_fields": ["object"],
        "attribution": "样本/材料差异",
    },
    {
        "key": "pollutant", "label": "污染物",
        "definition": "污染物是否同一",
        "source_fields": ["object"],
        "attribution": "样本/材料差异",
    },
    {
        "key": "budget", "label": "预算/规模",
        "definition": "预算或规模量级是否同一",
        "source_fields": ["condition"],
        "attribution": "条件/预算差异",
    },
]
AXIS_BY_KEY = {a["key"]: a for a in COMPARABILITY_AXES}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_text_safe(path: Path, limit: int = MAX_FILE_BYTES) -> str | None:
    """按 utf-8-sig 读文本；超限或坏编码返回 None。"""
    try:
        if path.stat().st_size > limit:
            return None
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def read_json_safe(path: Path) -> tuple[dict | None, str | None]:
    """读 JSON；坏 JSON / 坏编码 / 超限 / 非对象返回 (None, 原因)。"""
    if not path.exists():
        return None, "missing"
    text = read_text_safe(path)
    if text is None:
        return None, "oversize_or_unreadable"
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"bad_json:line{exc.lineno}"
    if not isinstance(obj, dict):
        return None, "not_object"
    return obj, None


def write_json(path: Path, obj: dict) -> str | None:
    """原子写 JSON（先 .tmp 再替换）。返回错误描述或 None。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
        return None
    except OSError as exc:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return f"write_failed:{path}:{exc}"


def read_bytes_head(path: Path, n: int = 8) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def classify_file(path: Path) -> str:
    """按魔数 + 扩展名分类输入文件。"""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return "oversize"
    except OSError:
        return "unreadable"
    head = read_bytes_head(path)
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC):
        return "image"
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md", ".json", ".csv", ".tsv", ".jsonl"}:
        return suffix.lstrip(".")
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}:
        return "image"
    return "other"


def norm(value: object) -> str:
    """归一化：小写 + 去多余空白，供可比性粗对齐。"""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip().lower()


def scan_input(input_dir: Path) -> dict:
    inventory: dict[str, list[str]] = {
        "workorders": [], "tasks": [], "pdfs": [], "images": [],
        "texts": [], "other": [], "oversize": [],
    }
    if not input_dir.exists():
        return inventory
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file():
            continue
        kind = classify_file(path)
        name = path.name.lower()
        if kind == "oversize":
            inventory["oversize"].append(str(path))
            continue
        if name in {"case.json", "comparison-workorder.json", "workorder.json"}:
            inventory["workorders"].append(str(path))
        elif name == "task.md":
            inventory["tasks"].append(str(path))
        elif kind == "pdf":
            inventory["pdfs"].append(str(path))
        elif kind == "image":
            inventory["images"].append(str(path))
        elif kind in {"txt", "md", "csv", "tsv", "json", "jsonl"}:
            inventory["texts"].append(str(path))
        else:
            inventory["other"].append(str(path))
    return inventory


# ---------------------------------------------------------------------------
# 工作单加载（comparison-workorder.json 优先，case.json 兜底）
# ---------------------------------------------------------------------------
def _pick_workorder_path(inventory: dict) -> Path | None:
    candidates = inventory.get("workorders", [])
    if not candidates:
        return None
    for pref in ("comparison-workorder.json", "case.json", "workorder.json"):
        for c in candidates:
            if Path(c).name.lower() == pref:
                return Path(c)
    return Path(candidates[0])


def load_workorder(input_dir: Path, inventory: dict) -> dict:
    """加载工作单，合并 case.json 的 output_contract。"""
    out = {
        "ok": False, "case_id": None, "contract": dict(DEFAULT_CONTRACT),
        "corpus": [], "workorder_path": None, "errors": [], "degradations": [],
        "axes": None, "fields": None,
    }
    path = _pick_workorder_path(inventory)
    if path is None:
        out["errors"].append("no_workorder_found")
        return out
    out["workorder_path"] = str(path)
    obj, err = read_json_safe(path)
    if obj is None:
        out["errors"].append(f"workorder_unreadable:{err}")
        return out
    out["ok"] = True
    out["case_id"] = str(obj.get("case_id") or obj.get("id") or path.stem)

    # output_contract：工作单优先；缺失时回退到 case.json。
    contract = obj.get("output_contract")
    if isinstance(contract, dict) and contract:
        out["contract"] = contract
    else:
        case_path = input_dir / "case.json"
        if case_path.exists():
            case_obj, _ = read_json_safe(case_path)
            if case_obj and isinstance(case_obj.get("output_contract"), dict):
                out["contract"] = case_obj["output_contract"]
            else:
                out["degradations"].append("missing_output_contract_defaulted_to_answer")
        else:
            out["degradations"].append("missing_output_contract_defaulted_to_answer")

    # 语料清单：工作单显式声明的 corpus/documents/sources 为权威清单；
    # 仅在未显式声明时才回退到扫描到的 PDF / 文本文件名。
    out["corpus_entries"] = []
    for key in ("corpus", "documents", "sources", "materials", "papers"):
        val = obj.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, dict) and item.get("source_document_id"):
                    out["corpus"].append(str(item["source_document_id"]))
                    out["corpus_entries"].append({
                        "source_document_id": str(item["source_document_id"]),
                        "file": item.get("file") or item.get("path"),
                        "paragraph_id": item.get("paragraph_id"),
                    })
                elif isinstance(item, str):
                    out["corpus"].append(item)
    if not out["corpus"]:
        for p in inventory.get("pdfs", []):
            out["corpus"].append(Path(p).name)
        for p in inventory.get("texts", []):
            nm = Path(p).name
            if nm != "task.md":
                out["corpus"].append(nm)
    # 去重、保持稳定顺序。
    seen: set[str] = set()
    uniq = []
    for c in out["corpus"]:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    out["corpus"] = uniq

    # 可选：工作单自带字段字典 / 可比性轴。
    if isinstance(obj.get("fields"), list) and obj["fields"]:
        out["fields"] = obj["fields"]
    if isinstance(obj.get("comparability_axes"), list) and obj["comparability_axes"]:
        out["axes"] = obj["comparability_axes"]
    return out


# ---------------------------------------------------------------------------
# result.json 骨架（官方 result_shape + 信封字段）
# ---------------------------------------------------------------------------
def empty_cell() -> dict:
    return {
        "document_id": "", "source_document_id": "", "paragraph_id": "",
        "value": None, "units": None, "dataset": None, "metric_basis": None,
        "condition": None, "locator": "", "quote": "", "page": None,
        "type": "text", "status": "not_reported",
    }


def make_skeleton(case_id: str | None, contract: dict) -> dict:
    contracted = {k: None for k in contract}
    return {
        "case_id": case_id or "",
        "status": "partial",
        "workorder_id": case_id or "",
        **contracted,
        # —— 官方 result_shape ——
        "field_dictionary": FIELD_DICTIONARY,
        "matrix": [],
        "comparability": [],
        "synthesis": {
            "allowed": False,
            "basis": "",
            "consensus": "insufficient_evidence",
            "comparable_subsets": [],
            "noncomparable": [],
            "conflicts": [],
        },
        "coverage": {
            "documents": 0, "fields": len(FIELD_DICTIONARY), "cells": 0,
            "reported": 0, "not_reported": 0, "low_confidence": 0,
            "extraction_failed": 0, "comparable_pairs": 0,
            "noncomparable_pairs": 0, "conflicts": 0,
        },
        # —— 信封字段 ——
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {
            "skill": SKILL_NAME,
            "schema_version": SCHEMA_VERSION,
            "generated_at": now_iso(),
        },
    }


def merge_skeleton(existing: dict | None, skeleton: dict) -> dict:
    """幂等合并：保留已填的非空 output_contract 字段，只补空。"""
    if not existing:
        return skeleton
    merged = dict(skeleton)
    for key, value in existing.items():
        if key == "change_log":
            continue
        if value not in (None, "", [], {}):
            merged[key] = value
    merged["change_log"] = existing.get("change_log", [])
    # 信封键永不丢失。
    for key in ("sources", "uncertainty", "pending_human", "limitations",
                "errors", "degradations"):
        merged.setdefault(key, skeleton.get(key, [] if key != "uncertainty" else {}))
    return merged


def make_documents_template(corpus: list[str]) -> dict:
    docs = []
    for cid in corpus:
        fields = {k: {**empty_cell(), "document_id": cid, "source_document_id": cid}
                  for k in FIELD_KEYS}
        docs.append({
            "source_document_id": cid, "title": "", "file": cid,
            "status": "pending", "fields": fields,
        })
    return {"documents": docs}


# ---------------------------------------------------------------------------
# 阶段 0：bootstrap
# ---------------------------------------------------------------------------
def make_manifest(input_dir: Path, inventory: dict, workorder: dict) -> dict:
    return {
        "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
        "input_dir": str(input_dir), "inventory": inventory,
        "workorder": {
            "path": workorder.get("workorder_path"), "ok": workorder.get("ok"),
            "case_id": workorder.get("case_id"), "corpus": workorder.get("corpus"),
        },
        "errors": workorder.get("errors", []),
        "degradations": workorder.get("degradations", []),
        "generated_at": now_iso(),
    }


def make_plan(workorder: dict) -> dict:
    return {
        "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
        "goal": "把同一研究问题下的多篇论文对齐到统一字段，产出可逐格回溯的比较矩阵。",
        "common_fields": FIELD_DICTIONARY,
        "comparability_axes": COMPARABILITY_AXES,
        "documents": [{"source_document_id": cid, "status": "pending"}
                      for cid in workorder.get("corpus", [])],
        "budget": {"total_seconds": 900, "model_requests": 64,
                   "tokens_per_response": 16384},
        "phases": [
            {"id": 0, "name": "骨架落盘", "window": "0-3min", "requests": 6,
             "actions": ["运行 scripts/main.py bootstrap 写 result.json 骨架 + plan.json + manifest.json + documents.json 模板"]},
            {"id": 1, "name": "逐文档抽取", "window": "3-12min", "requests": 24,
             "actions": ["对每个语料文档提取文本（pdf-text-tool；扫描件走 render+ocr）",
                          "按统一字段逐篇填值：value + unit + dataset + metric_basis + condition + locator + 逐字 quote"]},
            {"id": 2, "name": "对齐与可比性", "window": "12-14.5min", "requests": 34,
             "actions": ["运行 scripts/main.py assemble 装配矩阵、六轴可比性检验、冲突归因、evidence_map、report.md"]},
            {"id": 3, "name": "定稿自检", "window": "14.5-15min", "requests": 0,
             "actions": ["运行 scripts/selftest.py --check 校验契约，修正后落盘"]},
        ],
        "generated_at": now_iso(),
    }


def run_bootstrap(input_dir: Path, output_dir: Path, work_dir: Path) -> int:
    inventory = scan_input(input_dir)
    workorder = load_workorder(input_dir, inventory)

    status = "partial"
    if not workorder["ok"]:
        bad = any(str(e).startswith("workorder_unreadable") for e in workorder["errors"])
        status = "input_error" if bad else "insufficient_evidence"
    elif not workorder["corpus"]:
        status = "insufficient_evidence"
        workorder["errors"].append("no_corpus_documents_found")

    skeleton = make_skeleton(workorder["case_id"], workorder["contract"])
    skeleton["status"] = status
    skeleton["errors"] = list(workorder["errors"])
    skeleton["degradations"] = list(workorder["degradations"])
    if status == "insufficient_evidence":
        skeleton["uncertainty"]["not_reported"].append(
            "未找到可用工作单或语料；无法抽取字段，不编造内容。")
    if not workorder["ok"]:
        skeleton["pending_human"].append(
            "工作单缺失或损坏，需人工提供 comparison-workorder.json 后重跑。")
    skeleton["change_log"].append(
        {"at": now_iso(), "event": f"bootstrap:落盘骨架 status={status}"})

    result_path = output_dir / "result.json"
    existing, _ = read_json_safe(result_path)
    final = merge_skeleton(existing, skeleton)
    err = write_json(result_path, final)
    if err:
        minimal = {"case_id": skeleton["case_id"], "status": "input_error",
                   "limitations": ["output_write_failed", err],
                   "change_log": [{"at": now_iso(), "event": "write_degraded"}]}
        write_json(work_dir / "result.minimal.json", minimal)
        print(f"[bootstrap] 写 result.json 失败，已降级：{err}", file=sys.stderr)
        return 2

    write_json(work_dir / "manifest.json", make_manifest(input_dir, inventory, workorder))
    write_json(work_dir / "plan.json", make_plan(workorder))
    write_json(work_dir / "schema.json", {
        "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
        "common_fields": FIELD_DICTIONARY, "comparability_axes": COMPARABILITY_AXES,
    })
    # 阶段 1 的填写模板：逐文档逐字段空单元格，模型只需填值。
    # 幂等：若 documents.json 已存在（模型已填或前次运行），不覆盖。
    docs_path = work_dir / "documents.json"
    if workorder["corpus"] and not docs_path.exists():
        write_json(docs_path, make_documents_template(workorder["corpus"]))

    print(f"[bootstrap] status={final['status']} case_id={final['case_id']!r} "
          f"corpus={len(workorder['corpus'])}")
    return 0


# ---------------------------------------------------------------------------
# 阶段 2：documents.json 校验 + 矩阵装配
# ---------------------------------------------------------------------------
def _cell_value(cell: dict, key: str, default=None):
    return cell.get(key) if isinstance(cell, dict) else default


def validate_documents(docs_obj: dict) -> tuple[list[dict], list[str]]:
    documents = docs_obj.get("documents", []) if docs_obj else []
    if not isinstance(documents, list):
        documents = []
    documents = [d for d in documents if isinstance(d, dict)]
    errors: list[str] = []
    for i, doc in enumerate(documents):
        doc_id = str(doc.get("source_document_id") or doc.get("document_id") or f"doc{i}")
        fields = doc.get("fields")
        if not isinstance(fields, dict):
            errors.append(f"documents[{i}] ({doc_id}): 缺 fields 对象")
            continue
        for fkey in FIELD_KEYS:
            cell = fields.get(fkey)
            if cell is None:
                errors.append(f"documents[{i}] ({doc_id}): 缺字段 {fkey}")
                continue
            if not isinstance(cell, dict):
                errors.append(f"documents[{i}] ({doc_id}): 字段 {fkey} 非对象")
                continue
            status = cell.get("status", "not_reported")
            if status not in CELL_STATUSES:
                errors.append(f"documents[{i}] ({doc_id}): 字段 {fkey} 状态非法 {status!r}")
            if status == "reported":
                if cell.get("value") in (None, "", []):
                    errors.append(f"documents[{i}] ({doc_id}): 字段 {fkey} 标 reported 但缺 value")
                if not str(cell.get("locator", "")).strip():
                    errors.append(f"documents[{i}] ({doc_id}): 字段 {fkey} reported 但缺 locator")
                if not str(cell.get("quote", "")).strip():
                    errors.append(f"documents[{i}] ({doc_id}): 字段 {fkey} reported 但缺逐字 quote")
    return documents, errors


def build_matrix(documents: list[dict]) -> list[dict]:
    """官方 result_shape：matrix = 每字段一行，cells = 各文档单元格。"""
    matrix = []
    for field in FIELD_DICTIONARY:
        fkey = field["key"]
        cells = []
        for doc in documents:
            doc_id = str(doc.get("source_document_id") or doc.get("document_id") or "")
            cell = (doc.get("fields") or {}).get(fkey, {})
            if not isinstance(cell, dict):
                cell = {}
            cells.append({
                "document_id": doc_id,
                "source_document_id": doc_id,
                "paragraph_id": cell.get("paragraph_id") or doc.get("paragraph_id") or "",
                "value": cell.get("value"),
                "units": cell.get("units") or cell.get("unit"),
                "dataset": cell.get("dataset"),
                "metric_basis": cell.get("metric_basis"),
                "condition": cell.get("condition"),
                "locator": cell.get("locator", ""),
                "quote": cell.get("quote", ""),
                "page": cell.get("page"),
                "type": cell.get("type", "text"),
                "status": cell.get("status", "not_reported"),
            })
        matrix.append({"field_id": field["field_id"], "field_key": fkey,
                       "field_name": field["name"], "cells": cells})
    return matrix


# ---------------------------------------------------------------------------
# 六轴可比性 + 结论一致性 + 冲突归因
# ---------------------------------------------------------------------------
def axis_value(doc: dict, axis: dict) -> str | None:
    """取某文档某轴的可比值：优先显式 comparability 块，否则从字段派生。"""
    comp = doc.get("comparability")
    if isinstance(comp, dict) and comp.get(axis["key"]) not in (None, ""):
        return str(comp[axis["key"]])
    fields = doc.get("fields") or {}
    if axis["key"] == "units":
        # units 轴：从 metric/conclusion 单元格的单位派生。
        for fkey in axis["source_fields"]:
            cell = fields.get(fkey)
            if isinstance(cell, dict) and cell.get("units") not in (None, ""):
                return str(cell["units"])
        return None
    for fkey in axis["source_fields"]:
        cell = fields.get(fkey)
        if isinstance(cell, dict) and cell.get("value") not in (None, ""):
            if fkey in ("metric", "conclusion") and cell.get("units"):
                return f"{cell['value']} [{cell['units']}]"
            return str(cell["value"])
    return None


def test_comparability(documents: list[dict]) -> dict:
    doc_ids = [str(d.get("source_document_id") or d.get("document_id") or f"doc{i}")
               for i, d in enumerate(documents)]
    axes_report = []
    pair_records = []
    for axis in COMPARABILITY_AXES:
        values = {}
        for d, did in zip(documents, doc_ids):
            v = axis_value(d, axis)
            nv = norm(v)
            if nv:
                values[did] = {"raw": v, "norm": nv}
        distinct = sorted({it["norm"] for it in values.values()})
        missing = [did for d, did in zip(documents, doc_ids)
                   if norm(axis_value(d, axis)) == ""]
        if not values:
            state = "unknown"
        elif len(distinct) == 1:
            state = "comparable" if not missing else "partial_comparable"
        else:
            state = "noncomparable"
        axes_report.append({
            "axis": axis["key"], "label": axis["label"],
            "definition": axis["definition"], "state": state,
            "distinct_values": distinct, "missing": missing,
            "source_fields": axis["source_fields"],
        })

    # 逐文档对做可比性判定（六轴前置检验）。
    pairs = []
    for i in range(len(documents)):
        for j in range(i + 1, len(documents)):
            differing = []
            unknown = []
            for axis in COMPARABILITY_AXES:
                vi = norm(axis_value(documents[i], axis))
                vj = norm(axis_value(documents[j], axis))
                if vi and vj:
                    if vi != vj:
                        differing.append({"axis": axis["key"], "label": axis["label"],
                                          "value_a": axis_value(documents[i], axis),
                                          "value_b": axis_value(documents[j], axis),
                                          "attribution": axis["attribution"]})
                else:
                    unknown.append(axis["key"])
            if differing:
                verdict = "noncomparable"
            elif any(axis["key"] not in unknown for axis in COMPARABILITY_AXES):
                verdict = "comparable"
            else:
                verdict = "insufficient_evidence"
            pairs.append({
                "document_pair": [doc_ids[i], doc_ids[j]],
                "verdict": verdict,
                "basis": ("六轴任务/口径/单位/材料/污染物/预算对齐" if verdict == "comparable"
                          else "存在条件差异，不得跨组定量综合" if verdict == "noncomparable"
                          else "两文档均未报告可比条件"),
                "differing_conditions": differing,
                "unknown_axes": unknown,
            })
    pair_records = pairs
    return {"axes": axes_report, "pairs": pair_records}


def _conclusion_rows(documents: list[dict]) -> list[dict]:
    rows = []
    for d in documents:
        did = str(d.get("source_document_id") or d.get("document_id") or "")
        cell = (d.get("fields") or {}).get("conclusion")
        if isinstance(cell, dict) and cell.get("status") == "reported" and cell.get("value") not in (None, ""):
            rows.append({"document_id": did, "value": cell.get("value"),
                         "units": cell.get("units"), "locator": cell.get("locator"),
                         "quote": cell.get("quote"), "status": "reported"})
        else:
            rows.append({"document_id": did, "value": None, "units": None,
                         "locator": None, "quote": None, "status": "not_reported"})
    return rows


def analyze_synthesis(documents: list[dict], comparability: dict) -> dict:
    pairs = comparability.get("pairs", [])
    comparable_pairs = [p for p in pairs if p["verdict"] == "comparable"]
    noncomparable_pairs = [p for p in pairs if p["verdict"] == "noncomparable"]

    # 可比子集：由可比对连通分量得到（union-find）。
    doc_ids = [str(d.get("source_document_id") or d.get("document_id") or f"doc{i}")
               for i, d in enumerate(documents)]
    parent = {d: d for d in doc_ids}
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for p in comparable_pairs:
        a, b = p["document_pair"]
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    groups: dict[str, list[str]] = {}
    for d in doc_ids:
        groups.setdefault(find(d), []).append(d)
    comparable_subsets = [sorted(v) for v in groups.values() if len(v) > 1]

    # 结论一致性：在可比子集内判定；无子集时看全部已报结论。
    rows = _conclusion_rows(documents)
    reported = [r for r in rows if r["status"] == "reported"]
    if not reported:
        consensus = "insufficient_evidence"
    else:
        normed = [norm(f"{r['value']} [{r['units']}]") for r in reported]
        distinct = sorted({n for n in normed if n})
        if len(distinct) <= 1:
            consensus = "一致"
        elif len(distinct) < len(reported):
            consensus = "部分一致"
        else:
            consensus = "冲突"

    # 冲突归因：结论不同，但六轴未检测到差异 → 未解释冲突（需人工）。
    conflicts = []
    explained = False
    if consensus in ("部分一致", "冲突"):
        if noncomparable_pairs or any(p["differing_conditions"] for p in pairs):
            explained = True
            seen = set()
            for p in pairs:
                for dc in p.get("differing_conditions", []):
                    key = (p["document_pair"][0], p["document_pair"][1], dc["axis"])
                    if key not in seen:
                        seen.add(key)
                        conflicts.append({
                            "document_pair": p["document_pair"],
                            "axis": dc["axis"],
                            "attribution": dc["attribution"],
                            "value_a": dc["value_a"], "value_b": dc["value_b"],
                        })
        else:
            conflicts.append({
                "document_pair": doc_ids[:2] if len(doc_ids) >= 2 else doc_ids,
                "axis": None,
                "attribution": "未解释冲突",
            })

    allowed = len(comparable_subsets) > 0
    return {
        "allowed": allowed,
        "basis": ("存在可比子集，允许在子集内定量综合" if allowed
                  else "无可比子集，不进行跨文档定量综合"),
        "consensus": consensus,
        "conclusion_comparison": rows,
        "comparable_subsets": comparable_subsets,
        "noncomparable": [p["document_pair"] for p in noncomparable_pairs],
        "conflicts": conflicts,
        "unexplained_conflict": bool(conflicts) and any(c["axis"] is None for c in conflicts),
    }


# ---------------------------------------------------------------------------
# 证据倒排索引 / sources / uncertainty / coverage
# ---------------------------------------------------------------------------
def build_evidence_map(documents: list[dict]) -> dict:
    index: dict[str, list[dict]] = {}
    for doc in documents:
        did = str(doc.get("source_document_id") or doc.get("document_id") or "")
        for fkey, cell in (doc.get("fields") or {}).items():
            if not isinstance(cell, dict):
                continue
            loc, quote = str(cell.get("locator", "")).strip(), str(cell.get("quote", "")).strip()
            if not loc and not quote:
                continue
            key = f"{did}::{fkey}"
            index.setdefault(key, []).append({
                "source_document_id": did, "field": fkey, "locator": loc,
                "paragraph_id": cell.get("paragraph_id", ""), "quote": quote,
                "page": cell.get("page"), "type": cell.get("type", "text"),
            })
    return index


def aggregate_sources(documents: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    out = []
    for doc in documents:
        did = str(doc.get("source_document_id") or doc.get("document_id") or "")
        for fkey, cell in (doc.get("fields") or {}).items():
            if not isinstance(cell, dict):
                continue
            loc = str(cell.get("locator", "")).strip()
            quote = str(cell.get("quote", "")).strip()
            if not loc or not quote:
                continue
            key = (did, fkey, loc, quote)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "source_document_id": did, "field": fkey, "locator": loc,
                "paragraph_id": cell.get("paragraph_id", ""), "quote": quote,
                "page": cell.get("page"), "type": cell.get("type", "text"),
            })
    return out


def aggregate_uncertainty(documents: list[dict], synthesis: dict) -> dict:
    not_reported, low_conf = [], []
    for doc in documents:
        did = str(doc.get("source_document_id") or doc.get("document_id") or "")
        for fkey, cell in (doc.get("fields") or {}).items():
            if not isinstance(cell, dict):
                continue
            st = cell.get("status", "not_reported")
            if st == "not_reported":
                not_reported.append(f"{did}::{fkey}")
            elif st == "low_confidence":
                low_conf.append(f"{did}::{fkey}::{cell.get('note', 'low_confidence')}")
            elif st == "extraction_failed":
                low_conf.append(f"{did}::{fkey}::extraction_failed")
    conflicts = []
    for c in synthesis.get("conflicts", []):
        conflicts.append({
            "document_pair": c.get("document_pair"),
            "axis": c.get("axis"),
            "attribution": c.get("attribution"),
        })
    return {"not_reported": not_reported, "conflicts": conflicts,
            "low_confidence": low_conf}


def compute_coverage(documents: list[dict], comparability: dict, synthesis: dict) -> dict:
    cov = {"documents": len(documents), "fields": len(FIELD_DICTIONARY),
           "cells": 0, "reported": 0, "not_reported": 0, "low_confidence": 0,
           "extraction_failed": 0}
    for doc in documents:
        for fkey, cell in (doc.get("fields") or {}).items():
            if not isinstance(cell, dict):
                continue
            cov["cells"] += 1
            st = cell.get("status", "not_reported")
            if st == "reported":
                cov["reported"] += 1
            elif st == "not_reported":
                cov["not_reported"] += 1
            elif st == "low_confidence":
                cov["low_confidence"] += 1
            elif st == "extraction_failed":
                cov["extraction_failed"] += 1
    cov["comparable_pairs"] = sum(1 for p in comparability["pairs"] if p["verdict"] == "comparable")
    cov["noncomparable_pairs"] = sum(1 for p in comparability["pairs"] if p["verdict"] == "noncomparable")
    cov["conflicts"] = len(synthesis.get("conflicts", []))
    return cov


# ---------------------------------------------------------------------------
# 阶段 2：assemble（装配 result.json + 中间产物 + 可编辑产物）
# ---------------------------------------------------------------------------
def _write_csv(output_dir: Path, matrix: list[dict]) -> str | None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / "comparison_matrix.csv"
        header = ["field_id", "field_key", "field_name", "document_id",
                  "source_document_id", "paragraph_id", "value", "units", "dataset",
                  "metric_basis", "condition", "locator", "status"]
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            for row in matrix:
                for cell in row["cells"]:
                    writer.writerow([
                        row["field_id"], row["field_key"], row["field_name"],
                        cell["document_id"], cell["source_document_id"],
                        cell["paragraph_id"], cell["value"], cell["units"],
                        cell["dataset"], cell["metric_basis"], cell["condition"],
                        cell["locator"], cell["status"],
                    ])
        return None
    except OSError as exc:
        return f"csv_write_failed:{exc}"


def _write_claims(output_dir: Path, documents: list[dict]) -> str | None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / "claims.jsonl"
        lines = []
        for doc in documents:
            did = str(doc.get("source_document_id") or doc.get("document_id") or "")
            for fkey, cell in (doc.get("fields") or {}).items():
                if not isinstance(cell, dict) or cell.get("status") != "reported":
                    continue
                lines.append(json.dumps({
                    "source_document_id": did, "field": fkey, "value": cell.get("value"),
                    "units": cell.get("units"), "locator": cell.get("locator"),
                    "paragraph_id": cell.get("paragraph_id", ""), "quote": cell.get("quote"),
                }, ensure_ascii=False))
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + ("\n" if lines else ""))
        return None
    except OSError as exc:
        return f"claims_write_failed:{exc}"


def _write_report(output_dir: Path, documents: list[dict], comparability: dict,
                  synthesis: dict) -> str | None:
    lines = ["# 多文档比较与整合报告", "",
             "> 本报告由 scripts/main.py assemble 自动生成；结论以 result.json 与逐字 quote 为准。", ""]
    lines.append("## 语料")
    for doc in documents:
        did = doc.get("source_document_id") or doc.get("document_id") or "?"
        lines.append(f"- **{did}**：{doc.get('title') or doc.get('file') or ''}")
    lines.append("")
    lines.append("## 六轴可比性检验")
    for ax in comparability["axes"]:
        lines.append(f"- {ax['label']}（{ax['axis']}）：{ax['state']}；缺失={len(ax['missing'])}")
    lines.append("")
    lines.append("## 可比子集与综合")
    lines.append(f"- 允许定量综合：{'是' if synthesis['allowed'] else '否'}（{synthesis['basis']}）")
    lines.append(f"- 结论一致性：{synthesis['consensus']}")
    if synthesis.get("comparable_subsets"):
        lines.append("- 可比子集：" + "；".join("+".join(s) for s in synthesis["comparable_subsets"]))
    if synthesis.get("noncomparable"):
        lines.append("- 不可比对：" + "；".join("+".join(p) for p in synthesis["noncomparable"]))
    lines.append("")
    lines.append("## 冲突与归因")
    if synthesis.get("conflicts"):
        for c in synthesis["conflicts"]:
            lines.append(f"- {c['attribution']}：{c.get('document_pair')}（轴={c.get('axis')}）")
    else:
        lines.append("- 无可比冲突记录。")
    lines.append("")
    lines.append("## 复核方式")
    lines.append("逐格回溯见 /app/work/evidence_map.json；矩阵见 /app/output/comparison_matrix.csv；"
                 "冲突明细见 /app/output/comparability.json。")
    text = "\n".join(lines) + "\n"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "report.md").write_text(text, encoding="utf-8", newline="\n")
        return None
    except OSError as exc:
        return f"report_write_failed:{exc}"


def run_assemble(input_dir: Path, work_dir: Path, output_dir: Path) -> int:
    docs_obj, _ = read_json_safe(work_dir / "documents.json")
    result_path = output_dir / "result.json"
    result, _ = read_json_safe(result_path)

    if result is None:
        # 兜底：直接写骨架再继续。
        result = make_skeleton("", DEFAULT_CONTRACT)
        result["status"] = "partial"
        write_json(result_path, result)

    if docs_obj is None:
        result.setdefault("errors", []).append("documents.json 缺失，比较阶段未产生矩阵。")
        result.setdefault("change_log", []).append(
            {"at": now_iso(), "event": "assemble:documents.json 缺失，跳过矩阵装配"})
        result["status"] = "partial"
        err = write_json(result_path, result)
        return 0 if err is None else 2

    documents, valid_errors = validate_documents(docs_obj)
    comparability = test_comparability(documents)
    synthesis = analyze_synthesis(documents, comparability)
    matrix = build_matrix(documents)
    evidence = build_evidence_map(documents)
    sources = aggregate_sources(documents)
    uncertainty = aggregate_uncertainty(documents, synthesis)
    coverage = compute_coverage(documents, comparability, synthesis)

    # 中间产物（/app/work，可复核复用）。
    write_json(work_dir / "comparison_matrix.json",
               {"schema_version": SCHEMA_VERSION, "matrix": matrix})
    write_json(work_dir / "evidence_map.json",
               {"schema_version": SCHEMA_VERSION, "index": evidence})
    write_json(work_dir / "conflicts.json",
               {"schema_version": SCHEMA_VERSION, "conflicts": synthesis["conflicts"]})

    # 合并进 result.json（增量，不清空已填字段）。
    result["field_dictionary"] = FIELD_DICTIONARY
    result["matrix"] = matrix
    result["comparability"] = comparability["pairs"]
    result["synthesis"] = synthesis
    result["coverage"] = coverage
    result["sources"] = sources
    result["uncertainty"] = uncertainty
    for e in valid_errors:
        if e not in result.setdefault("errors", []):
            result["errors"].append(e)
    if synthesis.get("unexplained_conflict"):
        msg = "结论取值冲突但六轴未检测到差异，需人工复核隐藏变量与口径。"
        if msg not in result.setdefault("pending_human", []):
            result["pending_human"].append(msg)

    all_ok = all(d.get("status") in ("ok", "reported", None, "pending") for d in documents)
    no_conflict = not valid_errors and not synthesis.get("unexplained_conflict")
    result["status"] = "ok" if (all_ok and no_conflict and len(documents) >= 2) else "partial"
    result.setdefault("change_log", []).append({
        "at": now_iso(),
        "event": f"assemble:docs={len(documents)} cells={coverage['cells']} "
                 f"comparable_pairs={coverage['comparable_pairs']} conflicts={coverage['conflicts']}",
    })

    err = write_json(result_path, result)
    if err:
        print(f"[assemble] 写 result.json 失败：{err}", file=sys.stderr)
        return 2

    # 可编辑 / 人类可读产物（/app/output）。
    _write_csv(output_dir, matrix)
    _write_claims(output_dir, documents)
    write_json(output_dir / "field_dictionary.json",
               {"schema_version": SCHEMA_VERSION, "field_dictionary": FIELD_DICTIONARY})
    write_json(output_dir / "comparability.json",
               {"schema_version": SCHEMA_VERSION, "axes": comparability["axes"],
                "pairs": comparability["pairs"]})
    _write_report(output_dir, documents, comparability, synthesis)

    print(f"[assemble] docs={len(documents)} matrix_fields={len(matrix)} "
          f"comparable_pairs={coverage['comparable_pairs']} "
          f"conflicts={coverage['conflicts']} status={result['status']}")
    return 0


# ---------------------------------------------------------------------------
# 阶段 3：契约校验
# ---------------------------------------------------------------------------
def validate_result(result: dict, contract: dict | None = None) -> list[str]:
    errors = []
    if not isinstance(result, dict):
        return ["result.json 不是 JSON 对象"]
    if "case_id" not in result:
        errors.append("缺 case_id")
    if result.get("status") not in STATUSES:
        errors.append(f"status 不在 {sorted(STATUSES)}")
    for key in ("sources", "uncertainty", "change_log", "field_dictionary",
                "matrix", "comparability", "synthesis", "coverage"):
        if key not in result:
            errors.append(f"缺顶层键 {key}")
    if not isinstance(result.get("sources"), list):
        errors.append("sources 应为数组")
    if not isinstance(result.get("uncertainty"), dict):
        errors.append("uncertainty 应为对象")
    if not isinstance(result.get("change_log"), list):
        errors.append("change_log 应为数组")
    if not isinstance(result.get("matrix"), list):
        errors.append("matrix 应为数组")
    if contract:
        for key in contract:
            if key not in result:
                errors.append(f"缺 output_contract 字段 {key}")
    return errors
