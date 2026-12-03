#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py —— 阶段 0：输入发现、output_contract 解析、结果骨架落盘。

仅依赖 Python 标准库。扫描 --input 下的 case.json、task.md、图片、表格与 PDF，
在 --output/result.json 写入合法骨架，并把清单写到 --work/manifest.json。
空输入、坏 JSON、缺输入都降级为合法结果；本脚本不因异常崩溃、不写空产物。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys

# 信封保留键：这些键由本 Skill 语义占用，契约同名键放入 result["contract"]。
RESERVED = {
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "runtime", "limitations",
    "contract",
}

DEFAULT_CONTRACT = {"answer": None}

# 体积上限（字节）；超限跳过并记录 degradation。
SIZE_LIMITS = {
    "text": 2 * 1024 * 1024,
    "table": 10 * 1024 * 1024,
    "image": 25 * 1024 * 1024,
    "pdf": 50 * 1024 * 1024,
}

# 图片/PDF 魔数前缀（其余按扩展名兜底）。
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def read_head(path: str, n: int = 16) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def classify(path: str) -> str:
    """按魔数 + 扩展名识别文件类别。"""
    name = path.lower()
    head = read_head(path, 16)
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(_PNG) or head.startswith(_JPEG):
        return "image"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "image"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image"
    if head.startswith(b"PK\x03\x04"):
        return "table" if name.endswith((".xlsx", ".xlsm")) else "archive"
    if name.endswith((".csv", ".tsv", ".tab")):
        return "table"
    if name.endswith((".md", ".txt", ".rst", ".text")):
        return "text"
    if name.endswith(".json"):
        return "data"
    return "other"


def discover(input_dir: str, errors: list, degradations: list) -> list:
    """递归列出输入文件（按路径排序，结果确定）。"""
    files = []
    if not os.path.isdir(input_dir):
        return files
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        names.sort()
        for name in names:
            if name in (".DS_Store", "Thumbs.db"):
                continue
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                errors.append("cannot stat %s: %s" % (path, exc))
                continue
            kind = classify(path)
            limit = SIZE_LIMITS.get(kind, SIZE_LIMITS["text"])
            if size > limit:
                degradations.append(
                    "skip %s (%s, %d bytes > limit %d)"
                    % (os.path.relpath(path, input_dir), kind, size, limit)
                )
                continue
            files.append({
                "path": path,
                "rel": os.path.relpath(path, input_dir),
                "name": name,
                "kind": kind,
                "size": size,
            })
    return files


def load_case_json(input_dir: str, errors: list):
    """返回 (case_path, case_id, contract)。坏 JSON -> contract=None；缺失 -> case_path=None。"""
    candidates = [os.path.join(input_dir, "case.json")]
    if os.path.isdir(input_dir):
        for root, _dirs, names in os.walk(input_dir):
            for n in names:
                if n == "case.json":
                    p = os.path.join(root, n)
                    if p not in candidates:
                        candidates.append(p)
    case_path = None
    for p in candidates:
        if os.path.isfile(p):
            case_path = p
            break
    if case_path is None:
        return None, None, None
    try:
        with open(case_path, "r", encoding="utf-8-sig", errors="replace") as f:
            text = f.read()
        data = json.loads(text)
    except Exception as exc:
        errors.append("case.json invalid JSON: %s" % exc)
        return case_path, None, None
    case_id = data.get("case_id") if isinstance(data, dict) else None
    contract = data.get("output_contract") if isinstance(data, dict) else None
    if not isinstance(contract, dict) or not contract:
        contract = dict(DEFAULT_CONTRACT)
    return case_path, case_id, contract


def build_skeleton(case_id, contract, status, errors, degradations, limitations, note=""):
    """组装合法结果骨架：契约字段逐字对齐到顶层，信封字段补齐。"""
    top = {}
    for key, value in contract.items():
        if key not in RESERVED:
            top[key] = value if value is not None else None
    skeleton = {"case_id": case_id, "status": status}
    skeleton.update(top)
    skeleton.update({
        "sources": [],
        "uncertainty": {
            "not_reported": [],
            "conflicts": [],
            "low_confidence": [],
            "extraction_failed": [],
        },
        "pending_human": [],
        "change_log": [
            {"ts": _now_iso(), "action": "bootstrap_skeleton", "detail": note or ("status=" + status)}
        ],
        "errors": errors,
        "degradations": degradations,
        "runtime": {"start_ts": _now_iso(), "end_ts": None, "tools": []},
        "limitations": limitations,
        "contract": contract,
    })
    return skeleton


def write_json(path: str, obj, errors: list) -> bool:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        return True
    except Exception as exc:
        errors.append("write failed %s: %s" % (path, exc))
        return False


def run(input_dir: str, output_dir: str, work_dir: str):
    errors, degradations, limitations = [], [], []
    files = discover(input_dir, errors, degradations)
    case_path, case_id, contract = load_case_json(input_dir, errors)

    images = [f for f in files if f["kind"] == "image"]
    tables = [f for f in files if f["kind"] == "table"]

    if not os.path.isdir(input_dir):
        status = "insufficient_evidence"
        limitations.append("missing_input_dir")
        contract = dict(DEFAULT_CONTRACT)
        case_id = None
    elif case_path is None:
        status = "insufficient_evidence"
        limitations.append("missing_case_json")
        contract = dict(DEFAULT_CONTRACT)
        case_id = None
    elif contract is None:
        status = "input_error"
        contract = dict(DEFAULT_CONTRACT)
    else:
        status = "partial"
        if not images:
            degradations.append("no image detected in input; primary image missing")

    skeleton = build_skeleton(case_id, contract, status, errors, degradations, limitations)
    result_path = os.path.join(output_dir, "result.json")
    write_json(result_path, skeleton, errors)

    manifest = {
        "case_id": case_id,
        "case_path": case_path,
        "status": status,
        "input_dir": input_dir,
        "files": files,
        "primary_image": images[0]["rel"] if images else None,
        "images": [f["rel"] for f in images],
        "tables": [f["rel"] for f in tables],
        "contract_keys": list(contract.keys()),
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
        "generated_ts": _now_iso(),
    }
    write_json(os.path.join(work_dir, "manifest.json"), manifest, errors)
    return skeleton


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="发现输入并写 result.json 骨架（阶段 0）")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="产物目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    args = p.parse_args(argv)
    skeleton = run(args.input, args.output, args.work)
    print("status=%s case_id=%s" % (skeleton["status"], skeleton["case_id"]))
    print("contract_keys=%s" % list(skeleton["contract"].keys()))
    print("result=%s" % os.path.join(args.output, "result.json"))
    print("manifest=%s" % os.path.join(args.work, "manifest.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
