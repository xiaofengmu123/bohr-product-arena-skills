#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect   发现材料并抽取 SVG/PDF/脚本/数据，运行 XRD 自查，写 /app/work
  repair    依据 figure_spec / 已有 SVG / 栅格图生成或修复 figure.svg
  export    把 figure.svg 导出为 PNG/PDF（外部渲染器优先，纯标准库光栅化降级）
  merge     把 evidence_map / check_report / 导出记录合并进 result.json
  validate  校验 result.json 契约与产物完整性
  run       一键顺序执行 scaffold -> inspect -> repair -> export -> merge -> validate

默认（无子命令）：打印帮助并退出 0；不静默覆盖已有产物（scaffold 除外）。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="XRD 图稿自查与修复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=C.cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="抽取材料并运行 XRD 自查")
    i.set_defaults(func=C.cmd_inspect)

    r = sub.add_parser("repair", parents=[common], help="生成/修复 figure.svg")
    r.set_defaults(func=C.cmd_repair)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=C.cmd_export)

    m = sub.add_parser("merge", parents=[common], help="合并证据/检查/导出记录进 result.json")
    m.add_argument("--result", required=True)
    m.set_defaults(func=C.cmd_merge)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=C.cmd_validate)

    ru = sub.add_parser("run", parents=[common], help="一键执行完整管线")
    ru.set_defaults(func=C.cmd_run)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
