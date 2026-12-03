#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检 + 确定性双跑校验（纯标准库）。

退出码 0 表示通过。覆盖：
  1. init → record → evidence → check → merge 全流程；
  2. result.json 契约字段回填与状态提升；
  3. 确定性：同一夹具两次运行 result.json 逐字节一致；
  4. 降级：空输入 → insufficient_evidence、坏 JSON → input_error。

不依赖任何外部文件；可在任意目录运行，验证本 Skill 脚本可独立复现。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def main() -> int:
    rep = core_impl.selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True))
    failed = [c["name"] for c in rep.get("checks", []) if not c["pass"]]
    if failed:
        print("FAILED: " + ", ".join(failed), file=sys.stderr)
        return 1
    print("ok", rep.get("status") if rep.get("status") else "all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
