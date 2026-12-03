#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — discussion-drafting Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py audit     --draft /app/output/discussion.md \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check     --draft /app/output/discussion.md \
                                    --index /app/work/material_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在 SKILL.md 执行流程中的位置见 SKILL.md 第 4 节。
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


def _report_path(work_dir: str, step: str) -> str:
    return os.path.join(work_dir, "%s_report.json" % step)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="讨论正文起草 Skill：骨架落盘 / 防御性表达审计 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_audit = sub.add_parser("audit", help="防御性表达审计（无据退让/待核实写成缺陷/空泛设防）")
    p_audit.add_argument("--draft", required=True)
    p_audit.add_argument("--index", required=True)
    p_audit.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="证据溯源校验（locator+quote、数值溯源）")
    p_ev.add_argument("--draft", required=True)
    p_ev.add_argument("--index", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="收口三查（契约/字数/溯源闭合）")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--index", default=None)
    p_chk.add_argument("--result", default=None)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 evidence/audit/check 报告到 result.json")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        rep = core_impl.bootstrap_result(args.input, args.output, args.work)
        _p(rep)
        return 0
    if args.cmd == "evidence":
        rep = core_impl.validate_evidence(args.draft, args.index, args.work)
        core_impl.atomic_write_json(_report_path(args.work, "evidence"), rep)
        _p(rep)
        return 0 if rep.get("ok") else 0
    if args.cmd == "audit":
        rep = core_impl.audit_defensive(args.draft, args.index, args.work)
        core_impl.atomic_write_json(_report_path(args.work, "defensive_audit"), rep)
        _p(rep)
        return 0
    if args.cmd == "check":
        rep = core_impl.check_consistency(args.draft, args.index, args.work,
                                          result_path=args.result)
        core_impl.atomic_write_json(_report_path(args.work, "check"), rep)
        _p(rep)
        return 0
    if args.cmd == "merge":
        rep = core_impl.merge_reports(args.result, args.work)
        _p(rep)
        return 0
    if args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
