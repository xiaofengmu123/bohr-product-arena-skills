#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检入口。

用法（在 Skill 根目录下用相对路径调用）：

  python3 scripts/selftest.py

退出码 0 = 通过；1 = 失败。覆盖空输入、坏 JSON、正常全流程三种场景，
确保 Harness 在缺输入/坏输入时也能拿到合法 result.json 且进程不崩溃。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core  # noqa: E402


def main() -> int:
    rep = core.selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if not rep.get("ok"):
        return 1
    print("selftest: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
