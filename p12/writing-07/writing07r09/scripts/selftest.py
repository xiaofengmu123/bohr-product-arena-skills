#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（纯标准库，复用 core_impl.selfcheck）。

用法（Skill 根目录 /skills/weekly-skill 下）：

  python3 -B scripts/selftest.py      # 退出码 0 表示通过

覆盖：空材料目录、正常分类、台账记录、merge、一致性检查五种情况，
不依赖评测案例，不产生任何正式产物。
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
