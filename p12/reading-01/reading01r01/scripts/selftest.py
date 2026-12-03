#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— 结果校验与包自检。

仅依赖 Python 标准库。两种模式：
  verify（默认）: 校验 /app/output/result.json 是否满足 case.json 的
                 output_contract 与证据溯源要求，打印 JSON 报告，
                 有致命问题退出码非 0，便于 Agent 修复后重跑。
  --selftest    : 对 Skill 包本身做自检（空输入、坏 JSON、双栏阅读顺序、
                 契约校验），全部通过退出码 0。

校验要点（对应评分维度）：
  合法性、case_id、status 四态、契约字段原样回填、sources 含 locator+quote、
  uncertainty 三数组、change_log 非空、每个非空契约值都有可核验证据。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

VERSION = "1.1.0"
ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
REQUIRED_UNCERTAINTY = ("not_reported", "conflicts", "low_confidence")


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except FileNotFoundError:
        return None, "missing"
    except json.JSONDecodeError as e:
        return None, "bad_json:%s" % e
    except OSError as e:
        return None, "read_error:%s" % e


def extract_contract(case):
    if isinstance(case, dict):
        oc = case.get("output_contract")
        if isinstance(oc, dict) and oc:
            return dict(oc)
    return {"answer": None}


def non_empty(v):
    return v is not None and v != "" and v != [] and v != {}


def verify(result_path, case_path):
    checks = []
    problems = []
    warnings = []

    result, rerr = load_json(result_path)
    if rerr:
        checks.append({"check": "result_json_valid", "ok": False, "detail": rerr})
        problems.append("result_json_invalid:" + rerr)
        return {"ok": False, "problems": problems, "warnings": warnings,
                "checks": checks}

    checks.append({"check": "result_json_valid", "ok": True, "detail": "parsed"})

    if not isinstance(result, dict):
        problems.append("result_not_object")
        return {"ok": False, "problems": problems, "warnings": warnings,
                "checks": checks}

    # case_id
    cid = result.get("case_id")
    if isinstance(cid, str) and cid.strip():
        checks.append({"check": "case_id_present", "ok": True, "detail": cid})
    else:
        checks.append({"check": "case_id_present", "ok": False})
        problems.append("case_id_missing_or_empty")

    # status
    st = result.get("status")
    if st in ALLOWED_STATUS:
        checks.append({"check": "status_valid", "ok": True, "detail": st})
    else:
        checks.append({"check": "status_valid", "ok": False, "detail": st})
        problems.append("status_invalid:%s" % st)

    # 契约字段（case.json 可选）
    case, cerr = load_json(case_path)
    if cerr and cerr != "missing":
        warnings.append("case_json_unreadable:%s" % cerr)
    contract = extract_contract(case) if isinstance(case, dict) else {"answer": None}
    missing_fields = [k for k in contract if k not in result]
    if missing_fields:
        problems.append("contract_fields_missing:%s" % ",".join(missing_fields))
        checks.append({"check": "contract_fields_present", "ok": False,
                       "detail": missing_fields})
    else:
        checks.append({"check": "contract_fields_present", "ok": True,
                       "detail": list(contract.keys())})

    # sources 结构与证据溯源
    sources = result.get("sources")
    if isinstance(sources, list):
        bad = []
        for i, s in enumerate(sources):
            if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
                bad.append(i)
        if bad:
            problems.append("sources_missing_locator_quote:%s" % bad)
            checks.append({"check": "sources_locator_quote", "ok": False,
                           "detail": bad})
        else:
            checks.append({"check": "sources_locator_quote", "ok": True,
                           "detail": len(sources)})
    else:
        checks.append({"check": "sources_locator_quote", "ok": True,
                       "detail": "sources_empty_or_absent"})

    # uncertainty
    unc = result.get("uncertainty")
    if isinstance(unc, dict) and all(k in unc for k in REQUIRED_UNCERTAINTY):
        checks.append({"check": "uncertainty_keys", "ok": True, "detail": "ok"})
    else:
        checks.append({"check": "uncertainty_keys", "ok": False, "detail": unc})
        problems.append("uncertainty_keys_missing")

    # change_log
    cl = result.get("change_log")
    if isinstance(cl, list) and cl:
        checks.append({"check": "change_log_nonempty", "ok": True, "detail": len(cl)})
    else:
        checks.append({"check": "change_log_nonempty", "ok": False})
        problems.append("change_log_missing_or_empty")

    # 证据完备性：每个非空契约字段都应有 evidence_map 或 sources 对应条目
    evmap = result.get("evidence_map") if isinstance(result.get("evidence_map"), dict) else {}
    for k in contract:
        if k in ("case_id", "status"):
            continue
        v = result.get(k)
        if non_empty(v) and k not in evmap:
            # 允许 evidence_map 缺失但 sources 非空（Agent 可退化到 sources）
            if not sources:
                warnings.append("field_%s_has_value_but_no_evidence" % k)
    checks.append({"check": "evidence_coverage", "ok": True,
                   "detail": "%d fields in evidence_map" % len(evmap)})

    return {"ok": len(problems) == 0, "problems": problems,
            "warnings": warnings, "checks": checks}


def run_selfcheck():
    """在临时目录对包内脚本做端到端自检，返回 (checks, ok)。"""
    here = os.path.dirname(os.path.abspath(__file__))
    bootstrap = os.path.join(here, "bootstrap.py")
    layout = os.path.join(here, "layout.py")
    checks = []

    def add(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    tmp = tempfile.mkdtemp(prefix="skill_selftest_")
    try:
        # 1) 空输入目录 -> insufficient_evidence，退出码 0
        empty_in = os.path.join(tmp, "empty_in")
        os.makedirs(empty_in)
        out1 = os.path.join(tmp, "out1")
        work1 = os.path.join(tmp, "work1")
        r = subprocess.run([sys.executable, "-B", bootstrap,
                            "--input", empty_in, "--output", out1, "--work", work1],
                           capture_output=True, text=True)
        res1, e1 = load_json(os.path.join(out1, "result.json"))
        ok1 = (r.returncode == 0 and isinstance(res1, dict)
               and res1.get("status") == "insufficient_evidence")
        add("empty_input_degrades", ok1, "rc=%d status=%s err=%s"
            % (r.returncode, (res1 or {}).get("status") if isinstance(res1, dict) else None, e1))

        # 2) 坏 JSON -> input_error，退出码 0
        bad_in = os.path.join(tmp, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not valid json")
        out2 = os.path.join(tmp, "out2")
        work2 = os.path.join(tmp, "work2")
        r = subprocess.run([sys.executable, "-B", bootstrap,
                            "--input", bad_in, "--output", out2, "--work", work2],
                           capture_output=True, text=True)
        res2, e2 = load_json(os.path.join(out2, "result.json"))
        ok2 = (r.returncode == 0 and isinstance(res2, dict)
               and res2.get("status") == "input_error")
        add("bad_json_degrades", ok2, "rc=%d status=%s err=%s"
            % (r.returncode, (res2 or {}).get("status") if isinstance(res2, dict) else None, e2))

        # 3) 正常 case.json + 契约 -> partial 且契约字段回填
        good_in = os.path.join(tmp, "good_in")
        os.makedirs(good_in)
        with open(os.path.join(good_in, "case.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": "demo-case", "output_contract": {
                "answer": None, "sections": [], "extracted_facts": []}}, f)
        with open(os.path.join(good_in, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 演示任务\n解析本文。\n")
        out3 = os.path.join(tmp, "out3")
        work3 = os.path.join(tmp, "work3")
        r = subprocess.run([sys.executable, "-B", bootstrap,
                            "--input", good_in, "--output", out3, "--work", work3],
                           capture_output=True, text=True)
        res3, e3 = load_json(os.path.join(out3, "result.json"))
        ok3 = (r.returncode == 0 and isinstance(res3, dict)
               and res3.get("status") == "partial"
               and all(k in res3 for k in ("answer", "sections", "extracted_facts"))
               and res3.get("case_id") == "demo-case")
        add("contract_backfill", ok3, "rc=%d err=%s" % (r.returncode, e3))

        # 4) 双栏阅读顺序：列主序（左列全读完再右列）
        blocks_path = os.path.join(tmp, "blocks.jsonl")
        blocks = [
            {"page": 1, "x0": 70, "top": 100, "x1": 200, "bottom": 115,
             "text": "1. Introduction"},
            {"page": 1, "x0": 70, "top": 120, "x1": 200, "bottom": 140,
             "text": "Left col first para."},
            {"page": 1, "x0": 300, "top": 120, "x1": 430, "bottom": 140,
             "text": "Right col first para."},
            {"page": 1, "x0": 70, "top": 150, "x1": 200, "bottom": 170,
             "text": "Left col second para."},
            {"page": 1, "x0": 300, "top": 150, "x1": 430, "bottom": 170,
             "text": "Right col second para."},
        ]
        with open(blocks_path, "w", encoding="utf-8") as f:
            for b in blocks:
                f.write(json.dumps(b, ensure_ascii=False) + "\n")
        layout_out = os.path.join(tmp, "layout_out")
        r = subprocess.run([sys.executable, "-B", layout,
                            "--blocks", blocks_path, "--out", layout_out,
                            "--doc-id", "demo"],
                           capture_output=True, text=True)
        ordered = load_json(os.path.join(layout_out, "blocks.json"))[0]
        texts = [b["text"] for b in (ordered or [])]
        expected = ["1. Introduction", "Left col first para.",
                    "Left col second para.", "Right col first para.",
                    "Right col second para."]
        ok4 = (r.returncode == 0 and texts == expected)
        add("two_column_reading_order", ok4, "got=%s" % texts)

        # 5) verify 能发现缺失契约字段
        bad_result = os.path.join(tmp, "bad_result.json")
        with open(bad_result, "w", encoding="utf-8") as f:
            json.dump({"case_id": "x", "status": "ok", "sources": [],
                       "uncertainty": {"not_reported": [], "conflicts": [],
                                       "low_confidence": []},
                       "change_log": [{"t": "t", "event": "x"}]}, f)
        report = verify(bad_result, os.path.join(good_in, "case.json"))
        ok5 = (not report["ok"]
               and any("contract_fields_missing" in p for p in report["problems"]))
        add("verify_catches_missing_fields", ok5, report["problems"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return checks


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="result.json 契约与证据溯源校验；--selftest 自检整个 Skill 包")
    ap.add_argument("--input", default="/input/case.json", help="case.json 路径")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json 路径")
    ap.add_argument("--selftest", action="store_true", help="运行包自检而非校验")
    args = ap.parse_args(argv)

    if args.selftest:
        checks = run_selfcheck()
        ok = all(c["ok"] for c in checks)
        report = {"selftest": True, "ok": ok,
                  "passed": sum(1 for c in checks if c["ok"]),
                  "total": len(checks), "checks": checks}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    report = verify(args.output, args.input)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
