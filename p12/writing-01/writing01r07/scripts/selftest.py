#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检入口。

在 Skill 根目录下执行：

  python3 -B scripts/selftest.py

退出码 0 表示通过；非 0 表示有场景未通过。只依赖 Python 标准库。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print("selftest result:", "PASS" if rep.get("ok") else "FAIL")
    for c in rep.get("checks", []):
        mark = "PASS" if c.get("pass") else "FAIL"
        print("  [%s] %s -> %s" % (mark, c.get("name"), c.get("detail")))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
