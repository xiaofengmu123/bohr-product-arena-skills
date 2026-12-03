#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — library-precision-organizer 核心实现（仅 Python 标准库）。

设计原则
--------
1. 事实 / 推断 / 未知 三级证据：每条结论都落到 evidence_map.claims，
   带 locator + 逐字 quote；quote 缺失即降级为 low confidence 并写入 pending_human。
2. 盘点 → 计划 → 落地 三段式：所有「计划」先落盘 work/plan.json，--apply 才复制，
   绝不修改 /input；复制只增不改，回滚清单可删除恢复。
3. 确定性：遍历顺序排序、哈希内容寻址、命名冲突用 -N 后缀，重复运行除时间戳外逐字节一致。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone

SCHEMA_VERSION = "2.1.0"
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}

# 结果 JSON 顶部字段顺序（case_id 由 main 写入）
EXTRAS = ("status", "sources", "uncertainty", "change_log",
          "errors", "degradations", "pending_human", "runtime")

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rst", ".tex", ".bib", ".ris", ".enl", ".nbib",
    ".json", ".csv", ".tsv", ".xml", ".html", ".htm", ".yaml", ".yml", ".log", ".nfo",
}
DATASET_EXTENSIONS = {
    ".csv", ".tsv", ".xlsx", ".xls", ".ods", ".json", ".jsonl", ".ndjson",
    ".zip", ".tar", ".gz", ".tgz", ".npz", ".h5", ".hdf5", ".mat", ".rdata",
    ".parquet", ".feather", ".nc", ".db", ".sqlite", ".sql", ".dat",
}
SCAN_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
TEXT_LIMIT = 2 * 1024 * 1024  # 单文件文本上限 2MB

ADMIN_NAMES = {
    "case.json", "task.md", "challenge.json", "resources.yaml", "resources.yml",
    "GITHUB_URL.txt", "README.md", "LICENSE", ".gitignore",
}
GENERIC_DIRS = {
    "materials", "input", "files", "data", "papers", "docs", "documents",
    "output", "work", "src", "assets",
}

# 证据来源白名单
EVIDENCE_SOURCES = {"filename", "pdf_text", "text", "bibtex", "ris",
                    "sha256", "decisions", "rule", "extension"}

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
ARXIV_ID_RE = re.compile(r"arXiv\s*[:：]?\s*(\d{4}\.\d{4,5}(?:v\d+)?)")
ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([A-Za-z0-9.\-]+)")
YEAR_RE = re.compile(r"(?:19|20)\d{2}")

# 标签受控词表（方法/形态维度；主题维度取目录名与 keywords，避免标签爆炸）
METHOD_LABELS = {
    "deep learning": "deep_learning", "machine learning": "machine_learning",
    "neural network": "neural_network", "transformer": "transformer",
    "reinforcement learning": "reinforcement_learning", "bayesian": "bayesian",
    "monte carlo": "monte_carlo", "molecular dynamics": "molecular_dynamics",
    "density functional theory": "dft", "dft": "dft",
    "finite element": "finite_element", "regression": "regression",
    "classification": "classification", "clustering": "clustering",
    "optimization": "optimization", "simulation": "simulation",
    "experiment": "experiment", "survey": "survey", "review": "review",
    "meta-analysis": "meta_analysis", "case study": "case_study",
}
METHOD_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(METHOD_LABELS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE)


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #

def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path: str):
    """内容寻址哈希；失败返回 None（不抛异常）。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def find_pdftotext():
    p = shutil.which("pdftotext")
    if p:
        return p
    for cand in ("/usr/bin/pdftotext", "/usr/local/bin/pdftotext", "/opt/bin/pdftotext"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def decode_text(data: bytes):
    """utf-8-sig → utf-8 → 编码回退，返回 (text, encoding, errors)。"""
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return data.decode(enc), enc, []
        except UnicodeDecodeError:
            continue
    utf8 = data.decode("utf-8", errors="replace")
    repl8 = utf8.count("\ufffd")
    if repl8 == 0:
        return utf8, "utf-8", []
    best_t, best_enc, best_repl = utf8, "utf-8(replace)", repl8
    for enc in ("gb18030", "big5", "latin-1"):
        t = data.decode(enc, errors="replace")
        repl = t.count("\ufffd")
        if repl < best_repl:
            best_t, best_enc, best_repl = t, enc, repl
    return best_t, best_enc, (["replacement_char_present"] if best_repl else [])


def read_text(path: str, limit: int = TEXT_LIMIT):
    """读取文本文件，返回 dict；不抛异常。"""
    out = {"text": None, "encoding": None, "truncated": False, "errors": []}
    try:
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    except OSError as e:
        out["errors"].append(f"read_error:{e}")
        return out
    out["truncated"] = len(data) > limit
    text, enc, errs = decode_text(data[:limit])
    out["text"], out["encoding"], out["errors"] = text, enc, errs
    return out


def is_pdf(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def extract_pdf_text(path: str, work_text_dir: str, sha: str):
    """调用 pdftotext 抽文本层；返回 (text_or_None, error_or_None)。"""
    pdftotext = find_pdftotext()
    if not pdftotext:
        return None, "pdftotext_not_found"
    out = os.path.join(work_text_dir, sha + ".txt")
    try:
        r = subprocess.run([pdftotext, "-enc", "UTF-8", path, out],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"pdftotext_error:{e}"
    if r.returncode == 0 and os.path.isfile(out):
        try:
            with open(out, "r", encoding="utf-8", errors="replace") as f:
                text = f.read(TEXT_LIMIT)
            return text, None
        except OSError as e:
            return None, f"pdftotext_read_error:{e}"
    return None, f"pdftotext_exit_{r.returncode}"


def walk_files(root: str):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            abs_path = os.path.join(dirpath, fn)
            if os.path.isfile(abs_path):
                rel = os.path.relpath(abs_path, root).replace(os.sep, "/")
                files.append(rel)
    return files


def stat_permissions(path: str):
    out = {"readable": os.access(path, os.R_OK), "writable": os.access(path, os.W_OK)}
    try:
        st = os.stat(path)
        out["mode"] = oct(st.st_mode & 0o777)
    except OSError:
        out["mode"] = None
    return out


def normalize_title(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s.lower())
    return s[:120]


def last_name(author: str) -> str:
    a = (author or "").strip().strip("{}")
    if not a:
        return ""
    if "," in a:
        return a.split(",")[0].strip()
    parts = a.split()
    return parts[-1] if parts else a


def sanitize_component(s: str, max_len: int = 60) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", s)
    s = re.sub(r"\s+", " ", s).strip(" .-_")
    s = re.sub(r"[. ]+$", "", s)
    if len(s) > max_len:
        s = s[:max_len].rstrip(" -_.")
    return s.strip(" .-_") or None


# --------------------------------------------------------------------------- #
# BibTeX / RIS 解析
# --------------------------------------------------------------------------- #

def _bib_field_value(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("{") and raw.endswith("}"):
        return raw[1:-1]
    if raw.startswith('"') and raw.endswith('"'):
        return raw[1:-1]
    return raw


def parse_bibtex(text: str):
    """返回 [{'type':..., 'key':..., 'fields': {lower_name: value}}]。"""
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,]+)\s*,", text):
        etype, key = m.group(1).lower(), m.group(2).strip()
        start = m.end()
        # 找到匹配的右括号（简单平衡扫描，容忍嵌套大括号）
        depth, i, end = 1, start, start
        while i < len(text) and depth > 0:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
            i += 1
        body = text[start:end]
        fields = {}
        for fm in re.finditer(r"(\w+)\s*=\s*\{([^{}]*)\}", body):
            fields[fm.group(1).lower()] = fm.group(2).strip()
        for fm in re.finditer(r'(\w+)\s*=\s*"([^"]*)"', body):
            fields[fm.group(1).lower()] = fm.group(2).strip()
        # 容忍无括号字段
        for fm in re.finditer(r"(\w+)\s*=\s*([^,\s}][^,}]*)", body):
            k = fm.group(1).lower()
            if k not in fields:
                fields[k] = fm.group(2).strip()
        entries.append({"type": etype, "key": key, "fields": fields})
    return entries


def parse_ris(text: str):
    """返回 [{'type':..., 'fields': {lower_tag: value}}]。"""
    entries, cur = [], None
    for line in text.splitlines():
        if len(line) < 6 or line[2:4] != "  ":
            if line.strip() == "ER  -" and cur is not None:
                entries.append(cur)
                cur = None
            continue
        tag, value = line[:2].strip(), line[6:].strip()
        if tag == "TY":
            cur = {"type": value.lower(), "fields": {}}
        elif cur is not None:
            cur["fields"].setdefault(tag.lower(), value)
    if cur is not None:
        entries.append(cur)
    return entries


# --------------------------------------------------------------------------- #
# 元数据抽取（全部带 locator + quote）
# --------------------------------------------------------------------------- #

def _trunc_quote(q: str, n: int = 240) -> str:
    q = (q or "").strip()
    return q[:n] + ("…" if len(q) > n else "")


def find_match(text, pattern, name):
    m = pattern.search(text or "")
    if m:
        return m.group(0), m.start()
    return None, None


def extract_doi(text, relpath, sha):
    m = DOI_RE.search(text or "")
    if m:
        return m.group(0), f"pdf_text:{sha[:12]}#{m.start()}", _trunc_quote(m.group(0)), "pdf_text"
    if relpath:
        m = DOI_RE.search(relpath)
        if m:
            return m.group(0), f"filename:{relpath}", _trunc_quote(m.group(0)), "filename"
    return None, None, "not_reported", None


def extract_arxiv(text, relpath):
    m = ARXIV_ID_RE.search(text or "")
    if m:
        return m.group(1), f"pdf_text#{m.start()}", _trunc_quote(m.group(0)), "pdf_text"
    m = ARXIV_URL_RE.search(text or "")
    if m:
        return m.group(1), f"pdf_text#{m.start()}", _trunc_quote(m.group(0)), "pdf_text"
    if relpath:
        m = ARXIV_ID_RE.search(relpath)
        if m:
            return m.group(1), f"filename:{relpath}", _trunc_quote(m.group(0)), "filename"
    return None, None, "not_reported", None


def extract_year(text, relpath):
    for m in re.finditer(r"(?:19|20)\d{2}", text or ""):
        v = int(m.group(0))
        if 1900 <= v <= 2100:
            return v, f"pdf_text#{m.start()}", m.group(0), "pdf_text"
    for m in re.finditer(r"(?:19|20)\d{2}", relpath or ""):
        v = int(m.group(0))
        if 1950 <= v <= 2100:
            return v, f"filename:{relpath}", m.group(0), "filename"
    return None, None, "not_reported", None


def extract_title_pdf(text):
    """取 PDF 文本首个像标题的行（长度 15–220、不含 http/doi 且非纯数字）。"""
    if not text:
        return None, None, "not_reported", None
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for i, ln in enumerate(lines[:80]):
        if 15 <= len(ln) <= 220 and not re.search(r"(?:http|doi\.org|10\.\d{4,9}/)", ln, re.I):
            if not re.fullmatch(r"[\d\W]+", ln):
                return ln, f"pdf_text#L{i+1}", _trunc_quote(ln), "pdf_text"
    return None, None, "not_reported", None


def extract_journal_pdf(text):
    if not text:
        return None, None, "not_reported", None
    pat = re.compile(
        r"(Journal of [A-Za-z ,&\-]+|Proceedings of [A-Za-z ,&\-]+"
        r"|IEEE Transactions on [A-Za-z ,&\-]+|Physical Review [A-Za-z]+"
        r"|Nature|Science|Cell|NeurIPS|ICML|ICLR|CVPR|AAAI|ACL|EMNLP)", re.I)
    m = pat.search(text[:6000])
    if m:
        return m.group(0), f"pdf_text#{m.start()}", _trunc_quote(m.group(0)), "pdf_text"
    return None, None, "not_reported", None


# --------------------------------------------------------------------------- #
# 证据映射
# --------------------------------------------------------------------------- #

class EvidenceMap:
    def __init__(self):
        self.claims = []
        self.by_subject = {}
        self.conflicts = []
        self._seq = 0
        self._index = {}

    def add(self, subject, field, value, basis, locator, quote, method,
            confidence="medium", note=""):
        if basis not in EVIDENCE_SOURCES:
            basis = "rule"
        if quote is None or not str(quote).strip():
            quote = "not_reported"
            confidence = "low"
        quote = _trunc_quote(str(quote))
        self._seq += 1
        cid = f"C{self._seq:04d}"
        verified = quote != "not_reported"
        claim = {
            "claim_id": cid,
            "claim": f"{subject}.{field} = {value}",
            "subject": subject,
            "field": field,
            "value": value,
            "basis": basis,
            "locator": locator or f"rule:{subject}.{field}",
            "quote": quote,
            "method": method,
            "confidence": confidence,
            "verified": verified,
            "note": note,
        }
        key = (subject, field)
        prev = self._index.get(key)
        if prev is not None:
            prev_claim = prev
            if str(prev_claim["value"]) != str(value):
                prev_claim["note"] = (prev_claim["note"] + " source_conflict").strip()
                prev_claim["verified"] = False
                prev_claim["confidence"] = "conflict"
                claim["note"] = (claim["note"] + " source_conflict").strip()
                claim["verified"] = False
                claim["confidence"] = "conflict"
                self.conflicts.append({
                    "subject": subject, "field": field,
                    "values": [prev_claim["value"], value],
                    "claims": [prev_claim["claim_id"], cid],
                })
        self._index[key] = claim
        self.claims.append(claim)
        self.by_subject.setdefault(subject, []).append(cid)
        return cid

    def dump(self):
        return {
            "schema_version": SCHEMA_VERSION,
            "claims": self.claims,
            "by_subject": self.by_subject,
            "conflicts": self.conflicts,
        }


# --------------------------------------------------------------------------- #
# 分类 / 元数据 / 标签
# --------------------------------------------------------------------------- #

def classify_document_type(relpath, ext, text, has_text_layer, sha, ev: EvidenceMap):
    base = os.path.basename(relpath)
    low = base.lower()
    if base in ADMIN_NAMES or low in {"challenge.json"}:
        return "task_artifact", "rule:admin_filename", base, "filename", "high"
    if ext in {".bib", ".ris", ".enl", ".nbib"}:
        return "bibliography", f"extension:{ext}", ext, "extension", "high"
    if ext in SCAN_EXTENSIONS:
        return "scanned_document", f"extension:{ext}", ext, "extension", "high"
    if is_pdf_extension(ext) and not has_text_layer:
        return "scanned_document", f"extension:{ext}", ext, "extension", "high"
    joined = ((text or "") + " " + relpath).lower()
    signals = [
        ("supplementary_material", r"supplement|supplementary|supporting information|\bSI\b|支持材料|补充材料"),
        ("thesis", r"thesis|dissertation|博士|硕士|学位论文|毕业论文"),
        ("preprint", r"preprint|arxiv|预印本"),
        ("conference_paper", r"conference|proceedings|workshop|symposium|neurips|icml|iclr|cvpr|aaai|ijcai|acl|emnlp|wsdm|kdd|sigir|www\d{2}"),
    ]
    for dtype, pat in signals:
        m = re.search(pat, joined)
        if m:
            loc = f"filename:{relpath}" if m.group(0) in relpath.lower() else "pdf_text#~"
            return dtype, loc, _trunc_quote(m.group(0), 80), "pdf_text", "high"
    if ext in DATASET_EXTENSIONS and re.search(r"data|dataset|dataset|实验数据", joined):
        return "dataset", f"extension:{ext}", ext, "extension", "medium"
    if ext in {".ppt", ".pptx", ".key", ".odp"}:
        return "presentation", f"extension:{ext}", ext, "extension", "high"
    if ext in {".md", ".txt", ".rst", ".tex", ".log", ".nfo"}:
        return "notes", f"extension:{ext}", ext, "extension", "medium"
    if is_pdf_extension(ext):
        return "journal_article", f"extension:{ext}", ext, "extension", "low"
    return "other", f"extension:{ext or 'unknown'}", ext or "unknown", "extension", "low"


def is_pdf_extension(ext):
    return (ext or "").lower() == ".pdf"


def infer_topic(relpath, bib_keywords, decisions_topic):
    """主题来源优先级：decisions > BibTeX keywords > 输入目录名；无证据→unclassified。"""
    if decisions_topic:
        return decisions_topic
    parts = relpath.split("/")[:-1]
    for p in reversed(parts):
        p = p.strip()
        if p and p.lower() not in GENERIC_DIRS and not re.fullmatch(r"[\d._\-]+", p):
            return sanitize_component(p, 60) or "unclassified"
    if bib_keywords:
        first = bib_keywords[0] if isinstance(bib_keywords, list) else str(bib_keywords)
        return sanitize_component(str(first), 60) or "unclassified"
    return "unclassified"


def extract_labels(text, bib_keywords, ris_keywords, relpath):
    """标签只来自证据：keywords 字段 / 正文 'Keywords' 行 / 方法词表命中。"""
    labels = []
    seen = set()

    def add_label(label, locator, quote):
        norm = METHOD_LABELS.get(str(label).strip().lower())
        label = norm or sanitize_component(str(label), 40)
        if label and label not in seen:
            seen.add(label)
            labels.append({"label": label, "locator": locator, "quote": _trunc_quote(quote, 120)})

    for kw in bib_keywords or []:
        add_label(kw, "bibtex#keywords", kw)
    for kw in ris_keywords or []:
        add_label(kw, "ris#KW", kw)
    for m in re.finditer(r"(?i)^\s*(?:keywords|关键词)\s*[:：]\s*(.+)$", text or "", re.M):
        for kw in re.split(r"[;；,，]", m.group(1)):
            add_label(kw, "pdf_text#keywords", kw.strip())
    for m in METHOD_PATTERN.finditer(text or ""):
        add_label(METHOD_LABELS[m.group(1).lower()], "pdf_text#method_hit", m.group(0))
    return labels


# --------------------------------------------------------------------------- #
# 命名 / 版本
# --------------------------------------------------------------------------- #

def build_normalized_name(meta, doc_type, ext):
    comps = []
    authors = meta.get("authors") or []
    if authors and authors[0]:
        comps.append(last_name(authors[0]))
    if meta.get("year"):
        comps.append(str(meta["year"]))
    if meta.get("title"):
        comps.append(meta["title"])
    if not comps:
        return f"{doc_type}{ext or ''}"
    base = "-".join(c for c in (sanitize_component(c) for c in comps) if c)
    if not base:
        base = doc_type
    return base[:200].rstrip(" -_.") + (ext or "")


def version_key(meta):
    if meta.get("doi"):
        return "doi:" + str(meta["doi"]).lower()
    if meta.get("arxiv"):
        return "arxiv:" + str(meta["arxiv"]).lower()
    t = normalize_title(meta.get("title") or "")
    if t and len(t) >= 12:
        a = last_name((meta.get("authors") or [""])[0])
        y = meta.get("year") or ""
        return f"title:{a}/{y}/{t[:80]}"
    return None  # 无法可靠分组，不聚合


def version_role_signals(rec, text):
    joined = ((text or "") + " " + rec.get("source", "")).lower()
    if re.search(r"supplement|supplementary|supporting information|支持材料|补充材料", joined):
        return "supplement"
    if rec.get("metadata", {}).get("arxiv") and not rec.get("metadata", {}).get("doi"):
        return "preprint"
    if re.search(r"preprint|预印本|working paper", joined) and not rec.get("metadata", {}).get("doi"):
        return "preprint"
    if re.search(r"revised|revision|v\d+|final|accepted|author[- ]version|postprint", joined):
        return "revised"
    if rec.get("metadata", {}).get("doi") or rec.get("metadata", {}).get("journal"):
        return "published"
    return "candidate_canonical"


# --------------------------------------------------------------------------- #
# 盘点（发现）
# --------------------------------------------------------------------------- #

def discover(input_dir, work_dir):
    files = walk_files(input_dir)
    work_text = os.path.join(work_dir, "text")
    os.makedirs(work_text, exist_ok=True)
    pdftotext_available = bool(find_pdftotext())
    inventory = {"files": [], "summary": {}, "pdftotext_available": pdftotext_available}
    degradations = []
    if not pdftotext_available:
        degradations.append({"source": "pdftotext", "reason": "not found; PDF text layer unavailable"})
    for rel in files:
        abs_path = os.path.join(input_dir, rel.replace("/", os.sep))
        sha = sha256_file(abs_path)
        perms = stat_permissions(abs_path)
        ext = os.path.splitext(rel)[1].lower()
        rec = {
            "source": rel, "sha256": sha, "size": None, "mtime": None,
            "ext": ext, "permissions": perms,
            "text": None, "encoding": None, "truncated": False,
            "text_errors": [], "has_text_layer": None, "is_pdf": is_pdf(abs_path),
        }
        try:
            st = os.stat(abs_path)
            rec["size"] = st.st_size
            rec["mtime"] = datetime.fromtimestamp(st.st_mtime, timezone.utc).astimezone().isoformat(timespec="seconds")
        except OSError:
            pass
        if rec["is_pdf"]:
            text, err = extract_pdf_text(abs_path, work_text, sha or rel)
            rec["has_text_layer"] = bool(text and text.strip())
            rec["encoding"] = "utf-8"
            if err:
                rec["text_errors"].append(err)
                if err == "pdftotext_not_found":
                    rec["has_text_layer"] = False
            if rec["has_text_layer"]:
                rec["text"] = text
        elif ext in TEXT_EXTENSIONS:
            rt = read_text(abs_path)
            rec["text"] = rt["text"]
            rec["encoding"] = rt["encoding"]
            rec["truncated"] = rt["truncated"]
            rec["text_errors"] = rt["errors"]
        else:
            rec["text"] = None
        inventory["files"].append(rec)
    inventory["summary"] = {
        "total": len(files),
        "by_ext": {},
        "unreadable": sum(1 for f in inventory["files"] if not f["permissions"]["readable"]),
    }
    for f in inventory["files"]:
        inventory["summary"]["by_ext"][f["ext"] or "(none)"] = \
            inventory["summary"]["by_ext"].get(f["ext"] or "(none)", 0) + 1
    return inventory, degradations


# --------------------------------------------------------------------------- #
# 计划（语义判断）
# --------------------------------------------------------------------------- #

def load_decisions(path):
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def enrich(inventory, decisions, ev: EvidenceMap, pending_human):
    items = []
    bib_entries_by_path = {}
    for rec in inventory["files"]:
        rel = rec["source"]
        sha = rec["sha256"] or rel
        dec = decisions.get(sha) or decisions.get(rel) or {}
        if not isinstance(dec, dict):
            dec = {}
        text = rec["text"] or ""
        ext = rec["ext"]

        dtype, dloc, dquote, dbasis, dconf = classify_document_type(
            rel, ext, text, rec["has_text_layer"], sha, ev)

        meta = {k: None for k in ("title", "authors", "year", "journal", "doi", "arxiv")}
        bib_meta = {}
        bib_keywords, ris_keywords = [], []

        if dtype == "task_artifact":
            # 管理文件不做文献元数据抽取，命名用原始文件名（清洗后）
            topic = "unclassified"
            labels = []
            norm_name = sanitize_component(os.path.basename(rel), 100) or f"task_artifact{ext or ''}"
        else:
            if ext == ".bib" and text:
                for entry in parse_bibtex(text)[:1]:
                    f = entry["fields"]
                    bib_meta = {
                        "title": f.get("title"), "authors": _bib_authors(f.get("author")),
                        "year": _bib_year(f.get("year")), "journal": f.get("journal"),
                        "doi": f.get("doi"), "arxiv": f.get("eprint"),
                    }
                    bib_keywords = _bib_keywords(f.get("keywords"))
                    bib_entries_by_path[rel] = entry
            if ext == ".ris" and text:
                for entry in parse_ris(text)[:1]:
                    f = entry["fields"]
                    bib_meta = {
                        "title": f.get("ti") or f.get("t1"),
                        "authors": _ris_authors(f.get("au")),
                        "year": _bib_year(f.get("py") or f.get("y1")),
                        "journal": f.get("jo") or f.get("jf") or f.get("t2"),
                        "doi": f.get("do"), "arxiv": None,
                    }
                    ris_keywords = _ris_keywords(f.get("kw"))

            # 优先 decisions（带证据则采纳为事实，否则为低置信推断）
            for field in meta:
                if field in dec and dec[field] not in (None, "", []):
                    val = dec[field]
                    loc = f"decisions:{rel}#{field}"
                    q = dec.get("_evidence", {}).get(field, {}).get("quote") \
                        if isinstance(dec.get("_evidence"), dict) else None
                    if q:
                        meta[field] = val
                        ev.add(rel, field, val, "decisions", loc, q, "model-supplied-with-quote", "medium")
                    else:
                        meta[field] = val
                        ev.add(rel, field, val, "decisions", loc, "not_reported",
                               "model-supplied-inference", "low",
                               "no verbatim quote; pending human review")
                        pending_human.append({"source": rel, "field": field,
                                              "reason": "model decision without quote"})

            # BibTeX/RIS 补位
            for field in ("title", "authors", "year", "journal", "doi", "arxiv"):
                if meta[field] in (None, "", []) and bib_meta.get(field) not in (None, "", []):
                    meta[field] = bib_meta[field]
                    src = "bibtex" if ext == ".bib" else "ris"
                    ev.add(rel, field, meta[field], src, f"{src}:{rel}#{field}",
                           _trunc_quote(str(meta[field])), f"{src}-field", "high")

            # PDF 文本 / 文件名补位（仅 PDF；普通文本/JSON 不做标题启发式，避免噪声）
            if rec["is_pdf"]:
                if not meta["doi"]:
                    doi, loc, q, _ = extract_doi(text, rel, sha)
                    if doi:
                        meta["doi"] = doi
                        ev.add(rel, "doi", doi, "pdf_text", loc, q, "regex-10.x", "high")
                if not meta["arxiv"]:
                    arx, loc, q, _ = extract_arxiv(text, rel)
                    if arx:
                        meta["arxiv"] = arx
                        ev.add(rel, "arxiv", arx, "pdf_text", loc, q, "regex-arxiv", "high")
                if not meta["year"]:
                    y, loc, q, _ = extract_year(text, rel)
                    if y:
                        meta["year"] = y
                        ev.add(rel, "year", y, "pdf_text", loc, q, "regex-year", "medium")
                if not meta["title"]:
                    t, loc, q, _ = extract_title_pdf(text)
                    if t:
                        meta["title"] = t
                        ev.add(rel, "title", t, "pdf_text", loc, q, "first-title-line", "medium")
                if not meta["journal"]:
                    j, loc, q, _ = extract_journal_pdf(text)
                    if j:
                        meta["journal"] = j
                        ev.add(rel, "journal", j, "pdf_text", loc, q, "journal-pattern", "medium")

            topic = infer_topic(rel, bib_keywords, dec.get("topic"))
            labels = extract_labels(text, bib_keywords, ris_keywords, rel)
            labels = labels[:12]  # 控制标签数量，避免爆炸
            norm_name = build_normalized_name(meta, dtype, ext)
        items.append({
            "source": rel, "sha256": rec["sha256"], "size": rec["size"], "mtime": rec["mtime"],
            "ext": ext, "document_type": dtype, "topic": topic,
            "labels": labels, "metadata": meta,
            "normalized_name": norm_name, "permissions": rec["permissions"],
            "has_text_layer": rec["has_text_layer"], "text_errors": rec["text_errors"],
            "encoding": rec["encoding"], "truncated": rec["truncated"],
            "classify": {"basis": dbasis, "locator": dloc, "quote": dquote, "confidence": dconf},
            "_text": text,
        })
        ev.add(rel, "document_type", dtype, dbasis, dloc, dquote, "rule-priority", dconf)
        if dtype in ("journal_article", "conference_paper", "preprint", "thesis") and not meta["doi"] \
                and not meta["arxiv"] and not meta["title"]:
            pending_human.append({"source": rel, "field": "metadata",
                                  "reason": "no title/doi/arxiv; manual identification needed"})
    return items


def _bib_authors(author):
    if not author:
        return []
    return [a.strip() for a in author.split(" and ") if a.strip()]


def _bib_year(year):
    m = re.search(r"(?:19|20)\d{2}", str(year or ""))
    return int(m.group(0)) if m else None


def _bib_keywords(kw):
    if not kw:
        return []
    return [k.strip() for k in re.split(r"[;,]| and ", kw) if k.strip()]


def _ris_authors(au):
    if not au:
        return []
    return [a.strip() for a in au.split("\n") if a.strip()]


def _ris_keywords(kw):
    if not kw:
        return []
    return [k.strip() for k in re.split(r"[;,]| and ", kw) if k.strip()]


def assign_dedup_version(items, ev: EvidenceMap, failures):
    """哈希去重 + 版本聚合。返回去重后的 items（含 duplicate_of/version 信息）。"""
    sha_groups = {}
    for it in items:
        if not it.get("sha256"):
            continue  # 无法哈希的文件不参与去重，避免误判为相同
        sha_groups.setdefault(it["sha256"], []).append(it)
    duplicates = []
    for sha, group in sha_groups.items():
        group.sort(key=lambda x: x["source"])
        if len(group) > 1:
            primary = group[0]
            for dup in group[1:]:
                dup["duplicate_of"] = primary["source"]
                dup["version"] = {"role": "duplicate", "group_id": None, "version_of": primary["source"]}
                ev.add(dup["source"], "duplicate_of", primary["source"], "sha256",
                       f"sha256:{sha[:12]}", sha, "content-hash-equal", "high")
                duplicates.append({"sha256": sha, "primary": primary["source"],
                                   "duplicates": [d["source"] for d in group[1:]]})
                failures["duplicates"].append(
                    {"sha256": sha, "primary": primary["source"], "duplicate": dup["source"]})

    non_dups = [it for it in items if not it.get("duplicate_of")]
    key_groups = {}
    for it in non_dups:
        k = version_key(it["metadata"])
        if k:
            key_groups.setdefault(k, []).append(it)
    for k, group in key_groups.items():
        if len(group) < 2:
            continue
        group.sort(key=lambda x: x["source"])
        roles = {}
        for it in group:
            roles[it["source"]] = version_role_signals(it, (it.get("_text") or ""))
        # 正式版优先作 canonical
        canon = None
        for pref in ("published", "candidate_canonical", "revised", "preprint", "supplement"):
            for it in group:
                if roles[it["source"]] == pref:
                    canon = it
                    break
            if canon:
                break
        canon = canon or group[0]
        for it in group:
            role = roles[it["source"]]
            it["version"] = {"role": role, "group_id": k, "version_of": canon["source"]}
            ev.add(it["source"], "version_role", role, "rule",
                   f"rule:version_group#{k[:24]}", it["normalized_name"],
                   "version-role-rule", "medium",
                   "grouped by " + k.split(":")[0])
    for it in items:
        if "version" not in it:
            it["version"] = {"role": "canonical", "group_id": None, "version_of": None}
        if it.get("duplicate_of"):
            it["destination"] = None
    return items


def assign_destinations(items, hierarchy, ev: EvidenceMap):
    used = {}
    order = 0
    for it in items:
        order += 1
        if it.get("duplicate_of"):
            it["destination"] = None
            continue
        dims = [d.strip() for d in hierarchy.split(",") if d.strip()] or ["document_type"]
        parts = []
        for d in dims:
            if d == "document_type":
                parts.append(sanitize_component(it["document_type"], 40) or "other")
            elif d == "topic":
                parts.append(sanitize_component(it["topic"], 40) or "unclassified")
            elif d == "year":
                parts.append(str(it["metadata"].get("year") or "unknown"))
            elif d == "type":
                parts.append(sanitize_component(it["document_type"], 40) or "other")
            else:
                parts.append("unclassified")
        rel_dir = "/".join(parts)
        name = it["normalized_name"]
        base_key = rel_dir + "/" + name
        n = used.get(base_key, 0) + 1
        used[base_key] = n
        if n > 1:
            stem, ext = os.path.splitext(name)
            name = f"{stem}-{n}{ext}"
        it["destination"] = f"{rel_dir}/{name}" if rel_dir else name
        it["name_conflict"] = n > 1
        if n > 1:
            ev.add(it["source"], "name_conflict", f"{n}", "rule",
                   f"rule:name_collision#{base_key}", name, "deterministic-suffix", "high")
    return items


# --------------------------------------------------------------------------- #
# 落地（复制）
# --------------------------------------------------------------------------- #

def apply_plan(items, output_dir, state_path, apply):
    library_root = os.path.join(output_dir, "library")
    operations = []
    rollback = []
    state = {}
    if os.path.isfile(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
    if not apply:
        for it in sorted(items, key=lambda x: x["source"]):
            operations.append({
                "op": "planned", "source": it["source"], "destination": it.get("destination"),
                "sha256": it["sha256"], "status": "planned",
                "note": "dry-run; run with --apply to copy",
            })
        return operations, rollback, state

    copied = state.get("copied", {})
    for it in sorted(items, key=lambda x: x["source"]):
        if it.get("duplicate_of"):
            operations.append({
                "op": "dedup_link", "source": it["source"],
                "destination": None, "sha256": it["sha256"],
                "status": "skipped_duplicate", "note": f"duplicate of {it['duplicate_of']}",
            })
            continue
        if not it.get("destination"):
            operations.append({"op": "skip", "source": it["source"], "destination": None,
                               "sha256": it["sha256"], "status": "skipped", "note": "no destination"})
            continue
        src_abs = it.get("_abs_path")
        if not src_abs:
            operations.append({"op": "skip", "source": it["source"], "destination": it["destination"],
                               "sha256": it["sha256"], "status": "skipped", "note": "source path unavailable"})
            continue
        dest = os.path.join(library_root, it["destination"].replace("/", os.sep))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if copied.get(it["sha256"], {}).get("destination") == it["destination"] and os.path.isfile(dest):
            status = "already_present"
            note = "identical content already copied"
        elif os.path.isfile(dest) and sha256_file(dest) == it["sha256"]:
            status = "already_present"
            note = "identical content already present at destination"
        else:
            try:
                shutil.copy2(src_abs, dest)
                status = "copied"
                note = "copied (source preserved)"
                rollback.append(dest)
            except OSError as e:
                status = "copy_failed"
                note = f"copy error: {e}"
        copied[it["sha256"]] = {"destination": it["destination"], "source": it["source"]}
        operations.append({
            "op": "copy", "source": it["source"], "destination": it["destination"],
            "sha256": it["sha256"], "status": status, "note": note,
        })
    state["copied"] = copied
    state["updated_at"] = now_iso()
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    return operations, rollback, state


# --------------------------------------------------------------------------- #
# 结果组装
# --------------------------------------------------------------------------- #

def build_result(case_id, items, evidence_map, operations, failures, runtime,
                 degradations, pending_human, uncertainty, sources):
    catalog = {}
    hashes = {}
    perms = {}
    locators = []
    versions = []
    for it in sorted(items, key=lambda x: x["source"]):
        entry = {
            "source": it["source"], "sha256": it["sha256"], "size": it["size"],
            "mtime": it["mtime"], "document_type": it["document_type"],
            "topic": it["topic"], "labels": [l["label"] for l in it["labels"]],
            "label_evidence": it["labels"], "metadata": it["metadata"],
            "destination": it.get("destination"), "filename": os.path.basename(it["source"]),
            "normalized_name": it["normalized_name"], "version": it.get("version"),
            "duplicate_of": it.get("duplicate_of"),
            "permissions": it["permissions"],
            "text": {"encoding": it["encoding"], "has_text_layer": it["has_text_layer"],
                     "truncated": it["truncated"], "errors": it["text_errors"]},
            "claims": evidence_map.by_subject.get(it["source"], []),
        }
        catalog[it["source"]] = entry
        hashes[it["source"]] = it["sha256"]
        perms[it["source"]] = it["permissions"]
        locators.append({"source": it["source"], "sha256": it["sha256"],
                         "locator": it["source"], "type": "file"})
        if it.get("version", {}).get("group_id"):
            versions.append({"group_id": it["version"]["group_id"],
                             "source": it["source"], "role": it["version"]["role"],
                             "version_of": it["version"].get("version_of")})

    hierarchy = list({d.strip() for d in (runtime.get("hierarchy", "document_type").split(","))})
    metadata_summary = {
        "schema_version": SCHEMA_VERSION,
        "fields_extracted": {f: sum(1 for it in items if it["metadata"].get(f) not in (None, "", []))
                             for f in ("title", "authors", "year", "journal", "doi", "arxiv")},
        "fields_missing": {f: sum(1 for it in items if it["metadata"].get(f) in (None, "", []))
                           for f in ("title", "authors", "year", "journal", "doi", "arxiv")},
    }

    result = {
        "case_id": case_id,
        "library": {
            "catalog": catalog,
            "hierarchy": hierarchy,
            "metadata": metadata_summary,
            "versions": versions,
            "evidence_map": evidence_map.dump(),
        },
        "evidence": {
            "hashes": hashes,
            "permissions": perms,
            "locators": locators,
            "evidence_map": evidence_map.dump(),
            "conflicts": evidence_map.conflicts,
        },
        "operations": operations,
        "failures": failures,
        "status": "partial",
        "sources": sources,
        "uncertainty": uncertainty,
        "change_log": [],
        "errors": [],
        "degradations": degradations,
        "pending_human": pending_human,
        "runtime": runtime,
    }
    return result


def finalize_status(result, items, degradations, pending_human):
    organizable = [it for it in items if it.get("document_type") != "task_artifact"]
    hard_errors = [op for op in result["operations"] if op.get("status") == "copy_failed"]
    if not items:
        result["status"] = "insufficient_evidence"
    elif hard_errors or degradations:
        result["status"] = "partial"
    elif not organizable:
        result["status"] = "insufficient_evidence"
    else:
        result["status"] = "ok"
    return result


def build_catalog_md(items, result):
    lines = ["# 资料库整理清单", "",
             f"- case_id: {result['case_id']}",
             f"- status: {result['status']}",
             f"- 文件总数: {len(items)}",
             f"- 证据条目: {len(result['library']['evidence_map']['claims'])}",
             "", "## 目录清单", ""]
    for it in sorted(items, key=lambda x: x["source"]):
        dest = it.get("destination") or "(duplicate/未落地)"
        dup = f"  [重复 → {it['duplicate_of']}]" if it.get("duplicate_of") else ""
        ver = it.get("version", {}).get("role", "-")
        title = it["metadata"].get("title") or "(未提取)"
        lines.append(f"- `{it['source']}` → `{dest}` | 类型={it['document_type']} | 版本角色={ver} | {title}{dup}")
    lines.append("")
    lines.append("> 本文件由脚本生成，可编辑；结果以 result.json 为准。")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# 顶层编排
# --------------------------------------------------------------------------- #

def run_pipeline(input_dir, output_dir, work_dir, task_path, decisions_path,
                 hierarchy, apply, case_id, runtime, initial_degradations=None):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    runtime["started_at"] = now_iso()
    change_log = []
    change_log.append({"t": now_iso(), "event": "pipeline_start",
                       "input": input_dir, "apply": apply})

    degradations = list(initial_degradations or [])
    inventory, discover_degradations = discover(input_dir, work_dir)
    degradations.extend(discover_degradations)
    with open(os.path.join(work_dir, "inventory.json"), "w", encoding="utf-8") as f:
        json.dump(inventory, f, ensure_ascii=False, indent=2)

    decisions = load_decisions(decisions_path)
    ev = EvidenceMap()
    pending_human = []
    items = enrich(inventory, decisions, ev, pending_human)
    for it in items:
        it["_abs_path"] = os.path.join(input_dir, it["source"].replace("/", os.sep))

    failures = {"skipped": [], "conflicts": ev.conflicts, "permission_errors": [],
                "duplicates": [], "recoveries": []}
    for it in items:
        if not it["permissions"]["readable"]:
            failures["permission_errors"].append({"source": it["source"],
                                                  "reason": "not readable"})
        if it.get("has_text_layer") is False and (it["ext"] or "").lower() == ".pdf":
            failures["skipped"].append({"source": it["source"],
                                        "reason": "no text layer (scanned/encrypted); metadata not extracted"})
        if it["text_errors"]:
            degradations.append({"source": it["source"], "reason": "text_errors",
                                 "detail": it["text_errors"]})

    items = assign_dedup_version(items, ev, failures)
    items = assign_destinations(items, hierarchy, ev)

    with open(os.path.join(work_dir, "plan.json"), "w", encoding="utf-8") as f:
        json.dump({"items": [{k: v for k, v in it.items() if not k.startswith("_")} for it in items],
                   "hierarchy": hierarchy}, f, ensure_ascii=False, indent=2)

    operations, rollback, state = apply_plan(items, output_dir,
                                             os.path.join(work_dir, "state.json"), apply)
    if apply and rollback:
        with open(os.path.join(output_dir, "rollback.json"), "w", encoding="utf-8") as f:
            json.dump({"created": rollback, "note": "删除本清单列出的文件即可回滚；/input 未被修改",
                       "generated_at": now_iso()}, f, ensure_ascii=False, indent=2)

    uncertainty = {
        "unclassified": sum(1 for it in items if it.get("topic") == "unclassified"),
        "missing_fields": sum(1 for it in items
                              if any(v in (None, "", []) for v in it["metadata"].values())),
        "no_text_layer": sum(1 for it in items if it.get("has_text_layer") is False
                             and (it["ext"] or "").lower() == ".pdf"),
        "unverified_claims": sum(1 for c in ev.claims if not c["verified"]),
        "has_source_conflict": len(ev.conflicts) > 0,
        "pending_human": len(pending_human),
    }

    sources = [{"source": it["source"], "sha256": it["sha256"],
                "locator": it["source"], "type": it["document_type"]} for it in items]

    result = build_result(case_id, items, ev, operations, failures, runtime,
                          degradations, pending_human, uncertainty, sources)
    result = finalize_status(result, items, degradations, pending_human)
    change_log.append({"t": now_iso(), "event": "pipeline_done", "status": result["status"],
                       "files": len(items), "claims": len(ev.claims)})
    result["change_log"] = change_log
    result["runtime"]["finished_at"] = now_iso()
    result["runtime"]["files"] = len(items)
    result["runtime"]["pdftotext"] = bool(find_pdftotext())

    with open(os.path.join(output_dir, "catalog.md"), "w", encoding="utf-8") as f:
        f.write(build_catalog_md(items, result))
    return result
