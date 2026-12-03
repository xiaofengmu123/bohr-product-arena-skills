#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 讨论起草 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init --input /input --output /app/output --work /app/work
  python3 scripts/main.py scan --draft /app/output/discussion.md \
                               --ledger /app/work/claim_ledger.json --work /app/work
  python3 scripts/main.py check --draft /app/output/discussion.md \
                                --ledger /app/work/claim_ledger.json \
                                --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge --result /app/output/result.json \
                                --draft /app/output/discussion.md --work /app/work
  python3 scripts/main.py selfcheck

各子命令含义见 SKILL.md 执行流程。本脚本不生成科研内容，只落盘骨架、
做防御性表达扫描与契约检查、合并报告、跑自检。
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
        description="科研讨论起草 Skill：骨架落盘 / 防御性扫描 / 契约检查 / 合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_scan = sub.add_parser("scan", help="防御性表达扫描：待核实问题是否被写成缺陷/无据退让")
    p_scan.add_argument("--draft", required=True)
    p_scan.add_argument("--ledger", required=True)
    p_scan.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="契约/字数/引用一致性检查")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--ledger", required=True)
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 scan/check 报告到 result.json 并定状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--draft", default=None)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "scan":
        _p(core_impl.scan_defensive(args.draft, args.ledger, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.draft, args.ledger, args.result, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work, args.draft))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
