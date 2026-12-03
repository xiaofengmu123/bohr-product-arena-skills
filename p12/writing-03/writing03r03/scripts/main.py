#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 保真改写 Skill 的统一入口（仅 Python 标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py extract   --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --result /app/output/result.json \
                                    --index /app/work/target_index.json --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json \
                                    --index /app/work/target_index.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

各子命令在 SKILL.md 执行流程中的位置与职责见 SKILL.md 与 references/。
本脚本不生成改写内容，只落盘骨架、抽取索引、校验证据与一致性并收口。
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


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="保真改写 Skill：骨架落盘 / 索引抽取 / 证据溯源校验 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + target_index 索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ext = sub.add_parser("extract", help="仅重新抽取 target_index.json（不覆盖 result.json）")
    p_ext.add_argument("--input", default="/input")
    p_ext.add_argument("--output", default="/app/output")
    p_ext.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验 evidence 的 locator + 逐字 quote 可回溯")
    p_ev.add_argument("--result", required=True)
    p_ev.add_argument("--index", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="校验 E01—E08 齐全、字段完整、status 诚实")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--index", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 evidence/check 报告并收口 result.json")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具全流程自检，退出码 0 表示通过")

    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "extract":
        meta = core_impl.discover_input(args.input)
        os.makedirs(args.work, exist_ok=True)
        _, summary = core_impl.build_target_index(meta, args.work)
        _p(summary)
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.result, args.index, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.result, args.index, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
