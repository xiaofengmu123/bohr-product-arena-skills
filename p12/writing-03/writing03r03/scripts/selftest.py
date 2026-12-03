#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检（仅 Python 标准库）。

覆盖场景：
1. 正常输入：init 落盘骨架 → evidence/check 通过 → 退出码 0；
2. 确定性：同一输入两次 init 得到字节相同的 target_index.json；
3. 空输入 / 坏 JSON / 缺输入：均写合法 result.json，不抛异常，状态诚实。

用法（在 Skill 根目录下用相对路径调用）：
  python3 scripts/selftest.py
退出码 0 表示通过，非 0 表示失败。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _main():
    tmp = tempfile.mkdtemp(prefix="faithful_rewrite_selftest_")
    checks = []
    try:
        # 1) 正常全流程 + 确定性（复用 core_impl.selfcheck）
        rep = core_impl.selfcheck()
        checks.append(("full_pipeline", bool(rep.get("ok")), rep))

        # 2) 空输入目录
        empty_in = os.path.join(tmp, "empty_in")
        empty_out = os.path.join(tmp, "empty_out")
        empty_work = os.path.join(tmp, "empty_work")
        os.makedirs(empty_in)
        boot = core_impl.bootstrap_result(empty_in, empty_out, empty_work)
        r = core_impl.read_json_safe(os.path.join(empty_out, "result.json"))
        checks.append((
            "empty_input",
            bool(r and r.get("status") == "insufficient_evidence" and r.get("case_id")),
            boot,
        ))

        # 3) 坏 JSON
        bad_in = os.path.join(tmp, "bad_in")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not json")
        core_impl.bootstrap_result(bad_in, bad_out, bad_work)
        r2 = core_impl.read_json_safe(os.path.join(bad_out, "result.json"))
        checks.append((
            "bad_json",
            bool(r2 and r2.get("status") in ("input_error", "insufficient_evidence")),
            r2.get("status") if r2 else None,
        ))

        # 4) 缺输入目录（不存在）
        missing_in = os.path.join(tmp, "does_not_exist")
        miss_out = os.path.join(tmp, "miss_out")
        miss_work = os.path.join(tmp, "miss_work")
        core_impl.bootstrap_result(missing_in, miss_out, miss_work)
        r3 = core_impl.read_json_safe(os.path.join(miss_out, "result.json"))
        checks.append((
            "missing_input",
            bool(r3 and r3.get("status") in ("insufficient_evidence", "input_error")),
            r3.get("status") if r3 else None,
        ))

        failed = [c for c in checks if not c[1]]
        print(json.dumps({"ok": not failed, "checks": checks}, ensure_ascii=False, indent=2))
        return 1 if failed else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(_main())
