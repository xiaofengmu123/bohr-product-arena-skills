#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 术语库建设 Skill 的交付前自检。

覆盖三组场景：
  1. 最小完整流程（建表 → 装配 → 校验 → 收口），断言产物字段与稳定 ID；
  2. 空输入目录（应写 insufficient_evidence，退出不异常）；
  3. 坏 JSON 输入（应降级为 partial/input_error，退出不异常）；
  4. 确定性：同一工作稿两次装配内容一致。

用法（Skill 根目录下）：

  python3 -B scripts/selftest.py          # 退出码 0 = 通过
  python3 -B scripts/main.py --help       # 入口自检
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _check(name, cond, detail=""):
    if not cond:
        print("FAIL: %s %s" % (name, detail))
        sys.exit(1)
    print("ok: %s" % name)


def main() -> int:
    rep = core_impl.selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if not rep.get("ok"):
        print("SELFTEST FAILED")
        return 1
    print("SELFTEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
