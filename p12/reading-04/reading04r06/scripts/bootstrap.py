#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 阶段 0：输入发现 + 落盘 result.json 骨架 + manifest.json + plan.json

契约：在 3 分钟内先写出一版合法 partial 结果，之后只做增量改进。
本脚本只依赖 Python 标准库，重复运行幂等：已存在的非空字段值不会被清空。

用法：
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

退出码约定：
    0 = 成功（即使 status 降级为 input_error / insufficient_evidence，仍算“成功落盘”）
    2 = 内部致命错误（如输出目录不可写且无法降级）
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
from pathlib import Path

SKILL_NAME = "sci-doc-compare"
SCHEMA_VERSION = "2.0.0"

# 题目未给 output_contract 时的缺省契约字段（与参考约定一致，保留 answer）。
DEFAULT_CONTRACT = {"answer": None}

# 统一字段字典：所有文档必须落到同一套定义上（评分点“对得齐”）。
COMMON_FIELDS = [
    {
        "key": "object",
        "domain": "object",
        "label": "研究对象/材料",
        "definition": "论文考察的研究对象、材料、污染物或系统；归一为同一实体名以便逐格对照。",
        "value_type": "text",
        "record_unit": False,
        "required": True,
        "comparability_axis": "material",
    },
    {
        "key": "dataset",
        "domain": "data",
        "label": "数据来源/数据集",
        "definition": "数据来源、数据集版本、样本量与划分方式；来源与口径随值记录。",
        "value_type": "text",
        "record_unit": False,
        "required": True,
        "comparability_axis": "task",
    },
    {
        "key": "method",
        "domain": "method",
        "label": "方法设置",
        "definition": "核心方法、模型、基线与实验设置；比对时区分方法本身与方法变体。",
        "value_type": "text",
        "record_unit": False,
        "required": True,
        "comparability_axis": "task",
    },
    {
        "key": "condition",
        "domain": "condition",
        "label": "实验条件/规模",
        "definition": "实验条件、对照设置、计算或实验预算、规模；随值记录以便对齐。",
        "value_type": "text",
        "record_unit": False,
        "required": False,
        "comparability_axis": "budget",
    },
    {
        "key": "metric",
        "domain": "metric",
        "label": "评价指标",
        "definition": "评价指标名称与统计口径；单位必须随值记录。",
        "value_type": "text",
        "record_unit": True,
        "required": True,
        "comparability_axis": "metric",
    },
    {
        "key": "conclusion",
        "domain": "conclusion",
        "label": "主要结论/数值",
        "definition": "主要结论的方向、关系强度与关键数值；不得脱离原文。",
        "value_type": "text|number",
        "record_unit": True,
        "required": True,
        "comparability_axis": "metric",
    },
    {
        "key": "limitation",
        "domain": "limitation",
        "label": "局限性",
        "definition": "作者自述或可识别的局限、边界与未覆盖条件；未报告则如实标注。",
        "value_type": "text",
        "record_unit": False,
        "required": False,
        "comparability_axis": None,
    },
]

# 可比性轴：先判定可比性，再决定是否定量综合（评分点“填得准 / 说得清”）。
COMPARABILITY_AXES = [
    {"key": "task", "label": "任务/目标", "source_fields": ["dataset", "method"]},
    {"key": "metric", "label": "评价口径", "source_fields": ["metric"]},
    {"key": "units", "label": "单位", "source_fields": ["metric", "conclusion"]},
    {"key": "material", "label": "材料/对象", "source_fields": ["object"]},
    {"key": "pollutant", "label": "污染物", "source_fields": ["object"]},
    {"key": "budget", "label": "预算/规模", "source_fields": ["condition"]},
]

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 >2MB 跳过并记录


def _now() -> str:
    """返回 ISO8601 本地时间戳（change_log 记录用）。"""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_bytes_head(path: Path, n: int = 8) -> bytes:
    """读取文件头用于魔数识别；失败返回空字节串。"""
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def read_text_safe(path: Path, limit: int = MAX_FILE_BYTES) -> str | None:
    """按 utf-8-sig 读取文本，坏编码返回 None；超限返回 None 并标记。"""
    try:
        if path.stat().st_size > limit:
            return None
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def read_json_safe(path: Path) -> tuple[dict | None, str | None]:
    """读取 JSON；坏 JSON / 坏编码 / 超限返回 (None, 错误描述)。"""
    if not path.exists():
        return None, "missing"
    text = read_text_safe(path)
    if text is None:
        return None, "oversize_or_unreadable"
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"bad_json:{exc.lineno}"
    if not isinstance(obj, dict):
        return None, "not_object"
    return obj, None


def classify_file(path: Path) -> str:
    """按魔数/扩展名分类输入文件。"""
    if path.stat().st_size > MAX_FILE_BYTES:
        return "oversize"
    head = read_bytes_head(path)
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC):
        return "image"
    if head.startswith(JPEG_MAGIC):
        return "image"
    suffix = path.suffix.lower()
    if suffix in {".pdf", ".txt", ".md", ".json", ".csv", ".tsv"}:
        return suffix.lstrip(".")
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}:
        return "image"
    return "other"


def scan_input(input_dir: Path) -> dict:
    """扫描输入目录，返回 inventory。不假设固定文件名或键名。"""
    inventory: dict[str, list[dict]] = {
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
        if name in {"case.json", "comparison-workorder.json", "workorder.json"} or kind == "json":
            if kind == "json" and name in {"case.json", "comparison-workorder.json", "workorder.json"}:
                inventory["workorders"].append(str(path))
            elif kind == "json":
                inventory["texts"].append(str(path))
        elif name == "task.md" or kind == "md":
            inventory["tasks"].append(str(path))
        elif kind == "pdf":
            inventory["pdfs"].append(str(path))
        elif kind == "image":
            inventory["images"].append(str(path))
        elif kind in {"txt", "md", "csv", "tsv"}:
            inventory["texts"].append(str(path))
        else:
            inventory["other"].append(str(path))
    return inventory


def _pick_workorder(inventory: dict, input_dir: Path) -> tuple[Path | None, str | None]:
    """从 inventory 中挑选工作单文件（优先 comparison-workorder.json）。"""
    candidates = inventory.get("workorders", [])
    if not candidates:
        return None, "no_workorder"
    preferred = [c for c in candidates if Path(c).name.lower() == "comparison-workorder.json"]
    if not preferred:
        preferred = [c for c in candidates if Path(c).name.lower() == "case.json"]
    chosen = (preferred or candidates)[0]
    return Path(chosen), None


def load_workorder(input_dir: Path, inventory: dict) -> dict:
    """加载工作单；返回 {ok, case_id, contract, corpus, errors, degradations}。"""
    path, err = _pick_workorder(inventory, input_dir)
    out = {
        "ok": False, "case_id": None, "contract": dict(DEFAULT_CONTRACT),
        "corpus": [], "workorder_path": None, "errors": [], "degradations": [],
    }
    if path is None:
        out["errors"].append(err or "no_workorder")
        return out
    out["workorder_path"] = str(path)
    obj, err2 = read_json_safe(path)
    if obj is None:
        out["errors"].append(f"workorder_unreadable:{err2}")
        return out
    out["ok"] = True
    out["case_id"] = str(obj.get("case_id") or obj.get("id") or path.stem)
    contract = obj.get("output_contract")
    if isinstance(contract, dict) and contract:
        out["contract"] = contract
    else:
        out["contract"] = dict(DEFAULT_CONTRACT)
        out["degradations"].append("missing_output_contract_defaulted_to_answer")
    # 收集语料清单：优先 corpus / documents / sources 键。
    for key in ("corpus", "documents", "sources", "materials", "papers"):
        val = obj.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, dict) and item.get("source_document_id"):
                    out["corpus"].append(item.get("source_document_id"))
                elif isinstance(item, str):
                    out["corpus"].append(item)
    # 工作单未列语料时，才把扫描到的 PDF/文本作为兜底语料。
    if not out["corpus"]:
        for p in inventory.get("pdfs", []):
            out["corpus"].append(Path(p).name)
    out["corpus"] = sorted({str(c) for c in out["corpus"]})
    return out


def load_task(input_dir: Path, inventory: dict) -> str:
    """读取 task.md 文本；缺失时返回简短内置说明（不伪造案例任务）。"""
    for p in inventory.get("tasks", []):
        text = read_text_safe(Path(p))
        if text:
            return text
    # 兜底：读取任意 md/txt 中含“task”的内容。
    for p in inventory.get("texts", []):
        if "task" in Path(p).name.lower():
            text = read_text_safe(Path(p))
            if text:
                return text
    return "（task.md 缺失）按多文档比较默认流程：统一字段、逐文档抽取、可比性检验、冲突归因。"


def make_skeleton(case_id: str | None, contract: dict) -> dict:
    """构造 result.json 骨架。output_contract 全部字段原样回填，缺值给 null/[]。"""
    contracted: dict = {}
    for key in contract:
        contracted[key] = None
    result = {
        "case_id": case_id if case_id else "",
        "status": "partial",
        "workorder_id": case_id if case_id else "",
        **contracted,
        "comparison": {
            "schema_version": SCHEMA_VERSION,
            "common_fields": COMMON_FIELDS,
            "comparability_axes": COMPARABILITY_AXES,
            "matrix": [],
            "synthesis": {
                "comparable_subset": [],
                "noncomparable": [],
                "consensus": None,
                "conflict_attribution": [],
            },
        },
        "sources": [],
        "uncertainty": {
            "not_reported": [],
            "conflicts": [],
            "low_confidence": [],
        },
        "pending_human": [],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {
            "skill": SKILL_NAME,
            "schema_version": SCHEMA_VERSION,
            "generated_at": _now(),
        },
    }
    return result


def make_manifest(input_dir: Path, inventory: dict, workorder: dict) -> dict:
    """构造 manifest.json：输入清单与识别结果。"""
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "input_dir": str(input_dir),
        "inventory": inventory,
        "workorder": {
            "path": workorder.get("workorder_path"),
            "ok": workorder.get("ok"),
            "case_id": workorder.get("case_id"),
            "corpus": workorder.get("corpus"),
        },
        "errors": workorder.get("errors", []),
        "degradations": workorder.get("degradations", []),
        "generated_at": _now(),
    }


def make_plan(workorder: dict, inventory: dict) -> dict:
    """构造 plan.json：字段字典 + 语料清单 + 可比性轴 + 分步预算（中间表示）。"""
    documents = [
        {"source_document_id": cid, "locator": None, "status": "pending"}
        for cid in workorder.get("corpus", [])
    ]
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "goal": "把同一研究问题下的多篇论文对齐到统一字段，产出可逐格回溯的比较矩阵。",
        "common_fields": COMMON_FIELDS,
        "comparability_axes": COMPARABILITY_AXES,
        "documents": documents,
        "budget": {
            "total_seconds": 900,
            "model_requests": 64,
            "tokens_per_response": 16384,
        },
        "phases": [
            {
                "id": 0, "name": "骨架落盘", "window": "0-3min", "requests": 6,
                "actions": ["运行 scripts/bootstrap.py 写 result.json 骨架 + plan.json + manifest.json"],
            },
            {
                "id": 1, "name": "逐文档抽取", "window": "3-12min", "requests": 24,
                "actions": [
                    "对每个语料文档提取文本与坐标块（pdf-text-tool；扫描件走 render+ocr）",
                    "按统一字段逐篇填值：value + unit + locator + quote，写入 /app/work/documents.json",
                ],
            },
            {
                "id": 2, "name": "对齐与可比性", "window": "12-14.5min", "requests": 34,
                "actions": [
                    "运行 scripts/compare.py 装配矩阵、可比性检验、冲突归因",
                    "补齐 evidence_map、conflicts、report.md，更新 result.json",
                ],
            },
            {
                "id": 3, "name": "定稿自检", "window": "14.5-15min", "requests": 0,
                "actions": ["运行 scripts/selftest.py --check 校验契约，修正后落盘"],
            },
        ],
        "generated_at": _now(),
    }


def write_json(path: Path, obj: dict) -> str | None:
    """原子写 JSON（先写 .tmp 再替换）。返回错误描述或 None。"""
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


def log_change(result: dict, message: str) -> None:
    """追加 change_log 条目。"""
    result.setdefault("change_log", []).append({"at": _now(), "event": message})


def merge_skeleton(existing: dict | None, skeleton: dict) -> dict:
    """合并骨架：保留已存在的非空 output_contract 字段值，只补空。"""
    if not existing:
        return skeleton
    merged = dict(skeleton)
    for key, value in existing.items():
        if key in ("change_log",):
            continue
        # output_contract 字段已填值时保留，否则用骨架的空值。
        if value not in (None, "", [], {}):
            merged[key] = value
    merged["change_log"] = existing.get("change_log", [])
    # 保底：始终保留契约键（即使用户旧结果缺键）。
    for key in skeleton.get("comparison", {}).get("common_fields", []):
        pass
    return merged


def run(input_dir: Path, output_dir: Path, work_dir: Path) -> int:
    """主流程：发现输入 → 判定状态 → 写骨架/manifest/plan。"""
    inventory = scan_input(input_dir)
    workorder = load_workorder(input_dir, inventory)
    task_text = load_task(input_dir, inventory)

    # 状态判定（诚实降级，但不崩溃）。
    status = "partial"
    if not workorder["ok"]:
        bad = any(str(e).startswith("workorder_unreadable") for e in workorder["errors"])
        status = "input_error" if bad else "insufficient_evidence"
    elif not workorder["corpus"]:
        status = "insufficient_evidence"
        workorder["errors"].append("no_corpus_documents_found")

    skeleton = make_skeleton(workorder["case_id"], workorder["contract"])
    skeleton["status"] = status
    for err in workorder["errors"]:
        skeleton["errors"].append(err)
    for deg in workorder["degradations"]:
        skeleton["degradations"].append(deg)
    if status == "insufficient_evidence":
        skeleton["uncertainty"]["not_reported"].append(
            "未找到可用语料或工作单；无法抽取字段，不编造内容。"
        )
    if not workorder["ok"]:
        skeleton["pending_human"].append("工作单缺失或损坏，需人工提供 comparison-workorder.json 后重跑。")
    log_change(skeleton, "bootstrap:落盘初始骨架 status=%s" % status)
    log_change(skeleton, "bootstrap:task=%s" % task_text[:80].replace("\n", " "))

    # 写骨架（幂等：已填字段不清空）。
    result_path = output_dir / "result.json"
    existing, _ = read_json_safe(result_path)
    final = merge_skeleton(existing, skeleton)
    err = write_json(result_path, final)
    if err:
        # 写盘失败：降级写最小合法产物到 work 目录，不让进程崩溃。
        minimal = {"case_id": skeleton["case_id"], "status": "input_error",
                   "limitations": ["output_write_failed", err], "change_log": [{"at": _now(), "event": "write_degraded"}]}
        write_json(work_dir / "result.minimal.json", minimal)
        print("[bootstrap] 写 result.json 失败，已降级到 result.minimal.json：%s" % err, file=sys.stderr)
        return 2

    # 中间表示：manifest + plan。
    write_json(work_dir / "manifest.json", make_manifest(input_dir, inventory, workorder))
    write_json(work_dir / "plan.json", make_plan(workorder, inventory))
    # 字段字典独立落一份，供 compare.py 与人工复用。
    write_json(work_dir / "schema.json", {
        "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
        "common_fields": COMMON_FIELDS, "comparability_axes": COMPARABILITY_AXES,
    })

    print("[bootstrap] status=%s case_id=%r corpus=%d output=%s"
          % (final["status"], final["case_id"], len(workorder["corpus"]), result_path))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bootstrap.py",
        description="输入发现与 result.json 骨架落盘（阶段 0，仅标准库）。",
    )
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    args = parser.parse_args(argv)
    try:
        return run(Path(args.input), Path(args.output), Path(args.work))
    except Exception as exc:  # noqa: BLE001 —— 任何异常都不允许留空产物
        try:
            out = Path(args.output)
            out.mkdir(parents=True, exist_ok=True)
            minimal = {"case_id": "", "status": "input_error",
                       "limitations": ["unhandled_exception", repr(exc)],
                       "change_log": [{"at": _now(), "event": "fatal_fallback"}]}
            write_json(out / "result.json", minimal)
        except Exception:  # noqa: BLE001
            pass
        print("[bootstrap] 致命异常，已尝试降级：%r" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
