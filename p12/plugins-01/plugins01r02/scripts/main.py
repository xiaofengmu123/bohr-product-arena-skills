#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""科研材料证据化工作台 —— 确定性引擎。

子命令：
  init      发现输入材料，读取 case.json / task.md，落盘 result.json 骨架与材料清单。
  finalize  规范化 Agent 草稿，补齐缺失键，写最终 result.json（幂等、确定性）。

仅依赖 Python 标准库。相对路径由 SKILL.md 给出：
  python3 scripts/main.py init
  python3 scripts/main.py finalize
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录

CONTRACT_KEYS = (
    "output_contract", "outputContract", "output", "expected_output",
    "expectedOutput", "contract", "result_schema", "resultSchema",
)
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error", "in_progress")

# 无 output_contract 时的默认契约字段（本 Skill 的自然产物）
DEFAULT_CONTRACT = {
    "summary": None,
    "analysis": {},
    "evidence_table": [],
    "artifacts": [],
    "evidence_map": [],
}

# 评分要求的结果固定附加键（除 case_id 与 contract 字段外）
REQUIRED_EXTRA = ["status", "sources", "uncertainty", "change_log"]
# 参考打法的补充键（建议填写，增强证据溯源与诚实度）
OPTIONAL_EXTRA = ["pending_human", "errors", "degradations", "runtime"]


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def read_text(path, max_bytes=MAX_FILE_BYTES):
    """按 utf-8-sig/utf-8/gb18030/latin-1 顺序容错读取；返回 (text|None, status)。"""
    if not path or not os.path.exists(path):
        return None, "missing"
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, f"stat_error:{exc}"
    if size > max_bytes:
        return None, f"too_large:{size}"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), "ok"
        except (UnicodeDecodeError, ValueError):
            continue
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8", "replace"), "replaced"
    except OSError as exc:
        return None, f"read_error:{exc}"


def load_json(path):
    """容错读取 JSON；返回 (obj|None, status, errors)。"""
    text, status = read_text(path)
    if text is None:
        return None, status, []
    text = text.lstrip("\ufeff")
    if not text.strip():
        return None, "empty", []
    try:
        return json.loads(text), "ok", []
    except json.JSONDecodeError as exc:
        return None, f"json_error:{exc}", []


def write_json(path, obj):
    """写 JSON；成功返回 None，失败返回错误字符串。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return None
    except OSError as exc:
        return f"write_error:{exc}"


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """扫描输入目录，识别 case.json / task.md，其余文件列为材料。"""
    if not os.path.isdir(input_dir):
        return {
            "case_json": None, "task_md": None, "materials": [],
            "errors": [f"input_dir_missing:{input_dir}"],
        }
    case_json = task_md = None
    materials, errors = [], []
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for fn in files:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            base = fn.lower()
            if base == "case.json":
                case_json = full
            elif base == "task.md":
                task_md = full
            else:
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = 0
                materials.append({"path": full, "rel": rel, "bytes": size})
    return {"case_json": case_json, "task_md": task_md, "materials": materials, "errors": errors}


# --------------------------------------------------------------------------- #
# case_id 与 output_contract 提取
# --------------------------------------------------------------------------- #
def extract_case_id(case_obj, task_text):
    """从 case.json 顶层键或 task.md 中提取 case_id；找不到返回 None。"""
    if isinstance(case_obj, dict):
        for key in ("case_id", "caseId", "challenge_id", "challengeId", "id"):
            val = case_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    if task_text:
        m = re.search(r"(?:case|challenge)[_\- ]?id\s*[:：]\s*`?([A-Za-z0-9_.\-]+)", task_text, re.I)
        if m:
            return m.group(1)
    return None


def find_output_contract(case_obj):
    """在 case.json 中定位 output_contract（含多种常见键名）；找不到返回 None。"""
    if not isinstance(case_obj, dict):
        return None
    for key in CONTRACT_KEYS:
        if key in case_obj and case_obj[key] is not None:
            return case_obj[key]
    return None


def default_for(value):
    """按字段示例/schema 给出缺失占位：数组→[]，对象→{}，其余→null。"""
    if isinstance(value, dict):
        if "type" in value:
            t = value.get("type")
            if t == "array":
                return []
            if t == "object":
                return {}
            return None
        if "properties" in value:
            return {k: default_for(v) for k, v in value["properties"].items()}
        return {}
    if isinstance(value, list):
        return []
    return None


def build_contract_defaults(contract):
    """把 output_contract 归一化为 {字段名: 缺失占位} 的有序字典。"""
    out = {}
    if isinstance(contract, dict):
        if "properties" in contract:
            for k, v in contract["properties"].items():
                out[k] = default_for(v)
        elif "fields" in contract:
            for f in contract["fields"]:
                if isinstance(f, dict):
                    name = f.get("name") or f.get("key") or f.get("field")
                    if name:
                        out[name] = default_for(f)
                elif isinstance(f, str):
                    out[f] = None
        else:
            for k, v in contract.items():
                out[k] = default_for(v)
    elif isinstance(contract, list):
        for f in contract:
            if isinstance(f, dict):
                name = f.get("name") or f.get("key") or f.get("field")
                if name:
                    out[name] = None
            elif isinstance(f, str):
                out[f] = None
    if not out:
        out = dict(DEFAULT_CONTRACT)
    return out


# --------------------------------------------------------------------------- #
# init
# --------------------------------------------------------------------------- #
def cmd_init(args):
    inv = discover_inputs(args.input)
    case_obj, case_status, _ = load_json(inv["case_json"]) if inv["case_json"] else (None, "missing", [])

    task_text = None
    if inv["task_md"]:
        task_text, _ = read_text(inv["task_md"])

    case_id = extract_case_id(case_obj, task_text) or "unknown"
    contract = find_output_contract(case_obj)
    contract_defaults = build_contract_defaults(contract)

    # 初始状态：缺输入目录→input_error；有目录但无任何材料→insufficient_evidence；否则 in_progress
    if not os.path.isdir(args.input):
        status = "input_error"
    elif not (inv["case_json"] or inv["task_md"] or inv["materials"]):
        status = "insufficient_evidence"
    else:
        status = "in_progress"

    errors, degradations = list(inv["errors"]), []
    if case_obj is None and inv["case_json"]:
        errors.append(f"case_json_load:{case_status}")
    if contract is None:
        degradations.append("no_output_contract_in_case_json: 使用默认契约字段")

    skeleton = {}
    skeleton["case_id"] = case_id
    for k, v in contract_defaults.items():
        skeleton[k] = v
    for k in REQUIRED_EXTRA + OPTIONAL_EXTRA:
        if k not in skeleton:
            skeleton[k] = None if k == "runtime" else ([] if k in ("sources", "uncertainty", "change_log", "pending_human", "errors", "degradations") else None)
    skeleton["status"] = status
    skeleton["change_log"] = [{"step": "init", "note": "落盘结果骨架：contract 字段以 null/[]/{} 占位，待增量回填。"}]
    skeleton["errors"] = errors
    skeleton["degradations"] = degradations
    skeleton["runtime"] = None

    err = write_json(os.path.join(args.output, "result.json"), skeleton)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 1

    # 材料清单（含文本预览，方便 Agent 决定先读什么）
    inventory = {
        "input_dir": os.path.abspath(args.input),
        "case_json": inv["case_json"],
        "task_md": inv["task_md"],
        "case_id": case_id,
        "output_contract_present": contract is not None,
        "contract_defaults": contract_defaults,
        "materials": [],
        "errors": errors,
        "degradations": degradations,
    }
    for mat in inv["materials"]:
        entry = dict(mat)
        if mat["bytes"] > MAX_FILE_BYTES:
            entry["readable"] = False
            entry["note"] = f"too_large:{mat['bytes']}"
        else:
            head, _ = read_text(mat["path"], MAX_FILE_BYTES)
            entry["readable"] = True
            entry["head"] = (head or "")[:500]
        inventory["materials"].append(entry)

    err = write_json(os.path.join(args.work, "materials.json"), inventory)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False), file=sys.stderr)

    print(json.dumps({
        "ok": True, "status": status, "case_id": case_id,
        "materials": len(inv["materials"]),
        "contract_fields": list(contract_defaults.keys()),
        "result": os.path.join(args.output, "result.json"),
    }, ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# finalize
# --------------------------------------------------------------------------- #
def cmd_finalize(args):
    result_path = os.path.join(args.output, "result.json")
    result, status, _ = load_json(result_path)
    if result is None:
        result = {"case_id": "unknown", "status": "input_error",
                  "sources": [], "uncertainty": [], "change_log": [],
                  "errors": [f"result_load:{status}"], "degradations": [], "runtime": None}
        result.update(dict(DEFAULT_CONTRACT))

    # 重新读契约，补回缺失字段
    inv = discover_inputs(args.input)
    case_obj, _, _ = load_json(inv["case_json"]) if inv["case_json"] else (None, "missing", [])
    contract_defaults = build_contract_defaults(find_output_contract(case_obj))

    if not isinstance(result.get("case_id"), str) or not result.get("case_id").strip():
        result["case_id"] = "unknown"
    for k, v in contract_defaults.items():
        if k not in result:
            result[k] = v
    if "status" not in result or result["status"] in (None, "in_progress"):
        result["status"] = "partial"
    for k in ("sources", "uncertainty", "change_log", "pending_human", "errors", "degradations"):
        if k not in result or result[k] is None:
            result[k] = []
    if "runtime" not in result:
        result["runtime"] = None
    if not result.get("change_log"):
        result["change_log"] = [{"step": "finalize", "note": "规范化补齐缺失字段。"}]

    err = write_json(result_path, result)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "status": result["status"], "case_id": result["case_id"],
                      "result": result_path}, ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _io_args(parser):
    parser.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    parser.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    parser.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    _io_args(common)
    parser = argparse.ArgumentParser(prog="main.py", parents=[common],
                                     description="科研材料证据化工作台引擎")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", parents=[common], help="发现材料并落盘 result 骨架")
    sub.add_parser("finalize", parents=[common], help="规范化并落盘最终 result.json")
    args = parser.parse_args(argv)

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    if args.command == "init":
        return cmd_init(args)
    if args.command == "finalize":
        return cmd_finalize(args)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
