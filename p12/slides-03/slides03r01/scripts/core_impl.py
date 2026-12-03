#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 纯 Python 标准库共享实现。

为 main.py 与 selftest.py 提供确定性、可复核的基础能力：
  * 稳健 IO（utf-8-sig 读取、坏 JSON/坏编码降级、原子写盘、单文件大小上限）
  * 输入发现（不假设固定文件名/键名）
  * 证据定位与逐字 quote 匹配（exact / fuzzy，返回 locator + score）
  * pptx 结构检查（纯 zipfile + ElementTree，不依赖 python-pptx）
  * PDF/PNG 魔数检查、文本框溢出启发式
  * 幂等合并（重复运行不覆盖未知键、不重复记账）

本文件不产生任何网络请求、不写正式测试产物；所有函数均为纯函数或
显式传入路径的落盘函数。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

DEFAULT_MAX_BYTES = 2 * 1024 * 1024  # 单文件读取上限：2MB，超限跳过并记录

# OpenXML 命名空间（pptx 结构检查用）
NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}

# 主关系类型：slide -> layout -> master（继承链可查）
REL_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
REL_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
REL_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    """UTC ISO8601 时间戳，用于 change_log / runtime。"""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_file(path: str) -> str | None:
    """文件 SHA-256（十六进制）。不存在或不可读返回 None。"""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def read_json_robust(path: str):
    """读取 JSON，容忍 BOM/坏编码/坏语法。返回 (obj, err)。"""
    if not path or not os.path.isfile(path):
        return None, "文件不存在"
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except (OSError, ValueError) as e:
        # 二级降级：尝试以 latin-1 读取后解析（仅用于诊断，不伪造内容）
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                text = f.read()
            return json.loads(text), None
        except (OSError, ValueError) as e2:
            return None, "%s; %s" % (e, e2)


def read_text_robust(path: str, max_bytes: int = DEFAULT_MAX_BYTES):
    """读取文本，容忍编码问题并设大小上限。返回 (text, err)。"""
    if not path or not os.path.isfile(path):
        return "", "文件不存在"
    try:
        size = os.path.getsize(path)
    except OSError:
        return "", "无法获取文件大小"
    if size > max_bytes:
        return "", "文件超过 %d 字节上限，已跳过" % max_bytes
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), None
        except (UnicodeDecodeError, UnicodeError):
            continue
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(), "编码无法识别，已用替换字符读取"
    except OSError as e:
        return "", str(e)


def write_json(path: str, obj) -> str | None:
    """原子写 JSON（先写临时文件再 replace），失败返回错误信息。"""
    ensure_dir(os.path.dirname(path))
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        return None
    except OSError as e:
        return str(e)


def write_text(path: str, text: str) -> str | None:
    """原子写文本。"""
    ensure_dir(os.path.dirname(path))
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return None
    except OSError as e:
        return str(e)


def append_unique(lst: list, item) -> None:
    """向列表追加不重复元素（按 dict 键值或标量相等判断）。"""
    if item not in lst:
        lst.append(item)


def deep_merge(dst: dict, src: dict) -> dict:
    """幂等合并：src 的键填充 dst；列表不覆盖、标量保留已有值。"""
    for key, value in src.items():
        if key not in dst or dst[key] is None:
            dst[key] = value
        elif isinstance(dst[key], dict) and isinstance(value, dict):
            deep_merge(dst[key], value)
        elif isinstance(dst[key], list) and isinstance(value, list):
            for item in value:
                append_unique(dst[key], item)
        # 已有非空标量/列表：保留旧值，不覆盖（幂等）
    return dst


def fill_defaults(dst: dict, skeleton: dict) -> dict:
    """按骨架补默认值：键缺失或值为 None 时填充；dict 递归；空 list 补齐。"""
    import copy
    for key, value in skeleton.items():
        if key not in dst or dst[key] is None:
            dst[key] = copy.deepcopy(value)
        elif isinstance(dst[key], dict) and isinstance(value, dict):
            fill_defaults(dst[key], value)
        elif isinstance(dst[key], list) and isinstance(value, list) and not dst[key]:
            dst[key] = copy.deepcopy(value)
    return dst


def find_one(directory: str, pattern: str):
    """目录内按 glob 模式取第一个命中（排序后），无则 None。"""
    import glob
    hits = sorted(glob.glob(os.path.join(directory, pattern)))
    return hits[0] if hits else None


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
MATERIAL_EXTS = {
    ".pdf": "pdf",
    ".txt": "text",
    ".md": "markdown",
    ".docx": "office",
    ".pptx": "pptx",
    ".ppt": "pptx",
    ".csv": "data",
    ".json": "data",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".svg": "image",
    ".xlsx": "data",
    ".tsv": "data",
}

TEMPLATE_HINTS = ("template", "模板", "theme", "母版", "master", "deck", "slides")
FIGURE_HINTS = ("fig", "figure", "图表", "图", "image", "img", "plot")


def _is_template(name: str) -> bool:
    low = name.lower()
    return any(h.lower() in low for h in TEMPLATE_HINTS)


def _is_figure(name: str) -> bool:
    low = name.lower()
    return any(h.lower() in low for h in FIGURE_HINTS)


def discover_input(input_dir: str) -> dict:
    """扫描输入目录，返回已发现文件的规范描述。不假设固定文件名/键名。"""
    inv = {
        "input_dir": input_dir,
        "case_json": None,
        "task_md": None,
        "output_contract": None,
        "materials": [],
        "templates": [],
        "figures": [],
        "pdfs": [],
        "all_files": [],
    }
    if not os.path.isdir(input_dir):
        return inv
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, input_dir)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            rec = {"path": path, "rel": rel.replace(os.sep, "/"),
                   "name": name, "size_bytes": size}
            inv["all_files"].append(rec)
            low = name.lower()
            ext = os.path.splitext(low)[1]
            if name == "case.json":
                inv["case_json"] = path
            elif low in ("task.md", "task.txt"):
                inv["task_md"] = path
            elif ext == ".pdf":
                inv["pdfs"].append(rec)
                inv["materials"].append(dict(rec, kind="pdf"))
            elif ext in (".txt", ".md"):
                inv["materials"].append(dict(rec, kind="text"))
            elif ext in (".docx",):
                inv["materials"].append(dict(rec, kind="office"))
            elif ext == ".pptx":
                if _is_template(name):
                    inv["templates"].append(dict(rec, kind="pptx"))
                else:
                    inv["materials"].append(dict(rec, kind="pptx"))
            elif ext in (".csv", ".tsv", ".xlsx"):
                inv["materials"].append(dict(rec, kind="data"))
            elif ext in (".png", ".jpg", ".jpeg", ".gif", ".svg"):
                if _is_figure(name):
                    inv["figures"].append(dict(rec, kind="image"))
                else:
                    inv["materials"].append(dict(rec, kind="image"))
            elif ext == ".json" and name != "case.json":
                inv["materials"].append(dict(rec, kind="data"))
    # 模板候选：文件名命中 template/master/deck 或材料目录下的 .pptx
    pptx_candidates = [r for r in inv["materials"] if r.get("kind") == "pptx"]
    for rec in pptx_candidates:
        if _is_template(rec["name"]):
            inv["templates"].append(rec)
    # 去重 templates
    seen = set()
    inv["templates"] = [t for t in inv["templates"]
                        if not (t["path"] in seen or seen.add(t["path"]))]
    return inv


def read_case_contract(case_json_path: str):
    """读取 case.json 的 output_contract；返回 (contract_dict_or_None, case_obj, err)。"""
    obj, err = read_json_robust(case_json_path)
    if not isinstance(obj, dict):
        return None, obj, err
    contract = obj.get("output_contract")
    if isinstance(contract, dict):
        return contract, obj, None
    return None, obj, err


def extract_case_id(inv: dict) -> str:
    """从 case.json 或 task.md 提取 case_id，取不到则 unknown_case。"""
    if inv.get("case_json"):
        obj, _ = read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            for k in ("case_id", "id", "armiId", "challenge_id"):
                if obj.get(k):
                    return str(obj[k])
    if inv.get("task_md"):
        text, _ = read_text_robust(inv["task_md"])
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
            m = re.search(r"armiId[:：]\s*[`\"']?([A-Za-z0-9._:-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


# --------------------------------------------------------------------------- #
# 证据定位与逐字 quote 匹配
# --------------------------------------------------------------------------- #
def normalize_ws(text: str) -> str:
    """把连续空白折叠为单个空格，用于 quote 匹配容错。"""
    if text is None:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def locate_quote(source_text: str, quote: str):
    """在源文本中定位 quote，返回 dict。

    返回 {line_start, line_end, score, matcher}：
      * matcher=exact：规范化（折叠空白）后大小写敏感逐字命中，score=1.0
      * matcher=casefold：规范化 + 大小写折叠后命中，score=0.98（词形一致，仅大小写差异）
      * matcher=fuzzy：difflib 近似命中（>=0.75），score 为相似度（0..1）
      * matcher=missing：未命中，score=0.0，line_start/line_end 为 None
    逐字原则：只返回源文本中真实存在的片段；未定位到即 missing，绝不编造。
    """
    if not quote or not source_text:
        return {"line_start": None, "line_end": None, "score": 0.0, "matcher": "missing"}
    lines = source_text.splitlines()
    norm_source = normalize_ws(source_text)
    norm_quote = normalize_ws(quote)
    matcher = "missing"
    score = 0.0
    if norm_quote and norm_quote in norm_source:
        matcher = "exact"
        score = 1.0
    elif norm_quote and norm_quote.casefold() in norm_source.casefold():
        matcher = "casefold"
        score = 0.98
    else:
        # 模糊匹配：对整个规范化文本做子串相似度扫描
        best = 0.0
        if norm_quote:
            for block in _slide_windows(norm_source, len(norm_quote)):
                sim = difflib.SequenceMatcher(None, block, norm_quote).ratio()
                if sim > best:
                    best = sim
        if best >= 0.75:
            matcher = "fuzzy"
            score = round(best, 3)
        else:
            return {"line_start": None, "line_end": None, "score": 0.0, "matcher": "missing"}
    # 定位行号：用规范化后逐行累计，找首个包含 quote 首个 token 的行（大小写折叠容错）
    line_start, line_end = _line_span(lines, quote, casefold=(matcher == "casefold"))
    return {"line_start": line_start, "line_end": line_end, "score": score, "matcher": matcher}


def _slide_windows(text: str, width: int):
    """滑动窗口生成器，窗口长度约 width（避免对超长文本全量 O(n^2)）。"""
    width = max(1, min(width, 400))
    step = max(1, width // 2)
    for i in range(0, max(1, len(text) - width + 1), step):
        yield text[i:i + width]
    if len(text) <= width:
        yield text


def _line_span(lines: list, quote: str, casefold: bool = False):
    """给定原文行列表与 quote，返回 1-based [line_start, line_end] 或 (None, None)。"""
    if not quote:
        return None, None
    token = normalize_ws(quote)[:20].split()
    if not token:
        return None, None
    needle = token[0]
    if casefold:
        needle = needle.casefold()
    start = end = None
    for i, line in enumerate(lines, 1):
        hay = normalize_ws(line)
        if casefold:
            hay = hay.casefold()
        if needle in hay:
            if start is None:
                start = i
            end = i
    return start, end


def evidence_for_quote(source_path: str, quote: str):
    """从源文件文本定位一条 evidence（便捷封装）。

    返回 evidence dict；源文件不可读时返回 verbatim=False 的 pending 占位。
    """
    text, err = read_text_robust(source_path)
    if err or not text:
        return {
            "locator": {"source": source_path, "page": None,
                        "line_start": None, "line_end": None},
            "quote": quote, "verbatim": False,
            "confidence": 0.0, "matcher": "missing", "score": 0.0,
            "note": err or "源不可读",
        }
    loc = locate_quote(text, quote)
    return {
        "locator": {"source": source_path, "page": None,
                    "line_start": loc["line_start"], "line_end": loc["line_end"]},
        "quote": quote,
        "verbatim": loc["matcher"] in ("exact", "casefold"),
        "confidence": loc["score"],
        "matcher": loc["matcher"],
        "score": loc["score"],
    }


# --------------------------------------------------------------------------- #
# 文件魔数检查
# --------------------------------------------------------------------------- #
def _head_bytes(path: str, n: int = 8) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return None


def inspect_pdf(path: str) -> dict:
    """检查 PDF 魔数（%PDF-）与尾标 %%EOF。"""
    head = _head_bytes(path, 5)
    valid = bool(head and head.startswith(b"%PDF-"))
    tail = b""
    if path and os.path.isfile(path):
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 1024))
                tail = f.read()
        except OSError:
            tail = b""
    return {"path": path, "magic": "pdf", "valid": valid,
            "has_eof": b"%%EOF" in tail}


def inspect_png(path: str) -> dict:
    """检查 PNG 魔数（\x89PNG）与 IHDR。"""
    head = _head_bytes(path, 8)
    valid = bool(head and head == b"\x89PNG\r\n\x1a\n")
    return {"path": path, "magic": "png", "valid": valid}


def inspect_image(path: str) -> dict:
    """检查常见位图/矢量图魔数。"""
    head = _head_bytes(path, 16) or b""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        magic = "png"
    elif head[:3] == b"\xff\xd8\xff":
        magic = "jpg"
    elif head[:6] in (b"GIF87a", b"GIF89a"):
        magic = "gif"
    elif head.startswith(b"<?xml") or b"<svg" in head.lower():
        magic = "svg"
    else:
        magic = "unknown"
    return {"path": path, "magic": magic, "valid": magic != "unknown"}


# --------------------------------------------------------------------------- #
# pptx 结构检查（纯 zipfile + ElementTree）
# --------------------------------------------------------------------------- #
def _q(tag: str) -> str:
    """给 tag 加 presentationml 命名空间前缀。"""
    return "{%s}%s" % (NS["p"], tag)


def _aq(tag: str) -> str:
    return "{%s}%s" % (NS["a"], tag)


def _rels_map(zf: zipfile.ZipFile, rels_path: str) -> dict:
    """解析 .rels 文件，返回 {Id: {Type, Target}}。"""
    if rels_path not in zf.namelist():
        return {}
    try:
        root = ET.fromstring(zf.read(rels_path))
    except ET.ParseError:
        return {}
    out = {}
    for rel in root:
        rtype = rel.get("Type", "")
        target = rel.get("Target", "")
        rid = rel.get("Id", "")
        if rid:
            out[rid] = {"type": rtype, "target": target}
    return out


def _resolve_target(base_dir: str, target: str) -> str:
    """把 .rels 的 Target 解析成 zip 内路径。"""
    if target.startswith("/"):
        return target.lstrip("/")
    return os.path.normpath(os.path.join(base_dir, target)).replace(os.sep, "/")


def _placeholder_types(xml_bytes: bytes) -> list:
    """提取 slide/layout XML 中的占位符类型列表（title/body/ctrTitle/subTitle 等）。"""
    types = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return types
    for ph in root.iter(_q("ph")):
        t = ph.get("type") or ph.get("idx")
        if t:
            types.append(str(t))
    return types


def _slide_size(xml_bytes: bytes) -> tuple:
    """返回 (cx_emu, cy_emu)。"""
    try:
        root = ET.fromstring(xml_bytes)
        sz = root.find(".//" + _q("sldSz"))
        if sz is not None:
            return (int(sz.get("cx", 0)), int(sz.get("cy", 0)))
    except (ET.ParseError, ValueError, TypeError):
        pass
    return (0, 0)


def _extract_text(xml_bytes: bytes, max_chars: int = 4000) -> str:
    """从 slide XML 提取可见文本（a:t 元素），用于内容核对。"""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return ""
    parts = [t.text or "" for t in root.iter(_aq("t"))]
    text = " ".join(p for p in parts if p.strip())
    return text[:max_chars]


def estimate_overflow(text: str, box_w_emu: float, box_h_emu: float,
                      font_size_pt: float) -> tuple:
    """文本框溢出启发式：返回 (likely_overflow: bool, ratio: float)。

    仅作提示：字符宽 ≈ 0.55×字号，行高 ≈ 1.2×字号；比率>1.0 提示可能溢出。
    视觉最终判定由人工完成，脚本只给可解释的估算。
    """
    if not text or box_w_emu <= 0 or box_h_emu <= 0 or font_size_pt <= 0:
        return (False, 0.0)
    w_pt = box_w_emu / 12700.0
    h_pt = box_h_emu / 12700.0
    chars_per_line = max(1.0, w_pt / (font_size_pt * 0.55))
    # 中文字符约一个全角宽，按 0.95 折减，避免对中文严重低估
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    eff_len = len(text) + cjk * 0.9
    lines_needed = math.ceil(eff_len / chars_per_line)
    line_height = font_size_pt * 1.2
    available = max(1.0, h_pt / line_height)
    ratio = round(lines_needed / available, 3)
    return (ratio > 1.0, ratio)


def inspect_pptx(path: str) -> dict:
    """检查 pptx 结构：有效性、页数、slide→layout→master 继承、占位符、文本、溢出提示。"""
    out = {
        "path": path, "valid": False, "error": None,
        "slide_count": 0, "slides": [],
        "masters": [], "layouts": [],
        "slide_layout_map": {}, "layout_master_map": {},
        "placeholders": {}, "overflow_hints": [], "content_texts": {},
    }
    if not path or not os.path.isfile(path):
        out["error"] = "pptx 不存在"
        return out
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        out["error"] = "zip 解析失败: %s" % e
        return out
    with zf:
        names = set(zf.namelist())
        if "ppt/presentation.xml" not in names or "[Content_Types].xml" not in names:
            out["error"] = "缺少 ppt/presentation.xml 或 [Content_Types].xml"
            return out
        out["valid"] = True

        slide_paths = sorted(
            (n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
            key=lambda n: int(re.search(r"\d+", n).group()),
        )
        out["slide_count"] = len(slide_paths)
        master_paths = sorted(n for n in names
                              if re.match(r"^ppt/slideMasters/slideMaster\d+\.xml$", n))
        layout_paths = sorted(n for n in names
                              if re.match(r"^ppt/slideLayouts/slideLayout\d+\.xml$", n))
        out["masters"] = [os.path.basename(p) for p in master_paths]
        out["layouts"] = [os.path.basename(p) for p in layout_paths]

        # layout -> master
        for lp in layout_paths:
            base = os.path.dirname(lp)
            rels_path = os.path.join(base, "_rels",
                                     os.path.basename(lp) + ".rels").replace(os.sep, "/")
            rels = _rels_map(zf, rels_path)
            master = None
            for rid, rel in rels.items():
                if rel["type"] == REL_MASTER:
                    master = _resolve_target(os.path.dirname(lp), rel["target"])
                    break
            out["layout_master_map"][os.path.basename(lp)] = master
            if master:
                xml = zf.read(lp)
                out["placeholders"][os.path.basename(lp)] = _placeholder_types(xml)

        # slide -> layout + 文本 + 溢出启发式
        for sp in slide_paths:
            idx = int(re.search(r"\d+", sp).group())
            base = os.path.dirname(sp)
            rels_path = os.path.join(base, "_rels",
                                     os.path.basename(sp) + ".rels").replace(os.sep, "/")
            rels = _rels_map(zf, rels_path)
            layout = None
            images = []
            for rid, rel in rels.items():
                if rel["type"] == REL_LAYOUT:
                    layout = _resolve_target(os.path.dirname(sp), rel["target"])
                elif rel["type"] == REL_IMAGE:
                    images.append(_resolve_target(os.path.dirname(sp), rel["target"]))
            layout_name = os.path.basename(layout) if layout else None
            xml = zf.read(sp)
            out["slide_layout_map"][str(idx)] = layout_name
            out["content_texts"][str(idx)] = _extract_text(xml)
            out["slides"].append({
                "index": idx, "layout": layout_name, "image_count": len(images),
                "placeholders": _placeholder_types(xml),
            })
            # 溢出启发式：遍历 text frame（p:sp/txBody）的尺寸与字号
            try:
                root = ET.fromstring(xml)
                for sp_el in root.iter(_q("sp")):
                    tx = sp_el.find(_q("txBody"))
                    if tx is None:
                        continue
                    xfrm = sp_el.find(".//" + _aq("xfrm"))
                    if xfrm is None:
                        continue
                    off = xfrm.find(_aq("off")) or ET.Element("off")
                    ext = xfrm.find(_aq("ext")) or ET.Element("ext")
                    w = int(float(ext.get("cx", 0) or 0))
                    h = int(float(ext.get("cy", 0) or 0))
                    text = " ".join((t.text or "") for t in tx.iter(_aq("t")))
                    if not text.strip() or w <= 0 or h <= 0:
                        continue
                    # 取该文本框最大字号
                    sizes = [float(sz) for sz in (r.get("sz") or 0
                             for p in tx.iter(_aq("p"))
                             for r in p.findall(_aq("r")))
                             if sz]
                    size = max(sizes) if sizes else 18.0
                    flag, ratio = estimate_overflow(text, w, h, size)
                    if flag:
                        out["overflow_hints"].append({
                            "slide": idx, "ratio": ratio, "font_size": size,
                            "chars": len(text),
                        })
            except (ET.ParseError, ValueError, TypeError):
                pass
    return out


# --------------------------------------------------------------------------- #
# 结果字段骨架与归一化
# --------------------------------------------------------------------------- #
def normalize_result_obj(obj) -> dict:
    if isinstance(obj, dict):
        return obj
    return {}
