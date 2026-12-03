#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — Skill 自检与 result.json 契约校验。

只依赖 Python 标准库。

用法:
    python3 -B scripts/selftest.py self
        在临时目录跑 5 类场景（空输入/坏 JSON/缺目录/超大文件/正常），
        全部通过退出码 0，否则 1。
    python3 -B scripts/selftest.py verify --output /app/output/result.json
        校验 result.json 契约，通过退出码 0，否则 1。
"""

import argparse
import json
import os
import shutil
import sys
import tempfile

try:
    import bootstrap
    import compare
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import bootstrap
    import compare

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
REQUIRED_KEYS = ("case_id", "status", "comparison_matrix", "comparability",
                 "conclusions", "sources", "uncertainty", "change_log")


def write_file(path, content, mode="w"):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    if "b" in mode:
        with open(path, mode) as f:
            f.write(content)
    else:
        with open(path, mode, encoding="utf-8") as f:
            f.write(content)


def verify_result(path):
    """校验 result.json；返回 (ok, failures)。"""
    failures = []
    if not os.path.isfile(path):
        return False, ["missing:%s" % path]
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
    except ValueError as e:
        return False, ["bad_json:%s" % e]
    if not isinstance(obj, dict):
        return False, ["not_object"]
    for k in REQUIRED_KEYS:
        if k not in obj:
            failures.append("missing_key:%s" % k)
    if "case_id" in obj and not isinstance(obj["case_id"], str):
        failures.append("case_id_not_string")
    if obj.get("status") not in ALLOWED_STATUS:
        failures.append("bad_status:%r" % obj.get("status"))
    if "sources" in obj and not isinstance(obj["sources"], list):
        failures.append("sources_not_list")
    u = obj.get("uncertainty")
    if isinstance(u, dict):
        for k in ("not_reported", "conflicts", "low_confidence"):
            if k not in u or not isinstance(u[k], list):
                failures.append("uncertainty.%s_missing_or_not_list" % k)
    else:
        failures.append("uncertainty_not_object")
    if "change_log" in obj and not isinstance(obj["change_log"], list):
        failures.append("change_log_not_list")
    return (not failures), failures


def verify_cmd(args):
    ok, failures = verify_result(args.output)
    print("verify: %s (%s)" % ("PASS" if ok else "FAIL", os.path.abspath(args.output)))
    for f in failures:
        print("  - %s" % f)
    return 0 if ok else 1


def _check(name, cond, detail=""):
    if cond:
        print("  [PASS] %s" % name)
        return True
    print("  [FAIL] %s %s" % (name, detail))
    return False


def scenario_empty(tmp):
    inp = os.path.join(tmp, "empty")
    out = os.path.join(tmp, "empty-out")
    work = os.path.join(tmp, "empty-work")
    os.makedirs(inp)
    bootstrap.main(["--input", inp, "--output", out, "--work", work])
    ok, failures = verify_result(os.path.join(out, "result.json"))
    obj = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    return _check("empty_input", ok and obj.get("status") == "insufficient_evidence",
                  "; ".join(failures))


def scenario_bad_json(tmp):
    inp = os.path.join(tmp, "bad")
    out = os.path.join(tmp, "bad-out")
    work = os.path.join(tmp, "bad-work")
    os.makedirs(inp)
    write_file(os.path.join(inp, "case.json"), "{ not valid json")
    bootstrap.main(["--input", inp, "--output", out, "--work", work])
    ok, failures = verify_result(os.path.join(out, "result.json"))
    obj = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    return _check("bad_json", ok and obj.get("status") == "input_error",
                  "; ".join(failures))


def scenario_missing_dir(tmp):
    inp = os.path.join(tmp, "does-not-exist")
    out = os.path.join(tmp, "missing-out")
    work = os.path.join(tmp, "missing-work")
    bootstrap.main(["--input", inp, "--output", out, "--work", work])
    ok, failures = verify_result(os.path.join(out, "result.json"))
    obj = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    return _check("missing_input_dir", ok
                  and obj.get("status") in ("insufficient_evidence", "input_error"),
                  "; ".join(failures))


def scenario_oversize(tmp):
    inp = os.path.join(tmp, "big")
    out = os.path.join(tmp, "big-out")
    work = os.path.join(tmp, "big-work")
    os.makedirs(inp)
    write_file(os.path.join(inp, "case.json"),
               json.dumps({"case_id": "case-big", "output_contract": {"answer": {}}}))
    write_file(os.path.join(inp, "big.pdf"), b"x" * (3 * 1024 * 1024), "wb")
    write_file(os.path.join(inp, "ok.pdf"), b"%PDF-1.4\nreal-doc", "wb")
    bootstrap.main(["--input", inp, "--output", out, "--work", work])
    manifest = json.load(open(os.path.join(work, "manifest.json"), encoding="utf-8"))
    skipped = any(f.get("kind") == "oversize" for f in manifest["files"])
    return _check("oversize_skipped", skipped
                  and any("oversize_skipped" in d for d in manifest["degradations"]))


def scenario_normal(tmp):
    inp = os.path.join(tmp, "normal-in")
    out = os.path.join(tmp, "normal-out")
    work = os.path.join(tmp, "normal-work")
    os.makedirs(inp)
    write_file(os.path.join(inp, "case.json"),
               json.dumps({"case_id": "case-001",
                           "output_contract": {"answer": {}}}))
    write_file(os.path.join(inp, "task.md"), "# 比较两篇论文\n")
    write_file(os.path.join(inp, "comparison-workorder.json"),
               json.dumps({"documents": ["p1.pdf", "p2.pdf"],
                           "fields": ["metric", "pollutant"]}))
    write_file(os.path.join(inp, "p1.pdf"), b"%PDF-1.4\npaper-one", "wb")
    write_file(os.path.join(inp, "p2.pdf"), b"%PDF-1.4\npaper-two", "wb")

    bootstrap.main(["--input", inp, "--output", out, "--work", work])
    manifest = json.load(open(os.path.join(work, "manifest.json"), encoding="utf-8"))
    ids = manifest["corpus_ids"]
    extracts = [
        {"source_document_id": ids[0], "paragraph_id": "p1.col1.b3", "page": 1,
         "field": "pollutant", "value": "methylene blue", "unit": None,
         "quote": "degradation of methylene blue", "status": "reported"},
        {"source_document_id": ids[0], "paragraph_id": "p1.col1.b3", "page": 1,
         "field": "metric", "value": "degradation efficiency", "unit": None,
         "quote": "the degradation efficiency reached 91.5%", "status": "reported"},
        {"source_document_id": ids[0], "paragraph_id": "p1.col1.b3", "page": 1,
         "field": "units", "value": "%", "unit": "%",
         "quote": "91.5%", "status": "reported"},
        {"source_document_id": ids[0], "paragraph_id": "p1.col2.b1", "page": 2,
         "field": "conclusion", "value": "effective degradation", "unit": None,
         "quote": "the catalyst effectively degrades the dye",
         "direction": "positive", "status": "reported"},
        {"source_document_id": ids[1], "paragraph_id": "p2.col1.b2", "page": 1,
         "field": "pollutant", "value": "methyl orange", "unit": None,
         "quote": "removal of methyl orange", "status": "reported"},
        {"source_document_id": ids[1], "paragraph_id": "p2.col1.b2", "page": 1,
         "field": "metric", "value": "degradation efficiency", "unit": None,
         "quote": "degradation efficiency of 87.0%", "status": "reported"},
        {"source_document_id": ids[1], "paragraph_id": "p2.col1.b2", "page": 1,
         "field": "units", "value": "%", "unit": "%",
         "quote": "87.0%", "status": "reported"},
        {"source_document_id": ids[1], "paragraph_id": "p2.col2.b5", "page": 2,
         "field": "conclusion", "value": "moderate removal", "unit": None,
         "quote": "moderate removal was observed",
         "direction": "positive", "status": "reported"},
    ]
    ext_path = os.path.join(work, "extracts.jsonl")
    with open(ext_path, "w", encoding="utf-8") as f:
        for r in extracts:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    write_file(os.path.join(work, "answers.json"),
               json.dumps({"answer": {"summary": "synthetic selftest answer"}}))

    rc = compare.run(inp, out, work, ext_path, os.path.join(work, "answers.json"))
    ok, failures = verify_result(os.path.join(out, "result.json"))
    obj = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    matrix_ok = isinstance(obj.get("comparison_matrix"), list)
    noncomp = obj.get("comparability", {}).get("pollutant", {}).get("status")
    return _check("normal_pipeline", rc == 0 and ok and matrix_ok
                  and noncomp == "noncomparable", "; ".join(failures)
                  + " pollutant=%s" % noncomp)


def self_cmd():
    base = tempfile.mkdtemp(prefix="scidoccompare-selftest-")
    print("selftest dir: %s" % base)
    checks = [
        scenario_empty(base),
        scenario_bad_json(base),
        scenario_missing_dir(base),
        scenario_oversize(base),
        scenario_normal(base),
    ]
    passed = sum(1 for c in checks if c)
    print("selftest: %d/%d passed" % (passed, len(checks)))
    shutil.rmtree(base, ignore_errors=True)
    return 0 if passed == len(checks) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Skill 自检与 result.json 校验")
    sub = ap.add_subparsers(dest="cmd")

    p_self = sub.add_parser("self", help="运行内置自检场景")
    p_self.set_defaults(func=lambda a: self_cmd())

    p_verify = sub.add_parser("verify", help="校验 result.json")
    p_verify.add_argument("--output", default=bootstrap.DEFAULT_OUTPUT + "/result.json")
    p_verify.set_defaults(func=lambda a: verify_cmd(a))

    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
