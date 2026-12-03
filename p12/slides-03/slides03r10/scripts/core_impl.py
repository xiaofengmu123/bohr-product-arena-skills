#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 确定性共享实现（纯 Python 标准库，无第三方依赖）。

本文件提供六组能力，全部可独立复用、可单独测试：
  1. 稳健 IO：坏编码 / 坏 JSON / 超限文件降级，原子写盘；
  2. 输入发现：不假设固定文件名，扫描 /input 识别材料、模板、图表；
  3. 证据定位：原文逐字 quote 定位（exact/normalized/fuzzy 三级，未命中绝不编造）；
  4. pptx 结构检查：用 zipfile+ElementTree 直接还原母版/版式/占位符继承与页内文本；
  5. 版式约束求解：文本几何拟合（字号阶梯 + 溢出预判）与图表等比缩放（contain/cover）；
  6. 文件魔数检查与 status 诚实推导。

设计取舍：本 Skill 以「版式约束求解与预演校验（fit-then-write）」为突破方向。
文本在写进 pptx 之前先用 §5 的求解器做几何预演——按字符宽表估算行数、行高，
返回 fits / chosen_pt / suggestion；宁可拆页或缩短结论，也不把正文压到不可读。
所有估算均为**确定性的启发式**，最终权威是 §6 魔数检查 + 渲染核对，
启发式的边界在 references/checklist.md 中明确标注为「自动可测的近似，人工复核渲染」。
"""
from __future__ import annotations

import json
import os
import re
import sys
import zipfile
from datetime import datetime, timezone
import xml.etree.ElementTree as ET

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
MAX_FILE_BYTES = 2_000_000
ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

# pptx 打包部件里用于结构还原的关系类型后缀（本地名匹配，避免硬编码完整 URI）
REL_LAYOUT = "relationships/slideLayout"
REL_MASTER = "relationships/slideMaster"
REL_SLIDE = "relationships/slide"

# Office Open XML 本地标签名（去掉命名空间前缀后匹配）
T_SLDID = "sldId"
T_TX = "t"            # <a:t> 文本运行
T_LATIN = "latin"     # <a:latin> 西文字体
T_EA = "ea"           # <a:ea> 东亚字体
T_CS = "cs"           # <a:cs> 复杂文种字体
T_MAJOR = "majorFont"
T_MINOR = "minorFont"

# 中文与全角标点按 1em 宽；半角字符按近似比例宽（见 _char_width_pt）。
CJK_RANGES = (
    (0x4E00, 0x9FFF),   # CJK 统一表意
    (0x3400, 0x4DBF),   # 扩展 A
    (0xF900, 0xFAFF),   # 兼容表意
    (0x3000, 0x303F),   # CJK 符号与标点
    (0xFF00, 0xFFEF),   # 全角形式
)
HALF_PUNCT = set(".,;:!?()[]{}'\"-")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# 1. 稳健 IO
# --------------------------------------------------------------------------- #
def read_text_robust(path: str, max_bytes: int = MAX_FILE_BYTES):
    """返回 (text, error)。按多种编码容错读取；超过大小上限跳过并说明。"""
    if not path or not os.path.isfile(path):
        return None, "文件不存在: %s" % (path or "<空路径>")
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, "无法读取文件大小: %s" % e
    if size > max_bytes:
        return None, "文件超限跳过 (%d > %d bytes): %s" % (size, max_bytes, path)
    raw = None
    last_err = None
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        return None, "读取失败: %s" % e
    for enc in ENCODINGS:
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError) as e:
            last_err = e
    return raw.decode("latin-1", errors="replace"), None


def read_json_robust(path: str):
    """返回 (obj, error)。obj 在失败时为 None，绝不抛出。"""
    if not path or not os.path.isfile(path):
        return None, "JSON 文件不存在: %s" % (path or "<空路径>")
    text, err = read_text_robust(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as e:
        return None, "坏 JSON: %s" % e


def atomic_write_bytes(path: str, data: bytes) -> None:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = __import__("tempfile").mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: str, obj, indent: int = 2) -> None:
    data = json.dumps(obj, ensure_ascii=False, indent=indent, default=str)
    atomic_write_bytes(path, data.encode("utf-8"))


def write_text(path: str, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def deep_merge(base: dict, patch: dict) -> dict:
    """递归合并：patch 中的字典合并进 base，标量/列表覆盖；base 不存在的键补齐。"""
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


# --------------------------------------------------------------------------- #
# 2. 输入发现
# --------------------------------------------------------------------------- #
_EXT_KIND = {
    ".pdf": "pdf", ".docx": "docx", ".pptx": "pptx", ".potx": "potx",
    ".md": "markdown", ".txt": "text", ".tex": "latex", ".csv": "csv",
    ".json": "json", ".xml": "xml", ".html": "html",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".svg": "image",
    ".gif": "image", ".webp": "image", ".tif": "image", ".tiff": "image",
    ".eps": "image",
}
_TEMPLATE_DIRS = {"template", "templates", "deck", "母版"}
_MATERIAL_DIRS = {"material", "materials", "paper", "papers", "docs", "documents", "source"}
_FIGURE_DIRS = {"figure", "figures", "fig", "image", "images", "chart", "charts"}


def _file_kind(name: str, dirname: str) -> str:
    base = os.path.basename(name).lower()
    ext = os.path.splitext(base)[1]
    return _EXT_KIND.get(ext, "unknown")


def discover_input(input_dir: str) -> dict:
    """扫描 /input，返回 {case_json,task_md,materials[],templates[],figures[],input_dir,errors[]}。"""
    inv = {
        "case_json": None, "task_md": None,
        "materials": [], "templates": [], "figures": [],
        "input_dir": input_dir, "errors": [],
    }
    if not input_dir or not os.path.isdir(input_dir):
        inv["errors"].append({"code": "input_missing", "detail": "输入目录不存在: %s" % input_dir})
        return inv

    for root, dirs, files in os.walk(input_dir):
        rel_root = os.path.relpath(root, input_dir)
        dir_lower = os.path.basename(root).lower()
        for name in files:
            full = os.path.join(root, name)
            low = name.lower()
            if low == "case.json":
                inv["case_json"] = full
                continue
            if low in ("task.md", "task.txt"):
                inv["task_md"] = full
                continue
            kind = _file_kind(name, root)
            entry = {"rel": os.path.normpath(os.path.join(rel_root, name)),
                     "path": full, "kind": kind}
            try:
                entry["size_bytes"] = os.path.getsize(full)
            except OSError:
                entry["size_bytes"] = None
            if kind in ("pptx", "potx") or dir_lower in _TEMPLATE_DIRS:
                inv["templates"].append(entry)
            elif kind == "image" or dir_lower in _FIGURE_DIRS:
                inv["figures"].append(entry)
            elif kind in ("pdf", "docx", "md", "text", "latex", "csv", "xml", "html"):
                inv["materials"].append(entry)
            else:
                # 未知类型仍作为材料收录，便于后续决定取舍
                inv["materials"].append(entry)
    return inv


def extract_case_id(input_dir: str, inv: dict) -> str:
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


# --------------------------------------------------------------------------- #
# 3. 证据定位（逐字 quote，未命中绝不编造）
# --------------------------------------------------------------------------- #
def normalize_ws(s: str) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", s).strip()


def locate_quote(text: str, quote: str, source: str = "", page=None):
    """在原文 text 中定位 quote，返回证据字典。三级匹配：精确 → 空白归一 → 前缀滑动。"""
    base = {
        "locator": {"source": source, "page": page, "line_start": None, "line_end": None,
                    "char_start": None, "char_end": None},
        "quote": quote if quote is not None else "",
        "verbatim": False, "confidence": 0.0,
        "matcher": "not_found", "score": 0.0,
    }
    if not text or not quote:
        return base
    q = str(quote)
    idx = text.find(q)
    if idx >= 0:
        base["verbatim"] = True
        base["matcher"] = "exact"
        base["confidence"] = 1.0
        base["score"] = 1.0
        base["locator"]["char_start"] = idx
        base["locator"]["char_end"] = idx + len(q)
        base["locator"]["line_start"] = text.count("\n", 0, idx) + 1
        base["locator"]["line_end"] = text.count("\n", 0, idx + len(q)) + 1
        return base

    # 空白归一后再定位
    q_n = normalize_ws(q)
    t_n = normalize_ws(text)
    idx_n = t_n.find(q_n)
    if idx_n >= 0:
        base["verbatim"] = True
        base["matcher"] = "normalized"
        base["confidence"] = 0.9
        base["score"] = 0.9
        base["locator"]["line_start"] = t_n.count("\n", 0, idx_n) + 1
        base["locator"]["line_end"] = t_n.count("\n", 0, idx_n + len(q_n)) + 1
        return base

    # 前缀滑动：取 quote 前 24 字符，在原文定位其上下文（只作弱证据）
    if len(q_n) >= 8:
        prefix = q_n[: min(24, len(q_n))]
        idx_p = t_n.find(prefix)
        if idx_p >= 0:
            base["matcher"] = "fuzzy_prefix"
            base["confidence"] = 0.5
            base["score"] = 0.5
            base["locator"]["line_start"] = t_n.count("\n", 0, idx_p) + 1
            base["locator"]["line_end"] = base["locator"]["line_start"]
            return base

    base["quote"] = ""          # 未定位：quote 留空，由上层写 pending_human
    base["matcher"] = "not_found"
    return base


# --------------------------------------------------------------------------- #
# 4. pptx 结构检查（标准库直接解析 zip + OOXML）
# --------------------------------------------------------------------------- #
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_rels(rel_text: str) -> dict:
    rels = {}
    if not rel_text:
        return rels
    try:
        root = ET.fromstring(rel_text)
    except ET.ParseError:
        return rels
    for rel in root:
        rid = rel.get("Id")
        target = rel.get("Target")
        rtype = rel.get("Type", "")
        if rid and target:
            rels[rid] = {"target": target, "type": rtype}
    return rels


def _iter_text(root) -> str:
    parts = []
    for el in root.iter():
        if _local(el.tag) == T_TX and el.text:
            parts.append(el.text)
    return " ".join(parts).strip()


def inspect_pptx(path: str) -> dict:
    """只读还原 pptx：页数、每页→版式→母版继承链、主题字体、每页文本；不修改原文件。"""
    out = {
        "pptx_path": path, "slide_count": 0, "slide_layout_map": [],
        "masters": [], "layouts": [], "theme_fonts": {"latin": [], "ea": []},
        "errors": [], "ok": False,
    }
    if not path or not os.path.isfile(path):
        out["errors"].append({"code": "pptx_missing", "detail": "pptx 不存在: %s" % path})
        return out
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        out["errors"].append({"code": "pptx_bad_zip", "detail": str(e)})
        return out

    try:
        names = set(zf.namelist())
        pres_xml = zf.read("ppt/presentation.xml").decode("utf-8", "replace")
        pres_root = ET.fromstring(pres_xml)

        # 母版列表
        for el in pres_root.iter():
            if _local(el.tag) == "sldMasterId":
                out["masters"].append(el.get("{%s}id" % _rid_ns(), ""))
        out["masters"] = [m for m in out["masters"] if m]

        # 版式列表：任意 slideLayout 部件即算一个版式
        for n in names:
            if n.startswith("ppt/slideLayouts/slideLayout") and n.endswith(".xml"):
                out["layouts"].append(n)

        # 主题字体
        theme_path = _find_theme(names)
        if theme_path:
            try:
                theme_root = ET.fromstring(zf.read(theme_path).decode("utf-8", "replace"))
                latin, ea = [], []
                for el in theme_root.iter():
                    t = _local(el.tag)
                    if t == T_LATIN and el.get("typeface"):
                        latin.append(el.get("typeface"))
                    elif t == T_EA and el.get("typeface"):
                        ea.append(el.get("typeface"))
                out["theme_fonts"] = {"latin": _uniq(latin), "ea": _uniq(ea)}
            except (ET.ParseError, KeyError):
                pass

        # 演示文稿关系（rId -> slide 部件）
        pres_rels = _parse_rels(_read_zip_text(zf, "ppt/_rels/presentation.xml.rels"))
        slide_targets = []
        for el in pres_root.iter():
            if _local(el.tag) == T_SLDID:
                rid = el.get("{%s}id" % _rid_ns(), "")
                rel = pres_rels.get(rid)
                if rel and rel["type"].endswith("/slide"):
                    slide_targets.append((rid, rel["target"]))

        # 每页 → 版式 → 母版
        for i, (rid, target) in enumerate(slide_targets, start=1):
            slide_path = _resolve_part("ppt", target)
            layout_target = None
            master_target = None
            slide_text = ""
            if slide_path and slide_path in names:
                try:
                    slide_root = ET.fromstring(zf.read(slide_path).decode("utf-8", "replace"))
                    slide_text = _iter_text(slide_root)
                except ET.ParseError:
                    slide_root = None
                slide_dir = os.path.dirname(slide_path)
                slide_base = os.path.basename(slide_path)
                rels_path = "%s/_rels/%s.rels" % (slide_dir, slide_base)
                slide_rels = _parse_rels(_read_zip_text(zf, rels_path))
                for r in slide_rels.values():
                    if r["type"].endswith(REL_LAYOUT):
                        layout_target = _resolve_part(slide_dir, r["target"])
                        break
                if layout_target:
                    layout_dir = os.path.dirname(layout_target)
                    layout_base = os.path.basename(layout_target)
                    layout_rels = _parse_rels(_read_zip_text(
                        zf, "%s/_rels/%s.rels" % (layout_dir, layout_base)))
                    for r in layout_rels.values():
                        if r["type"].endswith(REL_MASTER):
                            master_target = _resolve_part(layout_dir, r["target"])
                            break
            out["slide_layout_map"].append({
                "slide_index": i, "slide_part": slide_path,
                "slide_text": slide_text[:2000],
                "layout_part": layout_target, "master_part": master_target,
                "inherits_layout": bool(layout_target),
                "inherits_master": bool(master_target),
            })
        out["slide_count"] = len(out["slide_layout_map"])
        out["ok"] = out["slide_count"] > 0
    except (KeyError, ET.ParseError, zipfile.BadZipFile, OSError) as e:
        out["errors"].append({"code": "pptx_parse", "detail": str(e)})
    finally:
        zf.close()
    return out


def _rid_ns() -> str:
    return "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _find_theme(names) -> str:
    for n in sorted(names):
        if n.startswith("ppt/theme/") and n.endswith(".xml"):
            return n
    return None


def _read_zip_text(zf, path: str):
    try:
        return zf.read(path).decode("utf-8", "replace")
    except KeyError:
        return None


def _resolve_part(base_dir: str, target: str) -> str:
    """把 rels Target（可能带 ../）解析为 zip 内部部件路径。base_dir 为当前部件所在目录。"""
    if target.startswith("/"):
        return target.lstrip("/")
    joined = os.path.normpath(os.path.join(base_dir, target))
    return joined.replace("\\", "/")


def _uniq(items):
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


# --------------------------------------------------------------------------- #
# 5. 版式约束求解（fit-then-write 的核心）
# --------------------------------------------------------------------------- #
def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in CJK_RANGES)


def _char_width_pt(ch: str, font_pt: float) -> float:
    """确定性字符宽估算：CJK/全角 = 1em，半角按近似比例。启发式，非精确排版。"""
    if ch in ("\n", "\r"):
        return 0.0
    if ch == " ":
        return 0.32 * font_pt
    if _is_cjk(ch):
        return 1.0 * font_pt
    if ch.isdigit():
        return 0.55 * font_pt
    if ch.isupper():
        return 0.68 * font_pt
    if ch in HALF_PUNCT:
        return 0.32 * font_pt
    return 0.52 * font_pt


def _wrap_lines(text: str, box_w_pt: float, font_pt: float):
    """按字符宽累计换行，返回行数与每行字符数估算。"""
    if box_w_pt <= 0:
        return 1, 0
    lines = 1
    cur = 0.0
    for ch in text:
        if ch in ("\n", "\r"):
            lines += 1
            cur = 0.0
            continue
        w = _char_width_pt(ch, font_pt)
        if cur + w > box_w_pt and cur > 0:
            lines += 1
            cur = w
        else:
            cur += w
    cpl = max(1, int(box_w_pt / (0.52 * font_pt)))
    return lines, cpl


def estimate_text_fit(text: str, font_pt: float, box_w_in: float, box_h_in: float) -> dict:
    """文本几何预演：估算行数、行高与总高，判断是否溢出容器。"""
    text = text or ""
    box_w_pt = box_w_in * 72.0
    box_h_pt = box_h_in * 72.0
    lines, cpl = _wrap_lines(text, box_w_pt, font_pt)
    line_height_pt = font_pt * 1.25
    height_pt = lines * line_height_pt
    fits = height_pt <= box_h_pt + 0.5
    return {
        "font_pt": font_pt, "box_w_in": box_w_in, "box_h_in": box_h_in,
        "chars_total": len(text), "chars_per_line_est": cpl,
        "lines": lines, "line_height_pt": round(line_height_pt, 2),
        "height_pt": round(height_pt, 2), "height_in": round(height_pt / 72.0, 3),
        "fits": fits, "overflow_pt": round(max(0.0, height_pt - box_h_pt), 2),
    }


def solve_font_ladder(text: str, box_w_in: float, box_h_in: float,
                      min_pt: float = 11.0, max_pt: float = 24.0,
                      step: float = 1.0) -> dict:
    """字号阶梯求解：在 [min_pt, max_pt] 内找最大可放下正文的字号。

    若在 min_pt 仍溢出，返回 below_min=True + 建议（拆页/缩短），
    绝不让正文压到不可读。最终以渲染核对为准，本函数为确定性预演。
    """
    text = text or ""
    sizes = []
    pt = max_pt
    while pt >= min_pt - 1e-6:
        sizes.append(round(pt, 1))
        pt -= step
    chosen = None
    for s in sizes:
        est = estimate_text_fit(text, s, box_w_in, box_h_in)
        if est["fits"]:
            chosen = s
            break
    if chosen is None:
        est = estimate_text_fit(text, min_pt, box_w_in, box_h_in)
        return {
            "chosen_pt": None, "fits": False, "below_min": True,
            "min_readable_pt": min_pt, "estimate": est,
            "suggestion": "min_pt 仍溢出：拆分为两页，或缩短结论至 %d 字以内（当前 %d 字）。"
                          % (max(1, est["chars_per_line_est"] * max(1, int(
                              box_h_in * 72.0 / (min_pt * 1.25)))), est["chars_total"]),
        }
    est = estimate_text_fit(text, chosen, box_w_in, box_h_in)
    return {"chosen_pt": chosen, "fits": True, "below_min": False,
            "min_readable_pt": min_pt, "estimate": est, "suggestion": None}


def fit_figure(fig_w: float, fig_h: float, box_w: float, box_h: float,
               mode: str = "contain") -> dict:
    """图表等比缩放：contain=完整放下留白，cover=填满裁切；返回目标尺寸与缩放比。"""
    if fig_w <= 0 or fig_h <= 0 or box_w <= 0 or box_h <= 0:
        return {"mode": mode, "out_w": 0.0, "out_h": 0.0, "scale": 0.0,
                "valid": False, "note": "非正尺寸，跳过"}
    scale = min(box_w / fig_w, box_h / fig_h) if mode == "contain" else max(box_w / fig_w, box_h / fig_h)
    return {"mode": mode, "out_w": round(fig_w * scale, 3), "out_h": round(fig_h * scale, 3),
            "scale": round(scale, 4), "valid": True,
            "centered": True, "note": "等比，不拉伸" if mode == "contain" else "等比裁切"}


# --------------------------------------------------------------------------- #
# 6. 魔数检查与 status 推导
# --------------------------------------------------------------------------- #
_MAGIC = {"pdf": b"%PDF-", "png": b"\x89PNG", "pptx": b"PK\x03\x04",
          "jpg": b"\xff\xd8\xff", "svg": b"<svg", "zip": b"PK"}


def check_file_magic(path: str, kind: str) -> dict:
    if not path or not os.path.isfile(path):
        return {"path": path, "kind": kind, "ok": False, "error": "missing"}
    magic = _MAGIC.get(kind)
    if not magic:
        return {"path": path, "kind": kind, "ok": True, "error": "no_magic_rule"}
    try:
        with open(path, "rb") as fh:
            head = fh.read(max(len(magic), 16))
        ok = head.startswith(magic)
    except OSError as e:
        return {"path": path, "kind": kind, "ok": False, "error": str(e)}
    return {"path": path, "kind": kind, "ok": ok,
            "error": None if ok else "magic_mismatch"}


def derive_status(errors=None, degradations=None, uncertainty=None,
                  pending_human=None, evidence_not_found=0) -> str:
    """由证据诚实推断 status：最差情形优先，防止把失败冲淡成 partial。"""
    errors = errors or []
    degradations = degradations or []
    uncertainty = uncertainty or []
    pending = pending_human or []

    hard = [e for e in errors if isinstance(e, dict) and e.get("severity") == "fatal"]
    if hard:
        return "failed"
    if any(isinstance(e, dict) and e.get("code") in ("input_missing", "bad_case_json")
           for e in errors):
        return "input_error"
    if any(isinstance(d, dict) and d.get("code") == "no_material" for d in degradations):
        return "insufficient_evidence"
    if pending and evidence_not_found >= len(pending):
        return "insufficient_evidence"
    if errors or degradations or uncertainty:
        return "partial"
    return "ok"
