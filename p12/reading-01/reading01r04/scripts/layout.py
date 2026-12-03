#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout.py — 阶段 1：多栏阅读顺序还原、结构识别与置信分级。

输入：JSONL 块（或嵌套块），块格式（坐标单位任意，取点/像素均可）：
    {"page":1,"x0":40,"top":40,"x1":560,"bottom":60,"text":"...","method":"native_text"}
  也兼容 {"x":..,"y":..,"width":..,"height":..} 与 {"x0","y0","x1","y1"}，
  以及嵌套形 {"page":1,"blocks":[{...}]}。method 缺省 native_text；OCR 块传
  "method":"ocr"，推测内容传 "inferred"。可从 stdin 读（--blocks - 或省略）。

输出（写 /app/output/ 下，可通过 --output 覆盖）：
  - full_text.md   按阅读顺序的正文，页眉/页脚/页码已分离
  - structure.json 章节/表格/公式/图表题注/参考文献/页眉页脚结构 + 置信度

阅读顺序规则（确定性）：
  - 左栏读完再读右栏（两栏学术论文的列优先顺序），不串栏、不错行；
  - 跨栏（full-width）块按其纵向位置插入，打断左右栏；
  - 页眉/页脚按「顶部/底部 12% 区间 + 跨页重复」判定，与正文分离。

仅依赖 Python 标准库。
用法：
  python3 -B scripts/layout.py --blocks blocks.jsonl --output /app/output
"""

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

METHODS = {"native_text", "ocr", "inferred"}
MATH_CHARS = set("∑∫√∂∇ΔαβγδεζηθικλμνξπρστυφχψωΓΘΛΞΠΣΦΨΩ∞≤≥≠≈±×÷·⋯∈∉⊂⊆∪∩→⇒⇔⟨⟩⊥")

HEADING_KEYWORDS = {
    "abstract", "introduction", "conclusion", "conclusions", "discussion",
    "method", "methods", "materials and methods", "result", "results",
    "results and discussion", "references", "acknowledgments",
    "acknowledgements", "appendix", "supplementary", "background",
    "related work", "summary", "keywords", "keyword",
}


def normalize_block(rec):
    """把任意块记录归一到 (page,x0,top,x1,bottom,text,method)。"""
    if not isinstance(rec, dict):
        return None
    page = rec.get("page", 1)
    text = rec.get("text", rec.get("content", ""))
    if not isinstance(text, str):
        text = str(text)
    text = text.strip()
    if not text:
        return None

    x0 = rec.get("x0")
    top = rec.get("top")
    x1 = rec.get("x1")
    bottom = rec.get("bottom")
    if x0 is None and rec.get("x") is not None:
        x0 = rec["x"]
        w = rec.get("width", 0)
        x1 = rec["x"] + w
    if top is None and rec.get("y") is not None:
        top = rec["y"]
        h = rec.get("height", 0)
        bottom = rec["y"] + h
    if top is None and rec.get("y0") is not None:
        top = rec["y0"]
    if bottom is None and rec.get("y1") is not None:
        bottom = rec["y1"]
    if x1 is None:
        x1 = x0 if x0 is not None else 0.0
    if bottom is None:
        bottom = top if top is not None else 0.0
    if x0 is None or top is None:
        x0, top = 0.0, 0.0

    method = rec.get("method", rec.get("source", "native_text"))
    if method not in METHODS:
        method = "native_text"
    conf = rec.get("confidence")
    conf_val = None
    if isinstance(conf, (int, float)):
        conf_val = float(conf)

    try:
        return {
            "page": int(page),
            "x0": float(x0), "top": float(top),
            "x1": float(x1), "bottom": float(bottom),
            "text": text, "method": method, "confidence": conf_val,
        }
    except (TypeError, ValueError):
        return None


def read_lines(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return []


def load_blocks(path_or_stdin):
    blocks = []
    sources = []
    if path_or_stdin and path_or_stdin != "-":
        p = Path(path_or_stdin)
        if p.is_dir():
            for f in sorted(p.glob("*.jsonl")) + sorted(p.glob("*.json")):
                sources.append(f)
        else:
            sources.append(p)
        for s in sources:
            for line in read_lines(s):
                blocks.extend(parse_line(line))
    else:
        for line in sys.stdin.read().splitlines():
            blocks.extend(parse_line(line))
    return blocks


def parse_line(line):
    line = line.strip()
    if not line:
        return []
    try:
        rec = json.loads(line)
    except json.JSONDecodeError:
        return []
    out = []
    if isinstance(rec, list):
        for r in rec:
            b = normalize_block(r)
            if b:
                out.append(b)
    elif isinstance(rec, dict):
        if isinstance(rec.get("blocks"), list):
            for r in rec["blocks"]:
                if isinstance(r, dict):
                    rr = dict(r)
                    rr.setdefault("page", rec.get("page", 1))
                    b = normalize_block(rr)
                    if b:
                        out.append(b)
        else:
            b = normalize_block(rec)
            if b:
                out.append(b)
    return out


def page_dims(blocks):
    maxx = max((b["x1"] for b in blocks), default=612.0)
    maxy = max((b["bottom"] for b in blocks), default=792.0)
    return max(maxx, 1.0), max(maxy, 1.0)


def norm_text(t):
    return re.sub(r"\s+", " ", t).strip().lower()


def detect_running_text(by_page):
    """找出跨页重复的文本（页眉/页脚/期刊名等）。"""
    counter = Counter()
    for _, blks in by_page.items():
        seen = set()
        for b in blks:
            key = norm_text(b["text"])
            if key and key not in seen:
                counter[key] += 1
                seen.add(key)
    n_pages = max(len(by_page), 1)
    threshold = max(2, math.ceil(0.6 * n_pages))
    if n_pages < 2:
        return set()
    return {k for k, c in counter.items() if c >= threshold}


def classify_zone(b, page_h, running_texts):
    key = norm_text(b["text"])
    top_frac = b["top"] / page_h if page_h else 0.0
    bottom_frac = b["bottom"] / page_h if page_h else 1.0
    if bottom_frac <= 0.12:
        return "header"
    if top_frac >= 0.88:
        return "footer"
    if key in running_texts:
        return "running"
    return "body"


def is_page_number(text):
    t = text.strip()
    return bool(re.fullmatch(r"\d{1,4}([-\u2013\u2014]\d{1,4})?", t) or re.fullmatch(r"\d+", t))


def detect_columns(body, page_w):
    """按块中心的水平最大空隙检测栏数；返回 (ncols, split_x)。

    只使用窄块（宽度 < 0.66 页宽）计算，跨栏标题/表格不参与，
    避免全宽块的几何中心污染栏切分。
    """
    narrow = [b for b in body if (b["x1"] - b["x0"]) < 0.66 * page_w]
    if len(narrow) < 2:
        return 1, None
    centers = sorted((b["x0"] + b["x1"]) / 2.0 for b in narrow)
    distinct = []
    for c in centers:
        if not distinct or abs(c - distinct[-1]) > 2.0:
            distinct.append(c)
        else:
            distinct[-1] = (distinct[-1] + c) / 2.0
    best_gap = 0.0
    split = None
    for a, c in zip(distinct, distinct[1:]):
        g = c - a
        if g > best_gap:
            best_gap = g
            split = (a + c) / 2.0
    if split is None or best_gap <= 0.15 * page_w:
        return 1, None
    return 2, split


def is_full_width(b, page_w, split_x):
    w = b["x1"] - b["x0"]
    if w >= 0.66 * page_w:
        return True
    if split_x is not None and b["x0"] < split_x < b["x1"]:
        return True
    return False


def column_of(b, split_x, page_w):
    if split_x is None:
        return 0
    if is_full_width(b, page_w, split_x):
        return -1
    c = (b["x0"] + b["x1"]) / 2.0
    return 0 if c < split_x else 1


def column_label(b, split_x, page_w):
    c = column_of(b, split_x, page_w)
    return {0: "0", 1: "1", -1: "fw"}[c]


def page_reading_order(body, split_x, page_w):
    """列优先 + 跨栏块按纵向位置插入。"""
    if split_x is None:
        return sorted(body, key=lambda b: (b["top"], b["x0"]))

    full = [b for b in body if is_full_width(b, page_w, split_x)]
    cols = [b for b in body if not is_full_width(b, page_w, split_x)]
    left = [b for b in cols if column_of(b, split_x, page_w) == 0]
    right = [b for b in cols if column_of(b, split_x, page_w) == 1]
    full.sort(key=lambda b: (b["top"], b["x0"]))
    left.sort(key=lambda b: (b["top"], b["x0"]))
    right.sort(key=lambda b: (b["top"], b["x0"]))

    ordered = []
    li = ri = 0
    for fb in full:
        t = fb["top"]
        while li < len(left) and left[li]["top"] < t:
            ordered.append(left[li]); li += 1
        while ri < len(right) and right[ri]["top"] < t:
            ordered.append(right[ri]); ri += 1
        ordered.append(fb)
    ordered.extend(left[li:])
    ordered.extend(right[ri:])
    return ordered


def heading_level(text):
    m = re.match(r"^(\d+(?:\.\d+)*)\.?\s+", text.strip())
    if m:
        return len(m.group(1).split("."))
    low = text.strip().lower().rstrip(".:")
    if low in {"abstract", "references", "acknowledgments", "acknowledgements",
               "appendix", "supplementary"}:
        return 1
    return 1


def detect_type(b, page_w, in_references=False):
    t = b["text"].strip()
    low = t.lower()
    if not t:
        return "empty"
    if re.match(r"^(fig(?:ure)?\.?|table|tab\.|scheme|equation|eq\.)\b", low):
        return "caption"
    if in_references and re.match(r"^\[?\d{1,3}\]?[.\s]", t):
        return "reference"
    if is_page_number(t):
        return "page_number"
    math_count = sum(1 for ch in t if ch in MATH_CHARS)
    digits = sum(1 for ch in t if ch.isdigit())
    alphas = sum(1 for ch in t if ch.isalpha())
    has_eqno = bool(re.search(r"[\(\[]\d+(?:\.\d+)?[\)\]]\s*$", t))
    if math_count >= 2 or has_eqno:
        return "formula"
    tokens = re.findall(r"[-+]?\d+(?:\.\d+)?", t)
    if len(tokens) >= 3 and digits >= 3 and alphas <= 2 * digits:
        return "table_body"
    if len(t) <= 120 and not re.search(r"[.!?\u3002\uff01\uff1f]\s*$", t):
        if re.match(r"^(\d+(?:\.\d+)*)\.?\s+", t) or low in HEADING_KEYWORDS:
            return "heading"
        if len(t) <= 60 and len(t.split()) <= 12 and b["x1"] - b["x0"] <= 0.72 * page_w:
            return "heading"
    return "paragraph"


def block_confidence(b):
    base = {"native_text": 0.9, "ocr": 0.7, "inferred": 0.6}.get(b.get("method"), 0.7)
    if b.get("type") in ("heading", "table_body", "caption", "formula", "reference",
                         "page_number"):
        base = min(base, 0.85)  # 结构推断引入不确定性
    if isinstance(b.get("confidence"), (int, float)):
        base = min(base, float(b["confidence"]))
    return round(max(0.0, min(1.0, base)), 2)


def build_sections(body):
    sections = []
    current = None
    for b in body:
        if b["type"] == "heading":
            current = {"title": b["text"], "level": heading_level(b["text"]),
                       "locator": b["locator"], "blocks": []}
            sections.append(current)
        elif current is not None:
            current["blocks"].append(b["locator"])
    return sections


def build_references(body):
    """找 references 章节起止，把其后块标记为 reference。"""
    ref_start = None
    for i, b in enumerate(body):
        if b["type"] == "heading" and norm_text(b["text"]).rstrip(".:") in {
                "references", "bibliography", "literature cited"}:
            ref_start = i
            break
    if ref_start is None:
        return []
    entries = []
    for b in body[ref_start + 1:]:
        if b["type"] == "heading" and heading_level(b["text"]) == 1:
            break
        if b["type"] in ("formula", "caption", "table_body"):
            continue
        b["type"] = "reference"
        entries.append({"locator": b["locator"], "text": b["text"]})
    return entries


def group_tables(body):
    tables = []
    i = 0
    n = len(body)
    while i < n:
        b = body[i]
        if b["type"] == "caption" and re.match(r"^table|^tab\.", b["text"].lower()):
            cells = []
            j = i + 1
            while j < n and body[j]["type"] == "table_body":
                cells.append(body[j])
                j += 1
            if cells:
                tables.append({
                    "caption": b["text"],
                    "caption_locator": b["locator"],
                    "rows": [split_row(c["text"]) for c in cells],
                    "cell_locators": [c["locator"] for c in cells],
                    "confidence": min(c["confidence"] for c in cells) if cells else 0.5,
                })
            i = j
        else:
            i += 1
    return tables


def split_row(text):
    # 优先按连续 2+ 空格切，否则按单个空白切
    if re.search(r"\s{2,}", text):
        return re.split(r"\s{2,}", text.strip())
    return text.split()


def markdown_table(tbl):
    rows = tbl["rows"]
    if not rows:
        return ""
    ncols = max(len(r) for r in rows)
    pad = [r + [""] * (ncols - len(r)) for r in rows]
    header = "| " + " | ".join(pad[0]) + " |"
    sep = "| " + " | ".join(["---"] * ncols) + " |"
    body = ["| " + " | ".join(r) + " |" for r in pad[1:]]
    return "\n".join([header, sep] + body)


def build_full_text(body, peripherals):
    lines = ["# 阅读顺序全文（逐字提取，页眉/页脚已分离）", ""]
    cur_page = None
    for b in body:
        if b["page"] != cur_page:
            cur_page = b["page"]
            lines.append("## Page %d" % cur_page)
            lines.append("")
        lines.append("`[%s]` %s" % (b["locator"], b["text"]))
        lines.append("")
    if any(peripherals.get(k) for k in ("headers", "footers", "page_numbers", "running")):
        lines.append("## 页眉 / 页脚 / 页码（与正文分离）")
        lines.append("")
        for kind, label in (("headers", "页眉"), ("footers", "页脚"),
                            ("page_numbers", "页码"), ("running", "跨页重复边注")):
            items = peripherals.get(kind, [])
            if items:
                lines.append("### %s" % label)
                for b in items:
                    lines.append("`[%s]` %s" % (b["locator"], b["text"]))
                lines.append("")
    return "\n".join(lines) + "\n"


def process(args):
    blocks = load_blocks(args.blocks)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    if not blocks:
        structure = {
            "meta": {"method": "layout_v2", "deterministic": True, "block_count": 0},
            "uncertainty": {"not_reported": ["no_text_blocks"],
                            "extraction_failed": ["empty_block_input"]},
            "sections": [], "tables": [], "formulas": [], "captions": [],
            "references": [], "headers_footers": [], "page_numbers": [],
        }
        (out / "structure.json").write_text(
            json.dumps(structure, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (out / "full_text.md").write_text(
            "# 阅读顺序全文（无文字块输入）\n\n（未获得任何文字块；可能为扫描件，需 OCR）\n",
            encoding="utf-8")
        print(json.dumps({"status": "partial", "block_count": 0,
                          "note": "no_text_blocks"}, ensure_ascii=False))
        return

    page_w, page_h = page_dims(blocks)
    by_page = {}
    for b in blocks:
        by_page.setdefault(b["page"], []).append(b)
    running = detect_running_text(by_page)

    body_all = []
    peripherals = {"headers": [], "footers": [], "page_numbers": [], "running": []}
    pages_out = []

    for page in sorted(by_page):
        blks = by_page[page]
        body, hdr, ftr, pn = [], [], [], []
        for b in blks:
            zone = classify_zone(b, page_h, running)
            b["zone"] = zone
            if zone == "header":
                hdr.append(b)
            elif zone == "footer":
                ftr.append(b)
            elif zone == "running":
                peripherals["running"].append(b)
            else:
                body.append(b)
        for lst in (hdr, ftr):
            for b in lst:
                if is_page_number(b["text"]):
                    b["type"] = "page_number"
                    b["locator"] = "p%d.pn" % page
                    peripherals["page_numbers"].append(b)
                    pn.append(b)
        hdr = [b for b in hdr if b not in pn]
        ftr = [b for b in ftr if b not in pn]

        ncols, split_x = detect_columns(body, page_w)
        ordered = page_reading_order(body, split_x, page_w)
        col_counts = {}
        for b in ordered:
            col = column_label(b, split_x, page_w)
            col_counts[col] = col_counts.get(col, 0) + 1
            b["col"] = col
            b["locator"] = "p%d.col%s.b%d" % (page, col, col_counts[col])
            b["type"] = detect_type(b, page_w)
            b["confidence"] = block_confidence(b)
            body_all.append(b)

        hdr_c = {}
        for b in hdr:
            hdr_c["hdr"] = hdr_c.get("hdr", 0) + 1
            b["locator"] = "p%d.hdr.b%d" % (page, hdr_c["hdr"])
            b["type"] = "header"
            b["confidence"] = block_confidence(b)
            peripherals["headers"].append(b)
        ftr_c = {}
        for b in ftr:
            ftr_c["ftr"] = ftr_c.get("ftr", 0) + 1
            b["locator"] = "p%d.ftr.b%d" % (page, ftr_c["ftr"])
            b["type"] = "footer"
            b["confidence"] = block_confidence(b)
            peripherals["footers"].append(b)

        pages_out.append({"page": page, "ncols": ncols,
                          "body_locators": [b["locator"] for b in ordered]})

    # 结构聚合
    sections = build_sections(body_all)
    references = build_references(body_all)
    tables = group_tables(body_all)
    formulas = [{"locator": b["locator"], "text": b["text"],
                 "eq_no": extract_eq_no(b["text"]),
                 "confidence": b["confidence"]}
                for b in body_all if b["type"] == "formula"]
    captions = [{"locator": b["locator"], "text": b["text"], "kind": caption_kind(b["text"]),
                 "confidence": b["confidence"]}
                for b in body_all if b["type"] == "caption"]
    low_conf = [{"locator": b["locator"], "text": b["text"],
                 "confidence": b["confidence"], "method": b["method"],
                 "type": b["type"]}
                for b in body_all if b["confidence"] < 0.8]
    ocr_blocks = [{"locator": b["locator"], "text": b["text"]}
                  for b in body_all if b["method"] == "ocr"]

    structure = {
        "meta": {"method": "layout_v2", "deterministic": True,
                 "block_count": len(body_all), "page_width": page_w, "page_height": page_h,
                 "n_pages": len(by_page)},
        "pages": pages_out,
        "sections": sections,
        "tables": tables,
        "formulas": formulas,
        "captions": captions,
        "references": references,
        "headers_footers": [{"locator": b["locator"], "text": b["text"], "kind": b["type"]}
                            for b in peripherals["headers"] + peripherals["footers"]],
        "page_numbers": [{"locator": b["locator"], "text": b["text"]}
                         for b in peripherals["page_numbers"]],
        "uncertainty": {
            "low_confidence": low_conf,
            "ocr_blocks": ocr_blocks,
            "not_reported": [],
            "extraction_failed": [],
        },
    }
    (out / "structure.json").write_text(
        json.dumps(structure, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "full_text.md").write_text(build_full_text(body_all, peripherals), encoding="utf-8")

    print(json.dumps({
        "status": "partial", "block_count": len(body_all), "n_pages": len(by_page),
        "n_sections": len(sections), "n_tables": len(tables), "n_formulas": len(formulas),
        "n_captions": len(captions), "n_references": len(references),
        "n_low_confidence": len(low_conf),
    }, ensure_ascii=False, indent=2))


def extract_eq_no(text):
    m = re.search(r"[\(\[](\d+(?:\.\d+)?)[\)\]]\s*$", text)
    return m.group(1) if m else None


def caption_kind(text):
    low = text.lower()
    if low.startswith("fig"):
        return "figure"
    if low.startswith("table") or low.startswith("tab"):
        return "table"
    if low.startswith("scheme"):
        return "scheme"
    if low.startswith("equation") or low.startswith("eq"):
        return "equation"
    return "other"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="多栏阅读顺序还原与结构识别（JSONL 块 -> full_text.md + structure.json）。")
    ap.add_argument("--blocks", default="-", help="JSONL 块文件/目录，'-' 或省略表示 stdin")
    ap.add_argument("--output", default="/app/output")
    args = ap.parse_args(argv)
    try:
        process(args)
        return 0
    except Exception as exc:  # noqa: BLE001
        # 兜底：写一个诚实标注的结构文件，不崩溃
        try:
            out = Path(args.output)
            out.mkdir(parents=True, exist_ok=True)
            err = {"meta": {"method": "layout_v2", "error": repr(exc)},
                   "uncertainty": {"extraction_failed": ["layout_error"]},
                   "sections": [], "tables": [], "formulas": [], "captions": [],
                   "references": [], "headers_footers": [], "page_numbers": []}
            (out / "structure.json").write_text(
                json.dumps(err, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        print("layout error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
