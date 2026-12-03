#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（纯标准库）。

在 Skill 根目录下运行：
  python3 -B scripts/selftest.py

覆盖：正常流程（scan -> 模型填充 TDR -> verify -> report）、空目录、坏 JSON 三种
情况；退出码 0 表示全部通过。不写任何正式测试产物到 /app/output。
"""
from __future__ import annotations

import os
import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    for c in rep.get("checks", []):
        flag = "PASS" if c.get("ok") else "FAIL"
        print("[%s] %s" % (flag, c.get("name")))
        if not c.get("ok"):
            print("      ", c.get("detail"))
    print("ok=%s" % rep.get("ok"))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
