#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""evidence.py —— 证据溯源强化：细粒度 evidence_map 的规范化、覆盖检查与字段四态计算。

用法:
    python3 -B scripts/evidence.py normalize --output /app/output/result.json
    python3 -B scripts/evidence.py check --input /input/case.json --output /app/output/result.json
    python3 -B scripts/evidence.py states --input /input/case.json --output /app/output/result.json

evidence_map 每条证据（references/evidence-schema.md）必须能让结论回到材料逐字片段：
    claim_id / claim / scope / provenance / locator / quote / confidence / status
可带数值与对比字段：value / unit / tolerance / paper_value / reproduced_value / deviation /
within_tolerance / attribution / source_file / source_type / page / claim_field。

仅依赖 Python 标准库。确定性：排序与去重稳定。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

PROVENANCES = ("paper_declared", "code_inferred", "self_set", "not_reported", "experiment_measured", "ocr")
STATUSES = ("reported", "not_reported", "source_conflict", "extraction_failed", "pending_human")
CONFIDENCES = ("high", "medium", "low")
SCOPES = ("parameter", "metric", "material", "environment", "code", "data", "license",
          "dependency", "result", "conclusion", "method", "other")

REQUIRED = ("claim_id", "claim", "scope", "provenance", "locator", "quote", "confidence", "status")
SCALAR_NUMERIC_KEYS = ("tolerance", "paper_value", "deviation")


def _is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_number_container(x):
    """value 允许标量、数值列表或数值字典（两份方法对比）。"""
    if _is_number(x):
        return True
    if isinstance(x, list):
        return all(_is_number(i) for i in x)
    if isinstance(x, dict):
        return all(_is_number(v) for v in x.values())
    return False


def load_json(path: str):
    if not os.path.isfile(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return json.load(fh)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None


def save_json(path: str, obj) -> str | None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return None
    except OSError as exc:
        return "write_failed: %s" % exc


def normalize_entry(e):
    """补齐缺失键、规范枚举值，返回 (entry, problems)。"""
    if not isinstance(e, dict):
        return None, ["entry_not_object"]
    out = dict(e)
    problems = []
    for k in REQUIRED:
        if k not in out or out[k] in (None, ""):
            if k in ("claim_id",):
                problems.append("missing_claim_id")
            elif k in ("quote",):
                out[k] = ""
            elif k in ("locator",):
                out[k] = ""
            else:
                problems.append("missing_%s" % k)
    if out.get("scope") not in SCOPES:
        problems.append("invalid_scope=%s" % out.get("scope"))
    if out.get("provenance") not in PROVENANCES:
        problems.append("invalid_provenance=%s" % out.get("provenance"))
    if out.get("status") not in STATUSES:
        problems.append("invalid_status=%s" % out.get("status"))
    if out.get("confidence") not in CONFIDENCES:
        problems.append("invalid_confidence=%s" % out.get("confidence"))
    for k in SCALAR_NUMERIC_KEYS:
        if k in out and out[k] is not None and not _is_number(out[k]):
            problems.append("non_numeric_%s" % k)
    if "value" in out and out.get("value") is not None and not _is_number_container(out["value"]):
        problems.append("non_numeric_value")
    return out, problems


def normalize(result):
    """规范化 result：sources/evidence_map 成 list，证据排序去重，返回 (result, problems)。"""
    problems = []
    if not isinstance(result, dict):
        return result, ["result_not_object"]
    if not isinstance(result.get("sources"), list):
        result["sources"] = []
    if not isinstance(result.get("evidence_map"), list):
        result["evidence_map"] = []
    if not isinstance(result.get("uncertainty"), dict):
        result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    for k in ("not_reported", "conflicts", "low_confidence"):
        if not isinstance(result["uncertainty"].get(k), list):
            result["uncertainty"][k] = []
    if not isinstance(result.get("pending_human"), list):
        result["pending_human"] = []
    if not isinstance(result.get("change_log"), list):
        result["change_log"] = []

    seen = set()
    cleaned = []
    for e in result["evidence_map"]:
        entry, probs = normalize_entry(e)
        if entry is None:
            problems.extend(probs)
            continue
        problems.extend(probs)
        cid = entry.get("claim_id")
        if cid in seen:
            problems.append("duplicate_claim_id=%s" % cid)
            continue
        seen.add(cid)
        cleaned.append(entry)
    cleaned.sort(key=lambda x: (str(x.get("scope") or ""), str(x.get("claim_id") or "")))
    result["evidence_map"] = cleaned
    # sources 去重（按 locator+quote 组合）
    src_seen = set()
    src_clean = []
    for s in result["sources"]:
        key = (str(s.get("locator") or ""), str(s.get("quote") or ""))
        if key in src_seen:
            continue
        src_seen.add(key)
        src_clean.append(s)
    result["sources"] = src_clean
    return result, problems


def coverage_fields(entry):
    """返回该证据支持的契约字段名集合。"""
    fields = set()
    cf = entry.get("claim_field")
    if isinstance(cf, str) and cf:
        fields.add(cf)
    if isinstance(cf, list):
        fields.update(str(x) for x in cf if x)
    claim = str(entry.get("claim") or "")
    # claim 直接等于某字段名或显式包含 field: 标记
    fields.add(claim)
    return fields


def compute_states(contract, result):
    """按契约字段计算四态。返回 {field: state}。"""
    states = {}
    covered = set()
    for e in result.get("evidence_map", []):
        covered.update(coverage_fields(e))
    not_reported = set(result.get("uncertainty", {}).get("not_reported", []))
    pending = set(result.get("pending_human", []))
    conflicts = set()
    for e in result.get("evidence_map", []):
        if e.get("status") == "source_conflict":
            conflicts.update(coverage_fields(e))
    for field in contract:
        if field in conflicts:
            states[field] = "source_conflict"
        elif field in covered:
            states[field] = "reported"
        elif field in pending:
            states[field] = "pending_human"
        elif field in not_reported:
            states[field] = "not_reported"
        else:
            states[field] = "missing"
    return states


def check_coverage(contract, result):
    """返回 (ok, uncovered, states, problems)。uncovered 是既无证据又未显式声明的字段。"""
    problems = []
    states = compute_states(contract, result)
    uncovered = [f for f, s in states.items() if s == "missing"]
    # 每条证据溯源完整性：reported/source_conflict 必须有非空 locator 与 quote
    for e in result.get("evidence_map", []):
        if e.get("status") in ("reported", "source_conflict"):
            if not str(e.get("locator") or "").strip():
                problems.append("no_locator:%s" % e.get("claim_id"))
            if not str(e.get("quote") or "").strip():
                problems.append("no_quote:%s" % e.get("claim_id"))
    return (len(uncovered) == 0 and not problems), uncovered, states, problems


def cmd_normalize(args):
    result = load_json(args.output)
    if result is None:
        print("ERROR: result.json 不存在或无法解析: %s" % args.output, file=sys.stderr)
        return 2
    result, problems = normalize(result)
    err = save_json(args.output, result)
    if err:
        print("ERROR: %s" % err, file=sys.stderr)
        return 2
    print(json.dumps({"normalized": True, "problems": problems,
                      "evidence_count": len(result.get("evidence_map", []))}, ensure_ascii=False))
    return 0


def cmd_check(args):
    case = load_json(args.input)
    result = load_json(args.output)
    if result is None:
        print("ERROR: result.json 不存在或无法解析: %s" % args.output, file=sys.stderr)
        return 2
    contract = {}
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        contract = case["output_contract"]
    else:
        contract = {"answer": None}
    result, probs = normalize(result)
    ok, uncovered, states, problems = check_coverage(contract, result)
    problems = probs + problems
    report = {
        "ok": ok,
        "uncovered_fields": uncovered,
        "field_states": states,
        "problems": problems,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def cmd_states(args):
    case = load_json(args.input)
    result = load_json(args.output)
    if result is None:
        print("ERROR: result.json 不存在: %s" % args.output, file=sys.stderr)
        return 2
    contract = {}
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        contract = case["output_contract"]
    else:
        contract = {"answer": None}
    print(json.dumps(compute_states(contract, result), ensure_ascii=False, indent=2))
    return 0


def run(argv):
    parser = argparse.ArgumentParser(
        prog="evidence.py",
        description="evidence_map 规范化、覆盖检查与字段四态计算。")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_norm = sub.add_parser("normalize", help="规范化 evidence_map/sources 并写回 result.json")
    p_norm.add_argument("--output", default="/app/output/result.json")
    p_check = sub.add_parser("check", help="检查契约字段覆盖与证据溯源完整性（退出码 0=通过）")
    p_check.add_argument("--input", default="/input/case.json")
    p_check.add_argument("--output", default="/app/output/result.json")
    p_states = sub.add_parser("states", help="输出契约字段四态")
    p_states.add_argument("--input", default="/input/case.json")
    p_states.add_argument("--output", default="/app/output/result.json")
    args = parser.parse_args(argv)
    if args.cmd == "normalize":
        return cmd_normalize(args)
    if args.cmd == "check":
        return cmd_check(args)
    if args.cmd == "states":
        return cmd_states(args)
    return 2


def main():
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
