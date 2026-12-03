#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 中英术语库建设 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用，例如：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py assemble  --work /app/work --output /app/output
  python3 scripts/main.py verify    --work /app/work --output /app/output
  python3 scripts/main.py check     --work /app/work --output /app/output
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work --output /app/output
  python3 scripts/main.py selfcheck

各子命令含义见 SKILL.md 与 references/。本脚本只做骨架落盘、产物装配、证据/一致性
校验与收口，不生成科研内容（术语、定义、引文由 Agent 依据材料写入 term_work.json）。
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
        description="中英术语库建设 Skill：骨架落盘 / 产物装配 / 证据溯源校验 / 一致性检查 / 收口",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：发现材料、落盘骨架与材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_asm = sub.add_parser("assemble", help="由 term_work.json 规范化并装配 7 项产物")
    p_asm.add_argument("--work", required=True)
    p_asm.add_argument("--output", required=True)
    p_asm.add_argument("--result", default=None)

    p_ev = sub.add_parser("verify", help="证据溯源校验（source_id/quote/locator/交叉引用）")
    p_ev.add_argument("--work", required=True)
    p_ev.add_argument("--output", required=True)
    p_ev.add_argument("--result", default=None)

    p_chk = sub.add_parser("check", help="一致性检查（ID 稳定、字段齐备、前后值留痕）")
    p_chk.add_argument("--work", required=True)
    p_chk.add_argument("--output", required=True)
    p_chk.add_argument("--result", default=None)

    p_mg = sub.add_parser("merge", help="收口：合并校验报告并计算 status")
    p_mg.add_argument("--result", required=True)
    p_mg.add_argument("--work", required=True)
    p_mg.add_argument("--output", required=True)

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap(args.input, args.output, args.work))
    elif args.cmd == "assemble":
        _p(core_impl.assemble(args.work, args.output, result_path=args.result))
    elif args.cmd == "verify":
        _p(core_impl.verify(args.work, args.output, result_path=args.result))
    elif args.cmd == "check":
        _p(core_impl.check(args.work, args.output, result_path=args.result))
    elif args.cmd == "merge":
        _p(core_impl.merge(args.result, args.work, args.output))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
