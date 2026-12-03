#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — academic-slides-timed-budget 的共享实现（纯 Python 标准库）。

设计原则：所有函数对坏输入“不抛异常”，返回 (result, error) 或降级值，
保证编排器在任何输入、任何写盘失败下都能落盘一份合法结果。
仅做确定性工作：稳健 IO、输入发现、证据逐字定位、pptx 结构检查、
文本框溢出启发式、预览件魔数检查。视觉/学术判断留给 Agent 与人工核。
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import zipfile
from datetime import datetime, timezone

MAX_SINGLE_FILE = 2 * 1024 * 1024  # 2MB：超限跳过并记录，避免拖垮运行时

PDF_EXT = {".pdf"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".tif", ".tiff"}
OFFICE_EXT = {".pptx", ".ppt", ".potx", ".docx", ".xlsx"}
TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".xml", ".rst"}
FIG_EXT = IMG_EXT | PDF_EXT


def now_iso() -> str:
    """UTC ISO8601 时间戳，用于 change_log / runtime 记录。"""
    return datetime.now(timezone.utc).isoformat()


def read_text_robust(path):
    """按 utf-8-sig -> utf-8 -> latin-1 顺序容错读取，返回 (text|None, error)。"""
    if not path or not os.path.exists(path):
        return None, "missing:%s" % str(path)
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, str(e)
    if size > MAX_SINGLE_FILE:
        return None, "oversize:%d" % size
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except UnicodeDecodeError:
            continue
        except OSError as e:
            return None, str(e)
    return None, "decode_failed"


def read_json_robust(path):
    """容错读取 JSON（BOM / 坏 JSON / 截断均降级），返回 (obj|None, error)。"""
    text, err = read_text_robust(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        # 截断到最后一个合法值，尽力恢复前半部分（只对字典有效）。
        for cut in range(len(text), 0, -1):
            chunk = text[:cut]
            if chunk.count("{") <= chunk.count("}"):
                try:
                    obj = json.loads(chunk)
                    if isinstance(obj, dict):
                        return obj, "truncated_json:%s" % e
                except json.JSONDecodeError:
                    continue
        return None, "bad_json:%s" % e


def write_json(path, obj):
    """原子写 JSON：先写临时文件再 os.replace，失败不破坏旧文件。返回 (ok, error)。"""
    d = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True, None
    except OSError as e:
        return False, str(e)


def discover_input(input_dir):
    """扫描输入目录，识别 case.json / task.md / 材料 / 模板，不假设固定文件名。"""
    inv = {
        "root": os.path.abspath(input_dir),
        "case_json": None, "task_md": None, "template": None,
        "materials": [], "exists": os.path.isdir(input_dir),
    }
    if not inv["exists"]:
        return inv
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            base = fn.lower()
            rel = os.path.relpath(full, input_dir)
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            ext = os.path.splitext(base)[1]
            if base == "case.json":
                inv["case_json"] = full
                continue
            if base in ("task.md", "task.txt") or (base == "readme.md" and inv["task_md"] is None):
                inv["task_md"] = full
                continue
            kind = "unknown"
            if ext in PDF_EXT:
                kind = "pdf"
            elif ext in IMG_EXT:
                kind = "image"
            elif ext in OFFICE_EXT:
                kind = "office"
            elif ext in TEXT_EXT:
                kind = "text"
            is_tpl = ("template" in base or "母版" in base) and ext in OFFICE_EXT
            if is_tpl and inv["template"] is None:
                inv["template"] = full
            inv["materials"].append({
                "rel": rel, "path": full, "kind": kind,
                "ext": ext, "size_bytes": size,
            })
    return inv


def find_quote(text, needle, fuzzy=True):
    """在文本中定位 needle，返回 (locator|None, error)。

    locator 含 {line_start,line_end,char_start,char_end}；找不到时返回 not_found，
    由调用方写入 pending_human，绝不编造逐字片段。
    """
    if not text or not needle:
        return None, "empty_input"
    needle = needle.strip()
    idx = text.find(needle)
    matched = needle
    if idx < 0 and fuzzy:
        norm_text = re.sub(r"\s+", " ", text)
        norm_needle = re.sub(r"\s+", " ", needle)
        idx = norm_text.find(norm_needle)
        matched = norm_needle
    if idx < 0:
        return None, "not_found"
    prefix = text[:idx]
    line_start = prefix.count("\n") + 1
    line_end = line_start + matched.count("\n")
    return {
        "line_start": line_start, "line_end": line_end,
        "char_start": idx, "char_end": idx + len(matched),
    }, None


def _safe_read_zip_entry(zf, name):
    try:
        return zf.read(name).decode("utf-8", "replace"), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def pptx_structure_check(path):
    """检查 pptx 是否为合法 zip，并提取母版/版式/幻灯片数与继承关系。

    返回 (report, error)。report.integrity 供 result.json 的 render_record 复用，
    继承关系（slide_layout_map）证明“母版/版式被真实套用”而非整段粘进默认模板。
    """
    report = {
        "path": path, "is_zip": False, "presentation_xml": False,
        "slide_count": None, "slide_masters": [], "slide_layouts": [],
        "slide_layout_map": {}, "warnings": [],
    }
    if not path or not os.path.exists(path):
        return report, "missing:%s" % str(path)
    if not zipfile.is_zipfile(path):
        return report, "not_zip"
    report["is_zip"] = True
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            report["presentation_xml"] = "ppt/presentation.xml" in names
            slides = sorted(n for n in names if re.fullmatch(r"ppt/slides/slide[0-9]+\.xml", n))
            report["slide_count"] = len(slides)
            report["slide_masters"] = sorted(
                n for n in names if re.fullmatch(r"ppt/slideMasters/slideMaster[0-9]+\.xml", n))
            report["slide_layouts"] = sorted(
                n for n in names if re.fullmatch(r"ppt/slideLayouts/slideLayout[0-9]+\.xml", n))
            for s in slides:
                xml, _ = _safe_read_zip_entry(zf, s)
                if not xml:
                    report["slide_layout_map"][s] = None
                    report["warnings"].append("unreadable:%s" % s)
                    continue
                m = re.search(r'<p:sldLayout[^>]*r:id="(rId[0-9]+)"', xml)
                report["slide_layout_map"][s] = m.group(1) if m else None
    except Exception as e:  # noqa: BLE001
        return report, "zip_error:%s" % e
    return report, None


def magic_check(path):
    """检查预览件魔数，返回 (kind|None, ok, detail)。"""
    if not path or not os.path.exists(path):
        return None, False, "missing"
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError as e:
        return None, False, str(e)
    if head.startswith(b"%PDF-"):
        return "pdf", True, "pdf-magic-ok"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", True, "png-magic-ok"
    if head.startswith(b"PK\x03\x04"):
        return "zip", True, "zip-magic-ok"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg", True, "jpg-magic-ok"
    stripped = head.lstrip()
    if stripped[:1] == b"<" and b"svg" in stripped.lower():
        return "svg", True, "svg-magic-ok"
    return None, False, "unknown-magic"


def overflow_heuristic(text, chars_per_line, box_lines, min_font_pt=12.0):
    """基于字符数估算文本框溢出，返回 (report, error)。

    仅作确定性启发式，不替代渲染核对：视觉/字号正确性写进 checklist 的人工边界。
    """
    if text is None:
        return None, "empty_text"
    cpl = max(1, int(chars_per_line))
    lines = max(1, int(box_lines))
    est = 0
    for para in text.split("\n"):
        est += max(1, math.ceil(len(para) / cpl))
    overflow = est > lines
    return {
        "overflow": overflow, "est_lines": est, "box_lines": lines,
        "chars_per_line": cpl, "min_font_pt": min_font_pt,
        "advice": ("建议拆分或重排；字号不得低于 %.0fpt" % min_font_pt) if overflow else "ok",
    }, None


def fmt_bytes(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return ("%.1f%s" % (n, unit)) if unit != "B" else ("%d%s" % (n, unit))
        n /= 1024
    return "?"
