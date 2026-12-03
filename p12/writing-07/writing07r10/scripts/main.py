#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 写作边界识别 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py scan      --input /input --output /app/output --work /app/work
  python3 scripts/main.py verify    --case /app/work/case_norm.json \
                                    --turn /app/work/turn_model.json \
                                    --response /app/output/response.md --work /app/work
  python3 scripts/main.py report    --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在执行流程中的位置见 SKILL.md。脚本不生成科研正文，只做输入发现、
TDR 骨架落盘、边界一致性校验与报告合并。
"""
from __future__ import annotations

import os
import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main(argv=None) -> int:
    return core_impl.dispatch(argv)


if __name__ == "__main__":
    sys.exit(main())
