#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立复核入口：校验 /app/output 下的产物结构合法性。

只做可自动判定的结构检查（JSON 可解析、关键键存在、主产物非空），
不做语义/证据真实性判断；语义核对由 Agent 依 SKILL.md 第 5 节完成。
退出码 0 表示结构检查通过，非 0 表示存在结构问题。
"""
import argparse
import json
import sys
from pathlib import Path

VALID_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
REQUIRED_RESULT_KEYS = ("case_id", "status", "sources", "uncertainty", "change_log")
MAIN_ARTIFACTS = ("workflow_analysis.md", "plugin_design.md", "selfcheck.md")


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), None
    except json.JSONDecodeError as exc:
        return None, "invalid JSON: %s" % exc
    except OSError as exc:
        return None, "read error: %s" % exc


def check(output_dir):
    output_dir = Path(output_dir)
    problems = []

    result_path = output_dir / "result.json"
    if not result_path.exists():
        problems.append("result.json missing")
        data = None
    else:
        data, err = load_json(result_path)
        if err:
            problems.append("result.json %s" % err)
        elif not isinstance(data, dict):
            problems.append("result.json is not an object")
        if isinstance(data, dict):
            for key in REQUIRED_RESULT_KEYS:
                if key not in data:
                    problems.append("result.json missing key: %s" % key)
            if data.get("status") not in VALID_STATUS:
                problems.append("result.json bad status: %r" % data.get("status"))
            # sources 每项应有 locator + quote
            for i, s in enumerate(data.get("sources") or []):
                if not isinstance(s, dict) or not s.get("quote"):
                    problems.append("result.json sources[%d] lacks quote" % i)

    for f in MAIN_ARTIFACTS:
        p = output_dir / f
        if not p.exists():
            problems.append("%s missing" % f)
        elif p.stat().st_size == 0:
            problems.append("%s empty" % f)

    em_path = output_dir / "evidence_map.json"
    if not em_path.exists():
        problems.append("evidence_map.json missing")
    else:
        _, err = load_json(em_path)
        if err:
            problems.append("evidence_map.json %s" % err)

    if problems:
        print("check FAIL")
        for p in problems:
            print("  - %s" % p)
        return 1
    print("check ok")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", default="/app/output")
    args = p.parse_args(argv)
    return check(args.output)


if __name__ == "__main__":
    sys.exit(main())
