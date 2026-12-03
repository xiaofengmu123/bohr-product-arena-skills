#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research-collab-merge 入口脚本（仅 Python 标准库）。

用法：
    python scripts/main.py --input /input --output /app/output --work /app/work
    python scripts/main.py --input /input --output /app/output --skeleton

行为：
    - 无论输入如何，先写一版合法 result.json 骨架（--skeleton 则到此为止），
      再执行完整合并/核验并写回最终 result.json；
    - 空输入、坏 JSON 均以退出码 0 结束；
    - 路径缺省为 /input、/app/output、/app/work。
"""
import argparse
import json
import os
import sys
import time

from pipeline import build_skeleton, read_metadata, run

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"


def parse_args(argv):
    p = argparse.ArgumentParser(
        prog="main.py",
        description="合并/核验课题组成员留下的科研记录并写回 result.json",
    )
    p.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 /input）")
    p.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录（默认 /app/output）")
    p.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 /app/work）")
    p.add_argument("--skeleton", action="store_true",
                   help="仅写骨架 result.json 后退出（前 3 分钟纪律）")
    p.add_argument("--pretty", action="store_true", help="美化 JSON 输出")
    return p.parse_args(argv)


def _mkdir(path):
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def write_result(output_dir, payload):
    """写 result.json；写盘失败时降级为最小合法产物。"""
    _mkdir(output_dir)
    out = os.path.join(output_dir, "result.json")
    try:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return out, None
    except OSError as exc:  # noqa: BLE001
        minimal = {
            "case_id": payload.get("case_id"),
            "status": "input_error",
            "errors": ["cannot write result.json: %s" % exc],
            "sources": [],
            "uncertainty": ["写盘失败，仅保留最小合法结果"],
            "change_log": payload.get("change_log", []),
        }
        try:
            with open(out, "w", encoding="utf-8") as f:
                json.dump(minimal, f, ensure_ascii=False)
        except OSError:
            pass
        return out, exc


def main(argv=None):
    args = parse_args(argv)
    _mkdir(args.output)
    _mkdir(args.work)
    t0 = time.time()

    # 骨架优先：任何异常都不应留下空产物。
    meta = read_metadata(args.input)
    write_result(args.output, build_skeleton(meta["case_id"], meta["contract"], t0))
    if args.skeleton:
        print(json.dumps({"case_id": meta["case_id"], "status": "insufficient_evidence",
                          "note": "skeleton written"}, ensure_ascii=False))
        return 0

    payload = run(input_dir=args.input, output_dir=args.output,
                  work_dir=args.work, skeleton_only=False, t0=t0)
    write_result(args.output, payload)
    print(json.dumps({"case_id": payload.get("case_id"),
                      "status": payload.get("status")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
