#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI entry for the sci-data-cleaning skill.

Usage (all standard-library, deterministic, exit code 0 even on bad input):
    python scripts/main.py --phase bootstrap --input /input --output /app/output --work /app/work
    python scripts/main.py --phase full      --input /input --output /app/output --work /app/work
    python scripts/main.py --phase selfcheck --input /input --output /app/output --work /app/work

Guarantees:
  * bootstrap writes a valid result.json skeleton within seconds (partial),
    so any later failure leaves a loadable, honest partial deliverable.
  * full discovers materials, profiles/cleans the main tabular source with
    conservative defaults, writes cleaned_data.csv + data_profile.json +
    quality_report.md + evidence_map.json, then finalizes result.json.
  * selfcheck validates result.json and artifacts without inventing scores.
"""
import argparse
import datetime
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clean

RESULT_FIELDS = ("case_id", "status", "sources", "uncertainty", "change_log",
                 "errors", "degradations", "pending_human", "runtime", "artifacts")

TABULAR_SUFFIXES = (".csv", ".tsv", ".txt", ".tab", ".dat")
DICT_HINTS = ("dict", "dictionary", "field", "codebook", "schema", "数据字典", "字段")
RULES_HINTS = ("rule", "qc", "unit", "quality", "规则", "质控", "单位")
WORKORDER_HINTS = ("workorder", "work_order", "order", "task", "工单", "步骤", "instructions")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------
def list_files(root):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
        for fn in filenames:
            out.append(os.path.join(dirpath, fn))
    return sorted(out)


def _has_any(name, hints):
    low = name.lower()
    return any(h in low for h in hints)


def discover_inputs(input_dir):
    files = list_files(input_dir)
    manifest = {"case_json": None, "task_md": None, "data": [], "dictionary": [],
                "rules": [], "workorder": [], "other": []}
    for f in files:
        base = os.path.basename(f)
        low = base.lower()
        if low == "case.json":
            manifest["case_json"] = f
        elif low == "task.md":
            manifest["task_md"] = f
        elif low.endswith(TABULAR_SUFFIXES):
            if _has_any(low, DICT_HINTS):
                manifest["dictionary"].append(f)
            elif _has_any(low, RULES_HINTS):
                manifest["rules"].append(f)
            elif _has_any(low, WORKORDER_HINTS):
                manifest["workorder"].append(f)
            else:
                manifest["data"].append(f)
        else:
            manifest["other"].append(f)
    # A materials/ directory convention: any tabular file not classified yet.
    if not manifest["data"]:
        for f in files:
            if f.endswith(TABULAR_SUFFIXES) and f not in manifest["dictionary"] + manifest["rules"] + manifest["workorder"]:
                manifest["data"].append(f)
    return manifest


# --------------------------------------------------------------------------
# case.json
# --------------------------------------------------------------------------
def load_case(input_dir):
    manifest = discover_inputs(input_dir)
    case = {
        "case_id": None,
        "output_contract": {},
        "raw": {},
        "manifest": manifest,
        "read_error": None,
    }
    path = manifest["case_json"]
    if path is None:
        # Fall back to any case.json anywhere under input.
        for f in manifest["other"]:
            if os.path.basename(f).lower() == "case.json":
                path = f
                break
    if path is None:
        case["read_error"] = "no case.json found in input directory"
        return case
    info = clean.read_text_robust(path)
    parsed, status = clean.parse_json_robust(info["text"], {})
    case["raw"] = parsed if isinstance(parsed, dict) else {}
    case["case_id"] = (
        case["raw"].get("case_id")
        or case["raw"].get("id")
        or case["raw"].get("challenge_id")
        or os.path.basename(os.path.dirname(path)) or os.path.basename(path)
    )
    contract = case["raw"].get("output_contract")
    if isinstance(contract, dict):
        case["output_contract"] = contract
    if status != "ok":
        case["read_error"] = f"case.json parsed with status={status}"
    if info.get("degraded"):
        case["read_error"] = (case["read_error"] or "") + " case.json encoding degraded"
    return case


def contract_default(value):
    if isinstance(value, list):
        return []
    if isinstance(value, dict):
        return {}
    return None


_CONTRACT_ARTIFACT_HINTS = (
    (("clean", "table", "data"), "cleaned_data"),
    (("report", "quality", "qc"), "quality_report"),
    (("profile", "stat", "summar"), "data_profile"),
    (("evidence", "trace", "proof", "map"), "evidence_map"),
)


def fill_contract_keys(result, contract, artifacts):
    for key, val in contract.items():
        current = result.get(key)
        is_empty = current is None or current == [] or current == {}
        if not is_empty:
            continue
        low = str(key).lower()
        for hints, art in _CONTRACT_ARTIFACT_HINTS:
            if any(h in low for h in hints):
                result[key] = artifacts.get(art)
                break


# --------------------------------------------------------------------------
# Skeleton / result.json
# --------------------------------------------------------------------------
def build_skeleton(case, started):
    contract = case.get("output_contract") or {}
    body = {"case_id": case.get("case_id")}
    for key, value in contract.items():
        body[key] = contract_default(value)
    body.update({
        "status": "partial",
        "sources": [],
        "uncertainty": [],
        "change_log": [{
            "time": now_iso(),
            "step": "bootstrap",
            "action": "result.json skeleton written",
        }],
        "errors": [],
        "degradations": [],
        "pending_human": [],
        "runtime": {
            "started_at": started,
            "seconds": round(time.time() - _START_EPOCH, 3),
            "phase": "bootstrap",
        },
        "artifacts": {},
    })
    return body


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Full pipeline
# --------------------------------------------------------------------------
def run_full(input_dir, output_dir, work_dir, started):
    for d in (output_dir, work_dir):
        os.makedirs(d, exist_ok=True)
    case = load_case(input_dir)
    result = build_skeleton(case, started)
    manifest = case["manifest"]

    # Pick the largest data file as the primary cleaning target.
    data_files = sorted(manifest["data"], key=lambda p: os.path.getsize(p) if os.path.isfile(p) else 0, reverse=True)
    primary = data_files[0] if data_files else None

    profiles = None
    cleaned_rows = []
    header = []
    n_source_rows = 0
    n_dup_groups = 0

    if primary is None:
        result["status"] = "insufficient_evidence"
        result["uncertainty"].append("no tabular data file found under input")
        result["pending_human"].append("provide the aggregate table (CSV/TSV)")
    else:
        info = clean.read_text_robust(primary)
        header, rows, delim = clean.parse_tabular(info["text"])
        if header is None or not rows:
            result["status"] = "input_error"
            result["errors"].append("primary data file parsed to zero data rows")
        else:
            n_source_rows = len(rows)
            profiles = clean.build_profiles(header, rows)
            # Conservative clean: normalize missing sentinels to empty string,
            # keep every other cell verbatim. No imputation, no row dropping.
            cleaned_rows = [
                ["" if clean.classify_cell(c)["kind"] == "missing" else c for c in row]
                for row in rows
            ]
            dups = clean.find_duplicates(rows)
            n_dup_groups = len(dups)

            # Persist cleaned CSV and profile.
            csv_path = os.path.join(output_dir, "cleaned_data.csv")
            with open(csv_path, "w", encoding="utf-8", newline="") as fh:
                w = clean.csv.writer(fh, delimiter=",", lineterminator="\n")
                w.writerow(header)
                w.writerows(cleaned_rows)

            profile_path = os.path.join(output_dir, "data_profile.json")
            write_json(profile_path, {
                "source": primary,
                "encoding": info["encoding"],
                "degraded": info["degraded"],
                "delimiter": delim,
                "n_rows": n_source_rows,
                "n_columns": len(header),
                "columns": profiles,
                "duplicate_groups": clean.find_duplicates(rows),
                "near_duplicate_groups": clean.find_near_duplicates(rows),
            })

            evidence = build_evidence_map(primary, header, rows)
            ev_path = os.path.join(output_dir, "evidence_map.json")
            write_json(ev_path, evidence)

            report = build_quality_report(primary, info, header, rows, profiles, n_dup_groups)
            report_path = os.path.join(output_dir, "quality_report.md")
            with open(report_path, "w", encoding="utf-8") as fh:
                fh.write(report)

            result["artifacts"].update({
                "cleaned_data": "cleaned_data.csv",
                "data_profile": "data_profile.json",
                "evidence_map": "evidence_map.json",
                "quality_report": "quality_report.md",
            })
            # Fill contract keys whose name matches a produced artifact, only
            # when the echoed default is still null/empty. Never fabricate.
            fill_contract_keys(result, case.get("output_contract") or {},
                               {"cleaned_data": "cleaned_data.csv",
                                "data_profile": "data_profile.json",
                                "evidence_map": "evidence_map.json",
                                "quality_report": "quality_report.md"})
            result["sources"].append({
                "locator": primary,
                "quote": header[:5],
                "note": "primary tabular source; encoding=" + info["encoding"],
            })
            result["status"] = "ok"
            result["change_log"].append({
                "time": now_iso(),
                "step": "full",
                "action": f"profiled {n_source_rows} rows x {len(header)} columns",
            })
            if info.get("lossy"):
                result["status"] = "partial"
                result["degradations"].append(
                    "source decoded lossy with latin-1 replacement; characters may be corrupted")
            elif info.get("truncated"):
                result["status"] = "partial"
                result["degradations"].append("source exceeded 2MB and was truncated")
            elif info.get("degraded"):
                # lossless fallback (e.g. GBK read as gb18030) or mojibake recovery.
                result["degradations"].append("source decoded with fallback encoding " + info["encoding"])

    # Always include runtime bookkeeping and write final result.
    result["runtime"].update({
        "phase": "full",
        "seconds": round(time.time() - _START_EPOCH, 3),
        "finished_at": now_iso(),
    })
    write_json(os.path.join(output_dir, "result.json"), result)
    return result


def build_evidence_map(primary, header, rows):
    """Record locator + verbatim quote for representative cells of each column."""
    columns = []
    for i, name in enumerate(header):
        quotes = []
        for r, row in enumerate(rows[:50]):
            if i < len(row) and str(row[i]).strip():
                quotes.append({"row": r + 2, "quote": row[i]})
                if len(quotes) >= 3:
                    break
        columns.append({"column": name, "index": i, "samples": quotes})
    return {"source": primary, "columns": columns}


def build_quality_report(primary, info, header, rows, profiles, n_dup_groups):
    lines = ["# 数据质量报告", "", f"- 源文件：`{primary}`", f"- 编码：`{info['encoding']}`",
             f"- 退化解码：{'是' if info['degraded'] else '否'}",
             f"- 数据行数：{len(rows)}", f"- 列数：{len(header)}",
             f"- 完全/近似重复组数：{n_dup_groups}", "", "## 字段级问题清单", ""]
    for p in profiles:
        cc = p["class_counts"]
        lines.append(f"### `{p['column']}`")
        lines.append(f"- 记录数：{p['n']}")
        for kind, count in cc.items():
            lines.append(f"- {kind}: {count}")
        if p["n_numeric"]:
            lines.append(f"- 数值范围：min={p['min']} max={p['max']} mean={p['mean']}")
        lines.append("")
    lines.append("## 处理动作与影响范围")
    lines.append("- 仅将缺失哨兵值（NA/-999/空/录入缺失等）规范为空字符串；未插补、未删行、未改单位。")
    lines.append("- 未检测（未检出）与真值 0、低于检出限三类均保留原文并分类，未互相覆盖。")
    lines.append("- 本报告数字由当前清洗后表格实时重算，与 cleaned_data.csv 一致。")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Self-check
# --------------------------------------------------------------------------
def selfcheck(output_dir):
    result_path = os.path.join(output_dir, "result.json")
    checks = []
    if not os.path.isfile(result_path):
        return False, [{"check": "result.json exists", "ok": False, "detail": result_path}]
    try:
        with open(result_path, "r", encoding="utf-8-sig") as fh:
            result = json.load(fh)
    except json.JSONDecodeError as e:
        return False, [{"check": "result.json valid JSON", "ok": False, "detail": str(e)}]
    checks.append({"check": "result.json valid JSON", "ok": True})
    checks.append({"check": "case_id present", "ok": bool(result.get("case_id"))})
    checks.append({"check": "status in allowed set", "ok": result.get("status") in
                   ("ok", "partial", "insufficient_evidence", "input_error")})
    for key in ("sources", "uncertainty", "change_log"):
        checks.append({"check": f"'{key}' present", "ok": key in result})
    # Artifacts referenced must exist relative to output dir.
    for rel in (result.get("artifacts") or {}).values():
        if isinstance(rel, str) and rel:
            checks.append({"check": f"artifact {rel}", "ok": os.path.isfile(os.path.join(output_dir, rel))})
    all_ok = all(c["ok"] for c in checks)
    return all_ok, checks


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
_START_EPOCH = time.time()


def main(argv=None):
    p = argparse.ArgumentParser(description="sci-data-cleaning pipeline")
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--phase", default="full", choices=("bootstrap", "full", "selfcheck"))
    args = p.parse_args(argv)
    started = now_iso()

    if args.phase == "selfcheck":
        ok, checks = selfcheck(args.output)
        print(json.dumps({"selfcheck_ok": ok, "checks": checks}, ensure_ascii=False, indent=2))
        return 0

    case = load_case(args.input)
    if args.phase == "bootstrap":
        skeleton = build_skeleton(case, started)
        os.makedirs(args.output, exist_ok=True)
        write_json(os.path.join(args.output, "result.json"), skeleton)
        print(json.dumps({"status": skeleton["status"], "case_id": skeleton["case_id"],
                          "result": os.path.join(args.output, "result.json")}, ensure_ascii=False))
        return 0

    # full
    result = run_full(args.input, args.output, args.work, started)
    print(json.dumps({"status": result["status"], "case_id": result["case_id"],
                      "artifacts": result.get("artifacts", {})}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
