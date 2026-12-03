#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（纯标准库）。

在 Skill 根目录下用相对路径调用：
  python3 scripts/selftest.py

通过内置夹具跑完 init → check → merge 全流程；退出码 0 表示通过，1 表示失败。
与 `python3 scripts/main.py selfcheck` 等价，二者均复用 core_impl.selfcheck()。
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
