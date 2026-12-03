#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 去冗余防御性表达 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py scan      --draft /app/output/revised.md --work /app/work
  python3 scripts/main.py evidence  --draft /app/output/revised.md \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check     --draft /app/output/revised.md \
                                    --index /app/work/material_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

本脚本不生成科研内容；各子命令含义见 SKILL.md 与 references/conventions.md。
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
        description="去冗余防御性表达 Skill：骨架落盘 / 候选扫描 / 证据校验 / 边界一致性 / 合并",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_scan = sub.add_parser("scan", help="确定性扫描候选冗余防御性表达")
    p_scan.add_argument("--draft", required=True)
    p_scan.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验改动依据（locator+逐字 quote）")
    p_ev.add_argument("--draft", required=True)
    p_ev.add_argument("--index", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="边界保护与一致性检查")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--index", required=True)
    p_chk.add_argument("--result", default=None)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并报告到 result.json，回填 sources/uncertainty/change_log")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检（含确定性两遍一致），退出码 0 为通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "scan":
        _p(core_impl.scan_hedges(args.draft, args.work))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.draft, args.index, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.draft, args.index, args.work, result_path=args.result))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
