#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 语境化编辑判定 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --result /app/output/result.json \
                                    --index /app/work/context_index.json --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json \
                                    --index /app/work/context_index.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不产生科研判定内容，只落盘骨架、抽取上下文、校验证据与一致性、跑自检。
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


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="语境化编辑判定 Skill：骨架落盘 / 证据溯源校验 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 上下文索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="逐项校验：字段/二元判定/quote 逐字可回查/不越界")
    p_ev.add_argument("--result", default="/app/output/result.json")
    p_ev.add_argument("--index", default="/app/work/context_index.json")
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="结构一致性：全覆盖/无越界/无改写/status 诚实")
    p_chk.add_argument("--result", default="/app/output/result.json")
    p_chk.add_argument("--index", default="/app/work/context_index.json")
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 evidence/check 报告到 result.json 并定级")
    p_merge.add_argument("--result", default="/app/output/result.json")
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")
    return ap


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        rep = core_impl.validate_evidence(args.result, args.index, args.work)
        core_impl.write_json(os.path.join(args.work, "report_evidence.json"), rep)
        _p(rep)
    elif args.cmd == "check":
        rep = core_impl.check_consistency(args.result, args.index, args.work)
        core_impl.write_json(os.path.join(args.work, "report_check.json"), rep)
        _p(rep)
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
