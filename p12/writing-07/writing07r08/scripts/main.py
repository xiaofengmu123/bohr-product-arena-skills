#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研写作「边界识别与任务切换」Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py plan      --input /input --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

各子命令与 SKILL.md 执行流程（Step 0–4）一一对应。本脚本不生成科研内容，
只落盘骨架、抽取边界备忘录、校验边界/逐字/版本/证据、合并报告、跑自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="边界识别与任务切换 Skill：骨架落盘 / 边界备忘录 / 一致性检查 / 合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0（前 3 分钟必做）：落盘 result.json 骨架 + 材料索引 + 状态机")
    p_init.add_argument("--input", default=core_impl.DEFAULT_INPUT)
    p_init.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_init.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_plan = sub.add_parser("plan", help="Step 1：抽取当前请求/附件，落边界备忘录脚手架")
    p_plan.add_argument("--input", default=core_impl.DEFAULT_INPUT)
    p_plan.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_chk = sub.add_parser("check", help="Step 3：结构/边界/逐字/版本/证据溯源五查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--index", default=None)
    p_chk.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_merge = sub.add_parser("merge", help="Step 4：合并 check 报告到 result.json，诚实回填状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default=core_impl.DEFAULT_WORK)

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "plan":
        _p(core_impl.plan_boundary(args.input, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.result, args.index, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
