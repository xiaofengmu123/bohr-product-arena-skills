#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检，退出码 0 表示通过。

覆盖：init（含空输入/坏 JSON 降级）、evidence 逐字校验、check 一致性、
merge 合并与状态判定。不依赖真实 /input、/app/output，全部在临时目录完成。
"""
from __future__ import annotations

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print("selfcheck:", "PASS" if rep.get("ok") else "FAIL")
    for line in rep.get("checks", []):
        print(" -", line)
    if not rep.get("ok"):
        print("error:", rep.get("error"))
        return 1

    # 额外验证 main.py --help 退出码 0
    try:
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "main.py"), "--help"],
            capture_output=True, timeout=30,
        )
        if proc.returncode != 0:
            print("main.py --help 退出码 %d" % proc.returncode)
            return 1
    except (OSError, subprocess.SubprocessError) as exc:
        print("无法运行 main.py --help:", exc)
        return 1
    print("main.py --help: exit 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
