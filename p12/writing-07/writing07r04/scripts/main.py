#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 边界感知科研写作 Skill 统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py record    --result /app/output/result.json --kind turn --data '{"turn_id":"T01",...}'
  python3 scripts/main.py record    --result /app/output/result.json --kind evidence --data '{"claim_id":"E01",...}'
  python3 scripts/main.py evidence  --result /app/output/result.json --work /app/work
  python3 scripts/main.py check     --result /app/output/result.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

各子命令的含义与在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成科研内容，只落盘骨架、增量记录、校验证据与一致性、跑自检。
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
        description="边界感知科研写作 Skill：骨架落盘 / 增量记录 / 证据溯源校验 / 一致性检查 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料/轮次索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_rec = sub.add_parser("record", help="Step 2：增量追加 turn/evidence/uncertainty/pending_human/limitation")
    p_rec.add_argument("--result", required=True)
    p_rec.add_argument("--kind", required=True,
                       choices=["turn", "evidence", "uncertainty", "pending_human", "limitation"])
    p_rec.add_argument("--data", required=True, help="单条 JSON 对象或 JSON 数组")

    p_ev = sub.add_parser("evidence", help="Step 3：证据溯源校验（locator + 逐字 quote）")
    p_ev.add_argument("--result", required=True)
    p_ev.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="Step 3：四元组/状态/不确定项一致性检查")
    p_chk.add_argument("--result", required=True)
    p_chk.add_argument("--work", default="/app/work")

    p_mrg = sub.add_parser("merge", help="Step 4：合并报告，回填 sources，按规则提升 status")
    p_mrg.add_argument("--result", required=True)
    p_mrg.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "record":
        try:
            data = json.loads(args.data)
        except json.JSONDecodeError as e:
            _p({"ok": False, "error": "bad_data_json:%s" % e})
            return 2
        _p(core_impl.record_entry(args.result, args.kind, data))
    elif args.cmd == "evidence":
        _p(core_impl.validate_evidence(args.result, args.work))
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.result, args.work))
    elif args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
