#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — academic-slides-contract 的共享实现（纯 Python 标准库）。

职责：
- 稳健 IO：utf-8-sig 读取并容错（BOM、坏编码、坏 JSON 都不崩溃）
- 输入发现：不假设固定文件名/键名，扫描 case.json / task.md / materials
- 输出契约：解析 case.json 的 output_contract，与规范契约合并，生成完整骨架
- 契约一致性：逐字段校验 result.json，缺字段/类型错记入 errors
- 字段级 change_log：每次写入记录 field_path / old / new / note
- 产物检查：PDF/PNG 魔数、PPTX zip 结构与版式继承关系

约定：所有函数尽力不抛异常，失败返回 (None, err) 或 {"valid": false, ...}。
"""
from __future__ import annotations

import glob
import json
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

MAX_FILE_BYTES = 2 * 1024 * 1024

# 规范契约骨架：case.json 未给 output_contract 时使用；有则与题目契约合并。
CANONICAL = {
    "case_id": None,
    "status": "in_progress",
    "presentation": {
        "pptx_path": None,
        "pdf_path": None,
        "png_paths": [],
        "slide_count": None,
        "page_plan": [],
    },
    "evidence_map": {"schema": "evidence-map/v2", "pages": []},
    "render_record": {
        "source_files": [],
        "template_file": None,
        "layouts_used": [],
        "fonts": [],
        "exports": [],
        "integrity": None,
        "media": [],
        "checks": [],
    },
    "sources": [],
    "uncertainty": [],
    "pending_human": [],
    "errors": [],
    "degradations": [],
    "runtime": {
        "started_at": None,
        "finished_at": None,
        "phase_order": [],
        "phase_timings": {},
    },
    "change_log": [],
}

LIST_TOP_KEYS = (
    "sources", "uncertainty", "pending_human", "errors", "degradations", "change_log",
)
DICT_TOP_KEYS = ("presentation", "evidence_map", "render_record", "runtime")
SCALAR_TOP_KEYS = ("case_id", "status")
VALID_STATUS = ("ok", "partial", "insufficient_evidence", "input_error", "failed", "in_progress")

MATERIAL_EXTS = (".pdf", ".pptx", ".docx", ".md", ".txt", ".csv", ".png",
                 ".jpg", ".jpeg", ".svg", ".json", ".xlsx", ".bib", ".tex")


# --------------------------------------------------------------------------- #
# 时间与 JSON 工具
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _deep_copy(obj: Any) -> Any:
    return json.loads(json.dumps(obj))


def read_text_robust(path: str) -> Tuple[Optional[str], Optional[str]]:
    """以 utf-8-sig 优先、多编码回退读取文本；超限/不可解码返回 (None, err)。"""
    if not path or not os.path.isfile(path):
        return None, "missing file: %s" % (path or "")
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None, "file too large (>2MB): %s" % path
    except OSError as exc:
        return None, "stat failed: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except UnicodeDecodeError:
            continue
        except Exception as exc:  # noqa: BLE001
            return None, "read failed: %s" % exc
    return None, "undecodable text"


def read_json_robust(path: str) -> Tuple[Any, Optional[str]]:
    text, err = read_text_robust(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, "bad JSON: %s" % exc


def write_json(path: str, obj: Any) -> Tuple[bool, Optional[str]]:
    """原子写盘：先写临时文件再 replace，避免半成品 result.json。"""
    if not path:
        return False, "empty path"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_input(input_dir: str) -> Dict[str, Any]:
    """扫描输入目录，不假设固定文件名/键名。"""
    inv: Dict[str, Any] = {
        "input_dir": input_dir,
        "case_json": None,
        "task_md": None,
        "materials": [],
    }
    if not input_dir or not os.path.isdir(input_dir):
        return inv
    entries = [os.path.join(input_dir, n) for n in os.listdir(input_dir)]
    case_json = _first_match(input_dir, ("case.json", "case*.json"))
    task_md = _first_match(input_dir, ("task.md", "task*.md"))
    if case_json:
        inv["case_json"] = case_json
    if task_md:
        inv["task_md"] = task_md

    skip = {case_json, task_md}
    for path in _walk_files(input_dir):
        if path in skip:
            continue
        base = os.path.basename(path)
        if base.startswith("."):
            continue
        if base.lower().endswith(MATERIAL_EXTS):
            try:
                size = os.path.getsize(path)
            except OSError:
                size = None
            inv["materials"].append({
                "rel": os.path.relpath(path, input_dir).replace("\\", "/"),
                "path": path,
                "kind": _kind_of(path),
                "size_bytes": size,
            })
    inv["materials"].sort(key=lambda m: m["rel"])
    return inv


def _walk_files(root: str) -> List[str]:
    out: List[str] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            out.append(os.path.join(dirpath, fn))
    return out


def _first_match(directory: str, patterns) -> Optional[str]:
    for pattern in patterns:
        hits = sorted(glob.glob(os.path.join(directory, pattern)))
        if hits:
            return hits[0]
    return None


def _kind_of(path: str) -> str:
    low = path.lower()
    if low.endswith((".pdf",)):
        return "pdf"
    if low.endswith((".pptx",)):
        return "template"
    if low.endswith((".docx",)):
        return "document"
    if low.endswith((".png", ".jpg", ".jpeg", ".svg")):
        return "figure"
    if low.endswith((".csv", ".xlsx", ".json")):
        return "data"
    if low.endswith((".bib", ".tex", ".md", ".txt")):
        return "text"
    return "material"


# --------------------------------------------------------------------------- #
# 契约 schema：解析 + 骨架 + 校验
# --------------------------------------------------------------------------- #
def _default_for(value: Any) -> Any:
    if isinstance(value, dict):
        return {}
    if isinstance(value, list):
        return []
    return None


def build_skeleton(case_obj: Any) -> Dict[str, Any]:
    """返回完整契约骨架：题目 output_contract 与规范契约的并集。

    规则：题目契约的键全部保留（缺值给 null/[]，不改名、不删未知键）；
    规范契约额外字段补齐，嵌套 dict 合并子键。
    """
    skeleton = _deep_copy(CANONICAL)
    if isinstance(case_obj, dict):
        oc = case_obj.get("output_contract")
        if isinstance(oc, dict):
            for key, val in oc.items():
                if key not in skeleton:
                    skeleton[key] = _default_for(val)
                elif isinstance(val, dict) and isinstance(skeleton[key], dict):
                    for sub, sval in val.items():
                        skeleton[key].setdefault(sub, _default_for(sval))
                # 已存在的标量/列表键保留规范默认值，不覆盖
    return skeleton


def validate_contract(result: Any, schema: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """校验 result 与契约的一致性，返回问题列表（空列表=通过）。"""
    issues: List[Dict[str, Any]] = []
    if not isinstance(result, dict):
        return [{"code": "contract_not_dict", "field": "$", "detail": "result is not a dict"}]
    reference = schema if isinstance(schema, dict) else CANONICAL

    for key in reference:
        if key not in result:
            issues.append({"code": "missing_field", "field": key,
                           "detail": "契约字段缺失"})
    for key in SCALAR_TOP_KEYS:
        if key in result:
            if key == "case_id" and not result.get("case_id"):
                issues.append({"code": "empty_case_id", "field": key,
                               "detail": "case_id 不能为空"})
            if key == "status" and result.get("status") not in VALID_STATUS:
                issues.append({"code": "bad_status", "field": key,
                               "detail": "status=%r 不在允许集合" % result.get("status")})
    for key in DICT_TOP_KEYS:
        if key in result and not isinstance(result.get(key), dict):
            issues.append({"code": "bad_type", "field": key,
                           "detail": "应为 object，实际 %s" % type(result.get(key)).__name__})
    for key in LIST_TOP_KEYS:
        if key in result and not isinstance(result.get(key), list):
            issues.append({"code": "bad_type", "field": key,
                           "detail": "应为 array，实际 %s" % type(result.get(key)).__name__})
    if isinstance(result.get("presentation"), dict):
        if not isinstance(result["presentation"].get("png_paths"), list):
            issues.append({"code": "bad_type", "field": "presentation.png_paths",
                           "detail": "应为 array"})
        if not isinstance(result["presentation"].get("page_plan"), list):
            issues.append({"code": "bad_type", "field": "presentation.page_plan",
                           "detail": "应为 array"})
    return issues


# --------------------------------------------------------------------------- #
# 字段级 change_log
# --------------------------------------------------------------------------- #
def add_change(log: List[Dict[str, Any]], phase: str, field_path: str,
               old: Any, new: Any, note: str = "") -> bool:
    """追加一条字段级变更记录；相同 phase+field_path+new 幂等去重。"""
    entry: Dict[str, Any] = {
        "at": now_iso(),
        "phase": phase,
        "field_path": field_path,
        "old": old,
        "new": new,
    }
    if note:
        entry["note"] = note
    if log and log[-1].get("phase") == phase \
            and log[-1].get("field_path") == field_path \
            and log[-1].get("new") == new:
        return False
    log.append(entry)
    return True


def merge_list(dst: List[Any], src: List[Any]) -> List[Any]:
    out = list(dst or [])
    for item in src or []:
        if item not in out:
            out.append(item)
    return out


# --------------------------------------------------------------------------- #
# 产物结构检查
# --------------------------------------------------------------------------- #
def sniff_file(path: Optional[str]) -> str:
    """按文件头判断产物类型；missing/unreadable/unknown 为异常态。"""
    if not path or not os.path.isfile(path):
        return "missing"
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return "unreadable"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG"):
        return "png"
    if zipfile.is_zipfile(path):
        return "zip"
    return "unknown"


def _rels_layout_target(data: bytes) -> Optional[str]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    for rel in root.iter():
        if rel.tag.rsplit("}", 1)[-1] != "Relationship":
            continue
        typ = rel.get("Type", "")
        if typ.endswith("/slideLayout"):
            return rel.get("Target")
    return None


def inspect_pptx(path: Optional[str]) -> Dict[str, Any]:
    """检查 PPTX：zip 完整性、页数、母版存在性、版式继承关系。"""
    if not path or not os.path.isfile(path):
        return {"valid": False, "detail": "missing"}
    if not zipfile.is_zipfile(path):
        return {"valid": False, "detail": "not a zip archive"}
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            slide_layout_map: Dict[str, Optional[str]] = {}
            slides = sorted(
                int(m.group(1)) for n in names
                for m in [re.match(r"ppt/slides/slide(\d+)\.xml$", n)] if m
            )
            for idx in slides:
                rels = "ppt/slides/_rels/slide%d.xml.rels" % idx
                target = None
                if rels in names:
                    target = _rels_layout_target(zf.read(rels))
                slide_layout_map[str(idx)] = target
            masters = [n for n in names
                       if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n)]
            notes = [n for n in names
                     if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)]
    except Exception as exc:  # noqa: BLE001
        return {"valid": False, "detail": "inspect failed: %s" % exc}

    ok = "[Content_Types].xml" in names and bool(slides)
    return {
        "valid": ok,
        "slide_count": len(slides),
        "slide_layout_map": slide_layout_map,
        "has_master": bool(masters),
        "notes_slide_count": len(notes),
        "detail": "ok" if ok else "no slides or missing [Content_Types].xml",
    }
