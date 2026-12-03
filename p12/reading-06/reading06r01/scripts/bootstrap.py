#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py —— 阶段 0：发现输入、读取契约、落盘 result.json 骨架。

用法:
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

职责:
    1. 扫描输入目录（递归），不假设固定文件名/键名；按魔数识别 PDF/PNG/JPEG。
    2. 读取 case.json（utf-8-sig 容错），确定 output_contract，缺失时缺省 {"answer": null}。
    3. 写 /app/work/manifest.json 文件清单，写 /app/output/result.json 合法骨架。
    4. 空输入、缺 case.json、坏 JSON 均降级为合法结果，退出码 0（骨架本身合法）。

仅依赖 Python 标准库。确定性：文件清单排序稳定，无随机成分。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
MAX_SINGLE_FILE = 2 * 1024 * 1024  # 2MB

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = (b"\xff\xd8\xff",)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_bytes(path: str, limit: int = 16) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(limit)


def _looks_like_pdf(path: str) -> bool:
    try:
        return _read_bytes(path, 8).startswith(b"%PDF-")
    except OSError:
        return False


def _looks_like_png(path: str) -> bool:
    try:
        return _read_bytes(path, 8) == PNG_MAGIC
    except OSError:
        return False


def _looks_like_jpeg(path: str) -> bool:
    try:
        return _read_bytes(path, 4) in JPEG_MAGIC
    except OSError:
        return False


def _looks_like_text(path: str) -> bool:
    if path.lower().endswith((".json", ".md", ".txt", ".yaml", ".yml", ".csv", ".py", ".log", ".toml", ".ini")):
        return True
    try:
        with open(path, "rb") as fh:
            head = fh.read(1024)
        # 高比例可打印字节视为文本
        if not head:
            return True
        printable = sum(1 for b in head if b in (9, 10, 13) or 32 <= b < 127 or b >= 128)
        return printable / len(head) > 0.95
    except OSError:
        return False


def _kind_of(path: str, size: int) -> str:
    if size > MAX_SINGLE_FILE:
        return "oversized"
    if _looks_like_pdf(path):
        return "pdf"
    if _looks_like_png(path):
        return "png"
    if _looks_like_jpeg(path):
        return "jpeg"
    if _looks_like_text(path):
        return "text"
    return "unknown"


def scan_input(input_dir: str):
    """递归扫描输入目录，返回稳定排序的文件清单。"""
    items = []
    if not os.path.isdir(input_dir):
        return items, ["input_missing"]
    for root, _dirs, files in os.walk(input_dir):
        for name in files:
            full = os.path.join(root, name)
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            kind = _kind_of(full, size) if size >= 0 else "unreadable"
            items.append({
                "path": rel,
                "abs_path": full,
                "size": size,
                "kind": kind,
            })
    items.sort(key=lambda x: x["path"])
    return items, []


def load_json_robust(path: str):
    """以 utf-8-sig / utf-8 / latin-1 依次尝试解析 JSON。返回 (obj, error_str)。"""
    if not os.path.isfile(path):
        return None, "missing"
    raw = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                raw = fh.read()
            break
        except UnicodeDecodeError:
            continue
    if raw is None:
        return None, "undecodable_encoding"
    try:
        return json.loads(raw), None
    except json.JSONDecodeError as exc:
        return None, "bad_json: %s" % exc


def build_contract(case_obj, errors):
    """确定 output_contract；缺失或非对象时缺省 {"answer": null}。"""
    if isinstance(case_obj, dict) and isinstance(case_obj.get("output_contract"), dict):
        return dict(case_obj["output_contract"])
    errors.append("output_contract_missing_or_invalid")
    return {"answer": None}


PLURAL_HINTS = ("sources", "items", "results", "entries", "list", "answers", "metrics", "parameters", "claims", "methods", "steps", "fields")


def field_default(key: str):
    """骨架阶段把所有契约字段置空：复数语义键给 []，其余给 null，交由 Agent 增量填充。"""
    low = key.lower()
    return [] if low in PLURAL_HINTS or low.endswith(PLURAL_HINTS) else None


def build_skeleton(case_id, contract, status, errors, degradations):
    """构造最小合法 result.json 骨架。"""
    result = {"case_id": case_id, "status": status}
    for key in contract:
        result[key] = field_default(key)
    result["primary_artifacts"] = []
    result["sources"] = []
    result["evidence_map"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = []
    result["runtime"] = {
        "bootstrapped_at": _utc_now(),
        "steps": [],
    }
    result["change_log"] = [{
        "time": _utc_now(),
        "action": "bootstrap_skeleton",
        "status": status,
        "detail": "阶段 0 骨架落盘",
    }]
    return result


def write_json(path: str, obj) -> str | None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return None
    except OSError as exc:
        return "write_failed: %s" % exc


def run(argv):
    parser = argparse.ArgumentParser(
        prog="bootstrap.py",
        description="发现输入、读取契约、落盘 result.json 骨架。")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--case", default="case.json", help="case 文件名（默认 case.json）")
    args = parser.parse_args(argv)

    t0 = time.time()
    errors, degradations = [], []
    items, scan_issues = scan_input(args.input)
    degradations.extend(scan_issues)

    case_path = os.path.join(args.input, args.case)
    case_obj, case_err = load_json_robust(case_path)
    if case_err == "missing":
        errors.append("case_json_missing")
        status = "insufficient_evidence"
    elif case_err:
        errors.append("case_json_unreadable: %s" % case_err)
        status = "input_error"
    else:
        status = "partial"

    case_id = None
    contract = {"answer": None}
    if isinstance(case_obj, dict):
        case_id = case_obj.get("case_id")
        contract = build_contract(case_obj, errors)
    if not isinstance(case_id, str) or not case_id:
        case_id = case_obj.get("id") if isinstance(case_obj, dict) else None
    if not isinstance(case_id, str) or not case_id:
        case_id = "unknown"
        errors.append("case_id_missing")

    # 无任何材料且无 case → 材料不足
    has_material = any(it["kind"] in ("pdf", "png", "jpeg", "text") for it in items)
    if not has_material and not os.path.isfile(case_path):
        status = "insufficient_evidence"

    result = build_skeleton(case_id, contract, status, errors, degradations)
    result["runtime"]["steps"].append({
        "step": "bootstrap",
        "elapsed_s": round(time.time() - t0, 3),
        "files_found": len(items),
    })

    manifest = {
        "case_id": case_id,
        "input_dir": args.input,
        "scanned_at": _utc_now(),
        "files": items,
        "contract": contract,
        "status": status,
    }
    m_err = write_json(os.path.join(args.work, "manifest.json"), manifest)
    if m_err:
        errors.append(m_err)
    r_err = write_json(os.path.join(args.output, "result.json"), result)
    if r_err:
        errors.append(r_err)
        # 写盘失败：尽力写最小产物到 stdout 提示，进程不崩溃
        print(json.dumps({"case_id": case_id, "status": status, "limitations": [r_err]}, ensure_ascii=False))
        return 0

    print(json.dumps({
        "case_id": case_id,
        "status": status,
        "files": len(items),
        "errors": errors,
        "result": os.path.join(args.output, "result.json"),
        "manifest": os.path.join(args.work, "manifest.json"),
    }, ensure_ascii=False))
    return 0


def main():
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
