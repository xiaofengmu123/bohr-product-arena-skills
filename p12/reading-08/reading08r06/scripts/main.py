#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication 中间表示与可复核 Skill 的命令行入口（薄壳）。

实现集中在 core_impl.py；本文件只负责解析子命令并分发，便于把实现与入口分离。
"""
import argparse
import sys

from core_impl import (
    cmd_discover, cmd_skeleton, cmd_index, cmd_figure_model,
    cmd_assemble, cmd_validate, cmd_report, cmd_run,
)

COMMAND_HELP = {
    "discover": "扫描输入目录，写 input_manifest.json",
    "skeleton": "依契约落盘 result.json 骨架与 plan.json",
    "index": "切分材料为带 locator 的证据语料",
    "figure-model": "抽取图/表/公式题注与位置",
    "assemble": "合并中间产物为最终 result.json",
    "validate": "校验 result.json 合法性与证据 locator",
    "report": "由 result.json 生成可编辑报告",
    "run": "一次性执行全链路（无模型抽取的骨架版）",
}


def build_parser():
    parser = argparse.ArgumentParser(
        description="Nanopublication 中间表示与可复核 Skill 脚手架")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--output", default="/app/output")
    common.add_argument("--work", default="/app/work")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in COMMAND_HELP:
        sub.add_parser(name, help=COMMAND_HELP[name], parents=[common])
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    funcs = {
        "discover": cmd_discover, "skeleton": cmd_skeleton, "index": cmd_index,
        "figure-model": cmd_figure_model, "assemble": cmd_assemble,
        "validate": cmd_validate, "report": cmd_report, "run": cmd_run,
    }
    return funcs[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
