#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core implementation for the Nanopublication reading Skill (stdlib only).

Holds every non-CLI routine used by ``main.py``:
scanning, deterministic fingerprinting, evidence indexing (pdftotext preferred,
stdlib fallback), abbreviation-aware sentence splitting, assertion finalisation
with quote verification / hashing / dedup / ordering, and self-check rules.

Design invariants:
  * Only the Python standard library is imported.
  * No wall-clock time, randomness, process id or temp path enters the result;
    change_log uses a deterministic ``seq`` counter.
  * Same input + same Skill version => byte-identical result.json.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import zlib

TOOL_VERSION = "1.0.0"
MAX_FILE = 2 * 1024 * 1024
PDF_EXT = ".pdf"
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib",
}
RESERVED = {
    "case_id", "status", "sources", "uncertainty", "errors",
    "degradations", "pending_human", "change_log", "runtime",
    "assertions", "evidence_map", "answer_summary",
}
CANONICAL_CONTRACT = {
    "assertions": {"type": "array"},
    "evidence_map": {"type": "array"},
    "answer_summary": {"type": "string"},
}
RELATION_VOCAB = {
    "reports", "shows", "measures", "increases", "decreases",
    "correlates", "causes", "compares", "no_association",
    "has_property", "consists_of", "is_instance_of", "uses_method",
    "derives_from", "located_at", "defines", "predicts",
}
SUPPORT_VOCAB = {"supported", "partial", "unsupported", "not_reported", "conflicting"}
EVIDENCE_VOCAB = {"direct", "indirect", "context", "figure", "table"}

ABBREVIATIONS = [
    "e.g", "i.e", "et al", "vs", "etc", "fig", "eq", "eqs", "no", "nos",
    "vol", "pp", "cf", "ref", "refs", "dr", "prof", "mr", "mrs", "ms",
    "al", "sec", "min", "max", "approx", "dept", "univ", "inc", "ltd", "co",
]


def is_abbrev_tail(tail):
    """True when the sentence-terminal text ends with a known abbreviation."""
    t = (tail or "").strip().lower()
    if not t:
        return False
    for ab in ABBREVIATIONS:
        if t.endswith(ab):
            boundary = len(t) == len(ab) or not t[-len(ab) - 1].isalnum()
            if boundary:
                return True
    return False


def norm_text(s):
    """Fold whitespace and strip for stable comparisons (keeps case)."""
    return re.sub(r"\s+", " ", s or "").strip()


def norm_key(s):
    """Lossy normalisation used only for dedup keys."""
    s = (s or "").lower()
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s, flags=re.UNICODE)
    return s


def sha1_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8", "surrogatepass")
    return hashlib.sha256(data).hexdigest()


def _count_files(root):
    if not os.path.isdir(root):
        return 0
    n = 0
    for _dp, _dirs, fns in os.walk(root):
        n += len(fns)
    return n


def file_sha(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def read_bytes_limited(path):
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, "stat_failed"
    if size > MAX_FILE:
        return None, "size_exceeded"
    try:
        with open(path, "rb") as f:
            return f.read(), None
    except OSError:
        return None, "read_failed"


def read_text_any(path):
    """UTF-8-sig tolerant read; returns (text, encoding) or (None, reason)."""
    data, reason = read_bytes_limited(path)
    if data is None:
        return None, reason
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, ValueError):
            continue
    return None, "decode_failed"


def read_json_lenient(path):
    text, reason = read_text_any(path)
    if text is None:
        return None, "read_failed:" + reason
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, "bad_json:" + str(e)


def write_json(path, obj):
    """Deterministic UTF-8 JSON dump (fixed indent, no escaping of CJK)."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def write_jsonl(path, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def deep_find(obj, keys):
    """First (value, key) whose key (case-insensitive) matches ``keys``."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in keys:
                return v, k
        for v in obj.values():
            found = deep_find(v, keys)
            if found[0] is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = deep_find(item, keys)
            if found[0] is not None:
                return found
    return None, None


def find_case_id(case):
    if not isinstance(case, dict):
        return None
    for k in ("case_id", "caseId", "caseid"):
        v = case.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    v = case.get("id")
    if isinstance(v, str) and v.strip():
        return v.strip()
    for k, val in case.items():
        if k.lower() == "case" and isinstance(val, dict):
            cid = find_case_id(val)
            if cid:
                return cid
    return None


def normalize_contract(raw):
    """Return {field: spec_dict}. Unknown shapes fall back to string."""
    fields = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                fields[str(k)] = v
            elif isinstance(v, str):
                fields[str(k)] = {"type": v}
            else:
                fields[str(k)] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[str(name)] = item
    return fields


def default_for(spec):
    spec = spec or {}
    t = str(spec.get("type", "")).lower()
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def find_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract", "output_schema"})
    return normalize_contract(raw) if raw is not None else None


# --------------------------------------------------------------------------- #
# discover
# --------------------------------------------------------------------------- #
def scan_input(root):
    manifest = {
        "root": root, "case_files": [], "task_files": [],
        "materials": [], "warnings": [],
    }
    if not os.path.isdir(root):
        manifest["warnings"].append({"reason": "input_dir_missing"})
        return manifest
    for dirpath, _dirs, filenames in os.walk(root):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            low = fn.lower()
            if low == "case.json":
                manifest["case_files"].append(rel)
                continue
            if low in ("task.md", "task.txt"):
                manifest["task_files"].append(rel)
                continue
            data, reason = read_bytes_limited(full)
            if data is None:
                manifest["warnings"].append({"file": rel, "reason": reason})
                continue
            ext = os.path.splitext(low)[1]
            if low.endswith(PDF_EXT) or ext in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


def compute_run_id(root):
    """Fingerprint over all input files (sorted paths)."""
    entries = []
    if os.path.isdir(root):
        for dirpath, _dirs, filenames in os.walk(root):
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, root).replace("\\", "/")
                digest = file_sha(full) or "missing"
                entries.append((rel, digest))
    entries.sort(key=lambda t: t[0])
    joined = "".join("%s:%s;" % (r, d) for r, d in entries)
    return sha1_hex(joined)[:16]


# --------------------------------------------------------------------------- #
# PDF text extraction (pdftotext preferred; stdlib fallback)
# --------------------------------------------------------------------------- #
def _pdf_fallback_text(data):
    """Minimal stdlib text recovery: inflate streams, harvest BT/ET text."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.DOTALL):
        raw = m.group(1)
        payload = raw.strip()
        for decoder in (lambda b: zlib.decompress(b), lambda b: zlib.decompress(b, -15)):
            try:
                payload = decoder(payload)
                break
            except Exception:
                continue
        try:
            page = payload.decode("latin-1")
        except Exception:
            continue
        if "BT" not in page:
            continue
        chunk = []
        for toper in re.finditer(r"\((?:[^()\\]|\\.)*\)\s*Tj|\[(?:[^\[\]\\]|\\.)*\]\s*TJ", page):
            tok = toper.group(0)
            strings = re.findall(r"\((?:[^()\\]|\\.)*\)", tok)
            for s in strings:
                body = s[1:-1]
                body = body.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
                body = re.sub(r"\\\d{3}", " ", body)
                chunk.append(body)
        if chunk:
            out.append(" ".join(chunk))
    return "\n".join(out)


def extract_pdf(path):
    """Return (pages: list[str] | None, method, note)."""
    exe = shutil.which("pdftotext")
    if exe:
        try:
            proc = subprocess.run(
                [exe, "-layout", path, "-"],
                capture_output=True, timeout=60,
            )
            if proc.returncode == 0:
                text = proc.stdout.decode("utf-8", "replace")
                if not text.strip():
                    return None, "pdftotext", "no_text_layer_or_empty_extraction"
                pages = text.split("\f")
                return pages, "pdftotext", None
        except Exception:
            pass
    data, reason = read_bytes_limited(path)
    if data is None:
        return None, "fallback", reason
    text = _pdf_fallback_text(data)
    if text.strip():
        return [text], "fallback", "pdftotext_unavailable_or_failed; stdlib stream extraction used"
    return None, "fallback", "no_text_layer_or_unsupported_encoding"


# --------------------------------------------------------------------------- #
# index
# --------------------------------------------------------------------------- #
def split_paragraphs(pages):
    """Split PDF page text into non-empty paragraphs (blank-line separated)."""
    paras = []
    for pi, page in enumerate(pages, 1):
        if page is None:
            continue
        blocks = re.split(r"\n\s*\n", page)
        for bi, block in enumerate(blocks, 1):
            text = norm_text(block)
            if text:
                paras.append({"page": pi, "para": bi, "text": text})
    return paras


def build_corpus(root, materials):
    corpus = []
    warnings = []
    n = 0
    for rel in sorted(materials):
        full = os.path.join(root, rel)
        low = rel.lower()
        if low.endswith(PDF_EXT):
            pages, _method, note = extract_pdf(full)
            if pages is None:
                warnings.append({"file": rel, "reason": "extraction_failed",
                                 "note": note or "no text layer"})
                continue
            if note:
                warnings.append({"file": rel, "reason": "degraded", "note": note})
            for par in split_paragraphs(pages):
                n += 1
                corpus.append({
                    "corpus_id": "c%06d" % n,
                    "file": rel,
                    "locator": "%s#p%d.par%d" % (rel, par["page"], par["para"]),
                    "text": par["text"],
                    "page": par["page"],
                    "para": par["para"],
                    "kind": "paragraph",
                })
        else:
            text, enc = read_text_any(full)
            if text is None:
                warnings.append({"file": rel, "reason": enc})
                continue
            for li, line in enumerate(text.splitlines(), 1):
                line = norm_text(line)
                if not line:
                    continue
                n += 1
                corpus.append({
                    "corpus_id": "c%06d" % n,
                    "file": rel,
                    "locator": "%s#L%d" % (rel, li),
                    "text": line,
                    "page": None,
                    "para": li,
                    "kind": "line",
                })
    return corpus, warnings


# --------------------------------------------------------------------------- #
# sentence splitter
# --------------------------------------------------------------------------- #
def split_sentences(text):
    """Deterministic abbreviation-aware sentence splitter."""
    sentences = []
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ".!?。！？；;":
            before = text[start:i]
            if is_abbrev_tail(before):
                i += 1
                continue
            end = i + 1
            sent = norm_text(text[start:end])
            if sent:
                sentences.append(sent)
            start = end
            while start < n and text[start].isspace():
                start += 1
            i = start
            continue
        i += 1
    tail = norm_text(text[start:])
    if tail:
        sentences.append(tail)
    return sentences


# --------------------------------------------------------------------------- #
# extract candidates
# --------------------------------------------------------------------------- #
def build_candidates(corpus):
    rows = []
    for entry in corpus:
        for si, sent in enumerate(split_sentences(entry["text"]), 1):
            rows.append({
                "candidate_id": "n%06d" % (len(rows) + 1),
                "file": entry["file"],
                "locator": entry["locator"],
                "sentence_index": si,
                "text": sent,
                "char_start": None,
                "char_end": None,
            })
    return rows


# --------------------------------------------------------------------------- #
# finalize
# --------------------------------------------------------------------------- #
def load_jsonl(path):
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def verify_quote(quote, corpus_text):
    if not quote:
        return False, "empty_quote"
    q = norm_text(quote)
    t = norm_text(corpus_text)
    if q in t:
        return True, "exact"
    q2 = re.sub(r"[^\w\u4e00-\u9fff]+", "", q, flags=re.UNICODE)
    t2 = re.sub(r"[^\w\u4e00-\u9fff]+", "", t, flags=re.UNICODE)
    if q2 and q2 in t2:
        return True, "lenient"
    return False, "not_found"


def finalize(input_dir, output_dir, work_dir):
    result_path = os.path.join(output_dir, "result.json")
    if not os.path.isfile(result_path):
        return False, "result.json missing; run skeleton first"
    result, err = read_json_lenient(result_path)
    if result is None:
        return False, "result.json unreadable: " + err

    corpus = load_jsonl(os.path.join(work_dir, "evidence_corpus.jsonl"))
    corpus_by_loc = {c["locator"]: c for c in corpus}

    assertions = load_jsonl(os.path.join(work_dir, "assertions.jsonl"))
    answer, _ = read_json_lenient(os.path.join(work_dir, "answer.json"))
    if not isinstance(answer, dict):
        answer = {}
    extra_uncertainty = load_jsonl(os.path.join(work_dir, "uncertainty.jsonl"))
    agent_sources = load_jsonl(os.path.join(work_dir, "sources.jsonl"))

    run_id = compute_run_id(input_dir)

    # --- normalise assertions, verify quotes, dedup -----------------------
    merged = {}
    order = []
    for raw in assertions:
        if not isinstance(raw, dict) or not raw.get("text"):
            continue
        source_id = str(raw.get("source_id") or _derive_source_id(raw.get("locator") or ""))
        locator = str(raw.get("locator") or "")
        quote = str(raw.get("quote") or "")
        c_entry = corpus_by_loc.get(locator)
        verified, _how = verify_quote(quote, c_entry["text"]) if c_entry else (False, "locator_missing")
        relation = str(raw.get("relation") or "reports")
        if relation not in RELATION_VOCAB:
            relation = "reports"
        support = str(raw.get("support_level") or "")
        if support not in SUPPORT_VOCAB:
            support = "supported" if verified else "unsupported"
        ev_type = str(raw.get("evidence_type") or "")
        if ev_type not in EVIDENCE_VOCAB:
            ev_type = "direct" if verified else "indirect"
        conf = str(raw.get("confidence") or "")
        if conf not in ("high", "medium", "low"):
            conf = "medium"
        key = "\x1f".join([
            source_id, norm_key(raw.get("subject")), relation,
            norm_key(raw.get("object")), norm_key(raw.get("scope")),
        ])
        if key in merged:
            prev = merged[key]
            prev.setdefault("merged_from", [])
            prev["merged_from"].append("dup:" + sha1_hex(raw["text"])[:8])
            continue
        a = {
            "text": norm_text(raw["text"]),
            "subject": norm_text(raw.get("subject")) or "",
            "relation": relation,
            "object": norm_text(raw.get("object")) or "",
            "scope": norm_text(raw.get("scope")) or "",
            "source_id": source_id,
            "evidence": {
                "quote": quote,
                "locator": locator,
                "evidence_type": ev_type,
                "quote_verified": verified,
            },
            "support_level": support,
            "confidence": conf,
        }
        if raw.get("notes"):
            a["notes"] = norm_text(raw["notes"])
        merged[key] = a
        order.append(key)

    assertions_out = [merged[k] for k in order]
    for a in assertions_out:
        ident = "\x1f".join([a["source_id"], a["subject"], a["relation"],
                             a["object"], a["scope"], a["text"]])
        a["assertion_id"] = "a" + sha1_hex(ident)[:12]

    # deterministic sort: file order, then locator, then id
    file_rank = {f: i for i, f in enumerate(sorted({c["file"] for c in corpus}))}
    assertions_out.sort(key=lambda a: (
        file_rank.get(a["evidence"]["locator"].split("#")[0], 1 << 30),
        a["evidence"]["locator"],
        a["assertion_id"],
    ))

    # --- evidence_map ------------------------------------------------------
    evidence_map = [{
        "assertion_id": a["assertion_id"],
        "quote": a["evidence"]["quote"],
        "locator": a["evidence"]["locator"],
        "evidence_type": a["evidence"]["evidence_type"],
        "quote_verified": a["evidence"]["quote_verified"],
    } for a in assertions_out]

    # --- sources -----------------------------------------------------------
    by_id = {}
    for c in corpus:
        sid = _derive_source_id(c["file"])
        if sid not in by_id:
            by_id[sid] = {
                "source_id": sid, "file": c["file"],
                "kind": "pdf" if c["file"].lower().endswith(".pdf") else "text",
                "title": None, "authors": [], "year": None,
                "doi": None, "version": None, "derivation": "filename",
            }
    for s in agent_sources:
        if isinstance(s, dict) and s.get("source_id"):
            by_id[str(s["source_id"])] = s
    for a in assertions_out:
        if a["source_id"] not in by_id:
            by_id[a["source_id"]] = {
                "source_id": a["source_id"], "file": None, "kind": "text",
                "title": None, "authors": [], "year": None, "doi": None,
                "version": None, "derivation": "agent",
            }
    sources = sorted(by_id.values(), key=lambda s: s["source_id"])

    # --- uncertainty --------------------------------------------------------
    unc = []
    for a in assertions_out:
        if a["evidence"]["quote_verified"] is False:
            unc.append({"level": "evidence_unverified",
                        "item": a["assertion_id"],
                        "note": "quote not found verbatim in locator %s" % a["evidence"]["locator"]})
        if a["support_level"] in ("unsupported", "not_reported", "conflicting"):
            unc.append({"level": "support_" + a["support_level"],
                        "item": a["assertion_id"], "note": ""})
    for u in extra_uncertainty:
        if isinstance(u, dict):
            unc.append(u)
    seen = set()
    unc_out = []
    for u in unc:
        k = json.dumps(u, ensure_ascii=False, sort_keys=True)
        if k not in seen:
            seen.add(k)
            unc_out.append(u)
    unc_out.sort(key=lambda u: (u.get("level", ""), u.get("item", ""), u.get("note", "")))

    # --- assemble -----------------------------------------------------------
    contract, _ = deep_find(_read_case(input_dir) or {},
                            {"output_contract", "outputcontract", "output_schema"})
    fields = normalize_contract(contract) if contract is not None else dict(CANONICAL_CONTRACT)

    new_result = {"case_id": result.get("case_id") or _derive_case_id(input_dir)}
    for k in sorted(fields):
        if k in RESERVED:
            continue
        new_result[k] = answer.get(k, result.get(k, default_for(fields[k])))
    new_result["assertions"] = assertions_out
    new_result["evidence_map"] = evidence_map
    new_result["answer_summary"] = answer.get(
        "answer_summary", result.get("answer_summary"))
    new_result["status"] = answer.get("status") or _auto_status(assertions_out, fields, new_result)
    if new_result["status"] not in ("ok", "partial", "insufficient_evidence", "input_error"):
        new_result["status"] = "partial"
    new_result["sources"] = sources
    new_result["uncertainty"] = unc_out
    new_result["errors"] = list(result.get("errors") or [])
    new_result["degradations"] = list(result.get("degradations") or [])
    new_result["pending_human"] = list(result.get("pending_human") or [])
    log = list(result.get("change_log") or [])
    log.append({"seq": len(log), "step": "finalize", "action": "assembled",
                "note": "%d assertions, %d sources, %d uncertainty items" % (
                    len(assertions_out), len(sources), len(unc_out))})
    new_result["change_log"] = log
    new_result["runtime"] = {
        "run_id": run_id, "tool_version": TOOL_VERSION,
        "input_file_count": _count_files(input_dir),
    }

    write_json(result_path, new_result)
    return True, "ok"


def _read_case(input_dir):
    path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(path):
        for dp, _d, fns in os.walk(input_dir):
            for fn in fns:
                if fn.lower() == "case.json":
                    path = os.path.join(dp, fn)
                    break
    obj, err = read_json_lenient(path)
    return obj if err is None else None


def _derive_case_id(input_dir):
    case = _read_case(input_dir)
    cid = find_case_id(case) if case else None
    return cid or "case-" + compute_run_id(input_dir)[:12]


def _derive_source_id(locator):
    file = locator.split("#")[0] if locator else "unknown"
    return "s" + sha1_hex(norm_key(file))[:10]


def _auto_status(assertions, fields, result):
    if not assertions:
        return "partial"
    for k in sorted(fields):
        if k in RESERVED:
            continue
        v = result.get(k)
        if v is None or v == [] or v == {}:
            return "partial"
    return "ok"


# --------------------------------------------------------------------------- #
# skeleton
# --------------------------------------------------------------------------- #
def build_skeleton(case_id, contract, run_id):
    result = {"case_id": case_id, "status": "partial"}
    for k, spec in contract.items():
        if k in RESERVED:
            continue
        result[k] = default_for(spec)
    result["assertions"] = []
    result["evidence_map"] = []
    result["answer_summary"] = None
    result["sources"] = []
    result["uncertainty"] = []
    result["errors"] = []
    result["degradations"] = []
    result["pending_human"] = []
    result["change_log"] = [{
        "seq": 0, "step": "skeleton", "action": "partial_skeleton_written",
        "note": "合法骨架先落盘；后续只做增量改进",
    }]
    result["runtime"] = {"run_id": run_id, "tool_version": TOOL_VERSION,
                         "input_file_count": 0}
    return result


# --------------------------------------------------------------------------- #
# validate
# --------------------------------------------------------------------------- #
def validate(input_dir, output_dir, work_dir=None):
    issues = []
    result, err = read_json_lenient(os.path.join(output_dir, "result.json"))
    if result is None:
        return [{"severity": "error", "check": "json_parse", "detail": err}]
    if not isinstance(result, dict):
        return [{"severity": "error", "check": "json_parse", "detail": "not an object"}]
    if not result.get("case_id"):
        issues.append({"severity": "error", "check": "case_id", "detail": "missing"})
    if result.get("status") not in ("ok", "partial", "insufficient_evidence", "input_error"):
        issues.append({"severity": "error", "check": "status", "detail": "invalid status"})

    case = _read_case(input_dir)
    contract_raw, _ = deep_find(case or {},
                                {"output_contract", "outputcontract", "output_schema"})
    fields = normalize_contract(contract_raw) if contract_raw is not None else dict(CANONICAL_CONTRACT)
    for k in sorted(fields):
        if k not in RESERVED and k not in result:
            issues.append({"severity": "warning", "check": "contract_field",
                           "detail": "missing field: %s" % k})

    corpus = {}
    if work_dir:
        cp = os.path.join(work_dir, "evidence_corpus.jsonl")
    else:
        cp = os.path.join(output_dir, "..", "work", "evidence_corpus.jsonl")
    if not os.path.isfile(cp):
        cp = os.path.join(output_dir, "evidence_corpus.jsonl")
    for row in load_jsonl(cp):
        corpus[row.get("locator", "")] = row

    source_ids = {s.get("source_id") for s in result.get("sources") or []}
    for a in result.get("assertions") or []:
        aid = a.get("assertion_id", "<none>")
        for req in ("text", "subject", "relation", "object"):
            if not a.get(req):
                issues.append({"severity": "error", "check": "assertion_field",
                               "detail": "%s missing %s" % (aid, req)})
        ev = a.get("evidence") or {}
        if not ev.get("quote"):
            issues.append({"severity": "error", "check": "evidence_quote",
                           "detail": "%s missing quote" % aid})
        loc = ev.get("locator", "")
        if not loc:
            issues.append({"severity": "error", "check": "evidence_locator",
                           "detail": "%s missing locator" % aid})
        elif corpus and loc not in corpus:
            issues.append({"severity": "warning", "check": "locator_exists",
                           "detail": "%s locator not in corpus: %s" % (aid, loc)})
        if a.get("relation") not in RELATION_VOCAB:
            issues.append({"severity": "warning", "check": "relation_vocab",
                           "detail": "%s relation out of vocab" % aid})
        if a.get("support_level") not in SUPPORT_VOCAB:
            issues.append({"severity": "warning", "check": "support_vocab",
                           "detail": "%s support_level invalid" % aid})
        if a.get("source_id") not in source_ids:
            issues.append({"severity": "warning", "check": "source_link",
                           "detail": "%s source_id missing from sources" % aid})
    if not issues:
        issues.append({"severity": "ok", "check": "all", "detail": "passed"})
    return issues
