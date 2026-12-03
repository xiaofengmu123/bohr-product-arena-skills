#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 语境判别 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init     --input /input --output /app/output --work /app/work
  python3 scripts/main.py validate --model /app/work/candidate_model.json --work /app/work
  python3 scripts/main.py check    --result /app/output/result.json \
                                   --model /app/work/candidate_model.json --work /app/work
  python3 scripts/main.py merge    --model /app/work/candidate_model.json \
                                   --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令含义与执行流程中的位置见 SKILL.md。本脚本不生成科研判断内容，
只解析输入、落盘骨架、校验候选模型、投影 result/evidence、跑自检。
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
        description="科研写作｜语境判别 Skill：输入发现 / 候选建模 / 校验 / 投影 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0：解析 Word 与候选清单，落盘骨架与候选模型")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_val = sub.add_parser("validate", help="Step 2：校验候选模型完整性（二选一/quote/依据/方向）")
    p_val.add_argument("--model", required=True)
    p_val.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="Step 2：覆盖/越界/二选一/quote 回查一致性检查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--model", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="Step 3：由候选模型投影 result/evidence 并收口")
    p_merge.add_argument("--model", required=True)
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "validate":
        _p(core_impl.validate_model(args.model, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_result(args.result, args.model, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.model, args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
