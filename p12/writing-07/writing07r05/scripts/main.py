#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 边界识别与任务切换 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py state     --input /input --output /app/output --work /app/work
  python3 scripts/main.py classify  --text "本轮请求原文" [--attachments "a.txt,b.json"]
  python3 scripts/main.py record    --output /app/output --work /app/work --turn-id T01 \
                                    --boundary-file /app/work/boundary_T01.json \
                                    [--deliverable-file /app/output/T01.md] [--note "..." ]
  python3 scripts/main.py check     --output /app/output --work /app/work
  python3 scripts/main.py selfcheck

各子命令含义见 SKILL.md 与 references/。本脚本不生成科研内容，只做
骨架落盘、边界建议、逐轮记录、一致性校验与自检。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

import core_impl  # noqa: E402


def _p(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="边界识别与任务切换 Skill：骨架落盘 / 边界建议 / 逐轮记录 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 轮次索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_state = sub.add_parser("state", help="查看当前轮次、历史与建议边界卡")
    p_state.add_argument("--input", default="/input")
    p_state.add_argument("--output", default="/app/output")
    p_state.add_argument("--work", default="/app/work")

    p_cls = sub.add_parser("classify", help="对一段请求文本产出边界卡建议")
    p_cls.add_argument("--text", required=True)
    p_cls.add_argument("--attachments", default="")

    p_rec = sub.add_parser("record", help="记录一轮的边界卡与交付到 result.json")
    p_rec.add_argument("--output", default="/app/output")
    p_rec.add_argument("--work", default="/app/work")
    p_rec.add_argument("--turn-id", default=None)
    p_rec.add_argument("--boundary-file", default=None)
    p_rec.add_argument("--deliverable-file", default=None)
    p_rec.add_argument("--note", default=None)

    p_chk = sub.add_parser("check", help="校验 result.json 契约、证据与状态一致性")
    p_chk.add_argument("--output", default="/app/output")
    p_chk.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具全流程自检，退出码 0 为通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "state":
        _p(core_impl.state_command(args.input, args.output, args.work))
    elif args.cmd == "classify":
        atts = [a.strip() for a in args.attachments.split(",") if a.strip()] if args.attachments else []
        _p(core_impl.classify_boundary({"turn_id": "adhoc", "request": args.text, "attachments": atts}, []))
    elif args.cmd == "record":
        _p(core_impl.record_command(
            args.output, args.work, turn_id=args.turn_id,
            boundary_path=args.boundary_file, deliverable_path=args.deliverable_file, note=args.note))
    elif args.cmd == "check":
        _p(core_impl.check_command(args.output, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
