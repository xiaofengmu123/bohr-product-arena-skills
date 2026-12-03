#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 去冗余防御性表达 Skill 的统一入口（纯标准库）。

用法（在 Skill 根目录 /skills/weekly-skill 下用相对路径调用）：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py scan      --draft <原稿路径> --work /app/work
  python3 scripts/main.py protect   --draft <原稿路径> --index /app/work/material_index.json --work /app/work
  python3 scripts/main.py apply     --plan /app/work/edit_plan.json --original <原稿路径> \
                                    --output /app/output/manuscript_revised.md --work /app/work
  python3 scripts/main.py verify    --original <原稿路径> --revised /app/output/manuscript_revised.md \
                                    --plan /app/work/edit_plan.json \
                                    --protection /app/work/protection_manifest.json \
                                    --scan /app/work/defense_candidates.json --work /app/work
  python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck
  python3 scripts/main.py --help

各子命令含义与在 SKILL.md 执行流程中的位置见 SKILL.md 与 references/。
本脚本不生成科研内容，只做骨架落盘、候选扫描、保护抽取、编辑重放、三查与合并。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

import core_impl  # noqa: E402


def _p(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _load_list(path, key):
    obj, _err = core_impl.read_json(path)
    if isinstance(obj, dict):
        return obj.get(key, []) or []
    return obj if isinstance(obj, list) else []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="去冗余防御性表达 Skill：骨架落盘 / 候选扫描 / 保护抽取 / 编辑重放 / 三查 / 合并 / 自检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="前 3 分钟必做：落盘 result.json 骨架 + 材料索引")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_scan = sub.add_parser("scan", help="扫描原稿定位候选防御性表达（只提候选，不删改）")
    p_scan.add_argument("--draft", required=True)
    p_scan.add_argument("--work", default="/app/work")
    p_scan.add_argument("--out", default=None, help="候选文件输出路径，默认 work/defense_candidates.json")

    p_prot = sub.add_parser("protect", help="抽取保护清单候选（边界先行）")
    p_prot.add_argument("--draft", required=True)
    p_prot.add_argument("--index", default=None)
    p_prot.add_argument("--work", default="/app/work")
    p_prot.add_argument("--out", default=None, help="保护候选输出路径，默认 work/protection_candidates.json")

    p_apply = sub.add_parser("apply", help="span 锚定 + 确定性重放编辑")
    p_apply.add_argument("--plan", required=True)
    p_apply.add_argument("--original", required=True)
    p_apply.add_argument("--output", default="/app/output/manuscript_revised.md")
    p_apply.add_argument("--work", default="/app/work")

    p_ver = sub.add_parser("verify", help="completeness / boundary / fact 三查")
    p_ver.add_argument("--original", required=True)
    p_ver.add_argument("--revised", required=True)
    p_ver.add_argument("--plan", default=None)
    p_ver.add_argument("--protection", default=None)
    p_ver.add_argument("--scan", default=None)
    p_ver.add_argument("--work", default="/app/work")

    p_merge = sub.add_parser("merge", help="Step 4：合并报告到 result.json 并收口 status")
    p_merge.add_argument("--result", required=True)
    p_merge.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)

    if args.cmd == "init":
        _p(core_impl.bootstrap_result(args.input, args.output, args.work))
        return 0

    if args.cmd == "scan":
        text = core_impl.read_text(args.draft)
        if text is None:
            print(json.dumps({"ok": False, "error": "draft 不可读: %s" % args.draft}, ensure_ascii=False))
            return 1
        cands = core_impl.scan_defensive(text)
        out = args.out or os.path.join(args.work, "defense_candidates.json")
        obj = {"draft": args.draft, "count": len(cands), "candidates": cands,
               "note": "候选仅由词表定位，需 Agent 逐条复核并分类后写入 edit_plan.json。"}
        core_impl.write_json(out, obj)
        _p(obj)
        return 0

    if args.cmd == "protect":
        text = core_impl.read_text(args.draft)
        if text is None:
            print(json.dumps({"ok": False, "error": "draft 不可读: %s" % args.draft}, ensure_ascii=False))
            return 1
        idx = {}
        if args.index:
            idx, _err = core_impl.read_json(args.index)
            idx = idx if isinstance(idx, dict) else {}
        rep = core_impl.protect_candidates(text, idx)
        out = args.out or os.path.join(args.work, "protection_candidates.json")
        core_impl.write_json(out, rep)
        _p(rep)
        return 0

    if args.cmd == "apply":
        plan_obj, err = core_impl.read_json(args.plan)
        entries = plan_obj.get("entries") if isinstance(plan_obj, dict) else plan_obj
        if not isinstance(entries, list):
            print(json.dumps({"ok": False, "error": "edit_plan 不可读或缺 entries: %s" % err}, ensure_ascii=False))
            return 1
        original = core_impl.read_text(args.original)
        if original is None:
            print(json.dumps({"ok": False, "error": "original 不可读: %s" % args.original}, ensure_ascii=False))
            return 1
        revised, rep = core_impl.apply_edits(original, entries)
        core_impl.write_json(os.path.join(args.work, "apply_report.json"), rep)
        if revised is not None:
            core_impl.ensure_dir(os.path.dirname(os.path.abspath(args.output)))
            with open(args.output, "w", encoding="utf-8") as fh:
                fh.write(revised)
            rep["revised_path"] = args.output
        _p(rep)
        return 0 if rep.get("ok") else 1

    if args.cmd == "verify":
        original = core_impl.read_text(args.original)
        revised = core_impl.read_text(args.revised)
        if original is None:
            print(json.dumps({"ok": False, "error": "original 不可读: %s" % args.original}, ensure_ascii=False))
            return 1
        plan = _load_list(args.plan, "entries") if args.plan else []
        protection = _load_list(args.protection, "entries") if args.protection else []
        scan = _load_list(args.scan, "candidates") if args.scan else []
        rep = core_impl.verify(original, revised or "", plan, protection, scan)
        core_impl.write_json(os.path.join(args.work, "verify_report.json"), rep)
        _p(rep)
        return 0 if rep.get("ok") else 1

    if args.cmd == "merge":
        _p(core_impl.merge_reports(args.result, args.work))
        return 0

    if args.cmd == "selfcheck":
        rep = core_impl.selfcheck()
        _p(rep)
        return 0 if rep.get("ok") else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
