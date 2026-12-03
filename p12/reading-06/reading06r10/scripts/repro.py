"""repro.py — 论文复现与方法验证 Skill 的编排入口（纯标准库）。

子命令：
  bootstrap  发现 /input 材料，写 /app/output/result.json 骨架 + /app/work/manifest.json
  ledger     在 /app/work 初始化复现台账模板（中间表示），可 --merge 合并已有台账
  tolerance  对两个数值做容差比较，输出 JSON（复现指标核对的确定性辅助）
  verify     校验 result.json 与台账，打印问题清单；退出码 0=通过，非 0=未通过
  finalize   最终校验并打印人类可读摘要（等价 verify，附分级提示）

调用约定（相对路径、--input/--output/--work 默认指向运行时目录）：
  python3 -B scripts/repro.py bootstrap --input /input --output /app/output --work /app/work
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core_impl as core

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="repro.py",
        description="论文复现与方法验证 Skill：复现台账 + 结果契约编排",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_io(p):
        p.add_argument("--input", default=DEFAULT_INPUT)
        p.add_argument("--output", default=DEFAULT_OUTPUT)
        p.add_argument("--work", default=DEFAULT_WORK)

    add_io(sub.add_parser("bootstrap", help="写 result.json 骨架与 manifest"))
    ledger_p = sub.add_parser("ledger", help="初始化复现台账")
    ledger_p.add_argument("--merge", action="store_true",
                          help="若台账已存在则读取合并（保留已有 items），否则新建")
    add_io(ledger_p)
    add_io(sub.add_parser("verify", help="校验 result.json 与台账"))
    add_io(sub.add_parser("finalize", help="最终校验并打印摘要"))

    tol = sub.add_parser("tolerance", help="容差比较")
    tol.add_argument("--paper", required=True, help="论文声明值")
    tol.add_argument("--observed", required=True, help="实测值")
    tol.add_argument("--tol", required=True, type=float, help="容差数值")
    tol.add_argument("--mode", choices=["abs", "rel"], default="abs",
                     help="abs 绝对容差 / rel 相对容差")
    return parser.parse_args(argv)


def cmd_bootstrap(args) -> int:
    case, case_err = core.load_json(str(Path(args.input) / "case.json"))
    case_state = None
    if case is None:
        # 区分坏 JSON 与缺失：二者降级状态不同
        if case_err and case_err.startswith("bad_json"):
            case_state = "bad_json"
        else:
            case_state = "missing"
        case_err = case_err or "case_json_missing"
    contract = core.get_contract(case)
    scan = core.scan_input(args.input)
    errors = list(scan.get("errors", []))
    if case_err:
        errors.append(case_err)
    result = core.build_skeleton(case, contract, scan, errors,
                                 case_state=case_state)

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    core.write_json(str(out / "result.json"), result)

    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": core.SCHEMA_VERSION,
        "case_id": result["case_id"],
        "contract_keys": list(contract.keys()),
        "input_root": args.input,
        "files": scan.get("files", []),
        "scan_errors": errors,
    }
    core.write_json(str(work / "manifest.json"), manifest)

    print(f"bootstrap: case_id={result['case_id']} status={result['status']} "
          f"contract_fields={len(contract)} files={len(scan.get('files', []))}")
    return 0


def cmd_ledger(args) -> int:
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    path = work / "repro_ledger.json"
    case, _ = core.load_json(str(Path(args.input) / "case.json"))
    case_id = core.get_case_id(case)

    if args.merge and path.exists():
        existing, err = core.load_json(str(path))
        if existing is None:
            print(f"ledger: existing ledger unreadable ({err}), start fresh",
                  file=sys.stderr)
            existing = core.init_ledger(case_id)
    else:
        existing = core.init_ledger(case_id)

    if not isinstance(existing, dict) or "items" not in existing:
        existing = core.init_ledger(case_id)
    existing.setdefault("case_id", case_id)
    existing.setdefault("schema_version", core.LEDGER_VERSION)
    core.write_json(str(path), existing)
    print(f"ledger: {path} items={len(existing.get('items', []))}")
    return 0


def cmd_verify(args) -> int:
    case, case_err = core.load_json(str(Path(args.input) / "case.json"))
    contract = core.get_contract(case)
    result, res_err = core.load_json(str(Path(args.output) / "result.json"))
    if case_err:
        print(f"WARN case.json: {case_err}", file=sys.stderr)
    if res_err:
        print(f"FAIL result.json unreadable: {res_err}", file=sys.stderr)
        return 1

    issues = core.validate_result(result, contract)
    ledger_path = Path(args.work) / "repro_ledger.json"
    if ledger_path.exists():
        ledger, led_err = core.load_json(str(ledger_path))
        if led_err:
            print(f"WARN ledger unreadable: {led_err}", file=sys.stderr)
        else:
            issues += core.validate_ledger(ledger)

    if issues:
        print(f"FAIL verify: {len(issues)} issue(s)")
        for it in issues:
            print(f"  - {it}")
        return 1
    print("PASS verify: contract fields complete, evidence + ledger valid")
    return 0


def cmd_finalize(args) -> int:
    code = cmd_verify(args)
    if code != 0:
        return code
    result, _ = core.load_json(str(Path(args.output) / "result.json"))
    status = result.get("status")
    tip = {
        "ok": "结论与证据齐备，可交付。",
        "partial": "部分完成：在 pending_human/limitations 中列出缺口。",
        "insufficient_evidence": "材料不足：不补造，列 not_reported。",
        "input_error": "输入异常：定位 case.json/材料并说明原因。",
    }.get(status, "")
    print(f"finalize: status={status} — {tip}")
    return 0


def cmd_tolerance(args) -> int:
    out = core.compare_with_tolerance(
        args.paper, args.observed,
        {"type": args.mode, "value": args.tol},
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    args = _parse_args(argv)
    handlers = {
        "bootstrap": cmd_bootstrap,
        "ledger": cmd_ledger,
        "verify": cmd_verify,
        "finalize": cmd_finalize,
        "tolerance": cmd_tolerance,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
