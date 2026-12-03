#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout.py — PDF 文本块阅读顺序还原与结构拆分（确定性、仅标准库）。

输入：Harness pdf-text-tool 逐块文本（JSONL，每行一个对象）：
    {"page":1,"x0":72.0,"top":90.0,"x1":540.0,"bottom":120.0,"text":"...",
     "font":"Times-Roman","size":10.0}
坐标单位不限（pt 或像素），只要整篇一致即可；坐标按“视觉上 x 向右、top 向下”约定。

输出（写 --work 目录）：
    full_text.md      按阅读顺序的正文（含定位标注与 Markdown 表格）
    structure.json    章节 / 表格 / 公式 / 图表 / 页眉页脚 / 脚注结构
    blocks_norm.jsonl 归一化块（含 seq/col/zone/kind/locator）

确定性保证：
  * 全部排序用固定键（page, top, x0, 原始行号），无随机种子。
  * 列数用排序后的一维贪心聚类，无随机初始化。
  * 同一输入两次运行输出字节一致；结果不写墙钟时间。

用法：
  python3 -B scripts/layout.py --blocks blocks.jsonl --work /app/work
退出码：0 表示已产出两个文件；1 表示 blocks 缺失或不可解析（仍写空结构）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections import Counter

HEADER_FOOTER_BAND = 0.09         # 页高前/后 9% 视为页眉页脚候选区
REPEAT_PAGE_RATIO = 0.6           # 相同文本在 >=60% 页面重复且 ≥2 页 → 页眉/页脚
SPANNER_WIDTH_RATIO = 0.62        # 块宽 >= 页正文宽*此比例视为跨栏块
COLUMN_GAP_RATIO = 0.12           # 一维聚类间距阈值 = 页宽*此比例
MAX_STRUCT_TEXT = 400             # structure.json 每块文本截断长度

SECTION_NAMES = (
    "abstract", "keywords", "introduction", "related work", "background",
    "methods", "method", "materials and methods", "results", "experiments",
    "discussion", "conclusion", "conclusions", "acknowledgment",
    "acknowledgements", "acknowledgments", "references", "appendix",
    "supplementary", "limitations", "future work",
)
HEADING_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3}){0,3})[\s.)\-—]*([A-Z][A-Za-z0-9 ,\-/&:+'’]{2,}|\d.*)?$")
CAPTION_TABLE_RE = re.compile(r"^\s*(table\s+\d+|tab\.?\s*\d+)\b", re.I)
CAPTION_FIG_RE = re.compile(r"^\s*(fig\.?\s*\d+|figure\s+\d+)\b", re.I)
EQ_NUMBER_RE = re.compile(r"^\s*\(?\s*(\d{1,3}(?:\.\d{1,2})?)\s*\)?\s*$")
PAGE_NUMBER_RE = re.compile(r"^\s*[-–—]?\s*\d+\s*(?:of\s*\d+)?\s*[-–—]?\s*$", re.I)
ABSTRACT_RE = re.compile(r"^\s*abstract\b", re.I)
MATH_GLYPHS = set("αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"
                  "∂∇∫∮∑∏√∞≈≠≤≥±×÷⋅→⇒⇔∈∉⊂⊆∪∩¬∧∨∀∃⟨⟩∥⊥°′″")
SUBSUP_HINT_RE = re.compile(r"[\u2070-\u209f\u00b2\u00b3\u00b9]|[_^{}]")


def canonical_dumps(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def parse_blocks(path: str):
    """读 JSONL；每行独立容错，坏行跳过并记录。返回 (blocks, warnings)。"""
    blocks, warnings = [], []
    if not os.path.isfile(path):
        return blocks, ["missing_blocks_file:%s" % path]
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                warnings.append("bad_blocks_line:%d" % lineno)
                continue
            if not isinstance(obj, dict):
                warnings.append("bad_blocks_shape:%d" % lineno)
                continue
            obj.setdefault("page", 1)
            obj.setdefault("x0", 0.0)
            obj.setdefault("top", 0.0)
            obj.setdefault("x1", float(obj.get("x0", 0.0)) + 40.0)
            obj.setdefault("bottom", float(obj.get("top", 0.0)) + 10.0)
            obj.setdefault("text", "")
            obj["_lineno"] = lineno
            blocks.append(obj)
    return blocks, warnings


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def center(b) -> float:
    return (_num(b.get("x0")) + _num(b.get("x1"))) / 2.0


def page_extent(blocks):
    """每页的正文宽度与高度统计。返回 {page: {width, min_x, max_x, ...}}。"""
    per = {}
    for b in blocks:
        p = int(b.get("page", 1))
        rec = per.setdefault(p, {"xs": [], "tops": [], "bottoms": [], "heights": []})
        rec["xs"].append(_num(b.get("x0")))
        rec["xs"].append(_num(b.get("x1")))
        rec["tops"].append(_num(b.get("top")))
        rec["bottoms"].append(_num(b.get("bottom")))
    out = {}
    for p, rec in per.items():
        xs = sorted(rec["xs"])
        heights = sorted(max(0.1, bb - tt) for tt, bb in zip(rec["tops"], rec["bottoms"]))
        out[p] = {
            "min_x": xs[0], "max_x": xs[-1],
            "width": max(1.0, xs[-1] - xs[0]),
            "median_h": heights[len(heights) // 2] if heights else 10.0,
            "min_top": min(rec["tops"]), "max_bottom": max(rec["bottoms"]),
        }
    return out


def greedy_cluster_1d(values, gap):
    """排序后的一维贪心聚类：相邻间距 > gap 即开新簇。确定性。"""
    if not values:
        return []
    values = sorted(values)
    clusters = [[values[0]]]
    for v in values[1:]:
        if v - clusters[-1][-1] > gap:
            clusters.append([v])
        else:
            clusters[-1].append(v)
    return clusters


def is_spanner(b, extent):
    """跨栏块：宽度占页正文宽较大比例。"""
    w = _num(b.get("x1")) - _num(b.get("x0"))
    return (w / extent["width"]) >= SPANNER_WIDTH_RATIO


def assign_columns(page_blocks, extent):
    """两阶段列判定：
    阶段A：对全部块中心聚成一维簇，判定整页是单栏还是多栏；
    阶段B（多栏）：先标跨栏块（宽块），再只对非跨栏块重聚类得到干净列号。
    跨栏块 zone="full"、col=-1；单栏整页 zone="col1"、col=0。
    """
    gap = extent["width"] * COLUMN_GAP_RATIO
    all_centers = [center(b) for b in page_blocks]
    clusters_all = greedy_cluster_1d(all_centers, gap)

    if len(clusters_all) <= 1:
        for b in page_blocks:
            b["col"] = 0
            b["zone"] = "col1"
            b["center"] = center(b)
        left = min(clusters_all[0]) if clusters_all else extent["min_x"]
        right = max(clusters_all[0]) if clusters_all else extent["max_x"]
        return {"columns": 1, "col_lefts": [left], "col_rights": [right],
                "method": "single_column"}

    for b in page_blocks:
        b["_spanner"] = is_spanner(b, extent)
    non_spanner = [b for b in page_blocks if not b.get("_spanner")]
    centers = [center(b) for b in non_spanner]
    clusters = greedy_cluster_1d(centers, gap)
    center_to_col = {}
    for ci, cl in enumerate(clusters):
        for c in cl:
            center_to_col[round(c, 3)] = ci
    for b in page_blocks:
        b["center"] = center(b)
        if b.get("_spanner"):
            b["col"] = -1
            b["zone"] = "full"
        else:
            b["col"] = center_to_col.get(round(center(b), 3), 0)
            b["zone"] = "col%d" % (b["col"] + 1)
    return {"columns": len(clusters),
            "col_lefts": [min(c) for c in clusters],
            "col_rights": [max(c) for c in clusters],
            "method": "two_phase_greedy_spanner"}


def build_repeated(blocks):
    """跨页重复的逐字文本（页眉/页脚候选）。要求 ≥2 页且出现次数达到阈值。"""
    by_page = {}
    for b in blocks:
        t = (b.get("text") or "").strip()
        if not t:
            continue
        by_page.setdefault(int(b.get("page", 1)), set()).add(t)
    counter = Counter()
    for _, texts in by_page.items():
        for t in texts:
            counter[t] += 1
    npages = len(by_page)
    if npages < 2:
        return set()
    threshold = max(2, math.ceil(REPEAT_PAGE_RATIO * npages))
    return {t for t, c in counter.items() if c >= threshold and len(t) <= 80}


def _looks_page_number(text):
    t = text.strip()
    if not t or len(t) > 30:
        return False
    if PAGE_NUMBER_RE.match(t):
        return True
    low = t.lower()
    return low.startswith("page") and any(ch.isdigit() for ch in t)


def classify_margin(b, extent, repeated_texts):
    """页眉/页脚初判：位置 +（跨页重复 或 页码模式）。"""
    top = _num(b.get("top")); bottom = _num(b.get("bottom"))
    span = max(1.0, extent["max_bottom"] - extent["min_top"])
    text = (b.get("text") or "").strip()
    rel_top = (top - extent["min_top"]) / span
    rel_bottom = (bottom - extent["min_top"]) / span
    if rel_top <= HEADER_FOOTER_BAND and text in repeated_texts:
        return "header"
    if rel_bottom >= (1.0 - HEADER_FOOTER_BAND) and (
            text in repeated_texts or _looks_page_number(text)):
        return "footer"
    return "body"


def classify_kind(b, extent, repeated_texts):
    """块级分类：abstract/heading/table_caption/figure_caption/formula/
    equation_number/footnote/header/footer/body/empty。"""
    text = (b.get("text") or "").strip()
    if not text:
        return "empty"
    margin = classify_margin(b, extent, repeated_texts)
    if margin in ("header", "footer"):
        return margin
    if CAPTION_TABLE_RE.match(text):
        return "table_caption"
    if CAPTION_FIG_RE.match(text):
        return "figure_caption"
    if EQ_NUMBER_RE.match(text) and len(text) <= 6:
        return "equation_number"
    if ABSTRACT_RE.match(text):
        return "abstract"
    if _is_heading(text):
        return "heading"
    if _looks_formula(text):
        return "formula"
    if text.startswith(("*", "[", "†", "‡", "§", "^", "1)")) and len(text) < 200:
        return "footnote"
    return "body"


def _is_heading(text):
    low = text.lower().rstrip(".:")
    if low in SECTION_NAMES:
        return True
    if HEADING_RE.match(text) and len(text) <= 90:
        return True
    if text.isupper() and 4 <= len(text) <= 90:
        return True
    return False


def _looks_formula(text):
    if len(text) < 2 or len(text) > 400:
        return False
    if not any(ch in text for ch in MATH_GLYPHS):
        return False
    if SUBSUP_HINT_RE.search(text):
        return True
    sym = sum(1 for ch in text if ch in MATH_GLYPHS or ch in "=+-*/()[]{},.^")
    return sym / max(1, len(text)) >= 0.18


def locator(page, zone, seq):
    return "p%d.%s.b%d" % (page, zone, seq)


def sort_page_blocks(page_blocks):
    """页内阅读顺序：跨栏块按 top 在前，随后各列左→右、列内上→下。"""
    spanners = [b for b in page_blocks if b.get("_spanner")]
    columns = [b for b in page_blocks if not b.get("_spanner")]
    ordered = sorted(spanners, key=lambda b: (_num(b.get("top")), _num(b.get("x0"))))
    for col in sorted({b.get("col", 0) for b in columns}):
        ordered.extend(sorted(
            [b for b in columns if b.get("col", 0) == col],
            key=lambda b: (_num(b.get("top")), _num(b.get("x0")))))
    return ordered


def build_reading_order(blocks):
    """主流程：页眉脚注分类 + 列/跨栏判定 + 页内排序 + 阅读序号与 locator。"""
    extent_map = page_extent(blocks)
    repeated = build_repeated(blocks)
    by_page = {}
    for b in blocks:
        by_page.setdefault(int(b.get("page", 1)), []).append(b)

    for page in sorted(by_page):
        ext = extent_map.get(page)
        if ext is None:
            continue
        for b in by_page[page]:
            b["kind"] = classify_kind(b, ext, repeated)

    ordered = []
    page_cols = {}
    for page in sorted(by_page):
        page_blocks = by_page[page]
        extent = extent_map.get(page, {"width": 1.0, "min_x": 0.0, "max_x": 1.0,
                                       "median_h": 10.0, "min_top": 0.0, "max_bottom": 1.0})
        model = assign_columns(page_blocks, extent)
        page_cols[page] = model
        ordered.extend(sort_page_blocks(page_blocks))

    seq_per_zone = {}
    for b in ordered:
        page = int(b.get("page", 1))
        zone = b.get("zone", "col1")
        key = (page, zone)
        seq_per_zone[key] = seq_per_zone.get(key, 0) + 1
        b["seq"] = seq_per_zone[key]
        b["locator"] = locator(page, zone, b["seq"])
    return ordered, page_cols


def extract_sections(ordered):
    """章节层级：按阅读顺序聚合 heading 及其后内容，保留层级与定位。"""
    sections = []
    current = None
    for b in ordered:
        kind = b.get("kind", "body")
        if kind == "heading":
            current = {
                "id": "sec%d" % (len(sections) + 1),
                "level": _heading_level(b.get("text", "")),
                "title": (b.get("text") or "").strip(),
                "locator": b.get("locator"),
                "page": int(b.get("page", 1)),
                "blocks": [],
            }
            sections.append(current)
        elif current is not None:
            current["blocks"].append({
                "locator": b.get("locator"),
                "kind": kind,
                "text": (b.get("text") or "").strip()[:MAX_STRUCT_TEXT],
            })
            if len(current["blocks"]) > 400:
                current["blocks"] = current["blocks"][-400:]
    return sections


def _heading_level(text):
    m = HEADING_RE.match(text.strip())
    if m and m.group(1):
        return 1 + m.group(1).count(".")
    low = text.strip().lower().rstrip(".:")
    if low in ("abstract", "keywords", "references", "appendix"):
        return 1
    return 2


def _table_cells(text):
    """把含连续空格的表格行按列缝拆成单元格（确定性）。"""
    if not text:
        return []
    return [p for p in re.split(r"\s{2,}", text.strip()) if p != ""]


def _looks_table_row(text):
    if len(text) < 3 or len(text) > 600:
        return False
    return text.count("  ") >= 1 and (any(ch.isdigit() for ch in text) or "|" in text)


def extract_tables(ordered):
    """表格：caption 之后的行组为表体；按列缝拆单元格；跨页续表标 continued_from。"""
    tables = []
    current = None
    for b in ordered:
        kind = b.get("kind", "body")
        text = (b.get("text") or "").strip()
        if kind == "table_caption":
            current = {
                "id": "tab%d" % (len(tables) + 1),
                "caption": text,
                "locator": b.get("locator"),
                "page": int(b.get("page", 1)),
                "rows": [],
                "continued_from": None,
            }
            tables.append(current)
        elif current is not None and kind == "body" and _looks_table_row(text):
            current["rows"].append({"cells": _table_cells(text), "locator": b.get("locator")})
        elif current is not None and kind in ("heading", "figure_caption"):
            current = None
    # 跨页续表：同一 caption 前缀在多个页面出现
    cap_pages = {}
    for t in tables:
        key = re.sub(r"\d+", "#", t["caption"].lower())
        cap_pages.setdefault(key, []).append(t)
    for group in cap_pages.values():
        if len(group) > 1:
            group.sort(key=lambda t: t["page"])
            for i, t in enumerate(group):
                if i > 0:
                    t["continued_from"] = group[i - 1]["id"]
    return tables


def extract_formulas(ordered):
    """公式：formula 块 + 紧跟的 equation_number 合成一条，保留逐字文本。"""
    formulas = []
    pending = None
    for b in ordered:
        kind = b.get("kind", "body")
        text = (b.get("text") or "").strip()
        if kind == "formula":
            pending = {
                "id": "eq%d" % (len(formulas) + 1),
                "text": text,
                "number": None,
                "locator": b.get("locator"),
                "page": int(b.get("page", 1)),
            }
        elif kind == "equation_number" and pending is not None:
            pending["number"] = text.strip("() ")
            formulas.append(pending)
            pending = None
        elif pending is not None and kind == "heading":
            formulas.append(pending)
            pending = None
    if pending is not None:
        formulas.append(pending)
    return formulas


def extract_figures(ordered):
    figures = []
    for b in ordered:
        if b.get("kind") == "figure_caption":
            figures.append({
                "id": "fig%d" % (len(figures) + 1),
                "caption": (b.get("text") or "").strip(),
                "locator": b.get("locator"),
                "page": int(b.get("page", 1)),
            })
    return figures


def build_structure(ordered, page_cols, warnings):
    headers, footers, footnotes = [], [], []
    for b in ordered:
        kind = b.get("kind")
        if kind == "header":
            headers.append({"locator": b.get("locator"), "text": (b.get("text") or "").strip()})
        elif kind == "footer":
            footers.append({"locator": b.get("locator"), "text": (b.get("text") or "").strip()})
        elif kind == "footnote":
            footnotes.append({"locator": b.get("locator"), "text": (b.get("text") or "").strip()})
    return {
        "page_count": len(page_cols),
        "column_model": page_cols,
        "sections": extract_sections(ordered),
        "tables": extract_tables(ordered),
        "formulas": extract_formulas(ordered),
        "figures": extract_figures(ordered),
        "headers": headers,
        "footers": footers,
        "footnotes": footnotes,
        "warnings": warnings,
    }


def render_full_text(ordered, struct):
    """按阅读顺序渲染 full_text.md；表格转 Markdown，公式代码块，段落带 locator。"""
    lines = ["# 科研文献正文（阅读顺序提取）", "",
             "> 由 layout.py 生成；定位标注格式 p页码.区域.b块号（区域：col1/col2/full）。",
             "> 本文件为可编辑中间产物，最终结论以 result.json 的逐字 quote 为准。", ""]
    last_page = None
    pending_rows = []
    for b in ordered:
        page = int(b.get("page", 1))
        if page != last_page:
            lines.append("")
            lines.append("<!-- ===== page %d ===== -->" % page)
            last_page = page
        kind = b.get("kind", "body")
        text = (b.get("text") or "").strip()
        if not text:
            continue
        loc = b.get("locator", "")
        if kind == "heading":
            lines.append("")
            lines.append("#" * min(_heading_level(text) + 1, 4) + " " + text)
        elif kind == "abstract":
            lines.append("")
            lines.append("[%s] **Abstract:** %s" % (loc, re.sub(r"^\s*abstract\s*:?\s*", "", text, flags=re.I)))
        elif kind == "table_caption":
            lines.append("")
            lines.append("**%s** `[%s]`" % (text, loc))
        elif kind == "figure_caption":
            lines.append("")
            lines.append("_[%s] %s_" % (loc, text))
        elif kind == "formula":
            lines.append("")
            lines.append("```math")
            lines.append(text)
            lines.append("```")
        elif kind == "equation_number":
            lines.append("`(%s)` [%s]" % (text.strip("() "), loc))
        elif kind == "header":
            lines.append("<!-- header [%s] %s -->" % (loc, text))
        elif kind == "footer":
            lines.append("<!-- footer [%s] %s -->" % (loc, text))
        elif kind == "footnote":
            lines.append("> [%s] footnote: %s" % (loc, text))
        else:
            if _looks_table_row(text):
                pending_rows.append((text, loc))
                continue
            if pending_rows:
                _flush_table(lines, pending_rows)
                pending_rows = []
            lines.append("")
            lines.append("[%s] %s" % (loc, text))
    if pending_rows:
        _flush_table(lines, pending_rows)
    return "\n".join(lines) + "\n"


def _flush_table(lines, rows):
    if not rows:
        return
    lines.append("")
    ncols = max((len(_table_cells(r[0])) for r in rows), default=1)
    lines.append("| " + " | ".join("col%d" % (i + 1) for i in range(ncols)) + " |")
    lines.append("| " + " | ".join("---" for _ in range(ncols)) + " |")
    for text, loc in rows:
        cells = _table_cells(text)
        cells += [""] * (ncols - len(cells))
        lines.append("| " + " | ".join(cells) + " | `[%s]`" % loc)


def write_norm_blocks(ordered, path):
    rows = []
    for b in ordered:
        rows.append({
            "page": int(b.get("page", 1)),
            "x0": _num(b.get("x0")),
            "top": _num(b.get("top")),
            "x1": _num(b.get("x1")),
            "bottom": _num(b.get("bottom")),
            "text": b.get("text") or "",
            "col": b.get("col", 0),
            "zone": b.get("zone", "col1"),
            "kind": b.get("kind", "body"),
            "seq": b.get("seq", 0),
            "locator": b.get("locator", ""),
            "font": b.get("font", ""),
            "size": _num(b.get("size"), 0.0),
        })
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def run(args) -> int:
    blocks, warnings = parse_blocks(args.blocks)
    os.makedirs(args.work, exist_ok=True)
    if not blocks:
        struct = {"page_count": 0, "column_model": {}, "sections": [],
                  "tables": [], "formulas": [], "figures": [], "headers": [],
                  "footers": [], "footnotes": [], "warnings": warnings}
        empty_text = "# 无可用文本块\n\n> warnings: %s\n" % json.dumps(
            warnings, ensure_ascii=False)
        ordered = []
    else:
        ordered, page_cols = build_reading_order(blocks)
        struct = build_structure(ordered, page_cols, warnings)
        empty_text = render_full_text(ordered, struct)

    full_text_path = os.path.join(args.work, "full_text.md")
    struct_path = os.path.join(args.work, "structure.json")
    blocks_path = os.path.join(args.work, "blocks_norm.jsonl")
    try:
        with open(full_text_path, "w", encoding="utf-8") as fh:
            fh.write(empty_text)
        with open(struct_path, "w", encoding="utf-8") as fh:
            fh.write(canonical_dumps(struct))
        if blocks:
            write_norm_blocks(ordered, blocks_path)
        else:
            with open(blocks_path, "w", encoding="utf-8") as fh:
                fh.write("")
    except OSError as exc:
        print("write_failed:%s" % exc, file=sys.stderr)
        return 1
    print("layout ok: blocks=%d pages=%d tables=%d formulas=%d figures=%d warnings=%d"
          % (len(blocks), struct.get("page_count", 0), len(struct["tables"]),
             len(struct["formulas"]), len(struct["figures"]), len(warnings)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="layout.py",
        description="PDF 文本块阅读顺序还原与结构拆分（确定性、仅标准库）。")
    p.add_argument("--blocks", required=True, help="pdf-text-tool 输出的 JSONL 块文件")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    return p


if __name__ == "__main__":
    sys.exit(run(build_parser().parse_args()))
