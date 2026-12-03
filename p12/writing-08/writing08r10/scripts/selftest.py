#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（纯标准库，退出码 0 为通过）。

覆盖：init -> normalize -> reconcile -> validate -> emit 全链路，
以及空目录 / 坏 JSON / 缺输入三种降级场景。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import skill_lib  # noqa: E402


def main() -> int:
    rep = skill_lib.selfcheck()
    print("SELFTEST", "ok" if rep.get("ok") else "FAIL")
    for key in ("tmp",):
        if key in rep:
            print(key, "=", rep[key])
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
