#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 去冗余防御性表达 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py scan      --draft /input/materials/xxx.md --work /app/work
  python3 scripts/main.py validate  --audit /app/work/defense_audit.json \
                                    --draft /app/output/manuscript_revised.md \
                                    --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py check     --audit /app/work/defense_audit.json \
                                    --draft /app/output/manuscript_revised.md \
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令含义与在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成科研内容，只做骨架落盘、候选扫描、溯源校验、边界检查与合并。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 强制 UTF-8 输出，避免 Windows/非 UTF-8 locale 下中文 JSON 乱码
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

import core_impl  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="去冗余防御性表达 Skill：骨架落盘 / 候选扫描 / 溯源校验 / 边界检查 / 合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_scan = sub.add_parser("scan", help="扫描草稿定位候选防御性表达（只提候选，不删改）")
    p_scan.add_argument("--draft", required=True)
    p_scan.add_argument("--work", default="/app/work")
    p_scan.add_argument("--out", default=None, help="候选文件输出路径，默认 work/defense_candidates.json")

    p_val = sub.add_parser("validate", help="校验 defense_audit.json 溯源（locator+quote）与决策合法性")
    p_val.add_argument("--audit", required=True)
    p_val.add_argument("--draft", required=True)
    p_val.add_argument("--index", required=True)
    p_val.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="边界保护检查：必要限定/授权范围不得被删")
    p_chk.add_argument("--audit", required=True)
    p_chk.add_argument("--draft", required=True)
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="Step 4：合并 audit/plan/index/校验报告到 result.json")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "scan":
        if not os.path.isfile(args.draft):
            print(json.dumps({"ok": False, "error": f"draft 不存在: {args.draft}"}, ensure_ascii=False))
            return 1
        text = core_impl.read_text(args.draft)
        cands = core_impl.scan_defensive(text)
        out = args.out or os.path.join(args.work, "defense_candidates.json")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        obj = {
            "draft": args.draft,
            "count": len(cands),
            "candidates": cands,
            "note": "候选仅由词表定位，需 Agent 逐条复核并分类后写入 defense_audit.json。",
        }
        core_impl.write_json(out, obj)
        _p(obj)
    elif args.cmd == "validate":
        _p(core_impl.validate_audit(args.audit, args.draft, args.index, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_boundary(args.audit, args.draft, args.result, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
