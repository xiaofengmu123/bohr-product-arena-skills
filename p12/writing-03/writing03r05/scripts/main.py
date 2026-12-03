#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 保真改写 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init    --input /input --output /app/output --work /app/work
  python3 scripts/main.py audit   --index /app/work/material_index.json --draft /app/output/rewrite.md --work /app/work
  python3 scripts/main.py merge   --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

本脚本不生成科研内容，只负责骨架落盘、保真审计与自检；改写内容由模型在 SKILL.md
流程约束下产出。各子命令在执行流程中的位置见 SKILL.md 与 references/。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402


def _p(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="保真改写 Skill：骨架落盘 / 保真审计 / 报告合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0：先落盘 result.json 骨架 + material_index.json")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_audit = sub.add_parser("audit", help="Step 3：核对改写稿的数字/引文/强度词/锁定范围")
    p_audit.add_argument("--index", required=True)
    p_audit.add_argument("--draft", required=True)
    p_audit.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="Step 4：合并审计报告到 result.json 并诚实回填状态")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "audit":
        index, err = core_impl.read_json_robust(args.index)
        if index is None:
            print("error: material_index 不可读: %s" % err, file=sys.stderr)
            return 2
        report = core_impl.audit_fidelity(index, args.draft)
        core_impl.write_json(os.path.join(args.work, "audit_report.json"), report)
        _p(report)
        return 0 if report.get("pass") else 1
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
