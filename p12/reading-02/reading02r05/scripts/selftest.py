#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— 交付前自检与运行时输出契约校验（纯标准库）。

默认（无参数）在临时目录构建五个场景并断言：
  1. 空输入目录  -> insufficient_evidence 且 result.json 合法；
  2. 坏 JSON      -> input_error 且 result.json 合法；
  3. 缺输入目录  -> 仍写合法骨架，不崩溃；
  4. 正常契约    -> 契约键逐一对齐到顶层且 verify_contract 通过；
  5. 保留键冲突  -> 契约原值保存在 result.contract。
运行时阶段 3 用 `--verify-contract --case case.json --result result.json`。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bootstrap  # noqa: E402

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
UNCERTAINTY_KEYS = ["not_reported", "conflicts", "low_confidence", "extraction_failed"]


def verify_contract(case_path: str, result_path: str):
    """校验 result.json 的结构与契约对齐。返回 (ok, messages)。"""
    msgs = []
    if not os.path.isfile(result_path):
        return False, ["missing result: %s" % result_path]
    try:
        with open(result_path, "r", encoding="utf-8-sig", errors="replace") as f:
            result = json.load(f)
    except Exception as exc:
        return False, ["result.json not valid JSON: %s" % exc]
    if not isinstance(result, dict):
        return False, ["result.json must be a JSON object"]

    contract = dict(bootstrap.DEFAULT_CONTRACT)
    if os.path.isfile(case_path):
        try:
            with open(case_path, "r", encoding="utf-8-sig", errors="replace") as f:
                case = json.load(f)
            c = case.get("output_contract") if isinstance(case, dict) else None
            if isinstance(c, dict) and c:
                contract = c
        except Exception as exc:
            msgs.append("case.json unreadable (contract assumed default): %s" % exc)

    if "case_id" not in result:
        msgs.append("missing envelope field: case_id")
    if result.get("status") not in ALLOWED_STATUS:
        msgs.append("status invalid or missing: %r" % result.get("status"))
    if not isinstance(result.get("sources"), list):
        msgs.append("sources must be a list")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict) or not s.get("locator") or not s.get("quote"):
                msgs.append("sources[%d] missing locator/quote" % i)
    unc = result.get("uncertainty")
    if not isinstance(unc, dict) or any(k not in unc or not isinstance(unc.get(k), list) for k in UNCERTAINTY_KEYS):
        msgs.append("uncertainty must contain 4 list keys: %s" % ",".join(UNCERTAINTY_KEYS))
    if not isinstance(result.get("pending_human"), list):
        msgs.append("pending_human must be a list")
    if not isinstance(result.get("change_log"), list) or not result["change_log"]:
        msgs.append("change_log must be a non-empty list")
    if "limitations" not in result:
        msgs.append("missing limitations")

    for key in contract.keys():
        if key in bootstrap.RESERVED:
            if key not in result.get("contract", {}):
                msgs.append("contract key %r must be preserved in result.contract" % key)
        else:
            if key not in result:
                msgs.append("contract key %r missing from result.json top level" % key)
    return (not msgs), msgs


def _write(path: str, text: str):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _load(root: str) -> dict:
    with open(os.path.join(root, "result.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def scenario_empty(tmp: str) -> str:
    root = os.path.join(tmp, "empty")
    os.makedirs(root)
    bootstrap.run(root, os.path.join(tmp, "empty_out"), os.path.join(tmp, "empty_work"))
    rr = _load(os.path.join(tmp, "empty_out"))
    assert rr["status"] == "insufficient_evidence", rr["status"]
    return "empty input -> insufficient_evidence + legal JSON"


def scenario_bad_json(tmp: str) -> str:
    root = os.path.join(tmp, "badjson")
    os.makedirs(root)
    _write(os.path.join(root, "case.json"), "{not valid json")
    bootstrap.run(root, os.path.join(tmp, "badjson_out"), os.path.join(tmp, "badjson_work"))
    rr = _load(os.path.join(tmp, "badjson_out"))
    assert rr["status"] == "input_error", rr["status"]
    return "bad JSON -> input_error + legal JSON"


def scenario_missing_input(tmp: str) -> str:
    missing = os.path.join(tmp, "does_not_exist")
    bootstrap.run(missing, os.path.join(tmp, "mi_out"), os.path.join(tmp, "mi_work"))
    rr = _load(os.path.join(tmp, "mi_out"))
    assert rr["status"] == "insufficient_evidence", rr["status"]
    return "missing input dir -> insufficient_evidence (no crash)"


def scenario_contract_roundtrip(tmp: str) -> str:
    root = os.path.join(tmp, "roundtrip")
    os.makedirs(root)
    contract = {"chart_type": "", "axes": {}, "series": [], "data_points": None, "conclusion": ""}
    _write(os.path.join(root, "case.json"), json.dumps({"case_id": "c1", "output_contract": contract}))
    with open(os.path.join(root, "fig.png"), "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    bootstrap.run(root, os.path.join(tmp, "roundtrip_out"), os.path.join(tmp, "roundtrip_work"))
    rr = _load(os.path.join(tmp, "roundtrip_out"))
    for key in contract:
        assert key in rr, "missing contract key %s" % key
    assert rr["case_id"] == "c1", rr["case_id"]
    assert rr["status"] == "partial", rr["status"]
    ok, msgs = verify_contract(os.path.join(root, "case.json"), os.path.join(tmp, "roundtrip_out", "result.json"))
    assert ok, msgs
    return "contract roundtrip -> all keys aligned + verify PASS"


def scenario_key_collision(tmp: str) -> str:
    root = os.path.join(tmp, "collision")
    os.makedirs(root)
    contract = {"status": "chart_ok", "sources": "raw_text"}
    _write(os.path.join(root, "case.json"), json.dumps({"case_id": "c2", "output_contract": contract}))
    bootstrap.run(root, os.path.join(tmp, "collision_out"), os.path.join(tmp, "collision_work"))
    rr = _load(os.path.join(tmp, "collision_out"))
    assert rr["status"] in ALLOWED_STATUS, rr["status"]
    assert rr["contract"]["status"] == "chart_ok", rr["contract"]
    assert rr["contract"]["sources"] == "raw_text", rr["contract"]
    return "reserved-key collision -> preserved in result.contract"


SCENARIOS = [
    scenario_empty,
    scenario_bad_json,
    scenario_missing_input,
    scenario_contract_roundtrip,
    scenario_key_collision,
]


def run_selftest() -> int:
    tmp = tempfile.mkdtemp(prefix="selftest_")
    failures = []
    try:
        for fn in SCENARIOS:
            name = fn.__name__
            try:
                desc = fn(tmp)
                print("[PASS] %s: %s" % (name, desc))
            except Exception as exc:
                failures.append((name, str(exc)))
                print("[FAIL] %s: %s" % (name, exc))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print("\n%d scenario(s) failed" % len(failures))
        return 1
    print("\nall selftest scenarios passed")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="selftest / 输出契约校验")
    p.add_argument("--verify-contract", action="store_true",
                   help="校验 result.json 与 case.json output_contract 的对齐")
    p.add_argument("--case", default="/input/case.json", help="case.json 路径")
    p.add_argument("--result", default="/app/output/result.json", help="result.json 路径")
    args = p.parse_args(argv)
    if args.verify_contract:
        ok, msgs = verify_contract(args.case, args.result)
        for m in msgs:
            print("[CHECK] %s" % m)
        print("contract verification: %s" % ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    return run_selftest()


if __name__ == "__main__":
    sys.exit(main())
