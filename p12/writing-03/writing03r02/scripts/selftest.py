#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 科研保真改写 Skill 的交付自检（纯标准库）。

在 Skill 根目录执行：python3 -B scripts/selftest.py
退出码 0 = 通过；非 0 = 失败（打印失败项）。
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
        failed = [k for k, v in rep.get("cases", {}).items() if not v.get("ok")]
        print("SELFTEST FAILED: %s" % ", ".join(failed), file=sys.stderr)
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
