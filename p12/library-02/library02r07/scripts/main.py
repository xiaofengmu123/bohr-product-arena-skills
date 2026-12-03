#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-library-organizer 编排入口（仅 Python 标准库）。

承诺：
  1. 启动后立即落盘 /app/output/result.json 骨架（status=partial），任何中断都
     至少留下合法 JSON，不会留下空产物。
  2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写回滚清单。
  3. 绝不编造作者/年份/DOI；每一条关键结论都进 evidence_map，带 locator+quote。

用法:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,topic] [--name-template author_year_title] [--apply]

依赖 scripts/core_impl.py（同目录，仅标准库）。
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
# 主编排
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据溯源、可复核可回滚。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（模型补充，可缺失）")
    ap.add_argument("--hierarchy", default="document_type",
                    help="目录层级维度，逗号分隔（document_type/topic/year/type）")
    ap.add_argument("--name-template", default="author_year_title",
                    help="命名模板（author_year_title/title/doi/original）")
    ap.add_argument("--max-text-mb", type=float, default=2.0, help="单文本读取上限 MB")
    ap.add_argument("--max-pdf-mb", type=float, default=64.0, help="PDF 文本层抽取上限 MB")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args, unknown = ap.parse_known_args(argv)

    t0 = time.time()
    runtime = {"started_at": ci.now_iso(), "python": sys.version.split()[0],
               "argv": list(argv or sys.argv[1:]), "apply": bool(args.apply),
               "pdftotext": bool(ci.find_pdftotext()), "version": __version__}
    degradations = [{"source": "argv", "reason": "unknown_args_ignored:%s" % ",".join(unknown)}
                    ] if unknown else []

    input_missing = not os.path.isdir(args.input)
    data = ci.empty_data("partial")
    change_log = []
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    work_text = os.path.join(args.work, "text")
    os.makedirs(work_text, exist_ok=True)

    # 1) 读契约
    case_id, contract, case_deg = ci.read_case(args.input)
    if contract is None:
        contract = ci.DEFAULT_CONTRACT
    degradations.extend(case_deg)
    data["degradations"] = degradations
    change_log.append({"ts": ci.now_iso(), "event": "skeleton_written", "detail": "partial"})

    def write_skeleton(status):
        data["status"] = status
        data["runtime"] = runtime
        data["change_log"] = change_log
        data["degradations"] = degradations
        _write_json(os.path.join(args.output, "result.json"),
                    ci.build_result(case_id, contract, data))

    # 2) 立即落骨架（前 3 分钟硬性要求的第一道保障）
    if input_missing:
        data["status"] = "input_error"
        data["errors"].append("input_missing:%s" % args.input)
        runtime["finished_at"] = ci.now_iso()
        runtime["elapsed_s"] = round(time.time() - t0, 3)
        write_skeleton("input_error")
        return 0
    write_skeleton("partial")

    try:
        # 3) 盘点（先发现，再假设；排除 output/work 防自递归）
        files, dirs, skipped, perm_errors, total_bytes = ci.inventory(
            args.input, exclude_abs=(args.output, args.work))
        for pe in perm_errors:
            data["failures"]["permission_errors"].append(pe)
        for sk in skipped:
            data["failures"]["skipped"].append(sk)
        files_by_rel = {f["path"]: f for f in files}

        # 4) 文本抽取
        text_by_path, no_text, text_deg = ci.extract_all(
            files, work_text, args.max_pdf_mb,
            max_text_bytes=int(args.max_text_mb * 1024 * 1024))
        degradations.extend(text_deg)

        # 5) 决策（可缺失）
        decisions, dec_errs = ci.load_decisions(args.decisions)
        for e in dec_errs:
            degradations.append({"source": "decisions", "reason": e})
        dec_files = (decisions or {}).get("files", {}) if isinstance(decisions, dict) else {}

        # 6) 构建目录归属 / 元数据 / 命名 / 去重 / 版本
        claims, claim_by_id, conflicts, sources, pending = [], {}, [], [], []
        catalog, metadata, hashes, permissions, locators = {}, {}, {}, {}, []
        unclassified, missing_fields, unverified, no_text_list = [], [], [], []

        for f in files:
            rel, name, ext = f["path"], f["name"], f["ext"]
            sha = ci.sha256_file(f["abspath"])
            txt = text_by_path.get(rel, {}).get("text", "")
            enc = text_by_path.get(rel, {}).get("encoding")
            dec = dec_files.get(rel) if isinstance(dec_files.get(rel), dict) else None
            if dec is None and sha:  # 也允许按 sha256 键控
                dec = dec_files.get(sha) if isinstance(dec_files.get(sha), dict) else None

            # 任务控制文件（case.json/task.md）是题干而非科研资料，单独标注，不参与元数据缺口判定
            is_control = name.lower() in ("case.json", "task.md")
            doc_type = ("task_control" if is_control else
                        (dec or {}).get("document_type") or ci.EXT_DOCUMENT_TYPE.get(ext) or "unknown")
            topics = (dec or {}).get("topics") or []
            tags = (dec or {}).get("tags") or []
            meta = dict((dec or {}).get("metadata") or {})
            for k, v in ci.auto_meta(f, txt).items():
                meta.setdefault(k, v)
            version_role = (dec or {}).get("version_role") or ci.detect_version_role(name, txt, meta)
            has_text_layer = None
            for nt in no_text:
                if nt["path"] == rel:
                    has_text_layer = False
                    break
            if has_text_layer is None and ext == ".pdf":
                has_text_layer = bool(txt and txt.strip())

            entry = {
                "path": rel, "name": name, "size_bytes": f["size"],
                "extension": ext, "document_type": doc_type, "topics": topics,
                "tags": tags, "sha256": sha,
                "duplicate_of": None, "version_group": None, "version_role": version_role,
                "canonical": None, "target_path": None, "target_name": None,
                "metadata": meta, "has_text_layer": has_text_layer,
                "encoding": enc, "claims": [], "status": "catalogued",
                "readable": f["readable"], "writable": f["writable"],
            }
            catalog[rel] = entry
            metadata[rel] = meta
            permissions[rel] = {"readable": f["readable"], "writable": f["writable"],
                                "mode": oct(f["mode"]) if f["mode"] is not None else None}
            locators.append({"path": rel, "locator": ci.locator_for(rel)})
            if sha:
                hashes.setdefault(sha, []).append(rel)
            sources.append({"source": rel, "sha256": sha,
                            "locator": ci.locator_for(rel), "kind": ext or "file"})

            # 机械证据（filename/stat/hash 逐字可核）
            for field, value, basis, q in (
                ("inventory", rel, "filename", name),
                ("size_bytes", f["size"], "stat", name),
                ("sha256", sha, "sha256", name),
                ("document_type_hint", doc_type, "extension" if not dec else "decisions",
                 ext if not dec else (dec.get("document_type") or ext)),
            ):
                cid = _add_claim(claims, claim_by_id, rel, field, value, basis,
                                 ci.locator_for(rel), str(q), "mechanical", "high")
                entry["claims"].append(cid)

            # 决策语义证据（模型给的 locator+quote 原样保留）
            for dclaim in (dec or {}).get("claims") or []:
                if not isinstance(dclaim, dict):
                    continue
                field = dclaim.get("field")
                value = dclaim.get("value")
                quote = dclaim.get("quote") or ""
                loc = dclaim.get("locator") or ci.locator_for(rel)
                conf = dclaim.get("confidence") or ("low" if not quote else "medium")
                verified = bool(quote) and not dclaim.get("unverified", False)
                cid = _add_claim(claims, claim_by_id, rel, field, value,
                                 dclaim.get("basis", "decisions"), loc, quote,
                                 dclaim.get("method", "model_judgement"), conf,
                                 verified=verified, note=dclaim.get("note", ""))
                entry["claims"].append(cid)
                if not quote:
                    unverified.append({"subject": rel, "field": field, "reason": "empty_quote"})
            if not doc_type or doc_type == "unknown":
                unclassified.append(rel)
            if not is_control:
                for mf in ("title", "authors", "year", "journal", "doi"):
                    if not meta.get(mf):
                        missing_fields.append({"subject": rel, "field": mf})
                        pending.append({"subject": rel, "field": mf,
                                        "reason": "not_reported;no_verbatim_source"})
            if not has_text_layer and has_text_layer is not None:
                no_text_list.append(rel)

        # 7) 去重（字节级 SHA-256；路径最小者为 canonical，其余归档不复制）
        dedup_ops, duplicates = [], []
        for sha in sorted(hashes):
            group = sorted(hashes[sha])
            for dup in group[1:]:
                catalog[dup]["duplicate_of"] = group[0]
                catalog[dup]["status"] = "duplicate"
                duplicates.append({"path": dup, "duplicate_of": group[0], "sha256": sha})
                dedup_ops.append({"op": "archived_duplicate", "from": dup, "to": group[0],
                                  "reason": "sha256_identical", "sha256": sha})

        # 8) 版本聚合（DOI > arXiv > 标题+年份+一作）
        groups = {}
        for rel in sorted(catalog):
            e = catalog[rel]
            if e["status"] == "duplicate":
                continue
            meta = e["metadata"]
            key = None
            if meta.get("doi"):
                key = "doi:" + str(meta["doi"]).lower()
            elif meta.get("arxiv"):
                key = "arxiv:" + str(meta["arxiv"]).lower()
            elif meta.get("title"):
                key = "title:" + ci.normalize_title(meta["title"]) + "|" + str(
                    meta.get("year") or "") + "|" + ci.first_author_surname(meta.get("authors"))
            if key:
                groups.setdefault(key, []).append(rel)

        role_rank = {"published": 5, "accepted": 4, "revised": 3, "preprint": 2,
                     "supplementary": 1, "unknown": 0}
        versions = []
        for key in sorted(groups):
            members = groups[key]
            ranked = sorted(members, key=lambda r: (-role_rank.get(catalog[r]["version_role"], 0), r))
            canonical = ranked[0]
            for r in members:
                catalog[r]["version_group"] = key
                catalog[r]["canonical"] = (r == canonical)
            versions.append({"group": key, "canonical": canonical,
                             "members": [{"path": r, "role": catalog[r]["version_role"],
                                          "canonical": (r == canonical)} for r in members]})

        # 9) 命名与目录计划（干跑默认；--apply 才复制）
        hierarchy_dims = [d.strip() for d in args.hierarchy.split(",") if d.strip()]
        hierarchy_dims = [d for d in hierarchy_dims if d in ci.HIERARCHY_DIMS] or ["document_type"]
        name_template = args.name_template if args.name_template in ci.NAME_TEMPLATES else "author_year_title"

        def target_name(meta, original_name):
            title = meta.get("title") or ""
            year = ci.extract_year(meta.get("year"))
            first = ci.first_author_surname(meta.get("authors"))
            stem = os.path.splitext(original_name)[0]
            if name_template == "doi":
                base = ci.slugify(meta.get("doi") or title or stem, 80)
            elif name_template == "title":
                base = ci.slugify(title or stem, 80)
            elif name_template == "original":
                base = stem
            else:
                parts = []
                if first:
                    parts.append(first)
                if year:
                    parts.append(year)
                if title:
                    parts.append(ci.slugify(title, 60))
                base = "_".join(parts) if parts else stem
            extn = os.path.splitext(original_name)[1].lower() or ""
            return ci.sanitize_filename(base) + extn

        def target_relpath(e, name):
            parts = []
            for dim in hierarchy_dims:
                if dim == "document_type":
                    parts.append(ci.slugify(e["document_type"] or "unknown", 40))
                elif dim == "topic":
                    parts.append(ci.slugify((e["topics"] or ["uncategorized"])[0], 40))
                elif dim == "year":
                    parts.append(ci.slugify(str(e["metadata"].get("year") or "unknown"), 20))
                elif dim == "type":
                    parts.append(ci.slugify(e["document_type"] or "unknown", 40))
            return "/".join(parts + [name])

        hierarchy_rows = {}
        operations, recoveries, name_conflicts = [], [], []
        planned_names = {}
        for rel in sorted(catalog):
            e = catalog[rel]
            if e["status"] == "duplicate":
                continue
            name = target_name(e["metadata"], e["name"])
            tpath = target_relpath(e, name)
            planned_names.setdefault(tpath, []).append((rel, e["sha256"]))
            e["target_name"] = name
            e["target_path"] = tpath

        # 处理目标名冲突：不同内容同目标 → -2/-3 后缀；记录但不覆盖
        seen = {}
        for tpath in sorted(planned_names):
            items = sorted(planned_names[tpath])
            for rel, sha in items:
                if tpath not in seen:
                    seen[tpath] = sha
                elif seen[tpath] == sha:
                    operations.append({"op": "skip_copy", "from": rel, "to": tpath,
                                       "reason": "same_sha_duplicate_path", "sha256": sha})
                else:
                    base, extn = os.path.splitext(tpath)
                    n = 2
                    new = "%s-%d%s" % (base, n, extn)
                    while new in seen:
                        n += 1
                        new = "%s-%d%s" % (base, n, extn)
                    catalog[rel]["target_path"] = new
                    name_conflicts.append({"path": rel, "original_target": tpath,
                                           "resolved_target": new})
                    seen[new] = sha

        # 10) 应用（复制保留件到 output/library，绝不修改 /input）
        library_root = os.path.join(args.output, "library")
        for rel in sorted(catalog):
            e = catalog[rel]
            if e["status"] == "duplicate":
                continue
            tpath = e["target_path"] or target_relpath(e, target_name(e["metadata"], e["name"]))
            dest = os.path.join(library_root, ci.join_rel(tpath))
            if args.apply:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.exists(dest):
                    dst_sha = ci.sha256_file(dest)
                    if dst_sha == e["sha256"]:
                        operations.append({"op": "already_present", "from": rel, "to": tpath,
                                           "reason": "idempotent", "sha256": e["sha256"]})
                        continue
                try:
                    shutil.copy2(files_by_rel[rel]["abspath"], dest)
                    operations.append({"op": "copied", "from": rel, "to": tpath,
                                       "reason": "organized", "sha256": e["sha256"],
                                       "ts": ci.now_iso()})
                    recoveries.append({"target": tpath, "action": "delete_to_rollback"})
                except OSError as err:
                    data["failures"]["permission_errors"].append(
                        {"path": rel, "reason": "copy_failed:%s" % err})
            else:
                operations.append({"op": "planned", "from": rel, "to": tpath,
                                   "reason": "dry_run", "sha256": e["sha256"]})

        # 11) 层级汇总
        for rel in sorted(catalog):
            e = catalog[rel]
            tpath = e["target_path"] or ""
            if not tpath:
                continue
            parts = tpath.split("/")[:-1]
            row_key = "/".join(parts) or "(root)"
            row = hierarchy_rows.setdefault(row_key, {"path": row_key, "count": 0, "entries": []})
            row["count"] += 1
            row["entries"].append(rel)
        hierarchy = [hierarchy_rows[k] for k in sorted(hierarchy_rows)]

        # 12) 组装结果
        data["library"]["catalog"] = catalog
        data["library"]["hierarchy"] = hierarchy
        data["library"]["metadata"] = metadata
        data["library"]["versions"] = versions
        data["library"]["evidence_map"] = {"schema_version": ci.SCHEMA_VERSION,
                                           "claims": [c["claim_id"] for c in claims],
                                           "by_subject": claim_by_id}
        data["evidence"]["hashes"] = {k: hashes[k] for k in sorted(hashes)}
        data["evidence"]["permissions"] = permissions
        data["evidence"]["locators"] = locators
        data["evidence"]["evidence_map"] = {"schema_version": ci.SCHEMA_VERSION,
                                            "claims": claims,
                                            "by_subject": claim_by_id,
                                            "conflicts": conflicts}
        data["evidence"]["conflicts"] = conflicts
        operations = sorted(operations + dedup_ops, key=lambda o: (o.get("from", ""), o.get("op", "")))
        data["operations"] = operations
        data["failures"]["duplicates"] = duplicates
        data["failures"]["conflicts"] = name_conflicts
        data["failures"]["recoveries"] = recoveries
        data["sources"] = sources
        data["pending_human"] = pending
        counts = {"files": len(files), "catalogued": len(catalog),
                  "duplicates": len(duplicates), "skipped": len(skipped),
                  "permission_errors": len(perm_errors),
                  "unclassified": len(unclassified), "no_text_layer": len(no_text_list),
                  "unverified_claims": len(unverified),
                  "missing_fields": len(missing_fields)}
        data["uncertainty"] = {"counts": counts, "unclassified": unclassified,
                               "missing_fields": missing_fields,
                               "no_text_layer": no_text_list,
                               "unverified_claims": unverified,
                               "has_source_conflict": conflicts}
        if total_bytes > ci.DEFAULT_MAX_TOTAL_BYTES:
            degradations.append({"source": "input",
                                 "reason": "total_bytes_large:%s" % total_bytes})

        # 13) 状态判定（诚实：有缺口就是 partial）
        if len(files) == 0:
            status = "insufficient_evidence"
        elif (skipped or perm_errors or not decisions or unverified
              or missing_fields or unclassified or name_conflicts):
            status = "partial"
        else:
            status = "ok"
        data["status"] = status
        data["degradations"] = degradations
        data["errors"] = []
        if skipped or perm_errors:
            data["errors"].append("partial_processing:skipped=%d,permission_errors=%d"
                                  % (len(skipped), len(perm_errors)))

        # 14) 落工作区中间产物
        _write_json(os.path.join(args.work, "inventory.json"),
                    {"case_id": case_id, "files": files, "dirs": dirs,
                     "total_bytes": total_bytes, "text_by_path": {
                         k: {"sha": v["sha"], "encoding": v["encoding"],
                             "errors": v["errors"],
                             "snippet": (v["text"][:800] if v["text"] else "")}
                         for k, v in text_by_path.items()}})
        _write_json(os.path.join(args.work, "organization.json"),
                    {"case_id": case_id, "hierarchy_dims": hierarchy_dims,
                     "name_template": name_template, "catalog": catalog,
                     "hierarchy": hierarchy, "versions": versions,
                     "duplicates": duplicates, "name_conflicts": name_conflicts,
                     "apply": bool(args.apply)})
        _write_json(os.path.join(args.work, "rollback.json"),
                    {"case_id": case_id, "created": recoveries,
                     "note": "仅列出本次实际复制创建的文件；删除这些目标即可回滚（/input 未被修改）"})
        if decisions:
            _write_json(os.path.join(args.work, "decisions.echo.json"), decisions)

        # 15) 收尾 change_log 与最终 result.json
        change_log.append({"ts": ci.now_iso(), "event": "finished",
                           "detail": "status=%s,files=%d" % (status, len(files))})
        data["change_log"] = change_log
        runtime["finished_at"] = ci.now_iso()
        runtime["elapsed_s"] = round(time.time() - t0, 3)
        runtime["total_bytes"] = total_bytes
        data["runtime"] = runtime
        _write_json(os.path.join(args.output, "result.json"),
                    ci.build_result(case_id, contract, data))
        return 0
    except Exception as exc:  # noqa: BLE001 —— 任何意外都不崩溃、不留空产物
        data["status"] = "partial" if not input_missing else "input_error"
        data["errors"].append("unexpected:%s:%s" % (type(exc).__name__, exc))
        change_log.append({"ts": ci.now_iso(), "event": "error", "detail": str(exc)})
        data["change_log"] = change_log
        runtime["finished_at"] = ci.now_iso()
        runtime["elapsed_s"] = round(time.time() - t0, 3)
        data["runtime"] = runtime
        try:
            _write_json(os.path.join(args.output, "result.json"),
                        ci.build_result(case_id, contract, data))
        except OSError:
            pass
        print("sci-library-organizer: graceful degradation -> %s" % exc, file=sys.stderr)
        return 0


def _add_claim(claims, by_subject, subject, field, value, basis, locator, quote,
               method, confidence, verified=None, note=""):
    if verified is None:
        verified = bool(quote)
    claim_id = "c%05d" % (len(claims) + 1)
    claim = {"claim_id": claim_id, "claim": "%s=%s" % (field, value), "subject": subject,
             "field": field, "value": value, "basis": basis, "locator": locator,
             "quote": (quote if quote else "not_reported"), "method": method,
             "confidence": confidence, "verified": verified, "note": note}
    claims.append(claim)
    by_subject.setdefault(subject, []).append(claim_id)
    return claim_id


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)


if __name__ == "__main__":
    sys.exit(main())
