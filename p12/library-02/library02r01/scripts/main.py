#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-library-organizer 编排入口（仅标准库）。

承诺：
  1. 启动后立即写 /app/output/result.json 骨架（status=partial）：任何中途异常都保留
     至少一份合法 JSON。
  2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写 rollback.json。
  3. 绝不编造作者/年份/DOI：每条结论落入 evidence_map.claims[]，带 locator + 逐字 quote；
     无法给出 quote 时写 "not_reported" 并降级为 low 置信度。
  4. 确定性：同一输入重跑，catalog/evidence_map/operations 除时间戳外逐字节一致。

用法:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--decisions /app/work/decisions.json] [--hierarchy document_type,topic] [--apply]

依赖 scripts/core_impl.py（同目录，仅标准库）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import core_impl as ci

__version__ = "2.1.0"

EXTRAS = ("status", "sources", "uncertainty", "change_log",
          "errors", "degradations", "pending_human", "runtime")


# --------------------------------------------------------------------------- #
# 契约读取
# --------------------------------------------------------------------------- #

def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def deep_placeholder(v):
    if isinstance(v, dict):
        return {k: deep_placeholder(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def read_contract(case):
    if isinstance(case, dict):
        return (case.get("output_contract") or case.get("outputContract")
                or case.get("output_schema") or case.get("result_contract")
                or case.get("contract"))
    return None


def normalize_contract(contract):
    if isinstance(contract, dict) and contract:
        return list(contract.keys()), contract
    if isinstance(contract, list) and contract:
        keys = [k if isinstance(k, str) else str(k) for k in contract]
        return keys, {k: None for k in keys}
    return list(ci.DEFAULT_CONTRACT.keys()), ci.DEFAULT_CONTRACT


def build_result(case_id, contract, data):
    keys, cmap = normalize_contract(contract)
    result = {"case_id": case_id}
    for key in keys:
        if key in data:
            result[key] = data[key]
        else:
            result[key] = deep_placeholder(cmap.get(key))
    for key in ("library", "evidence", "operations", "failures"):
        if key in data:
            result.setdefault(key, data[key])
    for extra in EXTRAS:
        if extra in data:
            result.setdefault(extra, data[extra])
    return result


def empty_data(status="partial"):
    return {
        "library": {"catalog": {}, "hierarchy": [], "metadata": {},
                    "versions": [], "evidence_map": {}},
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "evidence_map": {
                         "schema_version": ci.SCHEMA_VERSION, "claims": [],
                         "by_subject": {}, "by_field": {}, "conflicts": [],
                         "lineage": [], "rules_applied": []},
                     "conflicts": []},
        "operations": [],
        "failures": {"skipped": [], "conflicts": [], "permission_errors": [],
                     "duplicates": [], "recoveries": []},
        "status": status,
        "sources": [],
        "uncertainty": {},
        "change_log": [],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime": {},
    }


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# 编排
# --------------------------------------------------------------------------- #

def run(args):
    t0 = time.time()
    runtime = {"started_at": ci.now_iso(), "python_version": sys.version.split()[0],
               "argv": args.argv_log, "apply": bool(args.apply),
               "pdftotext": bool(ci.find_pdftotext()), "version": __version__}

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    work_text = os.path.join(args.work, "text")
    os.makedirs(work_text, exist_ok=True)

    degradations = []
    errors = []
    change_log = [{"time": ci.now_iso(), "event": "start"}]

    # 1) 读契约
    case_path = os.path.join(args.input, "case.json")
    case = read_json(case_path)
    input_missing = not os.path.isdir(args.input)
    case_id = "unknown"
    contract = None
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("challenge_id") or "unknown"
        contract = read_contract(case)
    if not isinstance(contract, (dict, list)) or not contract:
        contract = ci.DEFAULT_CONTRACT
    if os.path.isfile(case_path):
        if case is None:
            degradations.append({"source": "case.json",
                                 "reason": "unreadable or invalid JSON; fallback to default contract"})
    else:
        degradations.append({"source": "case.json",
                             "reason": "not found; fallback to default contract"})

    # 2) 立即落骨架（前 3 分钟硬性要求的第一道保障）
    data = empty_data("partial" if not input_missing else "input_error")
    data["runtime"] = runtime
    data["degradations"] = degradations
    data["change_log"] = change_log
    result = build_result(case_id, contract, data)
    write_json(os.path.join(args.output, "result.json"), result)

    # 3) 盘点
    entries = []
    if input_missing:
        data["status"] = "input_error"
        errors.append({"source": "input", "reason": "input directory missing"})
    else:
        entries = ci.inventory_dir(args.input)

    evb = ci.EvidenceBuilder()
    catalog = {}
    hierarchy = [h.strip() for h in args.hierarchy.split(",") if h.strip()] or ["document_type"]

    if not entries and not input_missing:
        data["status"] = "insufficient_evidence"
        data["uncertainty"]["reason"] = "no_files_found_in_input"
        change_log.append({"time": ci.now_iso(), "event": "empty_input"})

    # 4) 文本抽取 + 语义判断
    pdftotext_bin = ci.find_pdftotext()
    meta_by_key = {}
    for e in entries:
        if e.get("stat_error") or not e.get("readable"):
            continue
        text_info = ci.read_source_text(e, pdftotext_bin)
        e["_text_info"] = text_info
        if text_info.get("text"):
            txt_path = os.path.join(work_text, f"{e['sha256']}.txt")
            try:
                with open(txt_path, "w", encoding="utf-8") as f:
                    f.write(text_info["text"])
            except OSError:
                pass
        if text_info.get("error") and text_info["source_kind"] == "pdf_text":
            degradations.append({"source": e["path"],
                                 "reason": f"pdftotext: {text_info['error']}"})
    for e in entries:
        if e.get("stat_error"):
            cid = e.get("sha256") or ci.sha256_bytes(e["path"].encode("utf-8"))
            catalog[cid] = {
                "path": e["path"], "sha256": None, "size": None, "mtime": None,
                "mode": None, "readable": False, "file_type": "unknown",
                "document_type": "other", "topic": "general", "year": None,
                "title": None, "authors": [], "journal": None, "doi": None,
                "arxiv": None, "labels": [], "target_name": None,
                "has_text_layer": False, "text_source": "none",
                "text_errors": [e.get("stat_error")], "duplicate_of": None,
                "version_role": "standalone", "version_group": None,
                "status": "skipped", "claims": [],
            }
            errors.append({"source": e["path"], "reason": e.get("stat_error")})
            data["failures"]["permission_errors"].append({"path": e["path"],
                                                          "reason": e.get("stat_error")})
            continue
        cat, meta_kind = ci.classify_entry(e, e.get("_text_info", {"text": "", "source_kind": "none", "error": "unreadable"}),
                                           pdftotext_bin, evb)
        catalog[e["sha256"]] = cat
        meta_by_key[e["sha256"]] = meta_kind

    # 5) 合并模型 decisions
    decisions = None
    if args.decisions and os.path.isfile(args.decisions):
        decisions = read_json(args.decisions)
        if decisions is None:
            degradations.append({"source": os.path.basename(args.decisions),
                                 "reason": "unreadable or invalid JSON"})
        else:
            pending = ci.merge_decisions(catalog, decisions, evb)
            data["pending_human"].extend(pending)

    # 6) 去重与版本
    ci.detect_duplicates(catalog, evb)
    ci.detect_versions(catalog, evb)

    # 7) 目录规划 + 落盘
    plans = ci.plan_target(catalog, hierarchy)
    operations, rollback, copy_failures = ci.apply_plans(catalog, plans, args.input, args.output) \
        if args.apply else ([], [], [])

    # 8) 组装 result
    evmap = evb.export()
    data["library"] = {
        "catalog": catalog,
        "hierarchy": hierarchy,
        "metadata": {},
        "versions": [{"version_group": e.get("version_group"),
                      "role": e.get("version_role"), "path": e.get("path"),
                      "doi": e.get("doi"), "arxiv": e.get("arxiv")}
                     for e in catalog.values() if e.get("version_group")],
        "evidence_map": evmap,
    }
    hashes = {e["path"]: e.get("sha256") for e in entries}
    permissions = {e["path"]: {"mode": e.get("mode"), "readable": e.get("readable")}
                   for e in entries}
    locators = []
    for e in entries:
        locators.append({"path": e["path"], "sha256": e.get("sha256"),
                         "locator": f"{e['path']}#sha256:{e.get('sha256')}"})
    data["evidence"] = {
        "hashes": hashes,
        "permissions": permissions,
        "locators": locators,
        "evidence_map": evmap,
        "conflicts": evmap.get("conflicts", []),
    }
    data["operations"] = operations
    data["failures"] = {
        "skipped": [{"path": e["path"], "reason": "duplicate"}
                    for e in catalog.values() if e["status"] == "duplicate"],
        "conflicts": [{"claim_ids": c["claim_ids"], "field": c["field"]}
                      for c in evmap.get("conflicts", [])],
        "permission_errors": data["failures"]["permission_errors"],
        "duplicates": [{"path": e["path"], "duplicate_of": e["duplicate_of"]}
                       for e in catalog.values() if e["duplicate_of"]],
        "recoveries": [],
    }
    data["failures"]["permission_errors"].extend(
        {"path": f["path"], "reason": f["reason"]} for f in copy_failures)

    sources = []
    for e in entries:
        sources.append({"source": e["path"], "sha256": e.get("sha256"),
                        "locator": f"{e['path']}#sha256:{e.get('sha256')}"})

    unverified = [c for c in evmap["claims"] if not c["verified"]]
    no_text = [e["path"] for e in catalog.values() if not e.get("has_text_layer")]
    unclassified = [e["path"] for e in catalog.values()
                    if e.get("document_type") in (None, "other", "unknown")]
    missing_fields = sum(1 for e in catalog.values()
                         for k in ("title", "year", "doi", "arxiv", "journal")
                         if not e.get(k))

    data["sources"] = sources
    data["uncertainty"] = {
        "unverified_claims": len(unverified),
        "files_without_text_layer": no_text,
        "files_without_text_layer_count": len(no_text),
        "unclassified_files": unclassified,
        "missing_metadata_fields": missing_fields,
        "has_source_conflict": len(evmap.get("conflicts", [])) > 0,
        "conflict_count": len(evmap.get("conflicts", [])),
        "pending_human_count": len(data["pending_human"]),
    }
    data["errors"] = errors
    data["degradations"] = degradations
    data["change_log"] = change_log + [{"time": ci.now_iso(), "event": "finalize"}]
    data["runtime"] = runtime
    data["runtime"]["duration_seconds"] = round(time.time() - t0, 3)

    # status 判定
    if input_missing:
        data["status"] = "input_error"
    elif not entries:
        data["status"] = "insufficient_evidence"
    elif errors or copy_failures:
        data["status"] = "partial"
    else:
        data["status"] = "ok"

    result = build_result(case_id, contract, data)
    write_json(os.path.join(args.output, "result.json"), result)

    # 9) work 产物
    write_json(os.path.join(args.work, "inventory.json"), {"entries": entries})
    write_json(os.path.join(args.work, "organization.json"),
               {"plans": plans, "hierarchy": hierarchy,
                "catalog": catalog, "duplicates": data["failures"]["duplicates"]})
    write_json(os.path.join(args.work, "evidence_map.json"), evmap)
    if args.apply:
        write_json(os.path.join(args.work, "rollback.json"),
                   {"created": rollback, "generated_at": ci.now_iso()})
    if decisions is not None:
        write_json(os.path.join(args.work, "decisions.json"), decisions)

    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据溯源、可复核可回滚（v2.1.0）。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（模型补充）")
    ap.add_argument("--hierarchy", default="document_type,topic",
                    help="目录层级维度，逗号分隔（document_type/topic/year/type）")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)
    args.argv_log = list(argv or sys.argv[1:])
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
