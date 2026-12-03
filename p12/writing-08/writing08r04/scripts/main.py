#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 中英术语库 Skill 的统一入口（仅 Python 标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --work /app/work
  python3 scripts/main.py check     --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令含义见 SKILL.md 与 references/。
本脚本不生成术语内容，只落盘骨架、校验证据与一致性、合并报告、跑自检。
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
        description="中英术语库 Skill：骨架落盘 / 证据溯源校验 / 一致性检查 / 报告合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + material_index")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验术语-证据-来源三向关联（locator+逐字 quote）")
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="产物齐备/关联一致/缺项显式化三查")
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 evidence/check 报告并提升 status")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具全流程自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
