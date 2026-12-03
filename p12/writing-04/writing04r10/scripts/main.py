#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 语境判别 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py extract   --input /input --work /app/work
  python3 scripts/main.py validate  --result /app/output/result.json \
                                    --ir /app/work/case_ir.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

本脚本不生成科研判断，只落盘骨架、抽取锚点、校验二元覆盖与依据、合并报告、跑自检。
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
        description="科研写作语境判别 Skill：骨架落盘 / docx 锚点抽取 / 二元覆盖校验 / 合并自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 契约/材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_extract = sub.add_parser("extract", help="解析 docx，产出 case_ir.json（锚点+locator+quote+上下文）")
    p_extract.add_argument("--input", default="/input")
    p_extract.add_argument("--work", default="/app/work")

    p_val = sub.add_parser("validate", help="校验二元覆盖、六要素、quote 可回溯与不越界")
    p_val.add_argument("--result", required=True)
    p_val.add_argument("--ir", default=None)
    p_val.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="合并校验报告，回填与状态提升")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "extract":
        _p(core_impl.extract_ir(args.input, args.work))
    elif args.cmd == "validate":
        _p(core_impl.validate_result(args.result, args.ir, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
