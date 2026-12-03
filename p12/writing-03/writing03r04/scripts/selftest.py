#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检。退出码 0 表示通过。

覆盖：空目录、坏 JSON、完整夹具（init → evidence → check → merge → 合法 result.json）。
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
