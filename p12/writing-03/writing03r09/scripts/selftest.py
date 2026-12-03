#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检（纯标准库），退出码 0 表示通过。

覆盖四种情况：正常全流程、空输入目录、坏 JSON、缺输入目录。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def main() -> int:
    rep = C.selfcheck()
    print("SELFTEST", "PASS" if rep.get("ok") else "FAIL")
    for name, ok in rep.get("cases", {}).items():
        print("  %-16s %s" % (name, "ok" if ok else "FAIL"))
    if rep.get("detail"):
        print(rep["detail"])
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
