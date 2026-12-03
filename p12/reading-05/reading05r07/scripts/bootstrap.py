#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 阶段 0：发现输入、解析 case.json、先落盘一版合法 result.json 骨架。

用法:
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

职责:
    1. 递归扫描 --input，按魔数识别文件类型（PDF/PNG/JPEG/XML/文本），不假设固定文件名或键名。
    2. 读取 case.json（utf-8-sig 容错），提取 case_id 与 output_contract。
    3. 写出 result.json 骨架：含 case_id、status、output_contract 全部字段（缺值 null）、
       sources/uncertainty/pending_human/change_log 及运行时元数据。
    4. 写出 work/manifest.json（发现清单），供后续阶段使用。
    5. 任何异常都降级为合法结果，绝不抛未捕获异常、绝不留空产物。

鲁棒性保证:
    - 空输入目录            -> status=insufficient_evidence，合法落盘
    - case.json 坏 JSON/编码 -> status=input_error（或 partial），仍写合法骨架
    - 缺 output_contract    -> 默认契约字段 answer
    - 单文件超过上限         -> 跳过并记入 degradations
    - 缺 --input/--output/--work -> 使用 /input /app/output /app/work 缺省值
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

VERSION = "2.0.0"
FILE_SIZE_LIMIT = 2 * 1024 * 1024  # 2 MB
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")

# 这些顶层键属于 Skill 自身契约，回填 output_contract 时跳过，避免覆盖。
RESERVED_KEYS = frozenset({
    "case_id", "status", "parsed", "sources", "uncertainty", "pending_human",
    "errors", "degradations", "limitations", "change_log", "runtime",
})


def _now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(change_log, event, detail):
    change_log.append({"ts": _now_utc(), "event": event, "detail": detail})


def _read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def _is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def _is_png(data: bytes) -> bool:
    return data[:8] == b"\x89PNG\r\n\x1a\n"


def _is_jpeg(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff"


def _is_gif(data: bytes) -> bool:
    return data[:6] in (b"GIF87a", b"GIF89a")


def _is_xml(data: bytes) -> bool:
    head = data[:512].lstrip()
    return head.startswith((b"<?xml", b"<math", b"<article", b"<html", b"<"))


def _classify(data: bytes) -> str:
    if _is_pdf(data):
        return "pdf"
    if _is_png(data):
        return "png"
    if _is_jpeg(data):
        return "jpeg"
    if _is_gif(data):
        return "gif"
    if _is_xml(data):
        return "xml"
    return "text"


def _read_json_robust(path):
    """容错读 JSON：返回 (对象, 错误列表)。坏编码/坏 JSON 均不抛异常。"""
    try:
        raw = open(path, "rb").read()
    except OSError as exc:
        return None, [f"无法读取 {path}: {exc}"]
    for enc in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
            return json.loads(text), []
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None, [f"{path} 无法解码为可解析的 JSON 文本"]


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _discover(input_dir):
    """递归发现文件，返回 (manifest_files, degradations)。"""
    files = []
    degradations = []
    if not os.path.isdir(input_dir):
        return files, [f"--input 目录不存在或不可访问: {input_dir}"]

    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        names.sort()
        for name in names:
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                degradations.append(f"无法获取大小 {path}: {exc}")
                continue
            rel = os.path.relpath(path, input_dir).replace("\\", "/")
            files.append((rel, path, size))
    return files, degradations


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="发现输入并落盘 result.json 骨架")
    ap.add_argument("--input", default="/input", help="输入目录（缺省 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（缺省 /app/output）")
    ap.add_argument("--work", default="/app/work", help="临时工作目录（缺省 /app/work）")
    args = ap.parse_args(argv)

    for d in (args.input, args.output, args.work):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as exc:
            print(f"[bootstrap] 无法创建目录 {d}: {exc}", file=sys.stderr)

    change_log = []
    errors = []
    degradations = []
    limitations = []
    _log(change_log, "start", f"bootstrap v{VERSION}")

    # ---- 1. 发现文件 ----
    entries, disc_degrad = _discover(args.input)
    degradations.extend(disc_degrad)

    manifest_files = []
    for rel, path, size in entries:
        if size > FILE_SIZE_LIMIT:
            degradations.append(
                f"跳过超大文件 {rel}（{size} 字节 > 上限 {FILE_SIZE_LIMIT} 字节）")
            manifest_files.append({
                "path": rel, "size": size, "type": "oversized", "status": "skipped",
            })
            continue
        try:
            data = _read_bytes(path)
        except OSError as exc:
            degradations.append(f"无法读取 {rel}: {exc}")
            manifest_files.append({
                "path": rel, "size": size, "type": "unreadable", "status": "skipped",
            })
            continue
        manifest_files.append({
            "path": rel, "size": size, "type": _classify(data), "status": "ok",
        })

    # ---- 2. 读取 case.json ----
    case_path = os.path.join(args.input, "case.json")
    case = None
    case_id = None
    contract = None
    status = "partial"
    case_error = None

    if os.path.isfile(case_path):
        case, case_errors = _read_json_robust(case_path)
        if case_errors:
            case_error = case_errors[0]
        if case is None:
            status = "input_error"
            errors.append(f"case.json 解析失败: {case_error or 'unknown'}")
        elif not isinstance(case, dict):
            status = "input_error"
            errors.append("case.json 顶层不是 JSON 对象")
        else:
            case_id = case.get("case_id") or case.get("id") or case.get("challenge_id")
            contract = case.get("output_contract")
            if contract is None:
                contract = {"answer": None}
                limitations.append("case.json 缺 output_contract，使用默认契约字段 answer")
            elif not isinstance(contract, dict):
                contract = {"answer": None}
                limitations.append("output_contract 不是对象，降级为默认契约 answer")
    else:
        status = "insufficient_evidence"
        limitations.append("未发现 /input/case.json")

    if case_id is None:
        case_id = "unknown"
        limitations.append("case.json 未提供 case_id，置为 'unknown'")

    # ---- 3. 组装骨架 ----
    result = {
        "case_id": str(case_id),
        "status": status,
        "parsed": {
            "representation": "undetermined",
            "formulas": [],
            "variables": [],
            "derivation": {"steps": [], "assumptions": [], "boundaries": []},
            "verification": {"checked": [], "unchecked": [], "unit_issues": []},
            "note": "",
        },
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
        "change_log": change_log,
        "runtime": {
            "started_at": _now_utc(),
            "skill": "sci-formula-math",
            "version": VERSION,
            "file_size_limit": FILE_SIZE_LIMIT,
        },
    }

    # ---- 4. 回填 output_contract（原样键名，缺值 null，未知字段保留） ----
    skipped_contract = []
    for key, value in (contract or {}).items():
        if key in RESERVED_KEYS:
            skipped_contract.append(key)
            continue
        result[key] = value if value is not None else None
    if skipped_contract:
        limitations.append(
            f"output_contract 中与 Skill 保留键冲突的字段已跳过: {', '.join(sorted(skipped_contract))}")
    result.setdefault("answer", None)

    manifest = {
        "version": VERSION,
        "case_id": str(case_id),
        "contract": contract,
        "files": manifest_files,
    }

    # ---- 5. 落盘 ----
    _write_json(os.path.join(args.output, "result.json"), result)
    _write_json(os.path.join(args.work, "manifest.json"), manifest)
    _log(change_log, "skeleton", f"已落盘 result.json 骨架 (status={status})")
    _write_json(os.path.join(args.output, "result.json"), result)

    print(f"[bootstrap] status={status} case_id={case_id} files={len(manifest_files)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
