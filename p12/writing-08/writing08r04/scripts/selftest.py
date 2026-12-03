#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（退出码 0 为通过）。

在 Skill 根目录下运行：
  python3 -B scripts/selftest.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print("selftest:", "PASS" if rep.get("ok") else "FAIL")
    for name, ok in rep.get("checks", []):
        print(f"  [{'x' if ok else ' '}] {name}")
    if rep.get("detail"):
        print("detail:", rep["detail"])
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
