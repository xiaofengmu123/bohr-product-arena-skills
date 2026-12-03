#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 边界识别与任务切换 Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）下用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py classify  --request <file> [--attachments f1,f2] [--history <file>]
  python3 scripts/main.py record    --record <turn.json> --work /app/work
  python3 scripts/main.py check     --work /app/work [--result /app/output/result.json]
  python3 scripts/main.py merge     --work /app/work --output /app/output
  python3 scripts/main.py selfcheck

子命令与 SKILL.md 执行流程对应：init=Step0 骨架落盘，classify=Step1 建议，
record=Step2 逐轮台账，check/merge=Step3-4 复核收口，selfcheck=提交前自检。
本脚本不生成科研内容，只做发现、建议、校验与收口。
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


def _load_record(path):
    d = core_impl._safe_json(path)
    return d if isinstance(d, dict) else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="边界识别与任务切换 Skill：骨架落盘 / 启发式分类 / 台账记录 / 校验收口",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step0：落盘状态骨架与 result.json 骨架")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_cls = sub.add_parser("classify", help="Step1：对一轮请求做启发式分类建议")
    p_cls.add_argument("--request", required=True, help="请求文本或含该文本的文件路径")
    p_cls.add_argument("--attachments", default="", help="逗号分隔的附件文件名")
    p_cls.add_argument("--history", default=None, help="历史台账 JSON（可选）")

    p_rec = sub.add_parser("record", help="Step2：校验并追加一轮判定到台账")
    p_rec.add_argument("--record", required=True, help="单轮判定 JSON 文件路径")
    p_rec.add_argument("--work", default="/app/work")

    p_chk = sub.add_parser("check", help="Step3：结构与边界一致性检查")
    p_chk.add_argument("--work", default="/app/work")
    p_chk.add_argument("--result", default=None)

    p_mrg = sub.add_parser("merge", help="Step4：合并台账为最终 result.json")
    p_mrg.add_argument("--work", default="/app/work")
    p_mrg.add_argument("--output", default="/app/output")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_state(args.input, args.output, args.work))
    elif args.cmd == "classify":
        req = args.request
        if os.path.exists(req):
            req = core_impl.read_text(req) or req
        att = [a.strip() for a in args.attachments.split(",") if a.strip()]
        hist = core_impl._safe_json(args.history) if args.history and os.path.exists(args.history) else []
        if not isinstance(hist, list):
            hist = hist.get("turns", []) if isinstance(hist, dict) else []
        _p(core_impl.classify_turn(req, attachments=att, history=hist))
    elif args.cmd == "record":
        rec = _load_record(args.record)
        if rec is None:
            _p({"ok": False, "error": "record 文件不是合法 JSON 对象"})
            return 2
        state = core_impl.load_state(args.work)
        if state is None:
            _p({"ok": False, "error": "state.json 缺失，先运行 init"})
            return 2
        errs = core_impl.validate_record(rec)
        if errs:
            _p({"ok": False, "errors": errs})
            return 3
        state["turns"].append(rec)
        core_impl._append_log(state, "record", "追加 %s (%s)" % (
            rec.get("turn_id"), rec.get("action")))
        core_impl._write_json(os.path.join(args.work, "state.json"), state)
        _p({"ok": True, "turn": rec.get("turn_id"), "turn_count": len(state["turns"])})
    elif args.cmd == "check":
        _p(core_impl.check_consistency(args.work, args.result))
    elif args.cmd == "merge":
        _p(core_impl.merge_result(args.work, args.output))
    elif args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
