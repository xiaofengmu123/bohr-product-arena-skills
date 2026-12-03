#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（纯标准库，退出码 0 为通过）。

覆盖：完整流程（init→填充→evidence→check→merge→complete）、
空输入目录、坏 JSON。可独立运行，也可由 main.py selfcheck 复用同一实现。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print("selftest ok=%s" % rep.get("ok"))
    for c in rep.get("checks", []):
        print("  [%s] %s" % ("PASS" if c.get("ok") else "FAIL", c.get("name")))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
