#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 语境判别 Skill 的统一入口（纯标准库）。

在 Skill 根目录 /skills/weekly-skill 下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --result /app/output/result.json \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json \
                                    [--index /app/work/material_index.json] --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

本脚本不生成科研判断；判断由 Agent 按 SKILL.md 的语境判别流程写入 result.json，
脚本负责骨架落盘、证据溯源校验、一致性检查、报告合并与自检。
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
        description="科研写作语境判别 Skill：骨架落盘 / 证据溯源 / 一致性检查 / 合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + material_index")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验每个判断的 locator+quote 与材料索引（可回查）")
    p_ev.add_argument("--result", required=True)
    p_ev.add_argument("--index", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="候选覆盖/二元判断/状态诚实/不确定项登记检查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--index", default=None)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 evidence/check 报告到 result.json，回填并收口状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具全流程自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(
            core_impl.Path(args.input), core_impl.Path(args.output), core_impl.Path(args.work)))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(
            core_impl.Path(args.result), core_impl.Path(args.index), core_impl.Path(args.work)))
    elif args.cmd == "check":
        idx = core_impl.Path(args.index) if args.index else None
        _p(core_impl.check_consistency(
            core_impl.Path(args.result), idx, core_impl.Path(args.work)))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(
            core_impl.Path(args.result), core_impl.Path(args.work)))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
