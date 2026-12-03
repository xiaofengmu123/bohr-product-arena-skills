#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具自检（纯标准库），退出码 0 为通过。

覆盖：正常全流程（init → fill → evidence → check → merge → success）、
非法二元判定被捕获、空输入、坏 JSON 四种情况。不生成任何科研内容。
"""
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
        print("SELFTEST FAILED", file=sys.stderr)
        return 1
    print("SELFTEST PASSED: %d steps" % len(rep.get("steps", [])), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
