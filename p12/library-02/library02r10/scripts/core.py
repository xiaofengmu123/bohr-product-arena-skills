#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — deterministic stdlib engine for sci-library-organizer.

Architecture (explicitly different from a single-pass catalog mutation):

    manifest  ->  facts  ->  plan  ->  apply  ->  report

Each stage writes a validated JSON artifact under /app/work, so every step can be
reviewed and re-run independently. ``plan`` is a *declarative intermediate
representation*: nothing is copied or renamed until ``--apply``. Validation runs
between stages (manifest schema, plan schema, result schema) rather than at the
very end.

Guarantees:
  * only the Python standard library (>=3.8);
  * deterministic: timestamps appear only in ``change_log`` / ``runtime``, so the
    semantic content of two runs over identical inputs agrees byte-for-byte;
  * never mutates ``/input`` — apply does copy-only, with a rollback manifest;
  * every conclusion carries a ``locator`` + verbatim ``quote``.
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
import unicodedata
import zipfile

SCHEMA_VERSION = "2.0.0"
STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

TEXT_CAP = 2 * 1024 * 1024          # bytes read from any single text source
PDF_PAGE_CAP = 100                  # pages inspected by pdftotext
PDF_TEXT_CAP = 500 * 1024           # bytes kept from a PDF text layer
MAX_NAME_CHARS = 96                 # cap on a single path segment
MAX_CLAIMS = 20000

DOC_TYPES = (
    "journal_article", "preprint", "conference_paper", "thesis", "supplement",
    "dataset", "scan", "note", "manuscript", "bibliography", "presentation",
    "other", "unknown",
)

DEFAULT_CONTRACT = {
    "library": {},
    "evidence": {},
    "operations": [],
    "failures": {},
}

CONTRACT_KEYS = (
    "output_contract", "outputContract", "output_schema", "outputSchema",
    "result_contract", "contract", "result_schema",
)


# --------------------------------------------------------------------------- #
# small utilities
# --------------------------------------------------------------------------- #

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_json(path):
    """Tolerant JSON read: utf-8-sig -> utf-8 -> latin-1. Returns None on failure."""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f)
        except (OSError, UnicodeDecodeError):
            continue
        except ValueError:
            return None
    return None


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, path)


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def rel_posix(path):
    return path.replace(os.sep, "/")


def normalize_space(s):
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_title_key(s):
    """Lossy key for title/DOI matching: lowercase alphanumerics only."""
    s = unicodedata.normalize("NFKC", str(s)).lower()
    return re.sub(r"[^0-9a-z]+", "", s) or None


def norm_doi(s):
    if s is None:
        return None
    s = str(s).strip().lower()
    s = re.sub(r"^https?://(dx\.)?doi\.org/", "", s)
    s = re.sub(r"^doi:\s*", "", s)
    return s or None


# --------------------------------------------------------------------------- #
# media / text detection
# --------------------------------------------------------------------------- #

MAGIC = (
    (b"%PDF", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"PK\x03\x04", "application/zip"),
)

TEXT_EXTS = {
    ".bib", ".ris", ".csv", ".tsv", ".json", ".yaml", ".yml", ".md", ".txt",
    ".rst", ".tex", ".tex", ".xml", ".html", ".htm", ".py", ".log", ".cfg",
}

EXT_MEDIA = {
    ".pdf": "application/pdf",
    ".bib": "text/x-bibtex",
    ".ris": "application/x-research-info-systems",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".yaml": "text/yaml",
    ".yml": "text/yaml",
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".rst": "text/x-rst",
    ".tex": "text/x-tex",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".doc": "application/msword",
    ".xls": "application/vnd.ms-excel",
    ".ppt": "application/vnd.ms-powerpoint",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".bmp": "image/bmp",
}


def _looks_text(head):
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def sniff_media(path):
    """Return (media_type, note). Uses magic bytes, then zip internals, then ext."""
    ext = os.path.splitext(path)[1].lower()
    head = b""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return EXT_MEDIA.get(ext, "application/octet-stream"), "unreadable"
    for magic, mtype in MAGIC:
        if head.startswith(magic):
            if mtype == "application/zip":
                try:
                    with zipfile.ZipFile(path) as z:
                        names = " ".join(z.namelist())[:4096].lower()
                    if "word/document.xml" in names:
                        return ("application/vnd.openxmlformats-officedocument"
                                ".wordprocessingml.document", "zip:word")
                    if "ppt/presentation.xml" in names or "ppt/slides/" in names:
                        return ("application/vnd.openxmlformats-officedocument"
                                ".presentationml.presentation", "zip:ppt")
                    if "xl/workbook.xml" in names:
                        return ("application/vnd.openxmlformats-officedocument"
                                ".spreadsheetml.sheet", "zip:xl")
                    return "application/zip", "zip:generic"
                except (OSError, zipfile.BadZipFile):
                    return "application/zip", "zip:unreadable"
            return mtype, "magic:" + mtype
    if _looks_text(head):
        return EXT_MEDIA.get(ext, "text/plain"), "text-sniff"
    return EXT_MEDIA.get(ext, "application/octet-stream"), "ext:" + ext


def read_text_file(path):
    """Return (text, encoding, truncated, error)."""
    size = 0
    try:
        size = os.path.getsize(path)
    except OSError:
        pass
    cap = min(size, TEXT_CAP) if size else TEXT_CAP
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                data = f.read(cap)
            return data, enc, (size > cap), None
        except (OSError, UnicodeDecodeError):
            continue
    return None, None, False, "unreadable_or_undecodable"


# --------------------------------------------------------------------------- #
# pdftotext
# --------------------------------------------------------------------------- #

def find_pdftotext():
    return shutil.which("pdftotext")


def extract_pdf_text(path, pdftotext):
    """Return (text, note). Empty text implies no usable text layer."""
    if not pdftotext:
        return None, "pdftotext_unavailable"
    try:
        proc = subprocess.run(
            [pdftotext, "-enc", "UTF-8", "-l", str(PDF_PAGE_CAP), path, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        if proc.returncode != 0:
            return None, "pdftotext_error:" + (proc.stderr or b"")[:120].decode("utf-8", "replace")
        text = proc.stdout.decode("utf-8", "replace")
        if len(text) > PDF_TEXT_CAP:
            text = text[:PDF_TEXT_CAP]
        return text, "ok" if text.strip() else "empty_text_layer"
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "pdftotext_exception:" + str(exc)[:120]


# --------------------------------------------------------------------------- #
# BibTeX / RIS parsing (tolerant, no external libs)
# --------------------------------------------------------------------------- #

def _balanced_end(text, start):
    """text[start] is '{' or '('; return index of matching close or -1."""
    opench = text[start]
    closech = "}" if opench == "{" else ")"
    depth = 0
    i = start
    n = len(text)
    while i < n:
        c = text[i]
        if c == opench:
            depth += 1
        elif c == closech:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _strip_outer(v):
    v = v.strip()
    if len(v) >= 2 and v[0] in "{\"" and v[-1] in "}\"":
        v = v[1:-1].strip()
    return v


def _split_top_level(s):
    """Split 'a={x,y}, b={z}' on commas at brace depth 0."""
    parts, depth, cur = [], 0, ""
    in_q = False
    for c in s:
        if c == '"':
            in_q = not in_q
        if not in_q:
            if c in "{(":
                depth += 1
            elif c in "})":
                depth = max(0, depth - 1)
        if c == "," and depth == 0 and not in_q:
            parts.append(cur)
            cur = ""
        else:
            cur += c
    if cur.strip():
        parts.append(cur)
    return parts


def parse_bibtex(text):
    """Return list of reference dicts. Tolerant: skips malformed entries."""
    refs = []
    text = re.sub(r"^\s*%.*$", "", text, flags=re.M)
    for m in re.finditer(r"@(\w+)\s*([\(\{])", text):
        etype = m.group(1).lower()
        open_ch = m.group(2)
        close_idx = _balanced_end(text, m.start(2))
        if close_idx < 0:
            continue
        body = text[m.end(2):close_idx]
        # key is up to first comma at depth 0
        key = ""
        rest = body
        comma = -1
        depth = 0
        for i, c in enumerate(body):
            if c in "{(":
                depth += 1
            elif c in "})":
                depth = max(0, depth - 1)
            elif c == "," and depth == 0:
                comma = i
                break
        if comma >= 0:
            key = body[:comma].strip().strip("{}").strip()
            rest = body[comma + 1:]
        fields = {}
        for part in _split_top_level(rest):
            if "=" not in part:
                continue
            name, val = part.split("=", 1)
            fields[name.strip().lower()] = _strip_outer(val)
        if not fields:
            continue
        refs.append({
            "type": etype,
            "key": key or None,
            "title": fields.get("title"),
            "authors": [a.strip() for a in re.split(r"\s+and\s+", fields.get("author", ""), flags=re.I) if a.strip()],
            "year": fields.get("year"),
            "journal": fields.get("journal") or fields.get("booktitle"),
            "doi": fields.get("doi"),
            "arxiv": fields.get("eprint") if fields.get("archiveprefix", "").lower() == "arxiv" else fields.get("arxiv"),
            "pages": fields.get("pages"),
            "volume": fields.get("volume"),
            "keywords": fields.get("keywords"),
        })
    return refs


def parse_ris(text):
    """Return list of reference dicts. Tolerant RIS parser."""
    refs, cur = [], {}
    for raw in text.splitlines():
        line = raw.rstrip("\n")
        if not line.strip():
            continue
        if re.match(r"^[A-Z0-9]{2}\s+-\s+", line):
            tag, val = line[:2], line[6:].strip()
            if tag == "ER" and cur:
                refs.append(_ris_to_ref(cur))
                cur = {}
            else:
                cur.setdefault(tag, []).append(val)
        else:
            # continuation line for last tag
            if cur:
                last = list(cur.keys())[-1] if cur else None
                if last:
                    cur[last][-1] += " " + line.strip()
    if cur:
        refs.append(_ris_to_ref(cur))
    return [r for r in refs if r]


def _ris_to_ref(cur):
    def first(t):
        v = cur.get(t)
        return v[0] if v else None
    ty = (first("TY") or "").lower()
    etype = "misc"
    if ty == "jfull":
        etype = "article"
    elif ty in ("conf", "cpaper"):
        etype = "inproceedings"
    elif ty == "thes":
        etype = "thesis"
    elif ty == "data":
        etype = "dataset"
    return {
        "type": etype,
        "key": first("ID"),
        "title": first("TI"),
        "authors": [a for a in cur.get("AU", []) if a],
        "year": first("PY"),
        "journal": first("JO") or first("JF"),
        "doi": first("DO"),
        "arxiv": None,
        "pages": first("SP"),
        "volume": first("VL"),
        "keywords": [k for k in cur.get("KW", []) if k],
    }


# --------------------------------------------------------------------------- #
# naming
# --------------------------------------------------------------------------- #

_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def sanitize_segment(s, max_chars=MAX_NAME_CHARS):
    s = unicodedata.normalize("NFKC", str(s))
    s = _ILLEGAL.sub("_", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    s = re.sub(r"_+", "_", s)
    if not s:
        s = "unnamed"
    if len(s) > max_chars:
        # keep extension-like tail if present
        ext = os.path.splitext(s)[1]
        if ext and len(ext) <= 10:
            s = s[: max_chars - len(ext)] + ext
        else:
            s = s[:max_chars]
    return s.rstrip(" .")


def first_author_surname(authors):
    if not authors:
        return None
    a = normalize_space(authors[0])
    if not a:
        return None
    if "," in a:
        return a.split(",", 1)[0].strip()
    parts = a.split()
    return parts[-1] if parts else a


def short_title(title, max_chars=60):
    t = normalize_space(title or "")
    if not t:
        return None
    if len(t) <= max_chars:
        return t
    cut = t[:max_chars].rsplit(" ", 1)[0]
    return cut.rstrip(" ,-") if cut else t[:max_chars]


def build_stem(meta, original_stem):
    """author-year-title stem with graceful degradation."""
    surname = first_author_surname(meta.get("authors"))
    year = meta.get("year")
    title = short_title(meta.get("title"))
    year_s = str(year) if year and re.fullmatch(r"(19|20)\d{2}", str(year)) else None
    parts = [p for p in (surname, year_s, title) if p]
    if not parts:
        return sanitize_segment(original_stem)
    return sanitize_segment("-".join(parts))


# --------------------------------------------------------------------------- #
# contract handling
# --------------------------------------------------------------------------- #

def find_contract(case):
    if not isinstance(case, dict):
        return None
    for key in CONTRACT_KEYS:
        if key in case:
            return case[key]
    # shallow scan of dict values for a nested contract
    for val in case.values():
        if isinstance(val, dict):
            for key in CONTRACT_KEYS:
                if key in val:
                    return val[key]
    return None


def normalize_contract(contract):
    if isinstance(contract, dict) and contract:
        return list(contract.keys()), contract
    if isinstance(contract, list) and contract:
        keys = [k if isinstance(k, str) else str(k) for k in contract]
        return keys, {k: None for k in keys}
    return list(DEFAULT_CONTRACT.keys()), DEFAULT_CONTRACT


def deep_placeholder(v):
    if isinstance(v, dict):
        return {k: deep_placeholder(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def build_result(case_id, contract, data):
    keys, cmap = normalize_contract(contract)
    result = {"case_id": case_id}
    for key in keys:
        result[key] = data.get(key, deep_placeholder(cmap.get(key)))
    # completeness backfill regardless of whether the contract lists them
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in ("status", "sources", "uncertainty", "change_log",
                  "pending_human", "errors", "degradations", "runtime"):
        if extra in data:
            result.setdefault(extra, data[extra])
    return result


# --------------------------------------------------------------------------- #
# manifest
# --------------------------------------------------------------------------- #

def build_manifest(input_dir):
    """Enumerate every file/dir with hash, size, permissions, media type."""
    files, dirs = [], []
    if not os.path.isdir(input_dir):
        return {"files": files, "dirs": dirs}
    for root, dnames, fnames in os.walk(input_dir):
        for d in sorted(dnames):
            absd = os.path.join(root, d)
            rel = rel_posix(os.path.relpath(absd, input_dir))
            dirs.append({
                "rel_path": rel,
                "readable": os.access(absd, os.R_OK),
                "writable": os.access(absd, os.W_OK),
            })
        for fn in sorted(fnames):
            absf = os.path.join(root, fn)
            rel = rel_posix(os.path.relpath(absf, input_dir))
            if rel in ("case.json", "task.md"):
                # runtime control files, not material to organize
                continue
            st = None
            try:
                st = os.stat(absf)
            except OSError:
                pass
            media, mnote = sniff_media(absf)
            is_sym = os.path.islink(absf)
            files.append({
                "rel_path": rel,
                "abs_path": absf,
                "sha256": sha256_file(absf),
                "size_bytes": st.st_size if st else None,
                "mtime_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)) if st else None,
                "media_type": media,
                "extension": os.path.splitext(fn)[1].lower(),
                "is_symlink": is_sym,
                "permissions": {
                    "readable": os.access(absf, os.R_OK),
                    "writable": os.access(absf, os.W_OK),
                },
                "media_note": mnote,
            })
    return {"files": files, "dirs": dirs}


def manifest_text(input_dir, rec, work_dir, pdftotext):
    """Attach extracted text (for text-like files) to a manifest record."""
    out = {"has_text_layer": None, "encoding": None, "chars": 0,
           "truncated": False, "error": None, "locator": None, "head": None}
    ext = rec["extension"]
    if ext in TEXT_EXTS:
        data, enc, trunc, err = read_text_file(rec["abs_path"])
        out["has_text_layer"] = data is not None
        out["encoding"] = enc
        out["chars"] = len(data or "")
        out["truncated"] = trunc
        out["error"] = err
        out["head"] = (data or "")[:1000]
        if data and rec.get("sha256"):
            dest = os.path.join(work_dir, "text", rec["sha256"] + ".txt")
            if not os.path.exists(dest):
                try:
                    with open(dest, "w", encoding="utf-8") as f:
                        f.write(data)
                except OSError:
                    pass
        return out
    if rec["media_type"] == "application/pdf":
        text, note = extract_pdf_text(rec["abs_path"], pdftotext)
        out["has_text_layer"] = bool(text and text.strip())
        out["encoding"] = "utf-8" if text else None
        out["chars"] = len(text or "")
        out["error"] = note
        out["head"] = (text or "")[:1000]
        if text and rec.get("sha256"):
            dest = os.path.join(work_dir, "text", rec["sha256"] + ".txt")
            if not os.path.exists(dest):
                try:
                    with open(dest, "w", encoding="utf-8") as f:
                        f.write(text)
                except OSError:
                    pass
        return out
    out["has_text_layer"] = False
    out["error"] = "binary_or_non_text"
    return out


# --------------------------------------------------------------------------- #
# facts loading / validation
# --------------------------------------------------------------------------- #

def load_facts(path):
    if not path or not os.path.isfile(path):
        return {"entries": []}, None
    obj = read_json(path)
    if not isinstance(obj, dict):
        return {"entries": []}, "facts_invalid_json"
    entries = obj.get("entries") or obj.get("files")
    if not isinstance(entries, list):
        return {"entries": []}, "facts_missing_entries"
    return {"entries": entries}, None


def validate_claims(claims, limit=MAX_CLAIMS):
    """Normalize claims; drop any missing locator/quote, return (ok, dropped)."""
    out, dropped = [], 0
    for c in claims if isinstance(claims, list) else []:
        if not isinstance(c, dict):
            dropped += 1
            continue
        loc = str(c.get("locator") or "").strip()
        quote = str(c.get("quote") or "").strip()
        if not loc or not quote:
            dropped += 1
            continue
        out.append({
            "claim_id": c.get("claim_id"),
            "field": c.get("field"),
            "value": c.get("value"),
            "basis": c.get("basis") or "facts_json",
            "locator": loc,
            "quote": quote,
            "method": c.get("method") or "manual",
            "confidence": c.get("confidence") or "low",
            "verified": bool(c.get("verified", False)),
            "note": c.get("note"),
        })
        if len(out) >= limit:
            break
    return out, dropped


# --------------------------------------------------------------------------- #
# plan building
# --------------------------------------------------------------------------- #

def _hint_meta(rec, text_info, text):
    """Weak mechanical metadata derived from filename / first text lines."""
    stem = os.path.splitext(os.path.basename(rec["rel_path"]))[0]
    meta = {}
    m = re.search(r"(19|20)\d{2}", stem)
    if m:
        meta["year"] = m.group(0)
    title_hint = None
    if text and text.strip():
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        if lines:
            title_hint = lines[0][:200]
    return stem, meta, title_hint


def classify_document(rec, facts_entry, text_info):
    ft = (facts_entry or {}).get("document_type")
    if ft in DOC_TYPES:
        return ft
    mt = rec["media_type"]
    ext = rec["extension"]
    if mt == "application/pdf":
        return "pdf"
    if ext in (".bib", ".ris"):
        return "bibliography"
    if ext in (".csv", ".tsv", ".xls", ".xlsx"):
        return "dataset"
    if ext in (".json", ".yaml", ".yml"):
        return "dataset"
    if ext in (".md", ".txt", ".rst", ".log"):
        return "note"
    if ext in (".tex", ".doc", ".docx"):
        return "manuscript"
    if ext in (".ppt", ".pptx") or mt.startswith("application/vnd.openxmlformats-officedocument.presentationml"):
        return "presentation"
    if mt.startswith("image/"):
        return "scan"
    return "other"


def build_plan(manifest, facts_obj, hierarchy_dims, case_id):
    """Produce the declarative operation plan from manifest + facts."""
    facts_by_path = {}
    for e in facts_obj.get("entries", []):
        if isinstance(e, dict) and e.get("rel_path"):
            facts_by_path[rel_posix(str(e["rel_path"]))] = e

    plan_entries, claims, conflicts, pending = [], [], [], []
    hashes = {}
    for rec in manifest["files"]:
        hashes.setdefault(rec["sha256"], []).append(rec["rel_path"])

    seen_hashes = set()
    # first pass: assign ids and metadata
    for idx, rec in enumerate(manifest["files"]):
        fe = facts_by_path.get(rec["rel_path"], {})
        text_info = rec.get("_text", {}) or {}
        text = text_info.get("head")
        stem, hint_meta, title_hint = _hint_meta(rec, text_info, text)

        doc_type = classify_document(rec, fe, text_info)
        meta = {}
        # mechanical hints first (weak)
        if hint_meta:
            meta.update(hint_meta)
        if title_hint and doc_type in ("pdf", "unknown"):
            meta["title_hint"] = title_hint
        # authoritative facts override
        fmeta = fe.get("metadata")
        if isinstance(fmeta, dict):
            for k, v in fmeta.items():
                if v not in (None, "", [], {}):
                    meta[k] = v
        tags = [t for t in (fe.get("tags") or []) if isinstance(t, str)]
        topic = fe.get("topic")
        version = fe.get("version") if isinstance(fe.get("version"), dict) else {}

        # collect claims: mechanical ones plus agent ones
        entry_claims = []
        mech_claims = [
            {"claim_id": None, "field": "sha256", "value": rec["sha256"],
             "basis": "sha256", "locator": rec["rel_path"],
             "quote": "sha256:" + (rec["sha256"] or ""), "method": "hash",
             "confidence": "high", "verified": True},
            {"claim_id": None, "field": "media_type", "value": rec["media_type"],
             "basis": rec["media_note"], "locator": rec["rel_path"],
             "quote": rec["media_type"], "method": "sniff",
             "confidence": "high", "verified": True},
            {"claim_id": None, "field": "size_bytes", "value": rec["size_bytes"],
             "basis": "stat", "locator": rec["rel_path"],
             "quote": "size_bytes=" + str(rec["size_bytes"]), "method": "stat",
             "confidence": "high", "verified": True},
            {"claim_id": None, "field": "permissions", "value": rec["permissions"],
             "basis": "stat", "locator": rec["rel_path"],
             "quote": "readable=" + str(rec["permissions"]["readable"])
                      + ",writable=" + str(rec["permissions"]["writable"]),
             "method": "stat", "confidence": "high", "verified": True},
            {"claim_id": None, "field": "document_type", "value": doc_type,
             "basis": "rule", "locator": rec["rel_path"],
             "quote": "extension=" + rec["extension"] + ",media=" + rec["media_type"],
             "method": "rule", "confidence": "medium", "verified": True},
        ]
        entry_claims.extend(mech_claims)
        if text_info.get("error"):
            entry_claims.append({
                "claim_id": None, "field": "text_extraction", "value": text_info["error"],
                "basis": "text", "locator": rec["rel_path"],
                "quote": text_info["error"], "method": "extract",
                "confidence": "high", "verified": True})
        if hint_meta.get("year"):
            entry_claims.append({
                "claim_id": None, "field": "year", "value": hint_meta["year"],
                "basis": "filename", "locator": rec["rel_path"],
                "quote": "filename year hint: " + str(hint_meta["year"]),
                "method": "regex", "confidence": "low", "verified": False})

        agent_claims, dropped = validate_claims(fe.get("claims", []))
        if dropped:
            pending.append({
                "rel_path": rec["rel_path"], "reason": "facts_claims_dropped",
                "detail": "missing locator or quote"})
        entry_claims.extend(agent_claims)

        # synthesize weak claims for agent metadata fields lacking a claim
        for field in ("title", "authors", "year", "journal", "doi", "arxiv",
                      "venue", "keywords"):
            if field in meta and meta[field] not in (None, "", [], {}):
                has_claim = any(
                    c["field"] == field and c["basis"] != "filename"
                    for c in agent_claims)
                if not has_claim:
                    entry_claims.append({
                        "claim_id": None, "field": field, "value": meta[field],
                        "basis": "facts_json", "locator": rec["rel_path"],
                        "quote": str(meta[field])[:500], "method": "manual",
                        "confidence": "low", "verified": False})
                    pending.append({
                        "rel_path": rec["rel_path"], "field": field,
                        "reason": "metadata_without_verbatim_evidence"})

        plan_entries.append({
            "index": idx,
            "rel_path": rec["rel_path"],
            "sha256": rec["sha256"],
            "size_bytes": rec["size_bytes"],
            "media_type": rec["media_type"],
            "extension": rec["extension"],
            "permissions": rec["permissions"],
            "document_type": doc_type,
            "topic": topic,
            "tags": tags,
            "metadata": meta,
            "has_text_layer": text_info.get("has_text_layer"),
            "text_chars": text_info.get("chars"),
            "text_error": text_info.get("error"),
            "version_role": version.get("role"),
            "version_group_hint": version.get("group_id"),
            "keep": bool(fe.get("keep", True)),
            "claims": entry_claims,
        })

    # assign stable claim ids
    cid = 0
    for e in plan_entries:
        for c in e["claims"]:
            c["claim_id"] = "c%05d" % cid
            cid += 1

    # dedupe by sha256 (first occurrence is primary)
    first_sha = {}
    for e in plan_entries:
        if e["sha256"] and e["sha256"] not in first_sha:
            first_sha[e["sha256"]] = e["rel_path"]
    for e in plan_entries:
        primary = first_sha.get(e["sha256"])
        if primary and primary != e["rel_path"]:
            e["duplicate_of"] = primary
            e["keep"] = False
        else:
            e["duplicate_of"] = None

    # version groups: by DOI / arXiv / title+year
    groups = {}
    for e in plan_entries:
        key = norm_doi(e["metadata"].get("doi")) or norm_doi(e["metadata"].get("arxiv"))
        if not key:
            tk = normalize_title_key(e["metadata"].get("title"))
            yr = e["metadata"].get("year")
            if tk and yr:
                key = "title|" + tk + "|" + str(yr)
        if not key:
            key = "sha256|" + (e["sha256"] or e["rel_path"])
        groups.setdefault(key, []).append(e["rel_path"])

    version_groups = []
    for key, members in groups.items():
        gid = "g%03d" % len(version_groups)
        for rel in members:
            for e in plan_entries:
                if e["rel_path"] == rel:
                    e["version_group"] = gid
        version_groups.append({"group_id": gid, "members": members})

    # hierarchy: target paths
    dims = [d for d in hierarchy_dims if d in ("document_type", "topic", "year", "type")]
    if not dims:
        dims = ["document_type"]
    for e in plan_entries:
        segments = []
        for d in dims:
            if d == "document_type":
                segments.append(sanitize_segment(e["document_type"] or "unknown"))
            elif d == "topic":
                segments.append(sanitize_segment(e["topic"] or "uncategorized"))
            elif d == "year":
                y = e["metadata"].get("year")
                segments.append(str(y) if y and re.fullmatch(r"(19|20)\d{2}", str(y)) else "undated")
            elif d == "type":
                segments.append(sanitize_segment(e["extension"].lstrip(".") or "noext"))
        e["target_dir"] = "/".join(segments)
        stem = build_stem(e["metadata"], os.path.splitext(os.path.basename(e["rel_path"]))[0])
        e["target_name"] = stem + (e["extension"] or "")
        e["target_path"] = e["target_dir"] + "/" + e["target_name"]

    # conflicts: same target name, different content
    by_target = {}
    for e in plan_entries:
        if e["keep"]:
            by_target.setdefault(e["target_path"], []).append(e)
    for tp, lst in by_target.items():
        if len({x["sha256"] for x in lst}) > 1:
            conflicts.append({
                "type": "name_collision",
                "target_path": tp,
                "sources": [x["rel_path"] for x in lst],
                "resolution": "suffix -2/-3 at apply time",
            })

    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "hierarchy_dims": dims,
        "entries": plan_entries,
        "hashes": hashes,
        "version_groups": version_groups,
        "conflicts": conflicts,
        "claims": [c for e in plan_entries for c in e["claims"]],
        "pending": pending,
    }


# --------------------------------------------------------------------------- #
# apply (copy-only, idempotent)
# --------------------------------------------------------------------------- #

def apply_plan(plan, input_dir, library_dir):
    """Copy keep=True entries to library_dir. Returns (operations, rollback)."""
    operations, rollback = [], []
    for e in plan["entries"]:
        if not e["keep"]:
            operations.append({
                "action": "dedup_skip", "rel_path": e["rel_path"],
                "sha256": e["sha256"], "target_path": e["target_path"],
                "duplicate_of": e.get("duplicate_of"),
                "state": "applied", "note": "byte-identical to duplicate_of; not copied again"})
            continue
        src = os.path.join(input_dir, *e["rel_path"].split("/"))
        if not os.path.isfile(src):
            operations.append({
                "action": "skip", "rel_path": e["rel_path"], "sha256": e["sha256"],
                "target_path": e["target_path"], "state": "applied",
                "note": "source missing"})
            continue
        dest = os.path.join(library_dir, *e["target_path"].split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.exists(dest):
            if sha256_file(dest) == e["sha256"]:
                operations.append({
                    "action": "already_present", "rel_path": e["rel_path"],
                    "sha256": e["sha256"], "target_path": e["target_path"],
                    "state": "applied", "note": "identical content"})
                continue
            # name collision with different content -> suffix
            base, ext = os.path.splitext(dest)
            n = 2
            while os.path.exists("%s-%d%s" % (base, n, ext)):
                n += 1
            dest = "%s-%d%s" % (base, n, ext)
            e["target_path"] = rel_posix(os.path.relpath(dest, library_dir))
        try:
            shutil.copy2(src, dest)
            operations.append({
                "action": "copied", "rel_path": e["rel_path"], "sha256": e["sha256"],
                "target_path": e["target_path"], "state": "applied",
                "note": "copy-only; /input untouched"})
            rollback.append({
                "target": rel_posix(os.path.relpath(dest, library_dir)),
                "rel_path": e["rel_path"], "sha256": e["sha256"], "action": "copied"})
        except OSError as exc:
            operations.append({
                "action": "failed", "rel_path": e["rel_path"], "sha256": e["sha256"],
                "target_path": e["target_path"], "state": "applied",
                "note": "copy_error:" + str(exc)[:120]})
    return operations, rollback


# --------------------------------------------------------------------------- #
# report assembly
# --------------------------------------------------------------------------- #

def build_catalog(plan):
    out = []
    for e in plan["entries"]:
        out.append({
            "rel_path": e["rel_path"],
            "sha256": e["sha256"],
            "size_bytes": e["size_bytes"],
            "media_type": e["media_type"],
            "extension": e["extension"],
            "document_type": e["document_type"],
            "topic": e["topic"],
            "tags": e["tags"],
            "metadata": e["metadata"],
            "has_text_layer": e.get("has_text_layer"),
            "text_chars": e.get("text_chars"),
            "text_error": e.get("text_error"),
            "target_path": e["target_path"],
            "target_name": e["target_name"],
            "duplicate_of": e.get("duplicate_of"),
            "version_group": e.get("version_group"),
            "version_role": e.get("version_role"),
            "keep": e.get("keep", True),
            "claims": [c["claim_id"] for c in e["claims"]],
        })
    return out


def build_hierarchy(plan):
    tree = {}
    for e in plan["entries"]:
        if e.get("duplicate_of"):
            continue
        parts = e["target_dir"].split("/") if e["target_dir"] else ["."]
        node = tree
        for p in parts:
            node = node.setdefault(p, {})
        node.setdefault("__files__", []).append(e["rel_path"])
    return tree


def build_uncertainty(plan, manifest, facts_obj):
    total = len(plan["entries"])
    unknown = sum(1 for e in plan["entries"] if e["document_type"] in ("unknown", "pdf"))
    text_by_path = {m["rel_path"]: (m.get("_text") or {}) for m in manifest["files"]}
    no_text = sum(1 for e in plan["entries"]
                  if e["media_type"] == "application/pdf" and
                  not text_by_path.get(e["rel_path"], {}).get("has_text_layer", False))
    missing_title = sum(1 for e in plan["entries"]
                        if not e["metadata"].get("title") and
                        e["document_type"] not in ("bibliography", "dataset", "note"))
    unverified = sum(1 for c in plan["claims"] if not c["verified"])
    return {
        "total_files": total,
        "unclassified_or_generic": unknown,
        "files_without_text_layer": no_text,
        "files_missing_title": missing_title,
        "unverified_claims": unverified,
        "has_source_conflict": bool(plan["conflicts"]),
        "facts_entries": len(facts_obj.get("entries", [])),
    }


def compute_status(plan, manifest, degradations, errors):
    if not manifest["files"]:
        return "insufficient_evidence"
    if errors:
        return "partial"
    if plan["pending"] or plan["conflicts"]:
        return "partial"
    biblio = ("journal_article", "preprint", "conference_paper", "thesis")
    for e in plan["entries"]:
        if e["document_type"] in ("unknown", "pdf"):
            return "partial"
        if e["document_type"] in biblio and not e.get("duplicate_of") \
                and not e["metadata"].get("title"):
            return "partial"
    return "ok"
