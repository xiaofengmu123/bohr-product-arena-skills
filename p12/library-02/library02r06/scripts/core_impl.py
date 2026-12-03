#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-library-organizer 的确定性核心实现（仅 Python 标准库）。

设计取舍（本版重点：结构化中间表示与可复核）
--------------------------------------------------
把一次整理拆成五个可独立打开、可 diff、可回滚的中间层：

  inventory   事实层：文件/目录/权限/大小/哈希/编码/文本层（纯观测，不判断）
  decisions   语义层：类型/元数据/标签/版本角色的判定，每条带 locator + quote
  plan        操作层：由事实 + 语义推导的复制/去重/归档计划，执行前可逐条复核
  rollback    执行层：实际创建了哪些目标文件，删除即可回滚
  verify      核对层：重扫输出，把每个目标文件按 SHA-256 映射回输入，闭环审计

每个操作的 state 为 planned -> executed -> verified；任何一层均以确定性顺序
（按相对路径/ID 排序）输出，保证同一输入 + 同一 decisions.json 重跑时除时间戳外
逐字节一致。
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import unicodedata

SCHEMA_VERSION = "1.0.0"
TEXT_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_HIERARCHY = ("document_type",)

# 允许出现在目录维度里的键及其取数来源
HIERARCHY_DIMS = ("document_type", "type", "topic", "year", "kind")


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def find_pdftotext():
    names = ("pdftotext", "pdftotext.exe")
    for name in names:
        for d in os.environ.get("PATH", "").split(os.pathsep):
            if not d:
                continue
            cand = os.path.join(d, name)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    for name in names:
        cand = shutil.which(name)
        if cand:
            return cand
    return None


def _looks_like_mojibake(text: str) -> bool:
    """utf-8 下出现高频 'Ã'/'Â' 组合，通常是 GBK 内容被误读为 latin-1 后再转码。"""
    if "\ufffd" in text:
        return True
    moj = sum(text.count(c) for c in ("Ã", "Â", "ð", "å"))
    return moj > 0 and moj >= max(2, len(text) // 40)


def read_text(path: str, max_bytes: int = TEXT_MAX_BYTES):
    """按 utf-8-sig -> utf-8 -> gb18030 -> latin-1 容错读取。

    返回 (text, encoding, errors[])。latin-1 永不失败，仅作最后兜底并如实记录。
    """
    try:
        with open(path, "rb") as f:
            raw = f.read(max_bytes + 1)
    except OSError as e:
        return "", None, ["unreadable:%s" % e]
    truncated = len(raw) > max_bytes
    raw = raw[:max_bytes]
    errors = []
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, ValueError) as e:
            errors.append("%s:%s" % (enc, type(e).__name__))
            continue
        if enc in ("utf-8-sig", "utf-8") and _looks_like_mojibake(text):
            errors.append("%s:mojibake_suspected" % enc)
            continue
        if truncated:
            errors.append("truncated_at_%d_bytes" % max_bytes)
        return text, enc, errors
    text = raw.decode("latin-1")
    errors.append("fallback_latin1")
    if truncated:
        errors.append("truncated_at_%d_bytes" % max_bytes)
    return text, "latin-1", errors


def _split_top_level(text: str, sep: str = ","):
    parts, depth, buf, in_quote = [], 0, [], False
    for ch in text:
        if in_quote:
            buf.append(ch)
            if ch == '"':
                in_quote = False
            continue
        if ch == '"':
            in_quote = True
            buf.append(ch)
            continue
        if ch in "{(<":
            depth += 1
        elif ch in "})>":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


# --------------------------------------------------------------------------- #
# 文件类型 / 目录层级判定
# --------------------------------------------------------------------------- #

EXT_KIND = {
    ".pdf": "pdf", ".bib": "bibtex", ".ris": "ris", ".json": "json",
    ".md": "markdown", ".txt": "text", ".csv": "csv", ".tsv": "tsv",
    ".xml": "xml", ".doc": "doc", ".docx": "docx", ".xls": "xls",
    ".xlsx": "xlsx", ".ppt": "ppt", ".pptx": "pptx", ".tex": "latex",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".tif": "image", ".tiff": "image", ".svg": "image", ".webp": "image",
    ".zip": "archive", ".tar": "archive", ".gz": "archive", ".7z": "archive",
    ".py": "code", ".ipynb": "notebook", ".html": "html", ".htm": "html",
    ".sql": "data", ".xpt": "data", ".sav": "data",
}

TEXT_KINDS = {"pdf", "bibtex", "ris", "json", "markdown", "text", "csv",
              "tsv", "xml", "tex", "html", "latex", "code", "notebook", "data"}

DOCTYPE_FILENAME_HINTS = (
    (re.compile(r"suppl|supplement|appendix|supporting|esm|si[_ -]"), "supplementary_material"),
    (re.compile(r"thesis|dissertation|phd|master"), "thesis"),
    (re.compile(r"preprint|arxiv|unsubmitted|manuscript"), "preprint"),
    (re.compile(r"conference|proceedings|workshop|poster|iclr|neurips|icml|cvpr|"
                r"acl|emnlp|aaai|ijcai|siggraph|chi"), "conference_paper"),
    (re.compile(r"dataset|data[-_ ]?set|\.(csv|tsv|xlsx?|sql|sav|xpt)$"), "dataset"),
    (re.compile(r"note|readme|todo|memo|minutes|log"), "notes"),
)

BIBTEX_DOCTYPE = {
    "article": "journal_article", "inproceedings": "conference_paper",
    "conference": "conference_paper", "incollection": "conference_paper",
    "phdthesis": "thesis", "mastersthesis": "thesis", "thesis": "thesis",
    "book": "book", "techreport": "technical_report", "misc": "other",
    "dataset": "dataset", "software": "software",
}

RIS_DOCTYPE = {
    "JOUR": "journal_article", "CPAPER": "conference_paper",
    "CONF": "conference_paper", "THES": "thesis", "RPRT": "technical_report",
    "DATA": "dataset", "COMP": "software", "BOOK": "book",
}

RIS_TAG_MAP = {
    "TI": "title", "T1": "title", "AU": "author", "A1": "author",
    "PY": "year", "Y1": "year", "JO": "journal", "JF": "journal",
    "DO": "doi", "KW": "keywords", "AB": "abstract", "SN": "issn",
    "UR": "url", "SP": "pages", "EP": "pages",
}

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
ARXIV_RE = re.compile(r"arxiv\s*[:/]?\s*(\d{4}\.\d{4,5}(?:v\d+)?)", re.I)
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def file_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return EXT_KIND.get(ext, "other")


def normalize_title(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


# --------------------------------------------------------------------------- #
# BibTeX / RIS / DOI / arXiv 提取
# --------------------------------------------------------------------------- #

def parse_bibtex(text: str):
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^{},\s]+)\s*,", text, re.I):
        etype = m.group(1).lower()
        citekey = m.group(2).strip()
        start = m.end()
        # 条目开括号已被正则消费，故从 depth=1 起扫到条目闭括号
        depth = 1
        end = -1
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        body = text[start:end] if end > 0 else ""
        fields = {}
        for part in _split_top_level(body):
            part = part.strip().lstrip(",").strip()
            if not part or "=" not in part:
                continue
            key, _, val = part.partition("=")
            key = key.strip().lower()
            val = val.strip().strip('{}"').strip()
            if key:
                fields[key] = val
        entries.append({"entry_type": etype, "citekey": citekey, "fields": fields})
    return entries


def parse_ris(text: str):
    entries = []
    cur = None
    for line in text.splitlines():
        m = re.match(r"^([A-Z0-9]{2})\s{2}-\s?(.*)$", line.rstrip("\r\n"))
        if not m:
            continue
        tag, val = m.group(1).upper(), m.group(2)
        if tag == "TY":
            cur = {"entry_type": val.strip(), "fields": {}}
            entries.append(cur)
        elif cur is not None and tag != "ER":
            key = RIS_TAG_MAP.get(tag, tag.lower())
            if key in cur["fields"]:
                cur["fields"][key] += "; " + val
            else:
                cur["fields"][key] = val
    return entries


def extract_doi(text: str):
    m = DOI_RE.search(text or "")
    if not m:
        return None
    return m.group(0).rstrip(".,;)")


def extract_arxiv(text: str):
    m = ARXIV_RE.search(text or "")
    if not m:
        return None
    return m.group(1)


def extract_year(text: str):
    m = YEAR_RE.search(text or "")
    return m.group(1) if m else None


def parse_authors(raw: str):
    if not raw:
        return []
    parts = re.split(r"\s+and\s+", raw, flags=re.I)
    out = []
    for p in parts:
        p = p.strip().strip("{}").strip()
        if not p:
            continue
        p = re.sub(r"\s+", " ", p)
        out.append(p)
    return out


def first_author_surname(authors):
    if not authors:
        return None
    a = authors[0].strip()
    if "," in a:
        return a.split(",")[0].strip()
    parts = a.split()
    if not parts:
        return None
    return parts[-1]


# --------------------------------------------------------------------------- #
# 标签词表（轻量、有界、可复核；低置信度标签会进 pending_human）
# --------------------------------------------------------------------------- #

TAG_VOCAB = {
    "machine_learning": (re.compile(r"machine learning|deep learning|neural network|"
                                    r"transformer|cnn|rnn|lstm|gradient boost", re.I), 0.7),
    "statistics": (re.compile(r"regression|bayesian|hypothesis test|confidence interval|"
                              r"causal infer", re.I), 0.6),
    "molecular_dynamics": (re.compile(r"molecular dynamics|force field|md simulation", re.I), 0.8),
    "dft": (re.compile(r"\bdft\b|density functional", re.I), 0.8),
    "catalysis": (re.compile(r"catalys|electrocatal|catalyst", re.I), 0.7),
    "materials": (re.compile(r"perovskite|alloy|polymer|nanomaterial|2d material|graphene", re.I), 0.6),
    "battery": (re.compile(r"lithium[- ]?ion|battery|electrolyte|anode|cathode", re.I), 0.7),
    "biomedical": (re.compile(r"cancer|tumor|clinical trial|cohort|patient", re.I), 0.6),
    "genomics": (re.compile(r"genome|sequencing|rna[- ]?seq|single cell|gene expression", re.I), 0.7),
    "protein_structure": (re.compile(r"protein structure|cryo[- ]?em|alpha fold|folding", re.I), 0.7),
    "climate": (re.compile(r"climate|global warming|greenhouse|emission", re.I), 0.6),
    "epidemiology": (re.compile(r"epidemic|outbreak|transmission|infectious", re.I), 0.6),
    "optimization": (re.compile(r"optimization|integer programming|heuristic|scheduling", re.I), 0.6),
    "sensing": (re.compile(r"sensor|sensing|detection limit", re.I), 0.6),
    "imaging": (re.compile(r"microscopy|tomography|mri|ct scan|imaging", re.I), 0.6),
}

TAG_SYNONYMS = {
    "deep learning": "machine_learning", "neural networks": "machine_learning",
    "ann": "machine_learning", "md": "molecular_dynamics",
}

MAX_TAGS = 5


def extract_tags(text: str, filename: str):
    """从标题/摘要文本与文件名抽取规范化标签；返回 claim 记录列表。"""
    haystack = "%s %s" % (filename or "", text or "")
    found = []
    for canon, (pat, base_conf) in sorted(TAG_VOCAB.items()):
        m = pat.search(haystack)
        if m:
            found.append({"value": canon, "confidence": base_conf,
                          "basis": "keyword_match", "locator": "text/filename",
                          "quote": m.group(0)[:160]})
        if len(found) >= MAX_TAGS:
            break
    return found


# --------------------------------------------------------------------------- #
# 元数据启发式提取（只给强信号，其余留空不猜）
# --------------------------------------------------------------------------- #

def first_page(text: str) -> str:
    if not text:
        return ""
    return text.split("\f")[0]


def guess_title_from_pdf(text: str):
    page = first_page(text)
    lines = [ln.strip() for ln in page.splitlines() if ln.strip()]
    for ln in lines[:6]:
        words = len(ln.split())
        if words >= 4 and len(ln) >= 20 and not ln.isupper():
            return ln[:300]
    for ln in lines[:3]:
        if 3 <= len(ln.split()) <= 40:
            return ln[:300]
    return None


def extract_pdf_text(path: str, work_text_dir: str):
    """抽取 PDF 文本层。返回 (text, has_text_layer, degradation)。

    has_text_layer：True/False；工具缺失时为 None（如实降级，不猜扫描件）。
    """
    digest = sha256_file(path)
    out_path = os.path.join(work_text_dir, (digest or "unknown") + ".txt")
    if digest and os.path.isfile(out_path):
        cached = read_text(out_path)
        if cached[1]:
            return cached[0], len(cached[0].strip()) > 0, None
    pdftotext = find_pdftotext()
    if not pdftotext:
        return "", None, {"source": "pdftotext", "reason": "pdftotext not found on PATH"}
    try:
        proc = subprocess.run(
            [pdftotext, "-enc", "UTF-8", path, out_path],
            timeout=90, capture_output=True)
        if os.path.isfile(out_path):
            txt = read_text(out_path)[0]
            return txt, len(txt.strip()) > 0, None
        return "", False, {"source": path, "reason": "pdftotext produced no output"}
    except Exception as e:  # 超时/权限/损坏
        return "", None, {"source": path, "reason": "pdftotext error: %s" % e}


# --------------------------------------------------------------------------- #
# 清单（inventory）
# --------------------------------------------------------------------------- #

CONTROL_FILENAMES = {"case.json", "task.md", "challenge.json"}


def build_inventory(input_dir: str, work_dir: str):
    inventory = {"schema_version": SCHEMA_VERSION, "root": input_dir,
                 "generated_at": now_iso(), "files": [], "directories": [],
                 "control_files": []}
    degradations = []
    text_dir = os.path.join(work_dir, "text")
    os.makedirs(text_dir, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(input_dir):
        dirnames.sort()
        rel_dir = os.path.relpath(dirpath, input_dir).replace("\\", "/")
        if rel_dir != ".":
            inventory["directories"].append(rel_dir)
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            if fn.lower() in CONTROL_FILENAMES and rel_dir == ".":
                inventory["control_files"].append({
                    "name": fn, "rel_path": rel, "size": os.path.getsize(full)})
                continue
            try:
                st = os.stat(full)
            except OSError as e:
                degradations.append({"source": rel, "reason": "stat failed: %s" % e})
                continue
            if not os.path.isfile(full):
                continue
            ext = os.path.splitext(fn)[1].lower()
            kind = file_kind(full)
            entry = {
                "rel_path": rel, "name": fn, "ext": ext, "kind": kind,
                "size": st.st_size, "sha256": sha256_file(full),
                "mtime": st.st_mtime,
                "readable": os.access(full, os.R_OK),
                "writable": os.access(full, os.W_OK),
                "is_file": True, "text_errors": [],
            }
            if kind in ("pdf", "bibtex", "ris", "json", "markdown", "text",
                        "csv", "tsv", "xml", "tex", "latex", "html", "code",
                        "notebook", "data"):
                text, enc, errs = read_text(full)
                entry["encoding"] = enc
                entry["text_errors"] = errs
                if kind == "pdf":
                    txt, has_layer, deg = extract_pdf_text(full, text_dir)
                    entry["has_text_layer"] = has_layer
                    entry["text_preview"] = txt[:8000]
                    if deg:
                        degradations.append(deg)
                else:
                    entry["has_text_layer"] = True
                    entry["text_preview"] = text[:8000]
            inventory["files"].append(entry)
    inventory["files"].sort(key=lambda e: e["rel_path"])
    inventory["summary"] = {
        "total_files": len(inventory["files"]),
        "total_dirs": len(inventory["directories"]),
        "total_bytes": sum(e["size"] for e in inventory["files"]),
        "by_kind": _count_by(inventory["files"], "kind"),
        "by_ext": _count_by(inventory["files"], "ext"),
        "unreadable": sum(1 for e in inventory["files"] if not e["readable"]),
    }
    return inventory, degradations


def _count_by(entries, key):
    out = {}
    for e in entries:
        out[e.get(key) or "unknown"] = out.get(e.get(key) or "unknown", 0) + 1
    return dict(sorted(out.items()))


# --------------------------------------------------------------------------- #
# 语义层（decisions）
# --------------------------------------------------------------------------- #

def _ev(value, basis, locator, quote, method, confidence=1.0):
    if quote in (None, ""):
        confidence = min(confidence, 0.3)
        quote = "not_reported"
    return {"value": value, "basis": basis, "locator": locator, "quote": quote,
            "method": method, "confidence": round(confidence, 3),
            "verified": bool(quote and quote != "not_reported")}


def build_decisions(inventory, input_dir):
    decisions = {"schema_version": SCHEMA_VERSION, "generated_at": now_iso(),
                 "entries": {}}
    degradations = []

    # 汇总全部 bibtex / ris 元数据，供标题匹配
    bib_entries = []
    ris_entries = []
    for f in inventory["files"]:
        if f["kind"] == "bibtex":
            txt, _, errs = read_text(os.path.join(input_dir, f["rel_path"]))
            if errs:
                degradations.append({"source": f["rel_path"], "reason": "bib encoding: %s" % "; ".join(errs)})
            for b in parse_bibtex(txt):
                b["source"] = f["rel_path"]
                bib_entries.append(b)
        elif f["kind"] == "ris":
            txt, _, errs = read_text(os.path.join(input_dir, f["rel_path"]))
            if errs:
                degradations.append({"source": f["rel_path"], "reason": "ris encoding: %s" % "; ".join(errs)})
            for e in parse_ris(txt):
                e["source"] = f["rel_path"]
                ris_entries.append(e)

    for f in inventory["files"]:
        full = os.path.join(input_dir, f["rel_path"])
        d = {"rel_path": f["rel_path"], "sha256": f["sha256"], "fields": {}, "tags": []}
        text = f.get("text_preview") or ""

        # --- 类型判定 ---
        doctype = _classify_doctype(f, text, bib_entries, ris_entries)
        d["fields"]["doc_type"] = doctype

        # --- 元数据：先 BibTeX/RIS 标题匹配，再 PDF 首行 ---
        meta = _build_meta(f, text, bib_entries, ris_entries, full)
        for key in ("title", "authors", "year", "journal", "doi", "arxiv"):
            d["fields"][key] = meta[key]

        # --- 标签 ---
        d["tags"] = extract_tags(text, f["name"])

        # --- 版本角色 ---
        d["fields"]["version_role"] = _classify_version_role(f, d["fields"], text)
        decisions["entries"][f["rel_path"]] = d

    decisions["summary"] = {
        "files": len(decisions["entries"]),
        "bibtex_entries": len(bib_entries),
        "ris_entries": len(ris_entries),
    }
    return decisions, degradations


def _classify_doctype(f, text, bib_entries, ris_entries):
    # 1) BibTeX / RIS 条目类型（若有标题匹配则更强，但这里先按文件名不误判）
    #    直接按文件名命中 BibTeX 条目不现实，故仅当扩展名本身就是 bib/ris 时采用其条目。
    if f["kind"] == "bibtex":
        return _ev("bibliography", "extension", f["rel_path"], ".bib", "extension_rule")
    if f["kind"] == "ris":
        return _ev("bibliography", "extension", f["rel_path"], ".ris", "extension_rule")

    # 2) 文件名强信号
    low = f["name"].lower()
    for pat, dt in DOCTYPE_FILENAME_HINTS:
        m = pat.search(low)
        if m:
            return _ev(dt, "filename", f["rel_path"], m.group(0), "filename_pattern", 0.8)

    # 3) PDF 文本信号（弱）
    if "arxiv" in text[:2000].lower():
        return _ev("preprint", "pdf_text", f["rel_path"], "arXiv", "keyword_match", 0.6)

    # 4) 扩展名兜底
    if f["kind"] == "pdf":
        return _ev("journal_article", "extension", f["rel_path"], ".pdf", "extension_default", 0.4)
    if f["kind"] in ("csv", "tsv", "json", "data", "xlsx", "xls", "sql"):
        return _ev("dataset", "extension", f["rel_path"], f["ext"], "extension_default", 0.6)
    if f["kind"] in ("markdown", "text", "html"):
        return _ev("notes", "extension", f["rel_path"], f["ext"], "extension_default", 0.5)
    return _ev("other", "extension", f["rel_path"], f["ext"], "extension_default", 0.3)


def _build_meta(f, text, bib_entries, ris_entries, full):
    out = {k: _ev(None, None, None, None, None) for k in
           ("title", "authors", "year", "journal", "doi", "arxiv")}

    # 独立文件里的 doi/arxiv 直接文本提取
    txt_full = text
    if f["kind"] in ("bibtex", "ris", "json", "markdown", "text", "csv", "xml"):
        txt_full = text

    # 标题匹配 BibTeX 条目
    matched_bib = None
    if f["kind"] == "pdf":
        cand_title = guess_title_from_pdf(text)
        if cand_title:
            nt = normalize_title(cand_title)
            for b in bib_entries:
                bt = b["fields"].get("title")
                if bt and _titles_match(nt, normalize_title(bt)):
                    matched_bib = b
                    break
    if matched_bib:
        fl = matched_bib["fields"]
        loc = matched_bib.get("source") or "bibtex"
        out["title"] = _ev(fl.get("title"), "bibtex", loc, fl.get("title", ""), "bibtex_title_match", 0.7)
        authors = parse_authors(fl.get("author", ""))
        out["authors"] = _ev(authors, "bibtex", loc, fl.get("author", ""), "bibtex_field", 0.8)
        out["year"] = _ev(fl.get("year") or extract_year(fl.get("year", "")), "bibtex", loc,
                          fl.get("year", ""), "bibtex_field", 0.8)
        out["journal"] = _ev(fl.get("journal"), "bibtex", loc, fl.get("journal", ""), "bibtex_field", 0.8)
        out["doi"] = _ev(fl.get("doi") or extract_doi(fl.get("doi", "")), "bibtex", loc,
                         fl.get("doi", ""), "bibtex_field", 0.9)
        eprint = fl.get("eprint") or fl.get("archiveprefix")
        out["arxiv"] = _ev(extract_arxiv(eprint or "") or (eprint if eprint else None),
                           "bibtex", loc, eprint or "", "bibtex_field", 0.8)

    # PDF 首行标题 + 文本 doi/arxiv/年份（仅当尚未匹配到 BibTeX）
    if f["kind"] == "pdf":
        if not out["title"]["value"]:
            t = guess_title_from_pdf(text)
            out["title"] = _ev(t, "pdf_text", f["rel_path"] + ":first_page",
                               t or "", "pdf_first_page_heuristic", 0.4)
        if not out["doi"]["value"]:
            v = extract_doi(text)
            out["doi"] = _ev(v, "pdf_text", f["rel_path"], (DOI_RE.search(text) or
                             [None])[0] if v else "", "regex", 0.9 if v else 0.0)
        if not out["arxiv"]["value"]:
            v = extract_arxiv(text)
            out["arxiv"] = _ev(v, "pdf_text", f["rel_path"],
                               (ARXIV_RE.search(text).group(0) if v else ""), "regex", 0.9 if v else 0.0)
        if not out["year"]["value"]:
            v = extract_year(first_page(text))
            out["year"] = _ev(v, "pdf_text", f["rel_path"], (YEAR_RE.search(first_page(text)) or
                              [None])[0] if v else "", "regex", 0.6 if v else 0.0)
        if not out["authors"]["value"]:
            out["authors"] = _ev([], None, None, None, None)

    # 对 bib/ris 文件本身：把每一条目作为“该文件包含的元数据”，字段从首条目取
    if f["kind"] in ("bibtex", "ris") and not out["title"]["value"]:
        src = bib_entries if f["kind"] == "bibtex" else ris_entries
        # bib 文件不作为单篇文献，title 保持 null
        out["title"] = _ev(None, None, None, None, None)
        out["authors"] = _ev([], None, None, None, None)

    # 未提取到的字段统一为诚实空值
    for k, v in out.items():
        if v["value"] in (None, "", []):
            out[k] = _ev(None, None, None, None, None)
    return out


def _titles_match(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    if a in b or b in a:
        return min(len(a), len(b)) >= 0.6 * max(len(a), len(b))
    return False


def _classify_version_role(f, fields, text):
    low = f["name"].lower()
    if any(s in low for s in ("suppl", "supplement", "appendix", "supporting", "esm", "si_")):
        return _ev("supplementary", "filename", f["rel_path"], f["name"], "filename_pattern", 0.8)
    # 预印本信号：文件名 / 本文件自身文本中的 arXiv（不受 BibTeX 继承的 DOI 影响）
    if any(s in low for s in ("preprint", "arxiv", "unsubmitted", "manuscript")):
        return _ev("preprint", "filename", f["rel_path"], f["name"], "filename_pattern", 0.8)
    if fields["arxiv"]["value"] and fields["arxiv"].get("basis") == "pdf_text":
        return _ev("preprint", "pdf_text", f["rel_path"], fields["arxiv"]["quote"],
                   "arxiv_in_own_text", 0.7)
    if "arxiv" in text[:2000].lower():
        return _ev("preprint", "pdf_text", f["rel_path"], "arXiv", "keyword_match", 0.5)
    if re.search(r"revised|revision|author version|accepted manuscript", text[:4000], re.I):
        m = re.search(r"revised|revision|author version|accepted manuscript", text[:4000], re.I)
        return _ev("revision", "pdf_text", f["rel_path"], m.group(0), "keyword_match", 0.4)
    if fields["doi"]["value"]:
        return _ev("publisher_version", "metadata", f["rel_path"], fields["doi"]["quote"], "has_doi", 0.6)
    return _ev("undetermined", None, f["rel_path"], "not_reported", "none", 0.0)


# --------------------------------------------------------------------------- #
# 命名模板
# --------------------------------------------------------------------------- #

def _sanitize_segment(s, maxlen=90):
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip("._ ")
    if len(s) > maxlen:
        s = s[:maxlen].rstrip()
    return s or "untitled"


def _truncate_title(title, max_words=9, max_chars=70):
    if not title:
        return None
    words = str(title).split()
    out = []
    length = 0
    for w in words:
        if len(out) >= max_words or length + len(w) > max_chars:
            break
        out.append(w)
        length += len(w) + 1
    if not out:
        return _sanitize_segment(title, 60)
    return _sanitize_segment(" ".join(out), 70)


def build_filename(fields, ext, fallback_stem=None):
    au = first_author_surname(fields["authors"]["value"] or [])
    yr = fields["year"]["value"]
    ti = fields["title"]["value"]
    segs = []
    if au:
        segs.append(_sanitize_segment(au, 40))
    if yr:
        segs.append(str(yr)[:4])
    if ti:
        t = _truncate_title(ti)
        if t:
            segs.append(t)
    if not segs and fallback_stem:
        segs.append(_sanitize_segment(fallback_stem, 80))
    if not segs:
        segs.append("unknown")
    stem = "_".join(s for s in segs if s)
    return _sanitize_segment(stem, 200) + (ext or "")


# --------------------------------------------------------------------------- #
# 计划层（plan）
# --------------------------------------------------------------------------- #

def _dim_value(dim, f, fields, tags):
    if dim in ("document_type", "type"):
        v = fields["doc_type"]["value"]
        return v or "unknown"
    if dim == "topic":
        if tags:
            return tags[0]["value"]
        return "general"
    if dim == "year":
        return str(fields["year"]["value"]) if fields["year"]["value"] else "unknown"
    if dim == "kind":
        return f["kind"] or "other"
    return "unknown"


def _version_group_key(fields):
    doi = fields["doi"]["value"]
    if doi:
        return "doi:" + re.sub(r"[^0-9a-z./-]", "", doi.lower())
    arx = fields["arxiv"]["value"]
    if arx:
        return "arxiv:" + re.sub(r"v\d+$", "", arx.lower())
    ti = normalize_title(fields["title"]["value"] or "")
    yr = fields["year"]["value"]
    au = first_author_surname(fields["authors"]["value"] or [])
    if ti and (yr or au):
        return "title:%s|%s|%s" % (ti, yr or "", (au or "").lower())
    return None


def build_plan(inventory, decisions, hierarchy_dims, input_dir, output_dir):
    hierarchy_dims = [d for d in (hierarchy_dims or DEFAULT_HIERARCHY)
                      if d in HIERARCHY_DIMS] or list(DEFAULT_HIERARCHY)
    ops = []
    by_hash = {}
    target_seen = {}  # target path -> sha256
    version_groups = {}

    for f in inventory["files"]:
        d = decisions["entries"][f["rel_path"]]
        fields = d["fields"]
        tags = d["tags"]
        ext = f["ext"] or ""
        segments = [_sanitize_segment(_dim_value(dim, f, fields, tags), 60)
                    for dim in hierarchy_dims]
        fallback_stem = os.path.splitext(f["name"])[0]
        final_name = build_filename(fields, ext, fallback_stem)
        rel_target = "/".join(segments + [final_name]).replace("\\", "/")
        abs_target = os.path.join(output_dir, *segments, final_name)

        op = {
            "op_id": "op-%04d" % (len(ops) + 1),
            "action": "copy",
            "state": "planned",
            "source": {"rel_path": f["rel_path"],
                       "abs_path": os.path.join(input_dir, f["rel_path"]),
                       "sha256": f["sha256"], "size": f["size"]},
            "target": {"path": rel_target, "final_name": final_name,
                       "hierarchy": segments},
            "duplicate_of": None,
            "version_role": fields["version_role"]["value"],
            "doc_type": fields["doc_type"]["value"],
            "reason": "classify and copy",
            "evidence": {"locator": fields["doc_type"]["locator"],
                         "quote": fields["doc_type"]["quote"]},
            "reversible": True,
        }

        # 字节级去重
        if f["sha256"] and f["sha256"] in by_hash:
            op["action"] = "skip_duplicate"
            op["duplicate_of"] = by_hash[f["sha256"]]
            op["reason"] = "byte-identical duplicate of %s" % by_hash[f["sha256"]]
        else:
            if f["sha256"]:
                by_hash[f["sha256"]] = f["rel_path"]
            # 命名冲突：不同内容同名 → 追加 -2/-3
            if rel_target in target_seen and target_seen[rel_target] != f["sha256"]:
                n = 2
                base, ext2 = os.path.splitext(rel_target)
                while "%s-%d%s" % (base, n, ext2) in target_seen:
                    n += 1
                rel_target = "%s-%d%s" % (base, n, ext2)
                final_name = "%s-%d%s" % (os.path.splitext(final_name)[0], n,
                                          os.path.splitext(final_name)[1])
                abs_target = os.path.join(output_dir, *segments, final_name)
                op["reason"] = "name collision resolved with suffix -%d" % n
            target_seen[rel_target] = f["sha256"]
            op["target"] = {"path": rel_target, "final_name": final_name,
                            "hierarchy": segments}

        # 版本分组
        gkey = _version_group_key(fields)
        if gkey:
            version_groups.setdefault(gkey, []).append(f["rel_path"])

        ops.append(op)

    # 计算版本角色组信息
    version_list = []
    for i, (gkey, members) in enumerate(sorted(version_groups.items()), 1):
        if len(members) < 2:
            continue
        roles = []
        for m in members:
            r = decisions["entries"][m]["fields"]["version_role"]["value"]
            roles.append({"rel_path": m, "role": r})
        version_list.append({"group_id": "version-%02d" % i, "key": gkey,
                             "members": roles})

    plan = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "input_root": input_dir,
        "output_root": output_dir,
        "hierarchy_dims": list(hierarchy_dims),
        "reconciliation": {
            "input_files": len(inventory["files"]),
            "planned_ops": len(ops),
            "copies": sum(1 for o in ops if o["action"] == "copy"),
            "duplicates": sum(1 for o in ops if o["action"] == "skip_duplicate"),
            "version_groups": len(version_list),
        },
        "version_groups": version_list,
        "operations": ops,
        "conflicts": [],
    }
    return plan


# --------------------------------------------------------------------------- #
# 执行层（apply）与回滚
# --------------------------------------------------------------------------- #

def apply_plan(plan, output_dir):
    rollback = {"schema_version": SCHEMA_VERSION, "created_at": now_iso(), "entries": []}
    for op in plan["operations"]:
        if op["action"] == "skip_duplicate":
            op["state"] = "verified"  # 去重结论本身即结论，不创建文件
            op["rollback_note"] = "no file created; duplicate_of=%s" % op["duplicate_of"]
            continue
        abs_target = os.path.join(output_dir, *op["target"]["hierarchy"],
                                  op["target"]["final_name"])
        op["target"]["abs_path"] = abs_target
        os.makedirs(os.path.dirname(abs_target), exist_ok=True)
        if os.path.isfile(abs_target):
            existing = sha256_file(abs_target)
            if existing == op["source"]["sha256"]:
                op["state"] = "verified"
                op["action_actual"] = "already_present"
                op["reason"] += " (already present, unchanged)"
                continue
            # 同路径不同内容：极罕见，追加后缀避免覆盖
            base, ext = os.path.splitext(abs_target)
            n = 2
            while os.path.isfile("%s-%d%s" % (base, n, ext)):
                n += 1
            abs_target = "%s-%d%s" % (base, n, ext)
            op["target"]["final_name"] = os.path.basename(abs_target)
            op["target"]["abs_path"] = abs_target
            op["reason"] += " (target collision re-suffixed)"
        try:
            shutil.copy2(op["source"]["abs_path"], abs_target)
            op["state"] = "verified"
            op["action_actual"] = "copied"
            rollback["entries"].append({
                "target": abs_target, "source": op["source"]["abs_path"],
                "sha256": op["source"]["sha256"], "action": "created"})
        except OSError as e:
            op["state"] = "planned"
            op["error"] = "copy failed: %s" % e
            op["action_actual"] = "failed"
    rollback["count"] = len(rollback["entries"])
    return rollback


# --------------------------------------------------------------------------- #
# 核对层（verify）
# --------------------------------------------------------------------------- #

def verify_plan(plan, output_dir):
    verified, mismatched, missing = [], [], []
    for op in plan["operations"]:
        if op["action"] == "skip_duplicate":
            verified.append(op["op_id"])
            continue
        target = op["target"].get("abs_path") or os.path.join(
            output_dir, *op["target"]["hierarchy"], op["target"]["final_name"])
        if os.path.isfile(target):
            if sha256_file(target) == op["source"]["sha256"]:
                verified.append(op["op_id"])
            else:
                mismatched.append({"op_id": op["op_id"], "target": target})
        else:
            missing.append({"op_id": op["op_id"], "target": target})
    return {
        "schema_version": SCHEMA_VERSION,
        "verified": len(verified),
        "mismatched": mismatched,
        "missing": missing,
        "output_files": len([o for o in plan["operations"] if o["action"] == "copy"]),
        "ok": not mismatched and not missing,
    }


# --------------------------------------------------------------------------- #
# 结果组装
# --------------------------------------------------------------------------- #

def _build_claims(inventory, decisions):
    claims = []
    cid = 0
    for f in inventory["files"]:
        d = decisions["entries"][f["rel_path"]]
        for field, ev in sorted(d["fields"].items()):
            if ev["value"] in (None, "", []):
                continue
            cid += 1
            claims.append({
                "claim_id": "c%04d" % cid, "subject": f["rel_path"],
                "field": field, "value": ev["value"], "basis": ev["basis"],
                "locator": ev["locator"], "quote": ev["quote"],
                "method": ev["method"], "confidence": ev["confidence"],
                "verified": ev["verified"], "note": "",
            })
        for t in d["tags"]:
            cid += 1
            claims.append({
                "claim_id": "c%04d" % cid, "subject": f["rel_path"],
                "field": "tag", "value": t["value"], "basis": t["basis"],
                "locator": t["locator"], "quote": t["quote"],
                "method": "keyword_match", "confidence": t["confidence"],
                "verified": True, "note": "tag candidate",
            })
    return claims, cid


def build_result(inventory, decisions, plan, rollback, verification,
                 case_id, contract, degradations, input_missing, runtime, apply):
    claims, _ = _build_claims(inventory, decisions)
    by_subject = {}
    for c in claims:
        by_subject.setdefault(c["subject"], []).append(c["claim_id"])

    catalog = {}
    for f in inventory["files"]:
        d = decisions["entries"][f["rel_path"]]
        fields = d["fields"]
        op = next((o for o in plan["operations"] if o["source"]["rel_path"] == f["rel_path"]), None)
        catalog[f["rel_path"]] = {
            "source": {"sha256": f["sha256"], "size": f["size"], "kind": f["kind"],
                       "readable": f["readable"], "writable": f["writable"],
                       "mtime": f["mtime"], "ext": f["ext"],
                       "has_text_layer": f.get("has_text_layer")},
            "doc_type": fields["doc_type"]["value"],
            "metadata": {
                "title": fields["title"]["value"],
                "authors": fields["authors"]["value"] or [],
                "year": fields["year"]["value"],
                "journal": fields["journal"]["value"],
                "doi": fields["doi"]["value"],
                "arxiv": fields["arxiv"]["value"],
            },
            "tags": [t["value"] for t in d["tags"]],
            "hierarchy": op["target"]["hierarchy"] if op else [],
            "target": op["target"]["path"] if op else None,
            "duplicate_of": op["duplicate_of"] if op else None,
            "version_role": fields["version_role"]["value"],
            "claims": by_subject.get(f["rel_path"], []),
        }

    metadata_map = {r: catalog[r]["metadata"] for r in catalog}
    version_groups = plan.get("version_groups", [])

    library = {
        "catalog": catalog,
        "hierarchy": _build_tree(catalog),
        "metadata": metadata_map,
        "versions": version_groups,
        "evidence_map": {"schema_version": SCHEMA_VERSION, "claims": claims,
                         "by_subject": by_subject, "conflicts": []},
    }
    evidence = {
        "hashes": _hash_index(inventory),
        "permissions": {f["rel_path"]: {"readable": f["readable"],
                                        "writable": f["writable"]}
                        for f in inventory["files"]},
        "locators": [{"rel_path": f["rel_path"], "locator": f["rel_path"]}
                     for f in inventory["files"]],
        "claims": claims,
        "by_subject": by_subject,
        "conflicts": [],
    }
    operations = [{
        "op_id": o["op_id"], "action": o["action"], "state": o["state"],
        "source": o["source"]["rel_path"], "target": o["target"]["path"],
        "duplicate_of": o["duplicate_of"], "version_role": o["version_role"],
        "reason": o["reason"],
        "evidence": {"locator": o["evidence"]["locator"],
                     "quote": o["evidence"]["quote"]},
        "actual": o.get("action_actual"),
    } for o in plan["operations"]]

    failures = {
        "skipped": [o for o in operations if o["action"] == "skip_duplicate"],
        "conflicts": [],
        "permission_errors": [{"rel_path": f["rel_path"], "readable": f["readable"],
                               "writable": f["writable"]}
                              for f in inventory["files"] if not f["readable"]],
        "duplicates": [{"rel_path": o["source"], "duplicate_of": o["duplicate_of"]}
                       for o in operations if o["action"] == "skip_duplicate"],
        "recoveries": rollback["entries"] if rollback else [],
    }

    status = _decide_status(inventory, degradations, input_missing, apply)
    uncertainty = {
        "unclassified": sum(1 for r in catalog
                            if catalog[r]["doc_type"] in ("unknown", "other")),
        "missing_fields": _count_missing(metadata_map),
        "no_text_layer": sum(1 for f in inventory["files"]
                             if f.get("has_text_layer") is False),
        "unverified_claims": sum(1 for c in claims if not c["verified"]),
        "has_source_conflict": False,
        "pending_naming": sum(1 for r in catalog
                              if "unknown" in (catalog[r]["target"] or "")),
    }
    pending_human = []
    for r in sorted(catalog):
        mm = metadata_map[r]
        missing = [k for k, v in mm.items() if v in (None, "", [])]
        if missing:
            pending_human.append({"rel_path": r, "fields_missing": missing})
        if not catalog[r]["tags"] and catalog[r]["source"]["kind"] in ("pdf", "doc", "docx"):
            pending_human.append({"rel_path": r, "reason": "no tags extracted"})

    change_log = [
        {"step": "inventory", "event": "scanned %d files" % len(inventory["files"])},
        {"step": "decisions", "event": "classified %d files" % len(decisions["entries"])},
        {"step": "plan", "event": "planned %d operations" % len(plan["operations"])},
        {"step": "apply", "event": "applied=%s" % bool(apply)},
    ]
    if verification:
        change_log.append({"step": "verify", "event": "verified=%s mismatched=%d missing=%d"
                           % (verification["ok"], len(verification["mismatched"]),
                              len(verification["missing"]))})

    sources = [{"source": f["rel_path"], "sha256": f["sha256"], "locator": f["rel_path"],
                "size": f["size"], "kind": f["kind"]} for f in inventory["files"]]

    errors = []
    if not verification.get("ok", True) and verification:
        errors.append({"step": "verify", "reason": "mismatch/missing targets"})
    for f in inventory["files"]:
        if f.get("text_errors"):
            errors.append({"source": f["rel_path"], "reason": "; ".join(f["text_errors"])})

    runtime_out = dict(runtime)
    runtime_out["finished_at"] = now_iso()

    result = {
        "case_id": case_id,
        "library": library,
        "evidence": evidence,
        "operations": operations,
        "failures": failures,
        "status": status,
        "sources": sources,
        "uncertainty": uncertainty,
        "change_log": change_log,
        "errors": errors,
        "degradations": degradations,
        "pending_human": pending_human,
        "runtime": runtime_out,
        "intermediate_artifacts": {
            "inventory": "work/inventory.json",
            "decisions": "work/decisions.json",
            "plan": "output/plan.json",
            "rollback": "work/rollback.json",
            "verification": "work/verification.json",
        },
    }
    return result


def _hash_index(inventory):
    out = {}
    for f in inventory["files"]:
        out.setdefault(f["sha256"], []).append(f["rel_path"])
    return out


def _count_missing(metadata_map):
    out = {}
    for r, mm in metadata_map.items():
        for k, v in mm.items():
            if v in (None, "", []):
                out[k] = out.get(k, 0) + 1
    return out


def _build_tree(catalog):
    tree = {}
    for r, c in catalog.items():
        node = tree
        for seg in (c["hierarchy"] or ["unfiled"]):
            node = node.setdefault(seg, {})
        node.setdefault("_files", []).append(c["target"])
    return tree


def _decide_status(inventory, degradations, input_missing, apply):
    if input_missing or not inventory["files"]:
        return "insufficient_evidence"
    if degradations or any(not f["readable"] for f in inventory["files"]):
        return "partial"
    return "ok" if apply else "partial"


# --------------------------------------------------------------------------- #
# 主编排
# --------------------------------------------------------------------------- #

def run_pipeline(input_dir, output_dir, work_dir, task_path=None,
                 decisions_path=None, hierarchy_dims=None, apply=False,
                 runtime=None):
    """执行完整整理流程，返回 payload（result 及各中间层 dict）。"""
    if runtime is None:
        runtime = {}
    inventory, scan_deg = build_inventory(input_dir, work_dir)
    decisions, dec_deg = build_decisions(inventory, input_dir)
    degradations = scan_deg + dec_deg

    # 合并用户/模型提供的 decisions.json（覆盖启发式字段）
    if decisions_path and os.path.isfile(decisions_path):
        try:
            with open(decisions_path, "r", encoding="utf-8-sig") as fh:
                user_dec = json.load(fh)
            _merge_decisions(decisions, user_dec)
        except (OSError, ValueError) as e:
            degradations.append({"source": decisions_path,
                                 "reason": "decisions.json unreadable/invalid: %s" % e})

    plan = build_plan(inventory, decisions, hierarchy_dims, input_dir, output_dir)

    rollback = None
    verification = None
    if apply:
        rollback = apply_plan(plan, output_dir)
        verification = verify_plan(plan, output_dir)
    else:
        rollback = {"schema_version": SCHEMA_VERSION, "created_at": now_iso(),
                    "entries": [], "count": 0, "note": "dry run; no files created"}
        verification = {"schema_version": SCHEMA_VERSION, "verified": 0,
                        "mismatched": [], "missing": [], "output_files": 0, "ok": True}

    result = build_result(inventory, decisions, plan, rollback, verification,
                          runtime.get("case_id", "unknown"),
                          runtime.get("contract"), degradations,
                          runtime.get("input_missing", False), runtime, apply)

    return {
        "result": result,
        "inventory": inventory,
        "decisions": decisions,
        "plan": plan,
        "rollback": rollback,
        "verification": verification,
    }


def _merge_decisions(decisions, user_dec):
    entries = user_dec.get("entries") or {}
    if not isinstance(entries, dict):
        return
    for rel, ud in entries.items():
        if rel not in decisions["entries"]:
            continue
        target = decisions["entries"][rel]
        for key in ("doc_type", "title", "authors", "year", "journal", "doi",
                    "arxiv", "version_role"):
            uv = ud.get(key) if isinstance(ud, dict) else None
            if isinstance(uv, dict) and "value" in uv:
                target["fields"][key] = uv
        if isinstance(ud, dict) and isinstance(ud.get("tags"), list):
            target["tags"] = ud["tags"]
