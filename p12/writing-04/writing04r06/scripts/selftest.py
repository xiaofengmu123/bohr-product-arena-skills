#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 为通过。

覆盖：空目录降级、坏 JSON 降级、正常夹具全流程（init → 模拟填写 → validate → merge）。
不依赖任何第三方包，可独立运行：
    python3 scripts/selftest.py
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
