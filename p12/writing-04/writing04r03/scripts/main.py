#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — AI 特征语境判别 Skill 的统一入口（仅 Python 标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json \\
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py seal      --result /app/output/result.json \\
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py selfcheck

init     : Step 0（前 3 分钟必做）——发现输入、解析 docx 与高亮锚点、落盘 partial 骨架。
check    : Step 3——校验 schema/覆盖/二元词汇/证据可回查/status 诚实性，输出报告与内容摘要。
seal     : Step 4——规范化序列化、证据投影、sources 回填、幂等 change_log、写入 sha256。
selfcheck: 最小夹具自检，退出码 0 表示通过。

本脚本不做语义判定，只负责落盘、校验与收口；判定由遵循 SKILL.md 的 Agent 完成。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="AI 特征语境判别 Skill：骨架落盘 / 校验 / 收口 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_check = sub.add_parser("check", help="Step 3：校验 result.json（schema/覆盖/证据可回查）")
    p_check.add_argument("--result", required=True)
    p_check.add_argument("--index", required=True)
    p_check.add_argument("--work", default="/app/work")

    p_seal = sub.add_parser("seal", help="Step 4：收口（幂等、确定性规范化 + 摘要）")
    p_seal.add_argument("--result", required=True)
    p_seal.add_argument("--index", required=True)
    p_seal.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "check":
        _p(core.validate_result(args.result, args.index, args.work))
    elif args.cmd == "seal":
        _p(core.seal(args.result, args.index, args.work))
    elif args.cmd == "selfcheck":
        rep = core.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
