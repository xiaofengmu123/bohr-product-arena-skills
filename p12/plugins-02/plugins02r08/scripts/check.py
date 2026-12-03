#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检脚本：校验 /app/output 的产物契约与可运行性，逐条输出检查清单。

用法：
  python3 -B scripts/check.py --input /input --output /app/output
退出码：所有关键项通过为 0；存在关键缺陷为 1（供 CI/诊断，不影响产物存在）。
"""

import argparse
import json
import os
import py_compile
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

REQUIRED_TOP = ("case_id", "status", "problem_analysis", "plugin",
                "real_use", "sources", "uncertainty", "change_log")
VALID_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")


def load_json(path, issues):
    if not os.path.isfile(path):
        issues.append(("result.json 不存在", True))
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        issues.append(("result.json 无法解析: %s" % e, True))
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    args = ap.parse_args()

    issues = []  # (描述, 是否关键)
    rpath = os.path.join(args.output, "result.json")
    r = load_json(rpath, issues)

    # 1) result.json 契约
    if r is not None:
        for k in REQUIRED_TOP:
            if k not in r:
                issues.append(("result.json 缺少字段 %s" % k, True))
        st = r.get("status")
        if st not in VALID_STATUS:
            issues.append(("status 取值非法: %r" % st, True))
        if not r.get("case_id"):
            issues.append(("case_id 为空", True))

    # 2) 若输入含 output_contract，检查其键是否回填
    case_path = os.path.join(args.input, "case.json")
    if os.path.isfile(case_path) and r is not None:
        try:
            with open(case_path, encoding="utf-8-sig") as f:
                case = json.load(f)
            oc = case.get("output_contract")
            if isinstance(oc, dict):
                missing = [k for k in oc if k not in r]
                if missing:
                    issues.append(("output_contract 键未回填: %s" % missing, True))
        except Exception:  # noqa: BLE001
            pass

    # 3) 主产物存在性
    for rel in ("plugin/SKILL.md", "README.md", "evidence_map.json"):
        p = os.path.join(args.output, rel)
        if not os.path.isfile(p):
            issues.append(("%s 不存在" % rel, False))
        elif os.path.getsize(p) == 0:
            issues.append(("%s 为空" % rel, False))

    # 4) Python 脚本语法/可编译性
    for root, _dirs, files in os.walk(args.output):
        for name in files:
            if name.endswith(".py"):
                p = os.path.join(root, name)
                try:
                    py_compile.compile(p, doraise=True)
                except Exception as e:  # noqa: BLE001
                    issues.append(("%s 语法错误: %s" %
                                   (os.path.relpath(p, args.output), e), True))

    # 5) 空输入诚实性
    input_empty = (not os.path.isdir(args.input)) or (
        os.path.isdir(args.input) and not any(
            os.path.isfile(os.path.join(args.input, n)) for n in os.listdir(args.input)))
    if input_empty and r is not None and r.get("status") != "insufficient_evidence":
        issues.append(("空输入目录但 status 非 insufficient_evidence", True))

    # 输出
    print("== 自检报告 ==")
    if not issues:
        print("OK：所有检查通过")
    critical = 0
    for desc, crit in issues:
        mark = "[FAIL]" if crit else "[WARN]"
        print("%s %s" % (mark, desc))
        if crit:
            critical += 1
    print("问题 %d 项，其中关键 %d 项" % (len(issues), critical))
    return 1 if critical else 0


if __name__ == "__main__":
    sys.exit(main())
