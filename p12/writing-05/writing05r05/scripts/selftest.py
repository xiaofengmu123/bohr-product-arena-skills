#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（确定性、无网络）。退出码 0 表示通过。

覆盖：空目录 / 正常骨架落盘 / 台账校验 / 防御性审计 / merge 收口 / 结果字段完整性。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def test_empty_input():
    import tempfile
    base = tempfile.mkdtemp(prefix="discussion_empty_")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)
    r = core_impl.bootstrap_result(inp, out, work)
    assert r.get("status") == "insufficient_evidence", r
    final = core_impl.load_json(os.path.join(out, "result.json"))
    assert final and final.get("status") == "insufficient_evidence"
    return "empty-input ok"


def test_full_flow():
    core_impl.selfcheck()  # 已在 selfcheck 中覆盖 full flow
    return "full-flow ok"


def main():
    checks = []
    try:
        checks.append(test_empty_input())
    except Exception as e:  # noqa: BLE001
        print("FAIL empty-input:", repr(e))
        return 1
    rep = core_impl.selfcheck()
    if not rep.get("ok"):
        print("FAIL selfcheck:", json.dumps(rep, ensure_ascii=False, indent=2))
        return 1
    checks.append(test_full_flow())
    print("selftest passed:", "; ".join(checks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
