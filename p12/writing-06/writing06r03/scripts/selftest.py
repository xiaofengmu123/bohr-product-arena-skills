#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（含确定性：同一夹具跑两遍结果一致）。

用法（在 Skill 根目录 /skills/weekly-skill 下）：
  python3 scripts/selftest.py
退出码 0 表示通过；非 0 表示存在未通过项。

只使用标准库，不依赖任何外部资源，不预写正式测试产物。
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
    if not rep.get("ok"):
        print("SELFTEST FAILED", file=sys.stderr)
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
