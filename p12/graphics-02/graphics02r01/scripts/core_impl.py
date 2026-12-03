#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 关系图箭头校正与版面重排 Skill 的核心实现。

纯 Python 标准库。职责：
  1) 输入发现与容错解析（utf-8-sig、坏 JSON、坏编码、超限跳过）
  2) 来源材料索引（文本/PDF/SVG），供逐字引文核验
  3) model.json 校验（结构 + 证据溯源：quote/locator 必填、逐字子串核验）
  4) 确定性分层布局 + 分层可编辑 SVG 渲染（图元带 data-evidence-* 互指）
  5) 回读核对（实体/关系覆盖、符号语义、箭头尖端几何方向、包含、图例、越界）
  6) PNG/PDF 导出（外部渲染器降级链 → 纯标准库光栅化/矢量兜底）
  7) result.json 组装与契约校验

不依赖任何第三方包；外部渲染器通过 subprocess 调用，缺失时诚实降级。
"""
import json
import os
import re
import sys
import time
import math
import zlib
import struct
import hashlib
import subprocess
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
MAX_MATERIAL_BYTES = 4 * 1024 * 1024  # 材料文件大小上限，超限跳过并记录

RELATION_TYPES = {
    "activates", "inhibits", "binds", "modifies", "transports",
    "indirect", "precedes", "contains", "parallels",
}
DIRECTIONS = {"A_to_B", "B_to_A", "bidirectional", "unknown"}
CLAIM_KINDS = {
    "entity", "entity_synonym", "relation", "relation_type",
    "relation_direction", "hierarchy", "temporal", "value_unit",
    "legend", "layout_constraint", "style_rule", "arrow_correction",
    "negative",
}
STATUSES = {
    "confirmed", "inferred", "pending_human", "conflict",
    "not_reported", "ocr_uncertain",
}
RESULT_STATUSES = {"complete", "partial", "failed", "insufficient_evidence", "input_error"}

# 关系类型 -> 视觉语义（实线/虚线、箭头/钝杠、是否方向化）
MARKER_SPEC = {
    "activates":  {"dash": False, "arrow": "triangle", "bar": False, "directional": True},
    "inhibits":   {"dash": False, "arrow": "bar",     "bar": True,  "directional": True},
    "binds":      {"dash": False, "arrow": "none",    "bar": False, "directional": False},
    "modifies":   {"dash": False, "arrow": "triangle", "bar": False, "directional": True},
    "transports": {"dash": False, "arrow": "triangle", "bar": False, "directional": True},
    "indirect":   {"dash": True,  "arrow": "triangle", "bar": False, "directional": True},
    "precedes":   {"dash": False, "arrow": "triangle", "bar": False, "directional": True},
    "contains":   {"dash": False, "arrow": "none",    "bar": False, "directional": False},
    "parallels":  {"dash": False, "arrow": "none",    "bar": False, "directional": False},
}
RELATION_COLOR = {
    "activates": "#1a7f37", "inhibits": "#cf222e", "binds": "#444c56",
    "modifies": "#8250df", "transports": "#0969da", "indirect": "#57606a",
    "precedes": "#bf8700", "contains": "#57606a", "parallels": "#57606a",
}

# 常见 SVG 颜色名（光栅化兜底用）
NAMED_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "orange": (255, 165, 0), "none": None,
}

# 5x7 位图字体（ASCII 32-126），用于纯标准库文本光栅化兜底
_FONT5X7 = {
    " ": [0, 0, 0, 0, 0], "!": [4, 4, 4, 0, 4], '"': [10, 10, 0, 0, 0],
    "#": [10, 31, 10, 31, 10], "$": [14, 20, 14, 10, 14], "%": [17, 2, 4, 8, 17],
    "&": [12, 18, 12, 20, 10], "'": [4, 4, 0, 0, 0], "(": [2, 4, 4, 4, 2],
    ")": [4, 2, 2, 2, 4], "*": [0, 10, 4, 10, 0], "+": [0, 4, 14, 4, 0],
    ",": [0, 0, 0, 4, 8], "-": [0, 0, 14, 0, 0], ".": [0, 0, 0, 0, 4],
    "/": [1, 2, 4, 8, 16], "0": [14, 17, 21, 17, 14], "1": [4, 12, 4, 4, 14],
    "2": [14, 17, 2, 4, 31], "3": [31, 2, 6, 2, 30], "4": [2, 6, 10, 31, 2],
    "5": [31, 16, 30, 1, 30], "6": [14, 16, 30, 17, 14], "7": [31, 1, 2, 4, 4],
    "8": [14, 17, 14, 17, 14], "9": [14, 17, 15, 1, 14], ":": [0, 4, 0, 4, 0],
    ";": [0, 4, 0, 4, 8], "<": [2, 4, 8, 4, 2], "=": [0, 14, 0, 14, 0],
    ">": [8, 4, 2, 4, 8], "?": [14, 17, 6, 0, 4], "@": [14, 21, 21, 16, 14],
    "A": [14, 17, 31, 17, 17], "B": [30, 17, 30, 17, 30], "C": [14, 17, 16, 17, 14],
    "D": [30, 17, 17, 17, 30], "E": [31, 16, 30, 16, 31], "F": [31, 16, 30, 16, 16],
    "G": [14, 16, 23, 17, 14], "H": [17, 17, 31, 17, 17], "I": [14, 4, 4, 4, 14],
    "J": [7, 1, 1, 17, 14], "K": [17, 18, 28, 18, 17], "L": [16, 16, 16, 16, 31],
    "M": [17, 27, 21, 17, 17], "N": [17, 25, 21, 19, 17], "O": [14, 17, 17, 17, 14],
    "P": [30, 17, 30, 16, 16], "Q": [14, 17, 21, 18, 13], "R": [30, 17, 30, 18, 17],
    "S": [15, 16, 14, 1, 30], "T": [31, 4, 4, 4, 4], "U": [17, 17, 17, 17, 14],
    "V": [17, 17, 17, 10, 4], "W": [17, 17, 21, 21, 10], "X": [17, 10, 4, 10, 17],
    "Y": [17, 17, 10, 4, 4], "Z": [31, 2, 4, 8, 31], "[": [6, 4, 4, 4, 6],
    "\\": [16, 8, 4, 2, 1], "]": [6, 2, 2, 2, 6], "^": [4, 10, 17, 0, 0],
    "_": [0, 0, 0, 0, 31], "`": [8, 4, 0, 0, 0], "a": [0, 14, 15, 17, 15],
    "b": [16, 16, 30, 17, 30], "c": [0, 14, 16, 16, 14], "d": [1, 1, 15, 17, 15],
    "e": [0, 14, 17, 30, 14], "f": [6, 4, 14, 4, 4], "g": [0, 15, 17, 15, 1],
    "h": [16, 16, 30, 17, 17], "i": [4, 0, 4, 4, 4], "j": [2, 0, 2, 2, 12],
    "k": [16, 18, 28, 18, 17], "l": [4, 4, 4, 4, 2], "m": [0, 26, 21, 21, 21],
    "n": [0, 30, 17, 17, 17], "o": [0, 14, 17, 17, 14], "p": [0, 30, 17, 30, 16],
    "q": [0, 15, 17, 15, 1], "r": [0, 22, 20, 16, 16], "s": [0, 15, 12, 2, 30],
    "t": [4, 14, 4, 4, 6], "u": [0, 17, 17, 17, 15], "v": [0, 17, 17, 10, 4],
    "w": [0, 17, 21, 21, 10], "x": [0, 17, 10, 10, 17], "y": [0, 17, 15, 1, 14],
    "z": [0, 31, 2, 4, 31], "{": [6, 4, 8, 4, 6], "|": [4, 4, 4, 4, 4],
    "}": [12, 4, 2, 4, 12], "~": [0, 10, 5, 0, 0],
}

# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def now_iso():
    ts = time.time()
    lt = time.localtime(ts)
    offset = -time.altzone if lt.tm_isdst else -time.timezone
    sign = "+" if offset >= 0 else "-"
    offset = abs(offset)
    hh, rem = divmod(offset, 3600)
    mm = rem // 60
    return "%s%s%02d:%02d" % (time.strftime("%Y-%m-%dT%H:%M:%S", lt), sign, hh, mm)


def sha256_text(s):
    return hashlib.sha256((s or "").encode("utf-8", "replace")).hexdigest()


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def load_json(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return json.load(f)
        except Exception:
            return None


def read_text(path, limit_chars=2000000):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(limit_chars)
    except Exception:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return f.read(limit_chars)
        except Exception:
            return ""


def normalize_text(s):
    """归一化文本：去空白折叠 + 修复 PDF 断行连字符，用于逐字引文子串核验。"""
    if not s:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    # 修复 "- \n" / "-\n" 连字符断行
    s = re.sub(r"-\s*\n\s*", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _rel(path, base):
    try:
        return os.path.relpath(path, base)
    except Exception:
        return path


def _wrap_text(text, max_chars=22):
    """把长标签按空格/硬截断换行，返回行列表。"""
    if not text:
        return [""]
    words = re.split(r"(\s+)", str(text))
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + len(w) <= max_chars:
            cur += w
        else:
            if cur.strip():
                lines.append(cur.strip())
            piece = w.strip()
            while len(piece) > max_chars:
                lines.append(piece[:max_chars])
                piece = piece[max_chars:]
            cur = piece
    if cur.strip():
        lines.append(cur.strip())
    return lines or [""]


def _xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


# ---------------------------------------------------------------------------
# 输入发现与 case 扫描
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(case_path):
        case_path = None
        warnings.append("未找到 %s/case.json" % input_dir)
    if not os.path.isfile(task_path):
        task_path = None
        warnings.append("未找到 %s/task.md" % input_dir)
    materials = []
    if os.path.isdir(input_dir):
        for root, _dirs, files in os.walk(input_dir):
            for name in sorted(files):
                p = os.path.join(root, name)
                if p in (case_path, task_path):
                    continue
                if name.startswith("."):
                    continue
                try:
                    size = os.path.getsize(p)
                except OSError:
                    warnings.append("无法读取大小: %s" % p)
                    continue
                if size > MAX_MATERIAL_BYTES:
                    warnings.append("超限跳过(>4MB): %s" % name)
                    continue
                materials.append(p)
    return case_path, task_path, materials, warnings


def find_output_contract(obj, _depth=0):
    if _depth > 5 or obj is None:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "output_contract":
                return v
            found = find_output_contract(v, _depth + 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = find_output_contract(item, _depth + 1)
            if found is not None:
                return found
    return None


def contract_keys(contract):
    keys = []
    if isinstance(contract, dict):
        for k in contract.keys():
            keys.append(str(k))
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                if "name" in item:
                    keys.append(str(item["name"]))
                elif "key" in item:
                    keys.append(str(item["key"]))
    return keys


def scan_case(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [], "output_contract": {},
               "contract_keys": [], "task_lines": 0, "warnings": []}
    case_obj = load_json(case_path) if case_path else None
    if isinstance(case_obj, dict):
        summary["case_keys"] = sorted(case_obj.keys())
        for key in ("case_id", "caseId", "id"):
            v = case_obj.get(key)
            if isinstance(v, str) and v:
                summary["case_id"] = v
                break
        contract = find_output_contract(case_obj)
        if contract is not None:
            summary["output_contract"] = contract
            summary["contract_keys"] = contract_keys(contract)
    else:
        summary["warnings"].append("case.json 缺失或不可解析")
    if task_path and os.path.isfile(task_path):
        try:
            summary["task_lines"] = len(read_text(task_path).splitlines())
        except Exception:
            summary["warnings"].append("task.md 读取失败")
    return summary


def make_skeleton(summary, started_at):
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "verification_report": {},
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "已落盘 partial 结果骨架，后续仅增量改进",
        }],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", [])},
    }
    for key in summary.get("contract_keys", []):
        res.setdefault(key, None)
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 case.json 或不可解析",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    return res


# ---------------------------------------------------------------------------
# 来源材料索引（供逐字引文核验）
# ---------------------------------------------------------------------------
def _extract_pdf_text(path):
    """优先 pdftotext，失败时返回 None（调用方标记 no_text）。"""
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", path, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout.decode("utf-8", "replace")
    except Exception:
        pass
    return None


def _split_pages(raw):
    pages = []
    for chunk in re.split(r"\f", raw):
        if chunk.strip():
            pages.append(chunk)
    return pages or [raw]


def _lines_with_numbers(text):
    return [{"line": i + 1, "text": ln}
            for i, ln in enumerate(text.splitlines())]


def build_sources_index(materials, input_dir):
    index = {"sources": [], "warnings": [], "raw_corpus": {}}
    for m in materials:
        rel = _rel(m, input_dir)
        ext = os.path.splitext(m)[1].lower()
        item = {"path": m, "rel": rel, "ext": ext,
                "bytes": os.path.getsize(m), "sha256": "", "kind": "other",
                "status": "ok", "pages": [], "sections": [], "raw_text": ""}
        try:
            item["sha256"] = hashlib.sha256(
                open(m, "rb").read()).hexdigest()
        except Exception:
            pass
        raw = ""
        if ext == ".pdf":
            item["kind"] = "pdf"
            raw = _extract_pdf_text(m)
            if raw:
                item["status"] = "ok"
                for pi, pg in enumerate(_split_pages(raw), 1):
                    item["pages"].append({
                        "page": pi, "text": pg,
                        "lines": _lines_with_numbers(pg)})
            else:
                item["status"] = "no_text"
                item["note"] = "PDF 无文本层或 pdftotext 不可用，需 OCR 后重跑"
                index["warnings"].append("%s 无文本层，需 OCR" % rel)
        elif ext in (".txt", ".md", ".csv", ".tsv"):
            item["kind"] = "text"
            raw = read_text(m)
            item["pages"].append({"page": 1, "text": raw,
                                  "lines": _lines_with_numbers(raw)})
        elif ext in (".svg", ".xml"):
            item["kind"] = "svg"
            try:
                tree = ET.parse(m)
                texts = [t.text for t in tree.iter()
                         if t.tag.endswith("text") and t.text]
                raw = "\n".join(texts)
                item["pages"].append({"page": 1, "text": raw,
                                      "lines": _lines_with_numbers(raw)})
            except Exception as e:
                item["status"] = "error"
                item["note"] = "SVG 解析失败: %s" % e
        elif ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            item["kind"] = "image"
            item["status"] = "image"
            item["note"] = "位图材料，需 read_image 视觉识别后手工标注证据"
        else:
            item["kind"] = "other"
            item["status"] = "skipped"
            item["note"] = "未知类型，跳过文本抽取"
        item["raw_text"] = raw
        index["sources"].append(item)
        if raw:
            index["raw_corpus"][rel] = normalize_text(raw)
    return index


# ---------------------------------------------------------------------------
# model.json 校验（结构 + 证据溯源）
# ---------------------------------------------------------------------------
def _err(errors, code, msg):
    errors.append({"code": code, "message": msg})


def _warn(warnings, code, msg):
    warnings.append({"code": code, "message": msg})


def check_model(model, index=None):
    errors, warnings = [], []
    if not isinstance(model, dict):
        _err(errors, "model_not_object", "model.json 必须是 JSON 对象")
        return errors, warnings
    corpus = (index or {}).get("raw_corpus", {}) if isinstance(index, dict) else {}

    entities = model.get("entities", [])
    relations = model.get("relations", [])
    groups = model.get("groups", [])
    evidence = model.get("evidence_map", [])
    if not isinstance(entities, list) or not entities:
        _err(errors, "no_entities", "entities 缺失或为空")
    if not isinstance(relations, list):
        _err(errors, "relations_not_list", "relations 必须是数组")

    eids, eid_seen = {}, set()
    for e in entities:
        if not isinstance(e, dict) or not e.get("id"):
            _err(errors, "entity_missing_id", "实体缺 id")
            continue
        if e["id"] in eid_seen:
            _err(errors, "duplicate_entity_id", "实体 id 重复: %s" % e["id"])
        eid_seen.add(e["id"])
        eids[e["id"]] = e
        if not e.get("label"):
            _warn(warnings, "entity_missing_label", "实体 %s 缺 label" % e["id"])

    gids, gid_seen = set(), set()
    for g in groups:
        if not isinstance(g, dict) or not g.get("id"):
            _err(errors, "group_missing_id", "组缺 id")
            continue
        if g["id"] in gid_seen:
            _err(errors, "duplicate_group_id", "组 id 重复: %s" % g["id"])
        gid_seen.add(g["id"])
        gids.add(g["id"])
        for mem in g.get("members", []):
            if mem not in eids and mem not in gids:
                _err(errors, "dangling_group_member",
                      "组 %s 成员 %s 未定义" % (g["id"], mem))
            if mem == g["id"]:
                _err(errors, "group_self_containment", "组 %s 自包含" % g["id"])

    rid_seen = set()
    for r in relations:
        if not isinstance(r, dict) or not r.get("id"):
            _err(errors, "relation_missing_id", "关系缺 id")
            continue
        if r["id"] in rid_seen:
            _err(errors, "duplicate_relation_id", "关系 id 重复: %s" % r["id"])
        rid_seen.add(r["id"])
        f, t = r.get("from"), r.get("to")
        if f not in eids and f not in gids:
            _err(errors, "dangling_relation_endpoint",
                  "关系 %s 的 from=%s 未定义" % (r["id"], f))
        if t not in eids and t not in gids:
            _err(errors, "dangling_relation_endpoint",
                  "关系 %s 的 to=%s 未定义" % (r["id"], t))
        rtype = r.get("type")
        if rtype not in RELATION_TYPES:
            _err(errors, "unknown_relation_type",
                  "关系 %s 的 type=%s 非法（限 9 种）" % (r["id"], rtype))
        if r.get("direction") not in DIRECTIONS:
            _err(errors, "invalid_direction",
                  "关系 %s 的 direction=%s 非法" % (r["id"], r.get("direction")))
        if rtype == "contains":
            if t not in gids:
                _err(errors, "contains_without_group",
                      "关系 %s 为 contains 但目标 %s 不是组" % (r["id"], t))
        # 证据溯源：关系必须有 evidence（quote + locator）
        ev_id = r.get("evidence_id")
        if not ev_id:
            _err(errors, "relation_no_evidence",
                  "关系 %s 缺 evidence_id（无证据拒画）" % r["id"])

    # evidence_map 校验
    ev_by_id = {}
    ev_seen = set()
    for ev in evidence:
        if not isinstance(ev, dict) or not ev.get("id"):
            _err(errors, "evidence_missing_id", "evidence 缺 id")
            continue
        if ev["id"] in ev_seen:
            _err(errors, "duplicate_evidence_id", "evidence id 重复: %s" % ev["id"])
        ev_seen.add(ev["id"])
        ev_by_id[ev["id"]] = ev
        is_negative = (ev.get("status") == "not_reported"
                       or ev.get("claim_kind") == "negative")
        if not ev.get("quote") and not is_negative:
            _err(errors, "evidence_missing_quote",
                  "evidence %s 缺 quote（逐字原文；negative/not_reported 除外）" % ev["id"])
        if not ev.get("locator"):
            _err(errors, "evidence_missing_locator",
                  "evidence %s 缺 locator" % ev["id"])
        kind = ev.get("claim_kind")
        if kind and kind not in CLAIM_KINDS:
            _warn(warnings, "unknown_claim_kind",
                  "evidence %s 的 claim_kind=%s 不在枚举内" % (ev["id"], kind))
        if ev.get("status") and ev["status"] not in STATUSES:
            _warn(warnings, "unknown_evidence_status",
                  "evidence %s 的 status=%s 不在枚举内" % (ev["id"], ev["status"]))
        # 逐字引文子串核验（有来源语料时）
        src_ref = ev.get("source_ref", "")
        quote_norm = normalize_text(ev.get("quote", ""))
        if quote_norm and src_ref and corpus.get(src_ref):
            if quote_norm not in corpus[src_ref]:
                _err(errors, "quote_not_verbatim",
                      "evidence %s 的 quote 不是来源 %s 的逐字子串"
                      % (ev["id"], src_ref))
    # 关系/实体的 evidence_id 必须指向 evidence_map
    for e in entities:
        if e.get("evidence_id") and e["evidence_id"] not in ev_by_id:
            _warn(warnings, "entity_evidence_unresolved",
                  "实体 %s 的 evidence_id=%s 未在 evidence_map" % (e["id"], e["evidence_id"]))
        elif not e.get("evidence_id"):
            _warn(warnings, "entity_no_evidence", "实体 %s 无证据（warn）" % e["id"])
    for r in relations:
        ev_id = r.get("evidence_id")
        if ev_id and ev_id not in ev_by_id:
            _err(errors, "relation_evidence_unresolved",
                  "关系 %s 的 evidence_id=%s 未在 evidence_map" % (r["id"], ev_id))
    for g in groups:
        if g.get("evidence_id") and g["evidence_id"] not in ev_by_id:
            _warn(warnings, "group_evidence_unresolved",
                  "组 %s 的 evidence_id 未在 evidence_map" % g["id"])
    # 检查 evidence 的 maps_to 反向一致性（可选，warn）
    for ev in evidence:
        for target in ev.get("maps_to", []):
            if target not in eids and target not in rid_seen and target not in gids:
                _warn(warnings, "evidence_maps_to_unknown",
                      "evidence %s maps_to=%s 无对应图元" % (ev["id"], target))
    return errors, warnings


# ---------------------------------------------------------------------------
# 确定性分层布局
# ---------------------------------------------------------------------------
def _layout(model):
    """返回 {nodes:{id:{x,y,w,h,cx,cy}}, groups:{}, edges:[...], canvas:{w,h},
    warnings:[]}。最长路径分层，A_to_B 边向下；确定性。"""
    entities = {e["id"]: e for e in model.get("entities", [])}
    relations = [r for r in model.get("relations", [])
                 if r.get("type") != "contains"
                 and r.get("type") != "parallels"]
    groups = model.get("groups", [])
    warnings = []

    def node_w(e):
        lines = _wrap_text(e.get("label", ""), 22)
        longest = max((len(l) for l in lines), default=1)
        return max(120, 8 * longest + 28)

    def node_h(e):
        n = len(_wrap_text(e.get("label", ""), 22))
        return 40 + 15 * n + (14 if e.get("type") else 0)

    node_wd = {eid: node_w(e) for eid, e in entities.items()}
    node_ht = {eid: node_h(e) for eid, e in entities.items()}

    # 布局方向边（含方向处理）
    adj = {eid: set() for eid in entities}
    in_deg = {eid: 0 for eid in entities}
    for r in relations:
        f, t, d = r.get("from"), r.get("to"), r.get("direction", "A_to_B")
        if f not in entities or t not in entities:
            continue
        if d in ("A_to_B", "unknown"):
            if t not in adj[f]:
                adj[f].add(t)
        elif d == "B_to_A":
            if f not in adj[t]:
                adj[t].add(f)
        else:  # bidirectional
            if t not in adj[f]:
                adj[f].add(t)
            if f not in adj[t]:
                adj[t].add(f)
    for src, tgts in adj.items():
        for t in tgts:
            if t in in_deg:
                in_deg[t] += 1

    # Kahn 拓扑排序，遇环切边
    queue = [e for e in entities if in_deg.get(e, 0) == 0]
    order, broke = [], []
    while queue:
        queue.sort()
        n = queue.pop(0)
        order.append(n)
        for m in sorted(adj.get(n, [])):
            if m in in_deg:
                in_deg[m] -= 1
                if in_deg[m] == 0:
                    queue.append(m)
    if len(order) != len(entities):
        leftover = [e for e in entities if e not in order]
        for n in sorted(leftover):
            order.append(n)
        warnings.append({"code": "cycle_in_rank_graph",
                         "message": "关系图存在环，布局已按确定性顺序破环"})

    # 分层（最长路径）
    rank = {n: 0 for n in order}
    for n in order:
        for m in adj.get(n, []):
            if rank.get(m, 0) <= rank[n]:
                rank[m] = rank[n] + 1

    # 各层内部排序（保持首次出现顺序，确定性）
    layers = {}
    for n in order:
        layers.setdefault(rank[n], []).append(n)

    GAP_X, GAP_Y = 36, 60
    MARGIN_X = 60
    TOP = 76 if (model.get("title") or model.get("figure_label")) else 24
    pos = {}
    max_y = 0
    for lvl in sorted(layers):
        nodes = layers[lvl]
        total_w = sum(node_wd[n] for n in nodes) + GAP_X * (len(nodes) - 1)
        x = MARGIN_X + max(0, (1000 - total_w) / 2)  # 相对 1000 参考宽居中
        y = TOP + lvl * 140
        for n in nodes:
            w, h = node_wd[n], node_ht[n]
            pos[n] = {"x": x, "y": y, "w": w, "h": h,
                      "cx": x + w / 2, "cy": y + h / 2}
            x += w + GAP_X
            max_y = max(max_y, y + h)
    max_x = max((p["x"] + p["w"] for p in pos.values()), default=1000) + MARGIN_X
    legend_h = _legend_height(model)
    bottom = 40 + (legend_h + 12 if legend_h else 0)
    canvas = {"w": max(1000, max_x), "h": max_y + bottom}

    # 组框
    group_boxes = {}
    for g in groups:
        members = [m for m in g.get("members", []) if m in pos]
        if not members:
            warnings.append({"code": "empty_group",
                             "message": "组 %s 无有效成员" % g.get("id")})
            continue
        x0 = min(pos[m]["x"] for m in members)
        y0 = min(pos[m]["y"] for m in members)
        x1 = max(pos[m]["x"] + pos[m]["w"] for m in members)
        y1 = max(pos[m]["y"] + pos[m]["h"] for m in members)
        pad = 26
        group_boxes[g["id"]] = {
            "x": x0 - pad, "y": y0 - pad - 22, "w": x1 - x0 + 2 * pad,
            "h": y1 - y0 + 2 * pad + 22, "label": g.get("label", g["id"]),
            "members": members}

    # 边几何
    edges = []
    for r in relations:
        f, t = r.get("from"), r.get("to")
        if f not in pos or t not in pos:
            continue
        d = r.get("direction", "A_to_B")
        src_id, dst_id = (f, t) if d != "B_to_A" else (t, f)
        S, T = pos[src_id], pos[dst_id]
        dx, dy = T["cx"] - S["cx"], T["cy"] - S["cy"]
        dist = math.hypot(dx, dy) or 1.0
        ux, uy = dx / dist, dy / dist
        # 从边界出发
        sx = S["cx"] + ux * (S["w"] / 2 + 6)
        sy = S["cy"] + uy * (S["h"] / 2 + 6)
        tx = T["cx"] - ux * (T["w"] / 2 + 10)
        ty = T["cy"] - uy * (T["h"] / 2 + 10)
        edges.append({
            "id": r["id"], "from": f, "to": t, "type": r["type"],
            "direction": d, "label": r.get("label", ""),
            "direct": r.get("direct", True),
            "x1": sx, "y1": sy, "x2": tx, "y2": ty,
            "tip": {"x": tx, "y": ty},
            "evidence_id": r.get("evidence_id", ""),
        })

    return {"nodes": pos, "groups": group_boxes, "edges": edges,
            "canvas": canvas, "warnings": warnings,
            "node_meta": {eid: {"label": e.get("label", ""),
                                "type": e.get("type", ""),
                                "color": e.get("color", "")}
                          for eid, e in entities.items()}}


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------
def render_svg(model, out_path, report_path=None):
    lay = _layout(model)
    nodes = lay["nodes"]
    groups = lay["groups"]
    edges = lay["edges"]
    canvas = lay["canvas"]
    W, H = canvas["w"], canvas["h"]
    eids = [e["id"] for e in model.get("entities", [])]

    def ev_attrs(ev_id):
        ev = next((x for x in model.get("evidence_map", [])
                   if x.get("id") == ev_id), {})
        q = ev.get("quote", "")
        if len(q) > 120:
            q = q[:117] + "..."
        return ('data-evidence-id="%s" data-claim-kind="%s" '
                'data-source-ref="%s" data-locator="%s" data-quote="%s"'
                % (_xml_escape(ev_id), _xml_escape(ev.get("claim_kind", "")),
                   _xml_escape(ev.get("source_ref", "")),
                   _xml_escape(json.dumps(ev.get("locator", {}), ensure_ascii=False)),
                   _xml_escape(q)))

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" data-case-id="%s">'
                 % (W, H, W, H, _xml_escape(model.get("case_id", ""))))
    parts.append('<title>%s</title>'
                 % _xml_escape(model.get("title", "schematic")))

    # 标题（左上对齐，避免与居中的包含框重叠）
    if model.get("title") or model.get("figure_label"):
        top = []
        if model.get("figure_label"):
            top.append('<text x="24" y="24" class="figure-label" '
                       'font-size="13" font-weight="bold" fill="#57606a">%s</text>'
                       % _xml_escape(model["figure_label"]))
        if model.get("title"):
            top.append('<text x="24" y="46" class="title" font-size="17" '
                       'font-weight="bold" fill="#1f2328">%s</text>'
                       % _xml_escape(model["title"]))
        parts.append('<g class="figure-title" data-layer="title">%s</g>' % "\n".join(top))

    # 组（包含框）
    parts.append('<g class="layer-groups" data-layer="containment">')
    for gid, gb in groups.items():
        g = next((x for x in model.get("groups", []) if x.get("id") == gid), {})
        attrs = ev_attrs(g.get("evidence_id", ""))
        parts.append(
            '<g class="group" id="group-%s" %s>'
            '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="10" '
            'fill="none" stroke="#9aa4b2" stroke-width="1.5" stroke-dasharray="6,4"/>'
            '<text x="%.1f" y="%.1f" class="group-label" font-size="13" '
            'fill="#4b5563">%s</text></g>'
            % (_xml_escape(gid), attrs, gb["x"], gb["y"], gb["w"], gb["h"],
               gb["x"] + 10, gb["y"] + 16, _xml_escape(gb["label"])))
    parts.append('</g>')

    # 边
    parts.append('<g class="layer-edges" data-layer="relations">')
    for e in edges:
        spec = MARKER_SPEC.get(e["type"], MARKER_SPEC["activates"])
        color = RELATION_COLOR.get(e["type"], "#57606a")
        dash = ' stroke-dasharray="6,4"' if spec["dash"] or not e["direct"] else ""
        attrs = ev_attrs(e["evidence_id"])
        arrow_geom = _arrow_geom(e, spec)
        head = arrow_geom.get("head", "")
        parts.append(
            '<g class="edge" id="edge-%s" data-relation-id="%s" data-from="%s" '
            'data-to="%s" data-type="%s" data-direction="%s" data-tip-x="%.1f" '
            'data-tip-y="%.1f" %s>'
            '<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
            'stroke-width="2"%s/>%s'
            % (_xml_escape(e["id"]), _xml_escape(e["id"]),
               _xml_escape(e["from"]), _xml_escape(e["to"]),
               _xml_escape(e["type"]), _xml_escape(e["direction"]),
               e["tip"]["x"], e["tip"]["y"], attrs,
               e["x1"], e["y1"], e["x2"], e["y2"], color, dash, head))
        if e.get("label"):
            parts.append(
                '<text x="%.1f" y="%.1f" class="edge-label" font-size="11" '
                'text-anchor="middle" fill="%s">%s</text>'
                % ((e["x1"] + e["x2"]) / 2, (e["y1"] + e["y2"]) / 2 - 6,
                   color, _xml_escape(e["label"])))
        if e["direction"] == "unknown":
            parts.append(
                '<text x="%.1f" y="%.1f" class="edge-unknown" font-size="12" '
                'text-anchor="middle" fill="#57606a" font-weight="bold">?</text>'
                % ((e["x1"] + e["x2"]) / 2, (e["y1"] + e["y2"]) / 2 - 6))
        parts.append('</g>')
    parts.append('</g>')

    # 节点
    parts.append('<g class="layer-nodes" data-layer="entities">')
    for eid in eids:
        if eid not in nodes:
            continue
        meta = lay["node_meta"].get(eid, {})
        n = nodes[eid]
        color = meta.get("color") or "#dff3e4"
        ev_id = next((x.get("evidence_id") for x in model.get("entities", [])
                      if x.get("id") == eid), "")
        attrs = ev_attrs(ev_id)
        lines = _wrap_text(meta.get("label", ""), 22)
        label_y = n["y"] + 24
        texts = []
        for ln in lines:
            texts.append('<text x="%.1f" y="%.1f" class="node-label" '
                         'font-size="14" text-anchor="middle" fill="#1f2328">%s</text>'
                         % (n["cx"], label_y, _xml_escape(ln)))
            label_y += 15
        if meta.get("type"):
            texts.append('<text x="%.1f" y="%.1f" class="node-type" font-size="11" '
                         'font-style="italic" text-anchor="middle" fill="#57606a">%s</text>'
                         % (n["cx"], label_y, _xml_escape(meta["type"])))
        parts.append(
            '<g class="node" id="node-%s" data-entity-id="%s" %s>'
            '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="8" '
            'fill="%s" stroke="#2f6f4f" stroke-width="1.5"/>%s</g>'
            % (_xml_escape(eid), _xml_escape(eid), attrs,
               n["x"], n["y"], n["w"], n["h"], color, "\n".join(texts)))
    parts.append('</g>')

    # 图例
    parts.append(_render_legend(model, W, H))
    parts.append('</svg>')
    svg = "\n".join(parts)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)
    if report_path:
        save_json(report_path, lay)
    return lay


def _arrow_geom(e, spec):
    """生成箭头几何（三角形/钝杠），返回 {'head': '<polygon...>'}。"""
    if spec["arrow"] == "none":
        return {"head": ""}
    x1, y1, x2, y2 = e["x1"], e["y1"], e["x2"], e["y2"]
    dx, dy = x2 - x1, y2 - y1
    dist = math.hypot(dx, dy) or 1.0
    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux  # 垂直方向
    if spec["bar"] or spec["arrow"] == "bar":
        blen = 7.0
        bx1, by1 = x2 - ux * 2 + px * blen, y2 - uy * 2 + py * blen
        bx2, by2 = x2 - ux * 2 - px * blen, y2 - uy * 2 - py * blen
        return {"head": ('<line class="arrowhead" data-role="arrowhead" '
                         'x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                         'stroke-width="4"/>'
                         % (bx1, by1, bx2, by2,
                            RELATION_COLOR.get(e["type"], "#57606a")))}
    hlen = 11.0
    hw = 5.5
    tipx, tipy = x2, y2
    bx, by = x2 - ux * hlen, y2 - uy * hlen
    ax1, ay1 = bx + px * hw, by + py * hw
    ax2, ay2 = bx - px * hw, by - py * hw
    return {"head": ('<polygon class="arrowhead" data-role="arrowhead" '
                     'points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s"/>'
                     % (tipx, tipy, ax1, ay1, ax2, ay2,
                        RELATION_COLOR.get(e["type"], "#57606a")))}


LEGEND_LABELS = {
    "activates": "activation", "inhibits": "inhibition",
    "binds": "binding", "modifies": "modification",
    "transports": "transport", "indirect": "indirect",
    "precedes": "precedes",
}


def _legend_types(model):
    used = set()
    for r in model.get("relations", []):
        t = r.get("type")
        if t in ("contains", "parallels"):
            continue
        used.add(t)
    return sorted(used)


def _legend_height(model):
    used = _legend_types(model)
    n_extra = len(model.get("legend_extra", []))
    if not used and not n_extra:
        return 0
    return 24 * len(used) + 22 * n_extra + 20


def _render_legend(model, W, H):
    used = _legend_types(model)
    extras = model.get("legend_extra", [])
    if not used and not extras:
        return ""
    rows = []
    y = 24  # 相对框顶
    for t in used:
        spec = MARKER_SPEC.get(t, {})
        color = RELATION_COLOR.get(t, "#57606a")
        dash = ' stroke-dasharray="6,4"' if spec.get("dash") else ""
        row = '<line x1="18" y1="%d" x2="44" y2="%d" stroke="%s" stroke-width="2"%s/>' % (y, y, color, dash)
        if spec.get("arrow") == "triangle":
            row += '<polygon points="44,%d 34,%d 34,%d" fill="%s"/>' % (y, y - 5, y + 5, color)
        elif spec.get("bar"):
            row += '<line x1="44" y1="%d" x2="44" y2="%d" stroke="%s" stroke-width="4"/>' % (y - 6, y + 6, color)
        row += '<text x="52" y="%d" font-size="12" fill="#1f2328">%s</text>' % (y + 4, LEGEND_LABELS.get(t, t))
        rows.append(row)
        y += 24
    for extra in extras:
        rows.append('<text x="18" y="%d" font-size="12" fill="#57606a">%s: %s</text>'
                    % (y + 4, _xml_escape(extra.get("key", "")),
                       _xml_escape(extra.get("meaning", ""))))
        y += 22
    box_h = y + 10
    box_w = 260
    lx = 12
    ly = max(12, H - box_h - 12)  # 底部，避开所有节点
    box = ('<g class="layer-legend" data-layer="legend">'
           '<rect x="%d" y="%d" width="%d" height="%d" rx="6" fill="#ffffff" '
           'fill-opacity="0.9" stroke="#c6ccd4" stroke-width="1"/>%s</g>'
           % (lx, ly, box_w, box_h, "\n".join(rows)))
    return box


# ---------------------------------------------------------------------------
# 回读核对（verify）
# ---------------------------------------------------------------------------
def _svg_root(svg_path):
    try:
        return ET.parse(svg_path).getroot()
    except Exception:
        return None


def verify_svg(model_path, svg_path, out_path=None):
    model = load_json(model_path) or {}
    root = _svg_root(svg_path)
    if root is None:
        return {"pass": 0, "fail": 1, "warn": 0, "items": [
            {"check": "svg_parse", "status": "fail", "message": "SVG 无法解析"}]}
    items = []
    pass_n = fail_n = warn_n = 0

    def add(check, status, message):
        nonlocal pass_n, fail_n, warn_n
        if status == "pass":
            pass_n += 1
        elif status == "warn":
            warn_n += 1
        else:
            fail_n += 1
        items.append({"check": check, "status": status, "message": message})

    ns = "{http://www.w3.org/2000/svg}"
    nodes = {e.get("data-entity-id"): e for e in root.iter()
             if e.tag == ns + "g" and e.get("class") == "node"}
    edges = [e for e in root.iter()
             if e.tag == ns + "g" and e.get("class") == "edge"]
    groups = [e for e in root.iter()
              if e.tag == ns + "g" and e.get("class") == "group"]

    # 1. 实体覆盖
    for e in model.get("entities", []):
        if e["id"] not in nodes:
            add("entity_coverage", "fail", "实体 %s 未画" % e["id"])
        else:
            add("entity_coverage", "pass", "实体 %s 已画" % e["id"])

    # 2. 关系覆盖
    edge_by_id = {}
    for e in edges:
        rid = e.get("data-relation-id")
        edge_by_id[rid] = e
    for r in model.get("relations", []):
        if r.get("type") in ("contains", "parallels"):
            continue
        if r["id"] not in edge_by_id:
            add("relation_coverage", "fail", "关系 %s 未画" % r["id"])
        else:
            add("relation_coverage", "pass", "关系 %s 已画" % r["id"])

    # 3. 图上无模型外元素（篡改检测）
    model_eids = {e["id"] for e in model.get("entities", [])}
    model_rids = {r["id"] for r in model.get("relations", [])}
    for nid in nodes:
        if nid not in model_eids:
            add("no_extra_element", "fail", "图上存在模型外实体 %s" % nid)
    for rid in edge_by_id:
        if rid not in model_rids:
            add("no_extra_element", "fail", "图上存在模型外关系 %s" % rid)

    # 4. 符号语义 + 箭头尖端几何方向
    def node_center(nid):
        n = nodes.get(nid)
        if n is None:
            return None
        rect = n.find(ns + "rect")
        if rect is None:
            return None
        try:
            x = float(rect.get("x")); y = float(rect.get("y"))
            w = float(rect.get("width")); h = float(rect.get("height"))
            return (x + w / 2, y + h / 2)
        except Exception:
            return None

    for r in model.get("relations", []):
        if r.get("type") in ("contains", "parallels"):
            continue
        e = edge_by_id.get(r["id"])
        if e is None:
            continue
        spec = MARKER_SPEC.get(r.get("type"), {})
        rtype = r.get("type", "")
        direction = r.get("direction", "A_to_B")
        f, t = r.get("from"), r.get("to")
        S = node_center(f)
        T = node_center(t)
        if not spec.get("directional") or direction == "unknown" or not S or not T:
            if direction == "unknown":
                add("marker_geometry", "warn",
                    "关系 %s 方向未明，已按未知绘制" % r["id"])
            continue
        # 计算箭头尖端（从 SVG 实际几何）
        head = e.findall(".//%spolygon[@class='arrowhead']" % ns)
        head += e.findall(".//%sline[@class='arrowhead']" % ns)
        if not head:
            add("marker_semantics", "fail", "关系 %s 缺箭头几何" % r["id"])
            continue
        h = head[0]
        if h.tag == ns + "polygon":
            pts = [float(v) for v in h.get("points", "").replace(",", " ").split()]
            pts = [(pts[i], pts[i + 1]) for i in range(0, len(pts) - 1, 2)]
            if not pts:
                continue
            # 尖端 = 沿 from->to 方向投影最大的顶点
            if direction == "A_to_B":
                (x0, y0), (x1, y1) = S, T
            else:
                (x0, y0), (x1, y1) = T, S
            vx, vy = x1 - x0, y1 - y0
            tip = max(pts, key=lambda p: p[0] * vx + p[1] * vy)
        else:  # 钝杠 line
            tip = ((float(h.get("x1")) + float(h.get("x2"))) / 2,
                   (float(h.get("y1")) + float(h.get("y2"))) / 2)
        # 语义目标
        if direction == "A_to_B":
            tgt = T
        else:
            tgt = S
        d_tip_tgt = math.hypot(tip[0] - tgt[0], tip[1] - tgt[1])
        d_tip_src = math.hypot(tip[0] - S[0], tip[1] - S[1])
        if d_tip_tgt < d_tip_src:
            add("marker_geometry", "pass",
                "关系 %s 箭头尖端落在语义目标一侧" % r["id"])
        else:
            add("marker_geometry", "fail",
                "关系 %s 箭头尖端未落在语义目标一侧（方向错误）" % r["id"])
        # 符号语义：抑制=钝杠、激活=三角
        if rtype == "inhibits" and h.tag == ns + "polygon":
            add("marker_semantics", "fail",
                "关系 %s 抑制关系误用三角箭头" % r["id"])
        elif rtype in ("activates", "modifies", "transports", "precedes", "indirect") \
                and h.tag == ns + "line":
            add("marker_semantics", "fail",
                "关系 %s 激活类关系误用钝杠" % r["id"])
        else:
            add("marker_semantics", "pass", "关系 %s 符号语义正确" % r["id"])

    # 5. 包含检查
    for g in model.get("groups", []):
        gb = None
        for gg in groups:
            if gg.get("id") == "group-%s" % g["id"]:
                gb = gg
                break
        if gb is None:
            add("containment", "fail", "组 %s 未画" % g["id"])
            continue
        rect = gb.find(ns + "rect")
        if rect is None:
            continue
        try:
            gx = float(rect.get("x")); gy = float(rect.get("y"))
            gw = float(rect.get("width")); gh = float(rect.get("height"))
        except Exception:
            continue
        ok = True
        for mem in g.get("members", []):
            c = node_center(mem)
            if c and not (gx <= c[0] <= gx + gw and gy <= c[1] <= gy + gh):
                ok = False
                break
        add("containment", "pass" if ok else "fail",
            "组 %s 成员%s被框包住" % (g["id"], "" if ok else "未"))

    # 6. 图例覆盖
    legend = [e for e in root.iter()
              if e.tag == ns + "g" and e.get("class") == "layer-legend"]
    drawn_types = {e.get("data-type") for e in edges if e.get("data-type")}
    if legend:
        for t in drawn_types:
            if t in ("contains", "parallels"):
                continue
            if t in ("activates", "inhibits", "binds", "modifies",
                     "transports", "indirect", "precedes"):
                add("legend_coverage", "pass", "图例覆盖关系类型 %s" % t)
            else:
                add("legend_coverage", "warn", "图例未覆盖关系类型 %s" % t)
    else:
        add("legend_coverage", "warn", "未渲染图例")

    # 7. 证据互指：每个边/节点应有 data-evidence-id
    for e in edges:
        if not e.get("data-evidence-id"):
            add("evidence_backlink", "warn",
                "边 %s 缺 data-evidence-id" % e.get("data-relation-id", ""))
    for nid, n in nodes.items():
        if not n.get("data-evidence-id"):
            add("evidence_backlink", "warn", "节点 %s 缺 data-evidence-id" % nid)

    summary = {"pass": pass_n, "fail": fail_n, "warn": warn_n, "items": items}
    if out_path:
        save_json(out_path, summary)
    return summary


# ---------------------------------------------------------------------------
# 导出（PNG/PDF）：外部渲染器降级链 → 纯标准库兜底
# ---------------------------------------------------------------------------
def _try_external_png(svg_path, png_path, width_px):
    cmds = []
    cmds.append(["rsvg-convert", "-w", str(width_px), "-o", png_path, svg_path])
    cmds.append(["inkscape", svg_path, "--export-type=png",
                 "--export-width=%d" % width_px, "--export-filename=%s" % png_path])
    cmds.append([sys.executable, "-m", "cairosvg", "-f", "png",
                 "-o", png_path, svg_path])
    for c in cmds:
        try:
            r = subprocess.run(c, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=180)
            if r.returncode == 0 and os.path.isfile(png_path):
                return {"backend": c[0], "ok": True}
        except Exception:
            continue
    return {"ok": False, "backend": None}


def _try_external_pdf(svg_path, pdf_path):
    cmds = []
    cmds.append(["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path])
    cmds.append(["inkscape", svg_path, "--export-type=pdf",
                 "--export-filename=%s" % pdf_path])
    cmds.append([sys.executable, "-m", "cairosvg", "-f", "pdf",
                 "-o", pdf_path, svg_path])
    for c in cmds:
        try:
            r = subprocess.run(c, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=180)
            if r.returncode == 0 and os.path.isfile(pdf_path) \
                    and open(pdf_path, "rb").read(4) == b"%PDF":
                return {"backend": c[0], "ok": True}
        except Exception:
            continue
    return {"ok": False, "backend": None}


def export_svg(svg_path, out_dir, work, scale=None, min_width=1600):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    root = _svg_root(svg_path)
    try:
        W = float(root.get("width", 1000))
        H = float(root.get("height", 800))
    except Exception:
        W, H = 1000.0, 800.0
    if not scale:
        scale = max(2.0, min_width / max(W, 1))
    width_px = int(round(W * scale))
    height_px = int(round(H * scale))

    # PNG
    png_path = os.path.join(out_dir, "%s.png" % base)
    ext = _try_external_png(svg_path, png_path, width_px)
    if not ext["ok"]:
        try:
            _rasterize_svg(svg_path, png_path, width_px, height_px)
            ext = {"backend": "stdlib-rasterizer", "ok": True,
                   "note": "外部渲染器不可用，已用纯标准库光栅化（文本为位图字体或占位）"}
        except Exception as e:
            ext = {"backend": None, "ok": False, "error": str(e)}
    if ext["ok"]:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "width_px": width_px, "height_px": height_px,
                        "scale": scale, "color_space": "RGB",
                        "font_check": "rasterized",
                        "backend": ext["backend"],
                        "note": ext.get("note", "")})
    else:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "status": "failed", "reason": ext.get("error", "导出失败")})

    # PDF
    pdf_path = os.path.join(out_dir, "%s.pdf" % base)
    pdf = _try_external_pdf(svg_path, pdf_path)
    if not pdf["ok"]:
        try:
            _write_minimal_pdf(svg_path, pdf_path, W, H)
            pdf = {"backend": "stdlib-pdf-writer", "ok": True,
                   "note": "外部渲染器不可用，已用纯标准库生成矢量 PDF（非 ASCII 文本以占位呈现）"}
        except Exception as e:
            pdf = {"backend": None, "ok": False, "error": str(e)}
    if pdf["ok"]:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "vector": True, "backend": pdf["backend"],
                        "note": pdf.get("note", "")})
    else:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "failed", "reason": pdf.get("error", "导出失败")})

    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# --- 纯标准库 SVG -> PNG 光栅化（兜底） ---
def _parse_color(v):
    if not v or v == "none":
        return None
    v = v.strip().lower()
    if v in NAMED_COLORS:
        return NAMED_COLORS[v]
    if v.startswith("#"):
        v = v[1:]
        if len(v) == 3:
            v = "".join(c * 2 for c in v)
        if len(v) == 6:
            try:
                return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                return None
    m = re.match(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", v)
    if m:
        return tuple(int(m.group(i)) for i in (1, 2, 3))
    return None


def _draw_line(buf, W, H, x0, y0, x1, y1, color, width=1):
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(steps + 1):
        t = i / steps
        x = int(round(x0 + (x1 - x0) * t))
        y = int(round(y0 + (y1 - y0) * t))
        for dy in range(-width // 2, (width + 1) // 2):
            for dx in range(-width // 2, (width + 1) // 2):
                px, py = x + dx, y + dy
                if 0 <= px < W and 0 <= py < H:
                    buf[py][px] = color


def _fill_rect(buf, W, H, x, y, w, h, color):
    for py in range(max(0, int(y)), min(H, int(y + h))):
        for px in range(max(0, int(x)), min(W, int(x + w))):
            buf[py][px] = color


def _fill_polygon(buf, W, H, pts, color):
    if len(pts) < 3:
        return
    minx = int(min(p[0] for p in pts)); maxx = int(max(p[0] for p in pts))
    miny = int(min(p[1] for p in pts)); maxy = int(max(p[1] for p in pts))
    for py in range(max(0, miny), min(H, maxy + 1)):
        for px in range(max(0, minx), min(W, maxx + 1)):
            inside = False
            j = len(pts) - 1
            for i in range(len(pts)):
                xi, yi = pts[i]; xj, yj = pts[j]
                if ((yi > py) != (yj > py)) and \
                        (px < (xj - xi) * (py - yi) / (yj - yi + 1e-9) + xi):
                    inside = not inside
                j = i
            if inside:
                buf[py][px] = color


def _fill_circle(buf, W, H, cx, cy, r, color):
    for py in range(max(0, int(cy - r)), min(H, int(cy + r + 1))):
        for px in range(max(0, int(cx - r)), min(W, int(cx + r + 1))):
            if (px - cx) ** 2 + (py - cy) ** 2 <= r * r:
                buf[py][px] = color


def _draw_text(buf, W, H, x, y, text, color, size):
    scale = max(1, size // 5)
    cx = int(x)
    for ch in text:
        if ch not in _FONT5X7:
            ch = "?"
        rows = _FONT5X7.get(ch, _FONT5X7["?"])
        for ry in range(5):
            for rx in range(5):
                if rows[ry] & (1 << (4 - rx)):
                    for sy in range(scale):
                        for sx in range(scale):
                            px = cx + rx * scale + sx
                            py = int(y) + ry * scale + sy
                            if 0 <= px < W and 0 <= py < H:
                                buf[py][px] = color
        cx += 6 * scale


def _apply_transform(elem, ctx):
    """粗略支持 translate/scale；返回新的变换上下文。"""
    tr = elem.get("transform", "")
    cx = dict(ctx)
    m = re.match(r"translate\(\s*([-\d.]+)\s*(?:,\s*([-\d.]+))?\s*\)", tr)
    if m:
        cx["tx"] = cx.get("tx", 0) + float(m.group(1))
        cx["ty"] = cx.get("ty", 0) + float(m.group(2) or 0)
    s = re.match(r"scale\(\s*([-\d.]+)\s*(?:,\s*([-\d.]+))?\s*\)", tr)
    if s:
        cx["sc"] = cx.get("sc", 1) * float(s.group(1))
    return cx


def _rasterize_svg(svg_path, png_path, width_px, height_px):
    tree = ET.parse(svg_path)
    root = tree.getroot()
    ns = "{http://www.w3.org/2000/svg}"
    buf = [[(255, 255, 255) for _ in range(width_px)] for _ in range(height_px)]

    # 按 viewBox 尺寸等比缩放到目标像素
    vb = root.get("viewBox")
    if vb:
        parts = [float(x) for x in vb.split()]
        vw = parts[2] or 1000.0
        vh = parts[3] or 800.0
    else:
        vw = float(root.get("width", 1000))
        vh = float(root.get("height", 800))
    scale = width_px / vw
    scale_h = height_px / vh

    def P(x, y):
        return (x * scale, y * scale_h)

    # 绘制顺序：背景 rect、group rect、line、polygon、circle、text
    for elem in root.iter():
        tag = elem.tag.replace(ns, "")
        if tag == "rect":
            try:
                x, y = P(float(elem.get("x", 0)), float(elem.get("y", 0)))
                w = float(elem.get("width", 0)) * scale
                h = float(elem.get("height", 0)) * scale_h
            except Exception:
                continue
            fill = _parse_color(elem.get("fill"))
            if fill and elem.get("fill-opacity", "1") not in ("0", "0.0"):
                _fill_rect(buf, width_px, height_px, x, y, w, h, fill)
            stroke = _parse_color(elem.get("stroke"))
            if stroke:
                sw = float(elem.get("stroke-width", 1)) * scale
                _draw_line(buf, width_px, height_px, x, y, x + w, y, stroke, int(sw))
                _draw_line(buf, width_px, height_px, x + w, y, x + w, y + h, stroke, int(sw))
                _draw_line(buf, width_px, height_px, x + w, y + h, x, y + h, stroke, int(sw))
                _draw_line(buf, width_px, height_px, x, y + h, x, y, stroke, int(sw))
        elif tag == "line":
            try:
                x1, y1 = P(float(elem.get("x1", 0)), float(elem.get("y1", 0)))
                x2, y2 = P(float(elem.get("x2", 0)), float(elem.get("y2", 0)))
            except Exception:
                continue
            color = _parse_color(elem.get("stroke"))
            if color:
                sw = int(float(elem.get("stroke-width", 1)) * scale)
                _draw_line(buf, width_px, height_px, x1, y1, x2, y2, color, max(1, sw))
        elif tag == "polygon":
            try:
                raw = [float(v) for v in elem.get("points", "").replace(",", " ").split()]
                pts = [P(raw[i], raw[i + 1]) for i in range(0, len(raw) - 1, 2)]
            except Exception:
                continue
            fill = _parse_color(elem.get("fill"))
            if fill:
                _fill_polygon(buf, width_px, height_px, pts, fill)
        elif tag == "circle":
            try:
                cx, cy = P(float(elem.get("cx", 0)), float(elem.get("cy", 0)))
                r = float(elem.get("r", 1)) * scale
            except Exception:
                continue
            fill = _parse_color(elem.get("fill"))
            if fill:
                _fill_circle(buf, width_px, height_px, cx, cy, r, fill)
        elif tag == "text":
            try:
                x, y = P(float(elem.get("x", 0)), float(elem.get("y", 0)))
            except Exception:
                continue
            txt = "".join(elem.itertext())
            color = _parse_color(elem.get("fill")) or (0, 0, 0)
            size = int(float(elem.get("font-size", 12)) * scale)
            _draw_text(buf, width_px, height_px, x, y - size, txt, color, size)
    _write_png(png_path, buf, width_px, height_px)


def _write_png(path, buf, W, H):
    raw = b"".join(b"\x00" + bytes(v for px in row for v in px)
                   for row in buf)
    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c))
    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


# --- 纯标准库 SVG -> 最小矢量 PDF（兜底） ---
def _pdf_escape_text(s):
    out = []
    for ch in s:
        o = ord(ch)
        if ch in "()\\":
            out.append("\\" + ch)
        elif 32 <= o <= 126:
            out.append(ch)
        elif o < 256:
            out.append(chr(o))
        else:
            out.append("?")  # 非 Latin-1 以占位呈现
    return "".join(out)


def _write_minimal_pdf(svg_path, pdf_path, W, H):
    tree = ET.parse(svg_path)
    root = tree.getroot()
    ns = "{http://www.w3.org/2000/svg}"
    ops = []
    for elem in root.iter():
        tag = elem.tag.replace(ns, "")
        if tag == "rect":
            x, y = float(elem.get("x", 0)), float(elem.get("y", 0))
            w = float(elem.get("width", 0)); h = float(elem.get("height", 0))
            fill = _parse_color(elem.get("fill"))
            if fill:
                ops.append("%.2f %.2f %.2f rg" % (fill[0] / 255, fill[1] / 255, fill[2] / 255))
                ops.append("%.2f %.2f %.2f %.2f re f" % (x, H - y - h, w, h))
            stroke = _parse_color(elem.get("stroke"))
            if stroke and elem.get("stroke", "") != "none":
                ops.append("%.2f %.2f %.2f RG" % (stroke[0] / 255, stroke[1] / 255, stroke[2] / 255))
                ops.append("%.2f w" % float(elem.get("stroke-width", 1)))
                ops.append("%.2f %.2f %.2f %.2f re S" % (x, H - y - h, w, h))
        elif tag == "line":
            x1, y1 = float(elem.get("x1", 0)), float(elem.get("y1", 0))
            x2, y2 = float(elem.get("x2", 0)), float(elem.get("y2", 0))
            color = _parse_color(elem.get("stroke")) or (0, 0, 0)
            ops.append("%.2f %.2f %.2f RG" % (color[0] / 255, color[1] / 255, color[2] / 255))
            ops.append("%.2f w" % float(elem.get("stroke-width", 1)))
            ops.append("%.2f %.2f m %.2f %.2f l S" % (x1, H - y1, x2, H - y2))
        elif tag == "polygon":
            raw = [float(v) for v in elem.get("points", "").replace(",", " ").split()]
            pts = [(raw[i], raw[i + 1]) for i in range(0, len(raw) - 1, 2)]
            fill = _parse_color(elem.get("fill"))
            if fill and len(pts) >= 3:
                ops.append("%.2f %.2f %.2f rg" % (fill[0] / 255, fill[1] / 255, fill[2] / 255))
                ops.append("%.2f %.2f m" % (pts[0][0], H - pts[0][1]))
                for p in pts[1:]:
                    ops.append("%.2f %.2f l" % (p[0], H - p[1]))
                ops.append("h f")
        elif tag == "text":
            try:
                x = float(elem.get("x", 0))
                y = H - float(elem.get("y", 0))
            except Exception:
                continue
            txt = _pdf_escape_text("".join(elem.itertext()))
            if not txt:
                continue
            size = float(elem.get("font-size", 12))
            color = _parse_color(elem.get("fill")) or (0, 0, 0)
            # 近似 text-anchor=middle 的水平偏移
            if elem.get("text-anchor") == "middle":
                x -= 0.5 * size * len(txt)
            ops.append("BT /F1 %.1f Tf" % size)
            ops.append("%.2f %.2f %.2f rg" % (color[0] / 255, color[1] / 255, color[2] / 255))
            ops.append("%.2f %.2f Td (%s) Tj ET" % (x, y, txt))
    stream = "\n".join(ops).encode("latin-1", "replace")
    objs = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] "
                b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>" % (W, H))
    objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                b"/Encoding /WinAnsiEncoding >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1, xref)
    with open(pdf_path, "wb") as f:
        f.write(bytes(out))


# ---------------------------------------------------------------------------
# result.json 组装与校验
# ---------------------------------------------------------------------------
def merge_result(result_path, model_path, verify_path, export_path, output_dir):
    res = load_json(result_path) or {}
    model = load_json(model_path) or {}
    verify = load_json(verify_path) or {}
    export = load_json(export_path) or {}
    records = export.get("records", []) if isinstance(export, dict) else []

    res["case_id"] = model.get("case_id") or res.get("case_id", "unknown")

    # 契约字段映射（默认契约；实际契约字段已在 scaffold 中置 null，这里尽量填）
    def fill(key, value):
        if key in res and res[key] in (None, []):
            res[key] = value
        elif key not in res:
            res[key] = value

    fill("editable_source_files", [{
        "path": "figure.svg", "kind": "svg", "layers": True,
        "editable_text": True,
        "note": "分层可编辑 SVG；每个图元带 data-evidence-* 互指"}])
    fill("primary_outputs", [{"path": "figure.svg", "kind": "svg"}])
    fill("export_files", records)
    fill("rendered_preview", "figure.png")

    # provenance（图元 -> 证据）
    prov = []
    for e in model.get("entities", []):
        prov.append({"element": "node-%s" % e["id"], "kind": "entity",
                     "evidence_id": e.get("evidence_id", ""),
                     "mapping": "label=%s" % e.get("label", e["id"]),
                     "version": "v1", "confirmed": bool(e.get("evidence_id"))})
    for r in model.get("relations", []):
        prov.append({"element": "edge-%s" % r["id"], "kind": "relation",
                     "evidence_id": r.get("evidence_id", ""),
                     "mapping": "%s %s %s" % (r.get("from"), r.get("type"), r.get("to")),
                     "version": "v1", "confirmed": bool(r.get("evidence_id"))})
    res["provenance"] = prov
    res["evidence_map"] = model.get("evidence_map", [])

    # sources
    res["sources"] = model.get("sources", [])

    # verification_report
    res["verification_report"] = {
        "pass": verify.get("pass", 0),
        "fail": verify.get("fail", 0),
        "warn": verify.get("warn", 0),
        "detail": "/app/work/verify.json",
    }

    # status 判定
    exported_ok = all(r.get("status") != "failed" for r in records)
    if verify.get("fail", 0) == 0 and exported_ok and model.get("entities"):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
        reasons = []
        if verify.get("fail", 0):
            reasons.append("verify 存在 %d 处 fail" % verify["fail"])
        if not exported_ok:
            reasons.append("存在导出失败件")
        if not model.get("entities"):
            reasons.append("无实体可画")
        if reasons:
            res.setdefault("uncertainty", []).append({
                "item": "status=partial", "reason": "; ".join(reasons),
                "impact": "交付不完整", "mitigation": "按 SKILL.md 修复后重跑"})

    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 model/evidence/verify/export 进 result.json"})
    save_json(result_path, res)
    return res


def validate_result(result_path, case_path, output_dir):
    errors, warnings = [], []
    if not os.path.isfile(result_path):
        return ["result.json 不存在"], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不可解析"], []
    if not res.get("case_id"):
        errors.append("result.json 缺 case_id")
    if res.get("status") not in RESULT_STATUSES:
        errors.append("result.json status 非法: %s" % res.get("status"))
    case_obj = load_json(case_path) if case_path else None
    contract = find_output_contract(case_obj) if isinstance(case_obj, dict) else None
    for key in contract_keys(contract):
        if key not in res:
            errors.append("result.json 缺契约字段: %s" % key)
        elif res[key] is None:
            warnings.append("契约字段 %s 为 null（需说明）" % key)
    # evidence 校验
    for ev in res.get("evidence_map", []):
        is_negative = (ev.get("status") == "not_reported"
                       or ev.get("claim_kind") == "negative")
        if not ev.get("locator"):
            errors.append("evidence %s 缺 locator" % ev.get("id", "?"))
        if not ev.get("quote") and not is_negative:
            errors.append("evidence %s 缺 quote" % ev.get("id", "?"))
    # 文件存在性
    for f in res.get("export_files", []):
        p = f.get("path")
        if p and f.get("status") != "failed":
            ap = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.isfile(ap):
                errors.append("导出文件不存在: %s" % p)
    for f in res.get("editable_source_files", []):
        p = f.get("path")
        if p:
            ap = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.isfile(ap):
                errors.append("源文件不存在: %s" % p)
    return errors, warnings
