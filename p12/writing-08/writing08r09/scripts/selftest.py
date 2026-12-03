#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（仅标准库）。

在 Skill 根目录运行：python3 -B scripts/selftest.py
通过条件：空输入、坏 JSON、正常夹具全流程三路检查全部为 True，退出码 0。
不依赖 /input、/app 等运行时路径，使用临时目录，可离线运行。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
