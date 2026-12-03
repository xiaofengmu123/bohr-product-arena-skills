#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 中英术语库建设 Skill 的统一入口（仅 Python 标准库）。

在 Skill 根目录 /skills/weekly-skill 下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --output /app/output --work /app/work
  python3 scripts/main.py check     --output /app/output --work /app/work
  python3 scripts/main.py merge     --output /app/output --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在执行流程中的位置见 SKILL.md；本脚本不生成术语内容，只落盘骨架、
校验证据溯源与一致性、合并报告、跑自检。核心实现在 core_impl.py。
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
        description="中英术语库建设 Skill：骨架落盘 / 证据溯源校验 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default=core_impl.DEFAULT_INPUT)
    p_init.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_init.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_ev = sub.add_parser("evidence", help="校验 term->claim->evidence->source 证据链（locator+逐字 quote）")
    p_ev.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_ev.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_chk = sub.add_parser("check", help="ID 唯一/引用悬空/合并留痕/状态诚实 一致性检查")
    p_chk.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_chk.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_merge = sub.add_parser("merge", help="收口：合并 evidence/check 报告到 result.json，自动回填并提级 status")
    p_merge.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_merge.add_argument("--work", default=core_impl.DEFAULT_WORK)

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.output, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.output, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.output, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
