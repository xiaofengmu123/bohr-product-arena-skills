#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — de-hedge-revision Skill 统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用，用法见 SKILL.md 第 4/7 节：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --result /app/output/result.json --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

脚本不生成科研内容，只落盘骨架、校验证据与一致性、合并报告与跑自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as ci  # noqa: E402


def _p(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="de-hedge-revision Skill：骨架落盘 / 证据溯源校验 / 一致性检查 / 合并收口 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0：落盘 partial 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="Step 3：校验证据项 locator/quote/basis 与悬空标记")
    p_ev.add_argument("--result", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="Step 3：正文/阴性结果/边界/收口一致性检查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_mg = sub.add_parser("merge", help="Step 4：合并报告并回填 status/sources/verification")
    p_mg.add_argument("--result", required=True)
    p_mg.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具全流程自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(ci.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        _p(ci.validate_evidence(args.result, args.work))
    elif args.cmd == "check":
        _p(ci.check_consistency(args.result, args.work))
    elif args.cmd == "merge":
        _p(ci.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = ci.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
