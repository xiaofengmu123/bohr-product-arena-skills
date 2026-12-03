#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py —— sci-library-organizer 的实现核心（仅 Python 标准库）。

设计支柱：确定性 + 可溯源 + 可回滚 + 诚实降级。

确定性约定（本包与参考实现的主要区别）：
  1. 所有文件遍历与排序一律按“归一化相对路径”（正斜杠、UTF-8 字典序）。
  2. JSON 序列化固定：ensure_ascii=False、indent=2、sort_keys=True、末尾换行。
  3. `operations` 记录**确定性意图计划**（copy/skip），与磁盘实际拷贝结果分离；
     实际拷贝效果写入 `apply_report`/`change_log`（带时间戳，不进入确定性比较）。
  4. `canonicalize()` 去掉 runtime/change_log/apply_report 与时间戳字段后，
     对确定性核心计算 `canonical_sha256`：相同输入 + 相同 decisions ⇒ 相同哈希。
  5. 绝不修改 /input；整理只做“复制”到 output/library，并写 rollback.json。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

SCHEMA_VERSION = "1.0.0"
VERSION = "3.0.0"

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

# 确定性比较时需要移除的整棵子树
VOLATILE_SUBTREES = {"runtime", "change_log", "apply_report", "determinism"}
# 确定性比较时需要移除的标量键
VOLATILE_KEYS = {
    "at", "started_at", "finished_at", "duration_seconds", "elapsed_ms",
    "elapsed_seconds", "python_version", "argv", "mtime_epoch",
}

MAX_TEXT_BYTES = 2 * 1024 * 1024
DOC_TYPES = (
    "journal_article", "preprint", "conference_paper", "thesis",
    "supplementary_material", "dataset", "scanned_document", "notes",
    "other", "control_file",
)

# 文本/结构化元数据里识别出的强信号类别
BIBTYPE_MAP = {
    "article": "journal_article",
    "inproceedings": "conference_paper",
    "conference": "conference_paper",
    "proceedings": "conference_paper",
    "phdthesis": "thesis",
    "mastersthesis": "thesis",
    "thesis": "thesis",
    "dataset": "dataset",
    "techreport": "preprint",
    "unpublished": "preprint",
    "misc": "other",
    "book": "other",
    "incollection": "conference_paper",
    "online": "preprint",
}

RIS_TYPE_MAP = {
    "JOUR": "journal_article", "JFULL": "journal_article", "EJOUR": "journal_article",
    "CONF": "conference_paper", "CPAPER": "conference_paper",
    "THES": "thesis",
    "DATA": "dataset", "DBASE": "dataset",
    "ELEC": "preprint", "RPRT": "preprint", "UNPB": "preprint",
    "GEN": "other",
}

TOPIC_KEYWORDS = {
    "machine_learning": ["machine learning", "deep learning", "neural network",
                         "神经网络", "深度学习", "transformer", "reinforcement learning",
                         "强化学习", "training", "模型训练"],
    "computer_vision": ["computer vision", "image segmentation", "object detection",
                        "图像分割", "目标检测", "图像", "segmentation", "vision"],
    "natural_language_processing": ["natural language", "language model", "大语言模型",
                                    "自然语言", "text generation", "nlp"],
    "materials_science": ["materials", "alloy", "polymer", "nanomaterial", "合金",
                          "聚合物", "纳米材料", "材料"],
    "chemistry": ["chemistry", "chemical", "synthesis", "catalysis", "化学", "合成",
                  "催化", "reaction", "molecule", "分子"],
    "biology": ["biology", "genome", "gene", "protein", "cell", "生物", "基因组",
                "蛋白", "细胞", "sequence"],
    "medicine": ["clinical", "patient", "disease", "drug", "tumor", "医学", "临床",
                 "疾病", "药物", "肿瘤", "cancer"],
    "physics": ["physics", "quantum", "semiconductor", "物理", "量子", "半导体",
                "optics", "光学", "superconduct"],
    "energy": ["energy", "battery", "solar", "fuel cell", "能源", "电池", "光伏",
               "燃料电池", "photovoltaic"],
    "environmental_science": ["climate", "emission", "pollution", "环境", "气候",
                              "排放", "污染", "carbon"],
    "mathematics": ["mathematics", "theorem", "proof", "数学", "定理", "证明"],
    "computer_science": ["algorithm", "database", "comput", "系统", "算法", "数据库",
                         "distributed", "存储"],
}

TOPIC_PATTERNS = {k: re.compile("|".join(re.escape(w) for w in vs), re.I)
                  for k, vs in TOPIC_KEYWORDS.items()}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def dump_json(obj, path):
    """确定性写盘：临时文件 + os.replace，绝不留下半截 JSON。"""
    tmp = path + ".tmp"
    s = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)
    os.replace(tmp, path)


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def find_pdftotext():
    p = shutil.which("pdftotext")
    if p:
        return p
    for cand in ("/usr/bin/pdftotext", "/usr/local/bin/pdftotext",
                 "/opt/homebrew/bin/pdftotext"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def read_text_robust(path, max_bytes=MAX_TEXT_BYTES):
    """UTF-8-sig → UTF-8 → GBK/Big5 → latin-1 容错读取。返回 (text, enc, notes, err)。"""
    try:
        total = os.path.getsize(path)
        with open(path, "rb") as f:
            raw = f.read(max_bytes)
    except OSError as e:
        return "", None, ["unreadable"], str(e)
    notes = []
    if total > max_bytes:
        notes.append("truncated")
    if b"\x00" in raw:
        notes.append("binary_nul")
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc), enc, notes, None
        except UnicodeDecodeError:
            pass
    for enc in ("gbk", "big5", "latin-1"):
        try:
            text = raw.decode(enc)
            return text, enc, notes + ["fallback_encoding:%s" % enc], None
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1", notes + ["decode_replaced"], None


def normalize_rel(p, root):
    rel = os.path.relpath(p, root)
    return rel.replace(os.sep, "/")


def _snippet(text, start, end, ctx=40):
    s = max(0, start - ctx)
    e = min(len(text), end + ctx)
    return text[s:e]


# --------------------------------------------------------------------------- #
# 扫描盘点
# --------------------------------------------------------------------------- #

def scan_input(root):
    """遍历目录，返回 (items, dirs)。顺序确定：目录名、文件名均排序。"""
    items = []
    dirs = []
    if not os.path.isdir(root):
        return items, dirs
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        rel_dir = normalize_rel(dirpath, root)
        if rel_dir != ".":
            dirs.append(rel_dir)
        for fn in sorted(filenames):
            abs_path = os.path.join(dirpath, fn)
            rel = normalize_rel(abs_path, root)
            try:
                st = os.stat(abs_path)
            except OSError:
                items.append({
                    "source": rel, "abs_path": abs_path, "size": None,
                    "sha256": "", "extension": os.path.splitext(fn)[1].lower().lstrip("."),
                    "readable": False, "writable": False, "is_dir": False,
                    "role": "material", "stat_error": "stat_failed",
                })
                continue
            items.append({
                "source": rel, "abs_path": abs_path, "size": st.st_size,
                "mtime_epoch": int(st.st_mtime),
                "sha256": sha256_file(abs_path),
                "extension": os.path.splitext(fn)[1].lower().lstrip("."),
                "readable": os.access(abs_path, os.R_OK),
                "writable": os.access(abs_path, os.W_OK),
                "is_dir": False,
                "role": "material",
                "stat_error": None,
            })
    items.sort(key=lambda x: x["source"])
    return items, dirs


def mark_control_files(items):
    for it in items:
        base = os.path.basename(it["source"])
        # 仅把输入根目录下的控制文件标为 control，不参与资料整理
        if it["source"] in ("case.json", "task.md") and "/" not in it["source"]:
            it["role"] = "control_file"
    return items


# --------------------------------------------------------------------------- #
# 文本抽取
# --------------------------------------------------------------------------- #

def extract_pdf_text(abs_path, work_text_dir):
    """用 pdftotext 抽 PDF 文本层；返回 (text_or_None, notes)。"""
    exe = find_pdftotext()
    if not exe:
        return None, ["pdftotext_unavailable"]
    digest = sha256_file(abs_path)
    if not digest:
        return None, ["hash_failed"]
    out_txt = os.path.join(work_text_dir, digest + ".txt")
    if os.path.isfile(out_txt) and os.path.getsize(out_txt) > 0:
        try:
            with open(out_txt, "r", encoding="utf-8", errors="replace") as f:
                return f.read(), ["cached"]
        except OSError:
            pass
    try:
        proc = subprocess.run(
            [exe, "-enc", "UTF-8", abs_path, out_txt],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        return None, ["pdftotext_failed"]
    if proc.returncode != 0 or not os.path.isfile(out_txt):
        return None, ["pdftotext_failed"]
    try:
        with open(out_txt, "r", encoding="utf-8", errors="replace") as f:
            return f.read(), ["extracted"]
    except OSError:
        return None, ["pdftotext_failed"]


# --------------------------------------------------------------------------- #
# BibTeX / RIS 解析
# --------------------------------------------------------------------------- #

def _clean_field(v):
    v = v.strip()
    v = re.sub(r"\s+", " ", v)
    return v


def _parse_bib_body(body):
    first = body.find(",")
    if first < 0:
        return None, {}
    key = body[:first].strip()
    rest = body[first + 1:]
    fields = {}
    for m in re.finditer(r"([A-Za-z][A-Za-z0-9_\-]*)\s*=\s*", rest):
        fname = m.group(1).lower()
        p = m.end()
        val = ""
        if p < len(rest):
            if rest[p] == "{":
                depth, j = 0, p
                while j < len(rest):
                    if rest[j] == "{":
                        depth += 1
                    elif rest[j] == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                val = rest[p + 1:j]
            elif rest[p] == '"':
                j = p + 1
                while j < len(rest) and rest[j] != '"':
                    j += 1
                val = rest[p + 1:j]
        fields[fname] = _clean_field(val)
    return key, fields


def parse_bibtex(text):
    text = re.sub(r"%.*$", "", text, flags=re.M)
    entries = []
    for m in re.finditer(r"@([A-Za-z]+)\s*[\(\{]", text):
        typ = m.group(1).lower()
        start = m.end() - 1
        open_ch = text[start]
        close_ch = "}" if open_ch == "{" else ")"
        depth, i = 0, start
        while i < len(text):
            if text[i] == open_ch:
                depth += 1
            elif text[i] == close_ch:
                depth -= 1
                if depth == 0:
                    break
            i += 1
        key, fields = _parse_bib_body(text[start + 1:i])
        if key is not None:
            entries.append({"key": key, "type": typ, "fields": fields})
    return entries


def parse_ris(text):
    entries = []
    cur = None
    for line in text.splitlines():
        line = line.rstrip("\n\r")
        if not line.strip():
            continue
        if line.startswith("TY  - ") or line.startswith("TY - "):
            cur = {"type": line[5:].strip(), "fields": {}}
            entries.append(cur)
        elif line.startswith("ER  - ") or line.startswith("ER - "):
            cur = None
        elif cur is not None and len(line) >= 6 and line[2:6] == "  - ":
            tag, val = line[:2], line[6:].strip()
            cur["fields"].setdefault(tag, []).append(val)
        elif cur is not None and len(line) >= 4 and line[2:4] == " - ":
            tag, val = line[:2], line[4:].strip()
            cur["fields"].setdefault(tag, []).append(val)
    return entries


# --------------------------------------------------------------------------- #
# 归一化
# --------------------------------------------------------------------------- #

def norm_doi(d):
    d = d.strip().lower()
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d)
    d = re.sub(r"^doi:\s*", "", d)
    return d.strip()


def norm_arxiv(a):
    a = a.strip().lower()
    a = re.sub(r"^arxiv:\s*", "", a)
    a = re.sub(r"^https?://arxiv\.org/abs/", "", a)
    a = re.sub(r"v\d+$", "", a)
    return a.strip()


def norm_title(t):
    t = t.lower()
    t = re.sub(r"[{}\"]", "", t)
    t = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def slugify(s, limit=80):
    s = s.strip()
    s = re.sub(r"[^\w\u4e00-\u9fff\-]+", "-", s, flags=re.UNICODE)
    s = re.sub(r"-{2,}", "-", s)
    s = s.strip("-_ ")
    return s[:limit] or "unnamed"


def norm_author(a):
    a = a.strip()
    a = re.sub(r"^and\s+", "", a, flags=re.I)
    return a


def first_author_surname(authors):
    if not authors:
        return None
    a = authors[0].strip()
    m = re.match(r"([A-Za-z\u00c0-\u024f\-]+)\s*,", a)  # "Last, First"
    if m:
        return m.group(1)
    parts = [p for p in re.split(r"[,\s]+", a) if p]
    if parts:
        return parts[-1] if re.match(r"[A-Za-z]", parts[-1]) else parts[0]
    return slugify(a, 40)


# --------------------------------------------------------------------------- #
# 元数据抽取
# --------------------------------------------------------------------------- #

def extract_from_text(text, relpath):
    """从纯文本抽取 DOI / arXiv / 年份（强信号，逐字 quote）。"""
    out = {}
    m = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b", text)
    if m:
        out["doi"] = {"value": m.group(1), "locator": "pdf_text:" + relpath,
                      "quote": m.group(1)}
    m = re.search(r"(?:arXiv:\s*|arxiv\.org/abs/)(\d{4}\.\d{4,5}(?:v\d+)?)", text, re.I)
    if m:
        out["arxiv_id"] = {"value": m.group(1), "locator": "pdf_text:" + relpath,
                           "quote": m.group(1)}
    m = re.search(r"\b((?:19|20)\d{2})\b", text)
    if m:
        out["year"] = {"value": int(m.group(1)), "locator": "pdf_text:" + relpath,
                       "quote": m.group(1)}
    return out


def bib_entry_to_meta(entry, relpath):
    f = entry["fields"]
    meta = {}
    base = "bibtex:%s:%s" % (relpath, entry["key"])
    if f.get("title"):
        meta["title"] = {"value": f["title"], "basis": "bibtex", "locator": base + ":title",
                         "quote": f["title"]}
    if f.get("author"):
        authors = [norm_author(x) for x in re.split(r"\s+and\s+", f["author"], flags=re.I)]
        meta["authors"] = {"value": [a for a in authors if a],
                           "basis": "bibtex", "locator": base + ":author",
                           "quote": f["author"]}
    if f.get("year"):
        m = re.search(r"(19|20)\d{2}", f["year"])
        if m:
            meta["year"] = {"value": int(m.group(0)), "basis": "bibtex",
                            "locator": base + ":year", "quote": f["year"]}
    if f.get("journal"):
        meta["journal"] = {"value": f["journal"], "basis": "bibtex",
                           "locator": base + ":journal", "quote": f["journal"]}
    if f.get("booktitle"):
        meta.setdefault("journal", {"value": f["booktitle"], "basis": "bibtex",
                                    "locator": base + ":booktitle", "quote": f["booktitle"]})
    if f.get("doi"):
        meta["doi"] = {"value": f["doi"], "basis": "bibtex",
                       "locator": base + ":doi", "quote": f["doi"]}
    if f.get("eprint"):
        meta["arxiv_id"] = {"value": f["eprint"], "basis": "bibtex",
                            "locator": base + ":eprint", "quote": f["eprint"]}
    if f.get("url") and "arxiv.org" in f["url"]:
        m = re.search(r"(\d{4}\.\d{4,5})", f["url"])
        if m:
            meta["arxiv_id"] = {"value": m.group(1), "basis": "bibtex",
                                "locator": base + ":url", "quote": f["url"]}
    return meta, f.get("type") or entry["type"]


def ris_entry_to_meta(entry, relpath, idx):
    f = entry["fields"]
    meta = {}
    base = "ris:%s:%d" % (relpath, idx)
    if f.get("TI"):
        meta["title"] = {"value": " ".join(f["TI"]), "basis": "ris",
                         "locator": base + ":TI", "quote": f["TI"][0]}
    if f.get("AU"):
        meta["authors"] = {"value": [norm_author(a) for a in f["AU"]],
                           "basis": "ris", "locator": base + ":AU", "quote": f["AU"][0]}
    if f.get("PY"):
        m = re.search(r"(19|20)\d{2}", f["PY"][0])
        if m:
            meta["year"] = {"value": int(m.group(0)), "basis": "ris",
                            "locator": base + ":PY", "quote": f["PY"][0]}
    if f.get("JO"):
        meta["journal"] = {"value": f["JO"][0], "basis": "ris",
                           "locator": base + ":JO", "quote": f["JO"][0]}
    elif f.get("T2"):
        meta["journal"] = {"value": f["T2"][0], "basis": "ris",
                           "locator": base + ":T2", "quote": f["T2"][0]}
    if f.get("DO"):
        meta["doi"] = {"value": f["DO"][0], "basis": "ris",
                       "locator": base + ":DO", "quote": f["DO"][0]}
    if f.get("ID"):
        for x in f["ID"]:
            if re.search(r"\d{4}\.\d{4,5}", x):
                m = re.search(r"(\d{4}\.\d{4,5})", x)
                meta["arxiv_id"] = {"value": m.group(1), "basis": "ris",
                                    "locator": base + ":ID", "quote": x}
                break
    return meta, f.get("type")


# --------------------------------------------------------------------------- #
# 分类启发式（确定性兜底；模型 decisions 可覆盖）
# --------------------------------------------------------------------------- #

def type_from_filename(name_lower, ext):
    if ext == "pdf":
        if any(k in name_lower for k in ("supplement", "supplementary", "si_", "_si",
                                          "appendix", "supporting", "补充")):
            return "supplementary_material"
        if any(k in name_lower for k in ("preprint", "arxiv", "预印本")):
            return "preprint"
        if any(k in name_lower for k in ("thesis", "dissertation", "学位")):
            return "thesis"
        if any(k in name_lower for k in ("conf", "proceedings", "会议")):
            return "conference_paper"
        return None
    if ext in ("bib", "ris"):
        return None
    if ext in ("csv", "tsv", "xlsx", "xls", "json", "jsonl", "h5", "hdf5", "npy",
               "npz", "rds", "feather", "parquet", "dat", "data", "zip", "tar", "gz",
               "7z", "sqlite", "db"):
        return "dataset"
    if ext in ("md", "txt", "tex", "ipynb", "docx", "doc", "rtf", "odt"):
        return "notes"
    if ext in ("png", "jpg", "jpeg", "tif", "tiff", "gif", "bmp", "webp"):
        return "scanned_document"
    return "other"


def topics_from_text(text, limit=3):
    hits = []
    for topic, pat in TOPIC_PATTERNS.items():
        n = len(pat.findall(text or ""))
        if n > 0:
            hits.append((topic, n))
    hits.sort(key=lambda x: (-x[1], x[0]))
    return [t for t, _ in hits[:limit]]


# --------------------------------------------------------------------------- #
# 证据 claim
# --------------------------------------------------------------------------- #

class ClaimStore:
    def __init__(self):
        self.claims = []
        self.by_subject = {}
        self.conflicts = []
        self._seq = 0

    def add(self, subject, field, value, claim_text, basis, locator, quote,
            method="rule", confidence="medium", verified=None, note=""):
        self._seq += 1
        q = quote if isinstance(quote, str) and quote.strip() else ""
        if verified is None:
            verified = bool(q) and basis not in ("filename", "rule", "extension")
        if not q:
            confidence = "low"
            verified = False
            q = "not_reported"
        claim = {
            "claim_id": "C%04d" % self._seq,
            "claim": claim_text,
            "subject": subject,
            "field": field,
            "value": value,
            "basis": basis,
            "locator": locator,
            "quote": q,
            "method": method,
            "confidence": confidence,
            "verified": verified,
            "note": note,
        }
        self.claims.append(claim)
        self.by_subject.setdefault(subject, []).append(claim["claim_id"])
        return claim["claim_id"]

    def conflict(self, subject, field, values):
        self.conflicts.append({"subject": subject, "field": field, "values": values})
        return "source_conflict"

    def as_map(self):
        return {"schema_version": SCHEMA_VERSION, "claims": self.claims,
                "by_subject": self.by_subject, "conflicts": self.conflicts}


# --------------------------------------------------------------------------- #
# 决策合并
# --------------------------------------------------------------------------- #

def load_decisions(path):
    d = read_json(path)
    if not isinstance(d, dict):
        return {}, []
    entries = d.get("entries") if isinstance(d.get("entries"), list) else []
    by_source = {}
    deg = []
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or not isinstance(e.get("source"), str):
            deg.append({"source": "decisions[%d]" % i, "reason": "invalid entry"})
            continue
        by_source[e["source"]] = e
    return by_source, deg


def merge_decision(record, decision):
    """decisions 覆盖启发式；无证据的覆盖降为 low 且不写入 verified。"""
    if not isinstance(decision, dict):
        return record
    if isinstance(decision.get("document_type"), str) and decision["document_type"]:
        record["document_type"] = decision["document_type"]
        record["type_basis"] = "decisions"
        record["type_evidence"] = {"basis": "decisions",
                                   "locator": "decisions:" + record["source"],
                                   "quote": ""}
    for k in ("topics", "tags"):
        v = decision.get(k)
        if isinstance(v, list):
            record[k] = [x for x in v if isinstance(x, str) and x]
    md = decision.get("metadata")
    if isinstance(md, dict):
        for field in ("title", "authors", "year", "journal", "doi", "arxiv_id"):
            raw = md.get(field)
            if not isinstance(raw, dict) or raw.get("value") in (None, "", []):
                continue
            loc = raw.get("locator") or ("decisions:" + record["source"] + ":" + field)
            q = raw.get("quote") or ""
            record["metadata"][field] = {
                "value": raw["value"], "basis": "decisions", "locator": loc,
                "quote": q,
            }
    for k in ("version_role", "supersedes", "superseded_by", "duplicate_of"):
        v = decision.get(k)
        if v not in (None, "", []):
            record[k] = v
    if isinstance(decision.get("keep"), bool):
        record["keep"] = decision["keep"]
    if isinstance(decision.get("note"), str) and decision["note"]:
        record["note"] = decision["note"]
    return record


# --------------------------------------------------------------------------- #
# 主流程：组织
# --------------------------------------------------------------------------- #

def build_version_key(meta):
    doi = meta.get("doi", {}).get("value")
    if doi:
        return "doi:" + norm_doi(doi)
    arx = meta.get("arxiv_id", {}).get("value")
    if arx:
        return "arxiv:" + norm_arxiv(arx)
    title = meta.get("title", {}).get("value")
    year = meta.get("year", {}).get("value")
    if title:
        return "titleyear:" + norm_title(title) + "|" + str(year if year else "")
    return None


def organize(inventory, text_map, decisions, config):
    """由盘点 + 文本 + 决策生成完整结果数据。纯确定性，无随机、无时间戳。"""
    store = ClaimStore()
    records = []
    failures = {"skipped": [], "conflicts": [], "permission_errors": [],
                "duplicates": [], "recoveries": []}
    pending = []
    uncertainty = {"unclassified": 0, "missing_fields": 0, "no_text_layer": 0,
                   "unverified_claims": 0, "has_source_conflict": False}
    degradations = []

    # 1) 建立逐文件 record
    for it in inventory:
        src = it["source"]
        if it.get("role") == "control_file":
            record = {
                "source": src, "role": "control_file",
                "document_type": "control_file",
                "type_basis": "rule", "topics": [], "tags": [],
                "metadata": {}, "has_text_layer": None, "new_name": os.path.basename(src),
                "library_relpath": None, "duplicate_of": None,
                "version_key": None, "version_role": None, "supersedes": [],
                "superseded_by": None, "keep": False, "note": "task control input, not reorganized",
                "issues": [],
            }
            store.add(src, "role", "control_file",
                      "输入控制文件 %s 不参与资料整理" % src, "rule",
                      "rule:control_file", "case.json/task.md at /input root",
                      method="rule", confidence="high", verified=False,
                      note="task control input")
            records.append(record)
            continue
        ext = it.get("extension", "")
        text = text_map.get(src, "")
        encoding, enc_notes = text_map.get(src + "::enc"), text_map.get(src + "::notes") or []
        has_text_layer = None
        if ext == "pdf":
            has_text_layer = bool(text and text.strip()) and "binary_nul" not in enc_notes
        else:
            has_text_layer = None

        meta, bibtype, ris_type = {}, None, None
        if ext == "bib" and text:
            for entry in parse_bibtex(text):
                em, btype = bib_entry_to_meta(entry, src)
                bibtype = btype
                for k, v in em.items():
                    meta.setdefault(k, v)
        elif ext == "ris" and text:
            for idx, entry in enumerate(parse_ris(text)):
                em, rtype = ris_entry_to_meta(entry, src, idx)
                ris_type = rtype
                for k, v in em.items():
                    meta.setdefault(k, v)
        # PDF / 文本元数据（DOI / arXiv / 年份）作为补充
        if text and ext not in ("bib", "ris"):
            for k, v in extract_from_text(text, src).items():
                if k not in meta:
                    v["basis"] = "pdf_text" if ext == "pdf" else "text"
                    meta[k] = v

        # 类型判定
        dtype = None
        basis = None
        if bibtype in BIBTYPE_MAP:
            dtype, basis = BIBTYPE_MAP[bibtype], "bibtex"
        elif ris_type in RIS_TYPE_MAP:
            dtype, basis = RIS_TYPE_MAP[ris_type], "ris"
        else:
            dtype, basis = type_from_filename(os.path.basename(src).lower(), ext), "filename"
        if dtype is None:
            if ext == "pdf" and has_text_layer is False:
                dtype, basis = "scanned_document", "rule"
            else:
                dtype, basis = "other", "rule"
                uncertainty["unclassified"] += 1

        topics = topics_from_text(text) or []
        tags = [dtype.replace("_", " ")]
        for t in topics:
            tags.append(t.replace("_", " "))

        type_ev = {"basis": basis}
        if basis == "bibtex":
            type_ev["locator"] = "bibtex:" + src
            type_ev["quote"] = "entry type @%s" % bibtype
        elif basis == "ris":
            type_ev["locator"] = "ris:" + src
            type_ev["quote"] = "TY - %s" % ris_type
        elif basis == "filename":
            type_ev["locator"] = "filename:" + src
            type_ev["quote"] = os.path.basename(src)
        elif basis == "rule":
            type_ev["locator"] = "rule:type_fallback"
            type_ev["quote"] = "extension=%s" % ext

        record = {
            "source": src, "role": "material", "document_type": dtype,
            "type_basis": basis, "type_evidence": type_ev,
            "topics": topics, "tags": tags,
            "metadata": meta, "has_text_layer": has_text_layer,
            "encoding": encoding, "new_name": None, "library_relpath": None,
            "duplicate_of": None, "version_key": build_version_key(meta),
            "version_role": None, "supersedes": [], "superseded_by": None,
            "keep": True, "note": "", "issues": list(enc_notes),
        }
        records.append(record)

    # 2) decisions 覆盖
    for i in range(len(records)):
        rec = records[i]
        if rec.get("role") == "control_file":
            continue
        dec = decisions.get(rec["source"])
        if dec:
            records[i] = merge_decision(rec, dec)

    # 2.5) 依据最终 record 生成类型与元数据 claims（保证证据反映最终结论）
    for rec in records:
        if rec.get("role") != "material":
            continue
        src = rec["source"]
        tev = rec.get("type_evidence") or {"basis": "rule", "locator": "unknown", "quote": ""}
        store.add(src, "document_type", rec["document_type"],
                  "%s 归类为 %s" % (src, rec["document_type"]),
                  tev.get("basis", "rule"), tev.get("locator", "unknown"),
                  tev.get("quote", ""), "classify",
                  "high" if tev.get("basis") in ("bibtex", "ris")
                  else ("medium" if tev.get("basis") in ("filename", "decisions") else "low"))
        for field in ("title", "authors", "year", "journal", "doi", "arxiv_id"):
            fv = rec["metadata"].get(field)
            if fv:
                store.add(src, field, fv.get("value"),
                          "%s 的 %s = %s" % (src, field, json.dumps(fv.get("value"), ensure_ascii=False)),
                          fv.get("basis", "rule"), fv.get("locator", "unknown"),
                          fv.get("quote", ""), "extract", "high", None)
            else:
                uncertainty["missing_fields"] += 1
        if not rec["metadata"].get("title"):
            pending.append({"source": src, "field": "title",
                            "reason": "not_reported; no title in filename/text/bibtex/ris"})
        if rec["document_type"] == "other" and rec.get("type_basis") != "decisions":
            uncertainty["unclassified"] += 1
        if rec.get("has_text_layer") is False:
            uncertainty["no_text_layer"] += 1

    # 3) 去重（按 SHA-256，字节级）
    by_hash = {}
    for rec in records:
        if rec.get("role") != "material":
            continue
        it = next(x for x in inventory if x["source"] == rec["source"])
        by_hash.setdefault(it["sha256"], []).append(rec["source"])
    for digest, sources in sorted(by_hash.items()):
        if len(sources) < 2:
            continue
        keep = sorted(sources)[0]
        for dup in sorted(sources)[1:]:
            for rec in records:
                if rec["source"] == dup:
                    rec["duplicate_of"] = keep
                    rec["keep"] = False
            failures["duplicates"].append({"source": dup, "duplicate_of": keep,
                                           "sha256": digest, "method": "sha256"})
            store.add(dup, "duplicate_of", keep, "%s 与 %s 字节级重复（SHA-256 相同）" % (dup, keep),
                      "sha256", "sha256:%s" % dup, digest, "dedup", "high", True)

    # 4) 版本聚合
    clusters = {}
    for rec in records:
        if rec.get("role") == "material" and rec.get("version_key") and not rec.get("duplicate_of"):
            clusters.setdefault(rec["version_key"], []).append(rec["source"])
    versions = []
    for vk in sorted(clusters.keys()):
        members = sorted(clusters[vk])
        if len(members) < 2:
            continue
        cluster = {"id": "vcluster-%03d" % (len(versions) + 1), "key": vk,
                   "members": [], "role_assignment": "heuristic"}
        for m in members:
            rec = next(x for x in records if x["source"] == m)
            if not rec.get("version_role"):
                if rec.get("document_type") == "preprint":
                    rec["version_role"] = "preprint"
                elif rec.get("metadata", {}).get("journal", {}).get("value"):
                    rec["version_role"] = "published"
                elif rec.get("document_type") == "supplementary_material":
                    rec["version_role"] = "supplementary"
                else:
                    rec["version_role"] = "revision"
            cluster["members"].append({"source": m, "version_role": rec["version_role"],
                                       "title": rec.get("metadata", {}).get("title", {}).get("value"),
                                       "year": rec.get("metadata", {}).get("year", {}).get("value")})
            store.add(m, "version_role", rec["version_role"],
                      "%s 在版本簇 %s 中角色为 %s" % (m, cluster["id"], rec["version_role"]),
                      "rule", "rule:version_aggregation", "key=" + vk, "version",
                      "medium", False)
        versions.append(cluster)

    # 5) 命名 + 库内路径
    for rec in records:
        if rec.get("role") != "material":
            continue
        meta = rec["metadata"]
        first = first_author_surname(meta.get("authors", {}).get("value")) if meta.get("authors") else None
        year = meta.get("year", {}).get("value")
        title = meta.get("title", {}).get("value")
        it = next(x for x in inventory if x["source"] == rec["source"])
        ext = it.get("extension") or "bin"
        orig = os.path.splitext(os.path.basename(rec["source"]))[0]
        parts = []
        if first:
            parts.append(slugify(first, 30))
        if year:
            parts.append(str(year))
        if title:
            parts.append(slugify(title, 60))
        if not parts:
            parts.append(slugify(orig, 60))
        stem = "-".join(parts)
        if not stem:
            stem = slugify(orig, 60) or "unnamed"
        rec["new_name"] = stem + "." + ext
        dims = config.get("hierarchy", ["document_type"])
        path_parts = []
        for d in dims:
            if d == "document_type":
                path_parts.append(rec["document_type"])
            elif d == "topic":
                path_parts.append(rec["topics"][0].replace(" ", "_") if rec["topics"] else "uncategorized")
                if rec["topics"] and rec["topics"][0].replace(" ", "_") == rec["document_type"]:
                    path_parts[-1] = "uncategorized"
            elif d == "year":
                path_parts.append(str(year) if year else "unknown")
            elif d == "type":
                path_parts.append(it.get("extension") or "bin")
            else:
                path_parts.append("default")
        if rec.get("duplicate_of"):
            rec["library_relpath"] = "_duplicates/" + rec["source"].replace("/", "__")
            rec["new_name"] = os.path.basename(rec["source"])
        else:
            folder = "/".join(slugify(p, 40) for p in path_parts) or "other"
            rec["library_relpath"] = folder + "/" + rec["new_name"]
        # 命名 claim
        store.add(rec["source"], "new_name", rec["new_name"],
                  "%s 规范命名为 %s" % (rec["source"], rec["new_name"]),
                  "rule", "rule:naming_template", stem or "fallback", "naming",
                  "medium", False, "template=" + config.get("name_template", "author-year-title"))

    # 6) 汇总
    catalog = {rec["source"]: rec for rec in records}
    hashes = {}
    permissions = {}
    sources = []
    locators = []
    for it in inventory:
        hashes[it["source"]] = it["sha256"]
        permissions[it["source"]] = {"readable": it["readable"], "writable": it["writable"]}
        rec = catalog.get(it["source"], {})
        sources.append({"source": it["source"], "sha256": it["sha256"],
                        "size": it["size"], "extension": it.get("extension", ""),
                        "role": it.get("role", "material"),
                        "readable": it["readable"], "writable": it["writable"],
                        "document_type": rec.get("document_type")})
        locators.append("file:" + it["source"])
        if it.get("stat_error"):
            failures["permission_errors"].append({"source": it["source"],
                                                  "reason": it["stat_error"]})
    evidence_map = store.as_map()
    for c in evidence_map["claims"]:
        if c.get("quote") == "not_reported":
            uncertainty["unverified_claims"] += 1
    if store.conflicts:
        uncertainty["has_source_conflict"] = True
        failures["conflicts"] = store.conflicts

    hierarchy = []
    seen_folders = {}
    for rec in records:
        if rec.get("role") != "material" or not rec.get("library_relpath"):
            continue
        folder = rec["library_relpath"].rsplit("/", 1)[0]
        seen_folders[folder] = seen_folders.get(folder, 0) + 1
    for folder in sorted(seen_folders.keys()):
        hierarchy.append({"folder": folder, "count": seen_folders[folder]})

    data = {
        "library": {
            "catalog": catalog,
            "hierarchy": hierarchy,
            "metadata": {"schema_version": SCHEMA_VERSION,
                         "fields": ["title", "authors", "year", "journal", "doi", "arxiv_id"]},
            "versions": versions,
            "evidence_map": evidence_map,
        },
        "evidence": {
            "hashes": hashes, "permissions": permissions, "locators": locators,
            "evidence_map": evidence_map, "conflicts": store.conflicts,
        },
        "operations": build_operations_plan(records, inventory, config),
        "failures": failures,
        "sources": sources,
        "uncertainty": uncertainty,
        "pending_human": pending,
        "degradations": degradations,
    }
    return data, records, evidence_map


def build_operations_plan(records, inventory, config):
    ops = []
    seq = 0
    for rec in sorted(records, key=lambda x: x["source"]):
        it = next((x for x in inventory if x["source"] == rec["source"]), None)
        if not it:
            continue
        seq += 1
        if rec.get("role") == "control_file":
            ops.append({"seq": seq, "action": "skip_control", "source": rec["source"],
                        "target": None, "reason": "control input", "locator": "rule:control_file"})
        elif rec.get("duplicate_of"):
            ops.append({"seq": seq, "action": "skip_duplicate", "source": rec["source"],
                        "target": rec["library_relpath"],
                        "reason": "duplicate of " + rec["duplicate_of"],
                        "locator": "sha256:" + it["sha256"]})
        elif rec.get("keep"):
            ops.append({"seq": seq, "action": "copy", "source": rec["source"],
                        "target": rec["library_relpath"],
                        "reason": "reorganize to library", "locator": "file:" + rec["source"]})
    return ops


# --------------------------------------------------------------------------- #
# 实际落盘（复制，绝不移动/删除 /input）
# --------------------------------------------------------------------------- #

def apply_plan(records, inventory, output_dir, work_dir):
    """把 keep=True 的文件复制到 output/library/<relpath>。幂等、不覆盖。"""
    library_dir = os.path.join(output_dir, "library")
    os.makedirs(library_dir, exist_ok=True)
    rollback = []
    report = {"created": [], "already_present": [], "collisions": []}
    for rec in sorted(records, key=lambda x: x["source"]):
        if rec.get("role") != "material" or not rec.get("keep"):
            continue
        if not rec.get("library_relpath"):
            continue
        it = next((x for x in inventory if x["source"] == rec["source"]), None)
        if not it or not it.get("abs_path") or not it.get("sha256"):
            continue
        src_abs = it["abs_path"]
        target = os.path.join(library_dir, *rec["library_relpath"].split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        final = target
        if os.path.isfile(target):
            existing_hash = sha256_file(target)
            if existing_hash == it["sha256"]:
                report["already_present"].append({"target": rec["library_relpath"],
                                                  "source": rec["source"]})
                continue
            # 同名不同内容：追加 -2/-3 后缀，不覆盖
            base, ext = os.path.splitext(target)
            n = 2
            while os.path.isfile("%s-%d%s" % (base, n, ext)):
                n += 1
            final = "%s-%d%s" % (base, n, ext)
            report["collisions"].append({"source": rec["source"],
                                         "target": rec["library_relpath"],
                                         "resolved_to": normalize_rel(final, library_dir)})
        try:
            shutil.copy2(src_abs, final)
            rel_final = normalize_rel(final, library_dir)
            report["created"].append({"target": rel_final, "source": rec["source"],
                                      "sha256": it["sha256"]})
            rollback.append({"target": rel_final, "source": rec["source"],
                             "created_at": now_iso()})
        except OSError as e:
            report["collisions"].append({"source": rec["source"],
                                         "target": rec["library_relpath"],
                                         "resolved_to": None, "error": str(e)})
    rollback_path = os.path.join(work_dir, "rollback.json")
    dump_json({"library_dir": library_dir, "created": rollback,
               "note": "delete listed targets to roll back; /input is never modified"},
              rollback_path)
    return report


# --------------------------------------------------------------------------- #
# 确定性 canonicalize
# --------------------------------------------------------------------------- #

def canonicalize(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in VOLATILE_SUBTREES or k in VOLATILE_KEYS:
                continue
            out[k] = canonicalize(v)
        return out
    if isinstance(obj, list):
        return [canonicalize(x) for x in obj]
    return obj


def canonical_sha256(obj):
    canon = canonicalize(obj)
    s = json.dumps(canon, ensure_ascii=False, indent=2, sort_keys=True)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()
