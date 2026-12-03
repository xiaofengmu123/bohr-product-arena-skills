#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout.py —— 阶段 1（cp1）：把 PDF 文本块（JSONL）还原为多栏阅读顺序并提取结构。

输入：JSONL 块文件，每行一个对象，必填 page/x0/top/x1/bottom/text，可带 font/size。
输出：/app/work/blocks.sorted.jsonl、/app/output/full_text.md、/app/output/structure.json。

纯标准库；纯几何确定性算法，无随机成分。可独立验证多栏顺序、页眉页脚分离、章节/表格/公式/图表结构。
用法:
    python3 -B scripts/layout.py --blocks /app/work/blocks.jsonl --output /app/output --work /app/work
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

MATH_GLYPHS = "∑∫√∏∞≈≠≤≥±×·⋅→←↔∂∇∈∀∃"
GREEK = "αβγδεζηθικλμνξπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"


def load_blocks(path):
    blocks = []
    errors = []
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            for ln_no, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError as exc:
                    errors.append("line %d: bad JSON: %s" % (ln_no, exc))
                    continue
                if not isinstance(obj, dict):
                    errors.append("line %d: not an object" % ln_no)
                    continue
                try:
                    page = int(obj.get("page", 0))
                    x0, top = float(obj["x0"]), float(obj["top"])
                    x1, bottom = float(obj["x1"]), float(obj["bottom"])
                    text = str(obj.get("text", ""))
                except (KeyError, TypeError, ValueError) as exc:
                    errors.append("line %d: missing/invalid bbox: %s" % (ln_no, exc))
                    continue
                blocks.append({"page": page, "x0": x0, "top": top, "x1": x1, "bottom": bottom,
                               "text": text, "font": obj.get("font"), "size": obj.get("size")})
    except OSError as exc:
        errors.append("blocks file unreadable: %s" % exc)
    return blocks, errors


def median(values):
    if not values:
        return 0.0
    s = sorted(values)
    return s[len(s) // 2]


def detect_columns(page_blocks, page_width):
    """确定性双栏检测：用非跨栏、非居中的窄块中心做 1D 二分簇。

    跨栏块（标题、图注）与居中块（显示公式）不参与判定；其余窄块中心排序后，
    最大缺口 >= 0.25*跨度且两侧各有 >= 20% 块时判为双栏，栏线取缺口中点。返回 (ncols, gutter_x)。
    """
    if page_width <= 0:
        return 1, None
    centers = []
    for b in page_blocks:
        w = b["x1"] - b["x0"]
        cx = (b["x0"] + b["x1"]) / 2.0
        if w > 0.72 * page_width:
            continue  # 跨栏块
        if 0.35 * page_width <= cx <= 0.65 * page_width:
            continue  # 居中块（显示公式/标题）不参与分栏
        centers.append(cx)
    if len(centers) < 4:
        return 1, None
    centers.sort()
    best_gap, best_i = -1.0, None
    for i in range(len(centers) - 1):
        g = centers[i + 1] - centers[i]
        if g > best_gap:
            best_gap, best_i = g, i
    if best_i is None or best_gap < 0.25 * (centers[-1] - centers[0]):
        return 1, None
    lo = centers[:best_i + 1]
    hi = centers[best_i + 1:]
    if len(lo) < 0.2 * len(centers) or len(hi) < 0.2 * len(centers):
        return 1, None
    return 2, (centers[best_i] + centers[best_i + 1]) / 2.0


def make_bands(body_blocks, tol):
    """按视觉行分带：同一行跨栏内容同带，行间靠 top 间隔区分。返回按阅读顺序的块列表。"""
    ordered = sorted(body_blocks, key=lambda b: (b["top"], b["x0"]))
    bands = []
    cur = []
    ref_top = None
    for b in ordered:
        if cur and (b["top"] - ref_top) > tol:
            bands.append(cur)
            cur = []
        if not cur:
            ref_top = b["top"]
        cur.append(b)
    if cur:
        bands.append(cur)
    return bands


def order_band(band, col_of, span_of):
    """带内阅读顺序：跨栏块优先，随后左栏再右栏；同栏内按 top/x0。"""
    def key(b):
        if span_of(b):
            return (0, b["top"], b["x0"])
        col = col_of(b)
        return (1, col, b["top"], b["x0"])
    return sorted(band, key=key)


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def process_page(page_no, blocks, page_width, page_height):
    """单页：先分离页眉页脚，再对正文分栏、分带，返回阅读顺序与结构提示。"""
    body, head_foot = [], []
    for b in blocks:
        is_top = page_height > 0 and b["top"] < 0.07 * page_height
        is_bottom = page_height > 0 and b["bottom"] > 0.93 * page_height
        if is_top or is_bottom:
            b["_band"] = "head" if is_top else "foot"
            head_foot.append(b)
        else:
            body.append(b)

    ncols, gutter = detect_columns(body, page_width)

    def span_of(b):
        return (b["x1"] - b["x0"]) > 0.72 * page_width

    def col_of(b):
        if ncols == 1 or span_of(b):
            return 0
        return 0 if ((b["x0"] + b["x1"]) / 2.0) < gutter else 1

    heights = [b["bottom"] - b["top"] for b in body if b["bottom"] > b["top"]]
    tol = max(0.45 * median(heights), 1.0) if heights else 4.0

    ordered = []
    for band in make_bands(body, tol):
        ordered.extend(order_band(band, col_of, span_of))

    result = []
    for idx, b in enumerate(ordered, 1):
        col = "-" if span_of(b) else str(col_of(b))
        loc = "p%d.col%s.b%d" % (page_no, col, idx)
        result.append({"page": page_no, "x0": b["x0"], "top": b["top"], "x1": b["x1"],
                       "bottom": b["bottom"], "text": b["text"], "font": b.get("font"),
                       "size": b.get("size"), "locator": loc, "col": col,
                       "span": span_of(b), "ncols": ncols})
    head_foot_out = [{"page": page_no, "band": b["_band"], "text": b["text"],
                      "x0": b["x0"], "top": b["top"], "x1": b["x1"], "bottom": b["bottom"],
                      "locator": "p%d.%s" % (page_no, b["_band"])} for b in head_foot]
    return result, head_foot_out, ncols


def is_page_number(text):
    t = norm(text)
    return bool(re.fullmatch(r"\d{1,4}", t)) or bool(re.fullmatch(r"[ivxlcdmIVXLCDM]{1,8}", t))


SECTION_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,4})\.?\s+(\S.{0,140}?)\s*$")
KEY_SECTIONS = {
    "abstract": "abstract", "introduction": "introduction", "background": "introduction",
    "methods": "methods", "method": "methods", "materials": "methods",
    "results": "results", "result": "results", "discussion": "discussion",
    "conclusion": "conclusion", "conclusions": "conclusion",
    "acknowledg": "acknowledgements", "references": "references",
    "supplementary": "appendix", "appendix": "appendix",
}
CAP_RE = re.compile(r"^\s*(Fig(?:ure)?|Table|Scheme|Algorithm|Listing|Eq(?:uation)?)\s*\.?\s*(\d+|[IVXLCDM]+)\b", re.I)


def detect_structures(sorted_blocks, headers_footers):
    sections, captions, equations, tables = [], [], [], []
    page_widths = {}
    for b in sorted_blocks:
        page_widths[b["page"]] = max(page_widths.get(b["page"], 0), b["x1"])

    for b in sorted_blocks:
        text = b["text"]
        t = norm(text)
        low = t.lower()
        # 章节标题
        m = SECTION_RE.match(text)
        if m:
            num, title = m.group(1), m.group(2)
            level = num.count(".") + 1
            sections.append({"level": level, "number": num, "title": title,
                             "locator": b["locator"], "page": b["page"], "quote": t})
            continue
        for kw, kind in KEY_SECTIONS.items():
            if low.startswith(kw) and len(t) <= 160:
                sections.append({"level": 0, "number": None, "title": t, "kind": kind,
                                 "locator": b["locator"], "page": b["page"], "quote": t})
                break
        # 图表题注
        m = CAP_RE.match(text)
        if m:
            captions.append({"type": m.group(1).lower(), "number": m.group(2), "text": t,
                             "locator": b["locator"], "page": b["page"], "quote": t})
            continue
        # 公式编号（右对齐的 (n) 或 n）
        w = page_widths.get(b["page"], 0)
        center = (b["x0"] + b["x1"]) / 2.0
        if w > 0 and center > 0.6 * w and re.fullmatch(r"\(?(\d{1,3}(?:\.\d{1,2})?[a-z]?)\)?", t):
            equations.append({"type": "equation_number", "number": t.strip("()"),
                              "locator": b["locator"], "page": b["page"], "quote": t})
            continue
        # 显示公式（居中 + 数学符号）
        math_score = sum(1 for ch in t if ch in MATH_GLYPHS or ch in GREEK)
        if math_score >= 1 and ("=" in t or "^" in t or "_" in t or "\\" in t):
            equations.append({"type": "display_equation", "number": None, "text": t,
                              "locator": b["locator"], "page": b["page"], "quote": t})

    # 表格：含分隔符的块按垂直邻近聚类
    table_blocks = [b for b in sorted_blocks if b["text"].count("|") >= 2 or b["text"].count("\t") >= 2]
    current = []
    for b in table_blocks:
        if current and b["top"] - current[-1]["bottom"] > 3.0:
            tables.append(_make_table(current))
            current = []
        current.append(b)
    if current:
        tables.append(_make_table(current))

    return sections, captions, equations, tables, {}


def _make_table(blocks):
    rows = [b["text"] for b in blocks]
    return {"type": "table", "page": blocks[0]["page"], "rows": rows,
            "locator_start": blocks[0]["locator"], "locator_end": blocks[-1]["locator"],
            "n_rows": len(rows)}


def render_full_text(sorted_blocks, headers_footers, page_count, sections, captions, equations):
    lines = ["# 解析全文（按阅读顺序）", "",
             "> 本文件为确定性几何算法输出；页码/区块定位见 structure.json 与 blocks.sorted.jsonl。", ""]
    by_page = defaultdict(list)
    for b in sorted_blocks:
        by_page[b["page"]].append(b)
    for pg in sorted(by_page):
        lines.append("## Page %d" % pg)
        lines.append("")
        head = [h["text"] for h in headers_footers if h["page"] == pg and h["band"] == "head"]
        foot = [h["text"] for h in headers_footers if h["page"] == pg and h["band"] == "foot"]
        if head:
            lines.append("**页眉**: " + " / ".join(head))
            lines.append("")
        for b in by_page[pg]:
            text = norm(b["text"])
            if not text:
                continue
            if b["text"].count("|") >= 2:
                lines.append("```")
                lines.append(text)
                lines.append("```")
            elif any(ch in text for ch in MATH_GLYPHS) and ("=" in text or "^" in text or "_" in text):
                lines.append("$$" + text + "$$")
            else:
                lines.append(text)
            lines.append("")
        if foot:
            lines.append("**脚注**: " + " / ".join(foot))
            lines.append("")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="多栏阅读顺序还原与结构提取")
    ap.add_argument("--blocks", default="/app/work/blocks.jsonl", help="JSONL 块文件")
    ap.add_argument("--output", default="/app/output", help="产物目录（缺省 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（缺省 /app/work）")
    args = ap.parse_args(argv)

    out_root = Path(args.output)
    work_root = Path(args.work)
    for d in (out_root, work_root):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    blocks, errors = load_blocks(Path(args.blocks))
    degradations = list(errors)

    if not blocks:
        degradations.append("no text blocks: nothing to lay out")
        try:
            (out_root / "full_text.md").write_text(
                "# 解析全文\n\n> 无可用文字层（可能为扫描件或无文字 PDF），已按 insufficient 降级。\n",
                encoding="utf-8")
            (out_root / "structure.json").write_text(
                json.dumps({"page_count": 0, "sections": [], "captions": [],
                            "equations": [], "tables": [], "degradations": degradations},
                           ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
        print(json.dumps({"blocks": 0, "status": "no_blocks", "degradations": len(degradations)},
                         ensure_ascii=False))
        return 0

    by_page = defaultdict(list)
    for b in blocks:
        by_page[b["page"]].append(b)
    page_widths = {}
    page_heights = {}
    for pg, blks in by_page.items():
        page_widths[pg] = max(b["x1"] for b in blks)
        page_heights[pg] = max(b["bottom"] for b in blks)

    sorted_all, headers_footers, column_profile = [], [], {}
    for pg in sorted(by_page):
        ordered, hf, ncols = process_page(pg, by_page[pg], page_widths[pg], page_heights[pg])
        sorted_all.extend(ordered)
        headers_footers.extend(hf)
        column_profile["p%d" % pg] = ncols

    # 页眉页脚：页脚页码天然唯一，按 band+页码形态直接确认；其余按多页重复确认
    repeat_count = defaultdict(int)
    for hf in headers_footers:
        if not (hf["band"] == "foot" and is_page_number(hf["text"])):
            repeat_count["hf:%s:%s" % (hf["band"], norm(hf["text"]))] += 1
    confirmed_hf = [hf for hf in headers_footers
                    if (hf["band"] == "foot" and is_page_number(hf["text"]))
                    or repeat_count.get("hf:%s:%s" % (hf["band"], norm(hf["text"])), 0) >= 2]

    sections, captions, equations, tables, _ = detect_structures(sorted_all, confirmed_hf)

    structure = {
        "page_count": len(by_page),
        "block_count": len(blocks),
        "column_profile": column_profile,
        "sections": sections,
        "captions": captions,
        "equations": equations,
        "tables": tables,
        "headers_footers": confirmed_hf,
        "degradations": degradations,
    }

    try:
        with open(work_root / "blocks.sorted.jsonl", "w", encoding="utf-8") as fh:
            for b in sorted_all:
                fh.write(json.dumps(b, ensure_ascii=False) + "\n")
        (out_root / "full_text.md").write_text(
            render_full_text(sorted_all, confirmed_hf, len(by_page), sections, captions, equations),
            encoding="utf-8")
        (out_root / "structure.json").write_text(
            json.dumps(structure, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        degradations.append("write failed: %s" % exc)

    print(json.dumps({"blocks": len(blocks), "pages": len(by_page),
                      "sections": len(sections), "tables": len(tables),
                      "equations": len(equations), "degradations": len(degradations)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
