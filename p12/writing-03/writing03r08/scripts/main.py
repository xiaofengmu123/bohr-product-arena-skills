#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 保真改写（fidelity rewrite）Skill 统一入口（纯标准库）。

在 Skill 根目录 /skills/weekly-skill 下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --result /app/output/result.json --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成科研内容，只落盘骨架、提取材料、校验证据与一致性、跑自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="科研写作保真改写 Skill：骨架落盘 / 证据与一致性复核 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料/目标索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验保真核对表与 evidence（locator + quote）")
    p_ev.add_argument("--result", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="目标齐全 / 维度覆盖 / 待核项 / 状态诚实检查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_m = sub.add_parser("merge", help="合并 evidence/check 报告并回填 result.json")
    p_m.add_argument("--result", required=True)
    p_m.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 为通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        rep = core.validate_evidence(args.result, args.work)
        core.write_json(os.path.join(args.work, "evidence_report.json"), rep)
        _p(rep)
    elif args.cmd == "check":
        rep = core.check_consistency(args.result, args.work)
        core.write_json(os.path.join(args.work, "check_report.json"), rep)
        _p(rep)
    elif args.cmd == "merge":
        _p(core.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
