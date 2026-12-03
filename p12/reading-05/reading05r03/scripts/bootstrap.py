#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 输入发现与结果骨架确定性落盘（仅标准库）。

职责
----
1. 递归扫描输入目录，按魔数 + 扩展名识别 PDF / 图片 / XML / 文本 / JSON 等材料；
2. 读取 case.json（容错 BOM、坏编码、坏 JSON）与 task.md，解析 case_id 与 output_contract；
3. 立即写出一版合法的 result.json 骨架（status=partial）与 /app/work/manifest.json；
4. 缺输入、坏 JSON、超限文件分别降级为 input_error / insufficient_evidence / 跳过并记录；
5. 确定性：排序遍历、sort_keys、LF 换行、不写墙钟时间，同输入两次运行字节级一致。

用法
----
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

SCHEMA_VERSION = "1.0.0"
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB，超限跳过并记录

# 魔数（前若干字节）与文件类别映射
MAGICS = (
    (b"%PDF-", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"PK\x03\x04", "archive"),
)

# 稳定编号使用的兜底 case_id
UNKNOWN_CASE_ID = "unknown"


def eprint(*args):
    print(*args, file=sys.stderr)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def detect_kind(head: bytes, relpath: str) -> str:
    for magic, kind in MAGICS:
        if head.startswith(magic):
            return kind
    lower = relpath.lower()
    if lower.endswith((".xml", ".html", ".xhtml")):
        return "xml"
    if lower.endswith(".json"):
        return "json"
    if lower.endswith((".md", ".txt", ".tex", ".rst")):
        return "text"
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"<"):
        return "xml"
    if stripped.startswith((b"{", b"[")):
        return "json"
    return "other"


def read_bytes(path: str):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        eprint(f"[bootstrap] read failed {path}: {exc}")
        return None


def decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, ValueError):
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path: str):
    data = read_bytes(path)
    if data is None:
        return None, "unreadable"
    try:
        return json.loads(decode_text(data)), None
    except Exception as exc:  # noqa: BLE001
        return None, f"bad_json: {exc}"


def scan_input(root: str):
    """递归扫描，返回 (files, skipped)，均按 relpath 排序。"""
    files = []
    skipped = []
    if not os.path.isdir(root):
        return files, skipped
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            abspath = os.path.join(dirpath, name)
            relpath = os.path.relpath(abspath, root).replace("\\", "/")
            try:
                size = os.path.getsize(abspath)
            except OSError:
                skipped.append({"relpath": relpath, "bytes": 0, "reason": "stat_failed"})
                continue
            if size > MAX_FILE_BYTES:
                skipped.append({"relpath": relpath, "bytes": size, "reason": "oversize"})
                continue
            head = b""
            try:
                with open(abspath, "rb") as fh:
                    head = fh.read(64)
            except OSError:
                skipped.append({"relpath": relpath, "bytes": size, "reason": "read_failed"})
                continue
            files.append({
                "relpath": relpath,
                "abspath": abspath,
                "bytes": size,
                "kind": detect_kind(head, relpath),
            })
    files.sort(key=lambda f: f["relpath"])
    skipped.sort(key=lambda f: f["relpath"])
    return files, skipped


def pick_named(files, names):
    wanted = {n.lower() for n in names}
    for f in files:
        if f["relpath"].split("/")[-1].lower() in wanted:
            return f
    return None


def content_hash(files):
    """输入内容摘要：relpath + 文件 SHA256，按序拼接。同输入必得同一哈希。"""
    h = hashlib.sha256()
    for f in files:
        h.update(f["relpath"].encode("utf-8", "replace"))
        h.update(b"\x00")
        data = read_bytes(f["abspath"])
        if data is None:
            h.update(b"<unreadable>")
        else:
            h.update(sha256_bytes(data).encode("ascii"))
        h.update(b"\x00")
    return h.hexdigest()


def write_json(path, obj):
    """确定性写 JSON：sort_keys、LF、UTF-8，先写临时文件再原子替换。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def build_skeleton(case, contract, files, skipped, errors, degradations):
    case_id = None
    if isinstance(case, dict) and case.get("case_id") is not None:
        case_id = str(case["case_id"])
    if not isinstance(contract, dict) or not contract:
        contract = {"answer": None}
    skeleton = {
        "case_id": case_id or UNKNOWN_CASE_ID,
        "status": "partial",
        "schema_version": SCHEMA_VERSION,
    }
    # output_contract 全部字段原样回填，缺值给 null
    for key in sorted(contract.keys()):
        skeleton[key] = None
    skeleton.update({
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{"seq": 0, "stage": "bootstrap", "note": "result skeleton written"}],
        "errors": list(errors),
        "degradations": list(degradations),
        "limitations": [],
        "artifacts": [],
        "runtime": {
            "schema_version": SCHEMA_VERSION,
            "content_hash": content_hash(files),
            "deterministic": True,
            "skipped_files": skipped,
        },
    })
    return skeleton


def compute_status(case_found, materials_found):
    if not case_found:
        return "input_error"
    if not materials_found:
        return "insufficient_evidence"
    return "partial"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Discover input and write result skeleton")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    args = parser.parse_args(argv)

    input_root = os.path.abspath(args.input)
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)

    errors = []
    degradations = []

    if not os.path.isdir(input_root):
        errors.append(f"input dir missing: {input_root}")
        files, skipped = [], []
        case, contract = None, None
    else:
        files, skipped = scan_input(input_root)
        case_file = pick_named(files, ["case.json"])
        task_file = pick_named(files, ["task.md"])
        case, contract = None, None
        if case_file is None:
            errors.append("case.json not found")
        else:
            case, err = load_json(case_file["abspath"])
            if err:
                errors.append(f"{case_file['relpath']}: {err}")
                case = None
        if isinstance(case, dict):
            contract = case.get("output_contract")
            if contract is None:
                contract = {"answer": None}
                degradations.append("output_contract missing; defaulting to {answer}")
            elif not isinstance(contract, dict):
                contract = {"answer": None}
                degradations.append("output_contract not a dict; defaulting to {answer}")
        if task_file is None:
            degradations.append("task.md not found")

    skeleton = build_skeleton(case, contract, files, skipped, errors, degradations)

    case_found = isinstance(case, dict)
    excluded = {"case.json", "task.md"}
    materials = [f for f in files if f["relpath"].split("/")[-1].lower() not in excluded]
    skeleton["status"] = compute_status(case_found, bool(materials))

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "input_root": input_root,
        "case_id": skeleton["case_id"],
        "contract_keys": [k for k in sorted(contract.keys())] if isinstance(contract, dict) else [],
        "files": [{"relpath": f["relpath"], "kind": f["kind"], "bytes": f["bytes"]} for f in files],
        "skipped": skipped,
        "content_hash": skeleton["runtime"]["content_hash"],
        "errors": errors,
        "degradations": degradations,
    }
    write_json(os.path.join(args.work, "manifest.json"), manifest)
    write_json(os.path.join(args.output, "result.json"), skeleton)
    print(f"[bootstrap] status={skeleton['status']} files={len(files)} "
          f"result={os.path.join(args.output, 'result.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
