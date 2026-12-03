#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 学术论文写作 Skill 的统一入口（纯标准库）。

在 Skill 根目录 /skills/weekly-skill 下用相对路径调用：

  python3 scripts/main.py init --input /input --output /app/output --work /app/work
  python3 scripts/main.py plan --work /app/work
  python3 scripts/main.py budget --work /app/work
  python3 scripts/main.py checkpoint --work /app/work --output /app/output \\
      --step evidence --note "已抽取 12 条 claim" --requests 12
  python3 scripts/main.py evidence --draft /app/output/manuscript.md \\
      --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check --draft /app/output/manuscript.md \\
      --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py merge --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

本脚本不生成科研内容，只落盘骨架与台账、校验证据与一致性、执行自检。
各子命令在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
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


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="学术论文写作 Skill：骨架/台账/证据校验/一致性检查/自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引 + 预算台账")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_plan = sub.add_parser("plan", help="输出 900s/64 请求的阶段预算计划")
    p_plan.add_argument("--work", default="/app/work")

    p_budget = sub.add_parser("budget", help="报告已用时间/剩余时间/请求用量与告警")
    p_budget.add_argument("--work", default="/app/work")

    p_cp = sub.add_parser("checkpoint", help="阶段结束提交增量：更新台账与 change_log")
    p_cp.add_argument("--work", default="/app/work")
    p_cp.add_argument("--output", default="/app/output")
    p_cp.add_argument("--step", required=True)
    p_cp.add_argument("--note", default="")
    p_cp.add_argument("--requests", type=int, default=0)

    p_ev = sub.add_parser("evidence", help="校验 [S:]/[C:] 标记与材料索引（locator+quote）")
    p_ev.add_argument("--draft", required=True)
    p_ev.add_argument("--index", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="章节/图表编号/待核标记一致性检查")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--index", default=None)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="收口：合并报告回填 sources/uncertainty，收敛 status")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "plan":
        _p(core_impl.plan(args.work))
    elif args.cmd == "budget":
        ledger = core_impl.read_json_safe(os.path.join(args.work, "budget_ledger.json"),
                                          core_impl.new_budget_ledger())
        _p(core_impl.budget_status(ledger))
    elif args.cmd == "checkpoint":
        _p(core_impl.checkpoint(args.work, args.output, args.step, args.note, args.requests))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.draft, args.index, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.draft, args.index, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
