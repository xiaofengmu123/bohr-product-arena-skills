#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研资料整理编排入口（仅标准库）。

承诺：
  1. 启动后立即写 /app/output/result.json 骨架（status=partial），任何中途
     异常都至少保留一份合法 JSON。
  2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写回滚清单。
  3. 绝不编造作者/年份/DOI；每条结论进入 evidence_map 并带 locator + 逐字 quote。
  4. result.json 逐字段对齐 case.json 的 output_contract，键名原样保留。

用法:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,topic] [--name-template author_year_title] \
        [--apply] [--version]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as ci  # noqa: E402

__version__ = "2.1.0"

DEFAULT_CONTRACT = {
    "library": {"type": "object"},
    "evidence": {"type": "object"},
    "operations": {"type": "array"},
    "failures": {"type": "object"},
}

SEMANTIC_FIELDS = (
    "document_type", "topic", "tags", "title", "authors", "year",
    "journal", "doi", "arxiv", "version_role", "duplicate_of", "keep",
)


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def empty_data(status="partial"):
    return {
        "library": {
            "schema_version": ci.SCHEMA_VERSION, "hierarchy": [],
            "catalog": {}, "metadata": {}, "versions": [],
            "evidence_map_ref": "evidence.evidence_map",
        },
        "evidence": {
            "hashes": {}, "permissions": {}, "locators": [], "conflicts": [],
            "evidence_map": {
                "schema_version": ci.SCHEMA_VERSION, "claims": [],
                "by_subject": {}, "conflicts": [],
            },
        },
        "operations": [],
        "failures": {
            "skipped": [], "conflicts": [], "permission_errors": [],
            "duplicates": [], "recoveries": [],
        },
        "status": status,
        "sources": [],
        "uncertainty": {},
        "change_log": [],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime": {},
        "_field_sources": {
            "library": "computed", "evidence": "computed",
            "operations": "computed", "failures": "computed",
        },
    }


def log_change(change_log, action, subject, field, before, after, evidence=""):
    change_log.append({
        "seq": len(change_log) + 1,
        "ts": ci.now_iso(),
        "actor": "script",
        "action": action,
        "subject": subject,
        "field": field,
        "before": before,
        "after": after,
        "evidence": evidence,
    })


def decision(value, basis, locator, quote, confidence="medium", verified=False):
    return {
        "value": value, "basis": basis, "locator": locator,
        "quote": quote if quote else "not_reported",
        "confidence": "low" if not quote else confidence,
        "verified": bool(verified) and bool(quote),
    }


# --------------------------------------------------------------------------- #
# 自动语义判断（脚本启发式；模型可在 decisions.json 中覆盖/补证）
# --------------------------------------------------------------------------- #

def auto_meta(rec):
    """从文件名/扩展名/文本/BibTeX/RIS 提取带证据的元数据决策。"""
    d = {}
    text = rec.get("text") or ""
    dtype, dbasis, dquote = ci.detect_document_type(rec)
    d["document_type"] = decision(dtype, dbasis, rec["relpath"], dquote, "high")

    title = None
    tbasis = "filename"
    tquote = ""
    if rec["ext"] == ".bib":
        entries = ci.parse_bibtex(text)
        if entries:
            e = entries[0]
            title = (e["title"] or [None])[0]
            if title:
                tbasis, tquote = "bibtex", title
    elif rec["ext"] == ".ris":
        norm = ci.normalize_ris_entry(ci.parse_ris(text))
        if norm and norm["title"]:
            title = norm["title"][0]
            tbasis, tquote = "ris", title
    if not title and text.strip():
        lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) > 15]
        if lines:
            title = lines[0][:300]
            tbasis, tquote = "text_head", lines[0][:300]
    if not title:
        title = os.path.splitext(rec["name"])[0]
        tbasis, tquote = "filename", title
    title_conf = "high" if tbasis in ("bibtex", "ris") else ("medium" if tbasis == "text_head" else "low")
    d["title"] = decision(title, tbasis, rec["relpath"], tquote, title_conf)

    authors, abasis, aquote = [], "not_extracted", ""
    journal, jbasis, jquote = None, "not_extracted", ""
    year, ybasis, yquote = None, "not_extracted", ""
    doi, dbasis_, dquote_ = ci.extract_doi(text), "regex", ""
    arxiv = ci.extract_arxiv(text)
    if doi:
        m = ci.DOI_RE.search(text)
        dquote_ = m.group(0) if m else doi
        dbasis_ = "doi_regex"
    if rec["ext"] == ".bib":
        entries = ci.parse_bibtex(text)
        if entries:
            e = entries[0]
            if e["author"]:
                authors = ci.split_authors(e["author"][0])
                abasis, aquote = "bibtex", e["author"][0]
            if e["journal"]:
                journal = e["journal"][0]
                jbasis, jquote = "bibtex", e["journal"][0]
            if e["year"]:
                year = e["year"][0][:4]
                ybasis, yquote = "bibtex", e["year"][0]
            if e["doi"] and not doi:
                doi = e["doi"][0]
                dbasis_, dquote_ = "bibtex", e["doi"][0]
    elif rec["ext"] == ".ris":
        norm = ci.normalize_ris_entry(ci.parse_ris(text))
        if norm:
            if norm["authors"]:
                authors = norm["authors"]
                abasis, aquote = "ris", "; ".join(norm["authors"][:5])
            if norm["journal"]:
                journal = norm["journal"][0]
                jbasis, jquote = "ris", norm["journal"][0]
            if norm["year"]:
                year = str(norm["year"][0])[:4]
                ybasis, yquote = "ris", str(norm["year"][0])
            if norm["doi"] and not doi:
                doi = norm["doi"][0]
                dbasis_, dquote_ = "ris", norm["doi"][0]
    if not year:
        year = ci.extract_year(text)
        if year:
            m = ci.YEAR_RE.search(text)
            ybasis, yquote = "year_regex", m.group(0) if m else year
    d["authors"] = decision(authors, abasis, rec["relpath"], aquote, "medium" if authors else "low")
    d["journal"] = decision(journal, jbasis, rec["relpath"], jquote, "medium" if journal else "low")
    d["year"] = decision(year, ybasis, rec["relpath"], yquote, "medium" if year else "low")
    d["doi"] = decision(doi, dbasis_, rec["relpath"], dquote_, "high" if doi else "low")
    d["arxiv"] = decision(arxiv, "arxiv_regex" if arxiv else "not_extracted",
                          rec["relpath"], arxiv or "", "high" if arxiv else "low")

    tags = ci.extract_tags(text)
    topic = tags[0]["tag"].split(":", 1)[1] if tags else "general"
    d["tags"] = decision([t["tag"] for t in tags], "vocab_match" if tags else "no_match",
                         rec["relpath"], "; ".join(t["quote"] for t in tags) or "",
                         "medium" if tags else "low")
    d["topic"] = decision(topic, "vocab_match" if tags else "default",
                          rec["relpath"], tags[0]["quote"] if tags else "", "medium")

    role = ci.assign_version_role({
        "document_type": dtype, "journal": journal, "arxiv": arxiv,
    })
    role_quote = ""
    if role == "published":
        role_quote = journal or "journal_present"
    elif role == "preprint":
        role_quote = arxiv or "preprint_signal"
    elif role == "supplementary":
        role_quote = "supplementary_signal"
    elif role in ("journal_article", "conference_paper", "thesis", "erratum"):
        role_quote = dtype
    d["version_role"] = decision(role, "rule", rec["relpath"], role_quote,
                                 "medium" if role != "unknown" else "low")
    d["duplicate_of"] = decision(rec.get("duplicate_of"), "sha256" if rec.get("duplicate_of") else "none",
                                 rec["relpath"], "", "high" if rec.get("duplicate_of") else "low")
    d["keep"] = decision(True, "default", rec["relpath"], "", "high")
    return d


def norm_model_field(v, default_locator, default_text):
    """把模型提供的纯值或证据对象归一为 decision 对象。"""
    if isinstance(v, dict) and "value" in v:
        return {
            "value": v.get("value"),
            "basis": v.get("basis", "decisions"),
            "locator": v.get("locator", default_locator),
            "quote": v.get("quote") or "not_reported",
            "confidence": v.get("confidence", "medium"),
            "verified": bool(v.get("verified")) and bool(v.get("quote")),
        }
    quote = ""
    if v and isinstance(v, str) and v in (default_text or ""):
        quote = v
    return decision(v, "decisions", default_locator, quote, "medium")


def merge_decisions(records, auto, model_files):
    """模型 decisions 覆盖脚本启发式；未知字段保留，不删自动字段。"""
    merged = {}
    for rec in records:
        rel = rec["relpath"]
        base = dict(auto.get(rel, {}))
        mv = (model_files or {}).get(rel, {})
        for field in SEMANTIC_FIELDS:
            if field in mv:
                base[field] = norm_model_field(mv[field], rel, rec.get("text") or "")
        merged[rel] = base
    return merged


# --------------------------------------------------------------------------- #
# 产出组装
# --------------------------------------------------------------------------- #

def build_outputs(records, decisions, hierarchy_dims, name_template, change_log):
    library = empty_data("partial")["library"]
    evidence = empty_data("partial")["evidence"]
    operations = []
    failures = {"skipped": [], "conflicts": [], "permission_errors": [],
                "duplicates": [], "recoveries": []}
    claims = []
    by_subject = {}

    records = ci.group_duplicates(records)
    # 版本聚合需要 meta 值；先从 decisions 抽取值
    for rec in records:
        dd = decisions.get(rec["relpath"], {})
        meta = {f: dd.get(f, {}).get("value") for f in SEMANTIC_FIELDS}
        meta["document_type"] = meta.get("document_type")
        rec["meta"] = meta
    records, version_groups = ci.group_versions(records)

    for rec in records:
        rel = rec["relpath"]
        dd = decisions.get(rel, {})
        claim_ids = []

        def add_claim(field, value, dobj):
            if not dobj:
                return None
            cid = ci.claim_id_for(rel, field, value)
            claims.append(ci.make_claim(
                cid, f"{rel}: {field} = {value}", rel, field, value,
                dobj.get("basis"), dobj.get("locator"), dobj.get("quote"),
                "regex/rule", dobj.get("confidence"), dobj.get("verified"),
                dobj.get("note", "")))
            claim_ids.append(cid)
            by_subject.setdefault(rel, []).append(cid)
            return cid

        entry = {
            "relpath": rel,
            "name": rec["name"],
            "ext": rec["ext"],
            "size": rec["size"],
            "sha256": rec["sha256"],
            "mtime": rec["mtime"],
            "permissions": rec["permissions"],
            "has_text_layer": rec["has_text_layer"],
            "document_type": None, "topic": None, "tags": [],
            "title": None, "authors": [], "year": None, "journal": None,
            "doi": None, "arxiv": None, "version_role": "unknown",
            "duplicate_of": None, "keep": True, "claims": claim_ids,
        }
        for field in ("document_type", "topic", "title", "year", "journal",
                      "doi", "arxiv", "version_role", "duplicate_of", "keep"):
            dobj = dd.get(field)
            entry[field] = dobj.get("value") if dobj else None
            add_claim(field, entry[field], dobj)
        dobj = dd.get("authors")
        if dobj:
            entry["authors"] = dobj.get("value") or []
            add_claim("authors", entry["authors"], dobj)
        dobj = dd.get("tags")
        if dobj:
            entry["tags"] = dobj.get("value") or []
            add_claim("tags", entry["tags"], dobj)

        # 哈希与权限证据
        add_claim("sha256", rec["sha256"], decision(
            rec["sha256"], "sha256_file", rel, rec["sha256"] or "", "high", True))
        add_claim("permissions", rec["permissions"], decision(
            rec["permissions"], "os.stat", rel,
            json.dumps(rec["permissions"], ensure_ascii=False, sort_keys=True), "high", True))

        library["catalog"][rel] = entry
        library["metadata"][rel] = {
            "title": entry["title"], "authors": entry["authors"],
            "year": entry["year"], "journal": entry["journal"],
            "doi": entry["doi"], "arxiv": entry["arxiv"],
            "document_type": entry["document_type"],
        }
        evidence["hashes"][rel] = rec["sha256"]
        evidence["permissions"][rel] = rec["permissions"]
        evidence["locators"].append({
            "relpath": rel, "abs_path": rec["abs_path"],
            "name": rec["name"], "ext": rec["ext"],
        })
        operations.append({
            "op": "discovered", "relpath": rel, "size": rec["size"],
            "sha256": rec["sha256"],
        })
        operations.append({
            "op": "classified", "relpath": rel,
            "document_type": entry["document_type"],
            "basis": (dd.get("document_type") or {}).get("basis"),
        })
        operations.append({
            "op": "named", "relpath": rel,
            "from": rec["name"],
            "to": ci.build_filename(rec, entry, name_template),
        })
        if entry["duplicate_of"]:
            operations.append({
                "op": "dedup", "relpath": rel,
                "duplicate_of": entry["duplicate_of"],
            })
            failures["duplicates"].append({
                "relpath": rel, "duplicate_of": entry["duplicate_of"],
                "basis": (dd.get("duplicate_of") or {}).get("basis"),
            })

        # 失败与降级收集
        if rec["permissions"].get("readable") is False:
            failures["permission_errors"].append({"relpath": rel})
        if rec.get("text_error"):
            failures["skipped"].append({"relpath": rel, "reason": rec["text_error"]})
        if rec["ext"] in ci.PDF_EXTS and rec["has_text_layer"] is False:
            failures["skipped"].append({
                "relpath": rel, "reason": "no text layer (scanned/encrypted)"})
        if entry["document_type"] in (None, "unknown"):
            failures["skipped"].append({
                "relpath": rel, "reason": "unclassifiable document_type"})

    evidence["evidence_map"]["claims"] = claims
    evidence["evidence_map"]["by_subject"] = by_subject
    library["hierarchy"] = hierarchy_dims
    library["versions"] = version_groups
    library["evidence_map_ref"] = "evidence.evidence_map"

    operations.sort(key=lambda o: (o["relpath"], o["op"]))
    failures["duplicates"].sort(key=lambda x: x["relpath"])
    failures["skipped"].sort(key=lambda x: x["relpath"])

    return library, evidence, operations, failures


def plan_targets(records, decisions, hierarchy_dims, name_template):
    """计算复制目标路径，确定性处理同名冲突（不覆盖、不移动）。"""
    plans = []
    seen = {}
    for rec in sorted(records, key=lambda r: r["relpath"]):
        dd = decisions.get(rec["relpath"], {})
        meta = {f: dd.get(f, {}).get("value") for f in SEMANTIC_FIELDS}
        if meta.get("duplicate_of") or meta.get("keep") is False:
            plans.append({
                "relpath": rec["relpath"], "action": "skip_duplicate" if meta.get("duplicate_of") else "skip_keep_false",
                "target": None, "target_relpath": None,
            })
            continue
        dims = []
        for dim in hierarchy_dims:
            v = meta.get(dim)
            if dim == "document_type":
                v = v or "unknown"
            elif dim == "topic":
                v = v or "general"
            elif dim == "year":
                v = str(v) if v else "unknown"
            elif dim == "type":
                v = rec["ext"].lstrip(".") or "unknown"
            else:
                v = str(v or "unknown")
            dims.append(ci.slugify(v, 40) or "unknown")
        directory = "/".join(dims)
        fname = ci.build_filename(rec, meta, name_template)
        target = f"{directory}/{fname}"
        # 与已规划目标及已存在文件做确定性冲突处理
        base, ext = os.path.splitext(fname)
        n = seen.get(target, 0)
        if n:
            candidate = f"{directory}/{base}-{n + 1}{ext}"
            while candidate in seen:
                n += 1
                candidate = f"{directory}/{base}-{n + 1}{ext}"
            target = candidate
            n += 1
        seen[target] = seen.get(target, 0) + 1
        plans.append({
            "relpath": rec["relpath"], "action": "copy",
            "target": target, "target_relpath": target,
        })
    return plans


def apply_plans(records, plans, output_library, rollback, change_log):
    os.makedirs(output_library, exist_ok=True)
    created = []
    by_rel = {r["relpath"]: r for r in records}
    for p in sorted(plans, key=lambda x: x["relpath"]):
        rec = by_rel[p["relpath"]]
        if p["action"] != "copy":
            log_change(change_log, p["action"], p["relpath"], None, None, p["action"], "")
            continue
        dest = os.path.join(output_library, p["target"].replace("/", os.sep))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.isfile(dest):
            existing_sha = ci.sha256_file(dest)
            if existing_sha == rec["sha256"]:
                rollback.append({"path": os.path.relpath(dest, output_library).replace(os.sep, "/"),
                                 "action": "already_present", "sha256": rec["sha256"]})
                log_change(change_log, "already_present", p["relpath"], None, None, p["target"], "")
                continue
        try:
            shutil.copy2(rec["abs_path"], dest)
            created.append(os.path.relpath(dest, output_library).replace(os.sep, "/"))
            rollback.append({"path": created[-1], "action": "copied",
                             "sha256": rec["sha256"], "source": rec["relpath"]})
            log_change(change_log, "copied", p["relpath"], "target", None, p["target"], "")
        except OSError as e:
            log_change(change_log, "copy_failed", p["relpath"], "target", None, p["target"], str(e))
    return created


def determine_status(records, failures, degradations, errors, input_missing,
                     has_material):
    if input_missing:
        return "input_error"
    if not has_material:
        return "insufficient_evidence"
    if errors or degradations or failures["permission_errors"] or failures["conflicts"]:
        return "partial"
    for rec in records:
        dd = rec.get("meta") or {}
        if dd.get("document_type") in (None, "unknown"):
            return "partial"
        if rec["ext"] in ci.PDF_EXTS and rec["has_text_layer"] is False:
            return "partial"
    return "ok"


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据溯源、可复核可回滚。")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--task", default=None)
    ap.add_argument("--decisions", default=None)
    ap.add_argument("--hierarchy", default="document_type,topic")
    ap.add_argument("--name-template", default="author_year_title",
                    choices=["author_year_title", "author_year_title_doi"])
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    t0 = time.time()
    runtime = {
        "started_at": ci.now_iso(),
        "python_version": sys.version.split()[0],
        "argv": list(argv or sys.argv[1:]),
        "apply": bool(args.apply),
        "pdftotext": bool(ci.find_pdftotext()),
        "version": __version__,
    }

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    work_text = os.path.join(args.work, "text")
    os.makedirs(work_text, exist_ok=True)

    degradations = []
    errors = []

    # 1) 读契约与 case_id
    case_path = os.path.join(args.input, "case.json")
    case = read_json(case_path)
    input_missing = not os.path.isdir(args.input)
    case_id = "unknown"
    contract = None
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("challenge_id") or "unknown"
        contract = ci.read_contract(case)
    if not isinstance(contract, (dict, list)) or not contract:
        contract = DEFAULT_CONTRACT
    if os.path.isfile(case_path) and case is None:
        degradations.append({"source": "case.json",
                             "reason": "unreadable or invalid JSON; fallback to default contract"})
    elif not os.path.isfile(case_path):
        degradations.append({"source": "case.json", "reason": "not found; fallback to default contract"})

    hierarchy_dims = [d for d in (args.hierarchy or "").split(",") if d]
    if not hierarchy_dims:
        hierarchy_dims = ["document_type"]

    # 2) 立即落骨架（前 3 分钟硬性要求：先有合法 partial，再做增量改进）
    data = empty_data("partial")
    data["runtime"] = runtime
    data["change_log"] = []
    log_change(data["change_log"], "skeleton", case_id, "status", None, "partial", "")
    result, _ = ci.align_contract(case_id, contract, data)
    try:
        with open(os.path.join(args.output, "result.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps(result))
    except OSError as e:
        errors.append({"stage": "skeleton_write", "detail": str(e)})

    if input_missing:
        data["status"] = "input_error"
        data["errors"] = errors
        data["degradations"] = degradations
        runtime["finished_at"] = ci.now_iso()
        runtime["elapsed_s"] = round(time.time() - t0, 3)
        result, _ = ci.align_contract(case_id, contract, data)
        with open(os.path.join(args.output, "result.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps(result))
        return 0

    # 3) 盘点 + 文本抽取
    try:
        records = ci.discover_files(args.input)
    except Exception as e:  # noqa: BLE001
        errors.append({"stage": "discover", "detail": str(e)})
        records = []
    # 过滤任务文件本身（case.json / task.md 属任务说明，不算材料）；
    # 输入里只有任务文件时视为材料不足，不把任务说明当材料。
    material = [r for r in records if r["name"] not in ci.SKIP_TASK_NAMES]
    ci.fill_text_layers(material, work_text)
    material = ci.group_duplicates(material)

    # 4) 自动决策 + 模型决策合并
    auto = {r["relpath"]: auto_meta(r) for r in material}
    model_files = None
    if args.decisions and os.path.isfile(args.decisions):
        mdec = read_json(args.decisions)
        if isinstance(mdec, dict):
            model_files = mdec.get("files") or mdec.get("decisions")
            if isinstance(mdec.get("hierarchy"), list):
                hierarchy_dims = [d for d in mdec["hierarchy"] if d] or hierarchy_dims
            if mdec.get("name_template") in ("author_year_title", "author_year_title_doi"):
                args.name_template = mdec["name_template"]
        else:
            degradations.append({"source": "decisions.json",
                                 "reason": "unreadable or invalid; using auto decisions only"})
    decisions = merge_decisions(material, auto, model_files)

    # 写中间产物供模型复核
    inventory = {
        "schema_version": ci.SCHEMA_VERSION, "case_id": case_id,
        "files": [
            {"relpath": r["relpath"], "name": r["name"], "ext": r["ext"],
             "size": r["size"], "sha256": r["sha256"], "mtime": r["mtime"],
             "permissions": r["permissions"], "has_text_layer": r["has_text_layer"],
             "encoding": r.get("encoding"), "truncated": r.get("truncated"),
             "text_error": r.get("text_error")}
            for r in material
        ],
    }
    auto_decisions_out = {
        "schema_version": ci.SCHEMA_VERSION,
        "hierarchy": hierarchy_dims,
        "name_template": args.name_template,
        "files": {rel: d for rel, d in auto.items()},
    }
    try:
        with open(os.path.join(args.work, "inventory.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps(inventory))
        with open(os.path.join(args.work, "auto_decisions.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps(auto_decisions_out))
    except OSError as e:
        errors.append({"stage": "work_write", "detail": str(e)})

    # 5) 组装产出
    library, evidence, operations, failures = build_outputs(
        material, decisions, hierarchy_dims, args.name_template, data["change_log"])
    sources = [
        {"source": r["relpath"], "sha256": r["sha256"],
         "locator": f"{r['relpath']}", "size": r["size"]}
        for r in material
    ]
    unclassified = sum(1 for r in material
                       if (r.get("meta") or {}).get("document_type") in (None, "unknown"))
    no_text = sum(1 for r in material if r["ext"] in ci.PDF_EXTS and r["has_text_layer"] is False)
    unverified = sum(1 for c in evidence["evidence_map"]["claims"] if not c["verified"])
    uncertainty = {
        "unclassified": unclassified,
        "no_text_layer": no_text,
        "unverified_claims": unverified,
        "missing_fields": sum(
            1 for r in material for f in ("title", "year", "journal", "doi")
            if not (r.get("meta") or {}).get(f)),
        "has_source_conflict": bool(evidence["conflicts"]),
    }
    pending_human = [
        {"relpath": r["relpath"], "field": f, "reason": "not_reported"}
        for r in material for f in ("authors", "year", "journal", "doi")
        if not (r.get("meta") or {}).get(f)
    ]

    plans = plan_targets(material, decisions, hierarchy_dims, args.name_template)
    rollback = []
    if args.apply:
        apply_plans(material, plans, os.path.join(args.output, "library"),
                    rollback, data["change_log"])
        try:
            with open(os.path.join(args.work, "rollback.json"), "w", encoding="utf-8") as f:
                f.write(ci.canonical_dumps({"schema_version": ci.SCHEMA_VERSION,
                                            "created": rollback}))
        except OSError as e:
            errors.append({"stage": "rollback_write", "detail": str(e)})

    data["library"] = library
    data["evidence"] = evidence
    data["operations"] = operations
    data["failures"] = failures
    data["sources"] = sources
    data["uncertainty"] = uncertainty
    data["pending_human"] = pending_human
    data["errors"] = errors
    data["degradations"] = degradations
    data["runtime"] = runtime
    data["runtime"]["finished_at"] = ci.now_iso()
    data["runtime"]["elapsed_s"] = round(time.time() - t0, 3)
    data["runtime"]["file_count"] = len(material)
    data["status"] = determine_status(
        material, failures, degradations, errors, input_missing, bool(material))

    # 应用计划写入 library 目录，供可编辑产物核对
    plan_out = {
        "schema_version": ci.SCHEMA_VERSION,
        "hierarchy": hierarchy_dims,
        "name_template": args.name_template,
        "applied": bool(args.apply),
        "plans": plans,
    }
    try:
        with open(os.path.join(args.work, "organization.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps(plan_out))
        with open(os.path.join(args.work, "decisions.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps({
                "schema_version": ci.SCHEMA_VERSION, "hierarchy": hierarchy_dims,
                "name_template": args.name_template, "files": decisions,
            }))
    except OSError as e:
        errors.append({"stage": "organization_write", "detail": str(e)})

    log_change(data["change_log"], "finalize", case_id, "status", "partial", data["status"], "")

    # 6) 逐字段对齐契约写最终 result.json
    result, _ = ci.align_contract(case_id, contract, data)
    try:
        with open(os.path.join(args.output, "result.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps(result))
    except OSError as e:
        errors.append({"stage": "final_write", "detail": str(e)})
        data["errors"] = errors
        data["status"] = "partial"
        result, _ = ci.align_contract(case_id, contract, data)
        with open(os.path.join(args.output, "result.json"), "w", encoding="utf-8") as f:
            f.write(ci.canonical_dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
