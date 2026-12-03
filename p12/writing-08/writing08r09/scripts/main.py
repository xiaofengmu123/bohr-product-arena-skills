#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 中英术语库建设 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用，Windows 把 python3 换 python）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --output /app/output --work /app/work
  python3 scripts/main.py check     --output /app/output --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --output /app/output --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

本脚本不生成任何术语内容，只负责骨架落盘、证据溯源校验、一致性检查、报告合并与自检；
科研内容（术语、定义、引文、概念判断）由调用 Agent 依据 /input 下的真实材料撰写。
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
        description="中英术语库建设 Skill：结果骨架 / 证据溯源校验 / 一致性检查 / 收口 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 工作索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验 term/evidence/source 三向引用与 locator+quote")
    p_ev.add_argument("--output", default="/app/output")
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="七产物齐备 / 编号唯一 / 状态诚实 / 变更留痕检查")
    p_chk.add_argument("--output", default="/app/output")
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="把 evidence/check 报告合并回 result.json 并定状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--output", default="/app/output")
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检（空输入/坏 JSON/全流程），退出码 0 为通过")

    args = ap.parse_args(argv)

    try:
        if args.cmd == "init":
            _p(core_impl.bootstrap(args.input, args.output, args.work))
        elif args.cmd == "evidence":
            _p(core_impl.validate_evidence(args.output, args.work))
        elif args.cmd == "check":
            _p(core_impl.check_consistency(args.output, args.work))
        elif args.cmd == "merge":
            _p(core_impl.merge_reports(args.result, args.output, args.work))
        elif args.cmd == "selfcheck":
            rep = core_impl.selfcheck()
            _p(rep)
            return 0 if rep.get("ok") else 1
    except Exception as exc:  # 脚本自身故障也要诚实落盘，不抛裸异常
        _p({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
