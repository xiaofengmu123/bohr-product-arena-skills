#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 讨论起草 Skill 统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init     --input /input --output /app/output --work /app/work
  python3 scripts/main.py ledger   --index /app/work/material_index.json
  python3 scripts/main.py audit    --draft /app/output/discussion.md \
                                   --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py merge    --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

本脚本只落盘骨架、校验证据台账、定位防御性候选、合并收口与自检，不生成科研内容。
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
        description="科研讨论起草 Skill：骨架落盘 / 台账校验 / 防御性审计 / 收口 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ledger = sub.add_parser("ledger", help="校验证据台账 claims（locator+quote+四类分层）")
    p_ledger.add_argument("--index", required=True)

    p_audit = sub.add_parser("audit", help="定位正文中的防御性表达候选（分类辅助，非自动删除）")
    p_audit.add_argument("--draft", required=True)
    p_audit.add_argument("--index", required=True)
    p_audit.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="收口：把正文/台账/审计回填 result.json，判定 status")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "ledger":
        _p(core_impl.validate_ledger(args.index))
    elif args.cmd == "audit":
        _p(core_impl.audit_defensive(args.draft, args.index, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
