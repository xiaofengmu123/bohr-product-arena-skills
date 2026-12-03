#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研写作·边界识别与任务切换 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init     --input /input --output /app/output --work /app/work
  python3 scripts/main.py turns    --input /input --work /app/work
  python3 scripts/main.py check    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge    --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

语义判断（动作/对象/版本/范围）由宿主 Agent 依 SKILL.md 完成并写回 result.json；
本脚本只做确定性骨架、轮次抽取、证据校验、报告合并与自检，不生成科研内容。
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
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="科研写作·边界识别与任务切换 Skill：骨架落盘 / 轮次抽取 / 决策校验 / 收口自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 轮次/材料索引")
    p_init.add_argument("--input", default=core_impl.DEFAULT_INPUT)
    p_init.add_argument("--output", default=core_impl.DEFAULT_OUTPUT)
    p_init.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_turns = sub.add_parser("turns", help="抽取并打印规范化轮次表与材料索引（供 Agent 逐轮判断）")
    p_turns.add_argument("--input", default=core_impl.DEFAULT_INPUT)
    p_turns.add_argument("--work", default=core_impl.DEFAULT_WORK)

    p_chk = sub.add_parser("check", help="校验 result.json 的决策/证据/交付件一致性")
    p_chk.add_argument("--result", default=os.path.join(core_impl.DEFAULT_OUTPUT, "result.json"))
    p_chk.add_argument("--work", default=core_impl.DEFAULT_WORK)
    p_chk.add_argument("--write", action="store_true",
                       help="把校验报告写入 work/check_report.json（供 merge 使用）")

    p_merge = sub.add_parser("merge", help="合并 check 报告到 result.json，按证据提升状态")
    p_merge.add_argument("--result", default=os.path.join(core_impl.DEFAULT_OUTPUT, "result.json"))
    p_merge.add_argument("--work", default=core_impl.DEFAULT_WORK)

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "turns":
        work = core_impl.Path(args.work)
        ctx, err = core_impl.load_json(str(work / "turn_context.json"))
        if ctx is None:
            print("turn_context.json missing (%s); run init first" % err, file=sys.stderr)
            return 1
        _p({"case_id": ctx.get("case_id"),
            "turns": ctx.get("turns", []),
            "materials": ctx.get("materials", [])})
    elif args.cmd == "check":
        rep = core_impl.validate_result(args.result, args.work)
        if args.write:
            core_impl.write_json(core_impl.Path(args.work) / "check_report.json", rep)
        _p(rep)
        # 校验结果由报告 ok 字段承载，退出码恒为 0；是否收口由 selfcheck 判定。
        return 0
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
