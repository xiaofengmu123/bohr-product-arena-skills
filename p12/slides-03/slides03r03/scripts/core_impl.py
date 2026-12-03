#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 确定性共享实现（仅 Python 标准库）。

本文件是 main.py 与 selftest.py 的公共底层，也允许第三方直接 import 复用。
核心设计目标：**同一输入两次运行得到字节一致的结果**。

- 稳健 IO：UTF-8/BOM/坏编码/坏 JSON 容错，原子写盘（tmp + os.replace）。
- 输入发现：不假设固定文件名，按稳定排序发现 case.json / task.md / materials。
- 确定性序列化：sort_keys + 稳定排序 + 无随机 + 无墙钟；内容哈希即文件哈希。
- 证据定位：逐字 quote 的确定性定位（exact -> exact_ci -> normalized -> fuzzy）。
- 产物检查：PDF/PNG 魔数、pptx OPC 完整性、slide->layout->master 继承链、溢出启发式。

now_iso() 是本模块唯一读取墙钟的函数，仅供 run_record.json 使用；canonical 的
result.json 不含任何墙钟值，因此与运行时间无关。
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import zipfile
import datetime
from xml.etree import ElementTree as ET

DEFAULT_MAX_BYTES = 2 * 1024 * 1024  # 单文件读取上限，超限跳过并记录

# 证据匹配器的固定阈值：确定性保证，任何人复跑得到相同置信度与 matcher。
MATCHER_TIERS = (
    ("exact", 1.0),
    ("exact_ci", 0.95),
    ("normalized", 0.8),
    ("normalized_ci", 0.7),
    ("fuzzy", 0.5),
)

_KIND_BY_EXT = {
    "pdf": "document",
    "pptx": "template", "ppt": "template", "potx": "template",
    "png": "image", "jpg": "image", "jpeg": "image", "gif": "image",
    "svg": "image", "tif": "image", "tiff": "image", "bmp": "image",
    "csv": "data", "tsv": "data", "xlsx": "data", "xls": "data",
    "json": "data", "md": "text", "txt": "text", "docx": "document",
}

A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P_NS = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
# 注意：.rels 中 Relationship 元素位于 package 命名空间；officeDocument 命名空间只出现在
# 元素属性 Type 的 URI 字符串里，不用于 findall。
R_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


# --------------------------------------------------------------------------- #
# 确定性序列化 / 哈希
# --------------------------------------------------------------------------- #
def json_bytes(obj):
    """对象 -> 稳定字节（sort_keys + 紧凑缩进 + 末尾换行）。文件内容即此字节串。"""
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2)
    return (text + "\n").encode("utf-8")


def content_sha(obj):
    return hashlib.sha256(json_bytes(obj)).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path, max_bytes=DEFAULT_MAX_BYTES):
    """返回 (sha256hex, size_bytes)；失败返回 (None, -1)。"""
    try:
        h = hashlib.sha256()
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest(), size
    except OSError:
        return None, -1


# --------------------------------------------------------------------------- #
# 稳健 IO
# --------------------------------------------------------------------------- #
def read_text_robust(path, max_bytes=DEFAULT_MAX_BYTES):
    """读取文本，容错 BOM/坏编码/坏路径。返回 (text, err)；失败时 text=None。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size exceeds %d bytes" % max_bytes
    except OSError as e:
        return None, "stat failed: %s" % e
    last_err = None
    for enc in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), None
        except UnicodeError as e:
            last_err = e
            continue
        except OSError as e:
            return None, "open failed: %s" % e
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(), None
    except OSError as e:
        return None, "open failed: %s" % e


def read_json_robust(path, max_bytes=DEFAULT_MAX_BYTES):
    """读取 JSON，容错 BOM/坏编码/坏 JSON。返回 (obj, err)。"""
    text, err = read_text_robust(path, max_bytes)
    if err:
        return None, err
    if text is None:
        return None, "unreadable"
    try:
        return json.loads(text), None
    except json.JSONDecodeError:
        try:
            return json.loads(text.lstrip("\ufeff").strip()), None
        except json.JSONDecodeError as e:
            return None, "bad JSON: %s" % e


def write_json(path, obj):
    """确定性写盘：sort_keys + UTF-8（无 BOM）+ 原子替换。"""
    data = json_bytes(obj)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return path


def write_text(path, text):
    data = text.encode("utf-8")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return path


def now_iso():
    """仅用于 run_record.json；canonical result.json 不得调用。"""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def _kind(relpath):
    ext = os.path.splitext(relpath)[1].lower().lstrip(".")
    return _KIND_BY_EXT.get(ext, "other")


def discover_input(input_dir):
    """发现输入文件；不假设固定文件名。稳定排序，rel 归一为 '/'。"""
    inv = {"input_dir": input_dir, "case_json": None, "task_md": None,
           "materials": [], "errors": []}
    if not os.path.isdir(input_dir):
        inv["errors"].append({"code": "no_input_dir", "detail": input_dir})
        return inv

    def _glob(pattern):
        return sorted(glob.glob(os.path.join(input_dir, pattern)))

    # case.json：精确名优先，再退化为 *.case.json / case*.json，最后 *.json。
    case_hits = _glob("case.json") or _glob("*.case.json") or _glob("case*.json")
    if not case_hits:
        others = [p for p in _glob("*.json")
                  if os.path.basename(p).lower() != "challenge.json"]
        case_hits = others[:1]
    if case_hits:
        inv["case_json"] = case_hits[0]

    task_hits = _glob("task.md") or _glob("*.md")
    if task_hits:
        inv["task_md"] = task_hits[0]

    seen = set()
    for p in (inv["case_json"], inv["task_md"]):
        if p:
            seen.add(os.path.abspath(p))

    candidates = []
    mat_dir = os.path.join(input_dir, "materials")
    if os.path.isdir(mat_dir):
        for root, _dirs, files in os.walk(mat_dir):
            for fn in files:
                candidates.append(os.path.join(root, fn))
    for p in _glob("*"):
        if os.path.isfile(p):
            candidates.append(p)

    for p in sorted(set(candidates)):
        ap = os.path.abspath(p)
        if ap in seen:
            continue
        rel = os.path.relpath(p, input_dir).replace("\\", "/")
        h, size = sha256_file(p)
        item = {"rel": rel, "path": p, "kind": _kind(rel),
                "size_bytes": size, "sha256": h}
        if size > DEFAULT_MAX_BYTES:
            item["skipped"] = True
            item["detail"] = "size exceeds %d bytes" % DEFAULT_MAX_BYTES
            inv["errors"].append({"code": "file_too_large", "path": p,
                                  "detail": item["detail"]})
        inv["materials"].append(item)
    return inv


# --------------------------------------------------------------------------- #
# 证据定位（确定性）
# --------------------------------------------------------------------------- #
def _line_range(text, start, end):
    """start 含、end 不含；返回 1-based 含端点行号。"""
    ls = text.count("\n", 0, start) + 1
    le = text.count("\n", 0, max(start, end - 1)) + 1
    return ls, le


def _fill(out, quote, matcher, conf, start, end, text):
    ls, le = _line_range(text, start, end)
    out.update(quote=quote, verbatim=True, found=True, matcher=matcher,
               confidence=conf, score=conf, line_start=ls, line_end=le,
               char_start=start, char_end=end)
    return out


def _normalize_ws_chars(raw):
    """把连续空白折叠为单个空格，并保留位置映射。"""
    out, pm, last_space = [], [], False
    for i, ch in enumerate(raw):
        if ch.isspace():
            if not last_space and out:
                out.append(" ")
                pm.append(i)
            last_space = True
        else:
            out.append(ch)
            pm.append(i)
            last_space = False
    return "".join(out), pm


def _fuzzy_chars(raw):
    """仅保留字母/数字（含 CJK），保留位置映射。"""
    out, pm = [], []
    for i, ch in enumerate(raw):
        if ch.isalnum():
            out.append(ch)
            pm.append(i)
    return "".join(out), pm


def locate_evidence(text, quote, max_text=5 * 1024 * 1024):
    """确定性证据定位。返回 dict；未定位时 found=False、verbatim=False，不编造。"""
    out = {"quote": quote, "verbatim": False, "found": False, "matcher": "none",
           "confidence": 0.0, "score": 0.0, "line_start": None, "line_end": None,
           "char_start": None, "char_end": None}
    if not quote or not text:
        return out
    if len(text) > max_text:
        text = text[:max_text]

    p = text.find(quote)
    if p >= 0:
        return _fill(out, quote, "exact", 1.0, p, p + len(quote), text)

    low_text, low_q = text.lower(), quote.lower()
    p = low_text.find(low_q)
    if p >= 0:
        return _fill(out, quote, "exact_ci", 0.95, p, p + len(quote), text)

    ntext, pm = _normalize_ws_chars(text)
    nq, _ = _normalize_ws_chars(quote)
    p = ntext.find(nq)
    if p >= 0 and len(nq) > 0:
        s = pm[p]
        e = pm[p + len(nq) - 1] + 1
        return _fill(out, quote, "normalized", 0.8, s, e, text)

    p = ntext.lower().find(nq.lower())
    if p >= 0 and len(nq) > 0:
        s = pm[p]
        e = pm[p + len(nq) - 1] + 1
        return _fill(out, quote, "normalized_ci", 0.7, s, e, text)

    ftext, fpm = _fuzzy_chars(text)
    fq, _ = _fuzzy_chars(quote)
    p = ftext.find(fq)
    if p >= 0 and len(fq) > 0:
        s = fpm[p]
        e = fpm[p + len(fq) - 1] + 1
        return _fill(out, quote, "fuzzy", 0.5, s, e, text)

    return out


# --------------------------------------------------------------------------- #
# 产物检查
# --------------------------------------------------------------------------- #
def check_magic(path):
    """按魔数判定文件类型；返回 {exists, kind, ok, detail}。"""
    out = {"path": path, "exists": False, "kind": "unknown", "ok": False,
           "detail": None}
    if not os.path.isfile(path):
        out["detail"] = "file missing"
        return out
    out["exists"] = True
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError as e:
        out["detail"] = "read failed: %s" % e
        return out
    if head.startswith(b"%PDF-"):
        out["kind"], out["ok"] = "pdf", True
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        out["kind"], out["ok"] = "png", True
    elif head.startswith(b"\xff\xd8\xff"):
        out["kind"], out["ok"] = "jpeg", True
    elif head.startswith(b"PK\x03\x04"):
        out["kind"], out["ok"] = "zip/opc", True
    else:
        out["detail"] = "unrecognized magic: %r" % head[:8]
    return out


def is_zip(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"PK\x03\x04"
    except OSError:
        return False


def _norm_part_path(target, base_part):
    """把 rels 里的 Target 归一为 OPC part 路径（'/' 分隔）。"""
    if not target:
        return None
    base_dir = os.path.dirname(base_part)
    return os.path.normpath(os.path.join(base_dir, target)).replace("\\", "/")


def _rels_for(part):
    d, f = part.rsplit("/", 1)
    return "%s/_rels/%s.rels" % (d, f)


def _rel_target(zf, rel_path, rel_type):
    try:
        data = zf.read(rel_path)
    except KeyError:
        return None
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    for rel in root.findall(R_NS + "Relationship"):
        t = rel.get("Type", "")
        if t.endswith("/" + rel_type):
            return rel.get("Target")
    return None


def pptx_integrity(path):
    """解析 OPC：slide->layout->master 继承链、幻灯片计数、关键 part 存在性。"""
    out = {"valid": False, "slide_count": 0, "slides": [],
           "slide_layout_map": {}, "layout_master_map": {}, "errors": [],
           "integrity_ok": False}
    if not os.path.isfile(path):
        out["errors"].append("file missing: %s" % path)
        return out
    if not is_zip(path):
        out["errors"].append("not a zip/OPC package (bad magic)")
        return out
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        out["errors"].append("bad zip: %s" % e)
        return out
    with zf:
        names = zf.namelist()
        out["names"] = sorted(names)
        if "ppt/presentation.xml" not in names:
            out["errors"].append("missing ppt/presentation.xml")

        nums = []
        for n in names:
            m = re.match(r"ppt/slides/slide(\d+)\.xml$", n)
            if m:
                nums.append(int(m.group(1)))
        nums.sort()
        out["slides"] = nums
        out["slide_count"] = len(nums)

        for n in nums:
            slide_part = "ppt/slides/slide%d.xml" % n
            rel_path = _rels_for(slide_part)
            layout = None
            if rel_path in names:
                layout = _rel_target(zf, rel_path, "slideLayout")
            if layout:
                layout = _norm_part_path(layout, slide_part)
            out["slide_layout_map"]["slide%d" % n] = layout

        layouts = sorted({v for v in out["slide_layout_map"].values() if v})
        for lay in layouts:
            rel_path = _rels_for(lay)
            master = None
            if rel_path in names:
                master = _rel_target(zf, rel_path, "slideMaster")
            if master:
                master = _norm_part_path(master, lay)
            out["layout_master_map"][lay] = master

        missing_l = [s for s, v in out["slide_layout_map"].items() if not v]
        if missing_l:
            out["errors"].append("slides without slideLayout: %s"
                                 % ",".join(sorted(missing_l)))
        missing_m = [l for l, v in out["layout_master_map"].items() if not v]
        if missing_m:
            out["errors"].append("layouts without slideMaster: %s"
                                 % ",".join(sorted(missing_m)))
        out["integrity_ok"] = not out["errors"]
        out["valid"] = "ppt/presentation.xml" in names
    return out


def pptx_overflow_scan(path, max_slides=None):
    """确定性文本框溢出启发式（估算高度/字号 vs 版心）。仅提示，需人工确认。"""
    checks = []
    if not os.path.isfile(path) or not is_zip(path):
        return checks
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return checks
    with zf:
        names = sorted(n for n in zf.namelist()
                       if re.match(r"ppt/slides/slide\d+\.xml$", n))
        if max_slides:
            names = names[:max_slides]
        for n in names:
            try:
                root = ET.fromstring(zf.read(n))
            except ET.ParseError:
                continue
            flagged = []
            for sp in root.iter(P_NS + "sp"):
                txbody = sp.find(P_NS + "txBody")
                if txbody is None:
                    continue
                text = "".join(t.text or "" for t in txbody.iter(A_NS + "t"))
                if not text.strip():
                    continue
                ext = None
                for xfrm in sp.iter(A_NS + "xfrm"):
                    e = xfrm.find(A_NS + "ext")
                    if e is not None:
                        ext = e
                        break
                if ext is None:
                    continue
                try:
                    cx = int(ext.get("cx", "0"))
                    cy = int(ext.get("cy", "0"))
                except ValueError:
                    continue
                sz = 1800
                for rpr in txbody.iter(A_NS + "rPr"):
                    s = rpr.get("sz")
                    if s:
                        try:
                            sz = max(sz, int(s))
                        except ValueError:
                            pass
                font_pt = sz / 100.0
                box_w_pt = cx / 12700.0
                box_h_pt = cy / 12700.0
                cpl = max(1.0, box_w_pt / (font_pt * 0.5))
                lines = max(1, (len(text) + int(cpl) - 1) // int(cpl))
                est_h = lines * font_pt * 1.25
                if box_h_pt > 0 and est_h > box_h_pt * 1.08:
                    flagged.append({"text_len": len(text),
                                    "est_height_pt": round(est_h, 1),
                                    "box_height_pt": round(box_h_pt, 1),
                                    "ratio": round(est_h / box_h_pt, 2)})
            checks.append({"part": n, "overflow_candidates": flagged})
    return checks


# --------------------------------------------------------------------------- #
# 确定性密封
# --------------------------------------------------------------------------- #
def determinism_seal(obj):
    """对除 determinism 字段外的全部内容计算哈希并写入密封。返回 (obj, sha)。"""
    obj2 = dict(obj)
    obj2.pop("determinism", None)
    sha = content_sha(obj2)
    obj["determinism"] = {"schema": "determinism/v1", "content_sha": sha,
                          "verified": True}
    return obj, sha


def determinism_verify(obj):
    """校验密封是否与当前内容一致。返回 (ok, stored_sha, recomputed_sha)。"""
    det = obj.get("determinism")
    if not isinstance(det, dict):
        return False, None, None
    stored = det.get("content_sha")
    obj2 = dict(obj)
    obj2.pop("determinism", None)
    recomputed = content_sha(obj2)
    return recomputed == stored, stored, recomputed
