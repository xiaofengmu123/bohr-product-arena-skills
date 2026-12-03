#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 边界识别与任务切换 Skill 的统一入口（纯 Python 标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init     --input /input --output /app/output --work /app/work
  python3 scripts/main.py index    --input /input --work /app/work
  python3 scripts/main.py record   --work /app/work --decision '{"turn":1,"action":["translate_faithful"],...}'
  python3 scripts/main.py record   --work /app/work --decision-file /tmp/decision.json
  python3 scripts/main.py check    --work /app/work --result /app/output/result.json
  python3 scripts/main.py merge    --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成科研内容，只落盘骨架、保存模型逐轮决策、校验证据一致性、跑自检。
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
        description="边界识别与任务切换 Skill：骨架落盘 / 材料索引 / 决策记录 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0：前 3 分钟落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_index = sub.add_parser("index", help="重建材料索引（可重复执行）")
    p_index.add_argument("--input", default="/input")
    p_index.add_argument("--work", default="/app/work")

    p_rec = sub.add_parser("record", help="记录一轮决策到会话状态（幂等）")
    p_rec.add_argument("--work", default="/app/work")
    p_rec.add_argument("--decision", default=None, help="决策 JSON 字符串")
    p_rec.add_argument("--decision-file", default=None, help="决策 JSON 文件路径")

    p_chk = sub.add_parser("check", help="一致性检查（决策五元组 + 证据 locator/quote）")
    p_chk.add_argument("--work", default="/app/work")
    p_chk.add_argument("--result", default=None, help="result.json 路径，用于可读性校验")

    p_merge = sub.add_parser("merge", help="Step 4：合并决策与证据到 result.json")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "index":
        _p(core_impl.build_material_index(args.input, args.work))
    elif args.cmd == "record":
        _p(core_impl.record_decision(args.work, args.decision, args.decision_file))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.work, result_path=args.result))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
