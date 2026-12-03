#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 讨论起草 Skill 的统一入口（仅 Python 标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py scan      --input /input --work /app/work
  python3 scripts/main.py check     --draft /app/output/discussion.md \
                                    --index /app/work/claim_map.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成科研内容，只落盘骨架、扫描候选、校验一致性、合并报告。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="讨论起草 Skill：骨架落盘 / 防御扫描 / 一致性校验 / 报告合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p0 = sub.add_parser("init", help="前 3 分钟 hard gate：落盘 result.json 骨架与材料索引")
    p0.add_argument("--input", default="/input")
    p0.add_argument("--output", default="/app/output")
    p0.add_argument("--work", default="/app/work")

    p1 = sub.add_parser("scan", help="扫描防御性表达候选与提纲来源状态")
    p1.add_argument("--input", default="/input")
    p1.add_argument("--work", default="/app/work")
    p1.add_argument("--text", default=None, help="直接扫描一段文本（调试）")

    p2 = sub.add_parser("check", help="讨论正文一致性校验（清洁正文/字数/契约/溯源）")
    p2.add_argument("--draft", required=True)
    p2.add_argument("--index", default=None)
    p2.add_argument("--result", default=None)
    p2.add_argument("--work", default="/app/work")

    p3 = sub.add_parser("merge", help="合并 check/scan 报告到 result.json 并回填契约字段")
    p3.add_argument("--result", required=True)
    p3.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小自检：规则可编译、默认契约合法")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(C.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "scan":
        _p(C.run_scan(args.input, args.work, args.text))
    elif args.cmd == "check":
        _p(C.run_check(args.draft, args.index, args.result, args.work))
    elif args.cmd == "merge":
        _p(C.run_merge(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = C.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
