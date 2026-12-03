#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 中英术语库建设 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py evidence  --draft /app/output --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check     --draft /app/output --index /app/work/material_index.json \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

各子命令在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成术语内容，只落盘骨架、校验结构与交叉引用、合并收口、跑自检。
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
        description="中英术语库建设 Skill：骨架落盘 / 证据与结构校验 / 一致性检查 / 合并收口 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引 + 七类产物骨架")
    p_init.add_argument("--input", default=core_impl.DEFAULT_INPUT)
    p_init.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_init.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_ev = sub.add_parser("evidence", help="校验七类产物的结构、必填字段与交叉引用（source_id/evidence_id/term_id）")
    p_ev.add_argument("--draft", required=True)
    p_ev.add_argument("--index", default=None)
    p_ev.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_chk = sub.add_parser("check", help="检查 result.json 契约、summary 非空、文件齐备与状态合法")
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--index", default=None)
    p_chk.add_argument("--result", default=None)
    p_chk.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_merge = sub.add_parser("merge", help="合并 evidence/check 报告到 result.json，回填 sources/uncertainty 并提升状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default=core_impl.DEFAULT_WORK)

    sub.add_parser("selfcheck", help="最小夹具自检（空输入/坏 JSON/缺输入/超大文件/最小流程/确定性），退出码 0 表示通过")

    args = ap.parse_args(argv)

    try:
        if args.cmd == "init":
            _p(core_impl.bootstrap_result(args.input, args.output, args.work))
        elif args.cmd == "evidence":
            _p(core_impl.validate_evidence(args.draft, args.index, args.work))
        elif args.cmd == "check":
            _p(core_impl.check_consistency(args.draft, args.index, args.work, result_path=args.result))
        elif args.cmd == "merge":
            _p(core_impl.merge_reports(args.result, args.work))
        elif args.cmd == "selfcheck":
            rep = core_impl.selfcheck()
            _p(rep)
            return 0 if rep.get("ok") else 1
    except Exception as exc:  # noqa: BLE001 —— 入口兜底，绝不让进程带栈崩溃
        _p({"ok": False, "fatal": str(exc), "status": "failed"})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
