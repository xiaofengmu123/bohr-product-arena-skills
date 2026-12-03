#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — "defense-revision" Skill 的统一 CLI 入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --draft /app/output/revision.md \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check     --draft /app/output/revision.md \
                                    --index /app/work/material_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

本脚本不生成科研内容；所有子命令在异常输入下都返回结构化 JSON 报告并以退出码 0 结束
（selfcheck 在自检失败时返回 1），保证 Harness 运行不因 Skill 脚手架崩溃。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="去除冗余防御性表达的科研写作 Skill：骨架落盘 / 证据溯源校验 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 partial 版 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验 [C:]/[P:] 标记与证据记录的 locator + 逐字 quote")
    p_ev.add_argument("--draft", default="/app/output/revision.md")
    p_ev.add_argument("--index", default="/app/work/material_index.json")
    p_ev.add_argument("--work", default="/app/work")
    p_ev.add_argument("--evidence", default=None, help="证据记录文件，默认 /app/work/evidence.json")

    p_chk = sub.add_parser("check", help="result.text/evidence/uncertainty/状态诚实度三查")
    p_chk.add_argument("--draft", default="/app/output/revision.md")
    p_chk.add_argument("--index", default=None)
    p_chk.add_argument("--result", default="/app/output/result.json")
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并 evidence/check 报告到 result.json 并诚实定状态")
    p_merge.add_argument("--result", default="/app/output/result.json")
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检（空输入/坏 JSON/正常流程），退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core.bootstrap(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        _p(core.validate_evidence(args.draft, args.index, args.work, args.evidence))
    elif args.cmd == "check":
        _p(core.check_consistency(args.draft, args.index, args.result, args.work))
    elif args.cmd == "merge":
        _p(core.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
