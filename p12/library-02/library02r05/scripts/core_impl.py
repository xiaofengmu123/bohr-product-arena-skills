#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研资料整理纯逻辑库（仅 Python 标准库）。

本文件只包含可复用、无副作用的确定性函数：编码探测、哈希、盘点、
文本抽取、元数据正则、分类、标签、命名、去重、版本聚合、证据映射、
契约归一与 result 组装。任何结论都带 locator + 逐字 quote，缺失写
not_reported，绝不编造作者/年份/DOI。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import unicodedata
from datetime import datetime, timezone

SCHEMA_VERSION = "2.1.0"

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

# 文件类型：扩展名 → document_type（无内容证据时的弱默认）
EXT_DOC_TYPE = {
    ".pdf": "journal_article",
    ".bib": "bibliography",
    ".ris": "bibliography",
    ".enl": "bibliography",
    ".csv": "dataset",
    ".tsv": "dataset",
    ".xlsx": "dataset",
    ".xls": "dataset",
    ".json": "dataset",
    ".yaml": "dataset",
    ".yml": "dataset",
    ".zip": "archive",
    ".tar": "archive",
    ".gz": "archive",
    ".7z": "archive",
    ".png": "scan",
    ".jpg": "scan",
    ".jpeg": "scan",
    ".tif": "scan",
    ".tiff": "scan",
    ".svg": "figure",
    ".md": "note",
    ".txt": "note",
    ".docx": "manuscript",
    ".doc": "manuscript",
    ".tex": "manuscript",
    ".pptx": "slides",
    ".ppt": "slides",
}

TEXT_EXTS = {".txt", ".md", ".bib", ".ris", ".json", ".csv", ".tsv",
             ".yaml", ".yml", ".xml", ".html", ".log", ".enl", ".tex"}
PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif"}
SKIP_TASK_NAMES = {"case.json", "task.md"}

# 编码探测顺序：gb18030 是 GBK 超集，能覆盖中文乱码恢复。
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

MAX_TEXT_BYTES = 2 * 1024 * 1024

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
ARXIV_RE = re.compile(r"arXiv\s*:\s*(\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)
ARXIV_URL_RE = re.compile(r"arxiv\.org/abs/(\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")

# 预印本 / 学位论文 / 补充材料 / 会议的内容信号（逐字匹配，供 evidence 引用）。
CONTENT_SIGNALS = {
    "preprint": ("preprint", "arXiv", "working paper", "under review", "submitted to"),
    "thesis": ("thesis", "dissertation", "学位论文", "博士学位", "硕士学位"),
    "conference_paper": ("proceedings", "conference", "symposium", "workshop", "ACM", "IEEE"),
    "supplementary": ("supplementary", "supplemental", "supporting information", "appendix", "补充材料"),
    "erratum": ("erratum", "corrigendum", "retraction"),
}

# 主题/标签受控词表（可复用，见 references/rules.md）。仅当关键词在原文
# 逐字出现时才打标签并附 quote；不命中则标 unclassified，绝不臆测。
TAG_VOCAB = [
    ("object:protein", ["protein", "proteome", "enzyme", "peptide"]),
    ("object:gene", ["gene", "genome", "genetic", "DNA", "RNA", "transcript", "mutation"]),
    ("object:cell", ["tumor", "cancer", "tissue", "immune", "apoptosis", "lymphocyte"]),
    ("object:material", ["material", "alloy", "polymer", "ceramic", "composite"]),
    ("object:nanomaterial", ["nanoparticle", "nanotube", "nanowire", "quantum dot", "perovskite"]),
    ("object:climate", ["climate", "atmospheric", "emission", "precipitation", "CO2"]),
    ("object:ml", ["neural network", "deep learning", "machine learning", "transformer", "language model"]),
    ("object:quantum", ["quantum", "qubit", "entanglement", "superconduct"]),
    ("method:simulation", ["simulation", "DFT", "molecular dynamics", "monte carlo", "finite element"]),
    ("method:experiment", ["experiment", "measured", "synthesized", "characterization", "spectroscopy"]),
    ("method:survey", ["survey", "systematic review", "meta-analysis", "bibliometric"]),
    ("method:benchmark", ["benchmark", "evaluation", "ablation", "baseline"]),
    ("method:statistics", ["regression", "statistical", "p-value", "hypothesis test"]),
    ("material:perovskite", ["perovskite"]),
    ("material:graphene", ["graphene", "graphite", "carbon nanotube"]),
    ("material:metal", ["steel", "aluminum", "titanium", "magnesium", "copper"]),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def find_pdftotext():
    return shutil.which("pdftotext")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str, chunk: int = 1 << 20):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(chunk)
                if not b:
                    break
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


def slugify(text: str, maxlen: int = 120) -> str:
    """把标题/作者转成安全文件名片段，保留中文与常用字符。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = re.sub(r"[^\w\-.]+", "_", s, flags=re.UNICODE)
    s = re.sub(r"_+", "_", s).strip("._")
    if not s:
        return ""
    return s[:maxlen].rstrip("._")


def read_text_file(path: str, max_bytes: int = MAX_TEXT_BYTES):
    """容错读取文本文件，返回 (text, encoding, truncated, error)。"""
    out = {"text": "", "encoding": None, "truncated": False, "error": None}
    try:
        size = os.path.getsize(path)
    except OSError as e:
        out["error"] = str(e)
        return out
    raw = b""
    try:
        with open(path, "rb") as f:
            raw = f.read(max_bytes + 1)
    except OSError as e:
        out["error"] = str(e)
        return out
    if len(raw) > max_bytes:
        out["truncated"] = True
        raw = raw[:max_bytes]
    for enc in TEXT_ENCODINGS:
        try:
            out["text"] = raw.decode(enc)
            out["encoding"] = enc
            return out
        except (UnicodeDecodeError, LookupError):
            continue
    out["text"] = raw.decode("latin-1", errors="replace")
    out["encoding"] = "latin-1"
    return out


def extract_pdf_text(path: str, work_text_dir: str):
    """用 pdftotext 抽取 PDF 文本层。无文本层或失败时如实返回。"""
    tool = find_pdftotext()
    if not tool:
        return {"text": "", "error": "pdftotext not found", "has_text_layer": None}
    sha = sha256_file(path) or sha256_of(os.path.abspath(path).encode("utf-8"))
    out_path = os.path.join(work_text_dir, sha + ".txt")
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("")
        proc = subprocess.run(
            [tool, "-enc", "UTF-8", path, out_path],
            capture_output=True, text=True, timeout=120,
        )
        if os.path.isfile(out_path):
            with open(out_path, "rb") as f:
                data = f.read()
            text = ""
            for enc in TEXT_ENCODINGS:
                try:
                    text = data.decode(enc)
                    break
                except (UnicodeDecodeError, LookupError):
                    continue
        else:
            text = ""
        return {
            "text": text,
            "error": None,
            "has_text_layer": bool(text.strip()),
            "stderr": (proc.stderr or "")[:500],
        }
    except Exception as e:  # noqa: BLE001 — 任何失败都降级，不冒泡
        return {"text": "", "error": str(e), "has_text_layer": None}


def _bracket_fields(text: str, key: str):
    """提取 BibTeX 形如 key = {...} 的字段（近似但可逐字引用）。"""
    out = []
    pat = re.compile(
        key + r"\s*=\s*[{\"](.*?)[}\"]", re.IGNORECASE | re.DOTALL)
    for m in pat.finditer(text):
        v = m.group(1).strip()
        if v:
            out.append(v)
    return out


def parse_bibtex(text: str):
    """解析 BibTeX 文本，返回 entry 列表（每项带原文字段）。"""
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{([^{}]*),", text):
        etype = m.group(1)
        citekey = m.group(2).strip()
        # 取到下一个 @ 或字符串末尾作为本 entry 范围
        start = m.start()
        nxt = text.find("@", m.end())
        end = nxt if nxt > m.end() else len(text)
        body = text[start:end]
        entry = {
            "type": etype,
            "citekey": citekey,
            "title": _bracket_fields(body, "title"),
            "author": _bracket_fields(body, "author"),
            "journal": _bracket_fields(body, "journal"),
            "booktitle": _bracket_fields(body, "booktitle"),
            "year": _bracket_fields(body, "year") or _bracket_fields(body, "date"),
            "doi": _bracket_fields(body, "doi"),
            "arxiv": _bracket_fields(body, "eprint"),
            "publisher": _bracket_fields(body, "publisher"),
            "school": _bracket_fields(body, "school"),
        }
        entries.append(entry)
    return entries


def parse_ris(text: str):
    """解析 RIS 文本为 tag → [values]。"""
    fields = {}
    for line in text.splitlines():
        if len(line) < 6:
            continue
        tag = line[:2].strip()
        if tag and line[2:4] == "  -":
            val = line[6:].strip()
            if val:
                fields.setdefault(tag, []).append(val)
    return fields


def normalize_ris_entry(fields: dict):
    if not fields:
        return None
    return {
        "type": (fields.get("TY") or [None])[0],
        "title": fields.get("TI") or fields.get("T1"),
        "authors": fields.get("AU") or fields.get("A1"),
        "year": fields.get("PY") or fields.get("Y1"),
        "journal": fields.get("JO") or fields.get("JF") or fields.get("T2"),
        "doi": fields.get("DO") or [None],
        "pages": fields.get("SP"),
        "volume": fields.get("VL"),
        "issue": fields.get("IS"),
    }


def discover_files(input_dir: str):
    """递归盘点输入目录，返回按 relpath 排序的文件记录列表。"""
    records = []
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            abs_path = os.path.join(root, name)
            rel = os.path.relpath(abs_path, input_dir).replace(os.sep, "/")
            rec = {
                "relpath": rel,
                "abs_path": abs_path,
                "name": name,
                "ext": os.path.splitext(name)[1].lower(),
                "size": None,
                "mtime": None,
                "permissions": {"readable": False, "writable": False, "mode": None},
                "sha256": None,
                "text": "",
                "encoding": None,
                "truncated": False,
                "text_error": None,
                "has_text_layer": None,
                "is_text": False,
            }
            try:
                st = os.stat(abs_path)
                rec["size"] = st.st_size
                rec["mtime"] = datetime.fromtimestamp(
                    st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                rec["permissions"]["readable"] = os.access(abs_path, os.R_OK)
                rec["permissions"]["writable"] = os.access(abs_path, os.W_OK)
                rec["permissions"]["mode"] = oct(stat.S_IMODE(st.st_mode))
            except OSError as e:
                rec["permissions"]["error"] = str(e)
            rec["sha256"] = sha256_file(abs_path)
            records.append(rec)
    records.sort(key=lambda r: r["relpath"])
    return records


def fill_text_layers(records, work_text_dir):
    """为每个文件填充文本层（PDF 走 pdftotext，文本类直接读）。"""
    for rec in records:
        if rec["ext"] in PDF_EXTS:
            r = extract_pdf_text(rec["abs_path"], work_text_dir)
            rec["text"] = r["text"]
            rec["has_text_layer"] = r["has_text_layer"]
            if r.get("error"):
                rec["text_error"] = r["error"]
        elif rec["ext"] in TEXT_EXTS:
            r = read_text_file(rec["abs_path"])
            rec["text"] = r["text"]
            rec["encoding"] = r["encoding"]
            rec["truncated"] = r["truncated"]
            rec["text_error"] = r["error"]
            rec["has_text_layer"] = bool(r["text"].strip())
            rec["is_text"] = True
        else:
            rec["has_text_layer"] = None
    return records


def first_match(text: str, patterns, flags=0):
    """返回第一个命中的模式串，未命中返回 None。"""
    if not text:
        return None
    for p in patterns:
        if re.search(p, text, flags):
            return p
    return None


def detect_document_type(rec):
    """依据扩展名 + 内容信号判定 document_type，返回 (value, basis, quote)。

    扩展名语义明确的类型优先（bibliography/note/manuscript/scan/dataset/archive），
    只有 PDF 这类语义不确定的扩展名才用内容信号区分 preprint/thesis/conference 等。
    """
    ext = rec["ext"]
    text = rec.get("text") or ""
    name_lower = rec["name"].lower()
    if ext in {".bib", ".ris", ".enl"}:
        return "bibliography", "extension", ext
    if ext in {".md", ".txt"}:
        return "note", "extension", ext
    if ext in {".docx", ".doc", ".tex"}:
        return "manuscript", "extension", ext
    if ext in IMAGE_EXTS:
        return "scan", "extension", ext
    if ext in EXT_DOC_TYPE and ext not in PDF_EXTS:
        return EXT_DOC_TYPE[ext], "extension", ext
    if ext in PDF_EXTS:
        for dtype, signals in CONTENT_SIGNALS.items():
            for s in signals:
                if s.lower() in text.lower() or s.lower() in name_lower:
                    return dtype, "content_signal", s
        if not text.strip():
            return "journal_article", "extension_default_low", "no_text_layer"
        return "journal_article", "extension_default", ext
    return "unknown", "extension_unknown", ext


def _tag_pattern(p: str) -> str:
    """单词型关键词用词边界 + 容忍常见复数；短语用词边界包裹。"""
    esc = re.escape(p)
    if re.fullmatch(r"[\w\-]+", p or ""):
        return r"\b" + esc + r"(?:s|es)?\b"
    return r"\b" + esc + r"\b"


def extract_tags(text: str, max_per_facet: int = 6):
    """从文本抽取受控标签，仅返回逐字命中项（附命中关键词作为 quote）。"""
    tags = []
    for tag, patterns in TAG_VOCAB:
        for p in patterns:
            if p and re.search(_tag_pattern(p), text, re.IGNORECASE):
                tags.append({"tag": tag, "quote": p})
                break
    return tags[:max_per_facet * 3]


def extract_doi(text: str):
    m = DOI_RE.search(text or "")
    return m.group(0).rstrip(".,;") if m else None


def extract_arxiv(text: str):
    m = ARXIV_RE.search(text or "") or ARXIV_URL_RE.search(text or "")
    if not m:
        return None
    return m.group(1) + (m.group(2) or "")


def extract_year(text: str, fallback_texts=()):
    """优先从年份上下文中取；再退回文本中首个 1900–2099 的 4 位年份。"""
    for t in (text, *fallback_texts):
        if not t:
            continue
        m = re.search(r"\b(?:19|20)\d{2}\b", t)
        if m:
            return m.group(0)
    return None


def split_authors(author_text):
    """BibTeX 风格 'and' 分隔的作者拆成列表；无法拆分则整体保留。"""
    if not author_text:
        return []
    parts = re.split(r"\s+and\s+", author_text, flags=re.IGNORECASE)
    parts = [p.strip().rstrip(",").strip() for p in parts if p.strip()]
    return parts or [author_text.strip()]


def surname_of(author):
    """逗号格式取姓氏（'Smith, John'→'Smith'）；否则取最后一个 token。"""
    a = (author or "").strip()
    if not a:
        return None
    if "," in a:
        return a.split(",")[0].strip()
    toks = re.split(r"[\s.]+", a)
    return toks[-1] if toks else a


def build_filename(rec, meta, template="author_year_title"):
    """按命名模板生成规范文件名，缺失字段按降级规则回退。"""
    ext = rec["ext"] or ""
    authors = meta.get("authors") or []
    first = surname_of(authors[0]) if authors else None
    year = meta.get("year")
    title = meta.get("title")
    doi = meta.get("doi")
    stem = os.path.splitext(rec["name"])[0]

    if template == "author_year_title":
        parts = []
        parts.append(slugify(first, 40) if first else "anonymous")
        parts.append(slugify(year, 12) if year else "nd")
        parts.append(slugify(title, 60) if title else slugify(stem, 60))
        return "_".join(p for p in parts if p) + ext
    if template == "author_year_title_doi":
        base = build_filename(rec, meta, "author_year_title")
        if doi:
            suffix = slugify(re.sub(r"^10\.\d{4,9}/", "", doi), 30)
            if suffix:
                base = base[: -(len(ext) + 1)] + "_" + suffix + ext
        return base
    # 默认最小模板
    return slugify(stem, 80) + ext


def group_duplicates(records):
    """按 SHA-256 分组；组内第一条为保留件，其余标 duplicate_of。"""
    by_hash = {}
    for rec in records:
        if rec.get("sha256"):
            by_hash.setdefault(rec["sha256"], []).append(rec)
    for grp in by_hash.values():
        grp.sort(key=lambda r: (len(r["relpath"]), r["relpath"]))
        keeper = grp[0]
        for dup in grp[1:]:
            dup["duplicate_of"] = keeper["relpath"]
    return records


def norm_title(title):
    if not title:
        return ""
    s = unicodedata.normalize("NFKC", title).lower()
    return re.sub(r"[\W_]+", "", s)


def group_versions(records):
    """用 DOI / arXiv / 归一标题+年份 聚合版本组，分配版本角色。"""
    anchors = {}
    for rec in records:
        meta = rec.get("meta") or {}
        keys = []
        if meta.get("doi"):
            keys.append(("doi", meta["doi"].lower()))
        if meta.get("arxiv"):
            keys.append(("arxiv", meta["arxiv"].lower()))
        t = norm_title(meta.get("title"))
        if t and meta.get("year"):
            keys.append(("title_year", t + "|" + str(meta["year"])))
        rec["_version_keys"] = keys
        for kind, k in keys:
            anchors.setdefault((kind, k), []).append(rec)
    # 仅当锚点把 ≥2 个不同文件聚到一起时才算版本组
    used = set()
    groups = []
    for (kind, k), grp in anchors.items():
        if len({g["relpath"] for g in grp}) < 2:
            continue
        fid = frozenset(g["relpath"] for g in grp)
        if fid in used:
            continue
        used.add(fid)
        groups.append({"anchor_type": kind, "anchor": k, "members": [g["relpath"] for g in grp]})
    return records, groups


def assign_version_role(meta: dict) -> str:
    """由元数据推导版本角色；无依据时返回 unknown，不臆测。"""
    meta = meta or {}
    dtype = meta.get("document_type")
    if dtype == "supplementary":
        return "supplementary"
    if meta.get("journal") and dtype == "journal_article":
        return "published"
    if dtype == "preprint" or meta.get("arxiv"):
        return "preprint"
    if dtype in ("journal_article", "conference_paper", "thesis", "erratum"):
        return dtype
    return "unknown"


# --------------------------------------------------------------------------- #
# 证据映射
# --------------------------------------------------------------------------- #

def make_claim(cid, claim, subject, field, value, basis, locator, quote,
               method, confidence="medium", verified=False, note=""):
    return {
        "claim_id": cid,
        "claim": claim,
        "subject": subject,
        "field": field,
        "value": value,
        "basis": basis,
        "locator": locator,
        "quote": quote if quote else "not_reported",
        "method": method,
        "confidence": "low" if not quote else confidence,
        "verified": bool(verified) and bool(quote),
        "note": note or "",
    }


def claim_id_for(subject, field, value):
    raw = f"{subject}|{field}|{value}"
    return "c-" + sha256_of(raw.encode("utf-8"))[:16]


# --------------------------------------------------------------------------- #
# 契约归一（本版重点：逐字段对齐 output_contract）
# --------------------------------------------------------------------------- #

def read_contract(case):
    if not isinstance(case, dict):
        return None
    for key in ("output_contract", "outputContract", "output_schema",
                "result_contract", "contract", "schema"):
        v = case.get(key)
        if isinstance(v, (dict, list)) and v:
            return v
    return None


def _schema_of(sub):
    """从子 schema 推导 (type, default, required)。"""
    if not isinstance(sub, dict):
        return None, None, False
    typ = sub.get("type")
    default = sub.get("default")
    required = bool(sub.get("required")) or "required" in sub
    return typ, default, required


def placeholder_for(sub):
    """按子 schema 生成诚实占位：标量→null，数组→[]，对象→{}，有默认值用默认。"""
    if isinstance(sub, dict):
        default = sub.get("default")
        if default is not None:
            return default
        typ = sub.get("type")
        if typ == "array":
            return []
        if typ == "object":
            props = sub.get("properties")
            if isinstance(props, dict):
                return {k: placeholder_for(v) for k, v in props.items()}
            return {}
        if typ == "boolean":
            return None
        if typ in ("string", "number", "integer"):
            return None
        return None
    return None


def normalize_contract(contract):
    """返回 (ordered_keys, spec, required_keys)。

    spec: {field: subschema}。列表契约时值均为 None。
    兼容 JSON Schema（含 properties/required）与普通字段映射两种形态。
    """
    if isinstance(contract, dict):
        # JSON Schema 形态
        if isinstance(contract.get("properties"), dict):
            props = contract["properties"]
            keys = list(props.keys())
            required = set(contract.get("required") or [])
            return keys, props, required
        # 普通字段映射
        keys = list(contract.keys())
        return keys, contract, set()
    if isinstance(contract, list) and contract:
        keys = []
        spec = {}
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
                spec[item] = None
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    keys.append(name)
                    spec[name] = item
        return keys, spec, set()
    return [], {}, set()


def align_contract(case_id, contract, data):
    """组装 result：case_id + 契约全字段 + 主结果 + 健壮性字段。

    返回 (result, alignment)。alignment 逐字段说明来源/是否齐备，供复核。
    """
    keys, spec, required = normalize_contract(contract)
    result = {"case_id": case_id}
    alignment = []
    for key in keys:
        sub = spec.get(key)
        if key in data and data[key] is not None:
            result[key] = data[key]
            provided = True
            source = data.get("_field_sources", {}).get(key, "computed")
        else:
            result[key] = placeholder_for(sub)
            provided = False
            source = "placeholder"
        alignment.append({
            "field": key,
            "provided": provided,
            "source": source,
            "required": key in required,
            "type": _schema_of(sub)[0],
            "status": "ok" if provided else ("required_missing" if key in required else "missing"),
        })
    # 兜底：主结果与健壮性字段即使契约未列出也补上
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in ("status", "sources", "uncertainty", "change_log",
                  "errors", "degradations", "pending_human", "runtime",
                  "contract_alignment"):
        if extra in data:
            result.setdefault(extra, data[extra])
    result["contract_alignment"] = alignment
    return result, alignment


def canonical_dumps(obj, indent=2):
    return json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=True)
