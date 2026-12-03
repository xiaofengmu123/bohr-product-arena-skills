#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（退出码 0 为通过）。

覆盖：正常全流程（init → evidence → check → merge）、空输入、坏 JSON 三种场景。
用 python3 -B scripts/selftest.py 运行。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print("selftest ok=%s" % rep.get("ok"))
    for c in rep.get("checks", []):
        print("  [%s] %s" % ("PASS" if c.get("pass") else "FAIL", c.get("name")))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
