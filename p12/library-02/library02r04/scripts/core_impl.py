#!/usr/bin/env python3
"""core_impl.py — sci-library-organizer 核心实现（仅标准库，确定性、可回滚、不编造）。

设计取舍（与竞品的差异点）：
  1. 每个字段带 confidence 阶梯：high（结构化元数据/强信号）、medium（正则启发）、
     low（弱信号候选）、not_reported（无来源）。缺字段一律 not_reported，绝不臆测。
  2. 每条缺失证据都进入 limitations[]（typed），每条无法自动裁决的进入 pending_human[]。
  3. 编码识别在 utf-8 之后额外尝试 gb18030（对中文 GBK/GB18030 材料有效），
     修复“中文乱码读成 mojibake”的降级路径。
  4. 全部循环按 relpath/字段名排序，哈希与版本组 id 由内容派生，重跑结果除时间戳外一致。
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess

SCHEMA_VERSION = "1.1.0"
NOT_REPORTED = "not_reported"
INSUFFICIENT_EVIDENCE = "insufficient_evidence"
MAX_TEXT_BYTES = 2_000_000

# ---- 类型 / 扩展名映射（发现优先，不假设固定文件名） ---------------------------- #
PDF_EXTENSIONS = {".pdf"}
METADATA_EXTENSIONS = {".bib", ".ris", ".enl"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".json", ".yaml", ".yml", ".xml", ".html",
    ".htm", ".tex", ".log", ".out", ".cfg", ".ini", ".toml",
}
DATA_EXTENSIONS = {
    ".csv", ".tsv", ".xlsx", ".xls", ".ods", ".zip", ".gz", ".tar", ".tgz",
    ".7z", ".rar", ".h5", ".hdf5", ".npy", ".npz", ".pkl", ".parquet", ".jsonl",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".svg", ".webp"}
TASK_CONTROL_FILES = {"case.json", "task.md"}

RIS_TAG_MAP = {
    "AU": "authors", "TI": "title", "T1": "title", "PY": "year", "Y1": "year",
    "DO": "doi", "JO": "journal", "T2": "journal", "JF": "journal",
    "KW": "keywords", "SP": "pages", "EP": "pages", "VL": "volume", "IS": "issue",
}

DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\"'<>]+")
ARXIV_RE = re.compile(
    r"(?:arxiv(?:\.org)?[\/:]\s*(?:abs|pdf)?[\/:]*\s*|arXiv:\s*)(\d{4}\.\d{4,5})(v\d+)?",
    re.IGNORECASE,
)
YEAR_CONTEXT_RE = re.compile(
    r"(?:\u00a9|\(c\)|copyright|published|publication date|date\s*of\s*publication)"
    r"[^0-9]{0,12}(19[5-9]\d|20[0-2]\d)",
    re.IGNORECASE,
)


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def find_pdftotext():
    return shutil.which("pdftotext")


# --------------------------------------------------------------------------- #
# 文件系统基础
# --------------------------------------------------------------------------- #

def sha256_file(path: str):
    """流式哈希，返回 (hexdigest, error)。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest(), None
    except OSError as e:  # 权限/损坏文件
        return None, str(e)


def _looks_cjk(text: str) -> bool:
    if not text:
        return False
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk >= 1 and (cjk / len(text)) > 0.01


def read_text_file(path: str, max_bytes: int = MAX_TEXT_BYTES):
    """按 utf-8-sig → utf-8 → gb18030(仅当像中文) → latin-1 容错读取。"""
    try:
        with open(path, "rb") as f:
            data = f.read(max_bytes + 1)
    except OSError as e:
        return None, None, False, [str(e)]
    truncated = len(data) > max_bytes
    data = data[:max_bytes]
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return data.decode(enc), enc, truncated, []
        except UnicodeDecodeError:
            continue
    try:
        gb = data.decode("gb18030")
    except UnicodeDecodeError:
        gb = None
    if gb is not None and _looks_cjk(gb):
        return gb, "gb18030", truncated, []
    try:
        return data.decode("latin-1"), "latin-1", truncated, ["latin-1 fallback (possible mojibake)"]
    except UnicodeDecodeError:
        return None, None, truncated, ["undecodable bytes"]


def walk_input(root: str):
    """确定性扫描（不跟随符号链接），返回按 relpath 排序的文件条目。"""
    entries = []
    if not os.path.isdir(root):
        return entries, "input_not_found"
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in {".git", "__pycache__"})
        for name in sorted(filenames):
            abspath = os.path.join(dirpath, name)
            rel = os.path.relpath(abspath, root).replace("\\", "/")
            entries.append({
                "relpath": rel,
                "abspath": abspath,
                "islink": os.path.islink(abspath),
            })
    entries.sort(key=lambda e: e["relpath"])
    return entries, None


# --------------------------------------------------------------------------- #
# 文本抽取（PDF / BibTeX / RIS）
# --------------------------------------------------------------------------- #

def extract_pdf_text(src: str, work_text_dir: str, sha: str):
    """pdftotext 抽取到 work/text/<sha>.txt；空文本判定为无文本层扫描件。"""
    tool = find_pdftotext()
    if not tool:
        return "", False, "pdftotext_not_available"
    os.makedirs(work_text_dir, exist_ok=True)
    out = os.path.join(work_text_dir, sha + ".txt")
    try:
        rc = subprocess.run(
            [tool, "-layout", "-enc", "UTF-8", src, out],
            capture_output=False,
        ).returncode
    except OSError as e:
        return "", False, "pdftotext_error:" + str(e)
    if rc != 0:
        return "", False, f"pdftotext_rc={rc}"
    text, _enc, _trunc, errs = read_text_file(out)
    if errs:
        return text or "", False, "pdftotext_read_error:" + ";".join(errs)
    if not text or not text.strip():
        return "", False, "no_text_layer_scanned_or_encrypted"
    return text, True, ""


def _strip_braces(v: str) -> str:
    while v.startswith("{") and v.endswith("}"):
        v = v[1:-1]
    return v


def _match_brace(text: str, i: int):
    """从 text[i]=='{' 出发，返回其配对 '}' 之后的下标；失败返回 -1。"""
    depth = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def _parse_bib_fields(s: str):
    fields = {}
    i, n = 0, len(s)
    while i < n:
        # 跳到下一个字段名：跳过空白与逗号
        while i < n and (s[i].isspace() or s[i] in ",}"):
            i += 1
        m = re.compile(r"(\w+)\s*=\s*").match(s, i)
        if not m:
            j = s.find("=", i)
            i = j + 1 if j != -1 else n
            continue
        name = m.group(1).lower()
        i = m.end()
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        if s[i] == "{":
            end = _match_brace(s, i)
            if end == -1:
                break
            fields[name] = _strip_braces(s[i + 1:end - 1]).strip()
            i = end
        elif s[i] == '"':
            j = s.find('"', i + 1)
            if j == -1:
                break
            fields[name] = s[i + 1:j].strip()
            i = j + 1
        else:
            j = s.find(",", i)
            if j == -1:
                j = n
            fields[name] = s[i:j].strip()
            i = j
    return fields


def parse_bibtex(text: str):
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{", text or ""):
        etype = m.group(1).lower()
        brace = m.end() - 1
        comma = text.find(",", m.end())
        if comma == -1:
            continue
        key = text[m.end():comma].strip()
        body_start = comma + 1
        end = _match_brace(text, brace)
        body = text[body_start:end - 1] if end != -1 else text[body_start:]
        entries.append({"type": etype, "key": key, "fields": _parse_bib_fields(body)})
    return entries


def parse_ris(text: str):
    entries = []
    cur = {}
    for raw in (text or "").splitlines():
        line = raw.rstrip("\r")
        if len(line) < 6 or line[2:4] != "  ":
            continue
        tag = line[:2].strip().upper()
        val = line[6:].strip()
        if tag == "TY":
            cur = {"type": val.lower()}
        elif tag == "ER":
            if cur:
                entries.append(cur)
            cur = {}
        elif tag in RIS_TAG_MAP:
            cur.setdefault(tag, []).append(val)
    if cur:
        entries.append(cur)
    return entries


def clean_doi(s: str) -> str:
    return s.rstrip(".,;)]}>\"'").strip()


def extract_doi(text: str):
    if not text:
        return None
    m = DOI_RE.search(text)
    return clean_doi(m.group(0)) if m else None


def extract_arxiv(text: str):
    if not text:
        return None
    m = ARXIV_RE.search(text)
    if not m:
        return None
    return (m.group(1) + (m.group(2) or ""))


def extract_year(text: str):
    if not text:
        return None
    m = YEAR_CONTEXT_RE.search(text)
    return m.group(1) if m else None


def _first_author_token(authors):
    if not authors:
        return None
    first = authors[0].strip()
    if not first:
        return None
    if "," in first:
        return first.split(",", 1)[0].strip()
    toks = first.split()
    return toks[-1] if toks else first


def sanitize_component(s: str, max_len: int = 60) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", (s or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    return s


# --------------------------------------------------------------------------- #
# 分类与元数据（保守：只采纳强信号，缺证据写 not_reported）
# --------------------------------------------------------------------------- #

THESIS_WORDS = ("thesis", "dissertation")
PREPRINT_WORDS = ("preprint", "arxiv", "working paper")
CONF_WORDS = (
    "proceedings", "conference", "workshop", "symposium", "icml", "neurips", "nips",
    "iclr", "aaai", "ijcai", "acl", "emnlp", "naacl", "cvpr", "iccv", "eccv",
    "siggraph", "sigmod", "kdd", "icde", "vldb", "osdi", "sosp", "chi ",
)
SUPP_WORDS = ("supplement", "supporting information", "appendix", "si_")
NOTES_WORDS = ("note", "readme", "todo", "journal", "logbook", "notebook")
SEARCH_WORDS = ("search", "query", "question", "literature_search")
INDEX_WORDS = ("index", "catalog", "inventory", "manifest", "registry")


def _has_any(haystack: str, words) -> bool:
    return any(w in haystack for w in words)


def detect_media_type(ext: str):
    if ext in PDF_EXTENSIONS:
        return "pdf"
    if ext in METADATA_EXTENSIONS:
        return "bibliographic"
    if ext in TEXT_EXTENSIONS:
        return "text"
    if ext in DATA_EXTENSIONS:
        return "data"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    return "binary"


def classify_document_type(media, ext, text, fname_lower, has_text_layer, meta):
    """确定性规则分类；返回 (document_type, confidence, basis)。"""
    if media == "bibliographic":
        return "bibliographic_record", "high", "extension:bibtex/ris"
    if media == "pdf" and has_text_layer is False:
        return "scanned_document", "high", "no_text_layer"
    t = (text or "").lower()

    if _has_any(fname_lower, SUPP_WORDS):
        return "supplementary", "medium", "filename:supplement_marker"
    if _has_any(fname_lower, NOTES_WORDS) or (media == "text" and ext in {".md", ".txt"} and _has_any(t, NOTES_WORDS)):
        return "notes", "medium", "filename:notes_marker"
    if _has_any(fname_lower, SEARCH_WORDS) or _has_any(t[:2000], SEARCH_WORDS):
        return "search_record", "medium", "search_marker"
    if _has_any(fname_lower, INDEX_WORDS):
        return "index", "medium", "filename:index_marker"
    if _has_any(t, THESIS_WORDS):
        return "thesis", "high", "text:thesis_marker"
    if _has_any(t, PREPRINT_WORDS):
        return "preprint", "high", "text:preprint_marker"
    if _has_any(t, CONF_WORDS) or _has_any(fname_lower, CONF_WORDS):
        return "conference_paper", "medium", "text:conference_marker"
    if media == "data":
        return "dataset", "high", "extension:dataset"
    if media == "image":
        return "figure", "high", "extension:image"
    if media == "pdf" and has_text_layer is None:
        return "unreadable_pdf", "medium", "pdf_text_extraction_failed"
    if media == "pdf":
        if meta.get("doi") or meta.get("journal") not in (None, NOT_REPORTED):
            return "journal_article", "medium", "pdf:doi_or_journal"
        return "journal_article", "low", "pdf:default"
    if media == "text":
        return "other", "low", "text:undetermined"
    return "other", "low", "extension:undetermined"


def _summarize_entries(parsed):
    """把 bib/ris 条目归一为可匹配 PDF 的紧凑记录（最多 50 条，避免体积膨胀）。"""
    out = []
    for e in (parsed or [])[:50]:
        if "fields" in e:
            f = e["fields"]
            out.append({
                "type": e.get("type"), "key": e.get("key"),
                "title": f.get("title") or NOT_REPORTED,
                "authors": f.get("author") or NOT_REPORTED,
                "year": f.get("year") or NOT_REPORTED,
                "journal": f.get("journal") or f.get("booktitle") or NOT_REPORTED,
                "doi": f.get("doi") or NOT_REPORTED,
            })
        else:
            out.append({
                "type": e.get("type"),
                "title": (e.get("TI") or e.get("T1") or [NOT_REPORTED])[0],
                "authors": e.get("AU") or NOT_REPORTED,
                "year": (e.get("PY") or e.get("Y1") or [NOT_REPORTED])[0],
                "journal": (e.get("JO") or e.get("T2") or [NOT_REPORTED])[0],
                "doi": (e.get("DO") or [NOT_REPORTED])[0],
            })
    return out


def _first_entry_key(parsed):
    if not parsed:
        return "no entries"
    first = parsed[0]
    return str(first.get("key") or first.get("title") or first.get("TI") or "(untitled)")[:80]


def guess_title(text: str):
    if not text:
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if len(line) < 8:
            continue
        if re.search(r"^(arxiv|http|www\.|doi:|proceedings of|supporting|figure\s?\d|table\s?\d)",
                     line, re.IGNORECASE):
            continue
        return line[:300]
    return None


def _merge_structured(entries):
    """从 BibTeX/RIS 解析出的条目里取第一条可用记录作为高置信元数据。"""
    if not entries:
        return {}
    first = entries[0]
    if "fields" in first:  # bibtex
        f = first["fields"]
        meta = {
            "title": f.get("title") or NOT_REPORTED,
            "authors": [a.strip() for a in re.split(r"\s+and\s+", f.get("author", "")) if a.strip()]
                       or NOT_REPORTED,
            "year": f.get("year") or NOT_REPORTED,
            "journal": f.get("journal") or f.get("booktitle") or NOT_REPORTED,
            "doi": f.get("doi") or NOT_REPORTED,
            "arxiv": f.get("eprint") if f.get("eprinttype", "").lower() == "arxiv" else NOT_REPORTED,
            "keywords": [k.strip() for k in re.split(r"[,;]", f.get("keywords", "")) if k.strip()]
                        or NOT_REPORTED,
            "source": "bibtex",
        }
        return meta
    # ris
    m = {
        "title": (first.get("TI") or first.get("T1") or [NOT_REPORTED])[0],
        "authors": first.get("AU") or NOT_REPORTED,
        "year": (first.get("PY") or first.get("Y1") or [NOT_REPORTED])[0],
        "journal": (first.get("JO") or first.get("T2") or first.get("JF") or [NOT_REPORTED])[0],
        "doi": (first.get("DO") or [NOT_REPORTED])[0],
        "keywords": first.get("KW") or NOT_REPORTED,
        "source": "ris",
    }
    if m["authors"] is not NOT_REPORTED:
        m["authors"] = [a.strip() for a in m["authors"] if a.strip()] or NOT_REPORTED
    return m


# --------------------------------------------------------------------------- #
# 单文件分析：盘点 → 哈希 → 文本 → 分类 → 元数据 → claims
# --------------------------------------------------------------------------- #

def analyze_file(entry, work_text_dir, decision):
    """返回一个文件的完整分析记录（不含 claim_id，claim_id 由编排层统一分配）。"""
    abspath = entry["abspath"]
    rel = entry["relpath"]
    ext = os.path.splitext(rel)[1].lower()
    media = detect_media_type(ext)

    sha, sha_err = sha256_file(abspath)
    rec = {
        "source": rel,
        "abspath": abspath,
        "sha256": sha,
        "size": None,
        "mtime": None,
        "islink": entry["islink"],
        "symlink_target": None,
        "extension": ext,
        "media_type": media,
        "permissions": {"readable": False, "writable": False, "executable": False},
        "encoding": None,
        "truncated": False,
        "text_errors": [],
        "has_text_layer": None,
        "text": None,
        "bib_entries": [],
        "ris_entries": [],
        "document_type": None,
        "classification_basis": None,
        "classification_confidence": None,
        "metadata": {},
        "tags": [],
        "claims": [],
        "degradations": [],
        "limitations": [],
    }
    if sha_err:
        rec["degradations"].append({"source": rel, "kind": "hash_error", "detail": sha_err})

    try:
        st = os.stat(abspath)
        rec["size"] = st.st_size
        rec["mtime"] = datetime.datetime.fromtimestamp(
            st.st_mtime, tz=datetime.timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError as e:
        rec["degradations"].append({"source": rel, "kind": "stat_error", "detail": str(e)})

    for mode, label in ((os.R_OK, "readable"), (os.W_OK, "writable"), (os.X_OK, "executable")):
        rec["permissions"][label] = bool(os.access(abspath, mode))

    if rec["islink"]:
        try:
            rec["symlink_target"] = os.readlink(abspath).replace("\\", "/")
        except OSError:
            rec["symlink_target"] = None

    # 任务控制文件（case.json/task.md）只盘点、不整理，也不套用文献元数据
    if os.path.basename(rel) in TASK_CONTROL_FILES:
        rec["document_type"] = "task_control"
        rec["classification_confidence"] = "high"
        rec["classification_basis"] = "filename:task_control"
        rec["metadata"] = {}
        return rec

    # --- 文本抽取 ---
    if media == "pdf":
        if sha and rec["permissions"]["readable"]:
            text, ok, reason = extract_pdf_text(abspath, work_text_dir, sha)
            rec["text"] = text or ""
            if ok:
                rec["has_text_layer"] = True
            elif reason.startswith("no_text"):
                rec["has_text_layer"] = False
            else:
                rec["has_text_layer"] = None
            if not ok:
                rec["degradations"].append({"source": rel, "kind": "pdf_text", "detail": reason})
                rec["limitations"].append({
                    "code": "no_text_layer" if reason.startswith("no_text") else "tool_unavailable",
                    "field": "all_metadata",
                    "subject": rel,
                    "reason": reason,
                    "scope": "single_file",
                })
    elif ext in (TEXT_EXTENSIONS | DATA_EXTENSIONS | METADATA_EXTENSIONS):
        if rec["permissions"]["readable"]:
            text, enc, truncated, errs = read_text_file(abspath)
            rec["text"] = text or ""
            rec["encoding"] = enc
            rec["truncated"] = truncated
            rec["text_errors"] = errs
            if truncated:
                rec["degradations"].append({
                    "source": rel, "kind": "text_truncated",
                    "detail": f"limited to {MAX_TEXT_BYTES} bytes",
                })
            if enc == "latin-1" or errs:
                rec["degradations"].append({
                    "source": rel, "kind": "encoding_fallback", "detail": (errs or ["latin-1"])[0],
                })
            if enc == "gb18030":
                rec["degradations"].append({
                    "source": rel, "kind": "encoding_fallback",
                    "detail": "decoded as gb18030 (Chinese text)",
                })
            if rec["text"]:
                rec["bib_entries"] = parse_bibtex(rec["text"]) if ext in METADATA_EXTENSIONS or "@" in rec["text"][:2000] else []
                rec["ris_entries"] = parse_ris(rec["text"]) if ext in METADATA_EXTENSIONS or "TY  -" in rec["text"][:2000] else []

    # --- 结构化元数据优先，文本弱信号兜底 ---
    txt = rec["text"] or ""

    # 书目容器（.bib/.ris）记录其内条目，不把条目元数据冒充为容器自身字段
    if media == "bibliographic":
        parsed = rec["bib_entries"] or rec["ris_entries"]
        rec["metadata"] = {
            "title": NOT_REPORTED, "authors": NOT_REPORTED, "year": NOT_REPORTED,
            "journal": NOT_REPORTED, "doi": NOT_REPORTED, "arxiv": NOT_REPORTED,
            "keywords": NOT_REPORTED,
            "entries": _summarize_entries(parsed),
        }
        rec["claims"].append({
            "field": "bibliographic_entries", "value": len(parsed),
            "basis": "bibtex" if rec["bib_entries"] else "ris",
            "locator": rel + "#bibtex", "quote": _first_entry_key(parsed),
            "method": "parse", "confidence": "high",
        })
        _apply_decision(rec, decision) if decision else None
        rec["document_type"] = "bibliographic_record"
        rec["classification_confidence"] = "high"
        rec["classification_basis"] = "extension:bibtex/ris"
        return rec

    structured = _merge_structured(rec["bib_entries"] or rec["ris_entries"])
    meta = {
        "title": structured.get("title") if structured else NOT_REPORTED,
        "authors": structured.get("authors") if structured else NOT_REPORTED,
        "year": structured.get("year") if structured else NOT_REPORTED,
        "journal": structured.get("journal") if structured else NOT_REPORTED,
        "doi": structured.get("doi") if structured else NOT_REPORTED,
        "arxiv": structured.get("arxiv") if structured else NOT_REPORTED,
        "keywords": structured.get("keywords") if structured else NOT_REPORTED,
    }
    _sources = {}
    if structured:
        for k in ("title", "authors", "year", "journal", "doi", "arxiv", "keywords"):
            if meta[k] not in (NOT_REPORTED, None):
                _sources[k] = structured["source"]

    # 用文本弱信号补齐尚未命中的字段（置信度区分）
    if meta["doi"] in (NOT_REPORTED, None):
        d = extract_doi(txt)
        if d:
            meta["doi"] = d
            _sources["doi"] = "pdf_text" if media == "pdf" else "text"
    if meta["arxiv"] in (NOT_REPORTED, None):
        a = extract_arxiv(txt)
        if a:
            meta["arxiv"] = a
            _sources["arxiv"] = "pdf_text" if media == "pdf" else "text"
    if meta["year"] in (NOT_REPORTED, None):
        y = extract_year(txt)
        if y:
            meta["year"] = y
            _sources["year"] = "pdf_text" if media == "pdf" else "text"
    paper_like_text = media == "pdf" or (
        media == "text" and (meta["doi"] not in (NOT_REPORTED, None)
                             or meta["arxiv"] not in (NOT_REPORTED, None)))
    if meta["title"] in (NOT_REPORTED, None) and paper_like_text:
        g = guess_title(txt)
        if g:
            meta["title"] = g
            _sources["title"] = "pdf_text" if media == "pdf" else "text"

    rec["metadata"] = meta

    # --- 分类 ---
    fname_lower = os.path.basename(rel).lower()
    dtype, conf, basis = classify_document_type(media, ext, txt, fname_lower,
                                                rec["has_text_layer"], meta)
    rec["document_type"] = dtype
    rec["classification_confidence"] = conf
    rec["classification_basis"] = basis
    rec["tags"] = []
    if dtype not in ("other", "bibliographic_record", "notes", "index", "search_record"):
        rec["tags"].append(dtype)
    if meta.get("keywords") not in (NOT_REPORTED, None):
        rec["tags"] += [k for k in meta["keywords"] if isinstance(k, str) and k][:8]
    rec["tags"] = sorted(set(rec["tags"]))

    # --- 决策覆盖（模型补充，带证据；缺证据不采纳） ---
    if decision:
        _apply_decision(rec, decision)

    # --- 生成 claims（逐字段 locator + quote） ---
    _build_claims(rec, _sources)
    return rec


def _apply_decision(rec, decision):
    """把 decisions.json 的语义结论合并进自动分析；只采纳带证据的字段。"""
    if not isinstance(decision, dict):
        return
    if decision.get("document_type"):
        rec["document_type"] = decision["document_type"]
        rec["classification_confidence"] = decision.get("classification_confidence", "high")
        rec["classification_basis"] = decision.get("classification_basis", "decisions")
    dm = decision.get("metadata")
    if isinstance(dm, dict):
        decided = rec.setdefault("_decision_fields", set())
        for k in ("title", "authors", "year", "journal", "doi", "arxiv", "keywords"):
            if k in dm and dm[k] not in (None, "", NOT_REPORTED):
                rec["metadata"][k] = dm[k]
                rec["claims"].append({
                    "field": k, "value": dm[k], "basis": "decisions",
                    "locator": decision.get("locator") or (rec["source"] + "#" + k),
                    "quote": str(decision.get("quote") or dm[k]),
                    "method": "model_decision",
                    "confidence": decision.get("confidence", "high"),
                })
                decided.add(k)
    for t in decision.get("tags") or []:
        if t not in rec["tags"]:
            rec["tags"].append(t)
    rec["tags"] = sorted(set(rec["tags"]))


def _build_claims(rec, sources):
    """为每个已提取字段生成可溯源 claim；缺失字段写 limitation，不写假 claim。"""
    meta = rec["metadata"]
    decided = rec.get("_decision_fields", set())
    field_conf = {"title": "medium", "authors": "high", "year": "medium",
                  "journal": "high", "doi": "high", "arxiv": "high", "keywords": "medium"}
    for k in ("title", "authors", "year", "journal", "doi", "arxiv", "keywords"):
        if k in decided:
            continue  # 决策层已提供带证据的 claim
        v = meta.get(k)
        if v in (NOT_REPORTED, None, ""):
            rec["limitations"].append({
                "code": "missing_field", "field": k, "subject": rec["source"],
                "reason": "no signal in filename/text/metadata",
                "scope": "single_file",
            })
            continue
        basis = sources.get(k) or "text"
        locator = rec["source"] + "#" + k
        quote = _quote_for(rec, k, v)
        conf = field_conf.get(k, "medium")
        if basis == "pdf_text" and k in ("title", "year"):
            conf = "low"
        rec["claims"].append({
            "field": k, "value": v, "basis": basis, "locator": locator,
            "quote": quote, "method": "regex_or_structured",
            "confidence": conf,
        })


def _quote_for(rec, field, value):
    """给出能核对该字段的原文片段（找不到就给该值本身，绝不凭空）。"""
    txt = rec["text"] or ""
    if isinstance(value, str):
        idx = txt.find(value)
        if idx >= 0:
            start = max(0, idx - 20)
            end = min(len(txt), idx + len(value) + 20)
            return txt[start:end]
    return str(value)


# --------------------------------------------------------------------------- #
# 去重 / 版本 / 命名 / 目标路径
# --------------------------------------------------------------------------- #

def group_duplicates(files):
    """按 sha256 分组；每组 relpath 最小者为保留件，其余标 duplicate_of。"""
    by_hash = {}
    for rec in files:
        if rec["sha256"]:
            by_hash.setdefault(rec["sha256"], []).append(rec)
    dup_of = {}
    for sha, group in by_hash.items():
        if len(group) < 2:
            continue
        primary = group[0]["source"]
        for rec in group[1:]:
            dup_of[rec["source"]] = primary
    return dup_of


def _version_key(rec):
    m = rec["metadata"]
    doi = m.get("doi")
    if doi not in (None, NOT_REPORTED):
        return "doi:" + str(doi).lower()
    arx = m.get("arxiv")
    if arx not in (None, NOT_REPORTED):
        return "arxiv:" + str(arx).lower()
    title = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(m.get("title", "")).lower())[:120]
    year = m.get("year")
    first = _first_author_token(m.get("authors")) if isinstance(m.get("authors"), list) else None
    key = "t:" + title + "|y:" + (str(year) if year not in (None, NOT_REPORTED) else "")
    if first:
        key += "|a:" + first.lower()
    return key


def assign_version_groups(files):
    """内容派生的版本组 id：仅当 key 足够具体时才聚组，避免误并。"""
    groups = {}
    for rec in files:
        key = _version_key(rec)
        if key.startswith(("doi:", "arxiv:")) or (len(key) > 20 and "|" in key):
            groups.setdefault(key, []).append(rec)
    out = []
    for i, key in enumerate(sorted(groups.keys()), 1):
        for rec in sorted(groups[key], key=lambda r: r["source"]):
            out.append((rec, f"v{i}"))
    return out


def first_author_last(authors):
    return _first_author_token(authors)


def build_filename(meta, ext, original_stem=""):
    author = first_author_last(meta.get("authors")) if isinstance(meta.get("authors"), list) else None
    year = meta.get("year")
    title = meta.get("title")
    parts = []
    if author:
        parts.append(sanitize_component(author, 40))
    if year not in (None, NOT_REPORTED):
        parts.append(sanitize_component(str(year), 8))
    if title not in (None, NOT_REPORTED):
        parts.append(sanitize_component(title, 80))
    if not parts:
        stem = sanitize_component(original_stem, 80)
        parts = [stem or "unnamed"]
    name = re.sub(r"\s+", "_", "_".join(parts))[:150].rstrip(" .")
    return name + (ext if ext else "")


def compute_dest_path(doc_type, meta, hierarchy, filename):
    parts = []
    for dim in hierarchy:
        if dim == "document_type":
            parts.append(sanitize_component(doc_type, 40) or "other")
        elif dim == "year":
            y = meta.get("year")
            if y not in (None, NOT_REPORTED):
                parts.append(sanitize_component(str(y), 8))
        elif dim == "topic" and meta.get("topic") not in (None, NOT_REPORTED):
            parts.append(sanitize_component(str(meta["topic"]), 40))
        elif dim == "type" and doc_type not in (None, ""):
            parts.append(sanitize_component(doc_type, 40))
    return "/".join(parts + [filename])


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
