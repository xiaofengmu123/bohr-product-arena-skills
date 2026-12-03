#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — academic-slides-rubric 共享实现层（纯 Python 标准库）。

职责：稳健 IO、输入发现、证据定位与逐字 quote、pptx 结构检查、
layout 契约核对、渲染魔数检查、文本框溢出启发式、评分维度映射。

设计约定：
  * 函数不抛异常：出错返回 (默认值, error)，由调用方写入 errors/degradations；
  * 全部路径用 os.path 拼接，兼容 Windows 与 POSIX；
  * 不做网络访问、不写正式测试产物，只做确定性计算与本地文件检查。
"""
from __future__ import annotations

import json
import math
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}

# ------------------------------------------------------------------ 时间与 IO

def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text_robust(path):
    """读文本：utf-8-sig → utf-8 → gb18030 → latin-1 逐级回退。返回 (text, err)。"""
    if not path or not os.path.isfile(path):
        return "", "file not found: %s" % (path or "<empty>")
    last_err = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except UnicodeDecodeError as e:
            last_err = "decode(%s): %s" % (enc, e)
        except OSError as e:
            last_err = "read: %s" % e
    return "", last_err


def read_json_robust(path):
    """读 JSON：坏文件/坏编码返回 ({}, err)，不崩溃。"""
    text, err = read_text_robust(path)
    if err:
        return {}, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError:
        try:
            return json.loads(text.lstrip("\ufeff")), None
        except json.JSONDecodeError as e:
            return {}, "bad json: %s" % e


def write_json(path, obj):
    """写 JSON（先写临时文件再原子替换，避免半截产物）。返回 (ok, err)。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError as e:
        return False, "mkdir: %s" % e
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True, None
    except OSError as e:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False, "write: %s" % e


# ------------------------------------------------------------------ 输入发现

TEMPLATE_EXT = (".pptx", ".ppt", ".potx", ".pot", ".thmx")
PDF_EXT = (".pdf",)
FIGURE_EXT = (".png", ".jpg", ".jpeg", ".svg", ".emf", ".wmf", ".gif", ".tif", ".tiff")
DATA_EXT = (".csv", ".xlsx", ".xls", ".tsv", ".json", ".md", ".txt", ".tex", ".docx", ".doc")


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def discover_input(input_dir):
    """扫描输入目录：识别 case.json、task.md、材料/模板/图表。返回 inventory dict。"""
    inv = {
        "input_dir": input_dir,
        "case_json": None,
        "task_md": None,
        "materials": [],
        "template_files": [],
        "pdf_files": [],
        "figure_files": [],
        "other_files": [],
    }
    if not os.path.isdir(input_dir):
        return inv
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, input_dir).replace("\\", "/")
            lower = name.lower()
            if lower == "case.json":
                inv["case_json"] = path
                continue
            if lower == "task.md":
                inv["task_md"] = path
                continue
            ext = os.path.splitext(lower)[1]
            entry = {"rel": rel, "path": path, "size_bytes": _size(path)}
            if ext in TEMPLATE_EXT:
                inv["template_files"].append(entry)
            elif ext in PDF_EXT:
                inv["pdf_files"].append(entry)
            elif ext in FIGURE_EXT:
                inv["figure_files"].append(entry)
            else:
                inv["other_files"].append(entry)
            inv["materials"].append(entry)
    return inv


# ------------------------------------------------------------------ 证据定位

def locate_quote(text, quote):
    """在 text 中定位 quote 的逐字出现，返回 locator（含 line 区间）或 None。"""
    if not text or not quote:
        return None
    pos = text.find(quote)
    if pos < 0:
        norm_text = re.sub(r"\s+", " ", text)
        norm_quote = re.sub(r"\s+", " ", quote)
        pos = norm_text.find(norm_quote)
        if pos < 0:
            return None
        text = norm_text
    before = text[:pos]
    line = before.count("\n") + 1
    return {
        "source": "material",
        "offset": pos,
        "line_start": line,
        "line_end": line,
        "verbatim": True,
    }


def verbatim_match(source_text, claim_text):
    """claim 是否逐字（或去空白归一化后）出现在 source_text。"""
    if not source_text or not claim_text:
        return False
    if claim_text in source_text:
        return True
    return re.sub(r"\s+", " ", claim_text).strip() in re.sub(r"\s+", " ", source_text)


# ------------------------------------------------------------------ pptx 结构

def is_zip(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"PK\x03\x04"
    except OSError:
        return False


def _q(tag):
    if ":" in tag:
        prefix, local = tag.split(":", 1)
        uri = NS.get(prefix)
        if uri:
            return "{%s}%s" % (uri, local)
    return tag


def _rels_target(z, part_name, reltype_suffix):
    """从 part 的 .rels 中找 type 以 reltype_suffix 结尾的目标（归一化为 ppt 内相对路径）。"""
    head, tail = os.path.split(part_name)
    rels_name = os.path.join(head, "_rels", tail + ".rels").replace("\\", "/")
    try:
        data = z.read(rels_name).decode("utf-8", "ignore")
    except (KeyError, zipfile.BadZipFile):
        return None
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    base_dir = head if head else ""
    for rel in root:
        rtype = rel.get("Type") or ""
        target = rel.get("Target") or ""
        if rtype.endswith(reltype_suffix):
            if target.startswith("/"):
                return target.lstrip("/")
            joined = os.path.normpath(os.path.join(base_dir, target)).replace("\\", "/")
            return joined
    return None


def _slide_number(name):
    m = re.search(r"(\d+)\.xml$", name)
    return int(m.group(1)) if m else 0


def _slide_placeholders(z, slide_part):
    try:
        root = ET.fromstring(z.read(slide_part))
    except Exception:
        return []
    out = []
    for el in root.iter():
        if el.tag.endswith("}ph") or el.tag == "ph":
            out.append({
                "type": el.get("type"),
                "idx": el.get("idx"),
                "orient": el.get("orient"),
            })
    return out


def pptx_structure(path):
    """解析 pptx：母版/版式/每页继承关系与占位符。返回 (struct, err)。"""
    if not os.path.isfile(path):
        return None, "pptx not found: %s" % path
    if not is_zip(path):
        return None, "not a pptx/zip: %s" % path
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            masters = sorted(n for n in names if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n))
            layouts = sorted((n for n in names if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n)),
                             key=_slide_number)
            slides = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                            key=_slide_number)

            master_list = []
            for m in masters:
                ltype = None
                try:
                    ltype = ET.fromstring(z.read(m)).get("type")
                except Exception:
                    pass
                master_list.append({"file": m, "type": ltype})

            layout_list = []
            for lay in layouts:
                ltype = None
                try:
                    ltype = ET.fromstring(z.read(lay)).get("type")
                except Exception:
                    pass
                layout_list.append({
                    "file": lay, "type": ltype,
                    "master": _rels_target(z, lay, "slideMaster"),
                })

            slide_list = []
            for s in slides:
                slide_list.append({
                    "file": s,
                    "layout": _rels_target(z, s, "slideLayout"),
                    "placeholders": _slide_placeholders(z, s),
                })

            layout_by_file = {l["file"]: l for l in layout_list}
            inheritance_ok = bool(layout_by_file) and all(
                sl["layout"] in layout_by_file for sl in slide_list)
            return {
                "masters": master_list,
                "layouts": layout_list,
                "slides": slide_list,
                "inheritance_ok": inheritance_ok,
                "slide_count": len(slide_list),
                "layout_count": len(layout_list),
                "master_count": len(master_list),
            }, None
    except Exception as e:
        return None, "pptx parse: %s" % e


def extract_pptx_text(path):
    """提取 pptx 每页 a:t 文本。返回 (full_text, slide_texts, err)。"""
    if not os.path.isfile(path) or not is_zip(path):
        return "", [], "invalid pptx"
    slide_texts = []
    try:
        with zipfile.ZipFile(path) as z:
            slides = sorted((n for n in z.namelist()
                             if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=_slide_number)
            for s in slides:
                root = ET.fromstring(z.read(s))
                parts = [t.text or "" for t in root.iter(_q("a:t"))]
                slide_texts.append({"slide": s, "text": "\n".join(parts)})
    except Exception as e:
        return "", slide_texts, "extract: %s" % e
    return "\n".join(st["text"] for st in slide_texts), slide_texts, None


# ------------------------------------------------------------------ 魔数与溢出

def magic_check(path):
    """检查文件魔数。返回 (ok, kind, err)。"""
    if not path or not os.path.isfile(path):
        return False, None, "file not found"
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError as e:
        return False, None, "read: %s" % e
    if head.startswith(b"%PDF-"):
        return True, "pdf", None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return True, "png", None
    if head.startswith(b"PK\x03\x04"):
        return True, "zip/pptx", None
    return False, None, "unknown magic: %r" % head


CM_TO_PT = 28.3465


def _char_width_pt(char, font_pt):
    o = ord(char)
    if o > 0x2E80:  # CJK 及全角
        return font_pt
    if o > 0x1E00:  # 拉丁扩展等
        return 0.55 * font_pt
    return 0.5 * font_pt


def estimate_overflow(text, font_pt, width_cm, height_cm, line_spacing=1.2):
    """文本溢出启发式：按字符宽估算所需行数，与容器行容量比较。返回 dict。"""
    width_pt = width_cm * CM_TO_PT
    height_pt = height_cm * CM_TO_PT
    if not text:
        return {"overflow": False, "ratio": 0.0, "est_lines": 0}
    line_h = font_pt * line_spacing
    max_lines = int(height_pt // line_h) if line_h > 0 else 0
    lines = 0
    for para in text.split("\n"):
        if not para.strip():
            lines += 1
            continue
        w = sum(_char_width_pt(c, font_pt) for c in para)
        n = max(1, math.ceil(w / width_pt)) if width_pt > 0 else 1
        lines += n
    overflow = bool(lines > max_lines) if max_lines > 0 else True
    return {
        "overflow": overflow,
        "ratio": round(lines / max_lines, 3) if max_lines > 0 else None,
        "est_lines": lines,
        "max_lines": max_lines,
        "width_pt": round(width_pt, 1),
        "height_pt": round(height_pt, 1),
    }


# ------------------------------------------------------------------ layout 契约

def build_layout_contract(pptx_struct, page_plan):
    """按页计划从模板版式挑选最接近 layout，生成契约骨架（含回退标记）。"""
    layouts = []
    if isinstance(pptx_struct, dict):
        layouts = pptx_struct.get("layouts") or []
    by_type = {}
    for l in layouts:
        t = (l.get("type") or "").lower()
        by_type.setdefault(t, l.get("file"))
    contract = []
    for page in page_plan or []:
        want = (page.get("layout") or page.get("kind") or "blank").lower()
        chosen = (by_type.get(want) or by_type.get("obj")
                  or by_type.get("blank") or (layouts[0].get("file") if layouts else None))
        contract.append({
            "index": page.get("index"),
            "title": page.get("title"),
            "requested_layout": want,
            "chosen_layout": chosen,
            "placeholder_map": page.get("placeholder_map", {}),
            "fallback": bool(chosen and by_type.get(want) is None),
        })
    return contract


def check_layout_contract(pptx_struct, contract):
    """核对最终 pptx 每页实际 layout 与契约是否一致。返回 checks 列表。"""
    checks = []
    slides = []
    if isinstance(pptx_struct, dict):
        slides = pptx_struct.get("slides") or []
    for i, slide in enumerate(slides):
        expected = None
        for c in contract or []:
            if c.get("index") == i + 1:
                expected = c.get("chosen_layout")
                break
        actual = slide.get("layout")
        ok = expected is None or actual == expected
        checks.append({
            "slide": i + 1,
            "expected_layout": expected,
            "actual_layout": actual,
            "match": bool(ok),
            "detail": "layout 继承一致" if ok else "layout 与契约不一致（记录回退关系）",
        })
    return checks


# ------------------------------------------------------------------ 评分维度映射

RUBRIC = [
    {"key": "effect", "name": "实际效果", "score": 40,
     "focus": "模板真实套用、内容一致、六类要素齐全、可复跑核对"},
    {"key": "gain", "name": "使用增益", "score": 25,
     "focus": "相比基础 Agent 的质量/效率提升及可验证对照"},
    {"key": "innovation", "name": "创新增益", "score": 15,
     "focus": "评分维度对齐 + layout 契约 + 逐字证据的新增能力"},
    {"key": "reliability", "name": "可靠体验", "score": 10,
     "focus": "触发正确、重复运行稳定、异常可识别可处置"},
    {"key": "ecosystem", "name": "生态贡献", "score": 10,
     "focus": "文档完整、资源可复用、规则可沉淀"},
]


def rubric_map():
    """把交付物/检查项映射到评分维度，供 result.json 与 checklist 复用。"""
    return {
        "schema": "rubric-map/v1",
        "dimensions": RUBRIC,
        "deliverables": [
            {"item": "presentation.pptx（模板真实套用 + 可编辑）",
             "dims": ["effect"], "check": "render_record.integrity"},
            {"item": "presentation.pdf/png（渲染预览魔数）",
             "dims": ["effect", "reliability"], "check": "magic_check"},
            {"item": "evidence_map（locator + verbatim quote）",
             "dims": ["effect", "innovation"], "check": "evidence-map/v2"},
            {"item": "render_record（源文件/模板/字体/导出）",
             "dims": ["effect", "ecosystem"], "check": "render_record 字段"},
            {"item": "rubric_map（评分维度→流程→自检）",
             "dims": ["innovation", "ecosystem"], "check": "rubric-map/v1"},
            {"item": "layout_contract（版式选择契约与回退记录）",
             "dims": ["innovation", "effect"], "check": "check_layout_contract"},
            {"item": "status/uncertainty/pending_human（诚实降级）",
             "dims": ["reliability"], "check": "status 语义"},
            {"item": "change_log/runtime（可复跑记录）",
             "dims": ["gain", "effect"], "check": "change_log 时间戳"},
            {"item": "SKILL.md + references（文档）",
             "dims": ["ecosystem"], "check": "references 齐全"},
        ],
    }
