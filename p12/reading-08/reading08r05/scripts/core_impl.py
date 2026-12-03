#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py —— Nanopublication Skill 共享实现（仅依赖标准库）。

职责：输入发现、契约规范化、确定性骨架、证据语料索引、草稿合并、
逐字引文校验、结果校验与原子写盘。所有函数不依赖运行时模型，可独立
测试；CLI 入口在 main.py，自检入口在 selftest.py。

设计要点（相对既有做法的明确取舍）：
  1. 契约驱动：深解析 output_contract 的任意形态（dict / list / 嵌套
     properties / items / default / enum / required），按类型回填默认值，
     且 merge 阶段按字段语义自动把真实断言/证据/来源映射进契约字段。
  2. 逐字引文校验：validate 对每条 evidence.quote 做“原文子串/省略号
     分段”校验，凡无法在 locator 处找到原文即标 quote_unverified，并
     降 confidence，而不是静默通过。
  3. 全程确定性：无随机、无网络、JSON 键序稳定、断言 ID 由内容哈希生成，
     重复运行除 change_log 时间戳外内容一致。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

MAX_FILE = 2 * 1024 * 1024
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".tex", ".xml",
    ".html", ".htm", ".yaml", ".yml", ".rst", ".bib",
}
PDF_EXT = ".pdf"

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")
RELATION_VOCAB = {
    "asserts", "claims", "observes", "reports", "compares", "correlates",
    "causes", "inhibits", "increases", "decreases", "expresses", "binds",
    "regulates", "localizes", "quantifies", "improves", "predicts",
    "derives", "refutes", "hypothesizes", "concludes", "other",
}
SUPPORT_LEVELS = ("direct", "indirect", "unsupported", "not_reported", "conflict")
EVIDENCE_TYPES = ("quote", "table", "figure", "formula", "supplement", "method")
CONFIDENCE_VALUES = ("high", "medium", "low", "unverifiable")
POLARITY_VALUES = ("positive", "negative", "neutral")

# 契约缺省回退：题目要求的 Nanopublication 标准结构（当 case.json 未给
# output_contract 时使用）。真正的标准断言块始终写入 top-level 的
# nanopublication 键，二者不冲突。
CANONICAL_CONTRACT = {
    "assertions": {"type": "array", "items": {"type": "object"},
                   "description": "原子断言列表"},
    "evidence_map": {"type": "array",
                     "description": "断言到证据的映射（如不并入 assertions）"},
    "answer_summary": {"type": "string", "description": "人类可读摘要"},
}

# top-level 信封键：由本 Skill 负责维护（契约同名字段以契约为准，缺省补上）。
ENVELOPE_DEFAULTS = {
    "sources": [],
    "uncertainty": [],
    "errors": [],
    "degradations": [],
    "pending_human": [],
    "runtime": {},
}


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha8(text):
    if text is None:
        text = ""
    return hashlib.sha256(str(text).encode("utf-8", "replace")).hexdigest()[:10]


# --------------------------------------------------------------------------
# 文件读取与 JSON
# --------------------------------------------------------------------------
def read_text(path, max_bytes=MAX_FILE):
    """UTF-8-sig 容错读取；超限返回 (None, reason)。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "size_exceeded"
    except OSError:
        return None, "stat_failed"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except UnicodeDecodeError:
            continue
        except (ValueError, OSError):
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


def safe_write_json(path, obj):
    """原子写盘：同目录临时文件 + os.replace。"""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = _mkstemp(parent, ".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        return None
    except OSError as e:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.remove(tmp)
        except OSError:
            pass
        return "write_failed:" + str(e)


def _mkstemp(parent, suffix):
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=suffix, dir=parent)
    return fd, tmp


# --------------------------------------------------------------------------
# 契约发现与规范化
# --------------------------------------------------------------------------
def deep_find(obj, keys):
    """递归查找 dict/list 中首个匹配键（大小写不敏感）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in keys:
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
    raw, key = deep_find(case, {"output_contract", "outputcontract",
                                "output_schema", "outputschema"})
    if raw is not None:
        return raw
    # 次选：形如 {"output": {...}} 或 {"contract": {...}} 的映射
    if isinstance(case, dict):
        for cand in ("output", "contract", "outputs", "result_schema"):
            if isinstance(case.get(cand), dict):
                inner = case[cand]
                if _looks_like_contract(inner):
                    return inner
    return None


def _looks_like_contract(obj):
    if not isinstance(obj, dict):
        return False
    # 有 properties/type 的 JSON-schema 风格，或有字段名→类型
    if "properties" in obj or "type" in obj:
        return True
    if obj and all(isinstance(v, (dict, str, list)) for v in obj.values()):
        return True
    return False


def normalize_contract(raw):
    """规范化为 {field: {type: ...}}，保留字段出现顺序。"""
    fields = {}
    if isinstance(raw, dict):
        if isinstance(raw.get("properties"), dict) and not _field_map(raw):
            raw = raw["properties"]
        for k, v in raw.items():
            if not isinstance(k, str):
                continue
            fields[k] = _spec_from(v)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields[item] = {"type": "string"}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if name:
                    fields[name] = _spec_from(item)
    return fields


def _field_map(obj):
    """判断 dict 是否把键名当字段名（而不是 JSON-schema 的 type/properties）。"""
    if not isinstance(obj, dict) or not obj:
        return False
    schema_keys = {"type", "properties", "items", "required", "default", "enum"}
    return not (set(obj.keys()) & schema_keys)


def _spec_from(v):
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        return {"type": v}
    return {"type": "string"}


def typed_default(spec):
    """按 schema 生成类型正确的缺省值，尊重 default/enum/items/properties。"""
    spec = spec or {}
    if isinstance(spec, str):
        spec = {"type": spec}
    if "default" in spec:
        try:
            return json.loads(json.dumps(spec["default"]))
        except (TypeError, ValueError):
            return spec["default"]
    if "enum" in spec and isinstance(spec["enum"], list) and spec["enum"]:
        return spec["enum"][0]
    t = str(spec.get("type", "")).lower()
    if t in ("array", "list") or "items" in spec:
        return []
    if t in ("object", "dict", "map"):
        props = spec.get("properties")
        if isinstance(props, dict):
            out = {}
            for pk, pv in props.items():
                out[pk] = typed_default(pv)
            return out
        return {}
    if t in ("number", "integer", "float", "int"):
        return None
    if t in ("boolean", "bool"):
        return None
    return None


# --------------------------------------------------------------------------
# 骨架
# --------------------------------------------------------------------------
def build_skeleton(case_id, contract):
    result = {"case_id": case_id, "status": "partial"}
    for k, spec in contract.items():
        if k in ("case_id", "status"):
            # 信封键由本 Skill 控制，契约同名字段不覆盖
            continue
        result[k] = typed_default(spec)
    for k, v in ENVELOPE_DEFAULTS.items():
        result.setdefault(k, json.loads(json.dumps(v)))
    result.setdefault("nanopublication", canonical_block())
    result["runtime"] = {
        "skill": "nanopublication-extractor",
        "generated_at": utcnow(),
        "python": sys.version.split()[0],
    }
    result.setdefault("change_log", [])
    result["change_log"].append({
        "ts": utcnow(),
        "step": "skeleton",
        "action": "partial_skeleton_written",
        "note": "先落盘的合法骨架；分析完成后 merge 回填并改 status",
    })
    return result


def canonical_block():
    return {
        "assertions": [],
        "evidence_map": [],
        "answer_summary": "",
        "sources": [],
        "uncertainty": [],
        "change_log": [],
    }


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------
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
            if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp",
                             ".svg", ".pdf")):
                manifest["materials"].append(rel)
                continue
            ext = os.path.splitext(low)[1].lower()
            if ext in TEXT_EXTS:
                manifest["materials"].append(rel)
                continue
            try:
                if os.path.getsize(full) > MAX_FILE:
                    manifest["warnings"].append(
                        {"file": rel, "reason": "size_exceeded"})
                else:
                    manifest["warnings"].append(
                        {"file": rel, "reason": "unrecognized"})
            except OSError:
                manifest["warnings"].append({"file": rel, "reason": "stat_failed"})
    return manifest


def load_manifest(work):
    path = os.path.join(work, "input_manifest.json")
    if os.path.isfile(path):
        obj, err = read_json(path)
        if obj is not None:
            return obj, None
        return None, err
    return None, "manifest_missing"


def write_manifest(work, manifest):
    return safe_write_json(os.path.join(work, "input_manifest.json"), manifest)


# --------------------------------------------------------------------------
# 证据语料索引
# --------------------------------------------------------------------------
def _split_paragraphs(text):
    """按空行切段；若无空行则按行切，返回非空段列表。"""
    blocks = re.split(r"\n\s*\n", text)
    blocks = [b.strip() for b in blocks if b.strip()]
    if not blocks:
        blocks = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return blocks


def index_material(root, work, manifest):
    corpus = []
    summaries = []
    warnings = []
    for rel in manifest.get("materials", []):
        full = os.path.join(root, rel)
        try:
            if os.path.getsize(full) > MAX_FILE:
                warnings.append({"file": rel, "reason": "size_exceeded"})
                continue
        except OSError:
            warnings.append({"file": rel, "reason": "stat_failed"})
            continue
        ext = os.path.splitext(rel)[1].lower()
        if ext == PDF_EXT:
            entries, warn = _index_pdf(full, rel)
        else:
            entries, warn = _index_text(full, rel)
        corpus.extend(entries)
        warnings.extend(warn)
        for e in entries:
            summaries.append({
                "locator": e["locator"],
                "file": e["file"],
                "page": e.get("page"),
                "paragraph": e.get("paragraph"),
                "chars": len(e.get("text", "")),
                "kind": e.get("kind", "paragraph"),
                "flag": e.get("flag"),
            })
    safe_write_json(os.path.join(work, "evidence_corpus.jsonl"), None)  # 占位失败无害
    _write_jsonl(os.path.join(work, "evidence_corpus.jsonl"), corpus)
    safe_write_json(os.path.join(work, "corpus_summary.json"),
                    {"items": summaries, "warnings": warnings})
    return corpus, warnings


def _write_jsonl(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _index_pdf(full, rel):
    pdftotext = _which_pdftotext()
    if not pdftotext:
        return [_fail_entry(rel, "pdf_tool_missing")], [
            {"file": rel, "reason": "pdf_tool_missing"}]
    try:
        proc = subprocess.run(
            [pdftotext, "-layout", "-enc", "UTF-8", full, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return [_fail_entry(rel, "pdf_tool_failed")], [
            {"file": rel, "reason": "pdf_tool_failed", "detail": str(e)}]
    text = proc.stdout.decode("utf-8", "replace")
    if len(text.strip()) < 40:
        flag = "scanned_or_no_text_layer"
        return [_fail_entry(rel, flag)], [
            {"file": rel, "reason": flag,
             "detail": "提取文本不足 40 字符，疑似扫描版或无文本层，建议 OCR"}]
    pages = re.split(r"\f", text)
    entries = []
    offset = 0
    for pi, page_text in enumerate(pages, start=1):
        paras = _split_paragraphs(page_text)
        if not paras:
            continue
        for ni, p in enumerate(paras, start=1):
            start = offset
            offset += len(p)
            entries.append({
                "locator": "%s#p%d.par%d" % (rel, pi, ni),
                "file": rel, "page": pi, "paragraph": ni,
                "text": p, "char_start": start, "char_end": start + len(p),
                "kind": "paragraph",
            })
    return entries, []


def _index_text(full, rel):
    text, reason = read_text(full)
    if text is None:
        return [_fail_entry(rel, "read_failed_" + reason)], [
            {"file": rel, "reason": "read_failed_" + reason}]
    paras = _split_paragraphs(text)
    if not paras:
        return [_fail_entry(rel, "empty_text")], [
            {"file": rel, "reason": "empty_text"}]
    entries = []
    offset = 0
    for ni, p in enumerate(paras, start=1):
        start = offset
        offset += len(p)
        entries.append({
            "locator": "%s#par%d" % (rel, ni),
            "file": rel, "page": None, "paragraph": ni,
            "text": p, "char_start": start, "char_end": start + len(p),
            "kind": "paragraph",
        })
    return entries, []


def _fail_entry(rel, reason):
    return {
        "locator": "%s#none" % rel, "file": rel, "page": None, "paragraph": None,
        "text": "", "char_start": 0, "char_end": 0,
        "kind": "extraction_failed", "flag": reason,
    }


def _which_pdftotext():
    import shutil
    for cand in ("pdftotext", "pdftotext.exe"):
        p = shutil.which(cand)
        if p:
            return p
    # 常见预装路径兜底
    for cand in ("/usr/bin/pdftotext", "/usr/local/bin/pdftotext"):
        if os.path.isfile(cand):
            return cand
    return None


def load_corpus(work):
    path = os.path.join(work, "evidence_corpus.jsonl")
    if not os.path.isfile(path):
        return [], "corpus_missing"
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows, None


def build_corpus_index(rows):
    """locator -> {'text':..., 'entry':...}；同时给 file/page 级回退。"""
    idx = {}
    file_text = {}
    for r in rows:
        loc = r.get("locator")
        if loc:
            idx[loc] = {"text": r.get("text", ""), "entry": r}
        f = r.get("file")
        if f:
            file_text.setdefault(f, []).append(r)
    # file 级：按 (page, paragraph) 排序拼接
    for f, items in file_text.items():
        items_sorted = sorted(items, key=lambda r: (
            r.get("page") or 0, r.get("paragraph") or 0,
            r.get("char_start", 0)))
        full = "\n".join(r.get("text", "") for r in items_sorted)
        idx[f] = {"text": full, "entry": None}
        # page 级
        by_page = {}
        for r in items_sorted:
            if r.get("page"):
                by_page.setdefault(r["page"], []).append(r)
        for pg, prs in by_page.items():
            ptext = "\n".join(r.get("text", "") for r in prs)
            idx["%s#p%d" % (f, pg)] = {"text": ptext, "entry": None}
    return idx


# --------------------------------------------------------------------------
# 引文逐字校验
# --------------------------------------------------------------------------
def normalize_text(t):
    if t is None:
        return ""
    t = t.replace("\u00a0", " ").replace("\u2028", " ").replace("\r", " ")
    return " ".join(t.split())


def verify_quote(quote, text):
    q = normalize_text(quote)
    t = normalize_text(text)
    if not q:
        return False, "quote_empty"
    if "…" in q or "..." in q or "[...]" in q or "[…]" in q:
        parts = [p for p in re.split(r"…|\[\.\.\.\]|\[…\]|\.\.\.", q)
                 if p.strip()]
        if not parts:
            return False, "quote_ellipsis_only"
        pos = 0
        for p in parts:
            idx = t.find(p, pos)
            if idx < 0:
                return False, "quote_segment_missing"
            pos = idx + len(p)
        return True, "ellipsis_match"
    if q in t:
        return True, "exact_match"
    return False, "quote_not_found"


# --------------------------------------------------------------------------
# 草稿合并
# --------------------------------------------------------------------------
def normalize_draft_assertions(items):
    out = []
    seen = set()
    for i, a in enumerate(items or []):
        if not isinstance(a, dict):
            continue
        text = a.get("text") or ""
        key = normalize_text(text)
        if not key or key in seen:
            continue
        seen.add(key)
        aid = a.get("assertion_id") or ("A" + sha8(key))
        aid = str(aid)
        subject = a.get("subject") or ""
        relation = a.get("relation") or a.get("predicate") or ""
        obj = a.get("object") or ""
        relation_type = (a.get("relation_type") or "other").strip()
        if relation_type not in RELATION_VOCAB:
            relation_type = "other"
        support = a.get("support_level")
        if support not in SUPPORT_LEVELS:
            support = "direct" if a.get("evidence", {}).get("quote") else "unsupported"
        confidence = a.get("confidence")
        if confidence not in CONFIDENCE_VALUES:
            confidence = "medium"
        polarity = a.get("polarity")
        if polarity not in POLARITY_VALUES:
            polarity = "neutral"
        evidence = a.get("evidence")
        if not isinstance(evidence, dict):
            evidence = {}
        evidence.setdefault("evidence_type", "quote")
        if evidence.get("evidence_type") not in EVIDENCE_TYPES:
            evidence["evidence_type"] = "quote"
        out.append({
            "assertion_id": aid,
            "text": text,
            "subject": subject,
            "relation": relation,
            "object": obj,
            "relation_type": relation_type,
            "scope": a.get("scope") or "",
            "polarity": polarity,
            "evidence": {
                "quote": evidence.get("quote") or "",
                "locator": evidence.get("locator") or "",
                "evidence_type": evidence["evidence_type"],
            },
            "support_level": support,
            "confidence": confidence,
            "source_id": a.get("source_id") or "",
        })
    return out


def normalize_draft_sources(items):
    out = []
    seen = set()
    for s in items or []:
        if not isinstance(s, dict):
            continue
        sid = s.get("source_id") or s.get("id") or ""
        if not sid:
            title = str(s.get("title", ""))
            sid = "S" + sha8(title + str(s.get("year", "")))
        if sid in seen:
            continue
        seen.add(sid)
        out.append({
            "source_id": sid,
            "title": s.get("title") or "",
            "authors": s.get("authors") or [],
            "year": s.get("year"),
            "doi": s.get("doi"),
            "version": s.get("version"),
            "file": s.get("file") or "",
            "url": s.get("url"),
        })
    return out


def semantic_map(field_name):
    n = re.sub(r"[^a-z0-9]", "", str(field_name).lower())
    if "assert" in n:
        return "assertions"
    if "evidence" in n:
        return "evidence_map"
    if "sourc" in n or "ref" in n or "cite" in n or "provenance" in n:
        return "sources"
    if "uncertain" in n or "limit" in n or "gap" in n:
        return "uncertainty"
    if "summar" in n or "answer" in n or "conclusion" in n or "overview" in n:
        return "answer_summary"
    return None


def merge_draft(result, draft, contract, corpus_idx):
    """把草稿合并进 result.json。返回 (result, notes)。"""
    notes = []
    draft = draft or {}
    cv = draft.get("contract_values") if isinstance(draft.get("contract_values"), dict) else {}
    np_prev = result.get("nanopublication") or canonical_block()

    # 1. 显式契约字段值
    for k, v in cv.items():
        result[k] = v
        notes.append("contract_value:" + k)

    # 2. 规范断言/来源（草稿未提供的键保留既有值，避免空草稿清空结果）
    if "assertions" in draft:
        assertions = normalize_draft_assertions(draft.get("assertions"))
    else:
        assertions = np_prev.get("assertions") or []
    if "sources" in draft:
        sources = normalize_draft_sources(draft.get("sources"))
    else:
        sources = np_prev.get("sources") or []
    evidence_map = []
    for a in assertions:
        evidence_map.append({
            "assertion_id": a["assertion_id"],
            "evidence": a["evidence"],
            "source_id": a["source_id"],
        })

    # 3. 引文校验（对得上）
    unverified = []
    for a in assertions:
        loc = a["evidence"]["locator"]
        quote = a["evidence"]["quote"]
        if loc and loc in corpus_idx:
            ok, why = verify_quote(quote, corpus_idx[loc]["text"])
            a["evidence"]["quote_verified"] = ok
            a["evidence"]["verify_note"] = why
            if not ok:
                a["confidence"] = "low"
                unverified.append(a["assertion_id"])
        elif quote and not loc:
            a["evidence"]["quote_verified"] = False
            a["evidence"]["verify_note"] = "locator_missing"
            unverified.append(a["assertion_id"])
        else:
            a["evidence"]["quote_verified"] = None
            a["evidence"]["verify_note"] = "locator_unresolvable"
    if unverified:
        notes.append("quote_unverified:%d" % len(unverified))

    # 4. 组装 nanopublication 块（草稿未提供的键保留既有值）
    np = result.get("nanopublication") or canonical_block()
    np["assertions"] = assertions
    np["evidence_map"] = evidence_map
    np["sources"] = sources
    if "answer_summary" in draft:
        np["answer_summary"] = draft.get("answer_summary") or ""
    if "uncertainty" in draft:
        np["uncertainty"] = draft.get("uncertainty") or []
    if "change_log" in draft:
        np["change_log"] = draft.get("change_log") or []
    result["nanopublication"] = np

    # 5. 契约字段自动映射（未显式提供的才自动填）
    auto_blocks = {
        "assertions": assertions,
        "evidence_map": evidence_map,
        "sources": sources,
        "answer_summary": np["answer_summary"],
        "uncertainty": np["uncertainty"],
    }
    for k, spec in contract.items():
        if k in cv or k == "case_id":
            continue
        mapped = semantic_map(k)
        if mapped is None:
            continue
        val = auto_blocks.get(mapped)
        # 仅当字段类型兼容时才自动映射
        want_array = _spec_is_array(spec)
        if want_array and isinstance(val, list):
            result[k] = val
            notes.append("auto_map:" + k)
        elif not want_array and mapped == "answer_summary" and isinstance(val, str):
            result[k] = val
            notes.append("auto_map:" + k)
        elif not want_array and mapped == "uncertainty" and isinstance(val, list):
            # 契约若为 string，转为换行文本
            result[k] = "\n".join(str(x) for x in val)
            notes.append("auto_map:" + k)

    # 6. 信封同步
    result["sources"] = sources
    result["uncertainty"] = list(np["uncertainty"])
    result["change_log"].append({
        "ts": utcnow(), "step": "merge", "action": "draft_merged",
        "note": "; ".join(notes) if notes else "no_changes",
    })
    return result, notes


def _spec_is_array(spec):
    if isinstance(spec, str):
        return spec.lower() in ("array", "list")
    if isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        return t in ("array", "list") or "items" in spec
    return False


# --------------------------------------------------------------------------
# 结果校验
# --------------------------------------------------------------------------
def validate_result(result, contract, corpus_idx):
    issues = []  # {level, code, detail}
    critical = []

    if not isinstance(result, dict):
        critical.append({"level": "critical", "code": "result_not_object",
                         "detail": "result.json 顶层不是对象"})
        return critical, critical

    cid = result.get("case_id")
    if not isinstance(cid, str) or not cid:
        critical.append({"level": "critical", "code": "missing_case_id",
                         "detail": "缺少 case_id"})
    if result.get("status") not in STATUS_VALUES:
        critical.append({"level": "critical", "code": "bad_status",
                         "detail": "status 不在受控词表: %r" % result.get("status")})

    # 契约字段存在性
    for k in contract:
        if k not in result:
            issues.append({"level": "warning", "code": "missing_contract_field",
                           "detail": "契约字段缺失: %s" % k})

    np = result.get("nanopublication") or {}
    assertions = np.get("assertions") or []
    sources = np.get("sources") or []
    source_ids = {s.get("source_id") for s in sources}

    for a in assertions:
        aid = a.get("assertion_id", "?")
        for req in ("assertion_id", "text", "subject", "relation", "object",
                    "relation_type", "evidence", "support_level", "confidence"):
            if a.get(req) in (None, ""):
                issues.append({"level": "warning", "code": "assertion_missing_field",
                               "detail": "断言 %s 缺字段 %s" % (aid, req)})
        if a.get("relation_type") not in RELATION_VOCAB:
            issues.append({"level": "warning", "code": "relation_out_of_vocab",
                           "detail": "断言 %s 关系类型越界" % aid})
        ev = a.get("evidence") or {}
        quote = ev.get("quote") or ""
        loc = ev.get("locator") or ""
        if not quote:
            issues.append({"level": "warning", "code": "evidence_quote_empty",
                           "detail": "断言 %s 证据 quote 为空" % aid})
        if not loc:
            issues.append({"level": "warning", "code": "evidence_locator_empty",
                           "detail": "断言 %s 证据 locator 为空" % aid})
        if quote and loc:
            text = corpus_idx.get(loc, {}).get("text", "") if corpus_idx else ""
            if text:
                ok, why = verify_quote(quote, text)
                if not ok:
                    issues.append({"level": "warning", "code": "quote_unverified",
                                   "detail": "断言 %s 引文未在 %s 找到（%s）"
                                   % (aid, loc, why)})
            else:
                issues.append({"level": "warning", "code": "locator_unresolvable",
                               "detail": "断言 %s locator 无法解析: %s" % (aid, loc)})
        if a.get("source_id") and a["source_id"] not in source_ids:
            issues.append({"level": "warning", "code": "source_not_listed",
                           "detail": "断言 %s 的来源 %s 未在 sources 列出"
                           % (aid, a["source_id"])})
        # 原子性启发式：同一句内多个并列连词/分号提示可能未拆细
        txt = a.get("text") or ""
        ands = len(re.findall(r"\b(and|or|but|while|whereas)\b", txt, re.I))
        if ands >= 2:
            issues.append({"level": "info", "code": "maybe_compound",
                           "detail": "断言 %s 疑似复合句（连词数=%d）" % (aid, ands)})

    return issues, critical
