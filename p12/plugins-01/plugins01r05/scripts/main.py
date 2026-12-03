#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.py —— research-workflow-plugin-designer 的确定性执行器。

职责
----
1. 清点 /input 下的输入材料（不假设固定文件名）。
2. 第一时间写出一份合法 result.json 骨架（status=partial），
   保证后续任何异常都不会留下不完整产物。
3. 按固定契约校验并收尾 result.json。

仅依赖 Python 标准库。调用方式：
    python3 -B scripts/main.py --help
    python3 -B scripts/main.py --init      # 落盘 result.json 骨架
    python3 -B scripts/main.py --inventory # 清点输入材料
    python3 -B scripts/main.py --finalize  # 校验并收尾 result.json

缺省：--input=/input --output=/app/output --work=/app/work
"""

import argparse
import json
import os
import re
import sys
import time

# 输出契约：result.json 的全部顶层键（顺序有意义，缺失即判为 incomplete）。
# 若 case.json 提供 output_contract，其键会在 do_init 中动态并入，不覆盖这里的约定。
CONTRACT_KEYS = [
    "case_id",
    "status",
    "problem_and_value",
    "solution_capability",
    "real_usage",
    "deliverables",
    "sources",
    "uncertainty",
    "change_log",
    "limitations",
    "degradations",
    "pending_human",
    "errors",
    "runtime",
]

STATUS_VALUES = {"ok", "partial", "insufficient_evidence", "input_error"}

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB

DEFAULTS = {
    "input": "/input",
    "output": "/app/output",
    "work": "/app/work",
}


def utcnow_iso():
    """返回 ISO8601 UTC 时间字符串（无第三方依赖）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="research-workflow-plugin-designer 确定性执行器"
    )
    p.add_argument("--input", default=DEFAULTS["input"], help="输入目录（默认 /input）")
    p.add_argument("--output", default=DEFAULTS["output"], help="输出目录（默认 /app/output）")
    p.add_argument("--work", default=DEFAULTS["work"], help="工作目录（默认 /app/work）")
    p.add_argument("--init", action="store_true", help="初始化并落盘 result.json 骨架")
    p.add_argument("--inventory", action="store_true", help="清点输入材料并打印 JSON")
    p.add_argument("--finalize", action="store_true", help="校验 result.json 并规范化")
    return p.parse_args(argv)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def read_text_robust(path, max_bytes=MAX_FILE_BYTES):
    """按 utf-8-sig 容错读取文本；超限或失败返回 None 并记录原因。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, "stat_error: %s" % e
    if size > max_bytes:
        return None, "too_large(%dB>%dB)" % (size, max_bytes)

    data = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
            data = raw.decode(enc)
            return data, None
        except (UnicodeDecodeError, ValueError):
            continue
        except OSError as e:
            return None, "read_error: %s" % e
    return None, "undecodable"


def iter_input_files(input_dir):
    """递归发现输入文件（跳过隐藏文件与 .git）。"""
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != ".git"]
        for name in sorted(files):
            if name.startswith("."):
                continue
            yield os.path.join(root, name)


def discover_case_id(input_dir):
    """从 case.json 或 task.md 里解析 case/challenge id，失败回退为 'case'。"""
    case_path = os.path.join(input_dir, "case.json")
    if os.path.isfile(case_path):
        text, err = read_text_robust(case_path)
        if err is None:
            try:
                obj = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                obj = None
            if isinstance(obj, dict):
                for key in ("id", "challenge_id", "case_id"):
                    val = obj.get(key)
                    if isinstance(val, str) and val:
                        return val
    # 从 task.md 中抓取 challenge_id: <id>
    task_path = os.path.join(input_dir, "task.md")
    if os.path.isfile(task_path):
        text, err = read_text_robust(task_path)
        if err is None:
            m = re.search(r"(?:challenge[_-]?id|case[_-]?id)\s*[:=]\s*([A-Za-z0-9._-]+)", text, re.I)
            if m:
                return m.group(1)
    return "case"


def new_skeleton(case_id):
    return {
        "case_id": case_id,
        "status": "partial",
        "problem_and_value": {
            "real_difficulty": {"claim": None, "evidence": []},
            "development_rationale": {"claim": None, "evidence": []},
        },
        "solution_capability": {
            "new_capability": None,
            "result_reliability": None,
            "verification": [],
        },
        "real_usage": {
            "actual_usage": None,
            "actual_improvement": None,
            "evidence": [],
        },
        "deliverables": {
            "plugin_files": [],
            "sample": [],
            "readme": None,
        },
        "sources": [],
        "uncertainty": [],
        "change_log": [],
        "limitations": [],
        "degradations": [],
        "pending_human": [],
        "errors": [],
        "runtime": {
            "started_at": utcnow_iso(),
            "finished_at": None,
            "elapsed_s": None,
            "model_requests": 0,
        },
    }


def read_result(output_dir):
    path = os.path.join(output_dir, "result.json")
    if not os.path.isfile(path):
        return None, "missing"
    text, err = read_text_robust(path)
    if err is not None:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, TypeError) as e:
        return None, "json_error: %s" % e


def write_result(result, output_dir):
    ensure_dir(output_dir)
    path = os.path.join(output_dir, "result.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def apply_output_contract(result, input_dir):
    """若 case.json 提供 output_contract，原样并入 result（不回填值，仅补键）。"""
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        return []
    text, err = read_text_robust(case_path)
    if err is not None:
        return []
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(obj, dict):
        return []
    contract = obj.get("output_contract")
    if not isinstance(contract, dict):
        return []
    added = []
    for key in contract.keys():
        if key not in result:
            result[key] = None
            added.append(key)
    return added


def do_init(args):
    ensure_dir(args.output)
    ensure_dir(args.work)

    # 诚实标注输入状态：目录缺失 → input_error；无任何可读文件 → insufficient_evidence。
    if not os.path.isdir(args.input):
        case_id = "case"
        result = new_skeleton(case_id)
        result["status"] = "input_error"
        result["errors"].append("input_dir_missing: %s" % args.input)
    else:
        case_id = discover_case_id(args.input)
        result = new_skeleton(case_id)
        files = list(iter_input_files(args.input))
        if not files:
            result["status"] = "insufficient_evidence"
            result["pending_human"].append("输入目录无任何材料，无法定位科研环节或设计插件")

    added = apply_output_contract(result, args.input)
    result["change_log"].append({
        "ts": utcnow_iso(),
        "action": "init_skeleton",
        "reason": "落盘合法骨架，先保 %s 再增量改进%s" % (
            result["status"],
            ("; 并入 output_contract 键: %s" % ", ".join(added)) if added else "",
        ),
    })
    path = write_result(result, args.output)
    print(json.dumps({
        "ok": True,
        "case_id": case_id,
        "path": path,
        "status": result["status"],
        "output_contract_keys_added": added,
    }, ensure_ascii=False))


def do_inventory(args):
    entries = []
    if not os.path.isdir(args.input):
        print(json.dumps({"ok": True, "input_exists": False, "files": []}, ensure_ascii=False))
        return
    for path in iter_input_files(args.input):
        rel = os.path.relpath(path, args.input).replace("\\", "/")
        text, err = read_text_robust(path)
        entry = {
            "path": rel,
            "bytes": os.path.getsize(path) if os.path.isfile(path) else None,
            "readable": err is None,
            "error": err,
            "chars": len(text) if text is not None else None,
        }
        entries.append(entry)
    print(json.dumps({
        "ok": True,
        "input_exists": True,
        "count": len(entries),
        "files": entries,
    }, ensure_ascii=False, indent=2))


def do_finalize(args):
    result, err = read_result(args.output)
    if err is not None:
        # 没有骨架也补一份，绝不裸奔。
        result = new_skeleton(discover_case_id(args.input))
        result["errors"].append("finalize: %s" % err)
        result["status"] = "input_error" if err == "missing" else "partial"
    if not isinstance(result, dict):
        result = new_skeleton("case")
        result["errors"].append("finalize: result.json 不是对象，已重建")
        result["status"] = "input_error"

    missing = [k for k in CONTRACT_KEYS if k not in result]
    if missing:
        for k in missing:
            result[k] = [] if k in ("sources", "uncertainty", "change_log",
                                     "limitations", "degradations", "pending_human",
                                     "errors") else None
        result["degradations"].append("finalize: 补齐缺失键 %s" % ", ".join(missing))

    if result.get("status") not in STATUS_VALUES:
        result["degradations"].append("finalize: 非法 status=%r，回退 partial" % result.get("status"))
        result["status"] = "partial"

    runtime = result.setdefault("runtime", {})
    runtime.setdefault("started_at", utcnow_iso())
    runtime["finished_at"] = utcnow_iso()
    result["change_log"].append({
        "ts": utcnow_iso(),
        "action": "finalize",
        "reason": "字段校验收尾；missing=%s" % (", ".join(missing) or "none"),
    })

    write_result(result, args.output)
    print(json.dumps({
        "ok": True,
        "status": result.get("status"),
        "case_id": result.get("case_id"),
        "missing_keys_filled": missing,
        "contract_keys": CONTRACT_KEYS,
    }, ensure_ascii=False))


def main(argv=None):
    args = parse_args(argv)
    if not (args.init or args.inventory or args.finalize):
        # 无子命令时执行最小安全流程：先骨架，再清点，最后收尾。
        args.init = True
        args.inventory = True
        args.finalize = True
    if args.init:
        do_init(args)
    if args.inventory:
        do_inventory(args)
    if args.finalize:
        do_finalize(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
