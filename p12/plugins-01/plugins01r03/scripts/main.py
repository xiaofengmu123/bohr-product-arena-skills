#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research-plugin-designer 主入口。

把研究者的一项工作流痛点与材料，沉淀为可在 DeepSeek Harness 中
安装运行的插件设计 + 证据溯源映射 + result.json。

用法（从 Skill 根目录运行）：
  python3 -B scripts/main.py bootstrap --input /input --output /app/output
  python3 -B scripts/main.py run       --input /input --output /app/output
  python3 -B scripts/main.py check     --output /app/output
  python3 -B scripts/main.py finalize  --output /app/output
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build  # noqa: E402
import evidence  # noqa: E402  (供外部直接调用)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="main.py",
                                     description="research-plugin-designer")
    parser.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    parser.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    parser.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))
    parser.add_argument("command", nargs="?", default="run",
                        choices=["run", "bootstrap", "check", "finalize"])
    return parser.parse_args(argv)


def ensure_dirs(output_dir, work_dir):
    errors = []
    for path in (output_dir, work_dir):
        try:
            os.makedirs(path, exist_ok=True)
        except Exception as exc:
            errors.append("mkdir failed {}: {}".format(path, exc))
    return errors


def main(argv=None):
    args = parse_args(argv)
    dir_errors = ensure_dirs(args.output, args.work)
    if dir_errors:
        print("dir errors: " + "; ".join(dir_errors))

    if args.command == "bootstrap":
        code, msg = build.bootstrap(args.input, args.output, args.work)
    elif args.command == "run":
        code, msg = build.run(args.input, args.output, args.work)
    elif args.command == "check":
        code, msg = build.check(args.output)
    elif args.command == "finalize":
        code, msg = build.finalize(args.output)
    else:
        code, msg = 2, "unknown command"
    print(msg)
    return code


if __name__ == "__main__":
    sys.exit(main())
