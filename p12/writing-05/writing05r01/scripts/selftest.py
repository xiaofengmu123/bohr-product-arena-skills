#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（纯标准库，退出码 0 为通过）。

覆盖：空输入降级、正常 init、正文+evidence_map 写入、audit、check、merge、
result.json 字段完整性与状态诚实性。不依赖外部案例，不预写正式评测产物。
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
