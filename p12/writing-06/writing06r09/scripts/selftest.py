#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检，退出码 0 表示通过。

覆盖：空输入、坏 JSON、好夹具全流程、悬空标记、误删阴性结果。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as ci  # noqa: E402


def main() -> int:
    rep = ci.selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
