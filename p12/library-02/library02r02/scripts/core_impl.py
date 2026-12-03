#!/usr/bin/env python3
"""core_impl.py — sci-library-organizer deterministic engine (standard library only).

设计目标
--------
1. 确定性：同一输入重跑，除时间戳/change_log 外逐字节一致（文件按路径排序、
   claim_id 顺序编号、所有字典遍历排序）。
2. 诚实：语义字段（作者/年份/DOI/标题/类别/标签/版本角色）只能来自
   filename / pdf_text / bibtex / ris / 结构化元数据 / decisions / rule / extension。
   无证据即 `not_reported` 或 `null`，绝不编造。
3. 健壮：坏编码、坏 JSON、加密 PDF、无文本层扫描件、权限不足、同名不同版本
   都以降级字段记录，不抛异常。

本文件不写 /app/output/result.json，只提供纯函数与数据类；编排在 main.py。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone

SCHEMA_VERSION = "2.1.0"
MAX_TEXT_BYTES = 2 * 1024 * 1024  # 单文件文本上限 2MB

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def find_pdftotext():
    p = shutil.which("pdftotext")
    if p:
        return p
    for cand in ("/usr/bin/pdftotext", "/usr/local/bin/pdftotext",
                 "/opt/homebrew/bin/pdftotext", "/usr/bin/pdftotext.exe"):
        if os.path.isfile(cand):
            return cand
    return None


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(path: str, max_bytes: int = MAX_TEXT_BYTES):
    """按 utf-8-sig -> utf-8 -> latin-1 容错读取，返回 (text, encoding, truncated, errors)。"""
    with open(path, "rb") as f:
        data = f.read(max_bytes + 1)
    truncated = len(data) > max_bytes
    if truncated:
        data = data[:max_bytes]
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return data.decode(enc), enc, truncated, None
        except UnicodeDecodeError:
            pass
    # latin-1 对任意字节可解码，作为最后兜底并记录编码降级
    return data.decode("latin-1"), "latin-1", truncated, ["invalid-utf-8"]


def relpath(path: str, base: str) -> str:
    return os.path.relpath(path, base).replace(os.sep, "/")


def norm_slash(p: str) -> str:
    return p.replace(os.sep, "/")


# --------------------------------------------------------------------------- #
# 文件发现与类型判定
# --------------------------------------------------------------------------- #

# 扩展名 -> (粗粒度类别, 可读文本? )
EXT_CATEGORY = {
    ".pdf": ("pdf", False),
    ".bib": ("bibtex", True),
    ".ris": ("ris", True),
    ".enw": ("ris", True),
    ".json": ("json", True),
    ".yaml": ("yaml", True),
    ".yml": ("yaml", True),
    ".csv": ("csv", True),
    ".tsv": ("tsv", True),
    ".txt": ("text", True),
    ".md": ("markdown", True),
    ".markdown": ("markdown", True),
    ".doc": ("word", False),
    ".docx": ("word", False),
    ".ppt": ("powerpoint", False),
    ".pptx": ("powerpoint", False),
    ".xls": ("excel", False),
    ".xlsx": ("excel", False),
    ".zip": ("archive", False),
    ".tar": ("archive", False),
    ".gz": ("archive", False),
    ".7z": ("archive", False),
    ".png": ("image", False),
    ".jpg": ("image", False),
    ".jpeg": ("image", False),
    ".tif": ("image", False),
    ".tiff": ("image", False),
    ".svg": ("image", False),
    ".csv.gz": ("archive", False),
}

MIME_GUESS = {
    "pdf": "application/pdf",
    "bibtex": "application/x-bibtex",
    "ris": "application/x-research-info-systems",
    "json": "application/json",
    "yaml": "application/x-yaml",
    "csv": "text/csv",
    "tsv": "text/tab-separated-values",
    "text": "text/plain",
    "markdown": "text/markdown",
    "word": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "powerpoint": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "archive": "application/zip",
    "image": "image/*",
    "other": "application/octet-stream",
}

SKIP_BASENAMES = {"case.json", "task.md", ".ds_store", "thumbs.db"}


def file_category(path: str):
    lower = os.path.basename(path).lower()
    ext = os.path.splitext(lower)[1]
    cat = EXT_CATEGORY.get(ext)
    if cat is None:
        # 处理复合扩展名 .csv.gz
        for e in (".csv.gz",):
            if lower.endswith(e):
                return "archive", "application/zip", e
        return "other", MIME_GUESS["other"], ext
    return cat[0], MIME_GUESS[cat[0]], ext


def discover_files(input_dir: str):
    """递归发现输入文件（跳过 case.json/task.md 本身），返回按相对路径排序的列表。"""
    out = []
    if not os.path.isdir(input_dir):
        return out
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            if name.lower() in SKIP_BASENAMES:
                continue
            full = os.path.join(root, name)
            rel = relpath(full, input_dir)
            try:
                st = os.stat(full)
            except OSError:
                st = None
            category, mime, ext = file_category(full)
            entry = {
                "source": rel,
                "abs_path": full,
                "category": category,
                "mime": mime,
                "extension": ext,
                "size_bytes": st.st_size if st else None,
                "mtime": st.st_mtime if st else None,
                "permissions": _permissions_of(full, st),
            }
            out.append(entry)
    out.sort(key=lambda e: e["source"])
    return out


def _permissions_of(full: str, st):
    perm = {"readable": False, "writable": False}
    if st is None:
        return perm
    perm["readable"] = os.access(full, os.R_OK)
    perm["writable"] = os.access(full, os.W_OK)
    try:
        mode = oct(st.st_mode & 0o777)
    except Exception:
        mode = None
    if mode is not None:
        perm["mode"] = mode
    return perm


# --------------------------------------------------------------------------- #
# PDF 文本抽取
# --------------------------------------------------------------------------- #

def extract_pdf_text(pdf_path: str, work_text_dir: str, pdftotext):
    """抽取 PDF 文本层到 work/text/<sha256>.txt，返回摘要 dict。失败不抛异常。"""
    digest = sha256_of(pdf_path)
    out_txt = os.path.join(work_text_dir, digest + ".txt")
    summary = {
        "sha256": digest,
        "text_path": relpath(out_txt, os.path.dirname(work_text_dir)),
        "has_text_layer": False,
        "text_bytes": 0,
        "error": None,
    }
    if not pdftotext or not os.path.isfile(pdftotext):
        summary["error"] = "pdftotext-unavailable"
        return summary
    if os.path.exists(out_txt):
        try:
            txt, _enc, _trunc, _err = read_text(out_txt)
            summary["has_text_layer"] = bool(txt.strip())
            summary["text_bytes"] = len(txt.encode("utf-8", "replace"))
            return summary
        except OSError:
            pass
    try:
        r = subprocess.run(
            [pdftotext, "-enc", "UTF-8", "-q", pdf_path, out_txt],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
        )
        if r.returncode != 0 or not os.path.exists(out_txt):
            summary["error"] = "pdftotext-returncode-%d" % r.returncode
            return summary
    except Exception as e:  # 超时/找不到/加密等
        summary["error"] = "pdftotext-exception:%s" % type(e).__name__
        return summary
    try:
        txt, _enc, _trunc, _err = read_text(out_txt)
    except OSError:
        txt = ""
    summary["has_text_layer"] = bool(txt.strip())
    summary["text_bytes"] = len(txt.encode("utf-8", "replace"))
    return summary


# --------------------------------------------------------------------------- #
# 结构化元数据解析（BibTeX / RIS / JSON / YAML / CSV）
# --------------------------------------------------------------------------- #

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.I)
ARXIV_RE = re.compile(r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def clean_field(v):
    if v is None:
        return None
    v = re.sub(r"\s+", " ", str(v)).strip()
    v = v.strip('{}"')
    return v or None


def parse_bibtex(text: str):
    """极简容错 BibTeX 解析，返回 entries 列表。只处理标准 @type{key, field=value, ...}。"""
    entries = []
    body = re.sub(r"%[^\n]*", "", text)
    for m in re.finditer(r"@\s*([A-Za-z]+)\s*[\(\{]\s*([^,]+?)\s*,\s*(.*?)\s*[\)\}]\s*(?=@|\Z)", body, re.S | re.I):
        etype, key, fields = m.group(1).lower(), m.group(2).strip(), m.group(3)
        entry = {"type": etype, "key": key, "_raw": {}}
        pos = 0
        while pos < len(fields):
            fm = re.match(r"\s*([A-Za-z][A-Za-z0-9_-]*)\s*=\s*", fields[pos:])
            if not fm:
                break
            fname = fm.group(1).lower()
            pos += fm.end()
            rest = fields[pos:]
            if rest.lstrip().startswith("{"):
                depth = 0
                i = rest.index("{")
                j = i
                while j < len(rest):
                    if rest[j] == "{":
                        depth += 1
                    elif rest[j] == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                val = rest[i + 1:j]
                pos += j + 1
            elif rest.lstrip().startswith('"'):
                i = rest.index('"')
                j = rest.index('"', i + 1)
                val = rest[i + 1:j]
                pos += j + 1
            else:
                mm = re.match(r"\s*([^,}]*?)\s*[,}]", rest)
                if not mm:
                    break
                val = mm.group(1)
                pos += mm.end() - 1
            entry["_raw"][fname] = clean_field(val)
            while pos < len(fields) and fields[pos] in ", \t\n":
                pos += 1
        entries.append(entry)
    return entries


def parse_ris(text: str):
    """解析 RIS 记录：TY/TI/AU/PY/JO/JF/DO/SN/T2/UR 等两字符标签。"""
    entries = []
    cur = None
    for line in text.splitlines():
        line = line.rstrip("\n")
        if len(line) < 6 or not line[:2].isalpha() or line[2:4] != "  - ":
            continue
        tag, val = line[:2].upper(), line[6:].strip()
        if tag == "TY":
            cur = {"type": "ris", "_raw": {}, "_ty": val}
            entries.append(cur)
        elif cur is not None:
            if tag == "ER":
                cur = None
            else:
                cur["_raw"].setdefault(tag, [])
                cur["_raw"][tag].append(val)
    return entries


def _ris_type(ty):
    ty = (ty or "").upper()
    if ty in ("JOUR", "EJOU"):
        return "journal_article"
    if ty in ("CONF", "CPAPER"):
        return "conference"
    if ty in ("THES",):
        return "thesis"
    if ty in ("DATA", "DBASE"):
        return "dataset"
    if ty in ("RPRT", "UNPB", "PREP"):
        return "preprint"
    return None


def _bib_type(etype):
    etype = (etype or "").lower()
    if etype in ("article",):
        return "journal_article"
    if etype in ("inproceedings", "conference", "proceedings"):
        return "conference"
    if etype in ("phdthesis", "mastersthesis", "thesis"):
        return "thesis"
    if etype in ("misc", "dataset", "data"):
        return "dataset"
    if etype in ("unpublished", "preprint", "techreport", "online"):
        return "preprint"
    if etype in ("book", "incollection", "inbook", "manual"):
        return "book"
    return None


def metadata_from_bib(entry):
    raw = entry["_raw"]
    authors = []
    for a in re.split(r"\s+and\s+", raw.get("author") or "", flags=re.I):
        a = clean_field(a)
        if a:
            authors.append(a)
    doi = raw.get("doi") or _first(DOI_RE, raw.get("doi") or raw.get("url") or "")
    arxiv = _first(ARXIV_RE, raw.get("eprint") or raw.get("url") or "")
    year = raw.get("year") or _first(YEAR_RE, raw.get("year") or "")
    return {
        "title": clean_field(raw.get("title")),
        "authors": authors,
        "year": year,
        "journal": clean_field(raw.get("journal") or raw.get("booktitle")),
        "doi": doi,
        "arxiv": arxiv,
        "venue_type": _bib_type(entry.get("type")),
        "keywords": clean_field(raw.get("keywords")),
    }


def metadata_from_ris(entry):
    raw = entry["_raw"]
    def first(tag):
        v = raw.get(tag)
        return clean_field(v[0]) if v else None
    doi = first("DO") or _first(DOI_RE, first("UR") or "")
    arxiv = _first(ARXIV_RE, first("UR") or "")
    year = first("PY") or _first(YEAR_RE, first("PY") or "")
    return {
        "title": first("TI") or first("T1"),
        "authors": [clean_field(a) for a in raw.get("AU", []) if clean_field(a)],
        "year": year,
        "journal": first("JO") or first("JF") or first("T2"),
        "doi": doi,
        "arxiv": arxiv,
        "venue_type": _ris_type(entry.get("_ty")),
        "keywords": first("KW"),
    }


def _first(pat, s):
    m = pat.search(s or "")
    return m.group(1) if m and pat is ARXIV_RE else (m.group(0) if m else None)


# --------------------------------------------------------------------------- #
# 语义分类（规则 + 词表；只给可核验依据，不给强结论）
# --------------------------------------------------------------------------- #

# 文献类型关键词（在文件名/文本中命中）
DOCTYPE_HINTS = [
    ("supplementary", ["supplement", "supp", "_si", "supporting information", "supplementary material", "appendix"]),
    ("dataset", ["dataset", "data set", "_data", "data_", "benchmark", ".csv", ".jsonl", "readme_data"]),
    ("conference", ["conference", "proceedings", "workshop", "symposium", "icml", "neurips", "cvpr", "acl", "emnlp", "iccv", "aaai", "iclr", "interspeech"]),
    ("thesis", ["thesis", "dissertation", "phd", "doctoral", "master"]),
    ("preprint", ["preprint", "arxiv", "working paper", "manuscript", "biorxiv", "ssrn", "technical report", "tech report"]),
    ("journal_article", ["journal", "volume", "issue", "published", "doi:"]),
    ("notes", ["notes", "note", "readme", "todo", "manual", "summary", "备忘", "笔记"]),
    ("scan", ["scan", "scanned", "扫描"]),
]

TOPIC_KEYWORDS = [
    ("computer_science", ["computer", "machine learning", "neural", "algorithm", "software", "computing", "natural language", "deep learning", "artificial intelligence", "reinforcement", "data mining", "computer vision", "robotics", "transformer", "large language"]),
    ("physics", ["physics", "quantum", "particle", "cosmology", "astrophysics", "condensed matter", "thermodynamics", "relativity", "semiconductor", "photonics", "optics", "superconduct", "spin"]),
    ("chemistry", ["chemistr", "molecule", "catalyst", "synthesis", "polymer", "spectroscopy", "electrochem", "organic", "inorganic", "reaction mechanism", "ligand"]),
    ("biology", ["biolog", "genom", "protein", "cell", "molecular biology", "microbi", "enzyme", "dna", "rna", "immuno", "neuroscience", "metabol", "gene expression"]),
    ("medicine", ["clinic", "cancer", "tumor", "therap", "drug", "patient", "disease", "epidemi", "cardio", "oncology", "surgery", "vaccine", "diagnostic"]),
    ("materials_science", ["material", "alloy", "nanomaterial", "graphene", "thin film", "composite", "metallurgy", "perovskite", "battery", "crystal structure"]),
    ("earth_science", ["climate", "geolog", "ocean", "atmosphere", "seismic", "earthquake", "hydrolog", "remote sensing", "geospatial"]),
    ("engineering", ["engineer", "robot", "control", "mechanical", "electrical", "civil engineer", "aerospace", "manufacturing", "sensor"]),
    ("mathematics", ["theorem", "mathemat", "topolog", "algebra", "geometry", "number theory", "statistic", "probability", "optimization", "stochastic"]),
    ("social_science", ["economic", "sociolog", "psycholog", "politic", "educat", "linguist", "behavioral"]),
    ("humanities", ["philosoph", "histor", "literature", "art", "archaeolog"]),
]

TAG_VOCAB = [
    "machine learning", "deep learning", "neural network", "transformer",
    "reinforcement learning", "molecular dynamics", "density functional theory",
    "monte carlo", "genome", "crystal", "nanoparticle", "catalysis", "battery",
    "perovskite", "graphene", "immunotherapy", "clinical trial", "survey",
    "review", "benchmark", "dataset", "single-cell", "crispr", "graph neural network",
]


def classify_document(entry, text, meta):
    """返回 (document_type, topic, tags, hints)。所有判断附带命中的原文/词表依据。"""
    blob = ((meta.get("title") or "") + " " + (meta.get("journal") or "") + " "
            + (meta.get("keywords") or "") + " " + entry["source"] + " " + text).lower()
    doc_type = meta.get("venue_type") or entry.get("document_type_override")
    doc_hints = []
    if not doc_type:
        for dt, kws in DOCTYPE_HINTS:
            hits = [k for k in kws if k in blob]
            if hits:
                doc_type = dt
                doc_hints = hits
                break
    # PDF 且无文本层 -> 扫描件；PDF 有文本但无类别 -> 保留为待判
    if entry["category"] == "pdf" and not doc_type:
        if text.strip() == "":
            doc_type = "scan"
        else:
            doc_type = "unknown"
    if not doc_type:
        doc_type = "unknown"
    topic, topic_hits = _pick_topic(blob)
    tags = sorted({t for t in TAG_VOCAB if t in blob})
    return doc_type, topic, tags, {"doc_type_hints": doc_hints, "topic_hits": topic_hits}


def _pick_topic(blob):
    scored = []
    for topic, kws in TOPIC_KEYWORDS:
        hits = [k for k in kws if k in blob]
        if hits:
            scored.append((len(hits), topic, hits))
    if not scored:
        return "unknown", []
    scored.sort(key=lambda t: (-t[0], t[1]))
    best = scored[0]
    # 多个主题并列高分时标 multidisciplinary
    if len(scored) > 1 and scored[1][0] == best[0]:
        return "multidisciplinary", [s[1] for s in scored]
    return best[1], best[2]


# --------------------------------------------------------------------------- #
# 命名模板
# --------------------------------------------------------------------------- #

def _surname(author: str) -> str:
    a = (author or "").strip().strip('{}"')
    if "," in a:
        return a.split(",")[0].strip()
    parts = a.split()
    if not parts:
        return ""
    # 常见小写介词/连词不当作姓
    stop = {"van", "von", "de", "del", "der", "la", "le", "da", "di", "dos"}
    if len(parts) > 1 and parts[-1].lower() in stop:
        return parts[-2]
    return parts[-1]


def sanitize_slug(s: str, maxlen: int = 90) -> str:
    if not s:
        return ""
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w\s\u4e00-\u9fff-]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", "-", s.strip())
    s = re.sub(r"-{2,}", "-", s)
    return s[:maxlen].rstrip("-")


def build_filename(meta, ext: str):
    """模板：第一作者姓氏-年份-标题slug.扩展名；缺字段降级为 anon / n.d. / unnamed。"""
    author = ""
    if meta.get("authors"):
        author = _surname(meta["authors"][0]) or "anon"
    if not author:
        author = "anon"
    year = (meta.get("year") or "n.d.")
    year = re.sub(r"[^\w]", "", str(year)) or "n.d."
    title = sanitize_slug(meta.get("title") or "")
    base = "%s-%s-%s" % (author, year, title if title else "unnamed")
    return base.strip("-") + (ext if ext else "")


# --------------------------------------------------------------------------- #
# 证据映射
# --------------------------------------------------------------------------- #

_claim_seq = [0]


def reset_claim_seq():
    _claim_seq[0] = 0


def make_claim(subject, field, value, basis, locator, quote, method,
               confidence="medium", verified=None, note=None):
    """构造一条 claim；quote 为空时强制降级，绝不伪造。"""
    _claim_seq[0] += 1
    cid = "c%04d" % _claim_seq[0]
    if not quote:
        confidence = "low"
        verified = False
        quote = "not_reported"
    if verified is None:
        verified = confidence in ("high", "medium")
    return {
        "claim_id": cid,
        "claim": "%s %s = %s" % (subject, field, _fmt_value(value)),
        "subject": subject,
        "field": field,
        "value": value,
        "basis": basis,
        "locator": locator,
        "quote": quote,
        "method": method,
        "confidence": confidence,
        "verified": verified,
        "note": note or "",
    }


def _fmt_value(v):
    if isinstance(v, list):
        return json.dumps(v, ensure_ascii=False)
    if v is None:
        return "null"
    return str(v)


# --------------------------------------------------------------------------- #
# 版本分组与去重
# --------------------------------------------------------------------------- #

def dedup_key(meta):
    doi = (meta.get("doi") or "").lower()
    if doi:
        return ("doi", doi)
    arxiv = (meta.get("arxiv") or "").lower()
    if arxiv:
        return ("arxiv", arxiv)
    title = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (meta.get("title") or "").lower())
    if title:
        return ("title", title)
    return (None, None)


def version_role(meta, others):
    """推断版本角色：正式版 / 预印本 / 修订版 / 补充材料。返回 (role, reason)。"""
    dt = meta.get("venue_type") or ""
    if dt in ("journal_article",):
        return "version_of_record", "venue_type=journal_article"
    if dt in ("preprint",):
        return "preprint", "venue_type=preprint"
    if dt in ("dataset",):
        return "dataset", "venue_type=dataset"
    if meta.get("doi") and not meta.get("journal"):
        return "published_doi", "has_doi_without_journal"
    return "unknown", "no_distinguishing_evidence"


# --------------------------------------------------------------------------- #
# 笔记解析（问题 / 别名 / 版本说明 / 期望文件清单）
# --------------------------------------------------------------------------- #

QUESTION_RE = re.compile(r"^\s*(?:Q\d+|问题\s*\d+|Question\s*\d+)\s*[:：.、]\s*(.*?)\s*$", re.I)
QUESTION_LINE_RE = re.compile(r"^.*\?\s*$")
ALIAS_RE = re.compile(r"^\s*(?:alias|aka|also known as|别名)\s*[:：]\s*(.+)$", re.I)
ARROW_RE = re.compile(r"^\s*(\S.+?)\s*(?:=>|->|→|=\>)\s*(\S.+?)\s*$")


def parse_notes(text: str, source: str):
    """从 notes.md/文本中抽取问题、别名、版本说明、期望文件。全部 best-effort 且带 locator。"""
    out = {"questions": [], "aliases": [], "version_notes": [], "expected_files": []}
    lines = text.splitlines()
    in_files_section = False
    for idx, line in enumerate(lines):
        loc = "%s:%d" % (source, idx + 1)
        s = line.strip()
        m = QUESTION_RE.match(s)
        if m and m.group(1):
            out["questions"].append({"question": m.group(1), "locator": loc, "quote": s})
            continue
        if QUESTION_LINE_RE.match(s) and len(s) > 3:
            out["questions"].append({"question": s.rstrip("?").strip(), "locator": loc, "quote": s})
            continue
        m = ALIAS_RE.match(s)
        if m:
            out["aliases"].append({"raw": m.group(1), "locator": loc, "quote": s})
            continue
        m = ARROW_RE.match(s)
        if m:
            out["aliases"].append({"raw": "%s = %s" % (m.group(1), m.group(2)), "locator": loc, "quote": s})
            continue
        if re.search(r"\bversion\b|\bv\d+\b|正式版|最终版|final|supersede|revision", s, re.I):
            out["version_notes"].append({"text": s, "locator": loc, "quote": s})
        low = s.lower()
        if re.match(r"^(files|expected|manifest|index|inventory|文件清单)\s*[:：]?\s*$", low):
            in_files_section = True
            continue
        if in_files_section:
            if not s:
                in_files_section = False
                continue
            item = re.sub(r"^[-*•\d.)\s]+", "", s).strip()
            if item:
                out["expected_files"].append({"path": item, "locator": loc, "quote": s})
    return out


def search_index(entries_text):
    """构建可检索索引：[(source, text)]，供问答使用。"""
    return entries_text


def answer_question(question, corpus, versions, duplicates, catalog):
    """best-effort 问答。返回 (answer, evidence, confidence, answer_type)。"""
    q = question.lower()
    ev = []
    if re.search(r"version|正式|最终|final|版本", q):
        rel = [v for v in versions if _group_match(v, q)]
        if rel:
            return ("version_group", _describe_versions(rel),
                    [{"locator": "library.versions", "quote": json.dumps(rel, ensure_ascii=False)}], "medium")
    if re.search(r"duplicate|重复|same|copy", q):
        if duplicates:
            return ("duplicates", "found %d duplicate group(s)" % len(duplicates),
                    [{"locator": "failures.duplicates", "quote": json.dumps(duplicates, ensure_ascii=False)}], "high")
    if re.search(r"how many|多少|count|number of", q):
        return ("count", "%d files" % len(catalog),
                [{"locator": "library.catalog", "quote": "%d files cataloged" % len(catalog)}], "high")
    # 通用文本检索
    toks = [t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", q) if len(t) > 2]
    best = None
    for source, text in corpus:
        tl = text.lower()
        score = sum(1 for t in toks if t in tl)
        if score > 0 and (best is None or score > best[0]):
            best = (score, source, text)
    if best:
        snippet = best[2][:300]
        return ("text_match", "best match in %s" % best[1],
                [{"locator": best[1], "quote": snippet}], "low")
    return ("no_answer", "no matching evidence", [], "low")


def _group_match(group, q):
    blob = json.dumps(group, ensure_ascii=False).lower()
    toks = [t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", q) if len(t) > 2]
    return any(t in blob for t in toks)


def _describe_versions(groups):
    parts = []
    for g in groups:
        for m in g.get("members", []):
            parts.append("%s(%s)" % (m.get("source"), m.get("version_role")))
    return "; ".join(parts)


# --------------------------------------------------------------------------- #
# 结果契约与骨架（供 main.py 编排使用）
# --------------------------------------------------------------------------- #

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}

EXTRAS = ("status", "sources", "uncertainty", "change_log",
          "errors", "degradations", "pending_human", "runtime")
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

CONTRACT_ALIAS = {
    "catalog": "library",
    "inventory": "library",
    "manifest": "library",
    "collection": "library",
    "evidences": "evidence",
    "evidence_map": "evidence",
    "changes": "operations",
    "operations_log": "operations",
    "error_records": "failures",
}


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def deep_placeholder(v):
    if isinstance(v, dict):
        return {k: deep_placeholder(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def read_contract(case):
    if not isinstance(case, dict):
        return None
    return (case.get("output_contract") or case.get("outputContract")
            or case.get("output_schema") or case.get("result_contract")
            or case.get("contract"))


def normalize_contract(contract):
    if isinstance(contract, dict) and contract:
        return list(contract.keys()), contract
    if isinstance(contract, list) and contract:
        keys = [k if isinstance(k, str) else str(k) for k in contract]
        return keys, {k: None for k in keys}
    return list(DEFAULT_CONTRACT.keys()), DEFAULT_CONTRACT


def build_result(case_id, contract, data):
    keys, cmap = normalize_contract(contract)
    result = {"case_id": case_id}
    for key in keys:
        if key in data:
            result[key] = data[key]
        elif key in CONTRACT_ALIAS and CONTRACT_ALIAS[key] in data:
            result[key] = data[CONTRACT_ALIAS[key]]
        else:
            result[key] = deep_placeholder(cmap.get(key))
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in EXTRAS:
        if extra in data:
            result.setdefault(extra, data[extra])
    return result


def empty_data(status="partial"):
    return {
        "library": {"catalog": {}, "hierarchy": {}, "metadata": {},
                    "versions": [], "evidence_map": {}, "questions": []},
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "evidence_map": {"schema_version": SCHEMA_VERSION,
                                      "claims": [], "by_subject": {}, "conflicts": []},
                     "conflicts": []},
        "operations": [],
        "failures": {"skipped": [], "conflicts": [], "permission_errors": [],
                     "duplicates": [], "recoveries": [], "missing_references": []},
        "status": status,
        "sources": [],
        "uncertainty": {},
        "change_log": [],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime": {},
    }


def phase_plan():
    return [
        {"phase": "0_read_task", "request_budget": 3, "time_budget_s": 60,
         "goal": "读 case.json+task.md，确定 output_contract 与目录维度"},
        {"phase": "1_skeleton", "request_budget": 1, "time_budget_s": 60,
         "goal": "python3 -B scripts/main.py 立即落盘 result.json 骨架(partial)"},
        {"phase": "2_inventory", "request_budget": 3, "time_budget_s": 90,
         "goal": "读 inventory.json：文件/目录/权限/类型/哈希/编码"},
        {"phase": "3_extract", "request_budget": 2, "time_budget_s": 180,
         "goal": "pdftotext 抽取文本层；bib/ris/json 已含文本"},
        {"phase": "4_semantic", "request_budget": 8, "time_budget_s": 240,
         "goal": "抽取标题/作者/年份/期刊/DOI/arXiv，判类别/主题/标签/版本，写 decisions.json"},
        {"phase": "5_dryrun", "request_budget": 2, "time_budget_s": 90,
         "goal": "重跑 --decisions 干跑，核对去重/版本/命名冲突"},
        {"phase": "6_apply", "request_budget": 1, "time_budget_s": 90,
         "goal": "重跑 --apply 复制到 output/library，写 rollback.json"},
        {"phase": "7_selftest", "request_budget": 3, "time_budget_s": 90,
         "goal": "selftest.py + 清单勾选，补 limitations，定最终 status"},
    ]
