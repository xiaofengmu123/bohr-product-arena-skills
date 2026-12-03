#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — result.json 结构/证据校验 + 降级场景自检。

用法:
  python3 -B scripts/selftest.py --input /input --output /app/output --work /app/work [--full]

默认: 校验 /app/output/result.json（对照 /input/case.json 的契约），打印通过项/问题；
      存在必须修复的问题时退出码 2（供 Agent 修复后重跑），否则 0。
--full: 额外在临时目录跑 bootstrap 的空输入/坏 JSON/缺 case.json 三场景，
        并做 calibrate 线性/对数标定冒烟测试，全部断言通过才退出码 0。

仅标准库。
"""

import argparse
import json
import math
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bootstrap  # noqa: E402
import calibrate  # noqa: E402

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")


def _reconfigure_stdio():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
REQUIRED_KEYS = ("case_id", "status", "artifacts", "sources", "uncertainty",
                 "pending_human", "change_log")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def check_result(result_path, contract_fields):
    problems = []
    warnings = []
    try:
        result = load_json(result_path)
    except (OSError, ValueError) as exc:
        return None, [{"check": "result.json", "problem": "不可读/非 JSON: %s" % exc}], []

    for key in REQUIRED_KEYS:
        if key not in result:
            problems.append({"check": "required_key", "problem": "缺少 %s" % key})

    if "case_id" in result:
        if not isinstance(result["case_id"], str) or not result["case_id"].strip():
            problems.append({"check": "case_id", "problem": "case_id 非空字符串"})

    if "status" in result:
        if result["status"] not in ALLOWED_STATUS:
            problems.append({"check": "status", "problem": "status 非法: %r" % result["status"]})

    for field in contract_fields:
        if field not in result:
            problems.append({"check": "contract_field", "problem": "缺契约字段 %s" % field})

    if "sources" in result:
        if not isinstance(result["sources"], list):
            problems.append({"check": "sources", "problem": "sources 非数组"})
        else:
            for i, s in enumerate(result["sources"]):
                if not isinstance(s, dict):
                    problems.append({"check": "sources", "problem": "sources[%d] 非对象" % i})
                    continue
                if not s.get("locator"):
                    problems.append({"check": "sources", "problem": "sources[%d] 缺 locator" % i})
                if not s.get("quote"):
                    problems.append({"check": "sources", "problem": "sources[%d] 缺 quote" % i})

    if "uncertainty" in result:
        u = result["uncertainty"]
        if not isinstance(u, dict):
            problems.append({"check": "uncertainty", "problem": "uncertainty 非对象"})
        else:
            for k in UNCERTAINTY_KEYS:
                if k not in u or not isinstance(u.get(k), list):
                    problems.append({"check": "uncertainty", "problem": "uncertainty.%s 非数组" % k})

    if "pending_human" in result and not isinstance(result["pending_human"], list):
        problems.append({"check": "pending_human", "problem": "pending_human 非数组"})

    if "change_log" in result:
        if not isinstance(result["change_log"], list) or not result["change_log"]:
            problems.append({"check": "change_log", "problem": "change_log 空/非数组"})

    if "artifacts" in result and not isinstance(result["artifacts"], dict):
        problems.append({"check": "artifacts", "problem": "artifacts 非对象"})

    # 完整性：status=ok 时契约字段不得为 null
    if result.get("status") == "ok" and contract_fields:
        for field in contract_fields:
            if field in result and result[field] is None:
                problems.append({"check": "completeness",
                                 "problem": "status=ok 但字段 %s 为 null" % field})

    # 证据完整性提示（非阻断）：ok/partial 下 sources 为空是警告
    if result.get("status") in ("ok", "partial") and not result.get("sources"):
        warnings.append("status=%s 但 sources 为空，关键结论应回填 locator+quote"
                        % result.get("status"))

    return result, problems, warnings


def run_bootstrap_scenario(base, name, setup):
    """在临时目录构造场景，跑 bootstrap，返回 result.json。"""
    root = os.path.join(base, name)
    os.makedirs(root, exist_ok=True)
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(inp, exist_ok=True)
    setup(inp)
    rc = bootstrap.main(["--input", inp, "--output", out, "--work", work,
                         "--now", "2026-12-04T00:00:00+00:00"])
    assert rc == 0, "bootstrap 退出码非 0: %d" % rc
    return load_json(os.path.join(out, "result.json"))


def scenario_empty(inp):
    pass  # 空输入目录


def scenario_bad_json(inp):
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")


def scenario_missing_case(inp):
    # 有材料（最小 PNG 头）但缺 case.json
    with open(os.path.join(inp, "figure.png"), "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)


def check_calibrate_linear():
    req = {
        "image": {"width": 1200, "height": 900},
        "axes": {
            "x": {"type": "linear", "unit": "mV",
                  "anchors": [{"pixel": 100, "data": 0}, {"pixel": 1100, "data": 10}]},
            "y1": {"type": "linear", "unit": "a.u.",
                   "anchors": [{"pixel": 800, "data": 0}, {"pixel": 100, "data": 1}]},
        },
        "points": [{"pixel": [600, 450], "label": "mid"}],
    }
    out = calibrate.process(req)
    ax = out["axes"]["x"]
    assert abs(ax["m"] - 0.01) < 1e-9, ax
    assert abs(ax["c"] - (-1.0)) < 1e-9, ax  # data = 0.01*pixel - 1
    p = out["points"][0]
    assert abs(p["data"]["x"] - 5.0) < 1e-9, p
    assert abs(p["data"]["y1"] - 0.5) < 1e-9, p
    assert p["residual_px"] is not None and p["residual_px"] < 1e-6, p
    return out


def check_calibrate_log():
    req = {
        "image": {"width": 1000, "height": 800},
        "axes": {
            "x": {"type": "log", "unit": "Hz",
                  "anchors": [{"pixel": 0, "data": 1}, {"pixel": 1000, "data": 1000}]},
        },
        "points": [{"pixel": [500, 400]}],
    }
    out = calibrate.process(req)
    p = out["points"][0]
    # x: coord=500, log10 span 0..3 => log10(data)=1.5 => data≈31.6228
    assert abs(p["data"]["x"] - (10 ** 1.5)) < 1e-4, p
    return out


def run_full(base):
    checks = {}
    checks["empty_input"] = run_bootstrap_scenario(base, "empty", scenario_empty)
    checks["bad_json"] = run_bootstrap_scenario(base, "badjson", scenario_bad_json)
    checks["missing_case"] = run_bootstrap_scenario(base, "missingcase", scenario_missing_case)

    assert checks["empty_input"]["status"] == "insufficient_evidence", checks["empty_input"]
    assert checks["bad_json"]["status"] == "input_error", checks["bad_json"]
    assert checks["missing_case"]["status"] == "input_error", checks["missing_case"]

    for name, r in checks.items():
        assert r.get("case_id"), name
        assert "sources" in r and "uncertainty" in r and "change_log" in r, name

    check_calibrate_linear()
    check_calibrate_log()
    return checks


def main(argv=None):
    _reconfigure_stdio()
    parser = argparse.ArgumentParser(description="科研图表 Skill 自检")
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    parser.add_argument("--full", action="store_true", help="额外跑降级场景与标定冒烟测试")
    args = parser.parse_args(argv)

    contract_fields = []
    case_json = os.path.join(args.input, "case.json")
    if os.path.isfile(case_json):
        try:
            case = json.loads(open(case_json, "r", encoding="utf-8-sig").read())
            contract_fields, _raw = bootstrap.extract_contract(case)
        except (OSError, ValueError):
            contract_fields = []

    result_path = os.path.join(args.output, "result.json")
    result, problems, warnings = check_result(result_path, contract_fields)

    if result is None:
        print("FAIL: result.json 不可读/非 JSON（%s）" % result_path)
        return 2

    print("result.json: case_id=%s status=%s contract_fields=%d"
          % (result.get("case_id"), result.get("status"), len(contract_fields)))
    for w in warnings:
        print("  [warn] %s" % w)
    for p in problems:
        print("  [fix ] %s" % p["problem"])

    if args.full:
        tmp = tempfile.mkdtemp(prefix="sci-fig-selftest-")
        try:
            checks = run_full(tmp)
            print("full selftest: empty=%s badjson=%s missing_case=%s calibrate=linear+log OK"
                  % (checks["empty_input"]["status"], checks["bad_json"]["status"],
                     checks["missing_case"]["status"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    if problems:
        print("selftest: %d problem(s) to fix" % len(problems))
        return 2
    print("selftest: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
