#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 保真改写 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py parse     --input /input --work /app/work
  python3 scripts/main.py check     --work /app/work --result /app/output/result.json
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work --output /app/output
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在 SKILL.md 执行流程中的位置：init/parse 属于 Step 0，check 属于
Step 3，merge 属于 Step 4。本脚本不生成科研内容，只落盘骨架、解析材料、
校验契约/证据/范围、合并报告与跑自检。所有子命令异常时都返回合法 JSON
摘要且进程不崩溃（selfcheck 除外，其退出码 0 表示通过）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402


def _out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="保真改写 Skill：骨架落盘 / 材料解析 / 证据与范围校验 / 报告合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0 必做：落盘 result.json 骨架 + 契约与材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_parse = sub.add_parser("parse", help="Step 0：解析 docx/文本 -> passage_model.json + plan.json")
    p_parse.add_argument("--input", default="/input")
    p_parse.add_argument("--work", default="/app/work")

    p_check = sub.add_parser("check", help="Step 3：契约字段 / 编号段 / 溯源 quote / 核对行检查")
    p_check.add_argument("--work", default="/app/work")
    p_check.add_argument("--result", default="/app/output/result.json")

    p_merge = sub.add_parser("merge", help="Step 4：合并报告并产出 rewrites.md / fidelity_checklist.md")
    p_merge.add_argument("--result", default="/app/output/result.json")
    p_merge.add_argument("--work", default="/app/work")
    p_merge.add_argument("--output", default="/app/output")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    try:
        if args.cmd == "init":
            _out(core.bootstrap_result(args.input, args.output, args.work))
        elif args.cmd == "parse":
            _out(core.parse_materials(args.input, args.work))
        elif args.cmd == "check":
            _out(core.check_consistency(args.work, args.result))
        elif args.cmd == "merge":
            _out(core.merge_reports(args.result, args.work, args.output))
        elif args.cmd == "selfcheck":
            rep = core.selfcheck()
            _out(rep)
            return 0 if rep.get("ok") else 1
    except Exception as exc:  # noqa: BLE001
        _out({"ok": False, "error": f"{type(exc).__name__}: {exc}", "cmd": args.cmd})
    return 0


if __name__ == "__main__":
    sys.exit(main())
