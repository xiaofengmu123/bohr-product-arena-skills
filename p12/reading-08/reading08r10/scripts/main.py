#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nanopub-reader 命令行入口。

子命令（按执行顺序）：
  discover   扫描 /input，写 work/input_manifest.json
  plan       解析 output_contract，写 work/plan.json（中间表示）
  skeleton   依据 plan 先落盘 /app/output/result.json 的 partial 骨架
  index      建证据语料 work/evidence_corpus.jsonl（稳定 locator + 全文）
  extract    读取 work/assertion_pool.jsonl，规范化 + 证据定位 + 去重 + 冲突标记，
             增量回填 result.json 的 assertions/evidence_map
  validate   契约级硬校验 result.json
  finalize   判定 status、生成 answer_summary 与 report.md
  report     仅重建 report.md（不改变 status）

缺省路径：--input /input --output /app/output --work /app/work
仅依赖标准库；退出码 0=通过，非 0=硬错误需修复。
"""
import argparse
import json
import os
import sys

from core_impl import (
    DEFAULT_PATHS, append_change, build_corpus, build_plan, build_report,
    build_skeleton, finalize, load_corpus, load_manifest, load_plan,
    load_pool, load_result, read_json, save_corpus, save_manifest, save_plan,
    save_result, scan_input, validate_result,
)


def _common(parser, args):
    if not os.path.isdir(args.input):
        return None, "input_dir_missing"
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    return args, None


def cmd_discover(args):
    if not os.path.isdir(args.input):
        save_manifest(args.work, {"root": args.input, "case_files": [],
                                  "task_files": [], "materials": [],
                                  "warnings": [{"reason": "input_dir_missing"}]})
        print("input_dir_missing: %s" % args.input)
        return 0
    manifest = scan_input(args.input)
    save_manifest(args.work, manifest)
    print("discover: materials=%d warnings=%d" %
          (len(manifest["materials"]), len(manifest["warnings"])))
    return 0


def cmd_plan(args):
    manifest = load_manifest(args.work)
    case_path = None
    if manifest.get("case_files"):
        case_path = os.path.join(args.input, manifest["case_files"][0])
    case = {}
    if case_path:
        case, err = read_json(case_path)
        if case is None:
            print("case_read_warning: %s" % err)
            case = {}
    plan = build_plan(case, manifest)
    save_plan(args.work, plan)
    print("plan: case_id=%s mode=%s contract_fields=%d" %
          (plan["case_id"], plan["target_mode"], len(plan["contract_fields"])))
    return 0


def cmd_skeleton(args):
    plan = load_plan(args.work)
    result = build_skeleton(plan)
    save_result(args.output, result)
    print("skeleton: status=%s contract_fields=%d" %
          (result["status"], len(plan.get("contract_fields", {}))))
    return 0


def cmd_index(args):
    manifest = load_manifest(args.work)
    corpus, degradations = build_corpus(manifest)
    save_corpus(args.work, corpus)
    manifest["degradations"] = degradations
    save_manifest(args.work, manifest)
    print("index: segments=%d degradations=%d" % (len(corpus), len(degradations)))
    return 0


def cmd_extract(args):
    plan = load_plan(args.work)
    corpus = load_corpus(args.work)
    pool_path = args.pool or os.path.join(args.work, "assertion_pool.jsonl")
    pool = load_pool(pool_path)
    result = load_result(args.output)
    if result is None:
        result = build_skeleton(plan)
        result.setdefault("degradations", []).append(
            {"reason": "result_missing_rebuilt_from_skeleton"})
    added, skipped = _merge(result, pool, corpus, plan)
    append_change(result, "extract", "assertions_merged",
                  "pool=%d added=%d skipped=%d" % (len(pool), added, skipped))
    save_result(args.output, result)
    print("extract: pool=%d added=%d skipped=%d" % (len(pool), added, skipped))
    return 0


def _merge(result, pool, corpus, plan):
    # 延迟导入避免循环依赖。
    from core_impl import merge_pool
    return merge_pool(result, pool, corpus, plan)


def cmd_validate(args):
    plan = load_plan(args.work)
    result = load_result(args.output)
    if result is None:
        print("validate: result_missing")
        return 1
    ok, errors, warnings = validate_result(result, plan)
    existing = set(result.get("errors", []))
    for e in errors:
        if e not in existing:
            result.setdefault("errors", []).append(e)
    append_change(result, "validate", "contract_check",
                  "ok=%s errors=%d warnings=%d" % (ok, len(errors), len(warnings)))
    save_result(args.output, result)
    print("validate: ok=%s errors=%s warnings=%s" % (ok, errors, warnings))
    return 0 if ok else 1


def cmd_finalize(args):
    plan = load_plan(args.work)
    corpus = load_corpus(args.work)
    manifest = load_manifest(args.work)
    result = load_result(args.output)
    if result is None:
        result = build_skeleton(plan)
    # 把索引阶段的降级（如 PDF 无文本层）并入结果，保证状态诚实。
    existing = {json.dumps(d, ensure_ascii=False, sort_keys=True)
                for d in result.get("degradations", []) if isinstance(d, dict)}
    for d in manifest.get("degradations", []):
        key = json.dumps(d, ensure_ascii=False, sort_keys=True)
        if key not in existing:
            result.setdefault("degradations", []).append(d)
            existing.add(key)
    finalize(result, plan, corpus)
    save_result(args.output, result)
    report = build_report(result, plan)
    with open(os.path.join(args.output, "report.md"), "w", encoding="utf-8") as f:
        f.write(report)
    print("finalize: status=%s report=written" % result["status"])
    return 0


def cmd_report(args):
    plan = load_plan(args.work)
    result = load_result(args.output)
    if result is None:
        print("report: result_missing")
        return 1
    with open(os.path.join(args.output, "report.md"), "w", encoding="utf-8") as f:
        f.write(build_report(result, plan))
    print("report: written")
    return 0


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default=DEFAULT_PATHS["input"])
    common.add_argument("--output", default=DEFAULT_PATHS["output"])
    common.add_argument("--work", default=DEFAULT_PATHS["work"])
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Nanopublication 阅读流水线：发现→计划→骨架→索引→抽取→校验→封存",
        parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("discover", "plan", "skeleton", "index", "validate",
                 "finalize", "report"):
        sub.add_parser(name, parents=[common])
    ep = sub.add_parser("extract", parents=[common])
    ep.add_argument("--pool", default=None,
                    help="断言池 JSONL 路径，缺省 work/assertion_pool.jsonl")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "discover": cmd_discover, "plan": cmd_plan, "skeleton": cmd_skeleton,
        "index": cmd_index, "extract": cmd_extract, "validate": cmd_validate,
        "finalize": cmd_finalize, "report": cmd_report,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
