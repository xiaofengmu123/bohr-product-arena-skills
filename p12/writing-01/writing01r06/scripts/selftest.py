#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 提交前最小夹具自检。

退出码 0 表示通过；非 0 表示有检查失败（并打印失败原因）。
覆盖：正常全流程 / 空输入目录 / 坏 JSON，均要求写合法 result.json 且不崩溃。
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
        print(f"SELFTEST FAILED: {rep.get('error')}", file=sys.stderr)
        return 1
    print(f"SELFTEST OK: {', '.join(rep.get('checks', []))}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
