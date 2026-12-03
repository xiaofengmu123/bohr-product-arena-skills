#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 中英术语库建设 Skill 的统一入口（仅 Python 标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --output /app/output --index /app/work/material_index.json \
                                    --work /app/work
  python3 scripts/main.py check     --output /app/output --index /app/work/material_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --output /app/output \
                                    --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成术语内容，只落盘骨架、校验证据与一致性、合并报告、跑自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402

# 使 stdout/stderr 以 UTF-8 输出（errors=replace），避免在 GBK 控制台或 Windows
# 管道下因中文/箭头字符抛 UnicodeEncodeError；真实运行环境为 UTF-8，不受影响。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="中英术语库建设 Skill：骨架落盘 / 证据溯源校验 / 一致性检查 / 合并报告 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验 terms↔evidence↔sources 溯源（locator+quote）")
    p_ev.add_argument("--output", default="/app/output")
    p_ev.add_argument("--index", default="/app/work/material_index.json")
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="schema/关联/摘要/产物存在性/result.json 契约检查")
    p_chk.add_argument("--output", default="/app/output")
    p_chk.add_argument("--index", default="/app/work/material_index.json")
    p_chk.add_argument("--result", default="/app/output/result.json")
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并产物与报告为最终 result.json，回填状态与 change_log")
    p_merge.add_argument("--result", default="/app/output/result.json")
    p_merge.add_argument("--output", default="/app/output")
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence_cmd(args.output, args.index, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.output, args.index, args.work,
                                       result_path=args.result))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.output, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
