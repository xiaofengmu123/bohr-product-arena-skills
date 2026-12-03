#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 输入发现、契约解析、结果骨架落盘（确定性入口）。

用法:
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

职责:
  1. 递归扫描输入目录，识别材料类型（PDF/图片/文本/JSON/Markdown/代码）。
  2. 容错读取 case.json（utf-8-sig 优先），解析 case_id 与 output_contract。
  3. 立即写出合法最小 result.json 骨架与 manifest.json；中途异常只降级标注，不留空产物。
  4. 确定性输出：文件列表按相对路径排序；除 runtime.started_at 外，骨架内容与运行次数无关。

仅使用 Python 标准库。
"""

import argparse
import json
import os
import platform
import sys
from datetime import datetime, timezone

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
MAX_FILE_BYTES = 2 * 1024 * 1024
DEFAULT_CONTRACT = ["answer"]
TEXT_EXT = (".md", ".markdown", ".txt", ".log", ".csv", ".tsv")
CODE_EXT = (".py", ".sh", ".m", ".R", ".jl", ".cpp", ".c", ".cc", ".h",
            ".ipynb", ".cfg", ".yaml", ".yml", ".toml", ".ini")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="bootstrap: 输入发现与结果骨架落盘")
    p.add_argument("--input", default="/input", help="输入目录（缺省 /input）")
    p.add_argument("--output", default="/app/output", help="产物目录（缺省 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（缺省 /app/work）")
    return p.parse_args(argv)


def read_bytes_head(path, n=8):
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def classify_file(path):
    head = read_bytes_head(path)
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC):
        return "image/png"
    if head.startswith(JPEG_MAGIC):
        return "image/jpeg"
    name = os.path.basename(path).lower()
    if name.endswith(".json"):
        return "json"
    if name.endswith(TEXT_EXT):
        return "text"
    if name.endswith(CODE_EXT):
        return "code"
    return "other"


def read_text_tolerant(path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, UnicodeError):
            continue
    return "", "undecodable"


def read_json_tolerant(path):
    raw, err = read_text_tolerant(path)
    if err:
        return None, "encoding_error"
    try:
        return json.loads(raw), None
    except json.JSONDecodeError as exc:
        return None, "bad_json:%s" % exc


def extract_contract(case_obj):
    """从 case.json 解析 output_contract 字段名列表。缺省为 ["answer"]。"""
    if not isinstance(case_obj, dict):
        return list(DEFAULT_CONTRACT), "output_contract_missing"
    oc = case_obj.get("output_contract")
    if oc is None:
        return list(DEFAULT_CONTRACT), None
    if isinstance(oc, str):
        return [oc], None
    if isinstance(oc, list):
        fields = [str(x) for x in oc if isinstance(x, str)]
        return (fields or list(DEFAULT_CONTRACT)), None
    if isinstance(oc, dict):
        fields = [str(k) for k in oc.keys()]
        return (fields or list(DEFAULT_CONTRACT)), None
    return list(DEFAULT_CONTRACT), "output_contract_unrecognized"


def extract_case_id(case_obj, case_path):
    if isinstance(case_obj, dict):
        for key in ("case_id", "id", "caseId"):
            value = case_obj.get(key)
            if isinstance(value, str) and value.strip():
                return value
            if value is not None:
                return str(value)
    return "case:" + os.path.basename(case_path or "case.json")


def scan_input(input_dir):
    """返回 (files, skips, warnings)。files 按相对路径排序。"""
    files, skips, warnings = [], [], []
    if not os.path.isdir(input_dir):
        return files, skips, ["input_dir_missing:%s" % input_dir]
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        names.sort()
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(full)
            except OSError as exc:
                warnings.append("stat_failed:%s:%s" % (rel, exc))
                continue
            if size > MAX_FILE_BYTES:
                skips.append({"path": rel, "bytes": size, "reason": "too_large"})
                continue
            files.append({"path": rel, "abs": full,
                          "type": classify_file(full), "bytes": size})
    return files, skips, warnings


def write_json_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def build_skeleton(case_id, status, contract_fields, errors, degradations,
                   files, skips, warnings):
    result = {}
    result["case_id"] = case_id
    result["status"] = status
    result["contract_fields"] = list(contract_fields)
    for field in contract_fields:
        result[field] = None
    result["artifacts"] = {"main": None, "report": None, "params": None,
                           "comparison": None, "attribution": None}
    result["sources"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["change_log"] = [{
        "seq": 0, "stage": "bootstrap", "action": "write_skeleton",
        "note": "骨架落盘；后续阶段仅做增量改进",
    }]
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = []
    result["runtime"] = {
        "python_version": platform.python_version(),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "input_file_count": len(files),
        "input_files": [{"path": f["path"], "type": f["type"], "bytes": f["bytes"]}
                        for f in files],
        "skipped_files": skips,
        "warnings": warnings,
    }
    return result


def main(argv=None):
    args = parse_args(argv)
    try:
        os.makedirs(args.output, exist_ok=True)
        os.makedirs(args.work, exist_ok=True)
    except OSError as exc:
        print("FATAL cannot create dirs: %s" % exc, file=sys.stderr)
        return 1

    files, skips, warnings = scan_input(args.input)
    errors, degradations = [], []

    case_path = None
    case_obj = None
    case_err = None
    task_text = None
    task_err = None

    for f in files:
        base = os.path.basename(f["path"]).lower()
        if base == "case.json" and case_path is None:
            case_path = f["abs"]
        if base == "task.md" and task_text is None:
            task_text, task_err = read_text_tolerant(f["abs"])

    if case_path is not None:
        case_obj, case_err = read_json_tolerant(case_path)

    if case_obj is not None and case_err is None:
        contract_fields, _contract_warn = extract_contract(case_obj)
        case_id = extract_case_id(case_obj, case_path)
    elif case_err is not None:
        contract_fields = list(DEFAULT_CONTRACT)
        case_id = "case:" + os.path.basename(case_path or "case.json")
        errors.append("case_json_unreadable:%s" % case_err)
    else:
        contract_fields = list(DEFAULT_CONTRACT)
        case_id = "case:unknown"
        degradations.append("case_json_missing")

    if not files:
        status = "insufficient_evidence"
        degradations.append("empty_input")
    elif case_err is not None:
        status = "input_error"
    elif case_path is None:
        status = "insufficient_evidence"
        degradations.append("case_json_missing")
    else:
        status = "partial"

    if task_err is not None:
        errors.append("task_md_unreadable:%s" % task_err)
    elif task_text is None:
        degradations.append("task_md_missing")

    result = build_skeleton(case_id, status, contract_fields, errors,
                            degradations, files, skips, warnings)

    result_path = os.path.join(args.output, "result.json")
    manifest_path = os.path.join(args.work, "manifest.json")
    manifest = {
        "case_id": case_id,
        "status": status,
        "input_root": args.input,
        "case_json": {"found": case_path is not None,
                      "path": case_path, "error": case_err},
        "task_md": {"found": task_text is not None, "error": task_err},
        "contract_fields": contract_fields,
        "materials": files,
        "skipped": skips,
        "warnings": warnings,
    }

    try:
        write_json_atomic(result_path, result)
        write_json_atomic(manifest_path, manifest)
    except OSError as exc:
        print("FATAL write failed: %s" % exc, file=sys.stderr)
        return 1

    print(json.dumps({
        "case_id": case_id,
        "status": status,
        "contract_fields": contract_fields,
        "material_count": len(files),
        "skipped_count": len(skips),
        "result": result_path,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
