#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 讨论起草（防冗余防御性表达）Skill 统一入口（纯标准库）。

在 Skill 根目录 /skills/weekly-skill 下用相对路径调用：

  python3 scripts/main.py init     --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence --draft /app/work/draft_annotated.md \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py audit    --draft /app/work/draft_annotated.md \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py strip    --draft /app/work/draft_annotated.md \
                                    --output /app/output/discussion.md
  python3 scripts/main.py check    --draft /app/work/draft_annotated.md \
                                    --deliverable /app/output/discussion.md \
                                    --index /app/work/material_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge    --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令含义与在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/checklist.md。
本脚本不生成科研内容，只落盘骨架、校验证据、审计防御性表达、收口合并与自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

import core_impl  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="讨论起草 Skill：骨架落盘 / 证据溯源 / 防御性表达审计 / 一致性检查 / 收口合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json partial 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_ev = sub.add_parser("evidence", help="校验 [S:]/[C:] 标注与材料索引（locator + 逐字 quote）")
    p_ev.add_argument("--draft", required=True)
    p_ev.add_argument("--index", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_au = sub.add_parser("audit", help="审计防御性表达候选：hedge 是否溯源到有据限定")
    p_au.add_argument("--draft", required=True)
    p_au.add_argument("--index", required=True)
    p_au.add_argument("--work", default="/app/work")

    p_st = sub.add_parser("strip", help="去除 [S:]/[C:] 标注，生成干净交付稿")
    p_st.add_argument("--draft", required=True)
    p_st.add_argument("--output", required=True)

    p_chk = sub.add_parser("check", help="交付稿干净性 / 字数 / 状态诚实一致性检查")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--deliverable", required=True)
    p_chk.add_argument("--index", default=None)
    p_chk.add_argument("--result", default=None)
    p_chk.add_argument("--work", default="/app/work")

    p_mg = sub.add_parser("merge", help="合并 evidence/audit/check 报告到 result.json")
    p_mg.add_argument("--result", required=True)
    p_mg.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.draft, args.index, args.work))
    elif args.cmd == "audit":
        _p(core_impl.audit_draft(args.draft, args.index, args.work))
    elif args.cmd == "strip":
        _p(core_impl.strip_draft(args.draft, args.output))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.draft, args.deliverable, args.index,
                                       args.result, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
