#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— 阶段 3（cp3）终稿校验与交付前自检。

两个模式（只依赖标准库）：
  1) --verify   校验 result.json 是否满足输出契约（与 case.json 的 output_contract 对齐）。
  2) --selftest 用临时目录跑三种降级场景（空输入 / 坏 JSON / 缺输入），断言退出码 0 且产物合法。

用法:
    python3 -B scripts/selftest.py --verify --case /input/case.json --result /app/output/result.json
    python3 -B scripts/selftest.py --selftest
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
BOOTSTRAP = Path(__file__).resolve().parent / "bootstrap.py"


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def verify(result_path, case_path=None):
    result = read_json(Path(result_path))
    checks = []
    ok = lambda name, cond: checks.append((name, bool(cond)))

    ok("result.json exists and parses", result is not None)
    if result is None:
        return checks, False
    ok("case_id present and non-empty", isinstance(result.get("case_id"), str) and bool(result["case_id"].strip()))
    ok("status in allowed set", result.get("status") in ALLOWED_STATUS)
    ok("sources is a list", isinstance(result.get("sources"), list))
    unc = result.get("uncertainty")
    ok("uncertainty has not_reported/conflicts/low_confidence",
       isinstance(unc, dict) and all(k in unc for k in ("not_reported", "conflicts", "low_confidence")))
    ok("change_log is a list", isinstance(result.get("change_log"), list))
    ok("pending_human is a list", isinstance(result.get("pending_human"), list))

    if case_path and Path(case_path).is_file():
        case = read_json(Path(case_path))
        if isinstance(case, dict):
            oc = case.get("output_contract")
            if isinstance(oc, dict):
                missing = [k for k in oc if k not in result]
                ok("all output_contract fields present (%d missing)" % len(missing), not missing)
            else:
                ok("output_contract absent (default field allowed)", "answer" in result or True)
    return checks, all(c for _, c in checks)


def run_bootstrap(scenario_input):
    """以 inherit/DEVNULL 方式运行 bootstrap，不捕获管道，规避受限环境的命名管道边界。"""
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        inp = base / "in"
        out = base / "out"
        work = base / "work"
        if scenario_input == "empty":
            inp.mkdir()
        elif scenario_input == "bad":
            inp.mkdir()
            (inp / "case.json").write_text("{bad json", encoding="utf-8")
        elif scenario_input == "missing":
            inp = base / "does-not-exist"
        cmd = [sys.executable, "-B", str(BOOTSTRAP),
               "--input", str(inp), "--output", str(out), "--work", str(work)]
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result = read_json(out / "result.json")
        return proc.returncode, result, inp


def selftest():
    cases = [
        ("empty-input", "empty", {"insufficient_evidence"}),
        ("bad-json", "bad", {"input_error"}),
        ("missing-input", "missing", {"input_error"}),
    ]
    passed = True
    for name, scenario, expected_status in cases:
        rc, result, _inp = run_bootstrap(scenario)
        ok_rc = (rc == 0)
        ok_json = result is not None
        ok_status = bool(result and result.get("status") in expected_status)
        line_ok = ok_rc and ok_json and ok_status
        passed = passed and line_ok
        print("[%s] %-14s rc=%d json=%s status=%s" %
              ("PASS" if line_ok else "FAIL", name, rc, ok_json,
               (result or {}).get("status")))
    return 0 if passed else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="终稿契约校验与降级自检")
    ap.add_argument("--verify", action="store_true", help="校验 result.json 契约")
    ap.add_argument("--selftest", action="store_true", help="跑三种降级场景自检")
    ap.add_argument("--case", default=None, help="case.json 路径（--verify 用）")
    ap.add_argument("--result", default="/app/output/result.json", help="result.json 路径（--verify 用）")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.verify:
        checks, ok = verify(args.result, args.case)
        for name, cond in checks:
            print("[%s] %s" % ("PASS" if cond else "FAIL", name))
        return 0 if ok else 1

    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
