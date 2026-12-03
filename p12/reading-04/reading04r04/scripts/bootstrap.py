#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py —— 输入发现与结果骨架落盘。

职责（阶段 0，须在 0–3 分钟内完成）：
1. 扫描 /input 发现全部文件（PDF/图片/文本/JSON），不假设固定文件名。
2. 解析 case.json（含 case_id 与 output_contract）与 comparison-workorder.json。
3. 写出 /app/work/manifest.json（输入清单）与 /app/output/result.json（合法骨架）。

设计原则：任何中途异常都不允许留下空产物；骨架先落盘，后续阶段只做增量改进。
仅依赖 Python 标准库。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

VERSION = "1.1.0"

# 单文件大小上限（字节），超限跳过并记录，避免把巨型二进制读进内存。
MAX_FILE_BYTES = 2 * 1024 * 1024

# 材料识别魔数。
PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"


def read_text_tolerant(path: Path, limit: int = MAX_FILE_BYTES) -> str:
    """按 utf-8-sig 读取文本，坏编码时降级为替换字符，不崩溃。"""
    if path.stat().st_size > limit:
        raise ValueError("file exceeds size limit")
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def load_json(path: Path):
    """读取 JSON，坏 JSON / 缺失返回 None，不抛出。"""
    if not path.exists():
        return None
    try:
        text = read_text_tolerant(path)
        return json.loads(text)
    except Exception:
        return None


def sniff_kind(path: Path) -> str:
    """依据魔数识别文件类型；无文字层 PDF 与扫描件仍会按 PDF 识别。"""
    if path.stat().st_size > MAX_FILE_BYTES:
        return "oversized"
    try:
        head = path.read_bytes()[:16]
    except OSError:
        return "unreadable"
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC):
        return "image_png"
    if head.startswith(JPEG_MAGIC):
        return "image_jpeg"
    if head.startswith(b"\x47\x49\x46\x38"):
        return "image_gif"
    suffix = path.suffix.lower()
    if suffix in (".json",):
        return "json"
    if suffix in (".md", ".txt", ".csv", ".yaml", ".yml"):
        return "text"
    return "other"


def discover(input_dir: Path) -> dict:
    """扫描输入目录，返回 manifest 原始结构。"""
    manifest = {
        "input_dir": str(input_dir),
        "files": [],
        "pdfs": [],
        "images": [],
        "json_files": [],
        "text_files": [],
        "oversized": [],
        "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if not input_dir.exists():
        return manifest
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file():
            continue
        kind = sniff_kind(p)
        entry = {
            "path": str(p),
            "relative": str(p.relative_to(input_dir)),
            "kind": kind,
            "bytes": p.stat().st_size,
        }
        manifest["files"].append(entry)
        if kind == "pdf":
            manifest["pdfs"].append(entry)
        elif kind.startswith("image_"):
            manifest["images"].append(entry)
        elif kind == "json":
            manifest["json_files"].append(entry)
        elif kind == "text":
            manifest["text_files"].append(entry)
        elif kind == "oversized":
            manifest["oversized"].append(entry)
    return manifest


def normalize_contract(contract):
    """把 output_contract 归一化为 {字段名: 契约描述}。

    支持三种形态：
    - 缺失 → 缺省 {"answer": {"type": "string"}}
    - dict（键即字段名）
    - list（每项取 name/key/id 作为字段名）
    """
    if contract is None:
        return {"answer": {"type": "string"}}
    if isinstance(contract, dict):
        if not contract:
            return {"answer": {"type": "string"}}
        return dict(contract)
    if isinstance(contract, list):
        out = {}
        for i, item in enumerate(contract):
            if isinstance(item, dict):
                key = item.get("name") or item.get("key") or item.get("id") or item.get("field")
                if key is None:
                    key = "field_%d" % i
                out[str(key)] = item
        return out or {"answer": {"type": "string"}}
    return {"answer": {"type": "string"}}


def default_for_contract(desc):
    """根据契约描述给缺省值：数组→[]，对象→{}，其余→null。"""
    if isinstance(desc, dict):
        t = str(desc.get("type", "")).lower()
        if t in ("array", "list"):
            return []
        if t in ("object", "dict", "map"):
            return {}
        if t in ("boolean", "bool"):
            return None
        if t in ("number", "integer", "float", "int"):
            return None
    return None


def build_skeleton(case_id: str, contract: dict, manifest: dict, degradation: dict,
                   status: str = "partial") -> dict:
    """构建结果骨架：契约字段 + 标准信封字段。"""
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    reason = {
        "partial": "skeleton written at bootstrap; pending extraction and comparison",
        "input_error": "case.json is malformed; contract and case identity unreadable",
        "insufficient_evidence": "no usable input materials detected",
    }.get(status, "skeleton written at bootstrap")
    result = {
        "case_id": case_id,
        "status": status,
        "status_reason": reason,
    }
    # 1) output_contract 的全部字段原样回填到顶层，缺值用默认。
    for field, desc in contract.items():
        result[str(field)] = default_for_contract(desc)
    # 2) 标准信封字段。
    result["comparison"] = {
        "question": None,
        "source_documents": [],
        "common_fields": [],
        "matrix": [],
        "comparability": {},
        "conflicts": [],
        "synthesis": None,
    }
    result["sources"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["limitations"] = []
    result["errors"] = list(degradation.get("errors", []))
    result["degradations"] = list(degradation.get("degradations", []))
    result["runtime"] = {
        "tool_version": "sci-multidoc-compare %s" % VERSION,
        "input_files": len(manifest.get("files", [])),
        "pdf_files": len(manifest.get("pdfs", [])),
        "manifest_path": degradation.get("manifest_path"),
        "scanned_at": now,
    }
    result["change_log"] = [
        {
            "ts": now,
            "stage": "bootstrap",
            "action": "skeleton written",
            "status": "partial",
        }
    ]
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="bootstrap.py",
        description="输入发现与结果骨架落盘（阶段 0）。",
    )
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    args = parser.parse_args(argv)

    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)

    degradation = {"errors": [], "degradations": []}
    case_id = "unknown"
    contract = normalize_contract(None)

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        work_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        # 写盘失败：仍尝试写最小合法产物，失败则返回非零。
        degradation["errors"].append("cannot create output/work dir: %s" % exc)

    manifest = discover(input_dir)
    manifest_path = str(work_dir / "manifest.json")
    degradation["manifest_path"] = manifest_path

    # case.json 解析。
    case_path = input_dir / "case.json"
    case_data = load_json(case_path)
    if case_data is None and case_path.exists():
        degradation["degradations"].append("case.json exists but is not valid JSON")
    if isinstance(case_data, dict):
        case_id = str(case_data.get("case_id") or case_data.get("id") or case_data.get("challenge_id") or "unknown")
        contract = normalize_contract(case_data.get("output_contract"))
    elif case_path.exists() and not isinstance(case_data, dict):
        degradation["errors"].append("case.json is not a JSON object")

    # comparison-workorder.json 解析（可缺省）。
    workorder_path = input_dir / "comparison-workorder.json"
    workorder = load_json(workorder_path)
    if workorder_path.exists() and workorder is None:
        degradation["degradations"].append("comparison-workorder.json exists but is not valid JSON")
    if workorder is None:
        degradation["degradations"].append("comparison-workorder.json missing; single-document mode is not a valid comparison")

    # 识别 PDF：多文档比较的核心材料。
    pdfs = manifest.get("pdfs", [])
    if not pdfs:
        degradation["degradations"].append("no PDF corpus documents detected under /input")

    # 骨架状态：坏 case.json → input_error；无任何材料 → insufficient_evidence。
    skeleton_status = "partial"
    if case_path.exists() and case_data is None:
        skeleton_status = "input_error"
    elif not manifest.get("files"):
        skeleton_status = "insufficient_evidence"
    elif not pdfs and not manifest.get("images") and not manifest.get("text_files") \
            and not manifest.get("json_files"):
        skeleton_status = "insufficient_evidence"

    # 把扫描发现的路径信息附加到 manifest，供 compare.py 与 Agent 使用。
    manifest["case_id"] = case_id
    manifest["contract_fields"] = sorted(contract.keys())
    manifest["workorder_present"] = bool(workorder)
    manifest["degradations"] = degradation["degradations"]
    manifest["errors"] = degradation["errors"]

    result = build_skeleton(case_id, contract, manifest, degradation, skeleton_status)

    # 写 manifest.json（工作产物）。
    try:
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
    except OSError as exc:
        degradation["errors"].append("cannot write manifest.json: %s" % exc)

    # 写 result.json 骨架（硬性必需）。
    result_path = output_dir / "result.json"
    try:
        with open(result_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print("bootstrap: skeleton written -> %s (status=%s)" % (result_path, result["status"]))
        print("bootstrap: %d files, %d pdfs, contract fields=%s" % (
            len(manifest.get("files", [])), len(pdfs), sorted(contract.keys())))
    except OSError as exc:
        # 连最小合法产物都写不下时，尽量向 stdout 报错并返回非零。
        print("bootstrap: FATAL cannot write result.json: %s" % exc, file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 —— 兜底，不让骨架阶段崩溃。
        print("bootstrap: unexpected error: %s" % exc, file=sys.stderr)
        traceback.print_exc()
        sys.exit(2)
