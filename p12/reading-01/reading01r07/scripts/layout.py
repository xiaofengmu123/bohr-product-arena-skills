#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout.py — Phase 1: 阅读顺序还原与版式分离（确定性，仅标准库）。

输入 JSONL 块文件，每行:
    {"page": int, "x0": float, "top": float, "x1": float, "bottom": float, "text": str}
输出 structure.json:
    {"pages": [...], "full_text": "...", "meta": {...}}
用法:
    python3 -B scripts/layout.py --blocks /app/work/blocks.jsonl --out /app/work/structure.json
"""

import argparse
import json
import sys

HEADER_RATIO = 0.08
FOOTER_RATIO = 0.08
SPAN_RATIO = 0.55      # 宽度 >= 页宽 55% 视为跨栏块
GAP_RATIO = 1.6        # 行距倍数阈值用于分段


def load_blocks(path):
    blocks = []
    with open(path, "r", encoding="utf-8-sig") as fh:
        for i, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                b = json.loads(line)
            except json.JSONDecodeError as exc:
                print("[layout] skip bad line %d: %s" % (i, exc), file=sys.stderr)
                continue
            if not isinstance(b, dict):
                continue
            try:
                page = int(b.get("page"))
                x0 = float(b.get("x0"))
                top = float(b.get("top"))
                x1 = float(b.get("x1"))
                bottom = float(b.get("bottom"))
                text = str(b.get("text", ""))
            except (TypeError, ValueError):
                print("[layout] skip malformed line %d" % i, file=sys.stderr)
                continue
            blocks.append({"page": page, "x0": x0, "top": top, "x1": x1,
                           "bottom": bottom, "text": text, "line": i})
    return blocks


def _center(b):
    return (b["x0"] + b["x1"]) / 2.0


def _is_span(b, page_width):
    return (b["x1"] - b["x0"]) >= page_width * SPAN_RATIO


def _sort_top(blocks):
    return sorted(blocks, key=lambda b: (b["top"], b["x0"]))


def _split_columns(body, page_width):
    """返回 (spans, col1, col2, n_columns)。单栏时 col2 为空。"""
    if not body:
        return [], [], [], 1
    spans = [b for b in body if _is_span(b, page_width)]
    col_blocks = [b for b in body if not _is_span(b, page_width)]
    if not col_blocks:
        return spans, [], [], 1
    centers = [_center(b) for b in col_blocks]
    lo, hi = min(centers), max(centers)
    if hi - lo <= 0:
        return spans, col_blocks, [], 1
    n_bins = 20
    hist = [0] * n_bins
    for c in centers:
        idx = int((c - lo) / (hi - lo) * (n_bins - 1))
        hist[min(idx, n_bins - 1)] += 1
    best_idx = n_bins // 2
    best_gap = None
    for i in range(2, n_bins - 2):
        gap = sum(hist[i - 2:i + 3])
        if best_gap is None or gap < best_gap:
            best_gap = gap
            best_idx = i
    left_fill = sum(hist[:best_idx])
    right_fill = sum(hist[best_idx:])
    if best_gap <= len(col_blocks) * 0.2 and left_fill > 0 and right_fill > 0:
        threshold = lo + (hi - lo) * best_idx / float(n_bins - 1)
        col1 = [b for b in col_blocks if _center(b) < threshold]
        col2 = [b for b in col_blocks if _center(b) >= threshold]
        return spans, col1, col2, 2
    return spans, col_blocks, [], 1


def _median_height(blocks):
    heights = sorted((b["bottom"] - b["top"]) for b in blocks if b["bottom"] > b["top"])
    if not heights:
        return 8.0
    return heights[len(heights) // 2]


def _group_paragraphs(blocks, col_name, page):
    """同一栏内按 top 排序的块合并为段落，返回段落列表。"""
    blocks = _sort_top(blocks)
    gap_threshold = max(_median_height(blocks) * GAP_RATIO, 2.0)
    paras = []
    cur = []
    for b in blocks:
        if cur:
            prev = cur[-1]
            if b["top"] - prev["bottom"] <= gap_threshold:
                cur.append(b)
            else:
                paras.append(cur)
                cur = [b]
        else:
            cur = [b]
    if cur:
        paras.append(cur)
    result = []
    for idx, group in enumerate(paras, 1):
        text = " ".join(b["text"] for b in group if b["text"])
        result.append({
            "locator": "p%d.%s.b%d" % (page, col_name, idx),
            "text": text,
            "blocks": [{"line": b["line"], "x0": b["x0"], "top": b["top"],
                        "x1": b["x1"], "bottom": b["bottom"], "text": b["text"]}
                       for b in group],
        })
    return result


def analyze_page(blocks):
    page = blocks[0]["page"]
    tops = [b["top"] for b in blocks]
    bottoms = [b["bottom"] for b in blocks]
    page_top = min(tops)
    page_bottom = max(bottoms)
    height = max(page_bottom - page_top, 1.0)
    x0s = [b["x0"] for b in blocks]
    x1s = [b["x1"] for b in blocks]
    page_width = max(max(x1s) - min(x0s), 1.0)
    header_cut = page_top + height * HEADER_RATIO
    footer_cut = page_bottom - height * FOOTER_RATIO

    header, footer, body = [], [], []
    for b in blocks:
        if b["bottom"] <= header_cut:
            header.append(b)
        elif b["top"] >= footer_cut:
            footer.append(b)
        else:
            body.append(b)

    spans, col1, col2, n_cols = _split_columns(body, page_width)

    reading = []
    for b in _sort_top(spans):
        reading.append(dict(type="span", page=b["page"], x0=b["x0"], top=b["top"],
                            x1=b["x1"], bottom=b["bottom"], text=b["text"], line=b["line"]))
    for b in _sort_top(col1):
        reading.append(dict(type="col1", page=b["page"], x0=b["x0"], top=b["top"],
                            x1=b["x1"], bottom=b["bottom"], text=b["text"], line=b["line"]))
    for b in _sort_top(col2):
        reading.append(dict(type="col2", page=b["page"], x0=b["x0"], top=b["top"],
                            x1=b["x1"], bottom=b["bottom"], text=b["text"], line=b["line"]))

    paragraphs = []
    for col_name, col in (("col1", col1), ("col2", col2), ("span", spans)):
        if col:
            paragraphs.extend(_group_paragraphs(col, col_name, page))

    return {
        "page": page,
        "columns": n_cols,
        "page_width": page_width,
        "page_height": height,
        "header": [b["text"] for b in _sort_top(header)],
        "footer": [b["text"] for b in _sort_top(footer)],
        "reading_order": reading,
        "paragraphs": paragraphs,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="阅读顺序还原与版式分离")
    ap.add_argument("--blocks", required=True, help="JSONL 块文件路径")
    ap.add_argument("--out", required=True, help="输出 structure.json 路径")
    args = ap.parse_args(argv)

    blocks = load_blocks(args.blocks)
    if not blocks:
        structure = {"pages": [], "full_text": "",
                     "meta": {"blocks": 0, "note": "empty_or_unreadable_blocks"}}
    else:
        pages_map = {}
        for b in blocks:
            pages_map.setdefault(b["page"], []).append(b)
        pages = [analyze_page(pages_map[p]) for p in sorted(pages_map)]
        full_text = []
        for p in pages:
            full_text.append("=== page %d ===" % p["page"])
            for para in p["paragraphs"]:
                full_text.append(para["text"])
        structure = {"pages": pages, "full_text": "\n".join(full_text),
                     "meta": {"blocks": len(blocks), "pages": len(pages),
                              "algorithm": "deterministic-column-histogram"}}

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(structure, fh, ensure_ascii=False, indent=2)
    print("[layout] 写出 %s (%d blocks)" % (args.out, len(blocks)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
