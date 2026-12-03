#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 讨论起草 Skill（防冗余防御性表达）统一入口（纯标准库）。

在 Skill 根目录 /skills/weekly-skill 下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --draft /app/work/discussion.draft.md \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check     --draft /app/work/discussion.draft.md \
                                    --index /app/work/material_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py finalize  --draft /app/work/discussion.draft.md \
                                    --index /app/work/material_index.json \
                                    --result /app/output/result.json \
                                    --deliver /app/output/discussion.md --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

子命令含义与执行流程位置见 SKILL.md；实现逻辑见 scripts/core_impl.py。
本脚本不生成科研正文，只落盘骨架、校验证据与防御性表达、合并报告、跑自检。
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


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="讨论起草 Skill：骨架落盘 / 证据溯源 / 防御性表达与一致性检查 / 收口 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引 + 契约元数据")
    p_init.add_argument("--input", default=core_impl.DEFAULT_INPUT)
    p_init.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_init.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_ev = sub.add_parser("evidence", help="校验 [S:]/[C:] 标记与材料索引（locator+逐字 quote）")
    p_ev.add_argument("--draft", required=True)
    p_ev.add_argument("--index", required=True)
    p_ev.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_chk = sub.add_parser("check", help="防御性表达扫描 + 字数/文体范围 + 溯源一致性三查")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--index", required=True)
    p_chk.add_argument("--result", default=None)
    p_chk.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_fin = sub.add_parser("finalize", help="去除内部标记 → 干净正文；合并报告 → result.json；提升状态")
    p_fin.add_argument("--draft", required=True)
    p_fin.add_argument("--index", required=True)
    p_fin.add_argument("--result", required=True)
    p_fin.add_argument("--deliver", required=True)
    p_fin.add_argument("--work", default=core_impl.DEFAULT_WORK)
    p_fin.add_argument("--status", default=None, help="强制状态：complete | partial")

    p_mrg = sub.add_parser("merge", help="仅把 evidence/check 报告与材料索引合并回 result.json")
    p_mrg.add_argument("--result", required=True)
    p_mrg.add_argument("--work", default=core_impl.DEFAULT_WORK)

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.draft, args.index, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_discussion(args.draft, args.index, args.work, result_path=args.result))
    elif args.cmd == "finalize":
        _p(core_impl.finalize(args.draft, args.index, args.result, args.deliver,
                              args.work, forced_status=args.status))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
