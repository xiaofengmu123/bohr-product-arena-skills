#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检，退出码 0 表示通过。

覆盖：空输入目录、坏 JSON、正常夹具（E01—E08 齐全 + 审计通过 + merge 收口）、
篡改数字被审计拦截。只依赖标准库，与 main.py 共用 core_impl.py。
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
    failed = [c for c in rep.get("checks", []) if not c.get("ok")]
    if not rep.get("ok"):
        print("SELFTEST FAILED: %s" % ", ".join(c["name"] for c in failed), file=sys.stderr)
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
