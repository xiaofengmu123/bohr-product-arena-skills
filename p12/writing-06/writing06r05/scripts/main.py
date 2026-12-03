#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — “去冗余防御性表达”写作 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py scan      --draft /app/output/revision.md --work /app/work
  python3 scripts/main.py evidence  --evidence /app/work/evidence.json --input /input --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json --draft /app/output/revision.md --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --draft /app/output/revision.md \
                                    --evidence /app/work/evidence.json --input /input --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

本脚本不生成科研内容：只落盘骨架、做防御性表达候选筛查、校验证据逐字命中、
检查输出契约一致性、合并报告与状态收口。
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


def _p(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="去冗余防御性表达写作 Skill：骨架落盘 / 候选筛查 / 证据校验 / 契约检查 / 收口",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0：先落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_scan = sub.add_parser("scan", help="Step 1 辅助：防御性表达候选筛查（只提示，不删改）")
    p_scan.add_argument("--draft", required=True)
    p_scan.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="Step 3：校验改动记录逐字命中 + locator 存在性")
    p_ev.add_argument("--evidence", required=True)
    p_ev.add_argument("--input", default="/input")
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="Step 3：result.json 契约与稿件状态一致性检查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--draft", default=None)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="Step 4：合并报告到 result.json，回填证据并收口状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--draft", required=True)
    p_merge.add_argument("--evidence", default=None)
    p_merge.add_argument("--input", default="/input")
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具全流程自检，退出码 0 表示通过")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "scan":
        _p(core_impl.scan_draft(args.draft, args.work))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.evidence, args.input, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.result, args.draft, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.draft, args.evidence, args.input, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
