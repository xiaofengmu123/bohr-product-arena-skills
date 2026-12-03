#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 保真改写 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下以相对路径调用：

  python3 scripts/main.py init     --input /input --output /app/output --work /app/work
  python3 scripts/main.py index    --input /input --work /app/work
  python3 scripts/main.py fidelity --result /app/output/result.json \
                                   --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check    --result /app/output/result.json \
                                   --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py merge    --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

各子命令在执行流程中的位置见 SKILL.md 第 4 节。脚本不生成改写内容，
只落盘骨架、解析/定位材料、校验保真与一致性、合并报告、跑自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _p(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="保真改写 Skill：骨架 / 索引 / 保真校验 / 一致性检查 / 合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 partial 骨架 + 输入发现")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_idx = sub.add_parser("index", help="解析 docx 段落/高亮，定位 E01–E0X")
    p_idx.add_argument("--input", default="/input")
    p_idx.add_argument("--work", default="/app/work")

    p_fid = sub.add_parser("fidelity", help="校验数字/引文/锁定段/八大守卫")
    p_fid.add_argument("--result", required=True)
    p_fid.add_argument("--index", required=True)
    p_fid.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="字段/状态/目标完整性与索引对应检查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--index", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_mrg = sub.add_parser("merge", help="合并报告回 result.json 并收敛状态")
    p_mrg.add_argument("--result", required=True)
    p_mrg.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(C.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "index":
        _p(C.build_index(args.input, args.work))
    elif args.cmd == "fidelity":
        _p(C.validate_fidelity(args.result, args.index, args.work))
    elif args.cmd == "check":
        _p(C.check_result(args.result, args.index, args.work))
    elif args.cmd == "merge":
        _p(C.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = C.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
