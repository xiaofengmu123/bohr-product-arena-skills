#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — academic-slides-robust 的共享实现（纯 Python 标准库）。

设计原则（故障隔离式鲁棒性）：
1. 任何函数都不因异常而中断调用方：IO/解析函数返回 (value, error) 二元组，
   结构检查函数返回含 error 字段的 dict，绝不 raise。
2. 文本读取按多编码顺序自愈（utf-8-sig → utf-8 → gb18030 → big5 → latin-1），
   超限文件只读前 N 字节并打 truncated 标记。
3. 所有写盘走「临时文件 + 原子替换」，写失败返回错误码，由调用方降级。
4. 本模块可被 main.py 与 selftest.py 直接 import，也可独立运行自检。
"""
from __future__ import annotations

import difflib
import json
import os
import re
import time
import zipfile
from xml.etree import ElementTree as ET

DEFAULT_TEXT_CAP = 2 * 1024 * 1024          # 2MB：单文本文件读取上限
DEFAULT_JSON_CAP = 4 * 1024 * 1024          # 4MB：JSON 文件读取上限
ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1")

MATERIAL_KINDS = {
    "pdf": ["pdf"], "pptx": ["pptx", "ppt", "potx"], "image": ["png", "jpg", "jpeg", "gif", "svg", "tif", "tiff", "emf", "wmf"],
    "word": ["docx", "doc"], "sheet": ["xlsx", "xls", "csv"], "text": ["txt", "md", "tex", "bib"],
}

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    """当前 UTC 时间，ISO 8601 秒级（确定性强、便于去重）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _local(tag: str) -> str:
    """去掉 XML 命名空间前缀，返回本地标签名。"""
    return tag.rsplit("}", 1)[1] if "}" in tag else tag


def safe_file_size(path: str, cap: int = DEFAULT_TEXT_CAP) -> tuple:
    """返回 (size_bytes, error)。路径不存在或读取失败时 size 为 None。"""
    try:
        return os.path.getsize(path), None
    except OSError as exc:
        return None, "stat_failed: %s" % exc


def read_text_robust(path: str, cap: int = DEFAULT_TEXT_CAP) -> tuple:
    """多编码自愈读取文本，返回 (text, error)。超限只读前 cap 字节并标记。

    返回的 text 永不为 None；失败时返回空串 + 错误说明。
    """
    size, err = safe_file_size(path)
    if err:
        return "", err
    if size is not None and size > cap:
        truncated = True
    else:
        truncated = False
    raw = None
    try:
        with open(path, "rb") as fh:
            raw = fh.read(cap if truncated else -1)
    except OSError as exc:
        return "", "read_failed: %s" % exc
    last_err = None
    for enc in ENCODINGS:
        try:
            text = raw.decode(enc)
            if truncated:
                text = text + "\n[TRUNCATED: file larger than %d bytes]" % cap
            return text, None
        except (UnicodeDecodeError, LookupError) as exc:
            last_err = "decode_%s: %s" % (enc, exc)
    # 全部编码失败：用 replace 兜底，保证不中断。
    text = raw.decode("latin-1", errors="replace")
    if truncated:
        text = text + "\n[TRUNCATED: file larger than %d bytes]" % cap
    return text, "fallback_replace (%s)" % (last_err or "unknown")


def _rebalance(text: str):
    """括号配平修复：补齐缺失的闭括号/闭方括号，去掉尾部多余逗号。

    无法可靠修复时返回 None。字符串内的大括号不做计数。
    """
    stack = []
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch in "{[":
                stack.append(ch)
            elif ch == "}":
                if stack and stack[-1] == "{":
                    stack.pop()
                else:
                    return None
            elif ch == "]":
                if stack and stack[-1] == "[":
                    stack.pop()
                else:
                    return None
    if not stack:
        return text
    closers = "".join("}" if c == "{" else "]" for c in reversed(stack))
    s = text.rstrip()
    while s.endswith(",") or s.endswith(":"):
        s = s.rstrip()[:-1].rstrip()
    return s + closers


def _salvage_json(text: str) -> tuple:
    """尝试从坏 JSON 文本中抢救可解析对象。返回 (obj, error)。

    error=None 表示原始文本即合法；修复成功时 error 为修复说明（obj 仍可用）。
    """
    try:
        return json.loads(text), None
    except Exception:
        pass
    # 抢救 1：括号配平修复（补缺失闭括号、去尾部逗号）。
    repaired = _rebalance(text)
    if repaired is not None:
        try:
            return json.loads(repaired), "json_repaired"
        except Exception:
            pass
    # 抢救 2：在最后一个 '}' 或 ']' 处截断重试。
    for closer in ("}", "]"):
        idx = text.rfind(closer)
        if idx > 0:
            try:
                return json.loads(text[: idx + 1]), "json_truncated_repaired"
            except Exception:
                continue
    return None, "unparseable_json"


def read_json_robust(path: str, cap: int = DEFAULT_JSON_CAP) -> tuple:
    """读取 JSON，坏 JSON 尽力抢救。返回 (obj, error)。

    obj 可为 None；error 为空/None 表示干净解析，非空且 obj 有效时表示「已修复」。
    """
    text, err = read_text_robust(path, cap)
    if err:
        return None, err
    obj, err2 = _salvage_json(text)
    if err2 and not err:
        err = err2
    return obj, err


def write_text(path: str, text: str) -> str:
    """写文本文件（临时文件 + 原子替换）。返回错误串，成功返回空串。"""
    tmp = path + ".tmp"
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
        return ""
    except OSError as exc:
        return "write_failed: %s" % exc


def write_json(path: str, obj) -> str:
    """把对象写成紧凑 JSON 文件。返回错误串，成功返回空串。"""
    try:
        text = json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True)
    except (TypeError, ValueError) as exc:
        # 遇到不可序列化对象：降级为 repr，仍尽力落盘。
        text = json.dumps({"serialization_error": repr(exc), "raw_repr": repr(obj)},
                          ensure_ascii=False, indent=1)
    return write_text(path, text + "\n")


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def _kind_for(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    for kind, exts in MATERIAL_KINDS.items():
        if ext in exts:
            return kind
    return "other"


def discover_input(input_dir: str) -> dict:
    """扫描输入目录，识别 case.json / task.md / 材料文件。返回结构 dict。

    不假设固定文件名：按扩展名 + 文件名关键字识别；超大/无法读取的文件
    仍记录到 materials（带 size 与 error），不中断扫描。
    """
    inv = {"case_json": None, "task_md": None, "materials": [], "errors": []}
    if not os.path.isdir(input_dir):
        inv["errors"].append({"code": "input_dir_missing", "detail": input_dir})
        return inv
    try:
        entries = []
        for root, _dirs, files in os.walk(input_dir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, input_dir).replace("\\", "/")
                entries.append((rel, full))
    except OSError as exc:
        inv["errors"].append({"code": "walk_failed", "detail": str(exc)})
        return inv

    for rel, full in sorted(entries):
        base = os.path.basename(rel)
        low = base.lower()
        size, serr = safe_file_size(full)
        item = {"rel": rel, "path": full, "size_bytes": size}
        if serr:
            item["error"] = serr
        if low == "case.json" or (low.endswith(".json") and "case" in low and not inv.get("case_json")):
            inv["case_json"] = full
            continue
        if low == "task.md" or (low.endswith(".md") and "task" in low and not inv.get("task_md")):
            inv["task_md"] = full
            continue
        if low in ("case.json", "task.md"):
            continue
        item["kind"] = _kind_for(base)
        inv["materials"].append(item)
    return inv


def read_case_json(path: str) -> dict:
    """读取 case.json，返回 {obj, error, contract}；任何异常都不抛。"""
    obj, err = read_json_robust(path)
    if not isinstance(obj, dict):
        obj = None
        if not err:
            err = "not_a_json_object"
    contract = obj.get("output_contract") if isinstance(obj, dict) and isinstance(obj.get("output_contract"), dict) else {}
    return {"obj": obj, "error": err, "contract": contract}


def extract_case_id(case_obj: dict, task_md_path=None) -> str:
    """从 case.json 或 task.md 提取 case_id，找不到返回 unknown_case。"""
    if isinstance(case_obj, dict):
        for key in ("case_id", "id", "armiId"):
            if case_obj.get(key):
                return str(case_obj[key])
    if task_md_path:
        text, _ = read_text_robust(task_md_path)
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


# --------------------------------------------------------------------------- #
# 证据定位
# --------------------------------------------------------------------------- #
def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def locate_quote(haystack: str, needle: str, source: str) -> dict:
    """在文本中定位一条逐字 quote，返回 evidence 级定位结果。

    返回 {locator, quote, verbatim, confidence, matcher, score, error}。
    匹配分级：exact（归一化全等）> substring（原文子串）> fuzzy（difflib 近似）。
    """
    needle = (needle or "").strip()
    haystack = haystack or ""
    if not needle:
        return {"locator": {"source": source, "page": None, "line_start": None, "line_end": None},
                "quote": "", "verbatim": False, "confidence": 0.0,
                "matcher": "empty_needle", "score": 0.0, "error": "empty_needle"}
    lines = haystack.splitlines()
    norm_needle = _normalize(needle)

    # 1) exact：逐行归一化后全等。
    for idx, line in enumerate(lines, 1):
        if _normalize(line) == norm_needle:
            return _mk_locator(source, needle, True, "exact", 1.0, idx, idx, None)

    # 2) substring：原文中出现该串（含跨行拼接后的情况）。
    flat = " ".join(lines)
    pos = haystack.find(needle)
    if pos < 0:
        pos = flat.find(needle)
    if pos >= 0:
        before = haystack[:pos]
        start = before.count("\n") + 1
        end = (before + needle).count("\n") + 1
        return _mk_locator(source, needle, True, "substring", 0.9, start, end, None)

    # 3) fuzzy：用归一化后每行与 needle 做相似度，取最高者。
    best_score, best_idx = 0.0, None
    for idx, line in enumerate(lines, 1):
        if not line.strip():
            continue
        ratio = difflib.SequenceMatcher(None, norm_needle, _normalize(line)).ratio()
        if ratio > best_score:
            best_score, best_idx = ratio, idx
    if best_idx is not None and best_score >= 0.6:
        return _mk_locator(source, needle, False, "fuzzy", round(best_score, 3),
                           best_idx, best_idx, "fuzzy_match_ratio=%.3f" % best_score)

    return _mk_locator(source, needle, False, "not_found", 0.0, None, None, "quote_not_found")


def _mk_locator(source, quote, verbatim, matcher, score, start, end, error):
    return {"locator": {"source": source, "page": None, "line_start": start, "line_end": end},
            "quote": quote, "verbatim": verbatim, "confidence": score,
            "matcher": matcher, "score": score, "error": error}


def locate_in_texts(extracted_dir: str, claim: dict) -> dict:
    """在提取文本目录中定位一条 claim 的 quote。找不到返回 not_found 证据。"""
    quote = (claim.get("quote") or "").strip()
    source_hint = claim.get("source_hint") or ""
    candidates = []
    if os.path.isdir(extracted_dir):
        try:
            for fn in sorted(os.listdir(extracted_dir)):
                if fn.lower().endswith((".txt", ".md", ".json")):
                    candidates.append(os.path.join(extracted_dir, fn))
        except OSError:
            pass
    if source_hint:
        hinted = [c for c in candidates if os.path.basename(c).lower().find(source_hint.lower()) >= 0]
        if hinted:
            candidates = hinted

    best = None
    for path in candidates:
        text, _ = read_text_robust(path)
        res = locate_quote(text, quote, os.path.basename(path))
        if res["matcher"] in ("exact", "substring"):
            return res
        if res["matcher"] == "fuzzy" and (best is None or res["score"] > best["score"]):
            best = res
    if best is not None:
        return best
    return _mk_locator(source_hint or "unknown", quote, False, "not_found", 0.0,
                       None, None, "quote_not_found")


# --------------------------------------------------------------------------- #
# 文件魔数与结构检查
# --------------------------------------------------------------------------- #
def _head_bytes(path: str, n: int = 16) -> tuple:
    try:
        with open(path, "rb") as fh:
            return fh.read(n), None
    except OSError as exc:
        return b"", "read_failed: %s" % exc


def is_pptx(path: str) -> dict:
    """pptx 实为 ZIP，且含 ppt/presentation.xml。返回 {ok, error}。"""
    if not path or not os.path.isfile(path):
        return {"ok": False, "error": "missing_file"}
    head, err = _head_bytes(path, 4)
    if err or head[:2] != b"PK":
        return {"ok": False, "error": err or "not_zip_magic"}
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if any(n.endswith("ppt/presentation.xml") for n in names):
                return {"ok": True, "error": None}
            return {"ok": False, "error": "zip_without_presentation_xml"}
    except (zipfile.BadZipFile, OSError) as exc:
        return {"ok": False, "error": "bad_zip: %s" % exc}


def is_pdf(path: str) -> dict:
    head, err = _head_bytes(path, 5)
    if err:
        return {"ok": False, "error": err}
    return {"ok": head.startswith(b"%PDF-"), "error": None if head.startswith(b"%PDF-") else "not_pdf_magic"}


def is_png(path: str) -> dict:
    head, err = _head_bytes(path, 8)
    if err:
        return {"ok": False, "error": err}
    return {"ok": head.startswith(b"\x89PNG\r\n\x1a\n"), "error": None}


def check_magic(path: str, kind: str) -> dict:
    if kind == "pptx":
        return is_pptx(path)
    if kind == "pdf":
        return is_pdf(path)
    if kind == "png":
        return is_png(path)
    return {"ok": False, "error": "unknown_kind:%s" % kind}


def pptx_structure(pptx_path: str) -> dict:
    """解析 pptx 的母版/版式/幻灯片继承关系与占位符，供可复核检查。

    只读 ZIP 内 XML，不改动文件；解析失败返回含 error 的 dict。
    """
    result = {"path": pptx_path, "ok": False, "error": None, "slide_count": 0,
              "slide_size": None, "masters": [], "layouts": [], "slides": []}
    check = is_pptx(pptx_path)
    if not check["ok"]:
        result["error"] = check["error"]
        return result
    try:
        with zipfile.ZipFile(pptx_path) as zf:
            names = set(zf.namelist())

            def read_xml(name):
                return zf.read(name).decode("utf-8", errors="replace")

            def rel_target(rels_xml, reltype_suffix):
                """从 rels XML 中按关系类型后缀找 target。"""
                try:
                    root = ET.fromstring(rels_xml)
                except ET.ParseError:
                    return None
                for rel in root:
                    if rel.tag.endswith("Relationship"):
                        t = rel.get("Type") or ""
                        if t.endswith(reltype_suffix):
                            return rel.get("Target")
                return None

            # 幻灯片尺寸
            if "ppt/presentation.xml" in names:
                try:
                    root = ET.fromstring(read_xml("ppt/presentation.xml"))
                    for el in root.iter():
                        if _local(el.tag) == "sldSz":
                            result["slide_size"] = {"cx": el.get("cx"), "cy": el.get("cy")}
                            break
                except ET.ParseError:
                    pass

            # 幻灯片编号列表
            slide_nums = []
            for n in names:
                m = re.match(r"ppt/slides/slide(\d+)\.xml$", n)
                if m:
                    slide_nums.append(int(m.group(1)))
            slide_nums.sort()
            result["slide_count"] = len(slide_nums)

            # 每个幻灯片的版式与母版继承
            for num in slide_nums:
                slide = "slide%d.xml" % num
                entry = {"slide": slide, "layout": None, "master": None,
                         "ph_in_slide": [], "ph_in_layout": []}
                slide_path = "ppt/slides/%s" % slide
                rels_path = "ppt/slides/_rels/%s.rels" % slide
                layout = None
                if rels_path in names:
                    layout = rel_target(read_xml(rels_path), "/slideLayout")
                if layout and not layout.startswith("ppt/"):
                    layout = "ppt/slideLayouts/" + os.path.basename(layout)
                entry["layout"] = layout
                if slide_path in names:
                    entry["ph_in_slide"] = _placeholder_types(read_xml(slide_path))
                if layout and layout in names:
                    entry["ph_in_layout"] = _placeholder_types(read_xml(layout))
                    layout_rels = layout.replace(".xml", "") + ".xml.rels"
                    layout_rels = layout_rels.replace("ppt/slideLayouts/", "ppt/slideLayouts/_rels/")
                    if layout_rels in names:
                        master = rel_target(read_xml(layout_rels), "/slideMaster")
                        if master:
                            entry["master"] = "ppt/slideMasters/" + os.path.basename(master)
                result["slides"].append(entry)

            result["masters"] = sorted(n for n in names if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n))
            result["layouts"] = sorted(n for n in names if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n))
            result["ok"] = True
    except (zipfile.BadZipFile, OSError, KeyError) as exc:
        result["error"] = "structure_parse_failed: %s" % exc
    return result


def _placeholder_types(xml_text: str) -> list:
    """从 slide/layout XML 提取占位符类型列表。"""
    types = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return types
    for el in root.iter():
        if _local(el.tag) == "ph":
            t = el.get("type")
            if t:
                types.append(t)
    return types


def estimate_overflow(text: str, box_cx_emu: int, box_cy_emu: int, font_pt: int,
                      line_spacing: float = 1.15) -> dict:
    """文本溢出启发式：按字号估单行字数与行数，比较文本框容量。

    这是可解释的工程近似，不替代真实渲染；边界需渲染核对（见 checklist）。
    """
    if not box_cx_emu or not box_cy_emu or not font_pt:
        return {"error": "missing_box_or_font", "overflow": None, "detail": ""}
    emu_per_char = font_pt * 12700 * 0.55          # 汉字约 0.55 em 宽，1pt=12700 EMU
    chars_per_line = max(1, int(box_cx_emu / emu_per_char))
    line_height = int(font_pt * 12700 * line_spacing)
    max_lines = max(1, int(box_cy_emu / line_height))
    # 分段计算所需行数（中英文混合按字符数粗略估计）
    need_lines = 0
    for para in (text or "").splitlines() or [""]:
        need_lines += max(1, -(-len(para) // chars_per_line))
    overflow = need_lines > max_lines
    detail = "need_lines=%d max_lines=%d chars_per_line=%d" % (need_lines, max_lines, chars_per_line)
    return {"error": None, "overflow": overflow, "need_lines": need_lines,
            "max_lines": max_lines, "detail": detail}


# --------------------------------------------------------------------------- #
# 独立自检（本模块被直接执行时）
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import tempfile
    tmp = tempfile.mkdtemp(prefix="core_impl_selftest_")
    ok = 0
    bad = 0
    # 空/坏输入
    if read_text_robust(os.path.join(tmp, "nope.txt"))[1] is None:
        ok += 1
    else:
        bad += 1
    if read_json_robust(os.path.join(tmp, "nope.json"))[1] is not None:
        ok += 1
    else:
        bad += 1
    # 坏 JSON 抢救
    p = os.path.join(tmp, "bad.json")
    write_text(p, '{"a": 1,')
    obj, err = read_json_robust(p)
    if isinstance(obj, dict):
        ok += 1
    else:
        bad += 1
    print("core_impl selftest: ok=%d bad=%d" % (ok, bad))
    sys.exit(1 if bad else 0)
