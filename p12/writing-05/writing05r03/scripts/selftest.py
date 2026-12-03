#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（复用 core_impl.selfcheck）。

覆盖：正常夹具全流程、正文零标注检测、空输入、坏 JSON、缺输入、确定性（同输入 +
SKILL_RUN_TS 两次产物字节一致）。退出码 0 表示通过。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    import json
    print(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
