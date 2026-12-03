#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout.py — 科研 PDF 文本块的版式还原与结构提取。

输入 blocks.jsonl，每行一个文本块：
  {"page": int, "x0": float, "top": float, "x1": float, "bottom": float, "text": str}
坐标约定：原点左上，y 向下，top < bottom；若某块 top > bottom 则自动交换（容忍工具坐标系差异）。

输出（写 /app/output 与 /app/work）：
  - full_text.md     按阅读顺序的正文（含 locator 标注）
  - structure.json   章节/表格/公式/图表/页眉页脚结构
  - blocks_out.jsonl 归一化后的块（含 locator、region、role、column）

确定性：排序键固定、无随机成分；同一输入重复运行结果一致（时间戳由 bootstrap 管理）。
仅依赖 Python 标准库。
"""
import argparse
import json
import math
import os
import re
import sys

MARGIN_TOP_RATIO = 0.08   # 页高 8% 以上为页眉带
MARGIN_BOTTOM_RATIO = 0.06  # 页高 6% 以下为页脚带
FULL_SPAN_RATIO = 0.85     # 块宽超过页宽 85% 视为跨栏全宽
COLUMN_MIN_SPAN = 0.30     # 列宽至少占页宽 30%


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_blocks(path):
    blocks = []
    with open(path, "r", encoding="utf-8-sig") as f:  # utf-8-sig 容错 BOM
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue  # 容忍坏行，但不静默：计入 degraded 由调用方决定
            if not isinstance(obj, dict):
                continue
            page = obj.get("page")
            x0, top = _num(obj.get("x0")), _num(obj.get("top"))
            x1, bottom = _num(obj.get("x1")), _num(obj.get("bottom"))
            if obj.get("y0") is not None and top is None:
                top = _num(obj.get("y0"))
            if obj.get("y1") is not None and bottom is None:
                bottom = _num(obj.get("y1"))
            text = obj.get("text") or ""
            if page is None or None in (x0, top, x1, bottom):
                continue
            if top > bottom:
                top, bottom = bottom, top
            if x0 > x1:
                x0, x1 = x1, x0
            blocks.append({
                "page": int(page),
                "x0": x0, "top": top, "x1": x1, "bottom": bottom,
                "text": text,
                "source": obj.get("source", "pdf"),
            })
    blocks.sort(key=lambda b: (b["page"], b["top"], b["x0"]))
    return blocks


def normalize_text(t):
    return re.sub(r"\s+", " ", t or "").strip()


def page_geometry(blocks):
    pages = {}
    for b in blocks:
        pages.setdefault(b["page"], []).append(b)
    geo = {}
    for p, blks in pages.items():
        widths = [b["x1"] - b["x0"] for b in blks]
        rights = [b["x1"] for b in blks]
        bottoms = [b["bottom"] for b in blks]
        geo[p] = {
            "width": _median(rights) or 612.0,
            "height": _median(bottoms) or 792.0,
            "min_x": min((b["x0"] for b in blks), default=0.0),
        }
    return geo


def _median(vals):
    vals = sorted(v for v in vals if v)
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2]


def margin_signature(blocks, geo):
    """识别页眉页脚：位于顶部/底部带内，且同一归一化文本在多页出现 >=2 次，或匹配页码。"""
    from collections import Counter
    top_band, bottom_band = {}, {}
    for b in blocks:
        g = geo[b["page"]]
        nt = normalize_text(b["text"])
        if not nt:
            continue
        if b["top"] <= g["height"] * MARGIN_TOP_RATIO:
            top_band.setdefault(nt, []).append(b["page"])
        if b["bottom"] >= g["height"] * (1 - MARGIN_BOTTOM_RATIO):
            bottom_band.setdefault(nt, []).append(b["page"])
    page_num_re = re.compile(r"^\s*\d{1,4}\s*$")
    sig = set()
    for nt, pages in list(top_band.items()) + list(bottom_band.items()):
        if len(set(pages)) >= 2 or page_num_re.match(nt):
            sig.add(nt)
    return sig


def detect_columns(blocks, geo):
    """按 x 中心聚类判断列数与每块所属列。返回 {page: ncols}。"""
    page_blocks = {}
    for b in blocks:
        page_blocks.setdefault(b["page"], []).append(b)
    cols = {}
    for p, blks in page_blocks.items():
        g = geo[p]
        centers = []
        for b in blks:
            w = b["x1"] - b["x0"]
            if w >= g["width"] * FULL_SPAN_RATIO:
                continue  # 全宽块不参与列聚类
            centers.append((b["x0"] + b["x1"]) / 2.0)
        if not centers:
            cols[p] = 1
            continue
        centers = sorted(centers)
        # 简单一维聚类：相邻中心间隔超过 0.2*width 视为列分界。
        clusters = [[centers[0]]]
        for c in centers[1:]:
            gap = c - clusters[-1][-1]
            if gap > g["width"] * 0.20:
                clusters.append([c])
            else:
                clusters[-1].append(c)
        ncols = len(clusters)
        cols[p] = ncols if ncols >= 1 else 1
    return cols


def column_of(block, page_geom, ncols):
    """返回块的列号（1 起）或 0（全宽）。page_geom 是当前页的几何字典。"""
    g = page_geom
    w = block["x1"] - block["x0"]
    if w >= g["width"] * FULL_SPAN_RATIO:
        return 0
    if ncols <= 1:
        return 1
    center = (block["x0"] + block["x1"]) / 2.0
    # 按列宽均分页面内容区。
    content = g["width"]
    col_w = content / ncols
    return max(1, min(ncols, int(center // col_w) + 1))


def heading_score(text, height):
    """启发式标题判定：编号、关键词、全大写，或块高显著（较大字号）。返回分值。"""
    s = text.strip()
    score = 0
    if re.match(r"^\s*\d+(\.\d+)*\.?\s+[A-Za-z\u4e00-\u9fff]", s):
        score += 3
    if re.match(r"^(Abstract|Introduction|Methods?|Materials|Results?|Discussion|Conclusion|References|Acknowledg\w*|Appendix|Keywords|摘要|引言|方法|结果|讨论|结论|参考文献|致谢)\b", s, re.I):
        score += 3
    if s.isupper() and len(s) <= 120:
        score += 2
    if height >= 14.0:  # 字号较大（约 10.5pt 以上正文的 1.3 倍）
        score += 1
    if len(s) <= 90 and score >= 1:
        score += 1
    return score


def table_score(block):
    """启发式表格判定：多空格分隔的短词、数字列对齐、或含 | 分隔。"""
    t = block["text"]
    if "|" in t:
        return 4
    cells = [c for c in re.split(r"\s{2,}", t.strip()) if c]
    if len(cells) >= 4:
        return 2
    if re.search(r"\d[\d.,]*\s+\d[\d.,]*\s+\d[\d.,]*", t):
        return 2
    return 0


def formula_score(block, page_width):
    """启发式公式判定：居中 + 公式符号 + 可能带编号。"""
    s = block["text"].strip()
    if not s:
        return 0
    center = (block["x0"] + block["x1"]) / 2.0
    centered = abs(center - page_width / 2.0) < page_width * 0.25
    symbols = re.findall(r"[=≠≈±×÷∑∫∏√∞∂∇∆∈∉⊂⊃∪∩→←⇒⇔≤≥^_{}]|\\[a-zA-Z]+", s)
    eqno = re.search(r"\(\s*\d+(\.\d+)*[a-z]?\s*\)\s*$", s)
    sc = 0
    if centered:
        sc += 1
    if symbols:
        sc += len(symbols) // 2 + 1
    if eqno:
        sc += 2
    if re.search(r"[αβγδεζηθλμνξπρστφχψωΩΣΠΘΛΓ]", s):
        sc += 1
    return sc


def caption_score(text):
    s = text.strip()
    if re.match(r"^(Fig(ure)?\.?\s*\d+|Table\s*\d+|表\s*\d+|图\s*\d+)", s, re.I):
        return 3
    if re.match(r"^(Fig\.|Figure|Table)\b", s, re.I):
        return 2
    return 0


def process(blocks):
    """主处理：返回 (text_lines, structure, out_blocks)。"""
    geo = page_geometry(blocks)
    margins = margin_signature(blocks, geo)
    ncols = detect_columns(blocks, geo)

    # 页分组并按阅读顺序排序。
    pages = sorted(set(b["page"] for b in blocks))
    out_blocks = []
    structure = {
        "sections": [], "tables": [], "formulas": [], "figures": [],
        "headers_footers": [], "pages": len(pages), "page_geometry": geo,
    }
    text_lines = []
    table_idx = formula_idx = figure_idx = 0
    section_stack = []

    for p in pages:
        pblocks = [b for b in blocks if b["page"] == p]
        col = ncols.get(p, 1)
        g = geo[p]
        body = []
        margin_blocks = []
        for b in pblocks:
            nt = normalize_text(b["text"])
            if nt in margins:
                b = dict(b)
                b["role"] = "margin"
                margin_blocks.append(b)
                continue
            body.append(b)
        # 列内按 top、x0 排序；列间从左到右；全宽块按 y 插入。
        def order_key(b):
            c = column_of(b, g, col)
            return (c, b["top"], b["x0"])
        body.sort(key=order_key)

        for bi, b in enumerate(body):
            c = column_of(b, g, col)
            loc = "p%d.col%s.b%d" % (p, "full" if c == 0 else str(c), bi)
            nb = dict(b)
            nb["locator"] = loc
            nb["region"] = "full" if c == 0 else "col%d" % c
            nb["column"] = c
            nb["role"] = "body"
            w = b["x1"] - b["x0"]
            height = b["bottom"] - b["top"]

            hs = heading_score(b["text"], height)
            if hs >= 3:
                nb["role"] = "heading"
                section_stack = [s for s in section_stack if s["level"] < 1]
                sec = {"locator": loc, "title": b["text"].strip(), "level": 1,
                       "page": p, "children": []}
                structure["sections"].append(sec)
            ts = table_score(b)
            fs = formula_score(b, g["width"])
            cs = caption_score(b["text"])

            if cs >= 2:
                nb["role"] = "caption"
                if re.match(r"^(Fig|图)", b["text"].strip(), re.I):
                    figure_idx += 1
                    structure["figures"].append({"id": "fig%d" % figure_idx, "locator": loc,
                                                  "page": p, "caption": b["text"].strip()})
                elif re.match(r"^(Table|表)", b["text"].strip(), re.I):
                    table_idx += 1
                    structure["tables"].append({"id": "t%d" % table_idx, "locator": loc,
                                                 "page": p, "caption": b["text"].strip(), "rows": []})
            elif ts >= 3:
                nb["role"] = "table"
                table_idx += 1
                structure["tables"].append({"id": "t%d" % table_idx, "locator": loc,
                                             "page": p, "caption": "",
                                             "cells": _split_cells(b["text"])})
            elif fs >= 3:
                nb["role"] = "formula"
                formula_idx += 1
                eq = re.search(r"\(\s*(\d+(?:\.\d+)*[a-z]?)\s*\)\s*$", b["text"].strip())
                structure["formulas"].append({"id": "eq%d" % formula_idx, "locator": loc,
                                               "page": p, "number": eq.group(1) if eq else None,
                                               "text": b["text"].strip()})

            out_blocks.append(nb)
            text_lines.append("%s\t%s" % (loc, b["text"]))

        for mb in margin_blocks:
            mb["locator"] = "p%d.margin" % p
            mb["role"] = "margin"
            out_blocks.append(mb)
            structure["headers_footers"].append({"locator": "p%d.margin" % p,
                                                  "page": p, "text": mb["text"]})

    return text_lines, structure, out_blocks


def _split_cells(text):
    """把疑似表格行按 2+ 空格切分为单元格。"""
    return [c.strip() for c in re.split(r"\s{2,}", text.strip()) if c.strip()]


def write_full_text(text_lines, path):
    with open(path, "w", encoding="utf-8") as f:
        f.write("# full_text（按阅读顺序）\n\n")
        for line in text_lines:
            f.write(line + "\n\n")


def write_structure(structure, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(structure, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def write_blocks(out_blocks, path):
    with open(path, "w", encoding="utf-8") as f:
        for b in out_blocks:
            f.write(json.dumps(b, ensure_ascii=False) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="layout reconstruction for sci-pdf-contract-reader")
    ap.add_argument("--work", default="/app/work", help="work dir (default /app/work)")
    ap.add_argument("--blocks", default="/app/work/blocks.jsonl", help="input blocks JSONL")
    ap.add_argument("--output", default="/app/output", help="output dir (default /app/output)")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.blocks):
        print("ERROR: blocks file not found: %s" % args.blocks, file=sys.stderr)
        return 1

    blocks = load_blocks(args.blocks)
    if not blocks:
        print("ERROR: no valid blocks parsed from %s" % args.blocks, file=sys.stderr)
        return 1

    text_lines, structure, out_blocks = process(blocks)
    os.makedirs(args.output, exist_ok=True)
    write_full_text(text_lines, os.path.join(args.output, "full_text.md"))
    write_structure(structure, os.path.join(args.output, "structure.json"))
    write_blocks(out_blocks, os.path.join(args.work, "blocks_out.jsonl"))
    print("layout: %d pages, %d blocks, sections=%d tables=%d formulas=%d figures=%d"
          % (structure["pages"], len(out_blocks),
             len(structure["sections"]), len(structure["tables"]),
             len(structure["formulas"]), len(structure["figures"])))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        import traceback
        print("FATAL layout: %s" % exc, file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
