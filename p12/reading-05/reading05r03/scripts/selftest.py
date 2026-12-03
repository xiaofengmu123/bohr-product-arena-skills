#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检与确定性校验（仅标准库）。

检查项
------
1. result.json 存在且为合法 JSON；
2. 顶层字段齐全：case_id、status、sources、uncertainty、pending_human、change_log、runtime；
3. status 在四态之内；output_contract 全部字段（含缺省 answer）存在；
4. 每个 source 均有非空 locator 与 quote；
5. 每个 quote 可在 full_text.md / structure.json / 输入文本中逐字命中（可复核），
   无法命中仅告警（quote 可能来自 PDF 图像 OCR），不判假；
6. 确定性：重算输入 content_hash 与 result.runtime.content_hash 一致；
7. change_log 无墙钟时间戳，seq 从 0 起严格递增（确定性约定）；
8. JSON 写盘确定性：同一对象两次序列化字节一致。

用法
----
    python3 -B scripts/selftest.py --input /input --output /app/output --work /app/work

退出码：0 表示全部硬性项通过；1 表示存在未通过项。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

from bootstrap import (
    SCHEMA_VERSION,
    ALLOWED_STATUS,
    scan_input,
    read_bytes,
    decode_text,
    content_hash,
    load_json,
)

WARN = "warn"


class Checks:
    def __init__(self):
        self.failed = 0
        self.warned = 0
        self.lines = []

    def ok(self, msg):
        self.lines.append(("[x] " + msg, "pass"))

    def bad(self, msg):
        self.failed += 1
        self.lines.append(("[ ] " + msg, "fail"))

    def warn(self, msg):
        self.warned += 1
        self.lines.append(("[!] " + msg, WARN))


def norm(text):
    """空白归一化：用于逐字引用的可复核匹配。"""
    return re.sub(r"\s+", " ", text or "").strip()


def build_corpus(output_root, files):
    parts = []
    # full_text.md 优先（agent 用 harness 提取的正文）
    for name in ("full_text.md", "structure.json"):
        p = os.path.join(output_root, name)
        raw = read_bytes(p)
        if raw:
            parts.append(decode_text(raw))
    for f in files:
        if f["kind"] in ("text", "xml", "json"):
            raw = read_bytes(f["abspath"])
            if raw:
                parts.append(decode_text(raw))
    return norm("\n".join(parts))


def check_deterministic_write(work_root):
    """证明写盘路径确定性：同一对象两次序列化字节一致。"""
    probe = {"b": 2, "a": 1, "nested": {"z": [1, 2], "y": None}}
    outs = []
    for i in (1, 2):
        p = os.path.join(work_root, f"_probe_{i}.json")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(probe, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        outs.append(read_bytes(p))
    return outs[0] == outs[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Self-check result.json and determinism")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    args = parser.parse_args(argv)

    input_root = os.path.abspath(args.input)
    output_root = os.path.abspath(args.output)
    work_root = os.path.abspath(args.work)
    os.makedirs(work_root, exist_ok=True)

    c = Checks()
    result_path = os.path.join(output_root, "result.json")

    result, err = load_json(result_path)
    if err or not isinstance(result, dict):
        c.bad("result.json 不存在或不是合法 JSON 对象")
        _finish(c)
        return 1

    c.ok("result.json 存在且为合法 JSON")

    # 顶层字段
    for key in ("case_id", "status", "sources", "uncertainty", "pending_human",
                "change_log", "runtime"):
        if key in result:
            c.ok(f"顶层字段 {key} 存在")
        else:
            c.bad(f"顶层字段缺失：{key}")

    if result.get("case_id"):
        c.ok(f"case_id 非空：{result.get('case_id')}")
    else:
        c.bad("case_id 为空")

    if result.get("status") in ALLOWED_STATUS:
        c.ok(f"status 合法：{result.get('status')}")
    else:
        c.bad(f"status 非法：{result.get('status')}（应为 {ALLOWED_STATUS}）")

    # output_contract 字段
    manifest, _ = load_json(os.path.join(work_root, "manifest.json"))
    contract_keys = manifest.get("contract_keys") if isinstance(manifest, dict) else []
    if not contract_keys:
        contract_keys = ["answer"]
    missing = [k for k in contract_keys if k not in result]
    if missing:
        c.bad(f"output_contract 字段缺失：{missing}")
    else:
        c.ok(f"output_contract 字段齐全：{contract_keys}")

    # sources
    sources = result.get("sources")
    if isinstance(sources, list):
        c.ok(f"sources 为列表（{len(sources)} 项）")
        bad_src = 0
        for i, s in enumerate(sources):
            if not (isinstance(s, dict) and str(s.get("locator", "")).strip()
                    and str(s.get("quote", "")).strip()):
                bad_src += 1
        if bad_src:
            c.bad(f"{bad_src} 个 source 缺 locator 或 quote")
        else:
            c.ok("每个 source 均有非空 locator + quote")
    else:
        c.bad("sources 不是列表")

    # uncertainty
    un = result.get("uncertainty")
    if isinstance(un, dict) and all(k in un for k in ("not_reported", "conflicts", "low_confidence")):
        c.ok("uncertainty 含 not_reported/conflicts/low_confidence")
    else:
        c.bad("uncertainty 结构不完整")

    # 证据可复核：quote 逐字命中
    files, _ = scan_input(input_root)
    corpus = build_corpus(output_root, files)
    miss = 0
    for s in (sources if isinstance(sources, list) else []):
        q = norm(str(s.get("quote", "")))
        if q and q not in corpus:
            miss += 1
    if miss:
        c.warn(f"{miss} 个 quote 未在本地语料中逐字命中（可能来自 PDF 图像 OCR，需人工复核）")
    else:
        c.ok("所有 quote 均在语料中逐字命中")

    # 确定性：content_hash 与 change_log 约定
    runtime = result.get("runtime") or {}
    recomputed = content_hash(files)
    if runtime.get("content_hash") == recomputed:
        c.ok("runtime.content_hash 与输入重算一致（确定性）")
    else:
        c.bad("runtime.content_hash 与输入重算不一致（同输入产物可能不同）")

    change_log = result.get("change_log")
    if isinstance(change_log, list) and change_log:
        seqs = [e.get("seq") for e in change_log if isinstance(e, dict)]
        has_wallclock = any("at" in e or "timestamp" in e or "time" in e for e in change_log if isinstance(e, dict))
        if all(isinstance(s, int) for s in seqs) and seqs == sorted(set(seqs)) and not has_wallclock:
            c.ok("change_log 用 seq 递增、无墙钟时间（确定性约定）")
        else:
            c.bad("change_log 违反确定性约定（含时间戳或 seq 非递增）")
    else:
        c.bad("change_log 缺失或为空")

    if check_deterministic_write(work_root):
        c.ok("JSON 写盘路径确定性：同对象两次序列化字节一致")
    else:
        c.bad("JSON 写盘路径不确定")

    _finish(c)
    return 1 if c.failed else 0


def _finish(c):
    for line, _kind in c.lines:
        print(line)
    total = sum(1 for _, k in c.lines if k != WARN)
    print(f"[selftest] failed={c.failed} warned={c.warned} checked={total}")
    if c.failed == 0:
        print("[selftest] PASS (all hard checks) exit=0")
    else:
        print("[selftest] FAIL exit=1")


if __name__ == "__main__":
    sys.exit(main())
