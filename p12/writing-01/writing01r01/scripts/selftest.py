#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检（纯标准库）。

覆盖三种场景：
  1) 正常流程：init → 注入材料/索引/稿件 → evidence → check → merge → 状态提升为 complete
  2) 空输入目录：写合法 result.json，status=insufficient_evidence
  3) 坏 JSON 输入：写合法 result.json，status=input_error

退出码 0 表示全部通过；非 0 表示有场景失败。不产生任何外部文件，全部在临时目录完成。
"""
from __future__ import annotations

import json
import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    report = core_impl.selfcheck()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        print("SELFTEST FAILED", file=sys.stderr)
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
