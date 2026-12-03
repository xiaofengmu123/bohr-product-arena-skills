#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout.py —— 版面还原：多栏阅读顺序、页眉页脚分离、结构元素识别。

仅依赖 Python 标准库。输入为逐块文本坐标 JSONL（每行一个 JSON 对象，键别名见
BLOCK_ALIASES），输出到 --out 目录：
  full_text.md      按还原阅读顺序拼接的正文（含 locator 标记）
  structure.json    章节 / 表格 / 公式 / 图表 / 栏 / 页眉页脚结构
  blocks.json       定序后的块（含 locator、col、zone、kind、bbox）
  evidence_index.json  locator -> {quote, page, bbox, kind} 逐字证据索引

阅读顺序策略（确定性，无随机成分）：
  单栏页      -> 自上而下；
  多栏页      -> 列主序（左栏自上而下读完，再右栏）；
  多栏且含跨栏浮动块 -> 以全宽块上下边为切点分带，带内列主序。
页眉/页脚按“页面上/下边缘区域 + 跨页重复文本”判定，单独归档，不混入正文。
"""

import argparse
import json
import math
import os
import re
import sys

VERSION = "1.1.0"

BLOCK_ALIASES = {
    "page": ("page", "p", "page_num", "pageno", "page_index"),
    "x0": ("x0", "left", "x", "l", "xmin", "x1_l"),
    "top": ("top", "y0", "y", "t", "ymin", "top_y"),
    "x1": ("x1", "right", "r", "xmax", "width_end"),
    "bottom": ("bottom", "y1", "b", "ymax", "bottom_y"),
    "text": ("text", "txt", "content", "s", "str", "line"),
    "size": ("size", "font_size", "fontsize", "height"),
    "font": ("font", "font_name", "fontname"),
    "bold": ("bold", "is_bold", "b_flag"),
}

_HEADER_TOP_RATIO = 0.10   # 页面顶部 10% 视为页眉候选区
_FOOTER_BOT_RATIO = 0.90   # 页面底部 10% 视为页脚候选区
_SPAN_WIDTH_RATIO = 0.75   # 块宽 >= 页面宽 75% 视为跨栏/全宽块
_REPEAT_MIN_PAGES = 2      # 跨页重复出现 >=2 页判定为页眉/页脚

_HEADING_NUM_RE = re.compile(r"^\d+(?:\.\d+)*\s+\S")
_CAPTION_RE = re.compile(r"^(?:fig(?:ure)?\.?|table|tab\.?|eq(?:uation)?\.?|algorithm|listing)\s*\d+",
                         re.IGNORECASE)
_MATH_CHARS = set("=∑∫∏√∂∇±×÷≤≥∞→←↔∈∉⊂⊆¬∧∨αβγδεζηθλμνξπρστφχψω")
_EQ_NUM_RE = re.compile(r"[\[\(]\s*\d+(?:\.\d+)?\s*[\]\)]\s*$")


def get_alias(obj, key):
    for cand in BLOCK_ALIASES[key]:
        if cand in obj:
            return obj[cand]
    return None


def to_float(v, default=None):
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def to_int(v, default=None):
    f = to_float(v, None)
    if f is None:
        return default
    try:
        return int(f)
    except (TypeError, ValueError):
        return default


def normalize_block(obj, index):
    text = get_alias(obj, "text")
    if text is None:
        return None
    text = str(text).strip()
    if not text:
        return None
    page = to_int(get_alias(obj, "page"), 1)
    if page < 1:
        page = 1
    return {
        "seq": index,
        "page": page,
        "x0": to_float(get_alias(obj, "x0")),
        "top": to_float(get_alias(obj, "top")),
        "x1": to_float(get_alias(obj, "x1")),
        "bottom": to_float(get_alias(obj, "bottom")),
        "text": text,
        "size": to_float(get_alias(obj, "size")),
        "font": get_alias(obj, "font"),
        "bold": bool(get_alias(obj, "bold")) if get_alias(obj, "bold") is not None else None,
    }


def load_blocks(path):
    """读取 JSONL（每行一个对象）或 JSON 数组；容忍单条坏行。"""
    blocks = []
    errors = []
    try:
        raw = open(path, "r", encoding="utf-8-sig").read()
    except OSError as e:
        return blocks, ["read_error:%s" % e]
    # 尝试整体 JSON 数组
    stripped = raw.strip()
    if stripped.startswith("["):
        try:
            data = json.loads(stripped)
            if isinstance(data, list):
                for i, item in enumerate(data):
                    if isinstance(item, dict):
                        b = normalize_block(item, i)
                        if b:
                            blocks.append(b)
                    else:
                        errors.append("non_dict_element:%d" % i)
                return blocks, errors
        except json.JSONDecodeError as e:
            errors.append("array_parse_fail:%s" % e)
    # 逐行 JSONL
    for lineno, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append("line_%d_parse_fail:%s" % (lineno, e))
            continue
        if not isinstance(obj, dict):
            errors.append("line_%d_non_object" % lineno)
            continue
        b = normalize_block(obj, len(blocks))
        if b:
            blocks.append(b)
    return blocks, errors


def page_size(blocks):
    """用块坐标估计页面宽高（PDF 点）。"""
    xs1 = [b["x1"] for b in blocks if b["x1"] is not None]
    ys = [b["bottom"] for b in blocks if b["bottom"] is not None]
    xs0 = [b["x0"] for b in blocks if b["x0"] is not None]
    width = max(xs1) if xs1 else (max(xs0) if xs0 else 0)
    height = max(ys) if ys else 0
    return width, height


def cluster_x0(x0s, page_w):
    """对左边缘 x0 做间隙聚类，返回排序后的列左边缘列表（升序）。"""
    if not x0s:
        return []
    uniq = sorted(set(round(x, 1) for x in x0s))
    threshold = max(24.0, page_w * 0.10)
    clusters = []
    for x in uniq:
        if not clusters or (x - clusters[-1][-1]) > threshold:
            clusters.append([x])
        else:
            clusters[-1].append(x)
    centers = [sum(c) / len(c) for c in clusters]
    return sorted(centers)


def assign_columns(page_blocks, col_centers, page_w):
    """给每个块赋列号；跨栏块赋 'span'，缺坐标块保守归入第 1 栏。"""
    for b in page_blocks:
        if b["_col"] is not None:
            continue
        if b["x0"] is None or b["x1"] is None:
            b["_col"] = 0
            continue
        span = (b["x1"] - b["x0"]) >= page_w * _SPAN_WIDTH_RATIO
        if span:
            b["_col"] = "span"
            continue
        if len(col_centers) <= 1:
            b["_col"] = 0
            continue
        nearest = min(range(len(col_centers)),
                      key=lambda i: abs(b["x0"] - col_centers[i]))
        b["_col"] = nearest
    return col_centers


def normalize_text_for_repeat(text):
    """去掉页码数字做重复判定，避免 '3' 与 '4' 被误判为不同文本。"""
    t = re.sub(r"\s+", " ", text).strip().lower()
    t = re.sub(r"\b\d{1,4}\b", "#", t)
    return t


def mark_zones(pages, page_h):
    """判定每页页眉/页脚：先按边缘区域，再用跨页重复文本确认。"""
    if page_h <= 0:
        return
    for pg in pages.values():
        for b in pg:
            if b["top"] is None or b["bottom"] is None:
                b["_zone"] = "body"
                continue
            if b["bottom"] <= page_h * _HEADER_TOP_RATIO:
                b["_zone"] = "header_candidate"
            elif b["top"] >= page_h * _FOOTER_BOT_RATIO:
                b["_zone"] = "footer_candidate"
            else:
                b["_zone"] = "body"

    # 统计候选区文本跨页重复次数
    from collections import defaultdict
    header_counts = defaultdict(int)
    footer_counts = defaultdict(int)
    for pg in pages.values():
        for b in pg:
            key = normalize_text_for_repeat(b["text"])
            if b["_zone"] == "header_candidate":
                header_counts[key] += 1
            elif b["_zone"] == "footer_candidate":
                footer_counts[key] += 1

    for pg in pages.values():
        for b in pg:
            key = normalize_text_for_repeat(b["text"])
            if b["_zone"] == "header_candidate":
                b["_zone"] = "header" if header_counts[key] >= _REPEAT_MIN_PAGES else "body"
            elif b["_zone"] == "footer_candidate":
                b["_zone"] = "footer" if footer_counts[key] >= _REPEAT_MIN_PAGES else "body"


def multi_col_order(cols, spans):
    """列主序；有跨栏浮动块时按全宽块上下边分带、带内列主序。"""
    spans_sorted = sorted(spans, key=lambda b: (b["top"] or 0, b["x0"] or 0))
    if not spans_sorted:
        out = []
        for ci in sorted(cols.keys()):
            out.extend(sorted(cols[ci], key=lambda b: (b["top"] or 0, b["x0"] or 0)))
        return out, "column_major"

    bounds = sorted(set([b["top"] for b in spans_sorted if b["top"] is not None]
                        + [b["bottom"] for b in spans_sorted if b["bottom"] is not None]))
    streams = {ci: sorted(lst, key=lambda b: (b["top"] or 0, b["x0"] or 0))
               for ci, lst in cols.items()}
    bands = [(-math.inf, bounds[0])] + list(zip(bounds, bounds[1:])) + [(bounds[-1], math.inf)]
    out = []
    for lo, hi in bands:
        for s in spans_sorted:
            t = s["top"]
            if t is not None and lo <= t < hi:
                out.append(s)
        for ci in sorted(streams.keys()):
            for b in streams[ci]:
                if b["top"] is None or b["bottom"] is None:
                    out.append(b)
                    continue
                center = (b["top"] + b["bottom"]) / 2
                if lo <= center < hi:
                    out.append(b)
    return out, "band_column_major"


def order_page(page_blocks, col_centers, page_h):
    header = [b for b in page_blocks if b["_zone"] == "header"]
    footer = [b for b in page_blocks if b["_zone"] == "footer"]
    body = [b for b in page_blocks if b["_zone"] == "body"]
    header = sorted(header, key=lambda b: (b["top"] or 0, b["x0"] or 0))
    footer = sorted(footer, key=lambda b: (b["top"] or 0, b["x0"] or 0))

    if len(col_centers) <= 1:
        ordered = sorted(body, key=lambda b: (b["top"] or 0, b["x0"] or 0))
        method = "single_column"
        return header + ordered + footer, method

    spans = [b for b in body if b["_col"] == "span"]
    cols = {}
    for b in body:
        if b["_col"] == "span":
            continue
        cols.setdefault(b["_col"], []).append(b)
    ordered, method = multi_col_order(cols, spans)
    return header + ordered + footer, method


def is_heading(b, body_size):
    t = (b["text"] or "").strip()
    if not t:
        return False
    if _CAPTION_RE.match(t):
        return False
    if _HEADING_NUM_RE.match(t) and len(t.split()) <= 12:
        return True
    low = re.sub(r"\s+", "", t.lower()).rstrip(".")
    if low in {"abstract", "introduction", "methods", "method", "results",
               "discussion", "conclusion", "conclusions", "references",
               "acknowledgement", "acknowledgments", "appendix",
               "supplementary", "supplementaryinformation"}:
        return True
    if len(t) <= 80:
        if body_size and b["size"] and b["size"] > body_size * 1.18:
            return True
        if b["bold"]:
            return True
    return False


def is_math_block(b):
    t = b["text"] or ""
    if _EQ_NUM_RE.search(t):
        return True
    if len(t) <= 4:
        return False
    if any(ch in _MATH_CHARS for ch in t):
        return True
    return False


def make_locator(page, col, seq):
    if col == "span" or col is None:
        return "p%d.span.b%d" % (page, seq)
    return "p%d.c%d.b%d" % (page, int(col) + 1, seq)


def analyze(blocks, errors):
    pages = {}
    for b in blocks:
        pages.setdefault(b["page"], []).append(b)

    page_w, page_h = page_size(blocks)
    if page_h <= 0:
        page_h = max([b["bottom"] or 0 for b in blocks] + [800.0])

    mark_zones(pages, page_h)

    all_ordered = []
    page_meta = {}
    body_size_list = [b["size"] for b in blocks
                      if b["size"] and b["_zone"] == "body"]
    body_size = (sum(body_size_list) / len(body_size_list)
                 if body_size_list else None)

    sections = []
    tables = []
    figures = []
    equations = []
    order_notes = []

    for page in sorted(pages.keys()):
        pblocks = pages[page]
        # 先按宽度标出跨栏/全宽块，避免其左边缘污染列聚类
        for b in pblocks:
            b["_col"] = None
            if (b["x0"] is not None and b["x1"] is not None and page_w > 0
                    and (b["x1"] - b["x0"]) >= page_w * _SPAN_WIDTH_RATIO):
                b["_col"] = "span"
        coords = [b["x0"] for b in pblocks
                  if b["x0"] is not None and b["_zone"] == "body"
                  and b["_col"] != "span"]
        col_centers = cluster_x0(coords, page_w) if page_w > 0 else []
        assign_columns(pblocks, col_centers, page_w)
        ordered, method = order_page(pblocks, col_centers, page_h)

        for b in ordered:
            loc = make_locator(b["page"], b["_col"], b["seq"])
            b["locator"] = loc
            b["bbox"] = [b["x0"], b["top"], b["x1"], b["bottom"]]
            all_ordered.append(b)

        page_meta[page] = {
            "page_width": page_w,
            "columns": len(col_centers),
            "col_centers": col_centers,
            "reading_order_method": method,
        }
        if len(col_centers) > 1 and method != "single_column":
            order_notes.append("p%d: %s (%d columns)"
                               % (page, method, len(col_centers)))

    # 结构元素识别（在定序后的 all_ordered 上扫描）
    for b in all_ordered:
        t = (b["text"] or "").strip()
        if not t:
            continue
        if is_heading(b, body_size):
            b["kind"] = "heading"
            sections.append({"heading": t, "page": b["page"],
                             "locator": b["locator"],
                             "level": _heading_level(t)})
        elif _CAPTION_RE.match(t) and re.match(r"^(?:table|tab\.?)\s*\d+", t, re.IGNORECASE):
            b["kind"] = "table_caption"
            tables.append({"caption": t, "page": b["page"], "locator": b["locator"]})
        elif _CAPTION_RE.match(t):
            b["kind"] = "figure_caption"
            figures.append({"caption": t, "page": b["page"], "locator": b["locator"]})
        elif is_math_block(b):
            b["kind"] = "equation"
            equations.append({"text": t, "page": b["page"], "locator": b["locator"]})
        else:
            b["kind"] = "text"

    evidence_index = {}
    for b in all_ordered:
        evidence_index[b["locator"]] = {
            "quote": b["text"],
            "page": b["page"],
            "bbox": b["bbox"],
            "kind": b["kind"],
            "zone": b["_zone"],
        }

    return {
        "doc_id": None,
        "version": VERSION,
        "page_count": len(pages),
        "page_width": page_w,
        "page_height": page_h,
        "block_count": len(all_ordered),
        "pages": page_meta,
        "sections": sections,
        "tables": tables,
        "figures": figures,
        "equations": equations,
        "reading_order_notes": order_notes,
        "errors": errors,
        "limitations": [],
    }, all_ordered, evidence_index


def _heading_level(text):
    m = re.match(r"^(\d+(?:\.\d+)*)", text)
    if m:
        return m.group(1).count(".") + 1
    low = text.lower().rstrip(".")
    if low in {"abstract", "references", "acknowledgement", "acknowledgments",
               "appendix", "supplementary", "supplementaryinformation"}:
        return 1
    return 2


def render_full_text(ordered):
    lines = []
    last_page = None
    for b in ordered:
        if b["page"] != last_page:
            lines.append("\n<!-- PAGE %d -->\n" % b["page"])
            last_page = b["page"]
        zone_tag = {"header": "[页眉]", "footer": "[页脚]"}.get(b["_zone"], "")
        kind_tag = {"heading": "[标题]", "table_caption": "[表题注]",
                    "figure_caption": "[图题注]", "equation": "[公式]"}.get(b["kind"], "")
        prefix = " ".join(x for x in (zone_tag, kind_tag) if x)
        marker = "{%s}" % b["locator"]
        if prefix:
            lines.append("%s %s %s" % (marker, prefix, b["text"]))
        else:
            lines.append("%s %s" % (marker, b["text"]))
    return "\n".join(lines) + "\n"


def write_json_atomic(path, obj):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="版面还原：多栏阅读顺序 + 页眉页脚分离 + 结构元素识别")
    ap.add_argument("--blocks", required=True, help="逐块坐标 JSONL 或 JSON 数组文件")
    ap.add_argument("--out", default="/app/work", help="输出目录")
    ap.add_argument("--doc-id", default=None, help="文档标识（写入 structure.json）")
    args = ap.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)

    blocks, errors = load_blocks(args.blocks)
    if not blocks:
        structure = {
            "doc_id": args.doc_id, "version": VERSION,
            "block_count": 0, "errors": errors,
            "limitations": ["no_usable_blocks"],
        }
        write_json_atomic(os.path.join(args.out, "structure.json"), structure)
        write_json_atomic(os.path.join(args.out, "blocks.json"), [])
        write_json_atomic(os.path.join(args.out, "evidence_index.json"), {})
        with open(os.path.join(args.out, "full_text.md"), "w", encoding="utf-8") as f:
            f.write("(no usable text blocks)\n")
        print(json.dumps({"ok": False, "block_count": 0, "errors": errors},
                         ensure_ascii=False))
        return 2

    structure, ordered, evidence_index = analyze(blocks, errors)
    structure["doc_id"] = args.doc_id

    full_text = render_full_text(ordered)
    with open(os.path.join(args.out, "full_text.md"), "w", encoding="utf-8") as f:
        f.write(full_text)

    write_json_atomic(os.path.join(args.out, "structure.json"), structure)
    write_json_atomic(os.path.join(args.out, "blocks.json"), ordered)
    write_json_atomic(os.path.join(args.out, "evidence_index.json"), evidence_index)

    print(json.dumps({
        "ok": True, "block_count": len(ordered),
        "page_count": structure["page_count"],
        "sections": len(structure["sections"]),
        "tables": len(structure["tables"]),
        "figures": len(structure["figures"]),
        "equations": len(structure["equations"]),
        "output_dir": args.out,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
