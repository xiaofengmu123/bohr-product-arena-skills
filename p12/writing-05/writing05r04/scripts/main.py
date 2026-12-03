#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — discussion-drafting Skill 统一入口（仅 Python 标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py audit     --draft /app/work/draft_traced.md \
                                    --index /app/work/evidence_index.json --work /app/work
  python3 scripts/main.py check     --draft /app/work/draft_traced.md \
                                    --index /app/work/evidence_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py finalize  --draft /app/work/draft_traced.md \
                                    --index /app/work/evidence_index.json \
                                    --result /app/output/result.json \
                                    --output /app/output --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

本脚本只落盘骨架、校验证据与防御性表达、一致性检查、收口；不生成科研内容。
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="讨论起草 Skill：骨架落盘 / 证据与防御性表达审计 / 一致性检查 / 收口",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 证据索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_audit = sub.add_parser("audit", help="证据溯源 + 防御性表达审计")
    p_audit.add_argument("--draft", required=True)
    p_audit.add_argument("--index", required=True)
    p_audit.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="字数/章节/遗留标记一致性检查")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--index", required=True)
    p_chk.add_argument("--result", default=None)
    p_chk.add_argument("--work", default="/app/work")

    p_fin = sub.add_parser("finalize", help="去除内联标记，产出干净 discussion.md 并合并报告")
    p_fin.add_argument("--draft", required=True)
    p_fin.add_argument("--index", required=True)
    p_fin.add_argument("--result", required=True)
    p_fin.add_argument("--output", default="/app/output")
    p_fin.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 audit/check/finalize 报告回 result.json（幂等）")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "audit":
        _p(core_impl.validate_evidence(args.draft, args.index, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.draft, args.index, args.work, result_path=args.result))
    elif args.cmd == "finalize":
        _p(core_impl.finalize(args.draft, args.index, args.result, args.output, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
