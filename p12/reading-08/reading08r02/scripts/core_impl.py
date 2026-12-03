#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py：Nanopub 抽取的共享纯函数与 I/O 助手（仅标准库）。

从 main.py 拆出，使 main.py 保持 <30KB 的命令层。所有函数无副作用（除显式写盘），
排序与哈希固定，保证重复运行结果一致。
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone

MAX_FILE = 2 * 1024 * 1024          # 单文件 2MB 上限，超限跳过并记录
MAX_CHUNK = 4000                    # 单条证据片段字符上限，超限再切句
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib",
}
PDF_EXT = ".pdf"

# 契约缺省回退：题目要求的 Nanopublication 标准结构
CANONICAL_CONTRACT = {
    "assertions": {"type": "array", "items": {"type": "object"},
                   "description": "原子断言列表"},
    "evidence_map": {"type": "array", "items": {"type": "object"},
                     "description": "断言到证据的映射（若不并入 assertions）"},
    "answer_summary": {"type": "string", "description": "人类可读结论摘要"},
}

# 顶层元字段，回填契约字段时跳过，避免同名覆盖
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "change_log",
    "errors", "degradations", "pending_human", "runtime",
}

STATUSES = {"ok", "partial", "insufficient_evidence", "input_error"}
RELATION_TYPES = {"causal", "correlation", "comparison", "definition",
                  "quantitative", "qualitative", "attribution", "other"}
SUPPORT_LEVELS = {"fully_supported", "partially_supported", "indirect",
                  "unsupported", "not_reported", "source_conflict"}
EVIDENCE_TYPES = {"direct_quote", "paraphrase", "figure", "table",
                  "equation", "cross_reference", "inference"}
MODALITIES = {"fact", "hypothesis", "recommendation", "unknown"}
POLARITIES = {"positive", "negative", "unknown"}

PHASE_PLAN = [
    {"phase": "startup", "window": "T+0-60s", "requests": 4,
     "deliverable": "result.json(partial) + budget.json + phase_log.jsonl"},
    {"phase": "index", "window": "T+60-150s", "requests": 2,
     "deliverable": "evidence_corpus.jsonl + index_summary.json"},
    {"phase": "extract", "window": "T+150-600s", "requests": 40,
     "deliverable": "分批 merge 进 result.json 的断言"},
    {"phase": "qc", "window": "T+600-840s", "requests": 12,
     "deliverable": "validate 通过 + report.md"},
    {"phase": "seal", "window": "T+840-900s", "requests": 6,
     "deliverable": "最终 result.json"},
]


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 容错读取；返回 (text, encoding) 或 (None, reason)。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_exceeded"
    except OSError:
        return None, "stat_failed"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError:
            return None, "read_failed"
    return None, "decode_failed"


def read_json(path):
    text, reason = read_text(path)
    if text is None:
        return None, "read_failed:" + reason
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, "bad_json:" + str(e)


def atomic_write_text(path, text):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path, obj):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def deep_find(obj, keys):
    """递归查找 dict/list 中首个匹配键（大小写不敏感）。"""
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
    if isinstance(case, dict):
        for k in ("case_id", "caseId", "caseid"):
            if isinstance(case.get(k), str) and case[k]:
                return case[k]
        for k, v in case.items():
            if k.lower() == "case" and isinstance(v, dict):
                cid = find_case_id(v)
                if cid:
                    return cid
        cid = case.get("id")
        if isinstance(cid, str) and cid:
            return cid
    return None


def find_output_contract(case):
    raw, _ = deep_find(case, {"output_contract", "outputcontract"})
    return raw


def normalize_contract(raw):
    """规范化为 {field: {type: ...}}。"""
    fields = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                fields[k] = v
            elif isinstance(v, str):
                fields[k] = {"type": v}
            else:
                fields[k] = {"type": "string"}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[name] = item
    return fields


def default_for(spec):
    spec = spec or {}
    t = str(spec.get("type", "")).lower()
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def build_skeleton(case_id, contract, started_at):
    result = {"case_id": case_id, "status": "partial"}
    for k, spec in contract.items():
        if k in RESERVED_KEYS:
            continue
        result[k] = default_for(spec)
    if "assertions" not in result:
        result["assertions"] = []
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["errors"] = []
    result["degradations"] = []
    result["runtime"] = {
        "started_at": started_at,
        "budget_seconds": 900,
        "model_request_budget": 64,
        "max_tokens_per_response": 16384,
    }
    result["change_log"] = [{
        "ts": started_at, "step": "skeleton", "action": "partial_skeleton_written",
        "note": "早落盘闸门：合法 partial 结果已写盘，之后只做增量改进",
    }]
    return result


def scan_input(root):
    manifest = {"root": root, "case_files": [], "task_files": [],
                "materials": [], "warnings": []}
    if not os.path.isdir(root):
        manifest["warnings"].append({"reason": "input_dir_missing"})
        return manifest
    for dirpath, _dirnames, filenames in os.walk(root):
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
            try:
                if os.path.getsize(full) > MAX_FILE:
                    manifest["warnings"].append(
                        {"file": rel, "reason": "size_exceeded"})
                    continue
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
                continue
            if low.endswith(PDF_EXT) or os.path.splitext(low)[1] in TEXT_EXTS:
                manifest["materials"].append(rel)
    return manifest


def load_manifest(work):
    path = os.path.join(work, "input_manifest.json")
    if os.path.isfile(path):
        obj, err = read_json(path)
        if obj is not None and isinstance(obj, dict):
            return obj, err
    return None, None


def ensure_dirs(input_dir, output_dir, work_dir):
    for d in (output_dir, work_dir):
        os.makedirs(d, exist_ok=True)
    return input_dir


def read_case(manifest):
    errs = []
    for rel in (manifest or {}).get("case_files", []):
        full = os.path.join((manifest or {}).get("root", "/input"), rel)
        case, err = read_json(full)
        if case is not None:
            return case, None
        errs.append({"file": rel, "reason": err})
    return None, errs


def split_sentences(text):
    parts = re.split(r"(?<=[.!?。！？；;])\s+(?=[A-Z0-9\u4e00-\u9fff])", text)
    return [p.strip() for p in parts if p.strip()]


def chunk_text(text, rel, page=None):
    """按空行切段，超长再切句；返回 chunk dict 列表。"""
    chunks = []
    paras = re.split(r"\n\s*\n", text or "")
    for i, p in enumerate(paras, 1):
        p = (p or "").strip()
        if not p:
            continue
        pieces = [p] if len(p) <= MAX_CHUNK else split_sentences(p)
        for j, piece in enumerate(pieces, 1):
            if not piece:
                continue
            loc = "%s#p%d.par%d" % (rel, page or 1, i) if page is not None \
                else "%s#par%d" % (rel, i)
            chunks.append({
                "locator": loc, "file": rel, "page": page, "para": i,
                "part": j, "kind": "paragraph", "text": piece,
            })
    return chunks


def run_pdftotext(pdf_path, work):
    tmp = os.path.join(work, "_pdftotext_tmp.txt")
    try:
        r = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", pdf_path, tmp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        if r.returncode != 0 or not os.path.isfile(tmp):
            return None, "pdftotext_failed"
        text, _ = read_text(tmp, max_bytes=MAX_FILE * 4)
        if text is None:
            return None, "pdftotext_read_failed"
        return text, None
    except (OSError, subprocess.SubprocessError):
        return None, "pdftotext_unavailable"
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def index_pdf(full, rel, work):
    text, reason = run_pdftotext(full, work)
    if text is None:
        return [], {"file": rel, "reason": reason,
                    "action": "use_platform_pdf_text_tool_then_reindex"}
    chunks = []
    pages = re.split(r"\f+", text)
    for pi, page_text in enumerate(pages, 1):
        if not (page_text or "").strip():
            continue
        chunks.extend(chunk_text(page_text, rel, page=pi))
    return chunks, None


def load_corpus_index(work):
    path = os.path.join(work, "evidence_corpus.jsonl")
    idx = {}
    if not os.path.isfile(path):
        return idx
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                c = json.loads(line)
            except json.JSONDecodeError:
                continue
            idx[c.get("locator")] = c
    return idx


def norm_ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _norm_offset_map(text):
    out = []
    i, n = 0, len(text)
    while i < n and text[i].isspace():
        i += 1
    while i < n:
        if text[i].isspace():
            out.append(i)
            while i < n and text[i].isspace():
                i += 1
        else:
            out.append(i)
            i += 1
    return out


def locate_quote(text, quote):
    """在原文中定位逐字 quote；返回 ((start,end), mode) 或 (None, reason)。"""
    q = quote or ""
    if q.strip():
        idx = text.find(q)
        if idx >= 0:
            return (idx, idx + len(q)), "verbatim"
    qn = norm_ws(q)
    if not qn:
        return None, "empty_quote"
    tn = norm_ws(text)
    nidx = tn.find(qn)
    if nidx < 0:
        return None, "not_found"
    m = _norm_offset_map(text)
    if nidx >= len(m):
        return None, "not_found"
    start = m[nidx]
    end_k = nidx + len(qn)
    end = m[end_k] if end_k < len(m) else len(text)
    return (start, end), "normalized"


def content_key(a):
    parts = [
        norm_ws(a.get("text", "")),
        norm_ws(a.get("subject", "")),
        norm_ws(a.get("relation_type", "")),
        norm_ws(a.get("object", "")),
    ]
    return "|".join(parts)


def make_assertion_id(a):
    h = hashlib.sha1(content_key(a).encode("utf-8")).hexdigest()[:8]
    return "A-" + h


def validate_assertion(a):
    issues = []
    if not isinstance(a, dict):
        return ["not_object"]
    if not str(a.get("text", "")).strip():
        issues.append("missing_text")
    if a.get("relation_type") not in RELATION_TYPES:
        issues.append("bad_relation_type")
    if a.get("support_level") not in SUPPORT_LEVELS:
        issues.append("bad_support_level")
    ev = a.get("evidence")
    if isinstance(ev, dict):
        if ev.get("evidence_type") not in EVIDENCE_TYPES:
            issues.append("bad_evidence_type")
        if not str(ev.get("locator", "")).strip():
            issues.append("missing_evidence_locator")
        if not str(ev.get("quote", "")).strip():
            issues.append("missing_evidence_quote")
    else:
        issues.append("missing_evidence")
    if a.get("modality", "fact") not in MODALITIES:
        issues.append("bad_modality")
    if a.get("polarity", "unknown") not in POLARITIES:
        issues.append("bad_polarity")
    return issues


def verify_assertion(a, corpus):
    """核验 quote 是否逐字落在 locator 所指片段；回填 verified/span。"""
    ev = a.setdefault("evidence", {})
    loc = ev.get("locator", "")
    quote = ev.get("quote", "")
    chunk = corpus.get(loc)
    span, mode = None, "missing_locator"
    if chunk is not None:
        span, mode = locate_quote(chunk.get("text", ""), quote)
    elif quote:
        for l, c in corpus.items():
            s, m = locate_quote(c.get("text", ""), quote)
            if s is not None:
                span, mode = s, m
                ev["locator"] = l
                ev["locator_resolved_by_scan"] = True
                break
    if span is not None:
        ev["verified"] = True
        ev["span"] = [span[0], span[1]]
        ev["match_mode"] = mode
    else:
        ev["verified"] = False
        ev["span"] = None
        ev["match_mode"] = mode
    return ev


def merge_sources(existing, incoming):
    seen = {}
    for s in existing:
        key = s.get("source_id") or (norm_ws(s.get("title", "")) + "|"
                                     + str(s.get("year", "")))
        seen.setdefault(key, s)
    for s in incoming or []:
        if not isinstance(s, dict):
            continue
        key = s.get("source_id") or (norm_ws(s.get("title", "")) + "|"
                                     + str(s.get("year", "")))
        if key and key not in seen:
            seen[key] = s
    return list(seen.values())


def compute_status(result, manifest):
    n = len(result.get("assertions") or [])
    if not n:
        mats = (manifest or {}).get("materials", []) if manifest else []
        if not mats and not (manifest or {}).get("case_files", []):
            return "insufficient_evidence"
        return "partial"
    bad = 0
    for a in result.get("assertions", []):
        if not isinstance(a, dict):
            continue
        if a.get("support_level") in ("unsupported", "not_reported",
                                      "source_conflict"):
            bad += 1
        if not a.get("evidence", {}).get("verified"):
            bad += 1
    return "ok" if bad == 0 else "partial"


def build_report(result, status):
    a = result.get("assertions") or []
    verified = sum(1 for x in a if isinstance(x, dict)
                   and x.get("evidence", {}).get("verified"))
    unverified = sum(1 for x in a if isinstance(x, dict)
                     and not x.get("evidence", {}).get("verified"))
    lines = ["# Nanopub 抽取报告", "",
             "- case_id: `%s`" % result.get("case_id"),
             "- status: `%s`" % status,
             "- 断言数: %d；证据逐字核验通过 %d；未通过 %d"
             % (len(a), verified, unverified), "",
             "## 结论摘要", "",
             str(result.get("answer_summary") or "（未填写）"), "",
             "## 证据强度", "",
             "| assertion_id | support_level | evidence_type | verified | locator |",
             "|---|---|---|---|---|"]
    for x in a:
        if not isinstance(x, dict):
            continue
        ev = x.get("evidence") or {}
        lines.append("| %s | %s | %s | %s | %s |" % (
            x.get("assertion_id", ""), x.get("support_level", ""),
            ev.get("evidence_type", ""), "是" if ev.get("verified") else "否",
            ev.get("locator", "")))
    lines += ["", "## 缺口与待办", ""]
    pend = result.get("pending_human") or []
    if not pend:
        lines.append("- （无）")
    for p in pend:
        if isinstance(p, dict):
            lines.append("- %s：%s" % (p.get("item", ""), p.get("note", "")))
        else:
            lines.append("- %s" % p)
    lines += ["", "## 降级与错误", ""]
    items = (result.get("degradations") or []) + (result.get("errors") or [])
    if not items:
        lines.append("- （无）")
    for d in items:
        lines.append("- %s" % (json.dumps(d, ensure_ascii=False)
                               if isinstance(d, dict) else str(d)))
    lines.append("")
    return "\n".join(lines)


def append_phase_log(work, ts, phase, action, note):
    path = os.path.join(work, "phase_log.jsonl")
    os.makedirs(work, exist_ok=True)
    line = json.dumps({"ts": ts, "phase": phase, "action": action,
                       "note": note}, ensure_ascii=False) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)
