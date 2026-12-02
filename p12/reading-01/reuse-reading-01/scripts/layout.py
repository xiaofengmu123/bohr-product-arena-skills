#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout.py — 确定性多栏阅读顺序重建与页眉/页脚分离。

输入：JSONL 块流（--blocks 指向文件，省略或 '-' 读 stdin）。每行一个 JSON 对象：
    {"page": 1, "x0": 72.0, "top": 72.0, "x1": 250.0, "bottom": 90.0,
     "text": "...", "block_id": "b1", "font": "..."}
坐标约定：x 向右增大，top/bottom 向下增大（top < bottom）；同时接受 y0/y1 作为 top/bottom 别名。

输出：
    --out 指向 JSON（每页版面结构 + reading_order + 复用页眉/页脚统计）
    --text-out 指向纯文本（按阅读顺序，页间用换页符分隔；页眉页脚单独列出，不混入正文）

规则是确定性的（无随机成分），同一输入重复运行结果一致。只用标准库。
"""

import argparse
import json
import sys
from collections import Counter


def parse_blocks(stream, warnings):
    blocks = []
    for lineno, line in enumerate(stream, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            b = json.loads(line)
        except (json.JSONDecodeError, ValueError) as e:
            warnings.append("line %d bad json: %s" % (lineno, e))
            continue
        if not isinstance(b, dict):
            warnings.append("line %d not object" % lineno)
            continue
        try:
            page = int(b.get("page"))
            x0 = float(b.get("x0"))
            x1 = float(b.get("x1"))
            top = float(b.get("top", b.get("y0")))
            bottom = float(b.get("bottom", b.get("y1")))
        except (TypeError, ValueError) as e:
            warnings.append("line %d missing/invalid coords: %s" % (lineno, e))
            continue
        text = b.get("text") or b.get("content") or ""
        if x1 < x0:
            x0, x1 = x1, x0
        if bottom < top:
            top, bottom = bottom, top
        blocks.append({
            "page": page,
            "x0": x0, "top": top, "x1": x1, "bottom": bottom,
            "width": round(x1 - x0, 2),
            "text": str(text),
            "block_id": b.get("block_id") or ("b%d" % lineno),
            "font": b.get("font"),
        })
    return blocks


def median_height(blocks):
    hs = sorted(b["bottom"] - b["top"] for b in blocks)
    if not hs:
        return 4.0
    return hs[len(hs) // 2]


def detect_columns(narrow, page_width, gutter_ratio=0.18):
    xs = sorted(set(b["x0"] for b in narrow))
    if len(xs) < 2:
        return 1, None
    gaps = [(xs[i + 1] - xs[i], xs[i], xs[i + 1]) for i in range(len(xs) - 1)]
    best = max(gaps, key=lambda g: g[0])
    if best[0] >= gutter_ratio * page_width:
        return 2, (best[1] + best[2]) / 2.0
    return 1, None


def col_of(b, ncols, split):
    if ncols == 1:
        return 0
    return 0 if ((b["x0"] + b["x1"]) / 2.0) < split else 1


def merge_lines(blocks, tol):
    lines = []
    for b in blocks:
        if lines and abs(b["top"] - lines[-1][0]["top"]) <= tol:
            lines[-1].append(b)
        else:
            lines.append([b])
    for ln in lines:
        ln.sort(key=lambda b: b["x0"])
    return lines


def meta(b, column, region, order):
    return {
        "order": order, "column": column, "region": region,
        "block_id": b["block_id"], "page": b["page"],
        "x0": round(b["x0"], 2), "top": round(b["top"], 2),
        "x1": round(b["x1"], 2), "bottom": round(b["bottom"], 2),
        "text": b["text"],
    }


def process_page(page, blocks, warnings, gutter_ratio=0.18, header_ratio=0.08):
    width = max(b["x1"] for b in blocks)
    height = max(b["bottom"] for b in blocks)
    margin = max(40.0, header_ratio * height)

    headers, footers, body = [], [], []
    for b in blocks:
        if b["top"] < margin:
            headers.append(b)
        elif b["bottom"] > height - margin:
            footers.append(b)
        else:
            body.append(b)

    for b in body:
        b["span"] = b["width"] > 0.7 * width
    full = [b for b in body if b["span"]]
    narrow = [b for b in body if not b["span"]]

    ncols, split = detect_columns(narrow, width, gutter_ratio)
    cols = [[], []]
    for b in narrow:
        cols[col_of(b, ncols, split)].append(b)
    for c in cols:
        c.sort(key=lambda b: (b["top"], b["x0"]))

    full_sorted = sorted(full, key=lambda b: (b["top"], b["x0"]))
    headers_sorted = sorted(headers, key=lambda b: (b["top"], b["x0"]))
    footers_sorted = sorted(footers, key=lambda b: (b["top"], b["x0"]))

    order = 0
    reading_order = []
    for b in full_sorted:
        reading_order.append(meta(b, "full", "full_width", order)); order += 1
    for cidx in range(ncols):
        for b in cols[cidx]:
            reading_order.append(meta(b, cidx, "column", order)); order += 1

    tol = max(2.0, 0.5 * median_height(narrow if narrow else body))
    body_lines = []
    for b in full_sorted:
        body_lines.append(b["text"])
    for cidx in range(ncols):
        for ln in merge_lines(cols[cidx], tol):
            body_lines.append(" ".join(x["text"] for x in ln))

    return {
        "page": page,
        "width": round(width, 2),
        "height": round(height, 2),
        "n_columns": ncols,
        "column_split": round(split, 2) if split is not None else None,
        "headers": [meta(b, None, "header", i) for i, b in enumerate(headers_sorted)],
        "footers": [meta(b, None, "footer", i) for i, b in enumerate(footers_sorted)],
        "reading_order": reading_order,
        "body_text": "\n".join(body_lines),
    }


def finalize(page_outs, repeated_headers, repeated_footers):
    """把页边距内、但既未跨页重复也不像页眉/页脚的长文本块，重新并入正文。

    目的：标题、摘要、长脚注等位于页边距内但属于内容的长块，不应被当作页眉/页脚丢弃；
    运行页眉（短、跨页重复）与页码（短）仍保持分离。规则确定性，可重复。
    """
    for p in page_outs:
        kept_h, moved_h = [], []
        for h in p["headers"]:
            key = h["text"].strip()
            if key and (key in repeated_headers or len(key) <= 80):
                kept_h.append(h)
            else:
                moved_h.append(h)
        p["headers"] = kept_h

        kept_f, moved_f = [], []
        for f in p["footers"]:
            key = f["text"].strip()
            if key and (key in repeated_footers or len(key) <= 80):
                kept_f.append(f)
            else:
                moved_f.append(f)
        p["footers"] = kept_f

        if moved_h or moved_f:
            moved_h = sorted(moved_h, key=lambda m: (m["top"], m["x0"]))
            moved_f = sorted(moved_f, key=lambda m: (m["top"], m["x0"]))
            for m in moved_h:
                m["region"] = "full_width"
                m["column"] = "full"
            for m in moved_f:
                m["region"] = "footnote"
                m["column"] = None
            merged = moved_h + p["reading_order"] + moved_f
            for i, m in enumerate(merged):
                m["order"] = i
            p["reading_order"] = merged

            prefix = "\n".join(m["text"] for m in moved_h)
            suffix = "\n".join(m["text"] for m in moved_f)
            parts = [x for x in (prefix, p["body_text"], suffix) if x]
            p["body_text"] = "\n".join(parts)


def main():
    ap = argparse.ArgumentParser(description="多栏阅读顺序重建")
    ap.add_argument("--blocks", default="-", help="JSONL 块文件路径；省略或 '-' 读 stdin")
    ap.add_argument("--out", default=None, help="结构 JSON 输出路径；省略则打印到 stdout")
    ap.add_argument("--text-out", default=None, help="阅读顺序纯文本输出路径")
    ap.add_argument("--min-gutter-ratio", type=float, default=0.18)
    ap.add_argument("--header-margin-ratio", type=float, default=0.08)
    args = ap.parse_args()

    warnings = []
    if args.blocks in ("", "-"):
        blocks = parse_blocks(sys.stdin, warnings)
    else:
        with open(args.blocks, "r", encoding="utf-8-sig") as f:
            blocks = parse_blocks(f, warnings)

    pages = {}
    for b in blocks:
        pages.setdefault(b["page"], []).append(b)

    page_outs = []
    for pg in sorted(pages):
        page_outs.append(process_page(pg, pages[pg], warnings,
                                      args.min_gutter_ratio, args.header_margin_ratio))

    hdr_counter, ftr_counter = Counter(), Counter()
    for p in page_outs:
        for h in p["headers"]:
            key = h["text"].strip()
            if key:
                hdr_counter[key] += 1
        for f in p["footers"]:
            key = f["text"].strip()
            if key:
                ftr_counter[key] += 1
    threshold = max(2, int(0.5 * max(1, len(page_outs))))
    repeated_headers = [k for k, c in hdr_counter.items() if c >= threshold]
    repeated_footers = [k for k, c in ftr_counter.items() if c >= threshold]

    finalize(page_outs, repeated_headers, repeated_footers)

    texts = []
    for p in page_outs:
        texts.append("[page %d]\n%s" % (p["page"], p["body_text"]))

    result = {
        "schema": "pdf-layout-order-v1",
        "n_pages": len(page_outs),
        "pages": page_outs,
        "repeated_headers": repeated_headers,
        "repeated_footers": repeated_footers,
        "warnings": warnings,
    }
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print("layout written: %s (%d pages, %d warnings)"
              % (args.out, len(page_outs), len(warnings)))
    else:
        json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
        print()

    ordered_text = "\n\f\n".join(texts)
    if args.text_out:
        with open(args.text_out, "w", encoding="utf-8", newline="\n") as f:
            f.write(ordered_text + "\n")
    else:
        sys.stderr.write("(no --text-out given; plain text not written)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
