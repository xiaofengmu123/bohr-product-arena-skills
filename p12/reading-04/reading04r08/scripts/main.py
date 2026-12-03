#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py —— sci-multidoc-compare 统一入口（仅 Python 标准库）。

子命令：
  bootstrap  阶段 0：扫描 /input、识别工作单与语料、落盘 result.json 骨架
                     （field_dictionary/matrix/comparability/synthesis/coverage
                      ＋ case_id/status/sources/uncertainty/pending_human/change_log）
                     ＋ plan.json / manifest.json / schema.json / documents.json 模板。
  assemble   阶段 2：读取 /app/work/documents.json，校验溯源，装配比较矩阵，
                     做 task/metric/units/material/pollutant/budget 六轴可比性检验，
                     结论一致性与冲突归因，落盘 result.json 与可编辑产物。
  verify     阶段 3：校验 result.json 契约（status 枚举、顶层键、output_contract 回填）。
  run        bootstrap + assemble 一键运行（documents.json 存在时自动装配）。

示例：
  python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py assemble  --input /input --work /app/work --output /app/output
  python3 -B scripts/main.py verify   --result /app/output/result.json --contract /input/case.json
  python3 -B scripts/main.py run      --input /input --output /app/output --work /app/work

退出码：0=成功；1=契约校验失败；2=内部致命错误。只依赖标准库。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import core_impl as core  # noqa: E402


def _add_io_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")


def cmd_bootstrap(args) -> int:
    return core.run_bootstrap(Path(args.input), Path(args.output), Path(args.work))


def cmd_assemble(args) -> int:
    return core.run_assemble(Path(args.input), Path(args.work), Path(args.output))


def cmd_verify(args) -> int:
    result, err = core.read_json_safe(Path(args.result))
    if result is None:
        print(f"[verify] {args.result} 不存在或非合法 JSON：{err}", file=sys.stderr)
        return 1
    contract = None
    if args.contract:
        cobj, _ = core.read_json_safe(Path(args.contract))
        if cobj and isinstance(cobj.get("output_contract"), dict):
            contract = cobj["output_contract"]
    errors = core.validate_result(result, contract)
    if errors:
        print("[verify] 契约校验失败：")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"[verify] 契约校验通过（status={result.get('status')}）。")
    return 0


def cmd_run(args) -> int:
    rc = core.run_bootstrap(Path(args.input), Path(args.output), Path(args.work))
    if rc != 0:
        return rc
    # documents.json 存在才装配；否则保持骨架（诚实降级）。
    if (Path(args.work) / "documents.json").exists():
        return core.run_assemble(Path(args.input), Path(args.work), Path(args.output))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="sci-multidoc-compare：科研多文档比较与整合（仅标准库）。",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p0 = sub.add_parser("bootstrap", help="阶段0：落盘 result.json 骨架与中间表示")
    _add_io_args(p0)
    p0.set_defaults(func=cmd_bootstrap)

    p1 = sub.add_parser("assemble", help="阶段2：装配比较矩阵、六轴可比性、冲突归因")
    _add_io_args(p1)
    p1.set_defaults(func=cmd_assemble)

    p2 = sub.add_parser("verify", help="阶段3：result.json 契约校验")
    p2.add_argument("--result", default="/app/output/result.json",
                    help="result.json 路径（默认 /app/output/result.json）")
    p2.add_argument("--contract", default=None,
                    help="case.json/comparison-workorder.json 路径（校验 output_contract）")
    p2.set_defaults(func=cmd_verify)

    p3 = sub.add_parser("run", help="bootstrap + assemble 一键运行")
    _add_io_args(p3)
    p3.set_defaults(func=cmd_run)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001
        try:
            out = Path(getattr(args, "output", "/app/output"))
            out.mkdir(parents=True, exist_ok=True)
            core.write_json(out / "result.json", {
                "case_id": "", "status": "input_error",
                "limitations": ["unhandled_exception", repr(exc)],
                "change_log": [{"at": core.now_iso(), "event": "fatal_fallback"}],
            })
        except Exception:  # noqa: BLE001
            pass
        print(f"[main] 致命异常，已尝试降级：{exc!r}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
