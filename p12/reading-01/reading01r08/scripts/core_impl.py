# -*- coding: utf-8 -*-
"""core_impl.py — 科研 PDF 文本块的确定性版式引擎（仅标准库）。

输入是 blocks.jsonl：每行一个 JSON 对象，字段约定为
  {"page": int, "x0": float, "top": float, "x1": float, "bottom": float,
   "text": str, "source": "text"|"ocr"}
坐标为 PDF 点（pt），原点左上，y 向下增长（top < bottom）。一个 block 是
一条文本 span/行。所有函数都是纯函数：相同输入产生相同输出，无随机成分。

本模块只做结构层面的确定性还原：多栏阅读顺序、页眉页脚分离、段落切分、
表格网格候选、公式/图表题注/章节标题识别、特殊字符与连字保真。它不判断
科学含义——这是 SKILL 明确划定的边界。
"""

import json
import re
import unicodedata
from collections import defaultdict

# 常见 PDF 文本层错误连字 -> 规范字形。
_LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
    "\ufb04": "ffl", "\ufb05": "ft", "\ufb06": "st",
}

# 公式识别用的数学/希腊/上下标字符集（结构识别，不做语义）。
_MATH_CHARS = set(
    "=±×·≤≥≈≠→←↔⇒⇐∑∏∫√∂∇∞∈∉⊂⊆⊃⊇∪∩∧∨¬∀∃∅⊥∥≅≃≪≫"
    "αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ"
    "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼₀₁₂₃₄₅₆₇₈₉₊₋₌"
)

_FIG_CAP_RE = re.compile(
    r"^\s*(Fig(?:ure)?|Table|Scheme|Algorithm|Chart|Plate|Appendix)\s*\.?\s*\d+",
    re.IGNORECASE,
)
_SECTION_RE = re.compile(
    r"^\s*(\d+(\.\d+)*\.?\s+\S|Abstract\b|Introduction\b|Background\b|"
    r"Methods?\b|Materials\b|Results?\b|Discussion\b|Conclusion\b|"
    r"References\b|Acknowledgments?\b|Appendix\b|Supplementary\b|"
    r"Supporting\s+Information\b)",
    re.IGNORECASE,
)
_PAGE_NUM_RE = re.compile(r"^[0-9]{1,4}$|^[ivxlcdmIVXLCDM]{1,8}$")


def normalize_text(text):
    """NFC 归一化、修复连字、去掉软连字符、规整空白。不丢任何可见字符。"""
    if text is None:
        return ""
    text = unicodedata.normalize("NFC", str(text))
    for bad, good in _LIGATURES.items():
        text = text.replace(bad, good)
    text = text.replace("\u00ad", "")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    return text.strip()


def load_blocks(path):
    """读取 blocks.jsonl，容错坏行与坏坐标；返回 (blocks, errors)。"""
    blocks = []
    errors = []
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except ValueError as exc:
                errors.append({"line": lineno, "error": "bad json: %s" % exc})
                continue
            text = normalize_text(obj.get("text", ""))
            if not text:
                continue
            try:
                page = int(obj.get("page", 0))
                x0 = float(obj.get("x0", 0.0))
                top = float(obj.get("top", 0.0))
                x1 = float(obj.get("x1", x0))
                bottom = float(obj.get("bottom", top))
            except (TypeError, ValueError) as exc:
                errors.append({"line": lineno, "error": "bad coord: %s" % exc})
                continue
            blocks.append({
                "page": page,
                "x0": min(x0, x1),
                "top": min(top, bottom),
                "x1": max(x0, x1),
                "bottom": max(top, bottom),
                "text": text,
                "source": str(obj.get("source", "text")),
            })
    return blocks, errors


def _cluster_1d(values, tol):
    """一维贪心聚类（确定性：先排序，逐个并入最近中心）。返回升序中心。"""
    values = sorted(values)
    centers = []
    for value in values:
        if not centers:
            centers.append(value)
            continue
        dists = [abs(c - value) for c in centers]
        j = min(range(len(centers)), key=lambda i: dists[i])
        if dists[j] <= tol:
            centers[j] = (centers[j] + value) / 2.0
        else:
            centers.append(value)
    return sorted(centers)


def assign_columns(blocks, x_tol=8.0):
    """按 x0 聚类列，给每个 block 写 _col 下标。返回列中心列表。"""
    if not blocks:
        return []
    centers = _cluster_1d([b["x0"] for b in blocks], x_tol)
    for b in blocks:
        b["_col"] = min(range(len(centers)),
                        key=lambda i: abs(centers[i] - b["x0"]))
    return centers


def page_width(blocks):
    xs = [b["x1"] for b in blocks]
    return max(xs) if xs else 0.0


def classify_margins(blocks, header_ratio=0.06, footer_ratio=0.06, y_tol=4.0):
    """页眉/页脚分离：优先按“跨页重复的 running 文本”识别，页码按短 token 兜底。

    稀疏内容（如只有标题和几行正文的单页）不会把正文误判为页眉，因为
    单页无重复，只有页码样式的短 token 才被当作页脚。
    """
    for b in blocks:
        b["_zone"] = "body"
    if not blocks:
        return [], []
    pages = defaultdict(list)
    for b in blocks:
        pages[b["page"]].append(b)

    sig_map = defaultdict(list)
    for pblocks in pages.values():
        for b in pblocks:
            sig = (b["text"].strip().lower(), round(b["top"] / y_tol))
            sig_map[sig].append(b)

    repeated = {sig for sig, blist in sig_map.items()
                if len({b["page"] for b in blist}) >= 2}

    headers, footers = [], []
    for pblocks in pages.values():
        tops = [b["top"] for b in pblocks]
        bottoms = [b["bottom"] for b in pblocks]
        page_top, page_bottom = min(tops), max(bottoms)
        height = page_bottom - page_top
        if height <= 0:
            continue
        for b in pblocks:
            sig = (b["text"].strip().lower(), round(b["top"] / y_tol))
            in_top = (b["top"] - page_top) / height < header_ratio
            in_bottom = (page_bottom - b["bottom"]) / height < footer_ratio
            if sig in repeated and in_top:
                b["_zone"] = "header"
                headers.append(b)
            elif sig in repeated and in_bottom:
                b["_zone"] = "footer"
                footers.append(b)
            elif in_bottom and is_page_number(b["text"]):
                b["_zone"] = "footer"
                footers.append(b)
            elif in_top and is_page_number(b["text"]) and len(b["text"].strip()) <= 3:
                b["_zone"] = "header"
                headers.append(b)
    return headers, footers


def page_reading_order(body_blocks, width, full_width_ratio=0.6):
    """确定性阅读顺序：通栏块按 top 排在最前，随后逐栏（左→右）按 top/x0 排。"""
    full, narrow = [], []
    for b in body_blocks:
        if width > 0 and (b["x1"] - b["x0"]) >= full_width_ratio * width:
            b["_col"] = None  # 通栏（标题/摘要/整宽图表），独立成段
            full.append(b)
        else:
            narrow.append(b)
    full.sort(key=lambda b: (b["top"], b["x0"]))
    assign_columns(narrow, x_tol=8.0)
    ordered = list(full)
    cols = sorted({b["_col"] for b in narrow})
    for col in cols:
        ordered.extend(
            sorted([b for b in narrow if b["_col"] == col],
                   key=lambda b: (b["top"], b["x0"])))
    return ordered


def _split_by_column(order):
    """把有序块切成 (col, [blocks]) 段，避免跨栏被拼成同一段落。"""
    segs, cur, cur_col = [], [], None
    for b in order:
        col = b.get("_col")
        if cur_col is not None and col != cur_col:
            segs.append((cur_col, cur))
            cur = []
        cur.append(b)
        cur_col = col
    if cur:
        segs.append((cur_col, cur))
    return segs


def _group_visual_lines(col_blocks, top_tol=2.5):
    """把同一栏的块聚成视觉行；行内按 x0 从左到右。"""
    ordered = sorted(col_blocks, key=lambda b: (b["top"], b["x0"]))
    lines = []
    for b in ordered:
        if lines and abs(lines[-1]["top"] - b["top"]) <= top_tol:
            lines[-1]["blocks"].append(b)
            lines[-1]["top"] = min(lines[-1]["top"], b["top"])
            lines[-1]["bottom"] = max(lines[-1]["bottom"], b["bottom"])
        else:
            lines.append({"top": b["top"], "bottom": b["bottom"], "blocks": [b]})
    for line in lines:
        line["blocks"].sort(key=lambda b: b["x0"])
    return lines


def _finalize_para(cur):
    first = cur["lines"][0]["blocks"][0]
    last = cur["lines"][-1]["blocks"][-1]
    text = " ".join(
        " ".join(b["text"] for b in line["blocks"]) for line in cur["lines"]
    )
    return {
        "text": text,
        "x0": first["x0"], "top": cur["top"],
        "x1": last["x1"], "bottom": cur["bottom"],
        "page": first["page"], "source": first["source"],
    }


def _line_text(line):
    return " ".join(b["text"] for b in line["blocks"])


def _is_section_start(text):
    return bool(_SECTION_RE.match(text)) or bool(_FIG_CAP_RE.match(text))


def build_paragraphs(col_blocks, top_tol=2.5, gap_factor=2.4):
    """按行距把一栏切分为段落：空行/段首缩进处断开；标题与题注独立成段。"""
    lines = _group_visual_lines(col_blocks, top_tol)
    if not lines:
        return []
    gaps = [lines[i]["top"] - lines[i - 1]["bottom"] for i in range(1, len(lines))]
    median_gap = sorted(gaps)[len(gaps) // 2] if gaps else 4.0
    if median_gap <= 0:
        median_gap = 4.0

    paragraphs, cur = [], None

    def flush():
        nonlocal cur
        if cur is not None:
            paragraphs.append(_finalize_para(cur))
            cur = None

    for line in lines:
        if _is_section_start(_line_text(line)):
            flush()
            single = {"lines": [line], "top": line["top"], "bottom": line["bottom"],
                      "indent_ref": line["blocks"][0]["x0"]}
            paragraphs.append(_finalize_para(single))
            continue
        new_para = cur is None
        if cur is not None:
            gap = line["top"] - cur["bottom"]
            new_para = gap > gap_factor * median_gap
            if not new_para and (line["blocks"][0]["x0"] - cur["indent_ref"]) > 15.0:
                new_para = True
        if new_para:
            flush()
            cur = {"lines": [line], "top": line["top"], "bottom": line["bottom"],
                   "indent_ref": line["blocks"][0]["x0"]}
        else:
            cur["lines"].append(line)
            cur["bottom"] = max(cur["bottom"], line["bottom"])
    flush()
    return paragraphs


def is_page_number(text):
    return bool(_PAGE_NUM_RE.match(text.strip()))


def _looks_like_equation(text, threshold=0.15):
    if not text:
        return False
    if re.match(r"^\(?\s*\d+[a-zA-Z]?\s*\)?$", text):
        return True
    letters = [ch for ch in text if ch.isalpha()]
    math = [ch for ch in text if ch in _MATH_CHARS]
    return bool(letters) and (len(math) / max(1, len(text))) >= threshold


def caption_kind(text):
    m = _FIG_CAP_RE.match(text)
    if not m:
        return None
    return "table_caption" if m.group(1).lower().startswith("tab") else "figure_caption"


def classify_block(text, max_heading_len=120):
    """把一段文本归为 paragraph/heading/caption/equation 之一。"""
    if caption_kind(text):
        return "caption"
    if _SECTION_RE.match(text) and len(text) < max_heading_len:
        return "heading"
    if _looks_like_equation(text):
        return "equation"
    return "paragraph"


def detect_table_regions(page_blocks, min_rows=2, min_cols=2, x_tol=6.0, y_tol=6.0):
    """网格启发式：短块按 x0/top 聚类成行列；给出候选表格与 regular 置信标记。

    合并单元格不在此猜测补齐——regular=False 时写入 low_confidence。
    """
    width = page_width(page_blocks)
    short = []
    for b in page_blocks:
        text = b["text"]
        if len(text) >= 60:
            continue
        if b.get("_zone") not in (None, "body"):
            continue
        if caption_kind(text) or is_page_number(text):
            continue
        if _SECTION_RE.match(text) and len(text) < 120:
            continue
        if width > 0 and (b["x1"] - b["x0"]) >= 0.6 * width:
            continue
        short.append(b)
    if len(short) < min_rows * min_cols:
        return []
    cols = _cluster_1d([b["x0"] for b in short], x_tol)
    if len(cols) < min_cols:
        return []
    rows = _cluster_1d([b["top"] for b in short], y_tol)
    if len(rows) < min_rows:
        return []
    grid = defaultdict(list)
    for b in short:
        ci = min(range(len(cols)), key=lambda i: abs(cols[i] - b["x0"]))
        ri = min(range(len(rows)), key=lambda i: abs(rows[i] - b["top"]))
        grid[(ri, ci)].append(b)
    col_sets = defaultdict(set)
    for (ri, ci) in grid:
        col_sets[ri].add(ci)
    if len(col_sets) < min_rows:
        return []
    if max(len(v) for v in col_sets.values()) < min_cols:
        return []
    regular = len({tuple(sorted(v)) for v in col_sets.values()}) == 1
    cells = []
    for ri in sorted(col_sets):
        for ci in sorted(col_sets[ri]):
            b = grid[(ri, ci)][0]
            cells.append({"row": ri, "col": ci, "text": b["text"],
                          "bbox": [b["x0"], b["top"], b["x1"], b["bottom"]]})
    # 非规则网格需有数据信号（数字/数学符号），抑制纯正文的假表格。
    if not regular:
        data_signal = sum(
            1 for c in cells if re.search(r"[0-9±×÷=%≤≥≈·×]", c["text"])
        ) / max(1, len(cells))
        if data_signal < 0.3:
            return []
    bbox = [min(b["x0"] for b in short), min(b["top"] for b in short),
            max(b["x1"] for b in short), max(b["bottom"] for b in short)]
    return [{
        "bbox": bbox,
        "rows": len(col_sets),
        "cols": max(len(v) for v in col_sets.values()),
        "regular": regular,
        "cells": cells,
    }]


def make_locator(page, col, idx):
    colpart = "full" if col is None else "c%d" % (col + 1)
    return "p%d.%s.b%d" % (page, colpart, idx)


def process(blocks, errors=None):
    """主流水线：blocks -> (structure, full_text, evidence)。

    返回三元组：
      structure   dict，可 JSON 序列化；
      full_text   str，按阅读顺序的 Markdown 正文；
      evidence    list，逐段/逐表/逐公式的 locator + quote。
    """
    pages_map = defaultdict(list)
    for b in blocks:
        pages_map[b["page"]].append(b)

    structure = {"pages": [], "tables": [], "equations": [],
                 "figures": [], "headings": []}
    evidence = []
    full_parts = ["# full_text.md（按阅读顺序逐字提取，页眉页脚单独标注）\n"]

    for page in sorted(pages_map):
        pblocks = pages_map[page]
        width = page_width(pblocks)
        headers, footers = classify_margins(pblocks)
        body = [b for b in pblocks if b.get("_zone", "body") == "body"]
        order = page_reading_order(body, width)

        paras = []
        for col, seg in _split_by_column(order):
            for p in build_paragraphs(seg):
                p["col"] = col
                paras.append(p)

        tables = detect_table_regions(pblocks)
        page_struct = {
            "page": page, "width": width,
            "columns": sorted({b.get("_col") for b in order}) or ["full"],
            "header": [b["text"] for b in sorted(headers, key=lambda b: (b["top"], b["x0"]))],
            "footer": [b["text"] for b in sorted(footers, key=lambda b: (b["top"], b["x0"]))],
            "paragraphs": [], "tables": [], "equations": [], "figures": [],
        }

        full_parts.append("\n## p%d\n" % page)
        if page_struct["header"]:
            full_parts.append("<!-- 页眉 --> HEADER: %s\n" % " | ".join(page_struct["header"]))
        if page_struct["footer"]:
            full_parts.append("<!-- 页脚 --> FOOTER: %s\n" % " | ".join(page_struct["footer"]))

        bidx = 0
        for p in paras:
            bidx += 1
            locator = make_locator(page, p["col"], bidx)
            kind = classify_block(p["text"])
            item = {
                "locator": locator, "text": p["text"], "kind": kind,
                "col": p["col"], "page": page,
                "bbox": [p["x0"], p["top"], p["x1"], p["bottom"]],
                "source": p["source"],
            }
            page_struct["paragraphs"].append(item)
            full_parts.append("[%s] %s\n" % (locator, p["text"]))
            evidence.append({"locator": locator, "quote": p["text"], "page": page,
                             "kind": kind, "bbox": item["bbox"], "source": p["source"]})

            if kind == "heading":
                structure["headings"].append({"locator": locator, "text": p["text"],
                                              "page": page})
            elif kind == "equation":
                structure["equations"].append({"locator": locator, "text": p["text"],
                                               "page": page})
                page_struct["equations"].append(locator)
            elif kind == "caption":
                ckind = caption_kind(p["text"])
                entry = {"locator": locator, "text": p["text"], "page": page,
                         "type": ckind}
                if ckind == "figure_caption":
                    structure["figures"].append(entry)
                    page_struct["figures"].append(entry)
                else:
                    page_struct["tables"].append(entry)

        for ti, t in enumerate(tables, 1):
            tloc = "p%d.table%d" % (page, ti)
            t["locator"] = tloc
            page_struct["tables"].append({"locator": tloc, "bbox": t["bbox"],
                                          "rows": t["rows"], "cols": t["cols"],
                                          "regular": t["regular"]})
            structure["tables"].append({
                "locator": tloc, "page": page, "bbox": t["bbox"],
                "rows": t["rows"], "cols": t["cols"], "regular": t["regular"],
                "cells": t["cells"],
            })
            quote = " || ".join(c["text"] for c in t["cells"])
            evidence.append({"locator": tloc, "quote": quote, "page": page,
                             "kind": "table", "bbox": t["bbox"],
                             "confidence": "high" if t["regular"] else "low"})
            full_parts.append("[%s] TABLE(%dx%d, regular=%s): %s\n"
                              % (tloc, t["rows"], t["cols"], t["regular"], quote))

        structure["pages"].append(page_struct)

    return structure, "".join(full_parts), evidence
