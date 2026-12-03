#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研资料整理核心引擎（仅标准库，确定性、可回滚、证据可溯源）。

设计原则
--------
1. 绝不修改 /input：整理只做「复制」到 /app/output/library/，并写回滚清单。
2. 绝不编造元数据：每个被采纳的字段都必须有证据来源与逐字 quote；
   没有证据时字段写 not_reported / null，并进入 uncertainty 或 pending_human，
   **不**为无证据字段伪造 claim。
3. 确定性：同一输入（含同一 decisions.json）重跑，除时间戳与运行轨迹外
   结果逐字节一致；字典按固定顺序写入，列表按相对路径排序。
4. 分级降级：缺 pdftotext、缺文本层、坏编码、不可读文件都如实记录，不崩溃。

本模块不 import 任何第三方库。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat as stat_mod
import subprocess
import time
import unicodedata

SCHEMA_VERSION = "2.1.0"

# 单文件文本读取上限（字节）；超限截断并记录，不读入整个超大文件。
TEXT_MAX_BYTES = 2 * 1024 * 1024

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

# 位于 /input 根目录、属于「任务控制文件」而非科研材料的文件。
CONTROL_FILES = {"case.json", "task.md"}

# 有意义的科研资料扩展名（用于 file_type 与 document_type 初判）。
EXT_FILE_TYPE = {
    ".pdf": "pdf",
    ".bib": "bibtex",
    ".ris": "ris",
    ".json": "json",
    ".csv": "csv",
    ".tsv": "tsv",
    ".md": "markdown",
    ".txt": "text",
    ".tex": "latex",
    ".doc": "doc",
    ".docx": "docx",
    ".xls": "xls",
    ".xlsx": "xlsx",
    ".ppt": "ppt",
    ".pptx": "pptx",
    ".zip": "archive",
    ".tar": "archive",
    ".gz": "archive",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".tif": "image",
    ".tiff": "image",
    ".svg": "image",
    ".ipynb": "notebook",
    ".py": "code",
    ".r": "code",
}

DOC_TYPE_BY_EXT = {
    "bibtex": "bibliography",
    "ris": "bibliography",
    "csv": "dataset",
    "tsv": "dataset",
    "json": "dataset",
    "markdown": "notes",
    "text": "notes",
    "latex": "manuscript",
    "notebook": "code",
    "code": "code",
    "archive": "archive",
    "image": "scanned",
    "doc": "document",
    "docx": "document",
    "xls": "dataset",
    "xlsx": "dataset",
    "ppt": "document",
    "pptx": "document",
    "pdf": "unknown",  # PDF 需结合文本/decisions 判定
}

# 受控 document_type 词表（decisions 必须落在词表内，否则降级为 unknown）。
DOC_TYPE_VOCAB = {
    "journal_article", "preprint", "conference_paper", "thesis",
    "book", "book_chapter", "review", "dataset", "supplementary",
    "report", "notes", "bibliography", "scanned", "document",
    "code", "archive", "manuscript", "unknown",
}

# 文件名中可提取的年份模式（仅作为强信号降级线索）。
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
ARXIV_RE = re.compile(r"arxiv[:\-_]?(\d{4}\.\d{4,5})", re.IGNORECASE)
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def find_pdftotext():
    return shutil.which("pdftotext")


def sha256_file(path):
    """流式计算 SHA-256；读取失败返回 None。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def safe_read_text(path):
    """按 utf-8-sig → utf-8 → latin-1 容错读取；返回 (text, errors)。

    超过 TEXT_MAX_BYTES 截断并记录；读取失败返回 (None, [reason])。
    """
    errors = []
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, ["stat failed: %s" % e]
    if size > TEXT_MAX_BYTES:
        errors.append("truncated: size %d > %d" % (size, TEXT_MAX_BYTES))
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                text = f.read(TEXT_MAX_BYTES)
            return text, errors
        except UnicodeDecodeError:
            continue
        except OSError as e:
            return None, errors + ["read failed: %s" % e]
    # 最后的兜底：errors="replace" 至少拿到内容，并如实记录坏编码。
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(TEXT_MAX_BYTES)
        errors.append("decoded with replacement characters (bad encoding)")
        return text, errors
    except OSError as e:
        return None, errors + ["read failed: %s" % e]


def jwrite(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# BibTeX / RIS 解析（仅标准库，容错）
# --------------------------------------------------------------------------- #

def _strip_tex_braces(s):
    # 去掉最常见的 {...} 包裹与 TeX 转义 \{ \} 等。
    s = s.replace(r"\{", "{").replace(r"\}", "}")
    s = s.replace(r"\_", "_").replace(r"\&", "&").replace(r"\%", "%")
    s = s.replace(r"\#", "#")
    return s


def parse_bibtex(text):
    """解析 BibTeX 文本，返回 [{key, type, fields:{...}}]；容错、可重复。"""
    entries = []
    # 找到 @type{ key, fields }，字段值可为 {..} 或 ".."。
    body = re.sub(r"(?s)%.*?(\n|$)", "\n", text)  # 去掉注释行
    pos = 0
    while True:
        m = re.search(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", body[pos:])
        if not m:
            break
        entry_type = m.group(1).lower()
        key = m.group(2)
        start = pos + m.end()
        # 简单扫描到第一个顶级 '}' 或 '@' 边界。
        end = body.find("\n}", start)
        if end < 0:
            end = len(body)
        chunk = body[start:end]
        fields = {}
        for fm in re.finditer(
            r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"((?:[^\"\\]|\\.)*)\")",
            chunk, re.DOTALL):
            name = fm.group(1).lower()
            value = fm.group(2) if fm.group(2) is not None else fm.group(3)
            if value is not None:
                fields[name] = _strip_tex_braces(value).strip()
        if key or fields:
            entries.append({"key": key, "type": entry_type, "fields": fields})
        pos += end + 1
    return entries


def parse_ris(text):
    """解析 RIS 文本，返回 [{key, type, fields:{...}}]（TI/AU/PY/JO/DO 等）。"""
    entries = []
    cur = None
    for line in text.splitlines():
        if len(line) < 6 or line[2:4] != "  ":
            continue
        tag = line[:2].strip()
        val = line[6:].strip()
        if tag == "TY":
            cur = {"key": "", "type": val, "fields": {}, "authors": []}
            entries.append(cur)
            continue
        if cur is None:
            continue
        tl = tag.lower()
        if tl == "er":
            cur = None
            continue
        if tl == "au":
            cur["authors"].append(val)
        elif tl == "ti":
            cur["fields"]["title"] = (cur["fields"].get("title", "") + " " + val).strip()
        elif tl == "py":
            m = YEAR_RE.search(val)
            if m:
                cur["fields"]["year"] = m.group(1)
        elif tl in ("jo", "jf", "ja"):
            cur["fields"]["journal"] = val
        elif tl == "do":
            cur["fields"]["doi"] = val
        elif tl == "kw":
            cur["fields"].setdefault("keywords", []).append(val)
    out = []
    for e in entries:
        fields = dict(e["fields"])
        if e["authors"]:
            fields["author"] = " and ".join(e["authors"])
        if fields:
            out.append({"key": e["key"], "type": e["type"].lower(), "fields": fields})
    return out


# --------------------------------------------------------------------------- #
# 文本归一 / 命名
# --------------------------------------------------------------------------- #

def normalize_title(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = s.lower()
    s = re.sub(r"[\s\-—–_:;/\\.,()\[\]{}]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def first_author_surname(authors):
    """从作者串取第一作者姓氏，用于命名模板；失败返回 ''。"""
    if not authors:
        return ""
    if isinstance(authors, list):
        authors = authors[0] if authors else ""
    if not isinstance(authors, str):
        authors = str(authors)
    first = authors.split(" and ")[0].split(",")[0].strip()
    if "," in (authors.split(" and ")[0]):
        first = authors.split(" and ")[0].split(",")[0].strip()
    parts = [p for p in re.split(r"[\s,]+", first) if p]
    if not parts:
        return ""
    surname = parts[-1] if "," not in authors.split(" and ")[0] else parts[0]
    # ASCII 折叠，保留字母数字与连字符。
    folded = unicodedata.normalize("NFKD", surname)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = re.sub(r"[^A-Za-z0-9\-]", "", folded)
    return folded or surname


def sanitize_segment(s):
    if not s:
        return "unknown"
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s)
    s = re.sub(r"\s+", " ", s).strip().strip(".")
    return s[:80] or "unknown"


def build_final_name(metadata, ext):
    """命名模板：FirstAuthor-Year-ShortTitle；缺字段降级到 sha 短码。"""
    author = first_author_surname(metadata.get("authors")) or "unknown"
    year = str(metadata.get("year") or "nd")
    title = normalize_title(metadata.get("title") or "")
    title = re.sub(r"\s+", " ", title).strip()
    title = sanitize_segment(title)[:60]
    if not title or title == "unknown":
        digest = metadata.get("sha256", "00000000000000000000000000000000")
        title = digest[:10]
    name = "%s-%s-%s" % (author, year, title)
    name = sanitize_segment(name)[:120]
    ext = ext.lower() if ext else ""
    if ext and not name.endswith(ext):
        name += ext
    return name


# --------------------------------------------------------------------------- #
# 盘点 / 文本抽取
# --------------------------------------------------------------------------- #

def walk_inventory(input_dir):
    """递归盘点 /input，返回按 relpath 排序的文件条目。"""
    items = []
    base = os.path.abspath(input_dir)
    for root, dirs, files in os.walk(base):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, base).replace("\\", "/")
            st = None
            readable = os.access(full, os.R_OK)
            writable = os.access(full, os.W_OK)
            try:
                st = os.stat(full)
            except OSError as e:
                st = None
            digest = sha256_file(full)
            ext = os.path.splitext(name)[1].lower()
            items.append({
                "relpath": rel,
                "abspath": full,
                "name": name,
                "ext": ext,
                "file_type": EXT_FILE_TYPE.get(ext, "other"),
                "size": st.st_size if st else None,
                "mtime": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(st.st_mtime)) if st else None,
                "mode": stat_mod.filemode(st.st_mode) if st else None,
                "readable": readable,
                "writable": writable,
                "sha256": digest,
                "stat_error": None if st else "stat failed",
                "control": rel in CONTROL_FILES,
            })
    items.sort(key=lambda x: x["relpath"])
    return items


def extract_texts(materials, work_text_dir, degradations):
    """为每个材料抽取文本层；PDF 用 pdftotext，其余直接读。

    结果直接写回各条目：text_path / has_text_layer / text_errors。
    """
    pdftotext = find_pdftotext()
    for item in materials:
        digest = item.get("sha256") or "no-hash"
        if item["file_type"] == "pdf":
            if not pdftotext:
                item["has_text_layer"] = False
                item["text_errors"] = ["pdftotext not available"]
                degradations.append({"source": item["relpath"],
                                     "reason": "pdftotext not available; PDF text layer not extracted"})
                continue
            out_txt = os.path.join(work_text_dir, digest + ".txt")
            try:
                with open(out_txt, "w", encoding="utf-8") as out:
                    subprocess.run(
                        [pdftotext, "-layout", item["abspath"], "-"],
                        stdout=out, stderr=subprocess.DEVNULL,
                        check=False, timeout=120)
            except (OSError, subprocess.SubprocessError) as e:
                item["has_text_layer"] = False
                item["text_errors"] = ["pdftotext failed: %s" % e]
                continue
            text, errs = safe_read_text(out_txt)
            item["text_path"] = out_txt
            item["text_errors"] = errs
            item["has_text_layer"] = bool(text and text.strip())
            if not item["has_text_layer"]:
                item.setdefault("text_errors", []).append("empty text layer (scanned image?)")
            continue
        # 非 PDF：读文本（二进制文件读失败即降级）。
        text, errs = safe_read_text(item["abspath"])
        item["text_errors"] = errs
        if text is None:
            item["has_text_layer"] = False
            continue
        item["has_text_layer"] = bool(text.strip())
        if not item["has_text_layer"]:
            item.setdefault("text_errors", []).append("empty text content")
    return materials


# --------------------------------------------------------------------------- #
# decisions 载入与校验
# --------------------------------------------------------------------------- #

def load_decisions(path):
    data = read_json(path)
    if not isinstance(data, dict):
        return None, "decisions.json invalid or missing"
    entries = data.get("entries", data.get("decisions", []))
    if not isinstance(entries, list):
        return None, "decisions.entries not a list"
    return entries, None


def validate_decision(entry, subject_set, text_of):
    """校验单条 decision，返回 (ok, warnings)。claim 无证据即拒绝。"""
    warnings = []
    subject = entry.get("subject")
    if subject not in subject_set:
        return False, ["subject %r not in inventory" % (subject,)]
    claims = entry.get("claims", [])
    if not isinstance(claims, list):
        claims = []
    good_claims = []
    for c in claims:
        if not isinstance(c, dict):
            warnings.append("claim not a dict, dropped")
            continue
        loc = c.get("locator")
        q = c.get("quote")
        if not loc or not q or q == "not_reported" or not str(q).strip():
            warnings.append("claim %r lacks locator/quote, dropped" % (c.get("field")))
            continue
        c["locator"] = str(loc)
        c["quote"] = str(q)
        # 若抽取文本可用，尝试核对 quote 是否为原文子串；否则标 unverified。
        text = text_of.get(subject)
        if text is not None and str(q) not in text:
            c["verified"] = False
            c.setdefault("note", "")
            c["note"] += " quote not found in extracted text"
        else:
            c.setdefault("verified", True)
        good_claims.append(c)
    if not good_claims:
        return False, warnings + ["no evidenced claims for %r" % (subject,)]
    entry["claims"] = good_claims
    return True, warnings


# --------------------------------------------------------------------------- #
# 元数据合并
# --------------------------------------------------------------------------- #

def metadata_from_filename(name):
    """从文件名提取强信号（年份 / arxiv / doi），返回 dict；无则空。"""
    out = {}
    m = YEAR_RE.search(name)
    if m:
        out["year"] = m.group(1)
    m = ARXIV_RE.search(name)
    if m:
        out["arxiv_id"] = m.group(1)
    m = DOI_RE.search(name)
    if m:
        out["doi"] = m.group(0).rstrip(".,;")
    return out


def merge_metadata(item, bib_by_title, bib_by_key, decisions_entry):
    """合并 metadata：decisions > BibTeX 标题/键匹配 > 文件名强信号。

    返回 (metadata, claims_from_sources)。claims 均带 locator+quote。
    """
    metadata = {}
    claims = []
    rel = item["relpath"]

    # 1) 文件名强信号（低优先级）。
    fname_meta = metadata_from_filename(item["name"])
    for k, v in fname_meta.items():
        metadata.setdefault(k, v)
        claims.append({"field": "metadata." + k, "value": v, "basis": "filename",
                       "locator": rel, "quote": item["name"],
                       "method": "regex", "confidence": "low", "verified": True,
                       "note": "filename-derived strong signal"})

    # 2) BibTeX / RIS 标题或键匹配（中优先级）。
    bib = None
    stem = os.path.splitext(item["name"])[0]
    if stem in bib_by_key:
        bib = bib_by_key[stem]
    elif item["file_type"] in ("bibtex", "ris"):
        pass  # bib/ris 文件本身是元数据来源，不给自己匹配
    else:
        dtitle = normalize_title((decisions_entry or {}).get("metadata", {}).get("title", ""))
        if dtitle and dtitle in bib_by_title:
            bib = bib_by_title[dtitle]
        else:
            for cand in bib_by_title.values():
                # 归一化后前缀匹配，防止标题标点差异。
                if cand.get("fields", {}).get("title") and \
                        normalize_title(cand["fields"]["title"]) == dtitle:
                    bib = cand
                    break
    if bib:
        fields = bib.get("fields", {})
        fmap = {"title": "title", "author": "authors", "year": "year",
                "journal": "journal", "booktitle": "journal", "doi": "doi",
                "eprint": "arxiv_id"}
        bib_loc = "%s::%s" % (bib.get("source", rel), bib.get("key", ""))
        bib_quote = json.dumps(fields, ensure_ascii=False)[:500]
        for src, dst in fmap.items():
            v = fields.get(src)
            if v is None:
                continue
            metadata[dst] = v
            claims.append({"field": "metadata." + dst, "value": v,
                           "basis": "bibtex" if bib.get("type") else "ris",
                           "locator": bib_loc, "quote": bib_quote,
                           "method": "bibliographic-match", "confidence": "high",
                           "verified": True, "note": "matched bibliography entry"})

    # 3) decisions（有证据的字段最高优先级；无证据不覆盖已有的 bib/文件名证据）。
    if decisions_entry:
        dm = decisions_entry.get("metadata") or {}
        for k, v in dm.items():
            if v is None or v == "":
                continue
            # 归一：authors 列表 → "A and B"；year → 字符串；其余保持。
            if k in ("authors", "author") and isinstance(v, list):
                v = " and ".join(str(x) for x in v)
                k = "authors"
            if k in ("year", "date") and isinstance(v, (int, float)):
                v = str(int(v))
            if k == "author":
                k = "authors"
            # 用 decision claim 的 locator+quote 作为证据。
            dc = next((c for c in decisions_entry.get("claims", [])
                       if c.get("field") == "metadata." + k), None)
            if dc:
                metadata[k] = v
                claims.append({"field": "metadata." + k, "value": v,
                               "basis": dc.get("basis", "decisions"),
                               "locator": dc.get("locator", rel),
                               "quote": dc.get("quote", ""),
                               "method": dc.get("method", "agent-extracted"),
                               "confidence": dc.get("confidence", "medium"),
                               "verified": dc.get("verified", True),
                               "note": dc.get("note", "agent decision with evidence")})
            elif k not in metadata:
                # 无既有证据才采纳，并标 unverified + 待人工。
                metadata[k] = v
                claims.append({"field": "metadata." + k, "value": v,
                               "basis": "decisions", "locator": rel,
                               "quote": item["name"],
                               "method": "agent-declared", "confidence": "low",
                               "verified": False,
                               "note": "decision value lacks separate quote; verify manually"})
            # else：已有 bib/文件名证据，不降级覆盖。
    return metadata, claims


# --------------------------------------------------------------------------- #
# 去重 / 版本
# --------------------------------------------------------------------------- #

def compute_duplicates(materials):
    """SHA-256 字节级去重：同一哈希的第一份为保留件，其余标 duplicate_of。"""
    by_hash = {}
    for item in materials:
        h = item.get("sha256")
        if not h:
            continue
        by_hash.setdefault(h, []).append(item["relpath"])
    dup_of = {}
    for h, paths in by_hash.items():
        if len(paths) > 1:
            keeper = paths[0]
            for p in paths[1:]:
                dup_of[p] = keeper
    return dup_of


def compute_versions(materials, dup_of):
    """版本聚合（并查集）：DOI 相同 / arXiv 相同 / 标题+第一作者+年份 相同
    任一命中即同组；组可跨准则合并（如预印本 arXiv 与正式版 DOI 不同）。"""
    items = [m for m in materials if m["relpath"] not in dup_of]
    by_rel = {m["relpath"]: m for m in items}
    parent = {m["relpath"]: m["relpath"] for m in items}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    doi_map, arxiv_map, tay_map = {}, {}, {}
    for m in items:
        mm = m.get("metadata", {})
        if mm.get("doi"):
            doi_map.setdefault(str(mm["doi"]).lower(), []).append(m["relpath"])
        if mm.get("arxiv_id"):
            arxiv_map.setdefault(str(mm["arxiv_id"]).lower(), []).append(m["relpath"])
        if mm.get("title") and mm.get("year") and mm.get("authors"):
            k = (normalize_title(str(mm["title"])), str(mm["year"]),
                 first_author_surname(mm["authors"]))
            tay_map.setdefault(k, []).append(m["relpath"])
    for mp in (doi_map, arxiv_map, tay_map):
        for paths in mp.values():
            for p in paths[1:]:
                union(paths[0], p)

    buckets = {}
    for m in items:
        buckets.setdefault(find(m["relpath"]), []).append(m["relpath"])
    groups = {}
    gid = 0
    for root in sorted(buckets):
        paths = sorted(buckets[root])
        if len(paths) <= 1:
            continue
        gid += 1
        # basis：优先共享 DOI，其次 arXiv，否则标题+作者+年份。
        all_doi = {str(by_rel[p].get("metadata", {}).get("doi", "")).lower() for p in paths}
        all_arxiv = {str(by_rel[p].get("metadata", {}).get("arxiv_id", "")).lower() for p in paths}
        if all_doi and len(all_doi) == 1:
            basis = "doi"
        elif all_arxiv and len(all_arxiv) == 1:
            basis = "arxiv"
        else:
            basis = "tay"
        groups["v%03d" % gid] = {"basis": basis, "paths": paths, "roles": {}}
    return groups


def assign_version_role(item, group):
    """在版本组内给出保留/归档角色。返回 (role, note)。"""
    m = item.get("metadata", {})
    doi = bool(m.get("doi"))
    journal = bool(m.get("journal"))
    arxiv = bool(m.get("arxiv_id"))
    if group["basis"] == "doi":
        if journal:
            return "published", "has journal + DOI"
        return "revision", "shares DOI; role needs manual check"
    if group["basis"] == "arxiv":
        if not journal and arxiv:
            return "preprint", "arXiv id without journal"
        if journal:
            return "published", "arXiv id with journal"
        return "revision", "shares arXiv id; role needs manual check"
    if group["basis"] == "tay":
        if journal and not arxiv:
            return "published", "journal without arXiv"
        if arxiv and not journal:
            return "preprint", "arXiv without journal"
        return "revision", "title+author+year match; role needs manual check"
    return "keep", "single copy"


# --------------------------------------------------------------------------- #
# 证据构建
# --------------------------------------------------------------------------- #

def build_claims(materials, dup_of, groups, decisions_map, degradations):
    """构建 evidence_map.claims，只包含有真实证据（非空 locator+quote）的结论。"""
    claims = []
    by_subject = {}
    conflicts = []
    cid = [0]

    def add(subject, claim_text, field, value, basis, locator, quote,
            method, confidence, verified, note=""):
        cid[0] += 1
        c = {"claim_id": "c%04d" % cid[0], "claim": claim_text, "subject": subject,
             "field": field, "value": value, "basis": basis, "locator": locator,
             "quote": quote, "method": method, "confidence": confidence,
             "verified": bool(verified), "note": note}
        claims.append(c)
        by_subject.setdefault(subject, []).append(c["claim_id"])
        return c["claim_id"]

    for item in materials:
        rel = item["relpath"]
        # 身份 / 类型 / 权限：以文件自身与 stat 为证据。
        add(rel, "file type is %s" % item["file_type"], "file_type",
            item["file_type"], "extension", rel, item["ext"],
            "extension", "high", True)
        if item.get("sha256"):
            add(rel, "sha256 of source file", "sha256", item["sha256"],
                "sha256", rel, item["sha256"], "hash", "high", True)
        if item.get("mode"):
            add(rel, "permissions/mode", "permissions.mode", item["mode"],
                "stat", rel, "mode=%s" % item["mode"], "stat", "high", True,
                "readable=%s writable=%s" % (item["readable"], item["writable"]))
        # 文本层（有真实文本才 claim）。
        if item.get("has_text_layer") and item.get("text_path"):
            txt, _ = safe_read_text(item["text_path"])
            if txt:
                quote = txt.strip().splitlines()[0][:200] if txt.strip() else ""
                if quote:
                    add(rel, "text layer present", "has_text_layer", True,
                        "pdf_text" if item["file_type"] == "pdf" else "text",
                        rel, quote, "text-extraction", "high", True)
        # 元数据 claims（来源合并时已带 quote）。
        for c in item.get("meta_claims", []):
            add(rel, "%s is %r" % (c["field"], c["value"]), c["field"],
                c["value"], c["basis"], c["locator"], c["quote"],
                c["method"], c.get("confidence", "medium"),
                c.get("verified", True), c.get("note", ""))
        # 分类 claims（document_type / topic / tags，来自 decisions）。
        dec = decisions_map.get(rel)
        if dec:
            dt = dec.get("document_type")
            if dt:
                add(rel, "document_type is %s" % dt, "document_type", dt,
                    "decisions", dec.get("locator") or rel,
                    dec.get("quote") or item["name"], "agent-declared",
                    dec.get("confidence", "medium"), dec.get("verified", True))
            topic = dec.get("topic")
            if topic:
                add(rel, "topic is %s" % topic, "topic", topic, "decisions",
                    dec.get("locator") or rel, dec.get("quote") or item["name"],
                    "agent-declared", dec.get("confidence", "medium"),
                    dec.get("verified", True))
            for t in dec.get("tags") or []:
                add(rel, "tag %s" % t, "tag", t, "decisions",
                    dec.get("locator") or rel, dec.get("quote") or item["name"],
                    "agent-declared", "medium", dec.get("verified", True))
        # 去重 claim。
        if rel in dup_of:
            keeper = dup_of[rel]
            add(rel, "duplicate of %s" % keeper, "duplicate_of", keeper,
                "sha256", rel, item.get("sha256", ""), "hash", "high", True,
                "byte-identical to %s" % keeper)
        # 版本 claim。
        for gid, g in groups.items():
            if rel in g["paths"]:
                role, note = assign_version_role(item, g)
                add(rel, "version role %s in group %s" % (role, gid),
                    "version.role", role, "rule" if g["basis"] == "tay" else g["basis"],
                    "%s::%s" % (gid, rel), json.dumps(g, ensure_ascii=False)[:300],
                    "version-aggregation", "medium", True, note)
    # 冲突检测：同一 subject+field 出现多个不同 value 时标记。
    # 多值字段（标签/关键词）不视为冲突，同一 subject 可合法带多个标签。
    MULTI_VALUE_FIELDS = {"tag", "tags", "keyword", "keywords"}
    seen = {}
    for c in claims:
        if c["field"] in MULTI_VALUE_FIELDS:
            continue
        k = (c["subject"], c["field"])
        if k in seen and seen[k][1] != c["value"]:
            conflicts.append({"subject": c["subject"], "field": c["field"],
                              "values": [seen[k][1], c["value"]],
                              "claim_ids": [seen[k][0], c["claim_id"]]})
        else:
            seen[k] = (c["claim_id"], c["value"])
    return claims, by_subject, conflicts


# --------------------------------------------------------------------------- #
# 目录计划与落盘
# --------------------------------------------------------------------------- #

def plan_destinations(materials, dup_of, groups, hierarchy_dims):
    """计算每个文件的 destination / final_name，处理同名冲突。"""
    used = {}
    plans = {}
    for item in materials:
        rel = item["relpath"]
        m = item.get("metadata", {})
        dec = item.get("decision") or {}
        dt = dec.get("document_type") or DOC_TYPE_BY_EXT.get(item["file_type"], "unknown")
        if dt not in DOC_TYPE_VOCAB:
            dt = "unknown"
        topic = dec.get("topic") or item.get("topic") or "uncategorized"
        year = str(m.get("year") or "undated")
        seg = {
            "document_type": sanitize_segment(dt),
            "topic": sanitize_segment(topic),
            "year": sanitize_segment(year),
            "type": sanitize_segment(item["file_type"]),
        }
        parts = [seg.get(d, seg.get("document_type", "unknown")) for d in hierarchy_dims]
        dest_dir = "/".join(parts) or "unknown"
        final_name = build_final_name(dict(m, sha256=item.get("sha256")), item["ext"])
        # 目录内同名冲突 → -2 / -3 后缀。
        key = dest_dir + "/" + final_name
        n = used.get(key, 0)
        if n:
            stem, ext = os.path.splitext(final_name)
            final_name = "%s-%d%s" % (stem, n + 1, ext)
            key = dest_dir + "/" + final_name
        used[key] = n + 1
        plans[rel] = {"destination": dest_dir, "final_name": final_name,
                      "document_type": dt, "topic": topic,
                      "duplicate_of": dup_of.get(rel)}
    return plans


def apply_plan(materials, plans, library_dir):
    """复制到 /app/output/library/；返回 (operations, rollback)。绝不修改 /input。"""
    operations = []
    rollback = []
    for item in materials:
        rel = item["relpath"]
        plan = plans[rel]
        if rel in plans and plan.get("duplicate_of"):
            op = {"op": "archive_duplicate", "source": rel,
                  "duplicate_of": plan["duplicate_of"],
                  "status": "planned", "reason": "byte-identical duplicate"}
            operations.append(op)
            continue
        dst_dir = os.path.join(library_dir, *plan["destination"].split("/"))
        dst = os.path.join(dst_dir, plan["final_name"])
        os.makedirs(dst_dir, exist_ok=True)
        src = item["abspath"]
        if not os.path.isfile(src):
            operations.append({"op": "copy", "source": rel,
                               "destination": os.path.relpath(dst, library_dir).replace("\\", "/"),
                               "status": "skipped", "reason": "source missing"})
            continue
        if os.path.exists(dst):
            # 幂等：同内容目标已存在 → 不再复制、不覆盖。
            if os.path.getsize(dst) == item.get("size") and \
                    sha256_file(dst) == item.get("sha256"):
                operations.append({"op": "copy", "source": rel,
                                   "destination": os.path.relpath(dst, library_dir).replace("\\", "/"),
                                   "status": "already_present", "reason": "idempotent"})
                continue
        try:
            shutil.copy2(src, dst)
            status = "copied"
            rollback.append(dst)
        except OSError as e:
            status = "skipped"
            operations.append({"op": "copy", "source": rel,
                               "destination": os.path.relpath(dst, library_dir).replace("\\", "/"),
                               "status": "skipped", "reason": "copy failed: %s" % e})
            continue
        operations.append({"op": "copy", "source": rel,
                           "destination": os.path.relpath(dst, library_dir).replace("\\", "/"),
                           "status": status, "sha256": item.get("sha256")})
    return operations, rollback


# --------------------------------------------------------------------------- #
# 结果装配
# --------------------------------------------------------------------------- #

def build_catalog(materials, plans, groups, dup_of):
    catalog = {}
    for item in materials:
        rel = item["relpath"]
        plan = plans.get(rel, {})
        role = None
        for gid, g in groups.items():
            if rel in g["paths"]:
                role, note = assign_version_role(item, g)
                break
        catalog[rel] = {
            "source": rel,
            "sha256": item.get("sha256"),
            "size": item.get("size"),
            "file_type": item.get("file_type"),
            "document_type": plan.get("document_type", "unknown"),
            "topic": plan.get("topic", "uncategorized"),
            "tags": (item.get("decision") or {}).get("tags", []),
            "metadata": item.get("metadata", {}),
            "hierarchy_path": plan.get("destination"),
            "destination": (plan.get("destination", "") + "/" + plan.get("final_name", "")) if plan else "",
            "final_name": plan.get("final_name"),
            "duplicate_of": dup_of.get(rel),
            "version": {"group_id": next((gid for gid, g in groups.items() if rel in g["paths"]), None),
                        "role": role},
            "permissions": {"readable": item.get("readable"), "writable": item.get("writable"),
                            "mode": item.get("mode")},
            "has_text_layer": item.get("has_text_layer"),
            "text_errors": item.get("text_errors", []),
        }
    return catalog


def build_coverage(materials, catalog, dup_of, groups):
    """六类要素覆盖统计：文件类型/元数据/目录层级/重复/版本/权限与来源。"""
    n = len(materials)
    def ratio(pred):
        return sum(1 for m in materials if pred(m)) if n else 0
    return {
        "total_files": n,
        "file_type": n,
        "metadata_fields": sum(1 for m in materials if m.get("metadata")),
        "hierarchy_assigned": sum(1 for m in materials if catalog[m["relpath"]].get("destination")),
        "duplicates_identified": sum(1 for m in materials if m["relpath"] in dup_of),
        "version_groups": len(groups),
        "permissions_and_source": n,
        "unclassified": ratio(lambda m: catalog[m["relpath"]].get("document_type") in ("unknown", None)),
    }


def determine_status(materials, catalog, failures, dup_of, coverage):
    if not materials:
        return "insufficient_evidence"
    has_failure = any(failures.values())
    has_unclassified = coverage.get("unclassified", 0) > 0
    has_missing = any(not m.get("metadata") for m in materials)
    has_no_text = any(m.get("has_text_layer") is False for m in materials)
    if has_failure or has_unclassified or has_missing or has_no_text:
        return "partial"
    return "ok"


# --------------------------------------------------------------------------- #
# 顶层管线
# --------------------------------------------------------------------------- #

def run_pipeline(input_dir, output_dir, work_dir, hierarchy_dims, decisions_path, apply):
    """执行完整管线，返回 result dict（供 main.py 写入 result.json）。"""
    t0 = time.time()
    result = {
        "case_id": "unknown",
        "library": {}, "evidence": {}, "operations": [], "failures": {},
        "status": "partial", "sources": [], "uncertainty": {},
        "pending_human": [], "change_log": [], "errors": [],
        "degradations": [], "runtime": {},
    }
    degradations = result["degradations"]
    errors = result["errors"]
    change_log = result["change_log"]
    work_text = os.path.join(work_dir, "text")
    os.makedirs(work_text, exist_ok=True)

    # 0) 读契约（main.py 已做，这里再兜底）。
    case_path = os.path.join(input_dir, "case.json")
    case = read_json(case_path)
    if isinstance(case, dict):
        result["case_id"] = (case.get("case_id") or case.get("id")
                             or case.get("challenge_id") or "unknown")
    if os.path.isfile(case_path):
        if case is None:
            degradations.append({"source": "case.json",
                                 "reason": "unreadable or invalid JSON; fallback to default contract"})
    else:
        degradations.append({"source": "case.json",
                             "reason": "not found; fallback to default contract"})

    # 1) 盘点。
    inventory = walk_inventory(input_dir)
    materials = [i for i in inventory if not i["control"]]
    jwrite(inventory, os.path.join(work_dir, "inventory.json"))
    change_log.append({"ts": now_iso(), "event": "inventory",
                       "detail": "%d files (%d materials)" % (len(inventory), len(materials))})

    if not materials:
        result["status"] = "insufficient_evidence"
        result["uncertainty"] = {"reason": "no library material files found under /input"}
        result["runtime"] = {"seconds": round(time.time() - t0, 2)}
        return result

    # 2) 抽取文本层。
    extract_texts(materials, work_text, degradations)

    # 3) 解析 BibTeX / RIS 元数据源。
    bib_by_title, bib_by_key = {}, {}
    for item in materials:
        if item["file_type"] not in ("bibtex", "ris"):
            continue
        text, _ = safe_read_text(item["abspath"])
        if not text:
            continue
        entries = parse_bibtex(text) if item["file_type"] == "bibtex" else parse_ris(text)
        for e in entries:
            e["source"] = item["relpath"]
            e["key"] = e.get("key") or item["relpath"] + "#" + str(len(bib_by_key))
            f = e.get("fields", {})
            if f.get("title"):
                bib_by_title[normalize_title(f["title"])] = e
            if e.get("key"):
                bib_by_key[e["key"]] = e
            if f.get("doi"):
                bib_by_title.setdefault("doi:" + f["doi"].lower(), e)

    # 4) decisions 载入与校验。
    decisions_map = {}
    text_of = {}
    for item in materials:
        if item.get("text_path"):
            t, _ = safe_read_text(item["text_path"])
            if t:
                text_of[item["relpath"]] = t
    if decisions_path and os.path.isfile(decisions_path):
        entries, err = load_decisions(decisions_path)
        if err:
            degradations.append({"source": "decisions.json", "reason": err})
        else:
            subject_set = {i["relpath"] for i in materials}
            for entry in entries:
                ok, warns = validate_decision(entry, subject_set, text_of)
                if ok:
                    decisions_map[entry["subject"]] = entry
                for w in warns:
                    result["pending_human"].append({"subject": entry.get("subject"),
                                                    "reason": w})
                if not ok:
                    degradations.append({"source": "decisions.json",
                                         "reason": "entry rejected for %s" % entry.get("subject")})
    jwrite(list(decisions_map.values()), os.path.join(work_dir, "decisions_validated.json"))

    # 5) 元数据合并 + 初判分类。
    for item in materials:
        dec = decisions_map.get(item["relpath"])
        item["decision"] = dec
        item["metadata"], item["meta_claims"] = merge_metadata(
            item, bib_by_title, bib_by_key, dec)
        if dec:
            item["topic"] = dec.get("topic")

    # 6) 去重与版本。
    dup_of = compute_duplicates(materials)
    groups = compute_versions(materials, dup_of)

    # 7) 目录计划（dry-run 始终执行）。
    plans = plan_destinations(materials, dup_of, groups, hierarchy_dims)
    jwrite({"plans": plans, "duplicates": dup_of, "versions": groups},
           os.path.join(work_dir, "organization.json"))

    # 8) 证据映射。
    claims, by_subject, conflicts = build_claims(
        materials, dup_of, groups, decisions_map, degradations)

    # 9) 实际落盘（--apply 才复制）。
    operations, rollback = [], []
    library_dir = os.path.join(output_dir, "library")
    if apply:
        operations, rollback = apply_plan(materials, plans, library_dir)
        jwrite(rollback, os.path.join(work_dir, "rollback.json"))
    else:
        operations = [{"op": "copy", "source": p, "destination":
                       os.path.join(plans[p]["destination"], plans[p]["final_name"]).replace("\\", "/"),
                       "status": "planned", "reason": "dry run; use --apply to copy"}
                      for p in plans if not plans[p].get("duplicate_of")]

    # 10) 失败与不确定性。
    failures = {"skipped": [], "conflicts": [], "permission_errors": [],
                "duplicates": [], "recoveries": []}
    for item in materials:
        if item.get("readable") is False:
            failures["permission_errors"].append({"source": item["relpath"],
                                                  "reason": "not readable"})
        if item.get("has_text_layer") is False:
            failures["skipped"].append({"source": item["relpath"],
                                        "reason": "no text layer"})
    for c in conflicts:
        failures["conflicts"].append(c)
    for item in materials:
        if item["relpath"] in dup_of:
            failures["duplicates"].append({"source": item["relpath"],
                                           "duplicate_of": dup_of[item["relpath"]]})

    catalog = build_catalog(materials, plans, groups, dup_of)
    coverage = build_coverage(materials, catalog, dup_of, groups)
    status = determine_status(materials, catalog, failures, dup_of, coverage)

    # 11) sources / uncertainty / pending_human。
    sources = [{"source": i["relpath"], "sha256": i.get("sha256"), "locator": i["relpath"]}
               for i in inventory]
    uncertainty = {
        "unclassified": [m["relpath"] for m in materials
                         if catalog[m["relpath"]].get("document_type") in ("unknown", None)],
        "missing_fields": [m["relpath"] for m in materials if not m.get("metadata")],
        "no_text_layer": [m["relpath"] for m in materials if m.get("has_text_layer") is False],
        "unverified_claims": [c["claim_id"] for c in claims if not c.get("verified")],
        "has_source_conflict": bool(conflicts),
    }
    # 无证据元数据字段 → pending_human（不伪造 claim）。
    for item in materials:
        known = {"title", "authors", "year", "journal", "doi", "arxiv_id"}
        missing = sorted(known - set((item.get("metadata") or {}).keys()))
        if missing:
            result["pending_human"].append({"subject": item["relpath"],
                                            "reason": "metadata fields without evidence: " + ",".join(missing)})

    evidence_map = {"schema_version": SCHEMA_VERSION, "claims": claims,
                    "by_subject": by_subject, "conflicts": conflicts}
    hashes = {}
    for item in materials:
        if item.get("sha256"):
            hashes.setdefault(item["sha256"], []).append(item["relpath"])
    evidence = {"hashes": hashes,
                "permissions": {i["relpath"]: {"readable": i.get("readable"),
                                               "writable": i.get("writable")}
                                for i in inventory},
                "locators": [{"source": i["relpath"], "locator": i["relpath"]}
                             for i in inventory],
                "evidence_map": evidence_map, "conflicts": conflicts}
    library = {"catalog": catalog,
               "hierarchy": hierarchy_dims,
               "metadata": {m["relpath"]: m.get("metadata", {}) for m in materials},
               "versions": [{"group_id": gid, **g} for gid, g in groups.items()],
               "evidence_map": evidence_map,
               "coverage": coverage}

    result.update({
        "library": library, "evidence": evidence, "operations": operations,
        "failures": failures, "status": status, "sources": sources,
        "uncertainty": uncertainty,
        "change_log": change_log + [{"ts": now_iso(), "event": "finalize",
                                     "detail": "status=%s" % status}],
        "errors": errors, "degradations": degradations,
        "runtime": {"seconds": round(time.time() - t0, 2)},
    })
    return result
