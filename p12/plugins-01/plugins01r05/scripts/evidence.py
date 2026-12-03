#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
evidence.py —— 证据抽取与规范化。

把 /input 下的文本材料切成可定位片段（locator + 逐字 quote），
并扫描其中的数值与单位，生成可供 result.json 的 `sources`
复用的证据条目。主流程（Agent）在这些片段上定位痛点并回填
problem_and_value / real_usage，从而保证每条关键结论都能指回原文。

仅依赖 Python 标准库。调用方式：
    python3 -B scripts/evidence.py --input /input [--max-per-file 60]
输出：一行 JSON 数组，元素形如
    {"source": "materials/notes.md", "locator": "materials/notes.md#p2",
     "quote": "...", "numbers": ["12.5 mg"], "chars": 120}
"""

import argparse
import json
import os
import re
import sys

MAX_FILE_BYTES = 2 * 1024 * 1024

# 数值 + 可选单位（按材料中常见写法尽力匹配，不追求穷尽）。
NUMBER_RE = re.compile(
    r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
    r"(?:\s*(?:%|‰|kg|mg|µg|g|mL|ml|L|l|cm|mm|µm|nm|m|s|min|h|d|℃|°C|°F|"
    r"Hz|kHz|MHz|V|mV|A|mA|Ω|W|mW|M|mol|mmol|IU|×10[+-]?\d+|e[+-]?\d+))?",
    re.I,
)


def read_text_robust(path, max_bytes=MAX_FILE_BYTES):
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, "stat_error: %s" % e
    if size > max_bytes:
        return None, "too_large"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
            return raw.decode(enc), None
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError as e:
            return None, "read_error: %s" % e
    return None, "undecodable"


def paragraphs(text):
    """按空行 / 段落切分；返回列表，每段去掉首尾空白并折叠内部换行。"""
    blocks = re.split(r"\n\s*\n", text)
    out = []
    for b in blocks:
        b = re.sub(r"\s+", " ", b).strip()
        if b:
            out.append(b)
    return out


def extract_numbers(text):
    return sorted({m.group(0).strip() for m in NUMBER_RE.finditer(text)})[:200]


def segment_file(path, base_dir, max_per_file):
    rel = os.path.relpath(path, base_dir).replace("\\", "/")
    text, err = read_text_robust(path)
    if err is not None:
        return [{
            "source": rel,
            "locator": rel,
            "quote": None,
            "numbers": [],
            "error": err,
        }]
    entries = []
    for i, para in enumerate(paragraphs(text), start=1):
        if len(entries) >= max_per_file:
            break
        entries.append({
            "source": rel,
            "locator": "%s#p%d" % (rel, i),
            "quote": para[:1200],
            "numbers": extract_numbers(para),
            "chars": len(para),
        })
    return entries


def iter_text_files(input_dir):
    ext_ok = {".md", ".txt", ".json", ".csv", ".tsv", ".yaml", ".yml", ".html", ".xml"}
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != ".git"]
        for name in sorted(files):
            if name.startswith("."):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext in ext_ok:
                yield os.path.join(root, name)


def main(argv=None):
    p = argparse.ArgumentParser(description="证据抽取与规范化")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--max-per-file", type=int, default=60, help="每文件最大片段数")
    args = p.parse_args(argv)

    if not os.path.isdir(args.input):
        print(json.dumps({"ok": False, "error": "input_not_found", "entries": []}, ensure_ascii=False))
        return 0

    entries = []
    for path in iter_text_files(args.input):
        entries.extend(segment_file(path, args.input, args.max_per_file))

    # 全局给每条证据一个稳定编号，便于引用。
    for idx, e in enumerate(entries, start=1):
        e["id"] = "ev-%03d" % idx

    print(json.dumps({
        "ok": True,
        "count": len(entries),
        "entries": entries,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
