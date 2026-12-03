#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py —— sci-library-organizer 编排入口（仅标准库）。

承诺：
  1. 启动后立即写 /app/output/result.json 骨架（status=partial）；任何中途异常
     都至少保留一份合法 JSON 骨架。
  2. 绝不修改 /input；整理只做「复制」到 /app/output/library/，并写回滚清单。
  3. 绝不编造作者/年份/DOI；每条结论进 evidence_map 并带 locator + 逐字 quote。
  4. 确定性：相同输入 + 相同 decisions.json 连跑两次，catalog/evidence_map/
     operations/versions/metadata/sources 逐字节一致（时间戳除外），并由
     determinism.canonical_sha256 自证。

用法:
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
        [--task /input/task.md] [--decisions /app/work/decisions.json] \
        [--hierarchy document_type,topic] [--name-template author-year-title] [--apply]

依赖 scripts/core_impl.py（同目录，仅标准库）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import core_impl as ci

__version__ = ci.VERSION

EXTRAS = ("status", "sources", "uncertainty", "change_log", "apply_report",
          "errors", "degradations", "pending_human", "runtime")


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
                    "versions": [], "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                                                     "claims": [], "by_subject": {},
                                                     "conflicts": []}},
        "evidence": {"hashes": {}, "permissions": {}, "locators": [],
                     "evidence_map": {"schema_version": ci.SCHEMA_VERSION,
                                      "claims": [], "by_subject": {}, "conflicts": []},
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


def log_event(data, seq, event, detail=""):
    data.setdefault("change_log", []).append(
        {"seq": seq, "event": event, "detail": detail, "at": ci.now_iso()})


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sci-library-organizer",
        description="科研资料整理：分类·命名·去重·版本，证据溯源、可复核、可回滚。")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--task", default=None, help="task.md 路径（默认 <input>/task.md）")
    ap.add_argument("--decisions", default=None, help="decisions.json 路径（模型补充）")
    ap.add_argument("--hierarchy", default="document_type",
                    help="目录层级维度，逗号分隔（document_type/topic/year/type）")
    ap.add_argument("--name-template", default="author-year-title",
                    help="命名模板（author-year-title / year-title / title）")
    ap.add_argument("--apply", action="store_true", help="实际复制到 output/library（默认干跑）")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args = ap.parse_args(argv)

    t0 = time.time()
    result_path = os.path.join(args.output, "result.json")
    runtime = {"started_at": ci.now_iso(), "python_version": sys.version.split()[0],
               "argv": list(argv or sys.argv[1:]), "apply": bool(args.apply),
               "pdftotext": bool(ci.find_pdftotext()),
               "skill_version": ci.VERSION}

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    work_text = os.path.join(args.work, "text")
    os.makedirs(work_text, exist_ok=True)

    degradations = []
    errors = []

    # 1) 读契约
    case_path = os.path.join(args.input, "case.json")
    case = ci.read_json(case_path)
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
    data = empty_data("partial")
    data["runtime"] = runtime
    data["degradations"] = list(degradations)
    log_event(data, 1, "skeleton_written",
              "contract keys=" + ",".join(normalize_contract(contract)[0]))
    result = build_result(case_id, contract, data)
    ci.dump_json(result, result_path)

    if input_missing:
        data["status"] = "input_error"
        data["errors"].append({"source": "input",
                               "reason": "input directory missing: " + args.input})
        log_event(data, 2, "input_error")
        result = build_result(case_id, contract, data)
        ci.dump_json(result, result_path)
        _finish(data, result, result_path, t0)
        return 0

    # 3) 盘点
    try:
        inventory, dirs = ci.scan_input(args.input)
    except Exception as e:  # noqa: BLE001
        data["status"] = "partial"
        data["errors"].append({"source": "inventory", "reason": str(e)})
        result = build_result(case_id, contract, data)
        ci.dump_json(result, result_path)
        _finish(data, result, result_path, t0)
        return 0
    inventory = ci.mark_control_files(inventory)
    ci.dump_json({"directories": dirs, "files": inventory},
                 os.path.join(args.work, "inventory.json"))
    materials = [x for x in inventory if x.get("role") == "material"]

    for it in inventory:
        if not it.get("readable"):
            data["failures"]["permission_errors"].append(
                {"source": it["source"], "reason": "not readable"})

    if not materials:
        data["status"] = "insufficient_evidence"
        data["pending_human"].append({"source": "*", "field": "*",
                                      "reason": "no material files found under /input"})
        data["evidence"]["hashes"] = {x["source"]: x["sha256"] for x in inventory}
        data["evidence"]["permissions"] = {x["source"]: {"readable": x["readable"],
                                                         "writable": x["writable"]}
                                           for x in inventory}
        data["sources"] = [{"source": x["source"], "sha256": x["sha256"],
                            "role": x.get("role"), "readable": x["readable"],
                            "writable": x["writable"]} for x in inventory]
        log_event(data, 3, "insufficient_evidence", "no material files")
        result = build_result(case_id, contract, data)
        ci.dump_json(result, result_path)
        _finish(data, result, result_path, t0)
        return 0

    # 4) 文本抽取
    text_map = {}
    for it in materials:
        src = it["source"]
        ext = it.get("extension", "")
        if ext == "pdf":
            txt, notes = ci.extract_pdf_text(it["abs_path"], work_text)
            if txt:
                text_map[src] = txt
            if not txt:
                data["failures"]["skipped"].append(
                    {"source": src, "reason": "no text layer or pdftotext failed",
                     "notes": notes or []})
                data["degradations"].append({"source": src,
                                             "reason": ";".join(notes or ["no_text_layer"])})
            text_map[src + "::notes"] = notes or []
            text_map[src + "::enc"] = None
        elif ext in ("bib", "ris", "md", "txt", "json", "jsonl", "tex", "csv", "tsv"):
            txt, enc, notes, err = ci.read_text_robust(it["abs_path"])
            text_map[src] = txt
            text_map[src + "::enc"] = enc
            text_map[src + "::notes"] = notes
            if notes or err:
                data["degradations"].append({"source": src,
                                             "reason": ";".join(notes + ([err] if err else []))})
        else:
            text_map[src] = ""
            text_map[src + "::enc"] = None
            text_map[src + "::notes"] = []

    # 5) 决策读取
    decisions, dec_deg = ci.load_decisions(args.decisions) if args.decisions else ({}, [])
    data["degradations"].extend(dec_deg)

    # 6) 组织（确定性核心）
    config = {"hierarchy": [d.strip() for d in args.hierarchy.split(",") if d.strip()],
              "name_template": args.name_template}
    try:
        org, records, evidence_map = ci.organize(inventory, text_map, decisions, config)
    except Exception as e:  # noqa: BLE001
        data["status"] = "partial"
        data["errors"].append({"source": "organize", "reason": str(e)})
        result = build_result(case_id, contract, data)
        ci.dump_json(result, result_path)
        _finish(data, result, result_path, t0)
        return 0

    for k in ("library", "evidence", "operations", "failures", "sources",
              "uncertainty", "pending_human"):
        data[k] = org[k]
    data["degradations"].extend(org.get("degradations", []))
    ci.dump_json(org, os.path.join(args.work, "organization.json"))

    log_event(data, 4, "organized", "files=%d claims=%d" %
              (len(records), len(evidence_map["claims"])))
    result = build_result(case_id, contract, data)
    ci.dump_json(result, result_path)

    # 7) 实际落盘
    if args.apply:
        try:
            apply_report = ci.apply_plan(records, inventory, args.output, args.work)
        except Exception as e:  # noqa: BLE001
            data["status"] = "partial"
            data["errors"].append({"source": "apply", "reason": str(e)})
        else:
            data["apply_report"] = apply_report
            log_event(data, 5, "applied", "created=%d already_present=%d" %
                      (len(apply_report["created"]), len(apply_report["already_present"])))
        result = build_result(case_id, contract, data)
        ci.dump_json(result, result_path)
    else:
        log_event(data, 5, "dry_run", "no --apply; rerun with --apply to materialize")

    # 8) 状态判定 + 收尾
    data["status"] = _final_status(data)
    data["degradations"] = _dedup_list(data["degradations"])
    data["pending_human"] = _dedup_list(data["pending_human"])
    log_event(data, 6, "finalized", "status=" + data["status"])
    result = build_result(case_id, contract, data)
    _finish(data, result, result_path, t0)
    return 0


def _final_status(data):
    if data["status"] in ("insufficient_evidence", "input_error"):
        return data["status"]
    if data["errors"]:
        return "partial"
    if data["failures"].get("permission_errors") or data["failures"].get("conflicts"):
        return "partial"
    if data["uncertainty"].get("unclassified") or data["uncertainty"].get("no_text_layer"):
        return "partial"
    if data["pending_human"]:
        return "partial"
    if data["degradations"]:
        return "partial"
    return "ok"


def _dedup_list(items):
    seen = set()
    out = []
    for x in items:
        key = json.dumps(x, ensure_ascii=False, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        out.append(x)
    return out


def _finish(data, result, result_path, t0):
    runtime = data.get("runtime") or {}
    runtime["duration_seconds"] = round(time.time() - t0, 3)
    runtime["finished_at"] = ci.now_iso()
    data["runtime"] = runtime
    result["runtime"] = runtime
    result["determinism"] = {
        "canonical_sha256": ci.canonical_sha256(result),
        "method": "sha256 of result minus runtime/change_log/apply_report/determinism and timestamp keys"}
    ci.dump_json(result, result_path)


if __name__ == "__main__":
    raise SystemExit(main())
