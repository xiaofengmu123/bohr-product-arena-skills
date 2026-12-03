#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-figure-reading：输入发现、结果骨架落盘与契约自检（仅标准库）。

职责边界：
  - 不做图像"看懂"，只做确定性工程：发现材料、解析 case.json/task.md、
    按 output_contract 预填骨架、校验结果结构。图像与表格的语义读取由 Agent
    依据 SKILL.md 完成，本脚本负责保证"先有合法产物、失败可解释、重复可复现"。

子命令：
  bootstrap  扫描 /input，读取 case.json 与 task.md，写出 /app/output/result.json
             骨架与 /app/work/manifest.json。任何异常都不留空产物。
  verify     校验 /app/output/result.json 是否满足输出契约。退出码 0=通过，非 0=需修复。

用法（在 Skill 根目录执行）：
  python3 -B scripts/main.py bootstrap [--input /input --output /app/output --work /app/work]
  python3 -B scripts/main.py verify   [--input /input --output /app/output]
"""

import argparse
import datetime
import json
import os
import sys

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB，超限跳过并记录
VERSION = "1.0.0"
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

# 图像魔数：仅识别常见位图，用于把"图表原图/表格截图"与 PDF、文本区分开。
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"
_PDF = b"%PDF-"
_GIF = b"GIF8"
_WEBP = b"RIFF"


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def read_text(path):
    """按 utf-8-sig -> utf-8 -> latin-1 依次尝试，任何编码都不抛异常。"""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), enc
        except (UnicodeDecodeError, OSError):
            continue
    return None, None


def parse_json(path):
    text, _enc = read_text(path)
    if text is None:
        return None, "unreadable"
    try:
        return json.loads(text), None
    except Exception as exc:  # 坏 JSON 只降级，不让进程崩溃
        return None, str(exc)


def sniff_kind(path, size):
    """按魔数识别类型；>MAX_FILE_BYTES 在调用方先行拦截。"""
    if size > MAX_FILE_BYTES:
        return "skipped:oversized"
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "unreadable"
    if head.startswith(_PNG):
        return "image/png"
    if head.startswith(_JPEG):
        return "image/jpeg"
    if head.startswith(_PDF):
        return "pdf"
    if head.startswith(_GIF):
        return "image/gif"
    if head.startswith(_WEBP) and len(head) >= 12 and head[8:12] == b"WEBP":
        return "image/webp"
    try:
        head.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary"


def walk_input(input_dir):
    """扫描输入目录，不假设固定文件名或键名。返回 (files, errors)。"""
    files = []
    errors = []
    if not os.path.isdir(input_dir):
        errors.append("input dir not found: %s" % input_dir)
        return files, errors
    for root, _dirs, names in os.walk(input_dir):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(full)
            except OSError as exc:
                errors.append("stat failed %s: %s" % (rel, exc))
                continue
            kind = sniff_kind(full, size)
            files.append({
                "rel": rel,
                "abs": full,
                "size": size,
                "kind": kind,
                "basename": name,
                "lower": name.lower(),
            })
    return files, errors


def default_for(contract_value):
    """把契约字段映射为骨架默认值：list -> []，dict 且 type 为 array/list -> []，其余 -> null。"""
    if isinstance(contract_value, list):
        return []
    if isinstance(contract_value, dict):
        hint = str(
            contract_value.get("type")
            or contract_value.get("$type")
            or contract_value.get("kind")
            or ""
        ).lower()
        if hint in ("array", "list", "[]"):
            return []
    return None


def extract_contract(case_obj):
    """返回 (output_contract, case_id, contract_error)。契约字段保持原样键名。"""
    if not isinstance(case_obj, dict):
        return None, None, "case.json root is not an object"
    contract = case_obj.get("output_contract")
    if contract is None or not isinstance(contract, dict) or len(contract) == 0:
        contract = {"answer": None}
    case_id = case_obj.get("case_id", case_obj.get("id", case_obj.get("caseId")))
    return contract, case_id, None


def build_skeleton(case_id, contract, status, errors, degradations):
    result = {"case_id": case_id}
    for key, value in contract.items():
        result[key] = default_for(value)
    if "answer" not in result:
        result["answer"] = None
    result.update({
        "status": status,
        "artifacts": {},
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{
            "t": now_iso(),
            "action": "bootstrap",
            "note": "skeleton written by scripts/main.py",
        }],
        "errors": errors,
        "degradations": degradations,
        "limitations": [],
        "runtime": {
            "tool": "scripts/main.py",
            "version": VERSION,
            "started_at": now_iso(),
        },
    })
    return result


def write_json_atomic(path, obj):
    """原子写盘：先写临时文件再 os.replace，避免崩溃留下半个 JSON。"""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def classify_status(case_json_path, case_err, material_count):
    """诚实标注初始状态：空目录/无材料 -> insufficient_evidence；缺/坏 case.json -> input_error。"""
    if case_json_path is None:
        return "insufficient_evidence" if material_count == 0 else "input_error"
    if case_err is not None:
        return "input_error"
    if material_count == 0:
        return "insufficient_evidence"
    return "partial"


def cmd_bootstrap(args):
    input_dir = args.input or DEFAULT_INPUT
    output_dir = args.output or DEFAULT_OUTPUT
    work_dir = args.work or DEFAULT_WORK

    errors = []
    degradations = []
    files, scan_errors = walk_input(input_dir)
    errors.extend(scan_errors)

    case_json = None
    task_md = None
    for f in files:
        if f["lower"] == "case.json":
            if case_json is None:
                case_json = f
        elif f["lower"] == "task.md":
            if task_md is None:
                task_md = f

    case_id = None
    contract = {"answer": None}
    contract_error = None
    case_obj = None
    if case_json is not None:
        case_obj, case_error = parse_json(case_json["abs"])
        if case_error is not None:
            contract_error = "case.json parse failed: %s" % case_error
            errors.append(contract_error)
        else:
            contract, case_id, c_err = extract_contract(case_obj)
            if c_err is not None:
                contract_error = c_err
                errors.append(c_err)
    else:
        errors.append("case.json not found under %s" % input_dir)

    # 材料 = 图像/PDF/文本中除 case.json 与 task.md 之外的文件
    material_count = 0
    for f in files:
        if f is case_json or f is task_md:
            continue
        if f["kind"] == "skipped:oversized":
            degradations.append("skipped oversized file %s (%d bytes)" % (f["rel"], f["size"]))
            continue
        if f["kind"] in ("image/png", "image/jpeg", "image/gif", "image/webp", "pdf", "text"):
            material_count += 1

    status = classify_status(case_json, contract_error, material_count)
    result = build_skeleton(case_id, contract, status, errors, degradations)

    manifest = {
        "case_id": case_id,
        "case_json": (case_json["rel"] if case_json else None),
        "task_md": (task_md["rel"] if task_md else None),
        "output_contract": contract,
        "material_count": material_count,
        "files": files,
        "created_at": now_iso(),
    }

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    write_json_atomic(os.path.join(output_dir, "result.json"), result)
    write_json_atomic(os.path.join(work_dir, "manifest.json"), manifest)

    print("bootstrap ok: status=%s case_id=%r materials=%d files=%d errors=%d"
          % (status, case_id, material_count, len(files), len(errors)))
    return 0


def _require(cond, msg):
    if not cond:
        raise ValueError(msg)


def cmd_verify(args):
    input_dir = args.input or DEFAULT_INPUT
    output_dir = args.output or DEFAULT_OUTPUT
    result_path = os.path.join(output_dir, "result.json")
    problems = []
    warnings = []

    if not os.path.isfile(result_path):
        print("FAIL: result.json not found at %s" % result_path)
        return 1
    result, err = parse_json(result_path)
    if err is not None:
        print("FAIL: result.json is not valid JSON: %s" % err)
        return 1
    if not isinstance(result, dict):
        print("FAIL: result.json root is not an object")
        return 1

    try:
        _require("case_id" in result, "missing top-level key case_id")
        status = result.get("status")
        _require(status in STATUSES, "status %r not in %s" % (status, STATUSES))
        if status in ("ok", "partial"):
            cid = result.get("case_id")
            _require(isinstance(cid, str) and cid.strip(), "case_id must be non-empty string when status=%s" % status)
        _require(isinstance(result.get("sources"), list), "sources must be a list")
        _require(isinstance(result.get("change_log"), list), "change_log must be a list")
        unc = result.get("uncertainty")
        _require(isinstance(unc, dict), "uncertainty must be an object")
        for key in ("not_reported", "conflicts", "low_confidence"):
            _require(isinstance(unc.get(key), list), "uncertainty.%s must be a list" % key)
        _require(isinstance(result.get("pending_human"), list), "pending_human must be a list")
        for i, src in enumerate(result.get("sources", [])):
            _require(isinstance(src, dict), "sources[%d] must be an object" % i)
            _require(src.get("locator"), "sources[%d].locator missing/empty" % i)
            _require(src.get("quote"), "sources[%d].quote missing/empty" % i)
    except ValueError as exc:
        problems.append(str(exc))

    # 与 case.json 的 output_contract 交叉核对：契约字段必须全部回填（顶层）。
    case_json_path = None
    if os.path.isdir(input_dir):
        files, _ = walk_input(input_dir)
        for f in files:
            if f["lower"] == "case.json":
                case_json_path = f["abs"]
                break
    if case_json_path:
        case_obj, case_err = parse_json(case_json_path)
        if case_err is None and isinstance(case_obj, dict):
            contract = case_obj.get("output_contract")
            if not isinstance(contract, dict) or len(contract) == 0:
                contract = {"answer": None}
            for key in contract.keys():
                if key not in result:
                    problems.append("output_contract field %r missing in result.json" % key)
            if "answer" not in result:
                problems.append("default contract field 'answer' missing in result.json")
        else:
            warnings.append("case.json unreadable; skip contract cross-check")

    for p in problems:
        print("FAIL: %s" % p)
    for w in warnings:
        print("WARN: %s" % w)
    if problems:
        return 1
    print("verify ok: status=%s sources=%d change_log=%d"
          % (result.get("status"), len(result.get("sources", [])), len(result.get("change_log", []))))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="sci-figure-reading 输入发现 / 骨架落盘 / 契约自检（仅标准库）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_boot = sub.add_parser("bootstrap", help="扫描输入并写出 result.json 骨架 + manifest.json")
    p_boot.add_argument("--input", default=None)
    p_boot.add_argument("--output", default=None)
    p_boot.add_argument("--work", default=None)
    p_boot.set_defaults(func=cmd_bootstrap)

    p_verify = sub.add_parser("verify", help="校验 result.json 契约，退出码 0=通过")
    p_verify.add_argument("--input", default=None)
    p_verify.add_argument("--output", default=None)
    p_verify.set_defaults(func=cmd_verify)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
