#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 中英术语库建设 Skill 的共享实现（纯标准库、确定性）。

职责划分：
- 输入发现与材料索引（bootstrap / scan）
- 术语工作稿规范化与产物装配（assemble）
- 证据溯源校验（verify）
- 一致性检查（check）
- 报告合并与状态收口（merge）
- 最小自检（selfcheck）

设计约束：
- 只依赖 Python 标准库；
- 全部 JSON 以 sort_keys=True、ensure_ascii=False、indent=2 落盘，键序确定；
- 不引入 random、不依赖哈希/迭代顺序、不依赖系统时区之外的随机源；
- 稳定 ID 由确定性排序生成，同一输入两次运行内容一致（run-log 时间戳是唯一允许差异）；
- 本脚本只做"发现、组织、校验、收口"，不编造术语、定义、引文或 DOI。
"""
from __future__ import annotations

import datetime
import json
import os
import re

# ---------------------------------------------------------------------------
# 常量与 schema
# ---------------------------------------------------------------------------
STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUS_FAILED = "failed"

DELIVERABLE_FILES = (
    "terms.json",
    "pending.json",
    "sources.json",
    "evidence.json",
    "changes.json",
    "run-log.json",
    "summary.md",
)

SCHEMA_VERSION = "1.0.0"
MAX_FILE_SIZE = 2 * 1024 * 1024
TEXT_PREVIEW = 400
TEXT_CAPTURE = 60000

TERM_FIELDS = (
    "term_id", "zh", "en", "subfield", "definition_zh", "definition_en",
    "usage_boundary", "aliases", "evidence_ids", "status", "confidence",
    "source_type", "review_status", "origin",
)
PENDING_FIELDS = (
    "pending_id", "zh", "en", "reason", "missing", "evidence_ids",
    "related_term_id", "status",
)
SOURCE_FIELDS = (
    "source_id", "title", "authors", "year", "journal", "volume", "pages",
    "doi", "language", "type", "read_scope", "status", "note",
)
EVIDENCE_FIELDS = (
    "evidence_id", "source_id", "term_ids", "quote", "locator", "read_scope", "note",
)
CHANGE_FIELDS = (
    "change_id", "request_id", "type", "term_id", "before", "after", "reason", "status",
)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dump_json(obj, path):
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    _atomic_write(path, text)


def _atomic_write(path, text):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def read_text(path, limit=None):
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            text = fh.read()
    except OSError as exc:
        return None, str(exc)
    if limit is not None and len(text) > limit:
        text = text[:limit]
    return text, None


def load_json(path):
    text, err = read_text(path)
    if err is not None:
        return None, err
    try:
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, "bad JSON: %s" % exc


def _pick(obj, keys):
    for k in keys:
        if k in obj and obj[k] not in (None, ""):
            return obj[k]
    return None


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _drop_none(obj):
    return {k: v for k, v in obj.items() if v is not None}


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def discover_files(input_dir):
    files, skipped = [], []
    if not os.path.isdir(input_dir):
        return files, [{"path": input_dir, "reason": "input dir missing"}]
    for root, dirs, fnames in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
        for fn in sorted(fnames):
            p = os.path.join(root, fn)
            try:
                size = os.path.getsize(p)
            except OSError as exc:
                skipped.append({"path": p, "reason": str(exc)})
                continue
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            if size > MAX_FILE_SIZE:
                skipped.append({"path": rel, "reason": "size > 2MB", "size": size})
                continue
            files.append({
                "path": p, "rel": rel, "name": fn,
                "ext": os.path.splitext(fn)[1].lower(), "size": size,
            })
    return files, skipped


def classify_file(rel):
    n = (rel or "").lower()
    if n.endswith("task.md") or n == "task.md":
        return "task"
    if n.endswith("case.json") or n.endswith("input.json"):
        return "case_input"
    if "existing-library" in n or "existing_terms" in n or "existing-terms" in n:
        return "existing_terms"
    if "existing-evidence" in n or "existing_evidence" in n:
        return "existing_evidence"
    if n.endswith("sources.json") or n.endswith("source.json"):
        return "sources"
    if "provenance" in n:
        return "provenance"
    if "brief" in n:
        return "brief"
    if "change-request" in n or "change_request" in n:
        return "change_requests"
    if "source-card" in n or "source_card" in n or "/source-cards/" in n:
        return "source_card"
    if n.endswith(".json"):
        return "json"
    if n.endswith((".md", ".txt", ".csv")):
        return "text"
    return "other"


def _collect_dicts(obj, keys, out, _seen=None):
    """按确定性顺序（字典键排序 + 列表原序）收集含任一 wanted key 的 dict。"""
    if _seen is None:
        _seen = set()
    oid = id(obj)
    if oid in _seen:
        return
    _seen.add(oid)
    if isinstance(obj, dict):
        if any(k in obj for k in keys):
            out.append(obj)
        for k in sorted(obj.keys()):
            _collect_dicts(obj[k], keys, out, _seen)
    elif isinstance(obj, list):
        for item in obj:
            _collect_dicts(item, keys, out, _seen)


def _index_json(index, data, kind, rel):
    if kind == "existing_terms":
        recs = []
        _collect_dicts(data, ("zh", "en", "中文", "英文", "term", "term_id"), recs)
        for r in recs:
            r["_from"] = rel
        index["existing_terms"].extend(recs)
    elif kind == "sources":
        recs = []
        _collect_dicts(data, ("title", "doi", "authors", "source_id"), recs)
        for r in recs:
            r["_from"] = rel
        index["candidate_sources"].extend(recs)
    elif kind in ("existing_evidence", "json"):
        recs = []
        _collect_dicts(data, ("quote", "evidence_id", "locator"), recs)
        for r in recs:
            r["_from"] = rel
        index["candidate_evidence"].extend(recs)
    elif kind == "change_requests":
        recs = []
        _collect_dicts(data, ("request", "request_id", "action", "type"), recs)
        for r in recs:
            r["_from"] = rel
        index["change_requests"].extend(recs)
    elif kind == "brief":
        recs = []
        _collect_dicts(data, ("concept", "topic", "concept_id", "theme"), recs)
        for r in recs:
            r["_from"] = rel
        index["concept_topics"].extend(recs)
    elif kind == "provenance":
        recs = []
        _collect_dicts(data, ("sha256", "version", "source_id", "origin"), recs)
        for r in recs:
            r["_from"] = rel
        index["provenance"].extend(recs)


def build_material_index(files):
    index = {
        "files": [],
        "existing_terms": [],
        "candidate_sources": [],
        "candidate_evidence": [],
        "change_requests": [],
        "concept_topics": [],
        "provenance": [],
        "text_materials": [],
        "skipped": [],
    }
    for f in files:
        kind = classify_file(f["rel"])
        rec = {"rel": f["rel"], "path": f["path"], "kind": kind, "size": f["size"]}
        index["files"].append(rec)
        if kind in ("case_input", "task", "other"):
            continue
        if f["ext"] == ".json":
            data, err = load_json(f["path"])
            if data is None:
                rec["parse_error"] = err
                continue
            rec["json_ok"] = True
            _index_json(index, data, kind, f["rel"])
        elif kind in ("text", "source_card"):
            text, err = read_text(f["path"], limit=TEXT_CAPTURE)
            if text is not None:
                rec["text_ok"] = True
                rec["preview"] = text[:TEXT_PREVIEW]
                index["text_materials"].append({
                    "rel": f["rel"], "path": f["path"], "text": text,
                })
            else:
                rec["text_error"] = err
        else:
            rec["ignored"] = True
    return index


# ---------------------------------------------------------------------------
# 元数据抽取
# ---------------------------------------------------------------------------
def extract_case_id(case_data, case_path):
    if isinstance(case_data, dict):
        for k in ("case_id", "id", "task_id", "challenge_id"):
            v = case_data.get(k)
            if v:
                return str(v)
    if case_path:
        m = re.search(r"C0\d", case_path, re.IGNORECASE)
        if m:
            return m.group(0).upper()
        stem = os.path.splitext(os.path.basename(case_path))[0]
        if stem and stem not in ("case", "input", "case.json"):
            return stem
    return "unknown"


def detect_case_type(files, case_data, case_id):
    rels = " ".join(f["rel"].lower() for f in files)
    has_change = "change-request" in rels
    has_existing = "existing" in rels
    has_brief = "brief" in rels
    if isinstance(case_data, dict):
        for k in ("case_type", "task_type", "stage", "mode"):
            v = case_data.get(k)
            if v:
                return str(v).lower()
    if has_change:
        return "maintain"
    if has_existing:
        return "audit"
    if has_brief:
        return "build"
    cid = (case_id or "").upper()
    if "C01" in cid:
        return "audit"
    if "C02" in cid:
        return "build"
    if "C03" in cid:
        return "maintain"
    return "unknown"


def extract_domain(case_data, files):
    if isinstance(case_data, dict):
        for k in ("domain", "field", "scope", "subfield", "title"):
            v = case_data.get(k)
            if v:
                return str(v)
    for f in files:
        if classify_file(f["rel"]) == "brief":
            data, err = load_json(f["path"])
            if data is None:
                continue
            if isinstance(data, dict):
                for k in ("domain", "field", "scope", "title"):
                    v = data.get(k)
                    if v:
                        return str(v)
    return ""


def extract_output_contract(case_data):
    if isinstance(case_data, dict) and isinstance(case_data.get("output_contract"), dict):
        return dict(case_data["output_contract"])
    return {
        "terms": "terms.json",
        "pending": "pending.json",
        "sources": "sources.json",
        "evidence": "evidence.json",
        "changes": "changes.json",
        "run_log": "run-log.json",
        "summary": "summary.md",
    }


def _read_case(case_data, files):
    """优先读显式 case.json，其次读文件名含 input.json 的 JSON。"""
    if case_data:
        return case_data, None
    for f in files:
        if classify_file(f["rel"]) == "case_input":
            data, err = load_json(f["path"])
            if data is not None:
                return data, None
            return {}, err
    return {}, None


# ---------------------------------------------------------------------------
# 稳定 ID 与交叉引用解析
# ---------------------------------------------------------------------------
def _fresh(prefix, counter, used):
    fid = "%s%03d" % (prefix, counter)
    while fid in used:
        counter += 1
        fid = "%s%03d" % (prefix, counter)
    return fid


def _assign_ids(entries, prefix, sort_key_fn, id_field):
    """确定性分配稳定 ID。保留已提供的唯一 ID；缺失/重复则按排序顺序补发。

    返回 (entries, idmap)。idmap 同时把"已提供 ID"与"ref 键"映射到最终 ID。
    """
    idmap = {}
    used = set()
    n = len(entries)
    order = sorted(range(n), key=lambda i: sort_key_fn(entries[i]))
    final = [None] * n
    counter = 1
    for i in order:
        e = dict(entries[i])
        eid = str(e.get(id_field) or "").strip()
        ref = str(e.get("ref") or "").strip()
        if eid and eid not in used:
            fid = eid
            used.add(fid)
        else:
            fid = _fresh(prefix, counter, used)
            used.add(fid)
        e[id_field] = fid
        if eid and eid not in idmap:
            idmap[eid] = fid
        if ref and ref not in idmap:
            idmap[ref] = fid
        final[i] = e
        counter += 1
    return final, idmap


def _resolve_one(value, idmap):
    if isinstance(value, str) and value:
        return idmap.get(value, value)
    return value


def _resolve_list(value, idmap):
    out = []
    for v in _as_list(value):
        r = _resolve_one(v, idmap)
        if r and r not in out:
            out.append(r)
    return out


def normalize_work(work):
    """把 term_work.json 规范化为可落盘的最终结构。"""
    w = dict(work)
    terms = [_drop_none(dict(t)) for t in (w.get("terms") or [])]
    pending = [_drop_none(dict(p)) for p in (w.get("pending") or [])]
    sources = [_drop_none(dict(s)) for s in (w.get("sources") or [])]
    evidence = [_drop_none(dict(e)) for e in (w.get("evidence") or [])]
    changes = [_drop_none(dict(c)) for c in (w.get("changes") or [])]

    sources, src_map = _assign_ids(
        sources, "S",
        lambda o: (str(o.get("title") or ""), str(o.get("authors") or ""), str(o.get("year") or "")),
        "source_id")
    evidence, ev_map = _assign_ids(
        evidence, "E",
        lambda o: (str(o.get("source_id") or o.get("source_ref") or ""),
                   str(o.get("locator") or ""), str(o.get("quote") or "")),
        "evidence_id")
    terms, term_map = _assign_ids(
        terms, "T",
        lambda o: (str(o.get("subfield") or ""), str(o.get("zh") or ""), str(o.get("en") or "")),
        "term_id")
    pending, _pend_map = _assign_ids(
        pending, "P",
        lambda o: (str(o.get("zh") or ""), str(o.get("en") or "")),
        "pending_id")
    changes, _ch_map = _assign_ids(
        changes, "CH",
        lambda o: (str(o.get("request_id") or ""), str(o.get("type") or ""),
                   str(o.get("term_id") or o.get("zh") or "")),
        "change_id")

    for e in evidence:
        e["source_id"] = _resolve_one(e.get("source_id") or e.get("source_ref"), src_map)
        e["term_ids"] = _resolve_list(e.get("term_ids") or e.get("term_ref"), term_map)
    for t in terms:
        t["evidence_ids"] = _resolve_list(t.get("evidence_ids"), ev_map)
    for p in pending:
        p["evidence_ids"] = _resolve_list(p.get("evidence_ids"), ev_map)
        if p.get("related_term_id"):
            p["related_term_id"] = _resolve_one(p["related_term_id"], term_map)
    for c in changes:
        if c.get("term_id"):
            c["term_id"] = _resolve_one(c["term_id"], term_map)

    terms.sort(key=lambda o: str(o.get("term_id") or ""))
    pending.sort(key=lambda o: str(o.get("pending_id") or ""))
    sources.sort(key=lambda o: str(o.get("source_id") or ""))
    evidence.sort(key=lambda o: str(o.get("evidence_id") or ""))
    changes.sort(key=lambda o: str(o.get("change_id") or ""))

    return {
        "schema_version": SCHEMA_VERSION,
        "domain": w.get("domain") or "",
        "case_type": w.get("case_type") or "unknown",
        "terms": terms,
        "pending": pending,
        "sources": sources,
        "evidence": evidence,
        "changes": changes,
        "unfinished": [str(x) for x in (w.get("unfinished") or [])],
        "notes": w.get("notes") or "",
    }


# ---------------------------------------------------------------------------
# 骨架落盘（init）
# ---------------------------------------------------------------------------
def _seed_work(index, case_type, domain):
    work = {
        "domain": domain or "",
        "case_type": case_type,
        "terms": [],
        "pending": [],
        "sources": [],
        "evidence": [],
        "changes": [],
        "unfinished": [],
        "notes": "",
    }
    for s in index.get("candidate_sources", []):
        work["sources"].append({
            "source_id": _pick(s, ("source_id", "id")),
            "title": _pick(s, ("title", "标题", "name")),
            "authors": _pick(s, ("authors", "作者")),
            "year": _pick(s, ("year", "年份")),
            "journal": _pick(s, ("journal", "期刊")),
            "doi": _pick(s, ("doi", "DOI")),
            "language": _pick(s, ("language", "语言")),
            "type": _pick(s, ("type", "kind")),
            "read_scope": _pick(s, ("read_scope", "阅读范围")),
            "status": _pick(s, ("status", "state")) or "unread",
        })
    for e in index.get("candidate_evidence", []):
        work["evidence"].append({
            "evidence_id": _pick(e, ("evidence_id", "id")),
            "source_id": _pick(e, ("source_id", "source")),
            "term_ids": _as_list(_pick(e, ("term_ids", "term_id"))),
            "quote": _pick(e, ("quote", "引文")),
            "locator": _pick(e, ("locator", "位置")),
            "read_scope": _pick(e, ("read_scope", "阅读范围")),
            "note": _pick(e, ("note", "说明")),
        })
    for t in index.get("existing_terms", []):
        work["terms"].append({
            "term_id": _pick(t, ("term_id", "id")),
            "zh": _pick(t, ("zh", "中文", "chinese")),
            "en": _pick(t, ("en", "英文", "english")),
            "subfield": _pick(t, ("subfield", "子方向")),
            "definition_zh": _pick(t, ("definition_zh", "定义", "definition", "desc")),
            "definition_en": _pick(t, ("definition_en",)),
            "usage_boundary": _pick(t, ("usage_boundary", "使用边界", "boundary")),
            "aliases": _as_list(_pick(t, ("aliases", "别名", "alias"))),
            "evidence_ids": _as_list(_pick(t, ("evidence_ids", "evidence", "证据"))),
            "status": _pick(t, ("status", "收录状态")) or "collected",
            "source_type": _pick(t, ("source_type", "origin_type")) or "existing",
            "review_status": _pick(t, ("review_status",)),
        })
    for c in index.get("concept_topics", []):
        work["pending"].append({
            "zh": _pick(c, ("zh", "中文", "concept", "topic", "主题", "概念")),
            "en": _pick(c, ("en", "英文", "english")),
            "reason": "仅给出概念主题，待从文献语境确认规范表达与中英对应",
            "missing": ["规范表达", "定义", "使用边界", "证据"],
        })
    for r in index.get("change_requests", []):
        work["changes"].append({
            "request_id": _pick(r, ("request_id", "id")),
            "type": _pick(r, ("type", "action")) or "verify",
            "term_id": _pick(r, ("term_id",)),
            "zh": _pick(r, ("zh", "中文", "term")),
            "reason": _pick(r, ("reason", "request", "请求", "说明")),
            "status": "open",
        })
    return work


def bootstrap(input_dir, output_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    started_at = now_iso()

    files, skipped = discover_files(input_dir)

    case_data, case_err = {}, None
    case_path = None
    for f in files:
        if classify_file(f["rel"]) == "case_input":
            case_path = f["rel"]
            data, err = load_json(f["path"])
            if data is not None and isinstance(data, dict):
                case_data = data
            else:
                case_err = err
            break

    case_id = extract_case_id(case_data, case_path)
    case_type = detect_case_type(files, case_data, case_id)
    domain = extract_domain(case_data, files)
    contract = extract_output_contract(case_data)

    index = build_material_index(files)
    index["case_id"] = case_id
    index["case_type"] = case_type
    index["domain"] = domain
    index["skipped"].extend(skipped)
    if case_err:
        index["case_error"] = case_err

    no_material = len(files) == 0 or all(
        classify_file(f["rel"]) in ("case_input", "task") for f in files)

    if no_material and case_err:
        init_status = STATUS_INPUT_ERROR
    elif no_material:
        init_status = STATUS_INSUFFICIENT
    else:
        init_status = STATUS_PARTIAL

    work = _seed_work(index, case_type, domain)

    contract_meta = {
        "case_id": case_id,
        "case_type": case_type,
        "domain": domain,
        "started_at": started_at,
        "output_contract": contract,
        "no_material": no_material,
        "input_dir": input_dir,
    }

    dump_json(index, os.path.join(work_dir, "material_index.json"))
    dump_json(contract_meta, os.path.join(work_dir, "contract_meta.json"))
    dump_json(work, os.path.join(work_dir, "term_work.json"))

    result = {
        "case_id": case_id,
        "status": init_status,
        "output_contract": contract,
        "deliverables": {k: "" for k in contract},
        "summary": {"terms_count": 0, "pending_count": 0, "sources_count": 0,
                    "evidence_count": 0, "changes_count": 0},
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": started_at, "step": "init",
                        "note": "落盘骨架与材料索引；case_type=%s" % case_type}],
        "errors": [] if not case_err else [case_err],
        "degradations": [],
        "runtime": {"started_at": started_at, "finished_at": None, "seconds": None},
    }
    dump_json(result, os.path.join(output_dir, "result.json"))
    return {
        "case_id": case_id,
        "case_type": case_type,
        "no_material": no_material,
        "files": len(files),
        "skipped": len(skipped),
    }


# ---------------------------------------------------------------------------
# 产物装配（assemble）
# ---------------------------------------------------------------------------
def _load_work(work_dir):
    path = os.path.join(work_dir, "term_work.json")
    if not os.path.exists(path):
        return None, "term_work.json 不存在，请先运行 init 并补全工作稿"
    return load_json(path)


def _append_log(result, step, note):
    log = list(result.get("change_log") or [])
    log.append({"ts": now_iso(), "step": step, "note": note})
    result["change_log"] = log


def _load_result(result_path, output_dir):
    if not result_path:
        result_path = os.path.join(output_dir, "result.json")
    result, err = load_json(result_path)
    if result is None or not isinstance(result, dict):
        result = {"status": STATUS_PARTIAL}
        if err:
            result["errors"] = [err]
    return result, result_path


def _write_deliverables(norm, meta, output_dir):
    case_id = (meta or {}).get("case_id", "unknown")
    case_type = (meta or {}).get("case_type", "unknown")
    domain = norm.get("domain") or (meta or {}).get("domain") or ""

    terms_doc = {"schema_version": SCHEMA_VERSION, "domain": domain, "terms": norm["terms"]}
    pending_doc = {"schema_version": SCHEMA_VERSION, "domain": domain, "pending": norm["pending"]}
    sources_doc = {"schema_version": SCHEMA_VERSION, "domain": domain, "sources": norm["sources"]}
    evidence_doc = {"schema_version": SCHEMA_VERSION, "domain": domain, "evidence": norm["evidence"]}
    changes_doc = {"schema_version": SCHEMA_VERSION, "domain": domain, "changes": norm["changes"]}

    dump_json(terms_doc, os.path.join(output_dir, "terms.json"))
    dump_json(pending_doc, os.path.join(output_dir, "pending.json"))
    dump_json(sources_doc, os.path.join(output_dir, "sources.json"))
    dump_json(evidence_doc, os.path.join(output_dir, "evidence.json"))
    dump_json(changes_doc, os.path.join(output_dir, "changes.json"))

    run_log = {
        "case_id": case_id,
        "case_type": case_type,
        "domain": domain,
        "started_at": (meta or {}).get("started_at", now_iso()),
        "finished_at": now_iso(),
        "steps": ["read_input", "index_materials", "build_terms",
                  "verify_evidence", "check_consistency", "seal"],
        "counts": {
            "terms": len(norm["terms"]),
            "pending": len(norm["pending"]),
            "sources": len(norm["sources"]),
            "evidence": len(norm["evidence"]),
            "changes": len(norm["changes"]),
        },
        "unfinished": norm.get("unfinished") or [],
        "outputs": {f: os.path.join(output_dir, f) for f in DELIVERABLE_FILES},
    }
    dump_json(run_log, os.path.join(output_dir, "run-log.json"))

    _atomic_write(os.path.join(output_dir, "summary.md"), _render_summary(norm, meta, run_log))

    return {
        "terms": os.path.join(output_dir, "terms.json"),
        "pending": os.path.join(output_dir, "pending.json"),
        "sources": os.path.join(output_dir, "sources.json"),
        "evidence": os.path.join(output_dir, "evidence.json"),
        "changes": os.path.join(output_dir, "changes.json"),
        "run_log": os.path.join(output_dir, "run-log.json"),
        "summary": os.path.join(output_dir, "summary.md"),
    }


def _render_summary(norm, meta, run_log):
    lines = []
    lines.append("# 术语库建设运行摘要")
    lines.append("")
    lines.append("- case_id：`%s`" % run_log.get("case_id", "unknown"))
    lines.append("- case_type：`%s`" % run_log.get("case_type", "unknown"))
    lines.append("- domain：%s" % (norm.get("domain") or "（未声明）"))
    lines.append("- 术语 %d 条 / 待补证 %d 条 / 来源 %d 条 / 证据 %d 条 / 变更 %d 条" % (
        run_log["counts"]["terms"], run_log["counts"]["pending"],
        run_log["counts"]["sources"], run_log["counts"]["evidence"],
        run_log["counts"]["changes"]))
    lines.append("")
    lines.append("## 术语")
    for t in norm["terms"]:
        z = t.get("zh") or "?"
        e = t.get("en") or "?"
        st = t.get("status") or "?"
        ev = ",".join(t.get("evidence_ids") or []) or "无"
        lines.append("- `%s` %s / %s — status=%s, evidence=%s" % (t.get("term_id"), z, e, st, ev))
    if not norm["terms"]:
        lines.append("- （无）")
    lines.append("")
    lines.append("## 待补证")
    for p in norm["pending"]:
        lines.append("- `%s` %s：%s" % (p.get("pending_id"), p.get("zh") or p.get("en") or "?",
                                       p.get("reason") or "未说明原因"))
    if not norm["pending"]:
        lines.append("- （无）")
    lines.append("")
    if norm.get("unfinished"):
        lines.append("## 未完成部分")
        for u in norm["unfinished"]:
            lines.append("- %s" % u)
        lines.append("")
    if norm.get("notes"):
        lines.append("## 说明")
        lines.append(norm["notes"])
        lines.append("")
    return "\n".join(lines) + "\n"


def assemble(work_dir, output_dir, result_path=None):
    work, err = _load_work(work_dir)
    if work is None:
        return {"ok": False, "error": err}
    meta, _ = load_json(os.path.join(work_dir, "contract_meta.json"))
    if meta is None:
        meta = {}
    norm = normalize_work(work)
    dump_json(norm, os.path.join(work_dir, "normalized_work.json"))
    paths = _write_deliverables(norm, meta, output_dir)

    result, result_path = _load_result(result_path, output_dir)
    result["deliverables"] = paths
    result["summary"] = {
        "terms_count": len(norm["terms"]),
        "pending_count": len(norm["pending"]),
        "sources_count": len(norm["sources"]),
        "evidence_count": len(norm["evidence"]),
        "changes_count": len(norm["changes"]),
    }
    result["sources"] = [
        {"source_id": s.get("source_id"), "title": s.get("title"), "doi": s.get("doi")}
        for s in norm["sources"]]
    _append_log(result, "assemble", "装配 7 项产物；terms=%d pending=%d" % (
        len(norm["terms"]), len(norm["pending"])))
    dump_json(result, result_path)
    return {"ok": True, "paths": paths, "counts": result["summary"]}


# ---------------------------------------------------------------------------
# 证据溯源校验（verify）
# ---------------------------------------------------------------------------
def _load_or_empty_dict(path):
    data, _ = load_json(path)
    return data if isinstance(data, dict) else {}


def verify(work_dir, output_dir, result_path=None):
    terms, err = load_json(os.path.join(output_dir, "terms.json"))
    if terms is None or not isinstance(terms, dict):
        return {"ok": False, "error": "terms.json 不可读: %s" % err}

    evidence = (_load_or_empty_dict(os.path.join(output_dir, "evidence.json")).get("evidence") or [])
    sources = (_load_or_empty_dict(os.path.join(output_dir, "sources.json")).get("sources") or [])
    pending = (_load_or_empty_dict(os.path.join(output_dir, "pending.json")).get("pending") or [])
    terms = terms.get("terms") or []

    ev_by_id = {e.get("evidence_id"): e for e in evidence}
    src_ids = {s.get("source_id") for s in sources}
    term_ids = {t.get("term_id") for t in terms}
    issues = []

    def issue(typ, **kw):
        kw["type"] = typ
        issues.append(kw)

    for t in terms:
        for eid in t.get("evidence_ids") or []:
            if eid not in ev_by_id:
                issue("dangling_evidence", term_id=t.get("term_id"), evidence_id=eid)
    used_ev = set()
    for t in terms:
        used_ev.update(t.get("evidence_ids") or [])
    for p in pending:
        used_ev.update(p.get("evidence_ids") or [])
    for e in evidence:
        eid = e.get("evidence_id")
        if not e.get("source_id") or e["source_id"] not in src_ids:
            issue("missing_source", evidence_id=eid)
        if not (e.get("quote") or "").strip():
            issue("missing_quote", evidence_id=eid)
        if not (e.get("locator") or "").strip():
            issue("missing_locator", evidence_id=eid)
        for tid in e.get("term_ids") or []:
            if tid not in term_ids:
                issue("orphan_term", evidence_id=eid, term_id=tid)
        if eid and eid not in used_ev:
            issue("unused_evidence", evidence_id=eid)
    for p in pending:
        if not (p.get("reason") or "").strip():
            issue("pending_no_reason", pending_id=p.get("pending_id"))

    report = {"ok": not issues, "issue_count": len(issues), "issues": issues,
              "checked": {"terms": len(terms), "evidence": len(evidence),
                          "sources": len(sources), "pending": len(pending)}}
    dump_json(report, os.path.join(work_dir, "verify_report.json"))

    result, result_path = _load_result(result_path, output_dir)
    result["verification"] = report
    _append_log(result, "verify", "证据溯源校验；问题 %d 项" % len(issues))
    dump_json(result, result_path)
    return report


# ---------------------------------------------------------------------------
# 一致性检查（check）
# ---------------------------------------------------------------------------
def check(work_dir, output_dir, result_path=None):
    terms = (_load_or_empty_dict(os.path.join(output_dir, "terms.json")).get("terms") or [])
    pending = (_load_or_empty_dict(os.path.join(output_dir, "pending.json")).get("pending") or [])
    sources = (_load_or_empty_dict(os.path.join(output_dir, "sources.json")).get("sources") or [])
    evidence = (_load_or_empty_dict(os.path.join(output_dir, "evidence.json")).get("evidence") or [])
    changes = (_load_or_empty_dict(os.path.join(output_dir, "changes.json")).get("changes") or [])
    issues = []

    def issue(typ, **kw):
        kw["type"] = typ
        issues.append(kw)

    seen_ids = set()
    for t in terms:
        tid = t.get("term_id")
        if not tid:
            issue("term_no_id")
        elif tid in seen_ids:
            issue("duplicate_term_id", term_id=tid)
        else:
            seen_ids.add(tid)
        for field in ("zh", "en", "definition_zh", "definition_en", "usage_boundary", "subfield"):
            if not (t.get(field) or "").strip():
                issue("term_missing_field", term_id=tid or t.get("zh") or t.get("en"),
                      field=field)
        if t.get("status") not in ("collected", "pending", "merged", "revised", None):
            issue("unknown_term_status", term_id=tid, status=t.get("status"))
        if t.get("status") == "collected" and not (t.get("evidence_ids") or []):
            issue("term_no_evidence", term_id=tid)

    seen_ev = set()
    for e in evidence:
        eid = e.get("evidence_id")
        if eid in seen_ev:
            issue("duplicate_evidence_id", evidence_id=eid)
        seen_ev.add(eid)

    seen_src = set()
    for s in sources:
        sid = s.get("source_id")
        if sid in seen_src:
            issue("duplicate_source_id", source_id=sid)
        seen_src.add(sid)
        if (s.get("doi") or "") in ("", "unknown"):
            # 允许 unknown，不报错；仅记录
            pass

    seen_ch = set()
    for c in changes:
        cid = c.get("change_id")
        if cid in seen_ch:
            issue("duplicate_change_id", change_id=cid)
        seen_ch.add(cid)
        if c.get("type") in ("revise", "merge") and ("before" not in c or "after" not in c):
            issue("change_no_before_after", change_id=cid)

    gaps = set()
    for t in terms:
        if not t.get("definition_zh") or not t.get("definition_en"):
            gaps.add(t.get("term_id"))
    if gaps:
        issue("definition_gaps", term_ids=sorted(gaps))

    report = {"ok": not issues, "issue_count": len(issues), "issues": issues,
              "checked": {"terms": len(terms), "pending": len(pending),
                          "sources": len(sources), "evidence": len(evidence),
                          "changes": len(changes)}}
    dump_json(report, os.path.join(work_dir, "check_report.json"))

    result, result_path = _load_result(result_path, output_dir)
    result["consistency"] = report
    _append_log(result, "check", "一致性检查；问题 %d 项" % len(issues))
    dump_json(result, result_path)
    return report


# ---------------------------------------------------------------------------
# 收口（merge）
# ---------------------------------------------------------------------------
def merge(result_path, work_dir, output_dir):
    result, result_path = _load_result(result_path, output_dir)
    verify_rep, _ = load_json(os.path.join(work_dir, "verify_report.json")) or (None, None)
    check_rep, _ = load_json(os.path.join(work_dir, "check_report.json")) or (None, None)

    if verify_rep:
        result["verification"] = verify_rep
    if check_rep:
        result["consistency"] = check_rep

    unc = []
    for rep, key in ((verify_rep, "verification"), (check_rep, "consistency")):
        if rep:
            for it in rep.get("issues") or []:
                unc.append({"scope": key, **it})
    result["uncertainty"] = unc

    existing_pending = result.get("pending_human") or []
    result["pending_human"] = existing_pending

    missing_files = [f for f in DELIVERABLE_FILES
                     if not os.path.exists(os.path.join(output_dir, f))]
    v_ok = bool(verify_rep and verify_rep.get("ok"))
    c_ok = bool(check_rep and check_rep.get("ok"))
    terms = result.get("summary", {}).get("terms_count", 0)
    sources = result.get("summary", {}).get("sources_count", 0)

    if not missing_files:
        if terms == 0 and sources == 0:
            status = STATUS_INSUFFICIENT
        elif v_ok and c_ok:
            status = STATUS_COMPLETE
        else:
            status = STATUS_PARTIAL
    else:
        status = STATUS_PARTIAL
        result["errors"] = list(result.get("errors") or []) + [
            "missing deliverables: %s" % ", ".join(missing_files)]

    result["status"] = status
    result["runtime"]["finished_at"] = now_iso()
    _append_log(result, "merge", "收口；status=%s；缺失产物 %d 项" % (status, len(missing_files)))
    dump_json(result, result_path)
    return {"status": status, "missing_files": missing_files,
            "uncertainty_count": len(unc)}


# ---------------------------------------------------------------------------
# 最小自检
# ---------------------------------------------------------------------------
def _fixture_dir(base):
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    return inp, out, work


def selfcheck():
    import tempfile

    base = tempfile.mkdtemp(prefix="term-skill-selftest-")
    inp, out, work = _fixture_dir(base)

    # 夹具：C02 建表场景的最小输入
    case = {
        "case_id": "C02",
        "domain": "多孔材料的气体吸附与孔结构表征",
        "output_contract": {
            "terms": "terms.json", "pending": "pending.json", "sources": "sources.json",
            "evidence": "evidence.json", "changes": "changes.json",
            "run_log": "run-log.json", "summary": "summary.md",
        },
    }
    dump_json(case, os.path.join(inp, "case.json"))
    _atomic_write(os.path.join(inp, "task.md"), "# 术语库建设任务\n")
    brief = {"domain": "多孔材料的气体吸附与孔结构表征",
             "concepts": [{"topic": "比表面积"}, {"topic": "孔容"}]}
    dump_json(brief, os.path.join(inp, "brief.json"))
    sources = {"sources": [
        {"title": "Example paper", "authors": "A. Author", "year": 2020,
         "doi": "unknown", "language": "en", "status": "read"}]}
    dump_json(sources, os.path.join(inp, "sources.json"))
    _atomic_write(os.path.join(inp, "source-cards", "card1.md"),
                  "比表面积 specific surface area 由 BET 法测定。")

    meta = bootstrap(inp, out, work)
    assert meta["case_type"] == "build", meta

    # 用脚本装配一份最小 term_work
    work_doc, _ = load_json(os.path.join(work, "term_work.json"))
    work_doc["sources"] = [{"ref": "example-paper", "title": "Example paper",
                            "authors": "A. Author", "year": 2020,
                            "doi": "unknown", "language": "en", "status": "read"}]
    work_doc["evidence"] = [{
        "ref": "e-ssa", "source_ref": "example-paper",
        "term_ref": "specific surface area",
        "quote": "比表面积 specific surface area 由 BET 法测定。",
        "locator": "source-cards/card1.md"}]
    work_doc["terms"] = [{
        "ref": "specific surface area", "zh": "比表面积", "en": "specific surface area",
        "subfield": "孔结构表征",
        "definition_zh": "单位质量材料的总表面积。",
        "definition_en": "Total surface area per unit mass.",
        "usage_boundary": "通常指 BET 比表面积，不直接等同几何表面积。",
        "aliases": ["BET 比表面积"], "evidence_ids": ["e-ssa"], "status": "collected",
        "source_type": "new"}]
    dump_json(work_doc, os.path.join(work, "term_work.json"))

    a = assemble(work, out)
    assert a["ok"], a
    v = verify(work, out)
    c = check(work, out)
    m = merge(os.path.join(out, "result.json"), work, out)

    # 校验产物存在与字段
    terms, _ = load_json(os.path.join(out, "terms.json"))
    assert len(terms["terms"]) == 1 and terms["terms"][0]["term_id"] == "T001", terms
    evidence, _ = load_json(os.path.join(out, "evidence.json"))
    assert evidence["evidence"][0]["evidence_id"] == "E001", evidence
    assert evidence["evidence"][0]["quote"], evidence

    # 确定性：同一 term_work 两次装配内容一致
    n1, _ = load_json(os.path.join(work, "normalized_work.json"))
    a2 = assemble(work, out)
    n2, _ = load_json(os.path.join(work, "normalized_work.json"))
    assert json.dumps(n1, sort_keys=True) == json.dumps(n2, sort_keys=True)

    # 空输入
    base2 = tempfile.mkdtemp(prefix="term-skill-empty-")
    inp2, out2, work2 = _fixture_dir(base2)
    meta2 = bootstrap(inp2, out2, work2)
    res2, _ = load_json(os.path.join(out2, "result.json"))
    assert meta2["no_material"] is True
    assert res2["status"] == "insufficient_evidence", res2

    # 坏 JSON
    base3 = tempfile.mkdtemp(prefix="term-skill-bad-")
    inp3, out3, work3 = _fixture_dir(base3)
    _atomic_write(os.path.join(inp3, "case.json"), "{not json")
    meta3 = bootstrap(inp3, out3, work3)
    res3, _ = load_json(os.path.join(out3, "result.json"))
    assert res3.get("status") in ("partial", "input_error"), res3

    return {"ok": True, "status": m["status"], "case_type": meta["case_type"],
            "deterministic": True, "empty_ok": True, "bad_json_ok": True}
