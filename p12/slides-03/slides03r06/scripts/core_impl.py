#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — academic-slides-ir 的共享实现（纯 Python 标准库）。

职责：
  * 稳健 IO：utf-8-sig 优先、BOM/坏编码/坏 JSON 容错、原子写盘；
  * 输入发现：扫描 /input 下的 case.json / task.md / materials / 模板候选；
  * 证据定位：在提取文本中按原文片段定位 line_start/line_end；
  * pptx 结构检查：zip + ElementTree 解析母版/版式/占位符继承关系；
  * 文本框溢出启发式（EMU 估算，仅作自动初筛，视觉由人工核）；
  * PDF/PNG 魔数检查。

所有函数不依赖第三方包，不抛未捕获异常。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}

# 常见文本文件大小上限（超出则跳过，避免误读大二进制）。
TEXT_SIZE_LIMIT = 2 * 1024 * 1024
# 逐字定位时把空白归一化后匹配的最小片段长度（字符）。
MIN_QUOTE_LEN = 4
# 文本框溢出启发式的阈值：估算高度超过容器高度该比例即标记。
OVERFLOW_RATIO = 0.95
# 中文字符按约 1 个全角宽估算，这里用字符宽度系数。
CJK_WIDTH = 1.0
ASCII_WIDTH = 0.55


def now_iso() -> str:
    """带时区的 ISO 时间戳（本地时区，保证 change_log 可排序）。"""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _decode(data: bytes) -> str:
    """按 utf-8-sig → utf-8 → gbk → latin-1 顺序尝试解码，永不抛异常。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", errors="replace")


def read_text_robust(path: str):
    """返回 (text, error)。BOM、坏编码均降级；二进制/超大文件跳过。"""
    try:
        size = os.path.getsize(path)
        if size > TEXT_SIZE_LIMIT:
            return None, "size_exceeds_2MB"
        with open(path, "rb") as fh:
            raw = fh.read()
        if b"\x00" in raw[:4096]:
            return None, "binary_content"
        return _decode(raw), None
    except OSError as exc:
        return None, str(exc)


def read_json_robust(path: str):
    """返回 (obj, error)。坏 JSON 返回 (None, err)，不抛异常。"""
    text, err = read_text_robust(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:
        return None, "bad_json: %s" % exc


def write_text(path: str, text: str) -> None:
    """原子写文本：先写临时文件再替换，避免写一半损坏。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: str, obj) -> None:
    """原子写 JSON（ensure_ascii=False，2 空格缩进，可读可复核）。"""
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def normalize_ws(text: str) -> str:
    """把任意空白序列归一为单个空格，用于逐字定位的容错匹配。"""
    return re.sub(r"\s+", " ", text or "").strip()


def locate_quote(haystack: str, quote: str):
    """在 haystack 中定位 quote 的 line_start/line_end（1 基行号）。

    返回 dict 或 None。匹配策略：先原样子串匹配；失败则空白归一后匹配；
    失败则按前 24 字符做宽松前缀匹配。绝不返回“无中生有”的定位。
    """
    if not haystack or not quote:
        return None
    q = quote.strip()
    if not q or len(normalize_ws(q)) < MIN_QUOTE_LEN:
        return None
    lines = haystack.splitlines() or [haystack]

    def _loc(sub: str, norm: bool) -> "dict | None":
        if norm:
            target = normalize_ws(q)
            for i, ln in enumerate(lines):
                start = 0
                while True:
                    pos = normalize_ws(ln).find(target, start)
                    if pos < 0:
                        break
                    # 归一化改变了索引，只取行级定位（跨行片段另用前缀策略）。
                    return {"line_start": i + 1, "line_end": i + 1}
            return None
        for i, ln in enumerate(lines):
            if sub in ln:
                return {"line_start": i + 1, "line_end": i + 1}
        return None

    hit = _loc(q, False)
    if hit:
        return hit
    hit = _loc(q, True)
    if hit:
        return hit
    prefix = normalize_ws(q)[:24]
    if len(prefix) >= 8:
        for i, ln in enumerate(lines):
            if normalize_ws(ln).startswith(prefix):
                return {"line_start": i + 1, "line_end": i + 1}
    return None


def discover_input(input_dir: str) -> dict:
    """扫描输入目录，返回 {case_json, task_md, materials[], templates[]}。"""
    inv = {"case_json": None, "task_md": None, "materials": [], "templates": []}
    if not os.path.isdir(input_dir):
        return inv
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            low = name.lower()
            try:
                size = os.path.getsize(full)
            except OSError:
                size = None
            if low == "case.json" and inv["case_json"] is None:
                inv["case_json"] = full
            elif low in ("task.md", "task.txt") and inv["task_md"] is None:
                inv["task_md"] = full
            elif low.endswith((".pptx", ".potx", ".ppt")):
                inv["templates"].append({"rel": rel, "path": full,
                                         "kind": "template", "size_bytes": size})
            else:
                kind = "data"
                if low.endswith((".pdf", ".png", ".jpg", ".jpeg", ".svg", ".gif", ".tif", ".tiff")):
                    kind = "figure" if not low.endswith(".pdf") else "pdf"
                elif low.endswith((".txt", ".md", ".json", ".csv", ".tex", ".docx")):
                    kind = "text"
                inv["materials"].append({"rel": rel, "path": full,
                                         "kind": kind, "size_bytes": size})
    return inv


def find_case_id(input_dir: str, inv: dict) -> str:
    """优先取 case.json 的 case_id/id/armiId，其次扫 task.md 的 challenge_id。"""
    if inv.get("case_json"):
        obj, _ = read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            for k in ("case_id", "id", "armiId"):
                if obj.get(k):
                    return str(obj[k])
    if inv.get("task_md"):
        text, _ = read_text_robust(inv["task_md"])
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


def read_output_contract(inv: dict) -> dict:
    """读 case.json 的 output_contract；无则返回 {}。"""
    if inv.get("case_json"):
        obj, _ = read_json_robust(inv["case_json"])
        if isinstance(obj, dict) and isinstance(obj.get("output_contract"), dict):
            return obj["output_contract"]
    return {}


# --------------------------------------------------------------------------- #
# pptx 结构检查
# --------------------------------------------------------------------------- #
def magic_check(path: str, kind: str) -> dict:
    """检查 PDF/PNG 魔数。kind ∈ {pdf, png}。返回 {ok, detail}。"""
    if not path or not os.path.isfile(path):
        return {"ok": False, "detail": "missing_file"}
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError as exc:
        return {"ok": False, "detail": str(exc)}
    if kind == "pdf":
        ok = head.startswith(b"%PDF-")
        return {"ok": ok, "detail": "pdf_magic" if ok else "bad_pdf_magic"}
    if kind == "png":
        ok = head.startswith(b"\x89PNG\r\n\x1a\n")
        return {"ok": ok, "detail": "png_magic" if ok else "bad_png_magic"}
    return {"ok": False, "detail": "unknown_kind"}


def pptx_inspect(path: str) -> dict:
    """解析 pptx zip，返回母版/版式/占位符/页面映射结构信息。

    不依赖 PowerPoint；用 zipfile + ElementTree。失败时返回 {ok:False,error}。
    """
    out = {"ok": False, "slides": [], "slide_layout_map": [],
           "masters": [], "layouts": [], "theme": None, "errors": []}
    if not path or not os.path.isfile(path):
        out["errors"].append("missing_file")
        return out
    if magic_check(path, "pdf")["ok"]:
        out["errors"].append("not_pptx_pdf_magic")
        return out
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        out["errors"].append("bad_zip: %s" % exc)
        return out
    names = zf.namelist()

    def _local(tag):
        return tag.split("}")[-1]

    def _parse_placeholders(root) -> list:
        phs = []
        for ph in root.iter():
            if _local(ph.tag) == "ph":
                phs.append({"type": ph.get("type"), "idx": ph.get("idx"),
                            "sz": ph.get("sz"), "orient": ph.get("orient")})
        return phs

    layouts = {}
    for n in names:
        if re.match(r"^ppt/slideLayouts/slideLayout\d+\.xml$", n):
            try:
                root = ET.fromstring(zf.read(n))
                layouts[n] = {"name": None, "placeholders": _parse_placeholders(root)}
                for cxml in root.iter():
                    if _local(cxml.tag) == "cSld" and cxml.get("name"):
                        layouts[n]["name"] = cxml.get("name")
            except ET.ParseError as exc:
                out["errors"].append("parse_layout: %s" % n)
    masters = []
    for n in names:
        if re.match(r"^ppt/slideMasters/slideMaster\d+\.xml$", n):
            masters.append(n)
    # 主题字体/颜色（若存在）。
    theme = None
    for n in names:
        if n.startswith("ppt/theme/") and n.endswith(".xml"):
            theme = n
            break
    # 幻灯片 → 版式关系。
    slide_rel = {}
    for n in names:
        if re.match(r"^ppt/slides/_rels/slide\d+\.xml\.rels$", n):
            try:
                root = ET.fromstring(zf.read(n))
                slide_num = re.search(r"slide(\d+)", n).group(1)
                for rel in root:
                    tgt = rel.get("Target")
                    if tgt and "slideLayout" in tgt:
                        slide_rel[slide_num] = tgt.replace("../", "ppt/")
            except ET.ParseError:
                pass
    # 每页文本量与占位符。
    for n in names:
        m = re.match(r"^ppt/slides/slide(\d+)\.xml$", n)
        if not m:
            continue
        num = int(m.group(1))
        slide = {"index": num - 1, "slide_num": num, "layout": None,
                 "text_chars": 0, "shapes": []}
        try:
            root = ET.fromstring(zf.read(n))
        except ET.ParseError as exc:
            out["errors"].append("parse_slide_%s" % num)
            continue
        layout_key = slide_rel.get(str(num))
        if layout_key:
            slide["layout"] = layouts.get(layout_key, {}).get("name")
            slide["layout_part"] = layout_key
        for sp in root.iter():
            if _local(sp.tag) != "sp":
                continue
            texts = [t.text or "" for t in sp.iter() if _local(t.tag) == "t"]
            text = "".join(texts)
            ext = sp.find(".//a:xfrm/a:ext", NS)
            dim = None
            if ext is not None:
                dim = {"cx": int(ext.get("cx", 0)), "cy": int(ext.get("cy", 0))}
            size = None
            rpr = sp.find(".//a:r/a:rPr", NS)
            if rpr is not None:
                size = rpr.get("sz")
            slide["shapes"].append({"text": text, "dim_emu": dim,
                                    "font_sz": int(size) if size else None,
                                    "ph": None})
            slide["text_chars"] += len(text)
        out["slides"].append(slide)
    out["slides"].sort(key=lambda s: s["index"])
    out["slide_layout_map"] = [
        {"page_index": s["index"], "layout": s.get("layout"),
         "layout_part": s.get("layout_part")} for s in out["slides"]]
    out["masters"] = masters
    out["layouts"] = list(layouts.keys())
    out["theme"] = theme
    out["ok"] = True
    zf.close()
    return out


def overflow_heuristic(slides: list) -> list:
    """基于文本长度与容器尺寸估算的溢出初筛（确定性启发式）。

    返回 [{page_index,shape_index,estimate_lines,font_sz,ratio,detail}]。
    只做自动初筛，视觉溢出仍需人工核对。
    """
    warnings = []
    for s in slides or []:
        for i, sp in enumerate(s.get("shapes", [])):
            text = sp.get("text") or ""
            if not text.strip():
                continue
            dim = sp.get("dim_emu")
            font_sz = sp.get("font_sz") or 18  # 缺字号按 18pt 保守估
            if not dim or dim["cy"] <= 0 or dim["cx"] <= 0:
                continue
            # 估算每行可容纳字符（pt → EMU 近似：1pt = 12700 EMU）。
            char_w = font_sz * 12700 * (CJK_WIDTH + ASCII_WIDTH) / 2
            chars_per_line = max(1, int(dim["cx"] / char_w))
            lines = 0
            for seg in text.split("\n"):
                lines += max(1, (len(seg) + chars_per_line - 1) // chars_per_line)
            line_h = font_sz * 1.25 * 12700
            est_h = lines * line_h
            ratio = est_h / dim["cy"]
            if ratio > OVERFLOW_RATIO:
                warnings.append({"page_index": s.get("index"),
                                 "shape_index": i,
                                 "estimate_lines": lines,
                                 "font_sz": font_sz,
                                 "ratio": round(ratio, 3),
                                 "detail": "estimated_text_overflows_container"})
    return warnings


def run_tool(cmd: list, timeout: int = 120) -> dict:
    """尽力运行外部工具（如 pdftotext），失败返回 {ok:False,error}。"""
    exe = shutil.which(cmd[0]) if cmd else None
    if not exe:
        return {"ok": False, "error": "not_found: %s" % (cmd[0] if cmd else "?")}
    try:
        proc = subprocess.run([exe] + cmd[1:], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
        return {"ok": proc.returncode == 0, "returncode": proc.returncode,
                "stdout": proc.stdout.decode("utf-8", "replace"),
                "stderr": proc.stderr.decode("utf-8", "replace")}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": str(exc)}


def status_from(obj: dict, fallback: str = "ok") -> str:
    """根据 errors/degradations/uncertainty/pending_human 推断诚实 status。"""
    if obj.get("errors"):
        return "failed"
    if obj.get("uncertainty") and not _has_presentable(obj):
        return "insufficient_evidence"
    if obj.get("uncertainty") or obj.get("pending_human") or obj.get("degradations"):
        return "partial"
    return fallback


def _has_presentable(obj: dict) -> bool:
    pres = obj.get("presentation") or {}
    return bool(pres.get("pptx_path") or pres.get("pdf_path") or pres.get("page_plan"))
