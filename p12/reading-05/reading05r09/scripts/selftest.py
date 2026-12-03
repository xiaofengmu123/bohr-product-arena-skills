#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest: 交付前自检脚本（仅标准库）。

运行：
  python3 -B scripts/selftest.py

退出码 0 表示全部通过。覆盖：MathML->LaTeX 保真、安全求值、公式目录抽取、
坏 XML 降级、空输入目录降级、合成案例端到端。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main
import formula_core as fc


def run():
    failures = fc.selftest_core()
    failures.extend(main.selftest())
    if failures:
        print("selftest FAILED (%d)" % len(failures))
        for f in failures:
            print("  -", f)
        return 1
    print("selftest ok")
    return 0


if __name__ == "__main__":
    sys.exit(run())
