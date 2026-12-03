#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication Skill 运行时入口（仅依赖 Python 标准库）。

子命令：
  discover  扫描 /input，发现 case.json、task.md 与材料 -> work/input_manifest.json
  skeleton  依据 output_contract 先落盘合法 result.json 骨架（status=partial）
  index     把材料切成带稳定 locator 的证据语料 -> work/evidence_corpus.jsonl
  merge     把分批产出的部分结果按 id 安全合入 result.json
  validate  校验 result.json 的结构完整性、契约回填与证据可追溯
  selftest  合成输入自检全链路与降级路径

缺省路径：--input /input --output /app/output --work /app/work
退出码：0=通过；非 0=硬错误需修复。
"""
import argparse
import os
import sys

from core_impl import (
    discover, skeleton, index, merge, validate, selftest,
)

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"


def build_parser():
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Nanopublication 断言拆解/证据绑定/来源追溯 Skill 脚手架",
    )
    parser.add_argument("subcommand",
                        choices=["discover", "skeleton", "index", "merge",
                                 "validate", "selftest"])
    parser.add_argument("--input", default=DEFAULT_INPUT,
                        help="输入目录（默认 /input）")
    parser.add_argument("--output", default=DEFAULT_OUTPUT,
                        help="产物目录（默认 /app/output）")
    parser.add_argument("--work", default=DEFAULT_WORK,
                        help="工作目录（默认 /app/work）")
    parser.add_argument("--partial", default=None,
                        help="merge 子命令的部分结果 JSON 路径")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    # 统一确保目录存在（写盘函数也会 ensure，这里提前失败提示更清晰）
    if args.subcommand != "selftest":
        for d in (args.output, args.work):
            try:
                os.makedirs(d, exist_ok=True)
            except OSError as exc:
                print("[main] 无法创建目录 %s：%s" % (d, exc), file=sys.stderr)
                return 1

    if args.subcommand == "discover":
        return discover(args.input, args.work)
    if args.subcommand == "skeleton":
        return skeleton(args.input, args.output)
    if args.subcommand == "index":
        return index(args.input, args.work)
    if args.subcommand == "merge":
        if not args.partial:
            print("[main] merge 需要 --partial <file.json>", file=sys.stderr)
            return 2
        return merge(args.partial, args.output)
    if args.subcommand == "validate":
        return validate(args.input, args.output, args.work)
    if args.subcommand == "selftest":
        return selftest(None)
    return 2


if __name__ == "__main__":
    sys.exit(main())
