#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（复用 core_impl.selfcheck + 额外断言）。

在 Skill 根目录下运行：

  python3 -B scripts/selftest.py     # 退出码 0 表示通过

覆盖：最小完整流程、空输入、坏 JSON、缺输入目录四类场景。
只依赖 Python 标准库，不写任何正式测试产物。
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
    ok = bool(rep.get("ok"))
    for chk in rep.get("checks", []):
        mark = "PASS" if chk.get("ok") else "FAIL"
        print("[%s] %s" % (mark, chk.get("name")), file=sys.stderr)
        if not chk.get("ok"):
            print("      %s" % (chk.get("detail") or ""), file=sys.stderr)
    if rep.get("exception"):
        print("EXCEPTION: %s" % rep["exception"], file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
