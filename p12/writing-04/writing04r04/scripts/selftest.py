#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 表示通过。

覆盖：init 骨架落盘 → 模拟填写判断 → evidence 溯源校验 → check 一致性 →
merge 收口。同时验证空目录/坏 JSON 不崩溃并写出诚实状态（见 selfcheck 额外断言，
这里在 core_impl.selfcheck 内完成）。可在 Skill 根目录用相对路径运行：

  python3 scripts/selftest.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print(rep)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
