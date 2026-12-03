#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 为通过。

覆盖三种输入：空输入目录、正常输入全流程、坏 JSON。
不生成正式测试产物，只在临时目录里跑；通过即可交付。
"""
from __future__ import annotations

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
    import json
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        for c in report.get("checks", []):
            if not c.get("ok"):
                print(f"[FAIL] {c['name']}: {c.get('detail', '')}", file=sys.stderr)
        return 1
    print("[PASS] selftest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
