#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检（纯标准库）。

在 Skill 根目录运行：

  python3 scripts/selftest.py

退出码 0 表示通过；覆盖空输入、坏 JSON、正常全流程三种情况。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    report = core_impl.selfcheck()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        failed = [r["name"] for r in report.get("results", []) if not r.get("ok")]
        print("FAILED scenarios:", failed, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
