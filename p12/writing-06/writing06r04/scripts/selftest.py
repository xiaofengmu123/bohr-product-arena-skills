#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 为通过。

覆盖：正常全流程（bootstrap -> validate -> check -> merge 升 complete）、
空输入降级 insufficient_evidence、坏 JSON 降级 input_error。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    if rep.get("ok"):
        print("SELFTEST OK", rep.get("steps"))
        return 0
    print("SELFTEST FAIL", rep)
    return 1


if __name__ == "__main__":
    sys.exit(main())
