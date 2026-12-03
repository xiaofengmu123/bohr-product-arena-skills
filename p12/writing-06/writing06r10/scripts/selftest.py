#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 为通过。

覆盖五类输入：空输入目录、坏 JSON、正常全流程（happy path）、悬空锚点、误删必要限定。
全部在临时目录运行，不生成正式测试产物，不冒充任何案例答案。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

import core_impl  # noqa: E402


def main() -> int:
    report = core_impl.selfcheck()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        for c in report.get("checks", []):
            if not c.get("ok"):
                print("[FAIL] %s: %s" % (c["name"], c.get("detail", "")), file=sys.stderr)
        return 1
    print("[PASS] selftest", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
