#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-library-organizer 确定性实现（仅 Python 标准库）。

设计目标（与 v1 的差异）：
  1. 证据溯源强化：每个元数据/分类/去重/版本结论都落到 evidence_map.claims[]，
     每条 claim 强制带 locator + 逐字 quote；无法给出 quote 时写 "not_reported"，
     并把置信度降为 low、verified=false，绝不伪造。
  2. evidence_map 结构更细：claims 之外增加 by_field、lineage（版本/重复关系边）、
     rules_applied（规则溯源）三层索引，并支持 contradicted_by/resolution 冲突处理。
  3. 全流程确定性：遍历、排序、命名、哈希全部稳定排序，重跑除时间戳外逐字节一致。

本模块无副作用（不写 /app/output），只做纯计算；写盘由 main.py 编排。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
import unicodedata

SCHEMA_VERSION = "2.1.0"
TEXT_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")
EVIDENCE_TYPES = ("filename", "pdf_text", "text", "bibtex", "ris", "json",
                  "sha256", "decisions", "rule", "extension", "file_stat")

# 文本类扩展名（会被当作文本读取）
TEXT_EXT = {".txt", ".md", ".markdown", ".bib", ".ris", ".csv", ".tsv",
            ".json", ".xml", ".tex", ".html", ".htm", ".opml", ".enex",
            ".log", ".yaml", ".yml", ".ini", ".cfg"}

EXT_MAP = {
    ".pdf": "pdf", ".doc": "doc", ".docx": "docx", ".ppt": "ppt",
    ".pptx": "pptx", ".xls": "xls", ".xlsx": "xlsx", ".txt": "text",
    ".md": "markdown", ".markdown": "markdown", ".bib": "bibtex",
    ".ris": "ris", ".csv": "csv", ".tsv": "tsv", ".json": "json",
    ".xml": "xml", ".tex": "tex", ".html": "html", ".htm": "html",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".tif": "image", ".tiff": "image", ".svg": "image", ".webp": "image",
    ".zip": "archive", ".tar": "archive", ".gz": "archive", ".7z": "archive",
    ".opml": "notes", ".enex": "notes", ".yaml": "yaml", ".yml": "yaml",
    ".log": "log", ".ini": "config", ".cfg": "config",
}

# 主题词表（小型、可复用；命中记录 quote 即词典项本身）
TOPIC_LEXICON = {
    "materials": ("material", "alloy", "crystal", "polymer", "ceramic",
                  "nanomaterial", "graphene", "perovskite", "steel", "coating"),
    "chemistry": ("chemistr", "synthesis", "catalyst", "molecule", "reaction",
                  "organic", "inorganic", "electrochemistr", "polymerization"),
    "physics": ("physic", "quantum", "condensed", "superconduct", "optics",
                "photon", "particle", "thermodynamic", "fluid", "acoustic"),
    "biology": ("biolog", "gene", "protein", "cell", "genom", "microbiom",
                "enzyme", "crispr", "rnaseq", "metabol"),
    "medicine": ("medic", "clinic", "disease", "patient", "drug", "cancer",
                 "tumor", "epidemiolog", "surgery", "vaccine", "cohort"),
    "computer_science": ("algorithm", "neural", "deep learning", "machine learning",
                         "comput", "software", "database", "network", "nlp",
                         "compiler", "operating system"),
    "engineering": ("engineer", "robot", "control", "sensor", "actuator",
                    "manufactur", "circuit", "aerospace", "civil", "mechanical"),
    "earth_science": ("climat", "geolog", "ocean", "atmospher", "hydrolog",
                      "seismic", "remote sensing", "glacier"),
    "economics": ("econom", "market", "trade", "finance", "monetary", "gdp"),
    "psychology": ("psycholog", "cognitiv", "behavio", "emotion", "survey"),
    "mathematics": ("mathemat", "theorem", "topolog", "algebra", "number theory",
                    "optimization", "statistic"),
    "statistics": ("statistic", "bayesian", "inference", "regression",
                   "hypothesis test", "sampling"),
    "energy": ("energy", "battery", "solar", "photovolt", "fuel cell", "wind"),
    "environment": ("environment", "pollut", "sustainab", "ecolog", "recycl"),
}

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
ARXIV_RE = re.compile(r"(?:arxiv\s*[:#]?\s*|arxiv\.org/abs/)(\d{4}\.\d{4,5})(?:v(\d+))?",
                      re.IGNORECASE)
YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_file(path, chunk=1 << 20):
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


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def find_pdftotext():
    for name in ("pdftotext", "pdftotext.exe"):
        p = shutil_which(name)
        if p:
            return p
    for cand in ("/usr/bin/pdftotext", "/usr/local/bin/pdftotext", "/opt/homebrew/bin/pdftotext"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def shutil_which(name):
    import shutil
    return shutil.which(name)


def norm_space(s):
    if not isinstance(s, str):
        return s
    return re.sub(r"\s+", " ", s).strip()


def slugify(s, maxlen=80, fallback="untitled"):
    if s is None or str(s).strip() == "":
        return fallback
    s = unicodedata.normalize("NFKC", str(s))
    s = s.replace("/", "_").replace("\\", "_").replace(":", "_")
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", s, flags=re.UNICODE)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = fallback
    return s[:maxlen].rstrip("_")


def safe_relpath(base, path):
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:
        return os.path.basename(path)


# --------------------------------------------------------------------------- #
# 文本与元数据抽取
# --------------------------------------------------------------------------- #

def read_text_file(path, max_bytes=TEXT_MAX_BYTES):
    """按 utf-8-sig → utf-8 → gb18030 → latin-1 容错读取；返回 (text, enc, has_repl, truncated)。"""
    encodings = ("utf-8-sig", "utf-8", "gb18030", "latin-1")
    size = os.path.getsize(path) if os.path.isfile(path) else 0
    truncated = size > max_bytes
    last_err = None
    for enc in encodings:
        try:
            with open(path, "r", encoding=enc) as f:
                raw = f.read(max_bytes)
            has_repl = raw.count("\ufffd") > 0
            return raw, enc, has_repl, truncated
        except UnicodeDecodeError as e:
            last_err = e
            continue
    return "", "latin-1", True, truncated


def extract_pdf_text(path, pdftotext_bin, max_bytes=TEXT_MAX_BYTES):
    """调用 pdftotext 抽取文本层。返回 (text, error)。"""
    if not pdftotext_bin:
        return "", "pdftotext_not_found"
    try:
        proc = subprocess.run(
            [pdftotext_bin, "-enc", "UTF-8", "-q", path, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return "", f"pdftotext_error:{type(e).__name__}"
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()[:200] or "pdftotext_failed"
        return "", err
    out = proc.stdout
    if len(out) > max_bytes:
        out = out[:max_bytes]
    return out.decode("utf-8", "replace"), ""


def read_source_text(entry, pdftotext_bin):
    """按文件类型抽取可用文本。返回 dict {text, source_kind, error, enc, has_repl, truncated}。"""
    ext = os.path.splitext(entry["path"])[1].lower()
    if ext == ".pdf":
        text, err = extract_pdf_text(entry["abs_path"], pdftotext_bin)
        return {"text": text, "source_kind": "pdf_text", "error": err,
                "enc": "utf-8", "has_repl": False, "truncated": False}
    if ext in TEXT_EXT:
        text, enc, has_repl, truncated = read_text_file(entry["abs_path"])
        return {"text": text, "source_kind": "text", "error": "", "enc": enc,
                "has_repl": has_repl, "truncated": truncated}
    return {"text": "", "source_kind": "none", "error": "binary_or_unsupported",
            "enc": "", "has_repl": False, "truncated": False}


# --------------------------------------------------------------------------- #
# BibTeX / RIS / JSON 元数据解析
# --------------------------------------------------------------------------- #

BRACE_RE = re.compile(r"[{}]")


def _strip_latex(s):
    if s is None:
        return ""
    s = BRACE_RE.sub("", s)
    s = re.sub(r"\\[a-zA-Z]+", "", s)
    s = re.sub(r"[~^]", " ", s)
    return norm_space(s)


def _split_authors(s):
    """BibTeX 风格作者串 → 名字列表（Last, First 保持原样）。"""
    if not s:
        return []
    parts = re.split(r"\s+and\s+", s, flags=re.IGNORECASE)
    out = []
    for p in parts:
        p = norm_space(_strip_latex(p))
        if p:
            out.append(p)
    return out


def parse_bibtex(text):
    """返回 list[dict]，每个 dict 含 type/key/title/authors/year/journal/doi/arxiv。"""
    entries = []
    pattern = re.compile(
        r"@(\w+)\s*[\(\{]\s*([^,)\s]+)\s*,?(.*?)\n?\s*[\)\}]",
        re.IGNORECASE | re.DOTALL)
    for m in pattern.finditer(text):
        etype, key, body = m.group(1).lower(), m.group(2), m.group(3)
        fields = {}
        for fm in re.finditer(
                r"([a-zA-Z][\w-]*)\s*=\s*([\{\"])(.*?)\2", body, re.DOTALL):
            fname = fm.group(1).lower()
            fields[fname] = _strip_latex(fm.group(3))
        title = fields.get("title", "")
        authors = _split_authors(fields.get("author", ""))
        year = _first_year(fields.get("year", "")) or _first_year(fields.get("date", ""))
        doi = fields.get("doi", "")
        arxiv = ""
        for cand in (fields.get("eprint", ""), fields.get("archiveprefix", ""),
                     fields.get("url", ""), fields.get("note", "")):
            am = ARXIV_RE.search(cand)
            if am:
                arxiv = am.group(1)
                if am.group(2):
                    arxiv += "v" + am.group(2)
                break
        entries.append({
            "type": etype, "key": key, "title": title, "authors": authors,
            "year": year, "journal": fields.get("journal", "") or fields.get("booktitle", "")
            or fields.get("school", "") or fields.get("publisher", ""),
            "doi": doi, "arxiv": arxiv, "raw": fields,
        })
    return entries


def _first_year(s):
    m = YEAR_RE.search(str(s or ""))
    return m.group(0) if m else None


def parse_ris(text):
    """解析 RIS 记录。返回 list[dict]。"""
    entries = []
    cur = {}
    order = []
    for line in text.splitlines():
        line = line.rstrip("\r")
        if not line.strip():
            continue
        if line.startswith("ER  -") or line.startswith("ER-"):
            entries.append(_ris_to_meta(cur, order))
            cur = {}
            order = []
            continue
        if len(line) >= 6 and line[2:5].strip() == "-":
            tag = line[:2].strip().upper()
            val = line[6:].strip()
            if tag in cur:
                cur[tag] = cur[tag] + " ; " + val
            else:
                cur[tag] = val
                order.append(tag)
    if cur:
        entries.append(_ris_to_meta(cur, order))
    return entries


def _ris_to_meta(cur, order):
    def first(*tags):
        for t in tags:
            if t in cur:
                return cur[t]
        return ""

    title = first("TI", "T1")
    authors = [norm_space(_strip_latex(a)) for a in first("AU", "A1").split(" ; ")]
    year = _first_year(first("PY", "Y1"))
    doi = first("DO", "M3")
    arxiv = ""
    am = ARXIV_RE.search(first("UR", "SN", "ID", "N1"))
    if am:
        arxiv = am.group(1)
        if am.group(2):
            arxiv += "v" + am.group(2)
    return {
        "type": first("TY").lower(), "title": title, "authors": authors,
        "year": year, "journal": first("JO", "JF", "T2", "PB", "SP"),
        "doi": doi, "arxiv": arxiv,
    }


_JSON_KEYS = {
    "title": ("title", "Title", "name"),
    "authors": ("authors", "author", "Authors", "creators"),
    "year": ("year", "Year", "date", "published"),
    "journal": ("journal", "Journal", "venue", "publication"),
    "doi": ("doi", "DOI", "Doi"),
    "arxiv": ("arxiv", "arXiv", "arxivId"),
}


def parse_json_meta(obj, max_depth=4):
    """从 JSON 中尽量提取常见元数据键。"""
    found = {}
    queue = [(obj, 0)]
    while queue and len(found) < 12:
        node, depth = queue.pop(0)
        if not isinstance(node, dict) or depth > max_depth:
            continue
        for k, v in node.items():
            lk = str(k).lower()
            for fname, cands in _JSON_KEYS.items():
                if lk in cands and fname not in found:
                    found[fname] = v
            if isinstance(v, dict):
                queue.append((v, depth + 1))
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, dict):
                        queue.append((item, depth + 1))
    year = _first_year(str(found.get("year", "")))
    authors = found.get("authors")
    if isinstance(authors, str):
        authors = [norm_space(a) for a in re.split(r"[;,]", authors) if a.strip()]
    if not isinstance(authors, list):
        authors = []
    arxiv = ""
    am = ARXIV_RE.search(str(found.get("arxiv", "")) or str(found.get("doi", "")))
    if am:
        arxiv = am.group(1)
    return {
        "title": norm_space(str(found.get("title", ""))),
        "authors": authors,
        "year": year,
        "journal": norm_space(str(found.get("journal", ""))),
        "doi": norm_space(str(found.get("doi", ""))),
        "arxiv": arxiv,
    }


def extract_structured_meta(entry, text):
    """按扩展名解析结构化元数据；返回 (meta, source_kind)。"""
    ext = os.path.splitext(entry["path"])[1].lower()
    if ext == ".bib":
        items = parse_bibtex(text)
        if items:
            return items[0], "bibtex"
    elif ext == ".ris":
        items = parse_ris(text)
        if items:
            return items[0], "ris"
    elif ext == ".json":
        try:
            obj = json.loads(text)
            meta = parse_json_meta(obj)
            if any(meta.values()):
                return meta, "json"
        except ValueError:
            pass
    return {}, ""


# --------------------------------------------------------------------------- #
# 分类与字段判定（规则确定性 + 可引用 quote）
# --------------------------------------------------------------------------- #

def normalize_doi(s):
    s = norm_space(s or "")
    s = re.sub(r"^doi\s*:\s*", "", s, flags=re.IGNORECASE)
    s = s.rstrip(".,;):]")
    return s


def normalize_arxiv(s):
    s = norm_space(s or "")
    m = re.search(r"(\d{4}\.\d{4,5})(?:v(\d+))?", s, re.IGNORECASE)
    if not m:
        return s
    out = m.group(1)
    if m.group(2):
        out += "v" + m.group(2)
    return out


def _scan_text_fields(text, filename, title):
    """把候选文本汇总成一个可搜索串，便于关键词规则。"""
    blob = " ".join(filter(None, [filename, title, text[:4000]]))
    return blob.lower()


def infer_document_type(entry, text, meta):
    """返回 (doc_type, confidence, basis, quote)。"""
    ext = os.path.splitext(entry["path"])[1].lower()
    ftype = EXT_MAP.get(ext, "unknown")
    low = text.lower() if text else ""
    head = text[:3000].lower() if text else ""

    if ftype in ("bibtex", "ris"):
        return "reference", "high", "extension", ext
    if ftype in ("csv", "tsv", "xlsx", "xls"):
        return "dataset", "medium", "extension", ext
    if ftype in ("md", "markdown", "txt", "opml", "enex"):
        return "notes", "medium", "extension", ext
    if ftype in ("ppt", "pptx"):
        return "slides", "high", "extension", ext
    if ftype in ("png", "jpg", "jpeg", "gif", "tif", "tiff", "webp"):
        return "scan", "medium", "extension", ext
    if ftype == "pdf" and not text.strip():
        return "scan", "high", "pdf_text", "pdf_text_empty"
    if "dissertation" in head or "thesis" in head or "doctor of philosophy" in head:
        return "thesis", "medium", "pdf_text", _match_line(head, "thesis", "dissertation")
    if "supplementary" in head or "supporting information" in head or "appendix" in head:
        return "supplement", "medium", "pdf_text", _match_line(head, "supplementary", "supporting information")
    if "arxiv" in head[:400] or "preprint" in head[:400]:
        return "preprint", "medium", "pdf_text", _match_line(head, "arxiv", "preprint")
    if "conference" in head[:400] or "proceedings" in head[:400] or "workshop" in head[:400]:
        return "conference_paper", "medium", "pdf_text", _match_line(head, "conference", "proceedings")
    if meta.get("type") in ("phdthesis", "mastersthesis"):
        return "thesis", "high", "bibtex", f"@{meta.get('type')}"
    if meta.get("type") == "inproceedings":
        return "conference_paper", "high", "bibtex", "@inproceedings"
    if ftype == "pdf":
        return "journal_article", "medium", "extension", ext
    return "other", "low", "extension", ext


def _match_line(blob, *terms):
    for line in blob.splitlines():
        for t in terms:
            if t in line:
                return norm_space(line)[:200]
    return norm_space(blob)[:200]


def infer_topic(entry, text, meta, title):
    filename = os.path.basename(entry["path"]).lower()
    blob = _scan_text_fields(text, filename, title)
    hits = []
    for topic, terms in TOPIC_LEXICON.items():
        for t in terms:
            if t in blob:
                hits.append((topic, t, blob.find(t)))
                break
    hits.sort(key=lambda x: x[2])
    if not hits:
        return "general", "low", "rule", "no_lexicon_hit"
    return hits[0][0], "medium", "rule", hits[0][1]


def infer_year(text, meta, filename):
    for src, blob in (("bibtex", str(meta.get("year", ""))), ("text", text[:4000]),
                      ("filename", filename)):
        m = YEAR_RE.search(blob)
        if m:
            return m.group(0), "high", src, m.group(0)
    return None, "low", "rule", "not_reported"


def infer_doi(text, meta, filename):
    for src, blob in (("bibtex", str(meta.get("doi", ""))),
                      ("text", text[:20000]), ("filename", filename)):
        m = DOI_RE.search(blob)
        if m:
            return normalize_doi(m.group(0)), "high", src, m.group(0)
    return None, "low", "rule", "not_reported"


def infer_arxiv(text, meta, filename):
    if meta.get("arxiv"):
        return normalize_arxiv(meta["arxiv"]), "high", "bibtex", meta["arxiv"]
    m = ARXIV_RE.search(text[:20000])
    if m:
        full = m.group(0)
        return normalize_arxiv(full), "high", "pdf_text", full
    m = ARXIV_RE.search(filename)
    if m:
        return normalize_arxiv(m.group(0)), "high", "filename", m.group(0)
    return None, "low", "rule", "not_reported"


def infer_title(text, meta, entry, source_kind="text"):
    if meta.get("title"):
        return meta["title"], "high", "bibtex", meta["title"]
    for line in (text or "").splitlines():
        t = norm_space(line)
        if len(t) >= 8 and len(t) <= 300 and not t.startswith(("http", "doi", "arXiv")):
            return t, "low", source_kind if source_kind in EVIDENCE_TYPES else "text", t
    return os.path.splitext(os.path.basename(entry["path"]))[0], "low", "filename", \
        os.path.basename(entry["path"])


def infer_authors(meta):
    if meta.get("authors"):
        return meta["authors"], "high", "bibtex", " ; ".join(meta["authors"])
    return [], "low", "rule", "not_reported"


def infer_journal(meta):
    if meta.get("journal"):
        return meta["journal"], "high", "bibtex", meta["journal"]
    return None, "low", "rule", "not_reported"


def first_author_surname(authors):
    if not authors:
        return "unknown"
    a = authors[0]
    if "," in a:
        return a.split(",", 1)[0].strip()
    parts = a.split()
    return parts[-1] if parts else "unknown"


def infer_labels(entry, text, meta, title, topic, doc_type):
    labels = []
    blob = _scan_text_fields(text, os.path.basename(entry["path"]), title)
    for t in ("method", "methods", "deep learning", "neural network", "simulation",
              "experiment", "survey", "review", "benchmark", "clinical trial",
              "meta-analysis", "first-principles", "dft", "ab initio"):
        if t in blob:
            labels.append(t)
    seen = set(labels)
    out = []
    for lb in labels:
        if lb not in seen:
            continue
        out.append(lb)
    return out


# --------------------------------------------------------------------------- #
# 证据 claim 构造
# --------------------------------------------------------------------------- #

class EvidenceBuilder:
    """收集 claims 并维护 by_subject / by_field / conflicts / lineage / rules_applied。"""

    def __init__(self):
        self.claims = []
        self.by_subject = {}
        self.by_field = {}
        self.conflicts = []
        self.lineage = []
        self.rules_applied = []
        self._seq = 0

    def next_id(self, source_key):
        self._seq += 1
        return f"c-{source_key[:8]}-{self._seq:04d}"

    def add(self, subject_id, path, field, value, basis, method, evidence_type,
            locator, quote, confidence, verified, note=""):
        if quote is None or str(quote).strip() == "":
            quote = "not_reported"
            confidence = "low"
            verified = False
        locator = locator or f"{path}#unknown"
        source_key = subject_id or sha256_bytes(path.encode("utf-8"))
        cid = self.next_id(source_key)
        claim = {
            "claim_id": cid,
            "claim": f"{field} = {_jsonable(value)}",
            "subject": {"kind": "file", "id": source_key, "path": path},
            "field": field,
            "value": _jsonable(value),
            "basis": list(basis or []),
            "method": method or "rule",
            "evidence_type": evidence_type if evidence_type in EVIDENCE_TYPES else "rule",
            "locator": locator,
            "quote": str(quote),
            "span": None,
            "source_key": source_key,
            "confidence": confidence if confidence in ("high", "medium", "low") else "low",
            "verified": bool(verified),
            "contradicted_by": [],
            "resolution": None,
            "note": note,
            "timestamp": now_iso(),
        }
        self.claims.append(claim)
        self.by_subject.setdefault(subject_id, []).append(cid)
        self.by_field.setdefault(field, []).append(cid)
        return cid

    def get_claim(self, cid):
        for c in self.claims:
            if c.get("claim_id") == cid:
                return c
        return None

    def add_conflict(self, field, claim_a, claim_b, resolution=None):
        self.conflicts.append({
            "claim_ids": [claim_a, claim_b],
            "field": field,
            "type": "source_conflict",
            "resolution": resolution,
        })

    def add_lineage(self, frm, to, relation, basis_claim_id):
        self.lineage.append({"from": frm, "to": to, "relation": relation,
                             "basis_claim_id": basis_claim_id})

    def add_rule(self, rule_id, subject, inputs, outputs, note=""):
        self.rules_applied.append({
            "rule_id": rule_id, "subject": subject, "inputs": _jsonable(inputs),
            "outputs": _jsonable(outputs), "note": note,
        })

    def export(self):
        return {
            "schema_version": SCHEMA_VERSION,
            "claims": self.claims,
            "by_subject": self.by_subject,
            "by_field": self.by_field,
            "conflicts": self.conflicts,
            "lineage": self.lineage,
            "rules_applied": self.rules_applied,
        }


def _jsonable(v):
    try:
        json.dumps(v)
        return v
    except (TypeError, ValueError):
        return str(v)


# --------------------------------------------------------------------------- #
# 目录盘点
# --------------------------------------------------------------------------- #

def inventory_dir(root):
    """递归盘点文件，返回排序稳定的 entries 列表。"""
    entries = []
    if not os.path.isdir(root):
        return entries
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        for fn in filenames:
            abs_path = os.path.join(dirpath, fn)
            rel = safe_relpath(root, abs_path)
            try:
                st = os.stat(abs_path)
            except OSError as e:
                entries.append({
                    "path": rel, "abs_path": abs_path, "size": None, "mtime": None,
                    "sha256": None, "mode": None, "readable": False,
                    "stat_error": f"{type(e).__name__}: {e}",
                })
                continue
            entries.append({
                "path": rel, "abs_path": abs_path, "size": st.st_size,
                "mtime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)),
                "sha256": sha256_file(abs_path),
                "mode": oct(stat.S_IMODE(st.st_mode))[2:].zfill(3),
                "readable": bool(st.st_mode & stat.S_IRUSR) and os.access(abs_path, os.R_OK),
                "stat_error": None,
            })
    return entries


def catalog_lookup(catalog, path):
    for cid, e in catalog.items():
        if e["path"] == path:
            return cid, e
    return None, None


# --------------------------------------------------------------------------- #
# 命名模板
# --------------------------------------------------------------------------- #

def build_target_name(entry, meta, title, authors, year, doc_type):
    """作者-年份-标题 模板 + 降级。"""
    surname = first_author_surname(authors)
    yr = year or "yyyy"
    t = slugify(title, maxlen=64)
    ext = os.path.splitext(entry["path"])[1].lower() or ".bin"
    base = f"{slugify(surname, 40, 'unknown')}_{yr}_{t}"
    return base + ext


# --------------------------------------------------------------------------- #
# 单文件分类管线
# --------------------------------------------------------------------------- #

def classify_entry(entry, text_info, pdftotext_bin, evb, meta=None):
    """对单个文件做分类/元数据判定，返回 (catalog_entry, claim_ids)。"""
    ext = os.path.splitext(entry["path"])[1].lower()
    ftype = EXT_MAP.get(ext, "unknown")
    text = text_info.get("text", "")
    src_kind = text_info.get("source_kind", "none")
    cid = entry["sha256"] or sha256_bytes(entry["path"].encode("utf-8"))
    loc_file = entry["path"]

    if meta is None:
        meta, meta_kind = extract_structured_meta(entry, text)
    else:
        meta_kind = "decisions"

    claims = []
    doc_type, dt_conf, dt_basis, dt_quote = infer_document_type(entry, text, meta)
    claims.append(evb.add(cid, entry["path"], "document_type", doc_type,
                          [dt_basis, src_kind] if src_kind != "none" else [dt_basis],
                          "rule:document_type", dt_basis if dt_basis in EVIDENCE_TYPES else "rule",
                          f"{loc_file}#type:{ftype}", dt_quote, dt_conf, True))

    title, t_conf, t_basis, t_quote = infer_title(text, meta, entry, src_kind)
    claims.append(evb.add(cid, entry["path"], "title", title, [t_basis],
                          "rule:title", t_basis, f"{loc_file}#title", t_quote, t_conf,
                          t_conf == "high"))

    authors, a_conf, a_basis, a_quote = infer_authors(meta)
    claims.append(evb.add(cid, entry["path"], "authors", authors, [a_basis],
                          "rule:authors", a_basis, f"{loc_file}#authors", a_quote, a_conf,
                          a_conf == "high"))

    year, y_conf, y_basis, y_quote = infer_year(text, meta, os.path.basename(entry["path"]))
    claims.append(evb.add(cid, entry["path"], "year", year, [y_basis],
                          "rule:year", y_basis, f"{loc_file}#year", y_quote, y_conf,
                          y_conf == "high"))

    journal, j_conf, j_basis, j_quote = infer_journal(meta)
    claims.append(evb.add(cid, entry["path"], "journal", journal, [j_basis],
                          "rule:journal", j_basis, f"{loc_file}#journal", j_quote, j_conf,
                          j_conf == "high"))

    doi, d_conf, d_basis, d_quote = infer_doi(text, meta, os.path.basename(entry["path"]))
    claims.append(evb.add(cid, entry["path"], "doi", doi, [d_basis],
                          "rule:doi_regex", d_basis, f"{loc_file}#doi", d_quote, d_conf,
                          d_conf == "high"))

    arxiv, x_conf, x_basis, x_quote = infer_arxiv(text, meta, os.path.basename(entry["path"]))
    claims.append(evb.add(cid, entry["path"], "arxiv", arxiv, [x_basis],
                          "rule:arxiv_regex", x_basis, f"{loc_file}#arxiv", x_quote, x_conf,
                          x_conf == "high"))

    topic, tp_conf, tp_basis, tp_quote = infer_topic(entry, text, meta, title)
    claims.append(evb.add(cid, entry["path"], "topic", topic, [tp_basis],
                          "rule:topic_lexicon", tp_basis, f"{loc_file}#topic", tp_quote,
                          tp_conf, tp_conf == "medium"))

    labels = infer_labels(entry, text, meta, title, topic, doc_type)
    claims.append(evb.add(cid, entry["path"], "labels", labels, ["rule"],
                          "rule:labels", "rule", f"{loc_file}#labels",
                          " ; ".join(labels) if labels else "not_reported",
                          "medium" if labels else "low", bool(labels)))

    has_text = bool(text.strip())
    claims.append(evb.add(cid, entry["path"], "has_text_layer", has_text, [src_kind],
                          "rule:text_layer", src_kind if src_kind in EVIDENCE_TYPES else "rule",
                          f"{loc_file}#text_layer",
                          f"text_present:{src_kind}" if has_text else text_info.get("error", "no_text"),
                          "high", True))

    target_name = build_target_name(entry, meta, title, authors, year, doc_type)
    claims.append(evb.add(cid, entry["path"], "target_name", target_name, ["rule"],
                          "rule:naming", "rule", f"{loc_file}#naming",
                          f"{doc_type} {year or 'yyyy'} {title[:40]}", "medium", True))

    cat = {
        "path": entry["path"],
        "abs_path": entry["abs_path"],
        "sha256": entry["sha256"],
        "size": entry["size"],
        "mtime": entry["mtime"],
        "mode": entry["mode"],
        "readable": entry["readable"],
        "file_type": ftype,
        "document_type": doc_type,
        "topic": topic,
        "year": year,
        "title": title,
        "authors": authors,
        "journal": journal,
        "doi": doi,
        "arxiv": arxiv,
        "labels": labels,
        "target_name": target_name,
        "has_text_layer": has_text,
        "text_source": src_kind,
        "text_errors": [text_info["error"]] if text_info.get("error") else [],
        "duplicate_of": None,
        "version_role": "standalone",
        "version_group": None,
        "status": "organized",
        "claims": claims,
    }
    return cat, meta_kind


# --------------------------------------------------------------------------- #
# 去重与版本聚合
# --------------------------------------------------------------------------- #

def detect_duplicates(catalog, evb):
    """字节级重复（sha256 相等）。"""
    by_hash = {}
    for cid, e in catalog.items():
        if not e["sha256"]:
            continue
        by_hash.setdefault(e["sha256"], []).append(cid)
    for h, ids in by_hash.items():
        if len(ids) < 2:
            continue
        ids = sorted(ids)
        canonical = ids[0]
        for other in ids[1:]:
            catalog[other]["duplicate_of"] = catalog[canonical]["sha256"]
            catalog[other]["status"] = "duplicate"
            claim = evb.add(
                catalog[other]["sha256"], catalog[other]["path"], "duplicate_of",
                catalog[canonical]["sha256"], ["sha256"], "rule:sha256_dedup", "sha256",
                f"{catalog[other]['path']}#sha256:{h}",
                f"sha256 == {h}（与 {catalog[canonical]['path']} 相同）",
                "high", True)
            evb.add_lineage(catalog[other]["sha256"], catalog[canonical]["sha256"],
                            "duplicate_of", claim)


def version_key(entry):
    doi = normalize_doi(entry.get("doi") or "")
    if doi:
        return ("doi", doi)
    arx = normalize_arxiv(entry.get("arxiv") or "")
    if arx:
        return ("arxiv", arx)
    title = slugify(entry.get("title") or "", maxlen=80, fallback="")
    year = entry.get("year") or ""
    if title:
        return ("title_year", f"{title}::{year}")
    return None


def detect_versions(catalog, evb):
    """按 DOI / arXiv / 标题+年份 聚合版本关系。"""
    groups = {}
    for cid, e in catalog.items():
        if e["duplicate_of"] or e["status"] == "duplicate":
            continue
        vk = version_key(e)
        if vk is None:
            continue
        groups.setdefault(vk, []).append(cid)
    for vk, ids in groups.items():
        if len(ids) < 2:
            continue
        ids = sorted(ids)
        # 版本角色判定：DOI 且正式类 → canonical；preprint → preprint；supplement → supplement；其余 revision
        canonical = None
        for cid in ids:
            e = catalog[cid]
            dt = e.get("document_type")
            if e.get("doi") and dt in ("journal_article", "conference_paper", "reference", "thesis"):
                canonical = cid
                break
        if canonical is None:
            canonical = ids[0]
        for cid in ids:
            e = catalog[cid]
            if cid == canonical:
                e["version_role"] = "canonical"
            elif e.get("document_type") == "supplement":
                e["version_role"] = "supplement"
            elif e.get("document_type") == "preprint":
                e["version_role"] = "preprint"
            else:
                e["version_role"] = "revision"
            e["version_group"] = f"{vk[0]}:{vk[1]}"
            claim = evb.add(e["sha256"], e["path"], "version_role", e["version_role"],
                            ["rule", "doi" if vk[0] == "doi" else "title"],
                            "rule:version_aggregation",
                            "doi" if vk[0] == "doi" else "title",
                            f"{e['path']}#version",
                            f"{vk[0]}={vk[1][:80]}", "medium", True)
            evb.add_lineage(e["sha256"], catalog[canonical]["sha256"],
                            f"{e['version_role']}_of", claim)


# --------------------------------------------------------------------------- #
# 目录规划与落盘
# --------------------------------------------------------------------------- #

def sanitize_segment(s):
    return slugify(s, maxlen=48, fallback="uncategorized")


def plan_target(catalog, hierarchy):
    """为每个文件规划目标相对路径（基于 hierarchy 维度）。返回 plans 与冲突映射。"""
    plans = {}
    for cid, e in catalog.items():
        if e["status"] == "duplicate":
            continue
        segs = []
        for dim in hierarchy:
            if dim == "document_type":
                segs.append(sanitize_segment(e.get("document_type") or "other"))
            elif dim == "topic":
                segs.append(sanitize_segment(e.get("topic") or "general"))
            elif dim == "year":
                segs.append(str(e.get("year") or "yyyy"))
            elif dim == "type":
                segs.append(sanitize_segment(e.get("file_type") or "unknown"))
            else:
                segs.append("x")
        target_name = e.get("target_name") or sanitize_segment(e["path"])
        plans[cid] = "/".join(segs + [target_name])
    return plans


def apply_plans(catalog, plans, input_root, output_root):
    """复制文件到 output/library，处理同名冲突。返回 (operations, rollback, failures)。"""
    library = os.path.join(output_root, "library")
    os.makedirs(library, exist_ok=True)
    operations = []
    rollback = []
    failures = []
    occupied = {}
    for cid in sorted(catalog.keys()):
        e = catalog[cid]
        if e["status"] == "duplicate":
            operations.append({"op": "skip_duplicate", "src": e["path"],
                               "note": f"duplicate_of {e['duplicate_of']}",
                               "sha256": e["sha256"]})
            continue
        rel = plans.get(cid)
        if not rel:
            continue
        dst = os.path.join(library, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        # 同名冲突处理
        key = rel
        counter = 2
        final_rel = rel
        while key in occupied:
            stem, ext = os.path.splitext(rel)
            final_rel = f"{stem}-{counter}{ext}"
            key = final_rel
            counter += 1
        occupied[key] = cid
        dst = os.path.join(library, final_rel)
        src = e["abs_path"]
        if os.path.isfile(dst):
            try:
                if sha256_file(dst) == e["sha256"]:
                    operations.append({"op": "already_present", "src": e["path"],
                                       "dst": final_rel, "sha256": e["sha256"]})
                    e["target_relpath"] = final_rel
                    continue
            except OSError:
                pass
        try:
            shutil.copy2(src, dst)
            rollback.append(final_rel)
            operations.append({"op": "copied", "src": e["path"], "dst": final_rel,
                               "sha256": e["sha256"]})
            e["target_relpath"] = final_rel
        except OSError as exc:
            e["status"] = "copy_failed"
            failures.append({"path": e["path"], "reason": f"{type(exc).__name__}: {exc}"})
            operations.append({"op": "copy_failed", "src": e["path"],
                               "reason": str(exc)})
    return operations, rollback, failures


# --------------------------------------------------------------------------- #
# decisions.json 合并（模型语义判断的入口）
# --------------------------------------------------------------------------- #

def merge_decisions(catalog, decisions, evb):
    """把模型提供的 decisions 合并进 catalog，校验 locator+quote，缺证据则降级并进 pending。"""
    pending = []
    if not isinstance(decisions, dict):
        return pending
    entries = decisions.get("entries") or decisions.get("items") or []
    for item in entries:
        path = item.get("path") or item.get("sha256")
        cid = None
        if item.get("sha256"):
            for _cid, e in catalog.items():
                if e["sha256"] == item["sha256"]:
                    cid = _cid
                    break
        if cid is None and path:
            for _cid, e in catalog.items():
                if e["path"] == path:
                    cid = _cid
                    break
        if cid is None:
            pending.append({"item": item, "reason": "subject_not_found"})
            continue
        e = catalog[cid]
        fields = item.get("fields", {})
        for fname, fspec in fields.items():
            if not isinstance(fspec, dict):
                pending.append({"item": item, "reason": f"field {fname} malformed"})
                continue
            value = fspec.get("value")
            locator = fspec.get("locator")
            quote = fspec.get("quote")
            if not locator or not str(quote).strip():
                pending.append({"path": e["path"], "field": fname,
                                "reason": "decision_lacks_locator_or_quote",
                                "value": value})
                continue
            old_claims = [c for c in evb.claims if c["field"] == fname
                          and c["subject"]["id"] == e["sha256"]]
            if old_claims:
                new_cid = evb.add(
                    e["sha256"], e["path"], fname, value,
                    ["decisions"], fspec.get("method") or "model:decision", "decisions",
                    locator, str(quote),
                    fspec.get("confidence", "medium"), True,
                    note=fspec.get("note", "model decision overrides rule"))
                new_claim = evb.get_claim(new_cid)
                for old in old_claims:
                    old["contradicted_by"] = [new_cid]
                if new_claim is not None:
                    new_claim["resolution"] = {"winner": new_cid,
                                               "reason": "model decision with locator+quote"}
                evb.add_conflict(fname, old_claims[0]["claim_id"], new_cid,
                                 {"winner": new_cid, "reason": "model decision"})
            else:
                evb.add(e["sha256"], e["path"], fname, value, ["decisions"],
                        fspec.get("method") or "model:decision", "decisions",
                        locator, str(quote), fspec.get("confidence", "medium"), True)
            e[fname] = value
    return pending
