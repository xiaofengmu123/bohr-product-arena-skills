#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 为通过。

复用一个纯内存夹具，跑通 init -> (模拟 Agent 落盘) -> evidence -> check -> merge
全流程，并额外验证空输入目录与坏 JSON 两种降级场景。不写任何真实案例产物，
只验证脚本管线可运行、状态诚实、证据链校验正确。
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
