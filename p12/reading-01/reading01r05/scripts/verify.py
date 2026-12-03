#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 结果自检与 Skill 包自测。

两种模式：
  1. verify（默认）: 校验 result.json 与 case.json 的 output_contract 逐一对齐，
     检查字段四态、证据锚点、change_log、状态合法性与 sources 结构。
     通过退出码 0，问题清单按严重度输出到 stdout/stderr，非 0 表示需修复。
  2. selftest（--selftest）: 在临时目录构造空输入、坏 JSON、缺输入、正常输入
     四种样本，实际运行 bootstrap.py / layout.py，并对正常样本跑 verify，
     全部通过退出码 0。用于证明脚本在目标环境可运行。

仅依赖 Python 标准库。确定性检查：键序固定、无随机成分。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime

LEGAL_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
LEGAL_STATES = ("reported", "not_reported", "source_conflict", "extraction_failed", "pending")
REQUIRED_TOP = ("case_id", "status", "field_states", "sources", "uncertainty",
                "pending_human", "change_log", "runtime")


def _load(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:  # 容错 BOM
            return json.load(f)
    except (ValueError, OSError) as exc:
        return {"_load_error": str(exc)}


def verify_result(result, contract, case_id_expected=None):
    """返回问题列表；空列表表示通过。"""
    issues = []
    if not isinstance(result, dict):
        issues.append("E: result is not a JSON object")
        return issues
    if "_load_error" in result:
        issues.append("E: result.json unreadable: %s" % result["_load_error"])
        return issues

    for k in REQUIRED_TOP:
        if k not in result:
            issues.append("E: missing top-level field %r" % k)

    if result.get("status") not in LEGAL_STATUS:
        issues.append("E: illegal status %r" % result.get("status"))
    if not isinstance(result.get("case_id"), str) or not result["case_id"]:
        issues.append("E: case_id missing or not a non-empty string")
    if case_id_expected is not None and result.get("case_id") != case_id_expected:
        issues.append("E: case_id %r != expected %r" % (result.get("case_id"), case_id_expected))

    # 契约字段逐一对齐。
    contract_keys = sorted(contract.keys()) if isinstance(contract, dict) else []
    top_keys = set(result.keys()) - set(REQUIRED_TOP) - {"errors", "degradations", "limitations"}
    if contract_keys:
        missing = [k for k in contract_keys if k not in result]
        if missing:
            issues.append("E: contract fields missing in result: %s" % missing)
        if "field_states" in result and isinstance(result["field_states"], dict):
            fs_keys = set(result["field_states"].keys())
            for k in contract_keys:
                if k not in fs_keys:
                    issues.append("E: field_states missing contract field %r" % k)
            extra_fs = fs_keys - set(contract_keys)
            if extra_fs:
                issues.append("E: field_states has non-contract keys: %s" % sorted(extra_fs))

    # 字段四态检查。
    fs = result.get("field_states", {})
    if isinstance(fs, dict):
        for k, v in fs.items():
            if not isinstance(v, dict):
                issues.append("E: field_states[%r] not an object" % k)
                continue
            st = v.get("state")
            if st not in LEGAL_STATES:
                issues.append("E: field %r illegal state %r" % (k, st))
                continue
            if st == "pending":
                # 最终交付不允许残留 pending：契约完整性要求每字段落入四态之一。
                issues.append("E: field %r left in pending state (not finalized)" % k)
                continue
            if st == "reported":
                if k not in result or result.get(k) is None:
                    issues.append("E: field %r state=reported but value is null" % k)
                if not v.get("locators") or not v.get("quotes"):
                    issues.append("W: field %r state=reported lacks locator/quote evidence" % k)
            if st == "source_conflict":
                if not v.get("quotes") or len(v.get("quotes", [])) < 2:
                    issues.append("W: field %r state=source_conflict should carry >=2 quotes" % k)

    # sources 结构。
    sources = result.get("sources", [])
    if not isinstance(sources, list):
        issues.append("E: sources not a list")
    else:
        for s in sources:
            if not isinstance(s, dict):
                issues.append("E: source entry not an object")
                continue
            if not s.get("locator"):
                issues.append("E: source missing locator: %r" % s)

    # uncertainty 结构。
    un = result.get("uncertainty", {})
    if not isinstance(un, dict):
        issues.append("E: uncertainty not an object")
    else:
        for k in ("not_reported", "conflicts", "low_confidence"):
            if k not in un or not isinstance(un[k], list):
                issues.append("E: uncertainty.%s missing or not a list" % k)

    # change_log。
    clog = result.get("change_log", [])
    if not isinstance(clog, list) or not clog:
        issues.append("E: change_log empty or not a list")
    else:
        if clog[0].get("action") != "init":
            issues.append("W: change_log first entry is not init")
        ts = []
        for e in clog:
            if not isinstance(e, dict) or "t" not in e:
                issues.append("E: change_log entry missing timestamp")
                continue
            ts.append(e["t"])
        if ts != sorted(ts):
            issues.append("W: change_log timestamps not monotonic")

    return issues


def verify_main(args):
    contract = {"answer": None}
    case_id_expected = None
    if os.path.isfile(args.input):
        case = _load(args.input)
        if isinstance(case, dict) and "_load_error" not in case:
            contract = case.get("output_contract") or {"answer": None}
            case_id_expected = case.get("case_id") or case.get("id") or case.get("caseId")
    result = _load(args.output)
    issues = verify_result(result, contract, str(case_id_expected) if case_id_expected is not None else None)
    if issues:
        for i in issues:
            print(i)
        errs = [i for i in issues if i.startswith("E:")]
        print("verify: %d issue(s), %d error(s)" % (len(issues), len(errs)))
        return 1 if errs else 0
    print("verify: ok")
    return 0


def _run(cmd, cwd):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def selftest():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    py = sys.executable
    boot = os.path.join(script_dir, "bootstrap.py")
    layout = os.path.join(script_dir, "layout.py")
    verify = os.path.join(script_dir, "verify.py")

    failures = []
    tmp = tempfile.mkdtemp(prefix="sci-pdf-selftest-")

    def case(name, input_dir, expect_status):
        out = os.path.join(tmp, name, "output")
        work = os.path.join(tmp, name, "work")
        os.makedirs(input_dir, exist_ok=True)
        os.makedirs(out, exist_ok=True)
        os.makedirs(work, exist_ok=True)
        rc, so, se = _run([py, "-B", boot, "--input", input_dir, "--output", out, "--work", work], tmp)
        if rc != 0:
            failures.append("%s: bootstrap rc=%d stderr=%s" % (name, rc, se.strip()))
            return
        rpath = os.path.join(out, "result.json")
        if not os.path.isfile(rpath):
            failures.append("%s: result.json not written" % name)
            return
        r = json.load(open(rpath, encoding="utf-8"))
        if r.get("status") != expect_status:
            failures.append("%s: status=%s expected %s" % (name, r.get("status"), expect_status))

    # 1) 空输入。
    d = os.path.join(tmp, "empty", "input")
    os.makedirs(d, exist_ok=True)
    case("empty", d, "insufficient_evidence")

    # 2) 坏 JSON。
    d = os.path.join(tmp, "badjson", "input")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    with open(os.path.join(d, "task.md"), "w", encoding="utf-8") as f:
        f.write("# task\n")
    case("badjson", d, "input_error")

    # 3) 缺 case.json（只有材料）。
    d = os.path.join(tmp, "nocase", "input")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "paper.pdf"), "wb") as f:
        f.write(b"%PDF-1.4\n1 0 obj\nendobj\n%%EOF\n")
    with open(os.path.join(d, "task.md"), "w", encoding="utf-8") as f:
        f.write("# task\n")
    case("nocase", d, "input_error")

    # 4) 正常输入 + 契约字段 + layout + record + verify 全链路。
    d = os.path.join(tmp, "ok", "input")
    out = os.path.join(tmp, "ok", "output")
    work = os.path.join(tmp, "ok", "work")
    os.makedirs(d, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    case_json = {"case_id": "demo-case", "output_contract": {"answer": None, "items": []}}
    with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case_json, f, ensure_ascii=False)
    with open(os.path.join(d, "task.md"), "w", encoding="utf-8") as f:
        f.write("# task\n")
    with open(os.path.join(d, "paper.pdf"), "wb") as f:
        f.write(b"%PDF-1.4\n1 0 obj\nendobj\n%%EOF\n")
    rc, so, se = _run([py, "-B", boot, "--input", d, "--output", out, "--work", work], tmp)
    if rc != 0:
        failures.append("ok: bootstrap rc=%d %s" % (rc, se.strip()))
    # layout 需 blocks.jsonl。
    blocks_path = os.path.join(work, "blocks.jsonl")
    with open(blocks_path, "w", encoding="utf-8") as f:
        f.write('{"page":1,"x0":72.0,"top":72.0,"x1":250.0,"bottom":86.0,"text":"1. Introduction"}\n')
        f.write('{"page":1,"x0":72.0,"top":90.0,"x1":250.0,"bottom":130.0,"text":"We study the \\\\alpha effect with E = mc^2."}\n')
    rc, so, se = _run([py, "-B", layout, "--work", work, "--blocks", blocks_path, "--output", out], tmp)
    if rc != 0:
        failures.append("ok: layout rc=%d %s" % (rc, se.strip()))
    # record 两个字段，覆盖 reported 与 not_reported 两条路径，确保无 pending 残留。
    field = json.dumps({"field": "answer", "value": "alpha effect", "locators": ["p1.col1.b0"], "quotes": ["alpha effect"]})
    rc, so, se = _run([py, "-B", boot, "--record", "--input", d, "--output", out, "--work", work, "--field", field], tmp)
    if rc != 0:
        failures.append("ok: record(answer) rc=%d %s" % (rc, se.strip()))
    field2 = json.dumps({"field": "items", "value": None, "state": "not_reported", "note": "material does not enumerate items"})
    rc, so, se = _run([py, "-B", boot, "--record", "--input", d, "--output", out, "--work", work, "--field", field2], tmp)
    if rc != 0:
        failures.append("ok: record(items) rc=%d %s" % (rc, se.strip()))
    # verify。
    rc, so, se = _run([py, "-B", verify, "--input", os.path.join(d, "case.json"), "--output", os.path.join(out, "result.json")], tmp)
    if rc != 0:
        failures.append("ok: verify rc=%d stdout=%s stderr=%s" % (rc, so.strip(), se.strip()))
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    if r.get("field_states", {}).get("answer", {}).get("state") != "reported":
        failures.append("ok: answer field not reported after record")

    if failures:
        print("selftest: FAIL (%d)" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("selftest: PASS (empty/badjson/nocase/ok verified)")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="verify result.json against output_contract; or --selftest")
    ap.add_argument("--input", default="/input/case.json", help="case.json path")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json path")
    ap.add_argument("--selftest", action="store_true", help="run self-test in a temp dir")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    return verify_main(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("FATAL verify: %s" % exc, file=sys.stderr)
        sys.exit(1)
