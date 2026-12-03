#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 为通过。

校验：空目录降级、正常全流程、坏 JSON 容错。只用标准库。
"""
from __future__ import annotations

import json
import os
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _tmp():
    import tempfile
    return tempfile.mkdtemp(prefix="termlib_selftest_")


def case_empty_input():
    """空输入目录：退出码 0，写 insufficient_evidence，不抛异常。"""
    base = _tmp()
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)
    rep = core_impl.bootstrap_result(inp, out, work)
    result, st, _ = core_impl.read_json(os.path.join(out, "result.json"))
    ok = (st == "ok" and result.get("status") == "insufficient_evidence"
          and result.get("case_id") is not None)
    return ok, rep


def case_bad_json():
    """坏 JSON case.json：写 input_error，不抛异常。"""
    base = _tmp()
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# task")
    rep = core_impl.bootstrap_result(inp, out, work)
    result, st, _ = core_impl.read_json(os.path.join(out, "result.json"))
    ok = (st == "ok" and result.get("status") in ("partial", "input_error"))
    return ok, rep


def case_full_flow():
    """正常全流程 selfcheck。"""
    rep = core_impl.selfcheck()
    return rep.get("ok"), rep


def main() -> int:
    results = {}
    for name, fn in (("empty_input", case_empty_input),
                     ("bad_json", case_bad_json),
                     ("full_flow", case_full_flow)):
        try:
            ok, detail = fn()
            results[name] = {"ok": ok, "detail": detail}
        except Exception as e:  # noqa: BLE001
            results[name] = {"ok": False, "error": repr(e)}

    print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    return 0 if all(r["ok"] for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
