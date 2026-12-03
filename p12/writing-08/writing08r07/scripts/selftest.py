#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交/交付前自检入口（最小夹具全流程）。

用法（在 Skill 根目录 /skills/weekly-skill 下）：

  python3 -B scripts/selftest.py

退出码 0 表示全部夹具通过；非 0 表示存在失败夹具。覆盖：空输入、坏 JSON、
缺输入、超大文件、最小可运行案例全流程、重复运行确定性。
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
