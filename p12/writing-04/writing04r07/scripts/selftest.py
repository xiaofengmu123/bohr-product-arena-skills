#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检入口（退出码 0 为通过）。

等价于 `python3 scripts/main.py selfcheck`，供提交前独立执行：

  python3 -B scripts/selftest.py
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if not rep.get("ok"):
        print("SELFTEST FAILED", file=sys.stderr)
        return 1
    print("SELFTEST OK", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
