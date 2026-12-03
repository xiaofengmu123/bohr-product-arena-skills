#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication Skill 运行时脚手架（仅依赖 Python 标准库）。

子命令：
  discover  扫描 /input，发现 case.json、task.md 与材料 → work/input_manifest.json
  skeleton  依据 case.json 的 output_contract 先落盘合法 result.json 骨架（status=partial）
  index     把材料切成带稳定 locator 的证据语料 → work/evidence_corpus.jsonl
  validate  校验 result.json 结构/断言形态，生成 report.md 摘要
  run       一键 discover → skeleton → index → validate，秒级落盘安全骨架

缺省路径：--input /input --output /app/output --work /app/work
退出码：0=通过；2=调用/参数错误；其余非 0=硬错误需修复。任何子命令都不会因
输入异常而崩溃——写盘路径统一走原子写 + 最小合法 JSON 兜底。
"""
import argparse
import json
import os
import sys

from core_impl import (
    CANONICAL_CONTRACT, VERSION,
    build_evidence_index, build_report, build_skeleton, dumps,
    find_case_id, find_output_contract,
    normalize_contract, read_json, scan_input,
    validate_result, write_json_safely,
)


def load_case_doc(input_dir):
    """读 case.json，返回 (case_obj, contract, case_id, hard_errors, case_path)。

    hard_errors 仅记录「无法读取输入契约」这类硬失败（缺文件/坏 JSON）；
    case_id 缺失或 output_contract 缺失属软降级，由调用方回退并写 degradations，
    不升级为 input_error。
    """
    case_path = None
    for dirpath, _d, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn.lower() == "case.json":
                case_path = os.path.join(dirpath, fn)
                break
        if case_path:
            break
    if not case_path:
        return None, None, None, ["case_json_missing"], None
    obj, err = read_json(case_path)
    if obj is None:
        return None, None, None, ["case_json_unreadable:" + err], case_path
    case_id = find_case_id(obj)
    raw = find_output_contract(obj)
    contract = normalize_contract(raw) if raw is not None else None
    return obj, contract, case_id, [], case_path


def cmd_discover(args):
    manifest = scan_input(args.input)
    os.makedirs(args.work, exist_ok=True)
    out = os.path.join(args.work, "input_manifest.json")
    import core_impl
    core_impl.atomic_write_text(out, dumps(manifest))
    n_m = len(manifest.get("materials", []))
    n_w = len(manifest.get("warnings", []))
    print("discover: case=%d task=%d materials=%d warnings=%d" %
          (len(manifest.get("case_files", [])),
           len(manifest.get("task_files", [])), n_m, n_w))
    print("manifest: %s" % out)
    return 0


def cmd_skeleton(args):
    obj, contract, case_id, errors, case_path = load_case_doc(args.input)
    cid = case_id or "unknown"
    degradations = []
    if contract is None:
        contract = dict(CANONICAL_CONTRACT)
        degradations.append({
            "reason": "contract_fallback",
            "note": "output_contract 缺失，回退到标准断言结构（assertions/evidence_map/answer_summary）",
        })
    if not case_id:
        degradations.append({
            "reason": "case_id_fallback",
            "note": "case.json 未提供 case_id，使用占位值 unknown",
        })
    result = build_skeleton(cid, contract, errors=errors)
    result["degradations"].extend(degradations)
    os.makedirs(args.output, exist_ok=True)
    write_json_safely(os.path.join(args.output, "result.json"), result, cid)
    build_report(result, [], os.path.join(args.output, "report.md"))
    print("skeleton: result.json status=%s case_id=%s contract_fields=%d" %
          (result["status"], cid, len(contract or {})))
    return 0


def cmd_index(args):
    manifest_path = os.path.join(args.work, "input_manifest.json")
    manifest, err = read_json(manifest_path)
    if manifest is None:
        manifest = scan_input(args.input)
        os.makedirs(args.work, exist_ok=True)
        import core_impl
        core_impl.atomic_write_text(manifest_path, dumps(manifest))
    os.makedirs(args.work, exist_ok=True)
    records, degradations = build_evidence_index(manifest, args.input, args.work)
    corpus_path = os.path.join(args.work, "evidence_corpus.jsonl")
    import core_impl
    with open(corpus_path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    summary = {"records": len(records), "degradations": degradations}
    core_impl.atomic_write_text(
        os.path.join(args.work, "index_summary.json"), dumps(summary))
    print("index: records=%d degradations=%d" % (len(records), len(degradations)))
    print("corpus: %s" % corpus_path)
    return 0


def cmd_validate(args):
    result_path = os.path.join(args.output, "result.json")
    obj, err = read_json(result_path)
    if obj is None:
        # 结果缺失或坏 JSON：写入最小合法产物并返回硬错误码（不崩溃）。
        fallback = build_skeleton("unknown", dict(CANONICAL_CONTRACT),
                                  errors=["result_json_unreadable:" + str(err)])
        write_json_safely(result_path, fallback, "unknown")
        print("validate: FAIL (result unreadable, minimal fallback written)")
        return 1
    _, contract, case_id, _, _ = load_case_doc(args.input)
    if contract is None:
        contract = dict(CANONICAL_CONTRACT)
    issues = validate_result(obj, contract)
    build_report(obj, issues, os.path.join(args.output, "report.md"))
    for it in issues:
        print("issue: %s" % it)
    if issues:
        print("validate: FAIL (%d issues)" % len(issues))
        return 1
    print("validate: OK status=%s case_id=%s" % (obj.get("status"), obj.get("case_id")))
    return 0


def cmd_run(args):
    code = cmd_discover(args)
    if code:
        return code
    code = cmd_skeleton(args)
    if code:
        return code
    code = cmd_index(args)
    if code:
        return code
    return cmd_validate(args)


def build_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Nanopublication 运行时脚手架（鲁棒性优先，v%s）" % VERSION)
    p.add_argument("--input", default="/input", help="输入目录（缺省 /input）")
    p.add_argument("--output", default="/app/output", help="产物目录（缺省 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（缺省 /app/work）")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("discover", help="扫描输入目录，生成 input_manifest.json")
    sub.add_parser("skeleton", help="落盘 result.json 合法骨架（status=partial）")
    sub.add_parser("index", help="构建 evidence_corpus.jsonl 证据语料")
    sub.add_parser("validate", help="校验 result.json 并生成 report.md")
    sub.add_parser("run", help="一键 discover→skeleton→index→validate")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 2
    handlers = {
        "discover": cmd_discover,
        "skeleton": cmd_skeleton,
        "index": cmd_index,
        "validate": cmd_validate,
        "run": cmd_run,
    }
    try:
        return handlers[args.cmd](args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as e:  # 兜底：任何未预期异常都转成退出码，不裸崩。
        print("error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
