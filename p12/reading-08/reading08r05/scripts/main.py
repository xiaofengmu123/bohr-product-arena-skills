#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication Skill 运行时 CLI（仅依赖标准库）。

子命令：
  discover  扫描 /input，写 work/input_manifest.json
  skeleton  依据 case.json 的 output_contract 先落盘合法 result.json 骨架
  index     把材料切成带 locator 的证据语料，写 work/evidence_corpus.jsonl
  corpus    打印证据语料摘要（locator + 长度），供抽取阶段快速定位
  merge     把 work/draft_assertions.json 草稿合并进 result.json 并逐字校验引文
  validate  校验 result.json：契约字段、逐字引文、来源链路，写验证报告

缺省路径：--input /input --output /app/output --work /app/work
退出码：0=通过；1=硬错误（结果不可用，需修复）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core_impl as ci  # noqa: E402

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
DEFAULT_DRAFT = "/app/work/draft_assertions.json"


def _common(argv, desc):
    p = argparse.ArgumentParser(description=desc)
    p.add_argument("--input", default=DEFAULT_INPUT)
    p.add_argument("--output", default=DEFAULT_OUTPUT)
    p.add_argument("--work", default=DEFAULT_WORK)
    p.add_argument("--draft", default=DEFAULT_DRAFT)
    return p.parse_args(argv)


def _load_case(root, manifest):
    case = None
    errs = []
    for rel in (manifest or {}).get("case_files", []) or []:
        path = os.path.join(root, rel)
        obj, err = ci.read_json(path)
        if obj is not None:
            case = obj
            break
        errs.append(err)
    if case is None and (manifest or {}).get("case_files"):
        # 文件存在但 JSON 坏了
        return None, "bad_case_json:" + "; ".join(errs)
    if case is None:
        # 尝试直接找
        direct = os.path.join(root, "case.json")
        if os.path.isfile(direct):
            obj, err = ci.read_json(direct)
            if obj is not None:
                case = obj
            else:
                return None, "bad_case_json:" + str(err)
    return case, None


def cmd_discover(args):
    manifest = ci.scan_input(args.input)
    err = ci.write_manifest(args.work, manifest)
    if err:
        print("ERROR", err)
        return 1
    print("case_files:", manifest["case_files"])
    print("task_files:", manifest["task_files"])
    print("materials:", len(manifest["materials"]))
    for w in manifest["warnings"]:
        print("warning:", w)
    return 0


def cmd_skeleton(args):
    manifest, _ = ci.load_manifest(args.work)
    if manifest is None:
        manifest = ci.scan_input(args.input)
        ci.write_manifest(args.work, manifest)
    case, err = _load_case(args.input, manifest)
    cid = ci.find_case_id(case) if case else None
    if case is None:
        # 坏输入也落骨架，但诚实标 input_error
        cid = cid or "unknown"
        contract = {}
        status = "input_error"
        note = "case.json 不可读或缺失: " + (err or "not_found")
    else:
        contract_raw = ci.find_output_contract(case)
        contract = ci.normalize_contract(contract_raw) if contract_raw is not None else ci.CANONICAL_CONTRACT
        status = "partial"
        note = "output_contract 字段数=%d" % len(contract)
    result = ci.build_skeleton(cid, contract)
    result["status"] = status
    if case is None:
        result["errors"].append({"reason": "case_unavailable", "detail": note})
    result["change_log"][-1]["note"] = note + "; " + result["change_log"][-1]["note"]
    out = os.path.join(args.output, "result.json")
    e = ci.safe_write_json(out, result)
    if e:
        print("ERROR", e)
        return 1
    print("skeleton:", out, "status=", result["status"],
          "contract_fields=", len(contract))
    return 0


def cmd_index(args):
    manifest, _ = ci.load_manifest(args.work)
    if manifest is None:
        manifest = ci.scan_input(args.input)
        ci.write_manifest(args.work, manifest)
    corpus, warnings = ci.index_material(args.input, args.work, manifest)
    n_ok = sum(1 for c in corpus if c.get("kind") == "paragraph")
    n_fail = sum(1 for c in corpus if c.get("kind") == "extraction_failed")
    print("corpus_entries:", len(corpus), "paragraphs:", n_ok, "failed:", n_fail)
    for w in warnings:
        print("warning:", w)
    return 0


def cmd_corpus(args):
    path = os.path.join(args.work, "corpus_summary.json")
    if not os.path.isfile(path):
        print("ERROR corpus_summary.json 不存在，先运行 index")
        return 1
    summary, err = ci.read_json(path)
    if summary is None:
        print("ERROR", err)
        return 1
    for it in summary.get("items", []):
        print("%-40s p=%-4s par=%-4s chars=%-6d %s" % (
            it.get("locator"), it.get("page"), it.get("paragraph"),
            it.get("chars"), it.get("flag") or ""))
    return 0


def cmd_merge(args):
    out = os.path.join(args.output, "result.json")
    result, err = ci.read_json(out)
    if result is None:
        # 无骨架则重建
        manifest, _ = ci.load_manifest(args.work)
        if manifest is None:
            manifest = ci.scan_input(args.input)
        case, _err = _load_case(args.input, manifest)
        contract_raw = ci.find_output_contract(case) if case else None
        contract = ci.normalize_contract(contract_raw) if contract_raw is not None else ci.CANONICAL_CONTRACT
        result = ci.build_skeleton(ci.find_case_id(case) if case else "unknown", contract)

    draft = None
    if os.path.isfile(args.draft):
        draft, derr = ci.read_json(args.draft)
        if draft is None:
            print("warning: 草稿 JSON 不可读，跳过:", derr)
            draft = {}
    else:
        print("warning: 草稿不存在:", args.draft)

    # 重新加载真实契约，供 auto-map 使用
    manifest, _ = ci.load_manifest(args.work)
    if manifest is None:
        manifest = ci.scan_input(args.input)
    case, _ = _load_case(args.input, manifest)
    contract_raw = ci.find_output_contract(case) if case else None
    contract = ci.normalize_contract(contract_raw) if contract_raw is not None else ci.CANONICAL_CONTRACT

    rows, _ = ci.load_corpus(args.work)
    corpus_idx = ci.build_corpus_index(rows)
    result, notes = ci.merge_draft(result, draft, contract, corpus_idx)
    e = ci.safe_write_json(out, result)
    if e:
        print("ERROR", e)
        return 1
    print("merged:", out)
    for n in notes:
        print("note:", n)
    return 0


def cmd_validate(args):
    out = os.path.join(args.output, "result.json")
    result, err = ci.read_json(out)
    if result is None:
        print("ERROR result.json 不可读:", err)
        return 1
    manifest, _ = ci.load_manifest(args.work)
    if manifest is None:
        manifest = ci.scan_input(args.input)
    case, _ = _load_case(args.input, manifest)
    contract_raw = ci.find_output_contract(case) if case else None
    contract = ci.normalize_contract(contract_raw) if contract_raw is not None else ci.CANONICAL_CONTRACT
    rows, _ = ci.load_corpus(args.work)
    corpus_idx = ci.build_corpus_index(rows)

    issues, critical = ci.validate_result(result, contract, corpus_idx)
    report = {
        "case_id": result.get("case_id"),
        "contract_fields": len(contract),
        "assertion_count": len((result.get("nanopublication") or {}).get("assertions") or []),
        "issues": issues,
        "critical": critical,
    }
    ci.safe_write_json(os.path.join(args.output, "validation_report.json"), report)
    for i in critical:
        print("CRITICAL:", i)
    for i in issues:
        print(i["level"].upper() + ":", i)
    print("summary:", json.dumps({
        "critical": len(critical), "warnings": len(issues),
        "assertions": report["assertion_count"]}, ensure_ascii=False))
    return 1 if critical else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="main.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("discover", help="扫描输入目录")
    sub.add_parser("skeleton", help="落盘 result.json 骨架")
    sub.add_parser("index", help="建立证据语料")
    sub.add_parser("corpus", help="打印证据语料摘要")
    sub.add_parser("merge", help="合并草稿断言到 result.json")
    sub.add_parser("validate", help="校验 result.json")

    args, rest = parser.parse_known_args(argv)
    if args.cmd is None:
        parser.print_help()
        return 0
    # 解析子命令参数（允许子命令后追加 --input 等）
    if args.cmd == "discover":
        a = _common(rest, "discover")
        return cmd_discover(a)
    if args.cmd == "skeleton":
        a = _common(rest, "skeleton")
        return cmd_skeleton(a)
    if args.cmd == "index":
        a = _common(rest, "index")
        return cmd_index(a)
    if args.cmd == "corpus":
        a = _common(rest, "corpus")
        return cmd_corpus(a)
    if args.cmd == "merge":
        a = _common(rest, "merge")
        return cmd_merge(a)
    if args.cmd == "validate":
        a = _common(rest, "validate")
        return cmd_validate(a)
    return 1


if __name__ == "__main__":
    sys.exit(main())
