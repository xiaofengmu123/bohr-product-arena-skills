#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 中英术语库建设 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py normalize --work /app/work
  python3 scripts/main.py reconcile --work /app/work
  python3 scripts/main.py validate  --work /app/work --output /app/output
  python3 scripts/main.py emit      --work /app/work --output /app/output
  python3 scripts/main.py selfcheck

本脚本不生成科研内容；只做骨架落盘、规范化、去重提案、全图校验与落盘。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import skill_lib  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _load_working(work):
    path = os.path.join(work, "working.json")
    obj, err = skill_lib.load_json(path)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return None
    return obj


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="中英术语库建设 Skill：骨架 / 规范化 / 去重 / 校验 / 落盘",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Step 0：前 3 分钟落盘 partial 骨架")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_norm = sub.add_parser("normalize", help="填稳定 ID、规范化中英文")
    p_norm.add_argument("--work", default="/app/work")

    p_rec = sub.add_parser("reconcile", help="检测重复词形，输出合并提案")
    p_rec.add_argument("--work", default="/app/work")

    p_val = sub.add_parser("validate", help="全图引用完整性校验")
    p_val.add_argument("--work", default="/app/work")
    p_val.add_argument("--output", default="/app/output")

    p_emit = sub.add_parser("emit", help="由 working model 落盘 7 个交付物 + result.json")
    p_emit.add_argument("--work", default="/app/work")
    p_emit.add_argument("--output", default="/app/output")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 为通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(skill_lib.bootstrap_result(args.input, args.output, args.work))
    elif args.cmd == "normalize":
        wm = _load_working(args.work)
        if wm is None:
            return 1
        _p(skill_lib.normalize_model(wm))
        skill_lib.save_json(os.path.join(args.work, "working.json"), wm)
    elif args.cmd == "reconcile":
        wm = _load_working(args.work)
        if wm is None:
            return 1
        _p(skill_lib.reconcile_model(wm))
        skill_lib.save_json(os.path.join(args.work, "working.json"), wm)
    elif args.cmd == "validate":
        wm = _load_working(args.work)
        if wm is None:
            return 1
        ok, rep = skill_lib.validate_model(wm, output_dir=args.output)
        skill_lib.save_json(os.path.join(args.work, "validation_report.json"), rep)
        _p(rep)
        return 0 if ok else 1
    elif args.cmd == "emit":
        wm = _load_working(args.work)
        if wm is None:
            return 1
        _p(skill_lib.emit_model(wm, args.output, args.work))
    elif args.cmd == "selfcheck":
        rep = skill_lib.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
