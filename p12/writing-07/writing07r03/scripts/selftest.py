#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检（纯标准库，退出码 0 表示通过）。

覆盖：正常夹具 init→check→merge→complete、两次 init 字节级一致（确定性）、
空输入目录、坏 JSON、缺输入目录。与 main.py selfcheck 走同一实现，保证唯一事实来源。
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
    print(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True))
    if rep.get("ok"):
        print("SELFTEST PASS")
        return 0
    print("SELFTEST FAIL", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
