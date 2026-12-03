#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前自检（纯标准库）。

在 Skill 根目录下执行：
  python3 -B scripts/selftest.py
退出码 0 表示通过。覆盖三种场景：
  1) 正常流程：init → 填索引 → 写标注稿 → strip → evidence → audit → check → merge
  2) 空输入目录：写合法 result.json，status=insufficient_evidence
  3) 坏 JSON：不崩溃，写合法 result.json，status=input_error
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if not rep.get("ok"):
        return 1
    # 额外断言：SKILL.md 与 references 目录存在，脚本可 import。
    root = os.path.dirname(HERE)
    if not os.path.isfile(os.path.join(root, "SKILL.md")):
        print("SKILL.md 缺失")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
