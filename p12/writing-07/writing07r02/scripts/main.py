#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — writing-boundary-guard Skill 的统一入口（纯 Python 标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init --input /input --output /app/output --work /app/work
  python3 scripts/main.py record --work /app/work --turn /app/work/turn-T01.json
  python3 scripts/main.py check --work /app/work --result /app/output/result.json
  python3 scripts/main.py finalize --work /app/work --result /app/output/result.json
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令含义与在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成科研内容，只落盘骨架、记录单轮、校验一致性与自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as impl  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="writing-boundary-guard Skill：骨架落盘 / 单轮记录 / 一致性检查 / 收口 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + state.json")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_rec = sub.add_parser("record", help="增量记录单轮 decision/evidence/deliverable")
    p_rec.add_argument("--work", default="/app/work")
    p_rec.add_argument("--turn", required=True, help="单轮 turn JSON 路径")

    p_chk = sub.add_parser("check", help="契约 / 证据溯源 / 附件哈希 / 一致性检查")
    p_chk.add_argument("--work", default="/app/work")
    p_chk.add_argument("--result", default="/app/output/result.json")

    p_fin = sub.add_parser("finalize", help="合并检查报告并收口，确定最终 status")
    p_fin.add_argument("--work", default="/app/work")
    p_fin.add_argument("--result", default="/app/output/result.json")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(impl.bootstrap(args.input, args.output, args.work))
    elif args.cmd == "record":
        _p(impl.record_turn(args.work, args.turn))
    elif args.cmd == "check":
        _p(impl.check_entry(args.work, args.result))
    elif args.cmd == "finalize":
        _p(impl.finalize_entry(args.work, args.result))
    elif args.cmd == "selfcheck":
        rep = impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
