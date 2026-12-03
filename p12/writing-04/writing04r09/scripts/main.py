#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 语境判别 Skill 的统一入口（纯标准库）。

用法（在 /skills/weekly-skill 根下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json --input /input --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

本脚本不生成科研判断内容，只落盘骨架、校验覆盖/二元/溯源/越界、合并报告与自检。
二元判断（应修改 / 应保留）由模型依据 SKILL.md 与 references/ 完成。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _p(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="语境判别 Skill：扫描提取 / 校验 / 合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：扫描输入、提取候选、落盘 partial 骨架")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="覆盖 / 二元 / 溯源 / 越界校验")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--input", default="/input")
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="把 check 报告合并回 result.json 并回填状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "check":
        rep = core_impl.validate_result(args.result, args.input, args.work)
        core_impl.write_json(os.path.join(args.work, "check_report.json"), rep)
        _p(rep)
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
