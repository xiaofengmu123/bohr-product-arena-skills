#!/usr/bin/env python3
"""main.py — sci-library-organizer 编排入口（仅标准库）。

承诺
----
1. 启动后立即写 /app/output/result.json 骨架（status=partial）。前 3 分钟硬性要求由
   「读契约 -> 立即落骨架」两步保证；任何中途异常都保留至少一份合法 JSON。
2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写 rollback.json。
3. 绝不编造作者/年份/DOI；每条语义结论进入 evidence_map 并带 locator + 逐字 quote。
4. 同一输入 + 同一 decisions.json 连跑两次，除时间戳/change_log 外结果一致。

用法
----
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,topic] [--apply] [--ask-questions]

依赖 core_impl.py（同目录，仅标准库）。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

import core_impl as ci

__version__ = "3.0.0"


# --------------------------------------------------------------------------- #
# 编排
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据溯源、可复核可回滚。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（模型补充）")
    ap.add_argument("--hierarchy", default="document_type,topic",
                    help="目录层级维度，逗号分隔（document_type/topic/year/type）")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--ask-questions", action="store_true", default=True,
                    help="从 notes 抽取问题并 best-effort 作答")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args = ap.parse_args(argv)

    t0 = time.time()
    runtime = {"started_at": ci.now_iso(), "python_version": sys.version.split()[0],
               "argv": list(argv or sys.argv[1:]), "apply": bool(args.apply),
               "pdftotext": bool(ci.find_pdftotext()), "phases": [],
               "budget": ci.phase_plan()}

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    work_text = os.path.join(args.work, "text")
    os.makedirs(work_text, exist_ok=True)

    degradations = []
    errors = []
    change_log = []

    def mark(phase, detail=""):
        elapsed = round(time.time() - t0, 2)
        runtime["phases"].append({"phase": phase, "elapsed_s": elapsed, "detail": detail})
        return elapsed

    def log_change(action, detail):
        change_log.append({"at": ci.now_iso(), "action": action, "detail": detail})

    # --- 阶段 0：读契约 ---
    case_path = os.path.join(args.input, "case.json")
    case = ci.read_json(case_path)
    input_missing = not os.path.isdir(args.input)
    case_id = "unknown"
    contract = None
    task_text = ""
    if isinstance(case, dict):
        case_id = (case.get("case_id") or case.get("id")
                   or case.get("challenge_id") or "unknown")
        contract = ci.read_contract(case)
    if not isinstance(contract, (dict, list)) or not contract:
        contract = ci.DEFAULT_CONTRACT
    if os.path.isfile(case_path) and case is None:
        degradations.append({"source": "case.json",
                             "reason": "unreadable or invalid JSON; fallback to default contract"})
    elif not os.path.isfile(case_path):
        degradations.append({"source": "case.json", "reason": "not found; fallback to default contract"})
    task_path = args.task or os.path.join(args.input, "task.md")
    if os.path.isfile(task_path):
        task_text, _enc, _trunc, _err = ci.read_text(task_path)
    else:
        degradations.append({"source": "task.md", "reason": "not found"})

    # --- 阶段 1：立即落骨架（前 3 分钟硬性保障的第一道防线）---
    data = ci.empty_data("partial")
    data["runtime"] = runtime
    data["degradations"] = degradations
    data["change_log"] = change_log
    result = ci.build_result(case_id, contract, data)
    _write_json(os.path.join(args.output, "result.json"), result)
    with open(os.path.join(args.work, "budget.json"), "w", encoding="utf-8") as f:
        json.dump({"plan": ci.phase_plan(), "started_at": runtime["started_at"]}, f,
                  ensure_ascii=False, indent=2)
    mark("1_skeleton", "result.json partial skeleton written")

    # --- 阶段 2：盘点 ---
    if input_missing:
        data["status"] = "input_error"
        data["errors"].append({"source": "input", "reason": "input directory missing"})
        result = ci.build_result(case_id, contract, data)
        _write_json(os.path.join(args.output, "result.json"), result)
        return 0
    entries = ci.discover_files(args.input)
    if not entries:
        data["status"] = "insufficient_evidence"
        data["uncertainty"]["reason"] = "no input files found"
        data["change_log"] = change_log
        result = ci.build_result(case_id, contract, data)
        _write_json(os.path.join(args.output, "result.json"), result)
        return 0

    decisions = {}
    if args.decisions and os.path.isfile(args.decisions):
        dec = ci.read_json(args.decisions)
        if isinstance(dec, dict):
            decisions = dec
        else:
            degradations.append({"source": os.path.basename(args.decisions),
                                 "reason": "unreadable or invalid decisions.json"})

    inventory = []
    for e in entries:
        e["sha256"] = ci.sha256_of(e["abs_path"])
        inventory.append(dict(e))
    with open(os.path.join(args.work, "inventory.json"), "w", encoding="utf-8") as f:
        json.dump({"files": inventory}, f, ensure_ascii=False, indent=2)
    mark("2_inventory", "%d files" % len(inventory))

    # --- 阶段 3：抽取文本 ---
    pdftotext = ci.find_pdftotext()
    corpus = []  # (source, text)
    for e in entries:
        e["text"] = ""
        e["text_errors"] = None
        e["encoding"] = None
        e["has_text_layer"] = None
        e["text_path"] = None
        if e["category"] == "pdf":
            summ = ci.extract_pdf_text(e["abs_path"], work_text, pdftotext)
            e.update({k: summ.get(k) for k in
                      ("has_text_layer", "text_path", "text_bytes") if k in summ})
            if summ.get("error"):
                e["text_errors"] = [summ["error"]]
                degradations.append({"source": e["source"], "reason": summ["error"]})
                if summ["error"] != "pdftotext-unavailable":
                    data["failures"]["skipped"].append(
                        {"source": e["source"], "reason": summ["error"]})
            else:
                txt, enc, trunc, err = ci.read_text(
                    os.path.join(work_text, summ["sha256"] + ".txt"))
                e["text"] = txt
                e["encoding"] = enc
                if err:
                    e["text_errors"] = err
                corpus.append((e["source"], txt))
        elif e["category"] in ("bibtex", "ris", "json", "yaml", "csv", "tsv",
                               "text", "markdown"):
            txt, enc, trunc, err = ci.read_text(e["abs_path"])
            e["text"] = txt
            e["encoding"] = enc
            e["text_errors"] = err
            e["has_text_layer"] = bool(txt.strip())
            corpus.append((e["source"], txt))
        else:
            e["has_text_layer"] = False
    mark("3_extract", "text corpus %d docs" % len(corpus))

    # --- 阶段 4：语义判断（结构化元数据 + decisions 覆盖 + 规则）---
    ci.reset_claim_seq()
    claims = []
    by_subject = {}
    conflicts = []
    hashes = {}
    catalog = {}
    metadata_index = {}
    notes_all = {"questions": [], "aliases": [], "version_notes": [], "expected_files": []}

    def add_claim(c):
        claims.append(c)
        by_subject.setdefault(c["subject"], []).append(c["claim_id"])

    def add_conflict(subject, field, a, b):
        conflicts.append({"subject": subject, "field": field, "a": a, "b": b,
                          "kind": "source_conflict"})

    # 先解析所有结构化元数据文件，供后续文件引用
    for e in entries:
        meta = {"title": None, "authors": [], "year": None, "journal": None,
                "doi": None, "arxiv": None, "venue_type": None, "keywords": None}
        if e["category"] == "bibtex":
            for entry in ci.parse_bibtex(e["text"]):
                m = ci.metadata_from_bib(entry)
                metadata_index.setdefault(m["doi"] or m["title"] or entry["key"], m)
        elif e["category"] == "ris":
            for entry in ci.parse_ris(e["text"]):
                m = ci.metadata_from_ris(entry)
                metadata_index.setdefault(m["doi"] or m["title"] or "ris", m)

    for e in entries:
        src = e["source"]
        meta = {"title": None, "authors": [], "year": None, "journal": None,
                "doi": None, "arxiv": None, "venue_type": None, "keywords": None}

        # 1) decisions 覆盖（模型语义判断，最高优先但同样要求证据）
        dec = None
        if isinstance(decisions.get("files"), dict):
            dec = decisions["files"].get(src)
        elif isinstance(decisions.get("decisions"), dict):
            dec = decisions["decisions"].get(src)
        if isinstance(dec, dict):
            for k in ("title", "year", "journal", "doi", "arxiv", "venue_type",
                      "keywords"):
                if dec.get(k) is not None:
                    meta[k] = dec[k]
            if isinstance(dec.get("authors"), list):
                meta["authors"] = dec["authors"]
            if dec.get("document_type"):
                e["document_type_override"] = dec["document_type"]
            if isinstance(dec.get("topic"), str):
                e["topic_override"] = dec["topic"]
            if isinstance(dec.get("tags"), list):
                e["tags_override"] = dec["tags"]
            if dec.get("version_role"):
                e["version_role_override"] = dec["version_role"]

        # 2) 结构化元数据（bib/ris/json 内联）
        if e["category"] == "bibtex":
            entries_bib = ci.parse_bibtex(e["text"])
            if entries_bib:
                meta = ci.metadata_from_bib(entries_bib[0])
        elif e["category"] == "ris":
            entries_ris = ci.parse_ris(e["text"])
            if entries_ris:
                meta = ci.metadata_from_ris(entries_ris[0])

        # 3) 从 PDF 文本层补 DOI/arXiv/年份/标题（仅 PDF；文本/笔记不臆测标题）
        txt = e.get("text") or ""
        if e["category"] == "pdf":
            if not meta.get("doi"):
                m = ci.DOI_RE.search(txt)
                if m:
                    meta["doi"] = m.group(0)
            if not meta.get("arxiv"):
                m = ci.ARXIV_RE.search(txt)
                if m:
                    meta["arxiv"] = m.group(1)
            if not meta.get("year"):
                m = ci.YEAR_RE.search(txt[:2000])
                if m:
                    meta["year"] = m.group(0)
            if not meta.get("title") and txt.strip():
                for line in txt.splitlines():
                    if line.strip():
                        meta["title"] = line.strip()[:300]
                        break

        doc_type, topic, tags, hint = ci.classify_document(e, txt, meta)
        if e.get("document_type_override"):
            doc_type = e["document_type_override"]
        if e.get("topic_override"):
            topic = e["topic_override"]
        if e.get("tags_override"):
            tags = e["tags_override"]

        new_name = ci.build_filename(meta, e["extension"])
        path_in_lib = "%s/%s/%s" % (doc_type, topic, new_name)

        # 证据 claims（每个字段带 locator + quote）
        basis_loc = "filename:" + src
        add_claim(ci.make_claim(src, "file_type", e["category"], "extension",
                                basis_loc, e["extension"], "rule:extension", "high"))
        add_claim(ci.make_claim(src, "size_bytes", e["size_bytes"], "stat",
                                "stat:" + src, str(e["size_bytes"]), "os.stat", "high"))
        add_claim(ci.make_claim(src, "sha256", e["sha256"], "sha256",
                                "sha256:" + e["sha256"], e["sha256"], "sha256", "high"))
        add_claim(ci.make_claim(src, "permissions", e["permissions"], "stat",
                                "stat:" + src, json.dumps(e["permissions"]), "os.access", "high"))
        doc_quote = (",".join(hint["doc_type_hints"])
                     or ("venue_type=" + str(meta.get("venue_type")))
                     or ("no text layer" if doc_type == "scan" else doc_type))
        add_claim(ci.make_claim(src, "document_type", doc_type,
                                "pdf_text" if doc_type == "scan" else "rule",
                                "rule:doctype_hints", doc_quote, "rule:keyword", "medium"))
        add_claim(ci.make_claim(src, "topic", topic, "rule",
                                "rule:topic_vocab", ",".join(hint["topic_hits"]), "rule:keyword", "low"))
        if tags:
            add_claim(ci.make_claim(src, "tags", tags, "rule",
                                    "rule:tag_vocab", ",".join(tags), "rule:keyword", "low"))
        for fname, val in (("title", meta["title"]), ("year", meta["year"]),
                           ("journal", meta["journal"]), ("doi", meta["doi"]),
                           ("arxiv", meta["arxiv"])):
            if val:
                add_claim(ci.make_claim(src, fname, val,
                                        _meta_basis(e, fname), _meta_locator(e, fname, val),
                                        str(val), _meta_method(e), "medium" if _meta_basis(e, fname) != "pdf_text" else "low"))
            else:
                add_claim(ci.make_claim(src, fname, None, "none",
                                        "evidence:" + src, "", "none", "low", False, "not_reported"))
        if e["has_text_layer"] is False and e["category"] == "pdf":
            reason = (e.get("text_errors") or ["empty text layer"])[0]
            add_claim(ci.make_claim(src, "has_text_layer", False, "pdf_text",
                                    "pdf_text:" + e.get("sha256", ""), reason,
                                    "pdftotext", "high", True,
                                    "no text layer (scan or encrypted)"))

        catalog[src] = {
            "source": src,
            "sha256": e["sha256"],
            "size_bytes": e["size_bytes"],
            "file_type": e["category"],
            "mime": e["mime"],
            "document_type": doc_type,
            "topic": topic,
            "tags": tags,
            "metadata": meta,
            "path_in_library": path_in_lib,
            "new_name": new_name,
            "has_text_layer": e["has_text_layer"],
            "text_path": e.get("text_path"),
            "encoding": e["encoding"],
            "text_errors": e["text_errors"],
            "permissions": e["permissions"],
            "claims": by_subject.get(src, []),
        }
        hashes.setdefault(e["sha256"], []).append(src)

        # 权限不足记录
        if not e["permissions"]["readable"]:
            data["failures"]["permission_errors"].append(
                {"source": src, "reason": "not readable"})

    # --- 去重（字节级）---
    dup_ops = []
    for digest, paths in hashes.items():
        if len(paths) > 1:
            canonical = paths[0]
            for p in paths[1:]:
                catalog[p]["duplicate_of"] = canonical
                add_claim(ci.make_claim(p, "duplicate_of", canonical, "sha256",
                                        "sha256:" + digest, digest, "sha256", "high"))
                dup_ops.append({"source": p, "canonical": canonical, "sha256": digest})
    data["failures"]["duplicates"] = dup_ops

    # --- 版本分组（DOI/arXiv/标题+作者年份）---
    groups = {}
    for src, item in catalog.items():
        m = item["metadata"]
        key = ci.dedup_key(m)
        if key != (None, None):
            groups.setdefault(key, []).append(src)
    versions = []
    for key, members in sorted(groups.items(), key=lambda kv: str(kv[0])):
        if len(members) > 1:
            group = {"key": list(key), "members": []}
            for src in sorted(members):
                role, reason = ci.version_role(catalog[src]["metadata"], members)
                if catalog[src].get("version_role_override"):
                    role = catalog[src]["version_role_override"]
                group["members"].append({"source": src, "version_role": role,
                                         "reason": reason})
                catalog[src]["version_group"] = key[0] + ":" + key[1]
                catalog[src]["version_role"] = role
                add_claim(ci.make_claim(src, "version_role", role, "dedup_key",
                                        "dedup_key:" + str(key), str(key), "rule:dedup", "medium",
                                        note=reason))
            versions.append(group)
    data["library"]["versions"] = versions

    # --- 别名 / 版本说明 / 期望文件（notes 解析）---
    for e in entries:
        if e["category"] in ("text", "markdown") and e["source"].lower() != "task.md":
            n = ci.parse_notes(e["text"], e["source"])
            for k in ("questions", "aliases", "version_notes", "expected_files"):
                notes_all[k].extend(n[k])
                for item in n[k]:
                    val = (item.get("question") or item.get("raw")
                           or item.get("text") or item.get("path"))
                    add_claim(ci.make_claim(item.get("locator", e["source"]),
                                            k, val,
                                            "text", item["locator"], item["quote"],
                                            "rule:notes", "low"))
    for alias in notes_all["aliases"]:
        data["operations"].append({"action": "alias_note", "detail": alias,
                                   "status": "recorded"})

    # --- 恢复 / 索引核对 ---
    actual_paths = {e["source"] for e in entries}
    actual_by_basename = {}
    for e in entries:
        actual_by_basename.setdefault(os.path.basename(e["source"]).lower(), []).append(e["source"])
    for exp in notes_all["expected_files"]:
        p = exp["path"].replace("\\", "/").lstrip("./")
        if p in actual_paths:
            data["operations"].append({"action": "index_match", "detail": p,
                                       "status": "present", "locator": exp["locator"]})
        else:
            cands = actual_by_basename.get(os.path.basename(p).lower(), [])
            if cands:
                data["failures"]["recoveries"].append(
                    {"expected": p, "found": cands, "locator": exp["locator"]})
                data["operations"].append({"action": "recovery", "expected": p,
                                           "found": cands, "status": "resolved_by_name"})
            else:
                data["failures"]["missing_references"].append(
                    {"expected": p, "locator": exp["locator"]})

    # --- 目录层级 ---
    hierarchy = {}
    for src, item in catalog.items():
        hierarchy.setdefault(item["document_type"], {}).setdefault(item["topic"], []).append(src)
    data["library"]["hierarchy"] = {"dimensions": args.hierarchy.split(","), "tree": hierarchy}

    # --- 问答（searches/questions）---
    if args.ask_questions:
        questions_out = []
        for q in notes_all["questions"]:
            atype, ans, ev, conf = ci.answer_question(q["question"], corpus, versions,
                                                      dup_ops, catalog)
            questions_out.append({"question": q["question"], "locator": q["locator"],
                                  "quote": q["quote"], "answer_type": atype,
                                  "answer": ans, "evidence": ev, "confidence": conf})
        data["library"]["questions"] = questions_out
        for qo in questions_out:
            add_claim(ci.make_claim(qo["locator"], "question_answer", qo["answer"],
                                    "text", qo["locator"], qo["quote"], "rule:qa",
                                    qo["confidence"], qo["confidence"] == "high"))

    # --- 证据映射汇总 ---
    evmap = {"schema_version": ci.SCHEMA_VERSION, "claims": claims,
             "by_subject": by_subject, "conflicts": conflicts}
    data["library"]["evidence_map"] = evmap
    data["evidence"]["evidence_map"] = evmap
    data["evidence"]["hashes"] = hashes
    data["evidence"]["permissions"] = {e["source"]: e["permissions"] for e in entries}
    data["evidence"]["locators"] = [c["locator"] for c in claims]
    data["evidence"]["conflicts"] = conflicts
    data["library"]["catalog"] = catalog
    data["library"]["metadata"] = {src: catalog[src]["metadata"] for src in sorted(catalog)}
    data["failures"]["conflicts"] = conflicts

    # --- sources ---
    data["sources"] = [{"source": e["source"], "sha256": e["sha256"],
                        "locator": "filename:" + e["source"]} for e in entries]

    # --- uncertainty ---
    unk = sum(1 for c in catalog.values() if c["document_type"] == "unknown")
    no_text = sum(1 for c in catalog.values() if c["has_text_layer"] is False)
    not_reported = sum(1 for c in claims if c.get("value") in (None, "", []) and c["quote"] == "not_reported")
    unverified = sum(1 for c in claims if not c["verified"])
    data["uncertainty"] = {
        "unclassified_files": unk,
        "files_without_text_layer": no_text,
        "not_reported_fields": not_reported,
        "unverified_claims": unverified,
        "has_source_conflict": len(conflicts) > 0,
        "pending_human_count": len(data["pending_human"]),
    }

    # --- 阶段 5/6：实际落盘（--apply 才复制；默认干跑）---
    operations = data["operations"]
    rollback = {"created": [], "copied": [], "already_present": []}
    if args.apply:
        lib_root = os.path.join(args.output, "library")
        for src, item in sorted(catalog.items()):
            src_abs = os.path.join(args.input, src)
            if not os.path.isfile(src_abs):
                continue
            target = os.path.join(lib_root, *item["path_in_library"].split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.exists(target):
                a, b = ci.sha256_of(src_abs), ci.sha256_of(target)
                if a == b:
                    rollback["already_present"].append(target)
                    operations.append({"action": "copy", "source": src,
                                       "target": target, "status": "already_present"})
                    continue
                # 同名不同内容 -> -2/-3 后缀，不覆盖
                base, ext = os.path.splitext(target)
                n = 2
                while os.path.exists("%s-%d%s" % (base, n, ext)):
                    n += 1
                target = "%s-%d%s" % (base, n, ext)
                item["path_in_library"] = ci.relpath(target, lib_root)
                catalog[src]["path_in_library"] = ci.relpath(target, lib_root)
                operations.append({"action": "copy", "source": src, "target": target,
                                   "status": "renamed_to_avoid_collision"})
            try:
                shutil.copy2(src_abs, target)
                rollback["created"].append(target)
                operations.append({"action": "copy", "source": src, "target": target,
                                   "status": "copied"})
                log_change("copy", "%s -> %s" % (src, ci.relpath(target, lib_root)))
            except OSError as exc:
                data["failures"]["permission_errors"].append(
                    {"source": src, "reason": "copy failed: %s" % exc})
        rollback["copied"] = rollback["created"]
        data["library"]["root"] = ci.relpath(lib_root, args.output)
    else:
        for src, item in sorted(catalog.items()):
            operations.append({"action": "plan", "source": src,
                               "target": item["path_in_library"], "status": "planned"})
    data["operations"] = operations
    with open(os.path.join(args.work, "rollback.json"), "w", encoding="utf-8") as f:
        json.dump(rollback, f, ensure_ascii=False, indent=2)
    with open(os.path.join(args.work, "organization.json"), "w", encoding="utf-8") as f:
        json.dump({"apply": bool(args.apply), "hierarchy": args.hierarchy.split(","),
                   "operations": operations}, f, ensure_ascii=False, indent=2)

    # --- 最终 status（诚实：存在未分类/无文本层/错误/待人工即 partial）---
    has_blocking = (unk > 0 or no_text > 0 or bool(data["errors"])
                    or bool(data["pending_human"]))
    data["status"] = "partial" if has_blocking else "ok"
    if not catalog:
        data["status"] = "insufficient_evidence"
    data["change_log"] = change_log
    data["errors"] = errors
    data["degradations"] = degradations
    data["runtime"] = runtime
    mark("6_finalize", "status=%s" % data["status"])
    result = ci.build_result(case_id, contract, data)
    _write_json(os.path.join(args.output, "result.json"), result)

    # 输出简短运行摘要（人类可读）
    print("status=%s case_id=%s files=%d claims=%d dup_groups=%d versions=%d"
          % (data["status"], case_id, len(catalog), len(claims),
             len(dup_ops), len(versions)))
    return 0


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _meta_basis(e, fname):
    if e["category"] in ("bibtex", "ris"):
        return e["category"]
    if fname in ("doi", "arxiv", "year", "title"):
        return "pdf_text" if (e.get("text") or "").strip() else "filename"
    return "none"


def _meta_locator(e, fname, val):
    if e["category"] == "bibtex":
        return "bibtex:" + e["source"]
    if e["category"] == "ris":
        return "ris:" + e["source"]
    if (e.get("text") or "").strip():
        return "pdf_text:" + e.get("sha256", e["source"])
    return "filename:" + e["source"]


def _meta_method(e):
    if e["category"] == "bibtex":
        return "bibtex_parse"
    if e["category"] == "ris":
        return "ris_parse"
    return "regex_extract"


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


if __name__ == "__main__":
    sys.exit(main())
