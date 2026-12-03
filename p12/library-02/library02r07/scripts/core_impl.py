#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研资料整理核心实现（仅 Python 3 标准库）。

本模块只承担确定性、可复核的机械工作，不做任何语义臆测：
  - 稳健文件读取（BOM / 多编码 / 大小上限 / 截断标记）
  - 目录盘点（文件、目录、权限、大小、哈希、扩展名）
  - PDF 文本层抽取（pdftotext；识别加密 PDF 与无文本层扫描件）
  - BibTeX / RIS 最小解析
  - 命名规范化、SHA-256 去重、标题/DOI/arXiv 归一
  - 输出契约读取与动态回填

约束：只用标准库；不接受外部网络；路径全部走 os.path，跨 Linux/Windows。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import unicodedata
from datetime import datetime, timezone

SCHEMA_VERSION = "3.0.0"
DEFAULT_MAX_TEXT_BYTES = 2 * 1024 * 1024        # 单文件文本读取上限（超限截断并记录）
DEFAULT_MAX_PDF_TEXT_MB = 64                    # 超出该体积的 PDF 不做文本层抽取
DEFAULT_MAX_TOTAL_BYTES = 256 * 1024 * 1024     # 输入批次总大小告警线（不中断）
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1")

# 扩展名 → 文档类型（仅由文件本身决定，可被 decisions.json 覆盖，绝不臆测语义主题）
EXT_DOCUMENT_TYPE = {
    ".pdf": "pdf", ".bib": "bibliography", ".ris": "bibliography", ".enw": "bibliography",
    ".csv": "dataset", ".tsv": "dataset", ".json": "dataset", ".jsonl": "dataset",
    ".npz": "dataset", ".npy": "dataset", ".h5": "dataset", ".hdf5": "dataset",
    ".parquet": "dataset", ".xlsx": "dataset", ".xls": "dataset", ".dat": "dataset",
    ".md": "note", ".markdown": "note", ".txt": "note", ".notes": "note",
    ".docx": "document", ".doc": "document", ".pptx": "slides", ".odt": "document",
    ".tex": "manuscript", ".zip": "archive", ".tar": "archive", ".gz": "archive",
    ".7z": "archive", ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".tif": "image", ".tiff": "image", ".svg": "image",
}

TEXT_LIKE = {".md", ".markdown", ".txt", ".bib", ".ris", ".enw", ".json",
             ".jsonl", ".csv", ".tsv", ".tex", ".notes", ".xml", ".yaml",
             ".yml", ".log", ".ini", ".cfg"}

WINDOWS_RESERVED = {"con", "prn", "aux", "nul"}
WINDOWS_RESERVED |= {"com%d" % i for i in range(1, 10)}
WINDOWS_RESERVED |= {"lpt%d" % i for i in range(1, 10)}

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+\b")
ARXIV_RE = re.compile(r"\barXiv\s*[:/\s]*(\d{4}\.\d{4,5})(?:v\d+)?\b", re.IGNORECASE)
YEAR_RE = re.compile(r"(?<!\d)((?:18|19|20)\d{2})(?!\d)")


# --------------------------------------------------------------------------- #
# 时间 / 路径 / 大小
# --------------------------------------------------------------------------- #

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def relnorm(path: str) -> str:
    """把任意系统相对路径规范成 '/'-分隔、无前导分隔符的形式。"""
    p = path.replace("\\", "/")
    while p.startswith("/"):
        p = p[1:]
    return p


def join_rel(rel: str) -> str:
    """把 '/'-分隔相对路径还原为当前系统的绝对路径片段。"""
    return os.path.join(*rel.split("/")) if rel else ""


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%.1f %s" % (n, unit)) if unit != "B" else ("%d B" % n)
        n /= 1024.0
    return "%d B" % n


def locator_for(relpath: str, page=None, line=None) -> str:
    base = "file://" + relnorm(relpath)
    if page is not None:
        return "%s#page=%d" % (base, page)
    if line is not None:
        return "%s#line=%d" % (base, line)
    return base


# --------------------------------------------------------------------------- #
# 哈希与稳健读取
# --------------------------------------------------------------------------- #

def sha256_file(path: str, chunk: int = 1 << 20):
    """流式 SHA-256；读不到（权限/消失）返回 None，不抛异常。"""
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


def read_text_robust(path: str, max_bytes: int = DEFAULT_MAX_TEXT_BYTES):
    """容错读文本，返回 dict(text, encoding, truncated, bytes_read, errors)。

    按 utf-8-sig → utf-8 → gb18030 → big5 → latin-1 依次严格解码，
    覆盖 BOM、UTF-8、GBK/GB18030 中文、Big5 与 Latin-1；全部失败才用替换字符，
    并把事实写入 errors（绝不静默吞掉乱码）。
    """
    result = {"text": "", "encoding": None, "truncated": False,
              "bytes_read": 0, "errors": []}
    try:
        size = os.path.getsize(path)
    except OSError as e:
        result["errors"].append("stat_failed:%s" % e)
        return result
    truncated = size > max_bytes
    read_len = max_bytes if truncated else size
    try:
        with open(path, "rb") as f:
            raw = f.read(read_len)
    except OSError as e:
        result["errors"].append("read_failed:%s" % e)
        return result
    result["bytes_read"] = len(raw)
    result["truncated"] = truncated
    decoded = None
    used_enc = None
    for enc in TEXT_ENCODINGS:
        try:
            decoded = raw.decode(enc)
            used_enc = enc
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if decoded is None:
        decoded = raw.decode("utf-8", errors="replace")
        used_enc = "utf-8(replace)"
        result["errors"].append("undecodable:replacement_used")
    if decoded and decoded[0] == "\ufeff":
        decoded = decoded[1:]
    result["text"] = decoded
    result["encoding"] = used_enc
    if truncated:
        result["errors"].append("truncated:limit=%d" % max_bytes)
    return result


def read_json_robust(path: str, max_bytes: int = 8 * 1024 * 1024):
    """读取 JSON，返回 (obj, error)。错误不外抛。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, "os_error:%s" % e
    if size > max_bytes:
        return None, "oversized:%d>%d" % (size, max_bytes)
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except OSError as e:
        return None, "os_error:%s" % e
    except ValueError as e:
        return None, "invalid_json:%s" % e


# --------------------------------------------------------------------------- #
# PDF 文本层
# --------------------------------------------------------------------------- #

def find_pdftotext():
    return shutil.which("pdftotext")


def extract_pdf_text(pdf_path: str, work_text_dir: str, sha: str = None, timeout: int = 120):
    """抽取 PDF 文本层。返回 dict(text, ok, has_text_layer, encrypted, reason, txt_path)。

    幂等：文本先按 sha256 落盘到 work_text_dir，存在则直接复用。
    加密 PDF / 扫描件（无文本层）都能被识别为 has_text_layer=false，不臆测。
    """
    exe = find_pdftotext()
    if not exe:
        return {"text": "", "ok": False, "has_text_layer": None, "encrypted": None,
                "reason": "pdftotext_not_found", "txt_path": None}
    sha = sha or sha256_file(pdf_path) or hashlib.sha256(
        os.path.basename(pdf_path).encode("utf-8")).hexdigest()
    txt_path = os.path.join(work_text_dir, sha + ".txt")
    if not os.path.exists(txt_path):
        try:
            proc = subprocess.run(
                [exe, "-enc", "UTF-8", "-q", pdf_path, txt_path],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"text": "", "ok": False, "has_text_layer": None, "encrypted": None,
                    "reason": "pdftotext_error:%s" % e, "txt_path": None}
        err = (proc.stderr or b"").decode("utf-8", "replace").lower()
        if "security" in err or "encrypted" in err or "password" in err:
            return {"text": "", "ok": False, "has_text_layer": False, "encrypted": True,
                    "reason": "encrypted_pdf", "txt_path": txt_path}
        if proc.returncode != 0:
            return {"text": "", "ok": False, "has_text_layer": None, "encrypted": None,
                    "reason": "pdftotext_rc=%d" % proc.returncode, "txt_path": txt_path}
    txt = ""
    try:
        with open(txt_path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return {"text": "", "ok": False, "has_text_layer": None, "encrypted": None,
                "reason": "read_extracted_text_failed", "txt_path": txt_path}
    has_text = bool(txt.strip())
    return {"text": txt, "ok": True, "has_text_layer": has_text, "encrypted": False,
            "reason": "" if has_text else "no_text_layer", "txt_path": txt_path}


# --------------------------------------------------------------------------- #
# BibTeX / RIS 最小解析（字段全部来自文件本身）
# --------------------------------------------------------------------------- #

def parse_bibtex(text: str):
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,}]+)\s*,", text):
        ent_type = m.group(1).lower()
        key = m.group(2).strip()
        start = m.end()
        depth, end = 0, start
        for i in range(start, len(text)):
            c = text[i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth <= 0:
                    end = i
                    break
        body = text[start:end]
        fields = {}
        for fm in re.finditer(r"(\w+)\s*=\s*[{\"]([^}\"]*)[}\"]", body):
            fields[fm.group(1).lower()] = fm.group(2).strip()
        entries.append({"type": ent_type, "key": key, "fields": fields})
    return entries


def parse_ris(text: str):
    entries, cur = [], None
    for line in text.splitlines():
        if line.startswith("TY  -"):
            if cur:
                entries.append(cur)
            cur = {"type": line[6:].strip(), "fields": {}}
        elif cur and "  - " in line:
            tag, _, val = line.partition("  - ")
            cur["fields"].setdefault(tag.strip().upper(), []).append(val.strip())
    if cur:
        entries.append(cur)
    return entries


# --------------------------------------------------------------------------- #
# 标识符与元数据安全抽取（只抽取显式出现的值）
# --------------------------------------------------------------------------- #

def find_doi(text: str):
    m = DOI_RE.search(text or "")
    if not m:
        return None
    doi = m.group(0).rstrip(".,;)]}")
    return doi if doi else None


def find_arxiv(text: str):
    m = ARXIV_RE.search(text or "")
    return m.group(1) if m else None


def extract_year(value):
    if value is None:
        return ""
    m = YEAR_RE.search(str(value))
    return m.group(1) if m else ""


def first_author_surname(authors):
    if isinstance(authors, str):
        a = authors.strip()
    elif isinstance(authors, (list, tuple)) and authors:
        a = str(authors[0]).strip()
    else:
        return ""
    if not a:
        return ""
    if "," in a:  # "Surname, Given" 格式
        return a.split(",")[0].strip()
    parts = a.split()
    return parts[-1] if parts else ""


# --------------------------------------------------------------------------- #
# 命名规范化
# --------------------------------------------------------------------------- #

def normalize_title(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = s.lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff\u3400-\u4dbf]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def slugify(s, max_len: int = 60):
    if not s:
        return "untitled"
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r'[\\/:*?"<>|]+', " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", s, flags=re.UNICODE)
    s = re.sub(r"_{2,}", "_", s).strip("._")
    if len(s) > max_len:
        s = s[:max_len].rstrip("._")
    return s or "untitled"


def sanitize_filename(name: str) -> str:
    name = unicodedata.normalize("NFKC", name or "")
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name)
    name = name.rstrip(" .")
    if name.lower() in WINDOWS_RESERVED:
        name = "_" + name
    if name in ("", ".", ".."):
        name = "untitled"
    return name[:180]


# --------------------------------------------------------------------------- #
# 输出契约动态回填
# --------------------------------------------------------------------------- #

def read_contract(case):
    if not isinstance(case, dict):
        return None
    return (case.get("output_contract") or case.get("outputContract")
            or case.get("output_schema") or case.get("result_contract")
            or case.get("contract") or case.get("output"))


def normalize_contract(contract, default_map):
    """返回 (keys, cmap)。契约可能是 dict（含嵌套占位）或 list（键名）。"""
    if isinstance(contract, dict) and contract:
        return list(contract.keys()), contract
    if isinstance(contract, list) and contract:
        keys = [k if isinstance(k, str) else str(k) for k in contract]
        return keys, {k: None for k in keys}
    return list(default_map.keys()), default_map


def deep_placeholder(value):
    if isinstance(value, dict):
        return {k: deep_placeholder(v) for k, v in value.items()}
    if isinstance(value, list):
        return []
    return None


# --------------------------------------------------------------------------- #
# 结果骨架 / 契约回填 / 盘点 / 文本抽取 / 决策读取（供 main 调用）
# --------------------------------------------------------------------------- #

DEFAULT_CONTRACT = {"library": {}, "evidence": {}, "operations": [], "failures": {}}
EXTRAS = ("status", "sources", "uncertainty", "change_log",
          "errors", "degradations", "pending_human", "runtime")
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")
HIERARCHY_DIMS = ("document_type", "topic", "year", "type")
NAME_TEMPLATES = ("author_year_title", "title", "doi", "original")


def empty_data(status="partial"):
    return {
        "library": {"catalog": {}, "hierarchy": [], "metadata": {},
                    "versions": [], "evidence_map": {}},
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "evidence_map": {"schema_version": SCHEMA_VERSION,
                                      "claims": [], "by_subject": {}, "conflicts": []},
                     "conflicts": []},
        "operations": [],
        "failures": {"skipped": [], "conflicts": [], "permission_errors": [],
                     "duplicates": [], "recoveries": []},
        "status": status, "sources": [], "uncertainty": {}, "change_log": [],
        "errors": [], "degradations": [], "pending_human": [], "runtime": {},
    }


def build_result(case_id, contract, data):
    keys, cmap = normalize_contract(contract, DEFAULT_CONTRACT)
    result = {"case_id": case_id}
    for key in keys:
        result[key] = data.get(key, deep_placeholder(cmap.get(key)))
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in EXTRAS:
        if extra in data:
            result.setdefault(extra, data[extra])
    return result


def read_case(input_dir):
    """读 case.json，返回 (case_id, contract, degradations)。"""
    degradations = []
    case_path = os.path.join(input_dir, "case.json")
    case_id, contract = "unknown", None
    if os.path.isfile(case_path):
        case, err = read_json_robust(case_path)
        if err is not None:
            degradations.append({"source": "case.json",
                                 "reason": "unreadable_or_invalid:%s;fallback_default_contract" % err})
        elif isinstance(case, dict):
            case_id = (case.get("case_id") or case.get("id")
                       or case.get("challenge_id") or "unknown")
            contract = read_contract(case)
            if contract is None:
                degradations.append({"source": "case.json",
                                     "reason": "no_output_contract;fallback_default"})
        else:
            degradations.append({"source": "case.json",
                                 "reason": "not_a_dict;fallback_default_contract"})
    else:
        degradations.append({"source": "case.json",
                             "reason": "not_found;fallback_default_contract"})
        task_path = os.path.join(input_dir, "task.md")
        if os.path.isfile(task_path):
            r = read_text_robust(task_path, max_bytes=256 * 1024)
            m = re.search(r"(?:case_id|challenge_id)\s*[:：`]\s*([A-Za-z0-9._-]+)", r["text"])
            if m:
                case_id = m.group(1)
    return case_id, contract, degradations


def inventory(input_dir, exclude_abs=()):
    """扫描输入目录（排除 output/work 等自身产物目录，防自递归）。"""
    files, dirs, skipped, perm_errors = [], [], [], []
    total_bytes = 0
    excl = {os.path.normcase(os.path.abspath(p)) for p in exclude_abs if p}
    for root, ds, fs in os.walk(input_dir):
        if os.path.normcase(os.path.abspath(root)) in excl:
            ds[:] = []
            continue
        ds[:] = [d for d in ds
                 if os.path.normcase(os.path.abspath(os.path.join(root, d))) not in excl]
        for d in sorted(ds):
            dp = os.path.join(root, d)
            try:
                st = os.stat(dp)
            except OSError as e:
                perm_errors.append({"path": relnorm(os.path.relpath(dp, input_dir)),
                                    "reason": "stat_failed:%s" % e})
                continue
            dirs.append({"path": relnorm(os.path.relpath(dp, input_dir)),
                         "readable": os.access(dp, os.R_OK),
                         "writable": os.access(dp, os.W_OK)})
        for name in sorted(fs):
            fp = os.path.join(root, name)
            rel = relnorm(os.path.relpath(fp, input_dir))
            try:
                st = os.stat(fp)
            except OSError as e:
                perm_errors.append({"path": rel, "reason": "stat_failed:%s" % e})
                skipped.append({"path": rel, "reason": "stat_failed", "detail": str(e)})
                continue
            size = st.st_size
            total_bytes += size
            files.append({
                "path": rel, "abspath": fp, "name": name,
                "ext": os.path.splitext(name)[1].lower(), "size": size,
                "readable": os.access(fp, os.R_OK),
                "writable": os.access(fp, os.W_OK),
                "mode": st.st_mode,
            })
    files.sort(key=lambda x: x["path"])
    dirs.sort(key=lambda x: x["path"])
    return files, dirs, skipped, perm_errors, total_bytes


def extract_all(files, work_text_dir, max_pdf_mb, max_text_bytes=DEFAULT_MAX_TEXT_BYTES):
    """抽取文本层，返回 (text_by_path, no_text, degradations)。"""
    text_by_path, no_text, degradations = {}, [], []
    for f in files:
        rel, ext, abspath = f["path"], f["ext"], f["abspath"]
        if ext in TEXT_LIKE:
            r = read_text_robust(abspath, max_bytes=max_text_bytes)
            sha = sha256_file(abspath)
            if sha:
                try:
                    with open(os.path.join(work_text_dir, sha + ".txt"),
                              "w", encoding="utf-8", errors="replace") as fh:
                        fh.write(r["text"])
                except OSError as e:
                    degradations.append({"source": rel, "reason": "write_text_cache_failed:%s" % e})
            text_by_path[rel] = {"text": r["text"], "sha": sha,
                                 "encoding": r["encoding"], "errors": r["errors"]}
            if r["errors"]:
                degradations.append({"source": rel, "reason": "text_errors:%s" % ";".join(r["errors"])})
        elif ext == ".pdf":
            if f["size"] > max_pdf_mb * 1024 * 1024:
                degradations.append({"source": rel,
                                     "reason": "pdf_text_extraction_skipped:oversized>%dMB" % max_pdf_mb})
                no_text.append({"path": rel, "reason": "oversized_pdf"})
                continue
            sha = sha256_file(abspath)
            res = extract_pdf_text(abspath, work_text_dir, sha=sha)
            text_by_path[rel] = {"text": res["text"], "sha": sha,
                                 "encoding": "utf-8", "errors": []}
            if res["encrypted"]:
                no_text.append({"path": rel, "reason": "encrypted_pdf"})
                degradations.append({"source": rel, "reason": "encrypted_pdf"})
            elif res["has_text_layer"] is False:
                no_text.append({"path": rel, "reason": "no_text_layer"})
            elif not res["ok"]:
                no_text.append({"path": rel, "reason": res.get("reason", "unknown")})
                degradations.append({"source": rel, "reason": res.get("reason", "unknown")})
        else:
            text_by_path[rel] = {"text": "", "sha": None, "encoding": None, "errors": []}
    return text_by_path, no_text, degradations


def load_decisions(path):
    if not path or not os.path.isfile(path):
        return None, ["decisions_not_found"]
    obj, err = read_json_robust(path)
    if err is not None:
        return None, ["invalid_decisions:%s" % err]
    files = obj.get("files") if isinstance(obj, dict) else None
    if not isinstance(files, dict):
        return None, ["decisions_no_files_dict"]
    return obj, []


def auto_meta(file, text):
    """只抽取显式出现的 DOI/arXiv（以及 BibTeX/RIS 的原文字段），绝不臆测。"""
    meta = {}
    if file["ext"] == ".bib":
        entries = parse_bibtex(text or "")
        if entries:
            fl = entries[0]["fields"]
            if "title" in fl:
                meta["title"] = fl["title"]
            if "author" in fl:
                meta["authors"] = [a.strip() for a in fl["author"].split(" and ")]
            if "year" in fl:
                meta["year"] = extract_year(fl["year"])
            if "journal" in fl:
                meta["journal"] = fl["journal"]
            if "doi" in fl:
                meta["doi"] = find_doi(fl["doi"])
    elif file["ext"] == ".ris":
        entries = parse_ris(text or "")
        if entries:
            fl = entries[0]["fields"]
            if "TI" in fl:
                meta["title"] = fl["TI"][0]
            if "AU" in fl:
                meta["authors"] = list(fl["AU"])
            if "PY" in fl:
                meta["year"] = extract_year(fl["PY"][0])
            if "JO" in fl or "JF" in fl:
                meta["journal"] = (fl.get("JO") or fl.get("JF"))[0]
            if "DO" in fl:
                meta["doi"] = find_doi(fl["DO"][0])
    else:
        doi = find_doi(text or "")
        if doi:
            meta["doi"] = doi
        arx = find_arxiv(text or "")
        if arx:
            meta["arxiv"] = arx
    return meta


def detect_version_role(name, text, meta):
    s = ((name or "") + "\n" + (text or "")[:4000]).lower()
    if re.search(r"\b(supplement|supplementary|supporting information|appendix)\b", s):
        return "supplementary"
    if re.search(r"\b(revised|revision|corrected|updated|v[2-9]\b|version ?[2-9])\b", s):
        return "revised"
    if re.search(r"\b(preprint|pre-print|arxiv|manuscript submitted)\b", s) or (
            meta.get("arxiv") and not (meta.get("journal") or meta.get("doi"))):
        return "preprint"
    if re.search(r"\b(accepted|author.?accepted|postprint|aam)\b", s):
        return "accepted"
    if meta.get("journal") or meta.get("doi"):
        return "published"
    return "unknown"
