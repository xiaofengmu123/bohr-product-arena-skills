#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""evidence.py — 证据溯源与鲁棒 I/O 的共享工具库（仅标准库）。

供 bootstrap.py / selftest.py 导入，也可由 Agent 直接调用：
    python3 -B scripts/evidence.py --help

约定：一切结论必须带 locator（页码/列/区块/段落）+ quote（逐字原文）；
冲突保留双方并标 source_conflict，绝不静默择一。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

VALID_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")
MAX_TEXT_FILE = 2 * 1024 * 1024  # 2 MB，超限跳过并记录


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def short_id(prefix: str = "s", length: int = 8) -> str:
    raw = "%s-%s-%d" % (prefix, os.getpid(), time.time_ns())
    return prefix + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:length]


def make_locator(page=None, column=None, block=None, para=None) -> str:
    """规范化 locator，如 p3.col2.b12.p4（page/column/block/para）。"""
    parts = []
    if page not in (None, ""):
        parts.append("p%s" % page)
    if column not in (None, ""):
        parts.append("col%s" % column)
    if block not in (None, ""):
        parts.append("b%s" % block)
    if para not in (None, ""):
        parts.append("p%s" % para)
    return ".".join(parts) or "unknown"


def make_source(locator, quote, page=None, stype=None, note=None) -> dict:
    """构造一条可复核证据：locator + 逐字 quote。quote 为空视为占位。"""
    src = {
        "id": short_id("src"),
        "locator": str(locator),
        "quote": "" if quote is None else str(quote),
    }
    if page not in (None, ""):
        src["page"] = page
    if stype:
        src["type"] = stype
    if note:
        src["note"] = note
    return src


def dedupe_sources(sources) -> list:
    seen, out = set(), []
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        key = (str(s.get("locator", "")), str(s.get("quote", "")))
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def read_bytes(path: str):
    with open(path, "rb") as fh:
        return fh.read()


def sniff_kind(path: str) -> str:
    """按魔数识别 PDF/PNG/JPEG/文本；文本无法解码时标 binary。"""
    try:
        head = read_bytes(path)[:16]
    except OSError:
        return "unreadable"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if b"\x00" in head:
        return "binary"
    for enc in TEXT_ENCODINGS:
        try:
            head.decode(enc)
            return "text"
        except (UnicodeDecodeError, LookupError):
            continue
    return "binary"


def read_text_robust(path: str, limit: int = MAX_TEXT_FILE):
    """按多编码降级读取文本；返回 (text, encoding, error)。"""
    size = os.path.getsize(path) if os.path.exists(path) else 0
    if size > limit:
        return "", None, "oversize(%d>%d)" % (size, limit)
    data = read_bytes(path)
    for enc in TEXT_ENCODINGS:
        try:
            return data.decode(enc), enc, None
        except (UnicodeDecodeError, LookupError):
            continue
    return "", None, "undecodable"


def safe_json_load(path: str):
    """读取 JSON，容忍 BOM/坏编码/坏结构；返回 (obj, error)。"""
    if not os.path.isfile(path):
        return None, "missing"
    text, enc, err = read_text_robust(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:  # 坏 JSON
        return None, "bad_json:%s" % exc


def scan_input(root: str, max_files: int = 2000):
    """遍历输入目录，返回 [{path, rel, kind, size}] 与 {kind: count}。"""
    files, counts = [], {}
    if not os.path.isdir(root):
        return files, counts
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):  # 无符号链接（资源约束）
                continue
            rel = os.path.relpath(full, root).replace("\\", "/")
            try:
                size = os.path.getsize(full)
            except OSError:
                size = 0
            kind = sniff_kind(full)
            counts[kind] = counts.get(kind, 0) + 1
            files.append({"path": full, "rel": rel, "kind": kind, "size": size})
            if len(files) >= max_files:
                return files, counts
    return files, counts


def classify_status(errors, has_material):
    """由输入完备度与运行记录确定诚实状态。

    - 坏 JSON / 非对象 case.json → input_error
    - 无可用材料（空输入或缺材料） → insufficient_evidence
    - 其余 → partial（骨架阶段默认，定稿时由 Agent 上调为 ok）
    """
    if errors:
        return "input_error"
    if not has_material:
        return "insufficient_evidence"
    return "partial"


def atomic_write_json(path: str, obj) -> str:
    """原子写 JSON：先写临时文件再 os.replace，确保不残留半截产物。"""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".tmp-%s-%s.json" % (os.getpid(), time.time_ns()))
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def append_change_log(obj, event, detail=None, **extra):
    entry = {"ts": now_iso(), "event": event}
    if detail:
        entry["detail"] = detail
    entry.update(extra)
    obj.setdefault("change_log", []).append(entry)
    return obj


def empty_uncertainty() -> dict:
    return {"not_reported": [], "conflicts": [], "low_confidence": []}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="evidence.py 自检演示（无副作用）")
    ap.add_argument("--demo", action="store_true", help="演示 locator/source 构造")
    args = ap.parse_args(argv)
    if args.demo:
        loc = make_locator(page=3, column=2, block=12, para=4)
        src = make_source(loc, "λ=1e-3", page=3, stype="text")
        print(json.dumps({"locator": loc, "source": src}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
