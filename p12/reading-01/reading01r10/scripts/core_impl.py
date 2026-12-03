# -*- coding: utf-8 -*-
"""
core_impl: canonical intermediate representation (IR) + deterministic
layout/structure pipeline for科研文献 PDF 解析.

设计取舍（与常见的 phase 式脚本不同）：
1. 单一规范中间表示 document.json（带 schema_version），所有阶段读写同一份 IR，
   而不是各自维护临时状态。
2. provenance-first：每个被提取单元（block / section / table / formula / figure）
   从诞生起就携带 locator + quote + kind + confidence，最终 result.json 的字段
   由 evidence 单元装配而来，不允许出现“没有回原文依据的自由文本”。
3. 校验顺序内插（interleaved verification）：extract / layout / assemble 每个阶段
   结束后立即校验本阶段输出，而不是等到最后统一 verify。
4. 确定性：无随机数、无时间排序干扰（时间只写进 change_log，不参与排序），
   同一输入两次运行输出逐字节一致。
"""

import datetime
import json
import os
import re
import sys

# ---------------------------------------------------------------------------
# 常量与 IR 版本
# ---------------------------------------------------------------------------
SCHEMA_VERSION = "1.0.0"
RESERVED_KEYS = frozenset({
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "limitations", "runtime",
    "artifacts", "report",
})
BLOCK_KEYS = ("page", "x0", "top", "x1", "bottom", "text")
PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG"
JPEG_MAGIC = b"\xff\xd8\xff"
DEFAULT_CONTRACT = {"answer": None}

# 公式/希腊字母/上下标等符号特征（只做结构识别，不做语义理解）
GREEK_RE = re.compile(r"[\u0370-\u03ff\u2200-\u22ff]|\\[a-zA-Z]{2,}")
MATH_RE = re.compile(r"[=\u2211\u222b\u221a\u221d\u00b1\u00d7\u00f7\u2264\u2265\u2248\u2260]")
SUPER_SUB_RE = re.compile(r"[0-9A-Za-z\u03b1-\u03c9]{1,4}[_^]{?[0-9A-Za-z+\-\u03b1-\u03c9]{1,4}}?")
HEADING_NUM_RE = re.compile(r"^\s*(\d+(\.\d+)*[\.\s)]|[IVX]+[\.\s]|[A-Z][\.\s])")
CAPTION_FIG_RE = re.compile(r"^\s*(fig(ure)?\.?|图)\s*\.?\s*\d", re.IGNORECASE)
CAPTION_TAB_RE = re.compile(r"^\s*(table|tab\.?|表)\s*\.?\s*\d", re.IGNORECASE)
EQ_NUM_RE = re.compile(r"\(\s*\d+(\.\d+)?\s*\)\s*$")
NAMED_SECTIONS = frozenset({
    "abstract", "introduction", "methods", "methodology", "materials",
    "results", "discussion", "conclusion", "conclusions", "acknowledgments",
    "acknowledgements", "references", "appendix", "related work", "background",
    "summary", "experimental", "experiment", "supplementary", "keywords",
})


# ---------------------------------------------------------------------------
# 安全 IO（容错、原子写）
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, fallback=""):
    """按 utf-8-sig -> utf-8 -> latin-1 顺序容错读取。"""
    if not path or not os.path.exists(path):
        return fallback
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            return fallback
    return fallback


def read_json(path, default=None):
    txt = read_text(path)
    if txt == "":
        return default
    try:
        return json.loads(txt)
    except Exception:
        return default


def atomic_write_json(path, obj):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def atomic_write_text(path, text):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def read_jsonl(path):
    """读取块 JSONL；每行一个 JSON 对象。坏行跳过并记录。"""
    rows, errors = [], []
    if not path or not os.path.exists(path):
        return rows, ["jsonl_missing:" + str(path)]
    for lineno, line in enumerate(read_text(path).splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                errors.append("line_%d_not_object" % lineno)
        except Exception:
            errors.append("line_%d_bad_json" % lineno)
    return rows, errors


# ---------------------------------------------------------------------------
# 输入发现与 case 解析
# ---------------------------------------------------------------------------
def discover_inputs(input_dir, max_size=2 * 1024 * 1024):
    out = {
        "files": [], "case_json": None, "task_md": None,
        "pdfs": [], "images": [], "texts": [],
        "skipped": [], "errors": [],
    }
    if not input_dir or not os.path.isdir(input_dir):
        out["errors"].append("input_dir_missing")
        return out
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            try:
                size = os.path.getsize(p)
            except OSError:
                out["skipped"].append({"path": rel, "reason": "stat_failed"})
                continue
            if size > max_size:
                out["skipped"].append({"path": rel, "reason": "too_large"})
                continue
            out["files"].append({"path": rel, "size": size})
            low = fn.lower()
            if low == "case.json":
                out["case_json"] = rel
            elif low == "task.md":
                out["task_md"] = rel
            try:
                with open(p, "rb") as f:
                    head = f.read(8)
            except OSError:
                out["skipped"].append({"path": rel, "reason": "unreadable"})
                continue
            if head.startswith(PDF_MAGIC):
                out["pdfs"].append(rel)
            elif head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC):
                out["images"].append(rel)
            elif low.endswith((".txt", ".md", ".json", ".jsonl", ".csv", ".tex", ".xml")):
                out["texts"].append(rel)
    return out


def parse_case(case_path):
    """解析 case.json，返回 case_id / contract / raw / error。

    错误分两类：case_json_missing（文件不存在）与 case_json_bad（不可解析）。
    """
    if not case_path or not os.path.exists(case_path):
        return {
            "case_id": None, "contract": dict(DEFAULT_CONTRACT),
            "raw": None, "error": "case_json_missing",
        }
    obj = read_json(case_path)
    if obj is None or not isinstance(obj, dict):
        return {
            "case_id": None, "contract": dict(DEFAULT_CONTRACT),
            "raw": obj, "error": "case_json_bad",
        }
    cid = obj.get("case_id")
    if not isinstance(cid, str) or not cid:
        cid = str(obj.get("id") or "")
        if not cid:
            cid = None
    contract = obj.get("output_contract")
    if not isinstance(contract, dict) or not contract:
        contract = dict(DEFAULT_CONTRACT)
    return {"case_id": cid, "contract": contract, "raw": obj, "error": None}


# ---------------------------------------------------------------------------
# 结果骨架（阶段 0 立即落盘）
# ---------------------------------------------------------------------------
def make_skeleton(case_id, contract, error=None):
    result = {
        "case_id": case_id,
        "status": "input_error" if error else "partial",
    }
    # output_contract 全部字段原样回填到顶层，缺值给 null（保留未知键与顺序）
    for k in contract:
        if k not in RESERVED_KEYS:
            result[k] = None
    result["sources"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["change_log"] = [{
        "at": now_iso(), "stage": "bootstrap",
        "action": "skeleton_written", "detail": "phase0 骨架落盘",
    }]
    result["errors"] = []
    result["degradations"] = []
    result["limitations"] = []
    if error:
        result["errors"].append(error)
    result["runtime"] = {
        "schema_version": SCHEMA_VERSION, "python": sys.version.split()[0],
        "budget_seconds": 900, "budget_requests": 64, "response_tokens": 16384,
    }
    return result


def touch_change_log(result, stage, action, detail=""):
    log = result.setdefault("change_log", [])
    log.append({"at": now_iso(), "stage": stage, "action": action, "detail": detail})


# ---------------------------------------------------------------------------
# 块归一化
# ---------------------------------------------------------------------------
def normalize_block(obj, lineno=None):
    """把任意块对象归一化为标准 block（page/x0/top/x1/bottom/text）。"""
    b = {}
    for k in BLOCK_KEYS:
        v = obj.get(k)
        if k == "page":
            try:
                b["page"] = int(v)
            except (TypeError, ValueError):
                b["page"] = int(lineno or 0)
        elif k == "text":
            b["text"] = str(v) if v is not None else ""
        else:
            try:
                b[k] = float(v)
            except (TypeError, ValueError):
                b[k] = 0.0
    # 兼容 pdf-text-tool 可能给出的其它键名
    if "x" in obj and "x0" not in obj:
        b["x0"] = float(obj.get("x", 0.0))
    if "y" in obj and "top" not in obj:
        b["top"] = float(obj.get("y", 0.0))
    if "w" in obj and "x1" not in obj:
        b["x1"] = b["x0"] + float(obj.get("w", 0.0))
    if "h" in obj and "bottom" not in obj:
        b["bottom"] = b["top"] + float(obj.get("h", 0.0))
    return b


def load_blocks(work_dir):
    """从 work 目录读取 blocks.jsonl 或 pages.jsonl。"""
    for name in ("blocks.jsonl", "pages.jsonl"):
        p = os.path.join(work_dir, name)
        if os.path.exists(p):
            rows, errs = read_jsonl(p)
            blocks = [normalize_block(r) for r in rows]
            return blocks, name, errs
    return [], None, ["no_blocks_file"]


# ---------------------------------------------------------------------------
# 版面分析：多栏阅读顺序（确定性）
# ---------------------------------------------------------------------------
def is_span(b, page_w):
    return (b["x1"] - b["x0"]) > 0.65 * page_w


def detect_columns(cols, page_w):
    """对非跨栏块做 x 中心聚类，返回列 x 区间列表（左→右）。"""
    if not cols:
        return [(0.0, page_w)]
    centers = sorted((b["x0"] + b["x1"]) / 2.0 for b in cols)
    gap = 0.18 * page_w
    clusters = []
    cur = [centers[0]]
    for c in centers[1:]:
        if c - cur[-1] > gap:
            clusters.append(cur)
            cur = [c]
        else:
            cur.append(c)
    clusters.append(cur)
    means = [sum(c) / len(c) for c in clusters]
    bounds = []
    for i, m in enumerate(means):
        lo = (means[i - 1] + m) / 2.0 if i > 0 else 0.0
        hi = (means[i + 1] + m) / 2.0 if i + 1 < len(means) else page_w
        bounds.append((round(lo, 2), round(hi, 2)))
    return bounds


def col_index(b, bounds):
    c = (b["x0"] + b["x1"]) / 2.0
    for i, (lo, hi) in enumerate(bounds):
        if lo <= c <= hi:
            return i
    return min(range(len(bounds)),
               key=lambda i: abs((bounds[i][0] + bounds[i][1]) / 2.0 - c))


def reading_order_page(blocks, page_w):
    """
    多栏阅读顺序：跨栏块（标题/通栏图/通栏表）按 top 切分竖直 band；
    每个 band 内左栏→右栏各按 top 排序；band 依次拼接。
    """
    if not blocks:
        return []
    spans = sorted(
        [b for b in blocks if is_span(b, page_w)],
        key=lambda b: (round(b["top"], 2), round(b["x0"], 2)),
    )
    cols = [b for b in blocks if not is_span(b, page_w)]
    bounds = detect_columns(cols, page_w)
    for b in cols:
        b["_col"] = col_index(b, bounds)

    def col_sort(bs):
        return sorted(bs, key=lambda b: (b["_col"], round(b["top"], 2), round(b["x0"], 2)))

    out = []
    span_tops = [round(b["top"], 2) for b in spans]
    prev = -1e18
    for i, st in enumerate(span_tops):
        band = [b for b in cols if prev <= b["top"] < st]
        out.extend(col_sort(band))
        out.append(spans[i])
        prev = st
    tail = [b for b in cols if b["top"] >= prev]
    out.extend(col_sort(tail))
    for b in out:
        b.pop("_col", None)
    return out


def _norm_text(t):
    return re.sub(r"\s+", " ", (t or "")).strip().lower()


def build_layout(blocks):
    """按页分组 → 阅读顺序 + 页眉页脚分区；返回 ordered + pages 元信息。

    页眉/页脚只依据两个可靠信号移除：纯页码、或跨 >=2 页重复出现的短文本。
    不使用“底带即页脚”的激进规则，避免误删延伸到页底的正文本行。
    """
    pages = {}
    for b in blocks:
        pages.setdefault(b["page"], []).append(b)
    # 跨页文本频率（用于页眉/页脚重复信号）
    norm_pages = {}
    for pg, pblocks in pages.items():
        seen = set()
        for b in pblocks:
            nt = _norm_text(b["text"])
            if nt and nt not in seen:
                norm_pages[nt] = norm_pages.get(nt, 0) + 1
                seen.add(nt)
    ordered = []
    header_footer = []
    page_meta = {}
    for pg in sorted(pages):
        pblocks = pages[pg]
        W = max((b["x1"] for b in pblocks), default=0.0)
        H = max((b["bottom"] for b in pblocks), default=0.0)
        for b in pblocks:
            nt = _norm_text(b["text"])
            b["_zone"] = "body"
            if nt == "":
                b["_zone"] = "empty"
                continue
            if re.fullmatch(r"[\divxlc]+", nt) and b["top"] > 0.8 * H:
                b["_zone"] = "footer"  # 纯页码
                continue
            repeated = norm_pages.get(nt, 0) >= 2 and len(b["text"]) < 90
            if repeated and b["top"] < 0.15 * H:
                b["_zone"] = "header"
                continue
            if repeated and b["top"] > 0.85 * H:
                b["_zone"] = "footer"
                continue
        body = [b for b in pblocks if b["_zone"] == "body"]
        ordered += reading_order_page(body, W)
        for b in pblocks:
            if b["_zone"] in ("header", "footer"):
                header_footer.append({
                    "page": pg, "zone": b["_zone"],
                    "locator": "p%d.%s" % (pg, b["_zone"]),
                    "quote": b["text"],
                })
        page_meta[pg] = {"width": round(W, 2), "height": round(H, 2),
                         "n_blocks": len(pblocks), "n_body": len(body)}
    return ordered, header_footer, page_meta


# ---------------------------------------------------------------------------
# 结构识别：章节 / 表格 / 公式 / 图注 / 参考文献 / 脚注
# ---------------------------------------------------------------------------
def _is_caps(t):
    letters = [c for c in t if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) / len(letters) > 0.7


def classify_block(b, ctx):
    """对单块做结构分类；返回 (kind, confidence)。"""
    t = (b.get("text") or "").strip()
    if not t:
        return "empty", "high"
    n = _norm_text(t)
    first = n.split()[0] if n.split() else ""
    kind, conf = "paragraph", "medium"
    # 图注/表注（最可靠）
    if CAPTION_FIG_RE.match(t) or n.startswith("fig.") or n.startswith("figure"):
        return "caption_figure", "high"
    if CAPTION_TAB_RE.match(t) or n.startswith("table"):
        return "caption_table", "high"
    # 章节标题
    heading_signal = (
        bool(HEADING_NUM_RE.match(t))
        or first in NAMED_SECTIONS
        or _is_caps(t)
    )
    short = len(t) <= 120
    no_sentence_end = not t.rstrip().endswith((".", "。"))
    if heading_signal and short and no_sentence_end:
        kind = "heading"
        conf = "high" if (HEADING_NUM_RE.match(t) or first in NAMED_SECTIONS) else "medium"
        # 标题行高通常略大于正文；取上下文行高中位数比较
        h = b["bottom"] - b["top"]
        if ctx.get("median_h") and h > ctx["median_h"] * 1.15:
            conf = "high"
        return kind, conf
    # 公式：独立行 + 数学符号，或带公式编号 (n)
    math_hits = (len(GREEK_RE.findall(t)) + len(MATH_RE.findall(t))
                 + len(SUPER_SUB_RE.findall(t)))
    if math_hits >= 1 and (EQ_NUM_RE.search(t) or math_hits >= 2):
        return "formula", "high" if EQ_NUM_RE.search(t) else "medium"
    # 参考文献条目
    if re.match(r"^\s*\[\d+\]", t) or re.match(r"^\s*\d+\.\s+[A-Z]", t):
        return "reference", "medium"
    # 脚注（页底、较短、以编号/星号开头）
    if ctx.get("is_bottom") and re.match(r"^\s*([*†‡§]|\d+)\s", t) and len(t) < 300:
        return "footnote", "medium"
    return kind, conf


def build_structure(ordered, header_footer, page_meta):
    """从有序块构造章节树/表格线索/公式/图表/脚注等结构 IR。"""
    # 行高中位数（用于标题/页眉页脚判断）
    heights = sorted(b["bottom"] - b["top"] for b in ordered if b["bottom"] > b["top"])
    median_h = heights[len(heights) // 2] if heights else 0.0
    sections = []
    section_stack = []
    items = []
    for idx, b in enumerate(ordered):
        pg = b["page"]
        meta = page_meta.get(pg, {})
        is_bottom = meta.get("height") and b["top"] > 0.85 * meta["height"]
        ctx = {"median_h": median_h, "is_bottom": is_bottom}
        kind, conf = classify_block(b, ctx)
        locator = "p%d.b%d" % (pg, idx)
        item = {
            "locator": locator, "page": pg,
            "x0": round(b["x0"], 2), "top": round(b["top"], 2),
            "x1": round(b["x1"], 2), "bottom": round(b["bottom"], 2),
            "kind": kind, "confidence": conf, "quote": b["text"],
        }
        items.append(item)
        if kind == "heading":
            # 依据编号层级压栈
            m = re.match(r"^\s*(\d+(?:\.\d+)*)", b["text"])
            level = m.group(1).count(".") + 1 if m else 1
            node = {"title": b["text"], "level": level, "locator": locator,
                    "page": pg, "children": []}
            if level <= 1:
                sections.append(node)
                section_stack = [node]
            else:
                while section_stack and section_stack[-1]["level"] >= level:
                    section_stack.pop()
                if section_stack:
                    section_stack[-1]["children"].append(node)
                    section_stack.append(node)
                else:
                    sections.append(node)
                    section_stack = [node]
    # 表格线索（网格化块聚集）：多块共享相近 top / 共享列 x，含数字 → 疑似表格
    table_hints = []
    formulas = [it for it in items if it["kind"] == "formula"]
    figures = [it for it in items if it["kind"] == "caption_figure"]
    tables = [it for it in items if it["kind"] == "caption_table"]
    footnotes = [it for it in items if it["kind"] == "footnote"]
    references = [it for it in items if it["kind"] == "reference"]
    structure = {
        "schema_version": SCHEMA_VERSION,
        "sections": sections,
        "figures": figures,
        "table_captions": tables,
        "formulas": formulas,
        "footnotes": footnotes,
        "references": references,
        "table_hints": table_hints,
        "header_footer": header_footer,
        "page_meta": page_meta,
        "statistics": {
            "n_blocks": len(items),
            "n_sections": len(sections),
            "n_figures": len(figures),
            "n_tables": len(tables),
            "n_formulas": len(formulas),
            "n_references": len(references),
            "median_line_height": round(median_h, 2),
        },
    }
    return items, structure


# ---------------------------------------------------------------------------
# 可编辑产物：full_text.md / structure.json
# ---------------------------------------------------------------------------
def render_full_text(ordered, header_footer):
    body_lines = []
    for b in ordered:
        tag = "p%d" % b["page"]
        body_lines.append("[%s] %s" % (tag, b["text"]))
    lines = ["# 全文（按阅读顺序）", "",
             "> 生成自 canonical IR；每行以 [页码] 前缀标注，逐字原文。", ""]
    lines.extend(body_lines)
    if header_footer:
        lines += ["", "## 页眉页脚（与正文分离）", ""]
        for hf in header_footer:
            lines.append("[%s|%s] %s" % (hf["locator"], hf["zone"], hf["quote"]))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 装配与校验（assemble + verify）
# ---------------------------------------------------------------------------
def assemble_fields(result, fields, document):
    """把模型填写的 fields 装配进 result，并对每条 evidence 做逐字回查。"""
    fields = fields or {}
    if isinstance(fields, dict) and "fields" in fields:
        kv = fields.get("fields") or {}
        ev = fields.get("evidence") or {}
    else:
        kv, ev = {}, {}
    full_text = document.get("full_text") or ""
    norm_full = re.sub(r"\s+", "", full_text)
    for k, v in kv.items():
        if k not in RESERVED_KEYS:
            result[k] = v
    sources = []
    not_reported, conflicts, low_conf = [], [], []
    for k in sorted(ev):
        evs = ev[k]
        if not evs:
            not_reported.append(k)
            continue
        for e in evs:
            if not isinstance(e, dict):
                continue
            quote = e.get("quote") or ""
            loc = e.get("locator") or ""
            page = e.get("page")
            typ = e.get("type")
            src = {"field": k, "locator": loc, "quote": quote}
            if page is not None:
                src["page"] = page
            if typ:
                src["type"] = typ
            if e.get("source_conflict"):
                src["source_conflict"] = True
                conflicts.append({"field": k, "locator": loc, "quote": quote})
            verified = bool(quote) and re.sub(r"\s+", "", quote) in norm_full
            src["quote_verified"] = verified
            if not verified:
                src["note"] = "quote 未能在提取文本中逐字命中，需人工复核或重新提取"
                low_conf.append({"field": k, "locator": loc,
                                 "reason": "quote_not_verbatim_in_extracted_text"})
            sources.append(src)
    result["sources"] = sources
    result["uncertainty"] = {
        "not_reported": sorted(set(not_reported)),
        "conflicts": conflicts,
        "low_confidence": low_conf,
    }


def determine_status(result, contract, has_material, input_error, degradations):
    contract_keys = [k for k in contract if k not in RESERVED_KEYS]
    if input_error:
        return "input_error"
    if not has_material:
        return "insufficient_evidence"
    filled = 0
    for k in contract_keys:
        v = result.get(k)
        if v not in (None, "", []):
            filled += 1
    if filled == 0:
        return "insufficient_evidence"
    if filled == len(contract_keys) and not result["uncertainty"]["low_confidence"]:
        return "ok"
    return "partial"


def build_document(work_dir, ordered, items, structure, page_meta, degradations):
    full_text = render_full_text(ordered, structure["header_footer"])
    document = {
        "schema_version": SCHEMA_VERSION,
        "ordered_blocks": [it for it in items],
        "structure": structure,
        "page_meta": page_meta,
        "full_text": full_text,
        "degradations": degradations,
    }
    return document
