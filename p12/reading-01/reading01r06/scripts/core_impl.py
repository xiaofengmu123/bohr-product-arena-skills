# -*- coding: utf-8 -*-
"""core_impl.py — 纯标准库实现（无第三方依赖）。

本模块负责科研 PDF 结构化解析中的确定性环节：
文件发现、输入契约读取、执行计划、结果骨架、多栏阅读顺序还原、
章节/表格/公式/图表/参考文献结构建模、证据映射、自检。

本模块**不**直接解析 PDF 二进制（Python 标准库无 PDF 解析器）。
PDF 文本层由运行时 Harness 的 pdf-text-tool 提取，Agent 转成 blocks.jsonl
（每行一个文本块：page/x0/top/x1/bottom/text/source）；扫描件经
pdf-render-tool + ocr-tool 得到相同格式、source=ocr 的块。本模块消费该
中间表示，因此与具体 PDF 解析后端解耦，可在不同 Harness 版本间复用。

设计目标：
  1. 确定性：无随机成分，重复运行得到相同的版面/结构/证据结果；
  2. 可复核：每个结构元素与每个字段结论都带 locator + 逐字 quote；
  3. 诚实降级：读不出的部分标 extraction_failed / needs_review，绝不猜补。
"""

from __future__ import annotations

import datetime as _dt
import io
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

SCHEMA_VERSION = "2.0.0"
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
FIELD_STATUSES = (
    "reported",
    "not_reported",
    "source_conflict",
    "extraction_failed",
    "low_confidence",
)
MAX_MATERIAL_BYTES = 2 * 1024 * 1024       # 单材料文件跳过阈值
MAX_BLOCKS_BYTES = 16 * 1024 * 1024        # blocks.jsonl 大小上限
CONFIDENCE_LEVELS = ("high", "medium", "low")

# 保守的 PDF 导出 mojibake -> Unicode 映射，只用于 normalized 展示字段，
# 绝不用作逐字 quote（quote 始终取提取层原文）。
_MOJIBake = {
    "Â°": "°", "Â±": "±", "Âµ": "µ", "Â²": "²", "Â³": "³", "Â¹": "¹",
    "Ã—": "×", "Ã·": "÷", "Ã¢": "¢", "Ã‰": "É", "Ã¨": "è", "Ã©": "é",
    "Ãª": "ê", "Ã®": "î", "Ã´": "ô", "Ã»": "û", "Ã¼": "ü", "Ã¤": "ä",
    "Ã¶": "ö", "ÃŸ": "ß", "Ã±": "ñ",
    "â€œ": "\u201c", "â€\u009d": "\u201d", "â€™": "\u2019", "â€˜": "\u2018",
    "â€“": "\u2013", "â€”": "\u2014", "â€¦": "\u2026", "â€¢": "\u2022",
    "â†’": "\u2192", "â†": "\u2190", "â‡’": "\u21d2", "â‰¥": "\u2265",
    "â‰¤": "\u2264", "â‰ˆ": "\u2248", "âˆ¼": "\u223c", "âˆ†": "\u2206",
    "Î±": "α", "Î²": "β", "Î³": "γ", "Î´": "δ", "Îµ": "ε", "Î¶": "ζ",
    "Î·": "η", "Î¸": "θ", "Î¹": "ι", "Îº": "κ", "Î»": "λ", "Î¼": "μ",
    "Î½": "ν", "Î¾": "ξ", "Î¿": "ο", "Ï€": "π", "Ï": "ρ", "Ïƒ": "σ",
    "Ï„": "τ", "Ï…": "υ", "Ï†": "φ", "Ï‡": "χ", "Ïˆ": "ψ", "Ï‰": "ω",
    "Î“": "Γ", "Î”": "Δ", "Î˜": "Θ", "Î›": "Λ", "Îž": "Ξ", "Î\u00a0": "Π",
    "Î£": "Σ", "Î¦": "Φ", "Î¨": "Ψ", "Î©": "Ω",
}

# 章节标题关键词（小写，用于无编号标题识别）
HEADING_KEYWORDS = (
    "abstract", "introduction", "background", "related work", "methods",
    "method", "materials", "experimental", "results", "discussion",
    "conclusion", "acknowledg", "references", "bibliograph", "appendix",
    "supplementary", "summary", "keywords", "notation",
)


def _clock() -> "_dt.datetime":
    """可注入时钟：SKILL_FAKE_TIME 环境变量用于自检的字节级确定性。"""
    fake = os.environ.get("SKILL_FAKE_TIME")
    if fake:
        try:
            return _dt.datetime.fromisoformat(fake)
        except ValueError:
            pass
    return _dt.datetime.now(_dt.timezone.utc)


def now_iso() -> str:
    return _clock().isoformat(timespec="seconds")


def read_text(path: "str | Path") -> str:
    """utf-8-sig 优先，容错回退 latin-1；返回文本与（可选）错误。"""
    p = Path(path)
    data = p.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path: "str | Path"):
    """返回 (obj, errors)。坏 JSON / 坏编码只记错误，不抛异常。"""
    errors = []
    p = Path(path)
    if not p.exists():
        return None, [f"missing_file:{p.name}"]
    try:
        data = p.read_bytes()
    except OSError as e:
        return None, [f"read_error:{p.name}:{e}"]
    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return None, [f"bad_encoding:{p.name}"]
    try:
        return json.loads(text), errors
    except json.JSONDecodeError as e:
        errors.append(f"bad_json:{p.name}:{e}")
        # 尝试截取到最后一个完整对象或数组，尽可能挽救字段
        return None, errors


def write_json(path: "str | Path", obj, indent: int = 2) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def write_text(path: "str | Path", text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------- #
# 文件发现与分类
# --------------------------------------------------------------------------- #
def _sniff(path: Path, n: int = 8) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def is_pdf(path: "str | Path") -> bool:
    return _sniff(Path(path)).startswith(b"%PDF-")


def is_png(path: "str | Path") -> bool:
    return _sniff(Path(path)).startswith(b"\x89PNG")


def is_jpeg(path: "str | Path") -> bool:
    return _sniff(Path(path)).startswith(b"\xff\xd8\xff")


def classify_file(path: "str | Path") -> str:
    p = Path(path)
    head = _sniff(p)
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff"):
        return "image"
    ext = p.suffix.lower()
    if ext in (".json",):
        return "json"
    if ext in (".md", ".markdown", ".txt", ".tex", ".csv", ".tsv"):
        return "text"
    return "other"


def walk_input(input_dir: "str | Path"):
    """扫描输入目录，返回文件清单 + 错误 + 分类。不假设固定文件名。"""
    errors = []
    files = []
    root = Path(input_dir)
    if not root.exists():
        return files, [f"missing_input_dir:{root}"]
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError as e:
            errors.append(f"stat_error:{p}:{e}")
            continue
        kind = classify_file(p)
        rel = str(p.relative_to(root)).replace("\\", "/")
        files.append(
            {
                "path": str(p),
                "rel": rel,
                "name": p.name,
                "kind": kind,
                "bytes": size,
                "skipped": size > MAX_MATERIAL_BYTES,
            }
        )
        if size > MAX_MATERIAL_BYTES:
            errors.append(f"oversize_skipped:{rel}:{size}B>{MAX_MATERIAL_BYTES}B")
    return files, errors


# --------------------------------------------------------------------------- #
# 契约与计划
# --------------------------------------------------------------------------- #
def extract_case(input_dir: "str | Path"):
    """读 case.json（容错），返回 (case_obj, case_path, errors)。"""
    errors = []
    case_path = Path(input_dir) / "case.json"
    if not case_path.exists():
        return None, None, ["missing_case_json"]
    obj, errs = load_json(case_path)
    errors.extend(errs)
    if obj is None:
        return None, str(case_path), errors
    if not isinstance(obj, dict):
        errors.append("case_json_not_object")
        return None, str(case_path), errors
    return obj, str(case_path), errors


def extract_contract(case_obj):
    """返回 (contract_fields, case_id, errors)。缺 output_contract 时缺省 ['answer']。"""
    errors = []
    case_id = ""
    if isinstance(case_obj, dict):
        case_id = case_obj.get("case_id") or case_obj.get("id") or ""
        contract = case_obj.get("output_contract")
        if isinstance(contract, dict):
            fields = list(contract.keys())
        elif isinstance(contract, list):
            fields = [str(x) for x in contract]
        else:
            fields = ["answer"]
            errors.append("missing_output_contract:defaulted_to_answer")
    else:
        fields = ["answer"]
        errors.append("missing_case_json:defaulted_to_answer")
    if not case_id:
        errors.append("missing_case_id")
    # 去重但保序
    seen = set()
    fields = [f for f in fields if not (f in seen or seen.add(f))]
    return fields, str(case_id), errors


def build_plan(case_id, contract_fields, files, task_text, errors):
    """产出 plan.json：把 output_contract 逐字段转成可执行、可复核的提取计划。"""
    pdfs = [f for f in files if f["kind"] == "pdf" and not f["skipped"]]
    images = [f for f in files if f["kind"] == "image" and not f["skipped"]]
    fields_plan = []
    for f in contract_fields:
        fields_plan.append(
            {
                "field": f,
                "required": True,
                "kind": "unknown",  # Agent 阶段 2 可细化为 answer/extract/translate/verify/…
                "sources": ["full_text", "document_model", "evidence_map"],
                "evidence": {"locator": True, "quote": True},
                "missing_ok": False,
                "status": "pending",
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "contract_fields": contract_fields,
        "fields": fields_plan,
        "files": files,
        "material_summary": {
            "pdfs": [f["rel"] for f in pdfs],
            "images": [f["rel"] for f in images],
            "has_pdf": bool(pdfs),
            "has_image": bool(images),
        },
        "task": {
            "path": "task.md",
            "bytes": len(task_text or ""),
            "headline": (task_text or "").strip().splitlines()[0][:160]
            if task_text
            else "",
        },
        "budget": {
            "total_seconds": 900,
            "model_requests": 64,
            "tokens_per_response": 16384,
            "skeleton_before_seconds": 180,
        },
        "phases": ["bootstrap", "extract_layout", "fill_fields", "verify"],
        "evidence_policy": {
            "verbatim_quote": True,
            "locator_format": "p<page>.<zone>.b<seq>",
            "conflict_policy": "record_both_as_source_conflict",
            "missing_policy": "not_reported_no_fabrication",
        },
        "errors": list(errors),
        "created_at": now_iso(),
    }


def make_skeleton(case_id, contract_fields, status, reason, errors, limitations):
    """阶段 0 的合法最小产物。字段缺值给 null，不删除未知键由 Agent 阶段 2 保留。"""
    fields = {f: None for f in contract_fields}
    return {
        "case_id": case_id,
        "status": status,
        **fields,
        "field_status": {f: "not_reported" for f in contract_fields},
        "sources": [],
        "uncertainty": {
            "not_reported": list(contract_fields),
            "conflicts": [],
            "low_confidence": [],
        },
        "pending_human": [],
        "change_log": [
            {
                "t": now_iso(),
                "step": "bootstrap",
                "event": "skeleton_written",
                "detail": reason,
            }
        ],
        "errors": list(errors),
        "degradations": [],
        "limitations": list(limitations),
        "runtime": {
            "schema_version": SCHEMA_VERSION,
            "started_at": now_iso(),
            "finished_at": None,
            "deterministic": True,
        },
        "artifacts": {},
    }


# --------------------------------------------------------------------------- #
# blocks.jsonl 归一化
# --------------------------------------------------------------------------- #
def _num(v, default=None):
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def normalize_block(obj):
    """把不同 Harness 输出形状归一化为统一块。

    接受：
      {"page":1,"x0":..,"top":..,"x1":..,"bottom":..,"text":..}
      {"page":1,"bbox":[x0,top,x1,bottom],"text":..}
      {"page":1,"x":..,"y":..,"w":..,"h":..,"text":..}
      {"page":1,"left":..,"top":..,"right":..,"bottom":..,"text":..}
      {"page":1,"rect":[x0,top,x1,bottom],"text":..}
    返回 dict 或 None（无法归一化）。
    """
    if not isinstance(obj, dict):
        return None
    text = obj.get("text")
    if text is None:
        return None
    page = obj.get("page", obj.get("page_number", obj.get("p", 1)))
    page = int(_num(page, 1) or 1)
    bbox = obj.get("bbox") or obj.get("rect")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        x0, top, x1, bottom = (_num(v) for v in bbox)
    elif all(k in obj for k in ("x0", "top", "x1", "bottom")):
        x0, top, x1, bottom = (
            _num(obj["x0"]), _num(obj["top"]), _num(obj["x1"]), _num(obj["bottom"])
        )
    elif all(k in obj for k in ("left", "top", "right", "bottom")):
        x0, top, x1, bottom = (
            _num(obj["left"]), _num(obj["top"]), _num(obj["right"]), _num(obj["bottom"])
        )
    elif all(k in obj for k in ("x", "y", "w", "h")):
        x0, top = _num(obj["x"]), _num(obj["y"])
        x1, bottom = x0 + (_num(obj["w"]) or 0), top + (_num(obj["h"]) or 0)
    else:
        # 无坐标：视为线性文本行（x0=0, top=行序）
        x0, top, x1, bottom = 0.0, 0.0, 0.0, 0.0
    if any(v is None for v in (x0, top, x1, bottom)):
        return None
    block = {
        "page": max(1, page),
        "x0": x0,
        "top": top,
        "x1": x1,
        "bottom": bottom,
        "text": str(text),
        "source": obj.get("source", "pdf-text"),
    }
    if obj.get("font"):
        block["font"] = obj["font"]
    return block


def load_blocks(work_dir):
    """读 work/blocks.jsonl，返回 (blocks, errors, meta)。逐行容错。"""
    errors = []
    path = Path(work_dir) / "blocks.jsonl"
    if not path.exists():
        return [], [f"missing_blocks_jsonl:{path}"], {}
    try:
        size = path.stat().st_size
    except OSError as e:
        return [], [f"stat_error:{path}:{e}"], {}
    if size > MAX_BLOCKS_BYTES:
        return [], [f"blocks_oversize:{size}B>{MAX_BLOCKS_BYTES}B"], {}
    blocks = []
    text = read_text(path)
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue  # 可能是多行 JSON 的属性行，最后统一按整文件解析
        b = normalize_block(obj)
        if b is None:
            errors.append(f"blocks_jsonl_unnormalized:{i}")
            continue
        blocks.append(b)
    if not blocks:
        # 整文件 JSON 回退：数组 / {"pages":[...]} / {"blocks":[...]} / 单块对象
        try:
            whole = json.loads(text)
        except json.JSONDecodeError as e:
            errors.append(f"blocks_json_whole_parse_failed:{e}")
        else:
            blocks = import_blocks_json(whole, errors)
    if not blocks:
        errors.append("blocks_jsonl_empty")
    return blocks, errors, {"bytes": size}


def import_blocks_json(raw_obj, errors):
    """把整段 Harness JSON（页列表/块列表/单块对象）转成 blocks 列表。"""
    blocks = []
    if isinstance(raw_obj, dict):
        # 单个块对象：{"page":1,"x0":..,"text":..}
        if "text" in raw_obj:
            b = normalize_block(raw_obj)
            if b is not None:
                blocks.append(b)
                return blocks
        items = None
        for key in ("pages", "blocks", "items", "lines"):
            if isinstance(raw_obj.get(key), list):
                items = raw_obj[key]
                break
        if items is None:
            errors.append("import_blocks_unexpected_shape")
            return blocks
    elif isinstance(raw_obj, list):
        items = raw_obj
    else:
        errors.append("import_blocks_unexpected_shape")
        return blocks
    for item in items:
        # 页对象：{"page":1,"blocks":[...]} / {"page_number":1,"items":[...]}
        if isinstance(item, dict):
            sub = None
            for key in ("blocks", "items", "lines", "words"):
                if isinstance(item.get(key), list):
                    sub = item[key]
                    break
            if sub is not None:
                page = item.get("page", item.get("page_number", 1))
                for s in sub:
                    if isinstance(s, dict):
                        s = dict(s)
                        s.setdefault("page", page)
                        b = normalize_block(s)
                        if b is not None:
                            blocks.append(b)
                continue
        b = normalize_block(item)
        if b is not None:
            blocks.append(b)
    return blocks


def import_plain_text(text, errors):
    """无坐标纯文本回退：按换行切块，页码由 \f 或 '--- page N ---' 推断。"""
    blocks = []
    page = 1
    row = 0.0
    parts = re.split(r"\f|\n\s*---\s*page\s+(\d+)\s*---\s*\n", text, flags=re.I)
    for part in parts:
        if part is None or part.strip() == "":
            continue
        if re.fullmatch(r"\d+", part.strip()):
            page = int(part.strip())
            row = 0.0
            continue
        for line in part.splitlines():
            if not line.strip():
                continue
            blocks.append(
                {
                    "page": page,
                    "x0": 0.0,
                    "top": row,
                    "x1": 0.0,
                    "bottom": row + 1.0,
                    "text": line,
                    "source": "plain-text",
                }
            )
            row += 1.0
    if not blocks:
        errors.append("import_plain_text_empty")
    return blocks


# --------------------------------------------------------------------------- #
# 版面：栏检测、页眉页脚、阅读顺序
# --------------------------------------------------------------------------- #
def _detect_columns(body_blocks, width):
    """用 x0 直方图谷底检测双栏 gutter；单栏返回 None。"""
    xs = [b["x0"] for b in body_blocks if b.get("x0") is not None]
    if len(xs) < 4:
        return None
    min_x, max_x = min(xs), max(xs)
    span = (max_x - min_x) or 1.0
    nb = 24
    bins = [0] * nb
    for x in xs:
        idx = int((x - min_x) / span * nb)
        bins[max(0, min(nb - 1, idx))] += 1
    peak = max(bins)
    if peak == 0:
        return None
    best = None
    for i in range(int(nb * 0.2), int(nb * 0.8)):
        if bins[i] > max(1, int(peak * 0.15)):
            continue
        if best is None or bins[i] < best[0]:
            best = (bins[i], i)
    if best is None:
        return None
    gi = best[1]
    gutter_left = min_x + span * gi / nb
    gutter_right = min_x + span * (gi + 1) / nb
    n_left = sum(1 for x in xs if x < gutter_left)
    n_right = sum(1 for x in xs if x > gutter_right)
    if n_left >= 1 and n_right >= 1:
        return {
            "left": min_x,
            "gutter_left": gutter_left,
            "gutter_right": gutter_right,
            "right": max_x + 0.02 * span,
            "method": "x0-histogram-valley",
        }
    return None


def _normalize_for_repeat(text):
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    return re.sub(r"\d+", "#", t)


def _is_page_number(text):
    t = (text or "").strip()
    return bool(re.fullmatch(r"\d{1,4}|[ivxlcdmIVXLCDM]{1,8}", t))


def _classify_margins(page_blocks, width, height, repeat_top, repeat_bottom):
    """把页眉页脚从正文分离；返回 (margin, body, notes)。"""
    margin, body, notes = [], [], []
    for b in page_blocks:
        text = b["text"]
        nr = _normalize_for_repeat(text)
        very_top = b["top"] <= 0.05 * height
        very_bottom = b["bottom"] >= 0.95 * height
        near_top = b["top"] <= 0.10 * height
        near_bottom = b["bottom"] >= 0.90 * height
        short = len(text.strip()) <= 120
        is_head = (very_top and short and not _is_page_number(text)) or (
            near_top and short and repeat_top.get(nr, 0) >= 2
        )
        is_foot = (very_bottom and short) or (
            near_bottom
            and short
            and (_is_page_number(text) or repeat_bottom.get(nr, 0) >= 2)
        )
        if is_head or is_foot:
            b["zone"] = "h" if is_head else "f"
            margin.append(b)
        else:
            body.append(b)
    return margin, body, notes


def _reading_order_page(body, width, height):
    """单页正文阅读顺序：双栏左→右、跨栏元素按 top 插入。返回有序块。"""
    full = [b for b in body if (b["x1"] - b["x0"]) >= 0.55 * width]
    others = [b for b in body if b not in full]
    cols = _detect_columns(others, width)
    if not cols:
        return sorted(body, key=lambda b: (b["top"], b["x0"])), None
    left = sorted([b for b in others if b["x0"] <= cols["gutter_left"]], key=lambda b: b["top"])
    right = sorted([b for b in others if b["x0"] >= cols["gutter_right"]], key=lambda b: b["top"])
    middle = [b for b in others if b not in left and b not in right]
    full_sorted = sorted(full, key=lambda b: b["top"])
    ordered = []
    first_top = full_sorted[0]["top"] if full_sorted else height + 1
    ordered += sorted([b for b in left if b["top"] < first_top], key=lambda b: b["top"])
    ordered += sorted([b for b in right if b["top"] < first_top], key=lambda b: b["top"])
    for i, f in enumerate(full_sorted):
        ordered.append(f)
        lo = f["bottom"]
        hi = full_sorted[i + 1]["top"] if i + 1 < len(full_sorted) else height + 1
        ordered += sorted([b for b in left if lo <= b["top"] < hi], key=lambda b: b["top"])
        ordered += sorted([b for b in right if lo <= b["top"] < hi], key=lambda b: b["top"])
    ordered += sorted(middle, key=lambda b: b["top"])
    return ordered, cols


def reading_order(blocks):
    """全文档阅读顺序 + 页眉页脚分离 + locator 赋值。"""
    errors, notes = [], []
    by_page = {}
    for b in blocks:
        by_page.setdefault(b.get("page", 1), []).append(b)
    width = max((b.get("x1") or 0.0) for b in blocks) or 612.0
    height = max((b.get("bottom") or 0.0) for b in blocks) or 792.0

    # 跨页重复文本统计（页眉页脚判定用）
    top_counter = Counter()
    bottom_counter = Counter()
    for page, pblocks in sorted(by_page.items()):
        for b in pblocks:
            if b["top"] <= 0.10 * height:
                top_counter[_normalize_for_repeat(b["text"])] += 1
            if b["bottom"] >= 0.90 * height:
                bottom_counter[_normalize_for_repeat(b["text"])] += 1

    ordered, margin_blocks = [], []
    layout_pages = {}
    for page in sorted(by_page):
        pblocks = by_page[page]
        margin, body, _n = _classify_margins(
            pblocks, width, height, top_counter, bottom_counter
        )
        body_ordered, cols = _reading_order_page(body, width, height)
        # locator 赋值（正文按阅读顺序，页眉页脚按 top 序）
        seqs = {}
        for b in body_ordered:
            if (b["x1"] - b["x0"]) >= 0.55 * width:
                zone = "w"
            elif cols and b["x0"] <= cols["gutter_left"]:
                zone = "c1"
            elif cols and b["x0"] >= cols["gutter_right"]:
                zone = "c2"
            else:
                zone = "c1"
            seqs[zone] = seqs.get(zone, 0) + 1
            b["zone"] = zone
            b["seq"] = seqs[zone]
            b["locator"] = f"p{page}.{zone}.b{seqs[zone]}"
            ordered.append(b)
        for b in sorted(margin, key=lambda x: (x["zone"], x["top"])):
            zone = b["zone"]
            seqs[zone] = seqs.get(zone, 0) + 1
            b["seq"] = seqs[zone]
            b["locator"] = f"p{page}.{zone}.b{seqs[zone]}"
            margin_blocks.append(b)
        layout_pages[page] = {"columns": cols, "n_body": len(body_ordered), "n_margin": len(margin)}

    if not ordered:
        errors.append("no_body_blocks_after_layout")
    return ordered, margin_blocks, {
        "pages": layout_pages,
        "width": width,
        "height": height,
        "method": "coordinate-reading-order",
        "notes": notes,
        "errors": errors,
    }


# --------------------------------------------------------------------------- #
# 结构建模
# --------------------------------------------------------------------------- #
def normalize_text(text):
    """保守 mojibake 归一化；返回 (normalized, substitutions)。quote 不用它。"""
    subs = []
    out = text
    for bad, good in _MOJIBake.items():
        if bad in out:
            subs.append({"from": bad, "to": good})
            out = out.replace(bad, good)
    return out, subs


def _is_heading(b, is_full):
    t = (b["text"] or "").strip()
    if not t or len(t) > 160:
        return False, 0
    m = re.match(r"^(\d+(?:\.\d+)*)[\.\s]\s*(\S.*)$", t)
    if m:
        return True, len(m.group(1).split("."))
    tl = t.lower()
    if is_full and len(t) <= 80 and any(k in tl for k in HEADING_KEYWORDS):
        return True, 1
    if is_full and len(t) <= 80 and t.isupper() and re.search(r"[A-Za-z]", t):
        return True, 1
    if is_full and re.match(r"^[IVXLC]+[\.\s]", t):
        return True, 1
    return False, 0


def _caption_match(text):
    """返回 (kind, label) 若为图表题注，否则 (None, None)。"""
    t = (text or "").strip()
    m = re.match(r"^(Fig(?:ure)?\.?|FIGURE)\s+([0-9IVXLC]+)", t)
    if m:
        return "figure", (m.group(1).strip() + " " + m.group(2)).strip()
    m = re.match(r"^(Table|TABLE)\s+([0-9IVXLC]+)", t)
    if m:
        return "table", (m.group(1).strip() + " " + m.group(2)).strip()
    return None, None


def _cluster_1d(vals, tol):
    vals = sorted(set(round(float(v), 2) for v in vals))
    centers = []
    for v in vals:
        if centers and v - centers[-1][-1] <= tol:
            centers[-1].append(v)
        else:
            centers.append([v])
    return [sum(c) / len(c) for c in centers]


def reconstruct_table(region_blocks):
    """基于坐标网格的表格重建：行聚类、列聚类、合并单元格检测。"""
    if not region_blocks:
        return None
    rbs = sorted(region_blocks, key=lambda b: (b["top"], b["x0"]))
    rows = []
    for b in rbs:
        placed = False
        for r in rows:
            ref = r[0]
            overlap = min(b["bottom"], ref["bottom"]) - max(b["top"], ref["top"])
            h = min(b["bottom"] - b["top"], ref["bottom"] - ref["top"])
            if h > 0 and overlap > 0.5 * h:
                r.append(b)
                placed = True
                break
        if not placed:
            rows.append([b])
    rows = [sorted(r, key=lambda b: b["x0"]) for r in rows]
    rows.sort(key=lambda r: min(b["top"] for b in r))
    col_centers = _cluster_1d([b["x0"] for b in rbs], tol=8.0)
    col_centers = _cluster_1d(col_centers, tol=12.0)
    ncols = max(1, len(col_centers))
    grid, merges = [], []
    for ri, row in enumerate(rows):
        cells = []
        used = set()
        for ci, cx in enumerate(col_centers):
            cbs = [
                b
                for b in row
                if b["x0"] <= cx + 6.0 and b["x1"] >= cx - 6.0
            ]
            cbs = [b for b in cbs if id(b) not in used]
            if not cbs:
                cells.append("")
                continue
            b = cbs[0]
            used.add(id(b))
            # 合并单元格：块宽度明显超出一个列宽
            right_span = sum(1 for c2 in col_centers if c2 > cx and b["x1"] >= c2)
            if right_span:
                merges.append(
                    {"row": ri, "col": ci, "colspan": right_span + 1, "locator": b.get("locator")}
                )
            cells.append(b["text"])
        grid.append(cells)
    header_rows = 1 if grid and all(
        c.strip().isupper() or c.strip().isdigit() for c in grid[0] if c.strip()
    ) else 0
    needs_review = any(not c for row in grid for c in row) or any(
        len(r) != ncols for r in grid
    )
    return {
        "method": "coordinate-grid",
        "rows": [[b["text"] for b in r] for r in rows],
        "grid": grid,
        "columns": ncols,
        "header_rows": header_rows,
        "merges": merges,
        "confidence": "medium" if needs_review else "high",
        "needs_review": needs_review,
        "region": {
            "page": rbs[0]["page"],
            "x0": min(b["x0"] for b in rbs),
            "top": min(b["top"] for b in rbs),
            "x1": max(b["x1"] for b in rbs),
            "bottom": max(b["bottom"] for b in rbs),
        },
    }


def build_structure(ordered, margin_blocks, layout_info, case_id):
    """从有序块建立 document_model：章节/表格/公式/图表/参考文献/页眉页脚。"""
    sections = []
    tables, figures, equations, references = [], [], [], []
    subs_all = []
    cur_section = None
    stack = []
    for b in ordered:
        is_full = (b["x1"] - b["x0"]) >= 0.55 * layout_info["width"]
        is_heading, level = _is_heading(b, is_full)
        if is_heading:
            # 弹栈到更低层级
            while stack and stack[-1][1] >= level:
                stack.pop()
            section = {
                "title": b["text"],
                "locator": b["locator"],
                "level": level,
                "parent": stack[-1][0] if stack else None,
                "blocks": [],
                "children": [],
            }
            sections.append(section)
            if stack:
                stack[-1][0]["children"].append(section)
            stack.append((section, level))
            cur_section = section
            continue
        kind, label = _caption_match(b["text"])
        if kind == "figure":
            figures.append(
                {
                    "id": label.replace(" ", "_").replace(".", ""),
                    "kind": "figure",
                    "label": label,
                    "caption": b["text"],
                    "caption_locator": b["locator"],
                    "region": {
                        "page": b["page"],
                        "x0": b["x0"],
                        "top": b["top"],
                        "x1": b["x1"],
                        "bottom": b["bottom"],
                    },
                    "source": b["source"],
                    "confidence": "high",
                    "needs_review": False,
                }
            )
            if cur_section:
                cur_section["blocks"].append({"locator": b["locator"], "kind": "figure_caption"})
            continue
        if kind == "table":
            tables.append(
                {
                    "id": label.replace(" ", "_").replace(".", ""),
                    "kind": "table",
                    "label": label,
                    "caption": b["text"],
                    "caption_locator": b["locator"],
                    "grid": None,  # 由 build_tables 阶段用区域块回填
                    "region": {
                        "page": b["page"],
                        "x0": b["x0"],
                        "top": b["top"],
                        "x1": b["x1"],
                        "bottom": b["bottom"],
                    },
                    "source": b["source"],
                    "confidence": "high",
                    "needs_review": False,
                }
            )
            if cur_section:
                cur_section["blocks"].append({"locator": b["locator"], "kind": "table_caption"})
            continue
        # 公式：短行、含数学符号或以 (编号) 结尾的居中块
        t = (b["text"] or "").strip()
        looks_math = bool(
            re.search(r"[=≈≠≤≥±×÷∑∫√∂∇∈→⇔α-ωΑ-Ω]", t)
            and len(t) <= 200
        ) or bool(re.search(r"\(\d+\)$", t))
        centered = abs(((b["x0"] + b["x1"]) / 2) - layout_info["width"] / 2) < 0.25 * layout_info["width"]
        if looks_math and (centered or re.search(r"\(\d+\)$", t)):
            mnum = re.search(r"\((\d+)\)\s*$", t)
            normalized, subs = normalize_text(t)
            subs_all.extend(subs)
            equations.append(
                {
                    "id": f"eq{mnum.group(1)}" if mnum else f"eq{len(equations)+1}",
                    "number": mnum.group(1) if mnum else None,
                    "raw": t,
                    "normalized": normalized,
                    "locator": b["locator"],
                    "source": b["source"],
                    "confidence": "high",
                }
            )
            if cur_section:
                cur_section["blocks"].append({"locator": b["locator"], "kind": "equation"})
            continue
        # 参考文献块：进入 REFERENCES 章节后，以 [n] 或 n. 开头
        if cur_section and re.search(
            r"(references|bibliograph)", cur_section["title"], re.I
        ):
            if re.match(r"^\[\d+\]|\d{1,3}\.\s+\S", t):
                references.append({"text": t, "locator": b["locator"]})
        if cur_section:
            cur_section["blocks"].append({"locator": b["locator"], "kind": "body"})

    # 表格区域网格回填
    for tab in tables:
        region_blocks = [
            b
            for b in ordered
            if b["page"] == tab["region"]["page"]
            and b["top"] >= tab["region"]["bottom"] - 2.0
            and b["top"] <= tab["region"]["bottom"] + 300.0
            and b["x0"] >= tab["region"]["x0"] - 40.0
            and b["x1"] <= tab["region"]["x1"] + 40.0
        ]
        grid = reconstruct_table(region_blocks[:200])
        if grid:
            tab["grid"] = grid
            tab["confidence"] = grid["confidence"]
            tab["needs_review"] = grid["needs_review"]

    margin_meta = []
    for b in margin_blocks:
        margin_meta.append(
            {
                "zone": b["zone"],
                "text": b["text"],
                "locator": b["locator"],
                "page": b["page"],
                "is_page_number": _is_page_number(b["text"]),
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "meta": {
            "title_candidates": [
                b["text"]
                for b in ordered[:3]
                if (b["x1"] - b["x0"]) >= 0.55 * layout_info["width"]
            ],
            "page_headers": [m for m in margin_meta if m["zone"] == "h"],
            "page_footers": [m for m in margin_meta if m["zone"] == "f"],
            "page_numbers": [
                m for m in margin_meta if m["is_page_number"]
            ],
        },
        "sections": sections,
        "figures": figures,
        "tables": tables,
        "equations": equations,
        "references": references,
        "layout": layout_info,
        "normalizations": subs_all,
        "block_count": len(ordered) + len(margin_blocks),
        "confidence": "high" if ordered else "low",
    }


def build_figure_model(document_model, case_id):
    """从 document_model 派生 figure_model.json（图表中间表示）。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "figures": document_model.get("figures", []),
        "tables": document_model.get("tables", []),
        "generated_from": "document_model",
        "notes": [
            "图表按结构元素识别：记录题注、位置与表格网格，不推断科学含义。"
        ],
    }


# --------------------------------------------------------------------------- #
# 证据映射与定稿
# --------------------------------------------------------------------------- #
def index_by_locator(blocks):
    idx = {}
    for b in blocks:
        if b.get("locator"):
            idx[b["locator"]] = b
    return idx


def resolve_quote(locator, index):
    """由 locator 从提取层取逐字原文；取不到返回 None。"""
    b = index.get(locator)
    if b is None:
        return None
    return b.get("text")


def build_evidence_map(fields_obj, index, structure):
    """字段 -> 证据；quote 优先取提取层原文，Agent 提供的 quote 若不一致则标记。"""
    evidence = {}
    notes = []
    field_status = {}
    for field, fv in (fields_obj or {}).items():
        entry = {"field": field, "status": fv.get("status", "reported")}
        loc = fv.get("locator")
        if loc:
            quote = resolve_quote(loc, index)
            agent_quote = fv.get("quote")
            if quote is None:
                entry["locator"] = loc
                entry["quote"] = None
                entry["source_status"] = "locator_unresolved"
                notes.append(f"locator_unresolved:{field}:{loc}")
            else:
                entry["locator"] = loc
                entry["quote"] = quote
                if agent_quote and agent_quote != quote:
                    entry["source_status"] = "quote_mismatch_prefer_extracted"
                    notes.append(f"quote_mismatch:{field}:{loc}")
                else:
                    entry["source_status"] = "ok"
        elif fv.get("quote"):
            entry["quote"] = fv["quote"]
            entry["locator"] = None
            entry["source_status"] = "quote_without_locator"
            notes.append(f"quote_without_locator:{field}")
        else:
            entry["source_status"] = "no_evidence"
            if entry["status"] not in ("not_reported", "extraction_failed"):
                notes.append(f"no_evidence:{field}")
        evidence[field] = entry
        field_status[field] = entry["status"]
    return evidence, field_status, notes


def rollup_status(field_status):
    vals = list(field_status.values())
    if not vals:
        return "insufficient_evidence"
    if all(v == "reported" for v in vals):
        return "ok"
    if any(v == "reported" for v in vals):
        return "partial"
    if any(v in ("source_conflict", "extraction_failed") for v in vals):
        return "partial"
    return "insufficient_evidence"


def finalize_result(skeleton, fields_obj, evidence, field_status, clock):
    """把 Agent 填写的字段 + 证据并入骨架，写最终 result.json。"""
    result = json.loads(json.dumps(skeleton))
    fields = fields_obj or {}
    for f, entry in evidence.items():
        result[f] = fields[f].get("value")
        result["field_status"][f] = entry["status"]
    result["status"] = rollup_status(result["field_status"])
    sources = []
    for f, entry in sorted(evidence.items()):
        if entry.get("locator") or entry.get("quote"):
            sources.append(
                {
                    "field": f,
                    "locator": entry.get("locator"),
                    "quote": entry.get("quote"),
                    "type": entry.get("type", "text"),
                    "confidence": fields[f].get("confidence", "high"),
                }
            )
    result["sources"] = sources
    unc = result["uncertainty"]
    unc["not_reported"] = sorted(
        f for f, s in result["field_status"].items() if s == "not_reported"
    )
    unc["conflicts"] = sorted(
        f for f, s in result["field_status"].items() if s == "source_conflict"
    )
    unc["low_confidence"] = sorted(
        f
        for f, s in result["field_status"].items()
        if s == "low_confidence"
        or (f in fields and fields[f].get("confidence") == "low")
    )
    pending = []
    for f, fv in sorted(fields.items()):
        if fv.get("pending_human"):
            pending.append(
                {"field": f, "reason": fv.get("pending_human"), "locator": fv.get("locator")}
            )
    result["pending_human"] = pending
    result["change_log"].append(
        {
            "t": now_iso(),
            "step": "finalize",
            "event": "fields_merged",
            "detail": f"{len(evidence)} fields; status={result['status']}",
        }
    )
    result["runtime"]["finished_at"] = now_iso()
    result["artifacts"] = {
        "full_text": "full_text.md",
        "document_model": "document_model.json",
        "figure_model": "figure_model.json",
        "evidence_map": "evidence_map.json",
        "report": "report.md",
    }
    return result


# --------------------------------------------------------------------------- #
# 自检
# --------------------------------------------------------------------------- #
def verify_result(result, plan, case_obj):
    """校验 result.json 是否满足契约；返回 (ok, issues)。"""
    issues = []
    if not isinstance(result, dict):
        return False, ["result_not_object"]
    if not result.get("case_id"):
        issues.append("missing_case_id")
    if result.get("status") not in STATUSES:
        issues.append(f"bad_status:{result.get('status')}")
    contract = plan.get("contract_fields", [])
    for f in contract:
        if f not in result:
            issues.append(f"missing_contract_field:{f}")
    fs = result.get("field_status", {})
    for f in contract:
        if fs.get(f) not in FIELD_STATUSES:
            issues.append(f"bad_field_status:{f}:{fs.get(f)}")
    sources = result.get("sources")
    if not isinstance(sources, list):
        issues.append("sources_not_list")
    else:
        for i, s in enumerate(sources):
            if not s.get("quote") and not s.get("locator"):
                issues.append(f"source_without_evidence:{i}")
    unc = result.get("uncertainty", {})
    for k in ("not_reported", "conflicts", "low_confidence"):
        if k not in unc or not isinstance(unc[k], list):
            issues.append(f"uncertainty_missing_key:{k}")
    if not isinstance(result.get("change_log"), list) or not result["change_log"]:
        issues.append("change_log_missing")
    # 状态与字段状态一致性
    if result.get("status") == "ok" and any(
        v != "reported" for v in fs.values()
    ):
        issues.append("status_ok_but_fields_not_all_reported")
    return (len(issues) == 0), sorted(set(issues))


# --------------------------------------------------------------------------- #
# 可编辑产物渲染
# --------------------------------------------------------------------------- #
def render_full_text_md(ordered, margin_blocks, structure):
    lines = ["# Full text (reading order)", ""]
    for b in ordered:
        text = b["text"].rstrip()
        if not text:
            continue
        lines.append(f"<!-- {b['locator']} -->")
        lines.append(text)
        lines.append("")
    if margin_blocks:
        lines.append("## Page headers / footers (separated from body)")
        lines.append("")
        for b in margin_blocks:
            lines.append(f"- `{b['locator']}` [{b['zone']}] {b['text']}")
        lines.append("")
    if structure.get("figures") or structure.get("tables"):
        lines.append("## Figures & tables captions")
        lines.append("")
        for f in structure.get("figures", []):
            lines.append(f"- `{f['caption_locator']}` **{f['label']}** {f['caption']}")
        for t in structure.get("tables", []):
            lines.append(f"- `{t['caption_locator']}` **{t['label']}** {t['caption']}")
        lines.append("")
    return "\n".join(lines)


def render_report_md(result, structure):
    lines = [
        "# Parse report",
        "",
        f"- case_id: `{result.get('case_id')}`",
        f"- status: `{result.get('status')}`",
        f"- blocks: {structure.get('block_count', 0)}",
        f"- sections: {len(structure.get('sections', []))}",
        f"- tables: {len(structure.get('tables', []))}",
        f"- figures: {len(structure.get('figures', []))}",
        f"- equations: {len(structure.get('equations', []))}",
        f"- references: {len(structure.get('references', []))}",
        "",
        "## Field status",
        "",
    ]
    for f, s in sorted(result.get("field_status", {}).items()):
        lines.append(f"- `{f}`: {s}")
    lines.append("")
    lines.append("## Uncertain / missing")
    lines.append("")
    unc = result.get("uncertainty", {})
    lines.append(f"- not_reported: {', '.join(unc.get('not_reported', [])) or '-'}")
    lines.append(f"- conflicts: {', '.join(unc.get('conflicts', [])) or '-'}")
    lines.append(f"- low_confidence: {', '.join(unc.get('low_confidence', [])) or '-'}")
    lines.append("")
    if result.get("limitations"):
        lines.append("## Limitations")
        lines.append("")
        for lim in result["limitations"]:
            lines.append(f"- {lim}")
        lines.append("")
    if result.get("pending_human"):
        lines.append("## Pending human review")
        lines.append("")
        for p in result["pending_human"]:
            lines.append(f"- `{p.get('field')}`: {p.get('reason')}")
        lines.append("")
    return "\n".join(lines)
