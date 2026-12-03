#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前最小夹具自检（退出码 0 为通过）。

覆盖：正常管线（init → 写中间表示 → check → merge）、坏 JSON、空输入三种路径。
与 `main.py selfcheck` 等价，可独立运行验证。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    report = core_impl.selfcheck()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
