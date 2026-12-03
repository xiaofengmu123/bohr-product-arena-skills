#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检入口（纯标准库，退出码 0 表示通过）。

覆盖五种鲁棒性场景：空输入目录、坏 JSON、正常最小案例、记录+合并全流程、
同轮决策幂等。所有夹具在临时目录中构造，不触碰真实输入。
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
