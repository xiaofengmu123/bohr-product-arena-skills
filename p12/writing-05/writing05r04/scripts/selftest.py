#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — discussion-drafting Skill 最小夹具自检。

运行：python3 -B scripts/selftest.py
退出码 0 表示通过（bootstrap / audit / check / finalize / 空输入 / 坏 JSON 全链路）。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print("selfcheck:", "OK" if rep.get("ok") else "FAILED")
    for err in rep.get("errors", []):
        print(" -", err)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
