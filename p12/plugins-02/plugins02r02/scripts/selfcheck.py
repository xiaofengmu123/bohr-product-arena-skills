#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""产物自检（sci-research-collaboration 步骤 5）。

校验 /app/output/result.json 是否符合输出契约，逐条打印勾选清单并映射到评分维度。
退出码：0=通过或仅有警告；1=存在关键失败（result.json 缺失/坏 JSON/缺 case_id/status 非法/缺关键字段）。
仅依赖 Python 标准库。
"""
import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from discover import load_json, read_text_bytes

REQUIRED_KEYS = ("case_id", "status", "task_type", "artifacts", "evidence_map",
                 "disagreements", "decisions", "contributions", "sources",
                 "uncertainty", "pending_human", "limitations", "change_log",
                 "runtime", "errors", "degradations", "warnings")
STATUS_ALLOWED = ("ok", "partial", "insufficient_evidence", "input_error")
BASELINE_KEYS = ("status", "sources", "uncertainty", "change_log")


def check_artifact_openable(path):
    p = Path(path)
    if not p.exists():
        return False, "missing"
    if not p.is_file():
        return False, "not_file"
    suffix = p.suffix.lower()
    data = p.read_bytes()
    if len(data) == 0:
        return False, "empty"
    if suffix in (".md", ".json", ".csv", ".txt", ".yaml", ".yml"):
        try:
            data.decode("utf-8")
            return True, "text_ok"
        except UnicodeDecodeError:
            return True, "text_nonutf8"
    if suffix == ".svg":
        try:
            ET.parse(str(p))
            return True, "svg_parse_ok"
        except ET.ParseError:
            return False, "svg_bad"
    if suffix == ".pdf":
        return data[:5] == b"%PDF-", "pdf_header_ok"
    if suffix in (".docx", ".xlsx", ".pptx"):
        return data[:2] == b"PK", "zip_header_ok"
    return True, "unknown_type"


def main(argv=None):
    ap = argparse.ArgumentParser(description="产物自检")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--input", default="/input")
    args = ap.parse_args(argv)

    out_dir = Path(args.output)
    result_path = out_dir / "result.json"
    checks = []  # (label, ok, detail)
    critical = 0

    def add(label, ok, detail=""):
        checks.append((label, bool(ok), detail))
        return bool(ok)

    if not result_path.exists():
        add("result.json 存在", False, "missing")
        for label, ok, detail in checks:
            print(("[PASS] " if ok else "[FAIL] ") + label + ("  " + detail if detail else ""))
        print("CRITICAL: result.json 缺失")
        return 1

    result, err = load_json(result_path)
    add("result.json 为合法 JSON", result is not None, err or "")
    if result is None:
        print("CRITICAL: result.json 无法解析：%s" % err)
        return 1

    add("case_id 非空", bool(result.get("case_id")))
    add("status 合法", result.get("status") in STATUS_ALLOWED,
        "got=%s" % result.get("status"))
    missing = [k for k in REQUIRED_KEYS if k not in result]
    add("关键字段齐全", not missing, "missing=" + ",".join(missing) if missing else "")
    add("status/sources/uncertainty/change_log 齐备",
        all(k in result for k in BASELINE_KEYS))

    # output_contract 回填核验
    case_data = None
    case_path = Path(args.input) / "case.json"
    if case_path.exists():
        case_data, _ = load_json(case_path)
    if isinstance(case_data, dict) and isinstance(case_data.get("output_contract"), dict):
        oc = case_data["output_contract"]
        missing_oc = [k for k in oc.keys() if k not in result]
        add("output_contract 全键回填", not missing_oc,
            "missing=" + ",".join(missing_oc) if missing_oc else "")
    else:
        add("output_contract 回填（题目未提供，跳过）", True, "no_contract")

    add("change_log 非空", bool(result.get("change_log")))
    rt = result.get("runtime") or {}
    secs = rt.get("seconds", 0)
    add("runtime 记录", isinstance(rt, dict) and "seconds" in rt,
        "seconds=%.1f" % float(secs) if isinstance(secs, (int, float)) else "")
    if isinstance(secs, (int, float)) and secs > 900:
        add("时间预算 ≤900s", False, "%.1f s 超限（警告，不阻断）" % secs)
    else:
        add("时间预算 ≤900s", True, "")

    # 证据映射
    ev = result.get("evidence_map", [])
    ev_ok = isinstance(ev, list)
    if ev_ok:
        bad = [i for i, x in enumerate(ev)
               if not isinstance(x, dict) or not x.get("locator") or not x.get("quote")]
        add("evidence_map 每项有 locator+quote", not bad,
            "bad=%d/%d" % (len(bad), len(ev)) if bad else "n=%d" % len(ev))
        unverified = [x for x in ev if isinstance(x, dict) and x.get("verified") is False]
        add("evidence quote 逐字可查", not unverified,
            "unverified=%d" % len(unverified) if unverified else "all_verified")
    else:
        add("evidence_map 为列表", False, "type=%s" % type(ev).__name__)

    # artifacts 存在且可打开
    arts = result.get("artifacts", [])
    art_fail = []
    for a in arts:
        rel = a.get("path") if isinstance(a, dict) else None
        if not rel:
            art_fail.append("no_path")
            continue
        ok, detail = check_artifact_openable(out_dir / rel)
        if not ok:
            art_fail.append("%s(%s)" % (rel, detail))
    add("artifacts 真实存在且可打开", not art_fail,
        "fail=" + ",".join(art_fail) if art_fail else "n=%d" % len(arts))

    # 评分维度自评（提示，不硬性判分）
    rubric = [
        ("科研问题与插件价值(30)", bool(result.get("sources")) and bool(result.get("task_type"))),
        ("解决问题/新增能力(15)", bool(result.get("contributions")) or bool(ev)),
        ("解决问题/结果可靠(15)", result.get("status") in ("ok", "partial") and not art_fail),
        ("真实使用/实际使用(20)", bool(result.get("contributions"))),
        ("真实使用/实际改善(20)", bool(result.get("change_log"))),
    ]

    for label, ok, detail in checks:
        print(("[PASS] " if ok else "[FAIL] ") + label + ("  " + detail if detail else ""))
    print("\n评分维度映射：")
    for label, ok in rubric:
        print("  %s%s %s" % ("[ ]" if not ok else "[x]", " 满足线索" if ok else " 需补材料", label))

    critical += sum(1 for _, ok, _ in checks if not ok)
    print("\n结论：%d 个失败项（含警告）。" % critical)
    return 0 if critical == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
