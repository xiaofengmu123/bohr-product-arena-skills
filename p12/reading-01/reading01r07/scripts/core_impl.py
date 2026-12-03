#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — Phase 0: 输入发现与结果骨架落盘。

仅依赖 Python 标准库；确定性（无随机成分）；任何输入都不抛异常、不崩溃。
用法:
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""

import argparse
import json
import os
import sys
import time

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
TEXT_EXT = {".txt", ".md", ".json", ".csv", ".tsv", ".jsonl",
            ".yaml", ".yml", ".xml", ".html", ".tex", ".bib"}
TEXT_SIZE_LIMIT = 2 * 1024 * 1024      # 2 MB：超限文本材料只登记不读内容
PDF_SIZE_LIMIT = 100 * 1024 * 1024     # 100 MB：仅记录，不阻塞流程


def _utcnow():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _log(msg):
    print("[bootstrap] %s" % msg, file=sys.stderr)


def _read_text(path):
    """按 utf-8-sig -> utf-8 -> latin-1 -> 替换解码读取，永不抛 Unicode 异常。"""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            raise
    with open(path, "rb") as fh:
        raw = fh.read()
    return raw.decode("utf-8", errors="replace")


def _probe_kind(path):
    """按魔数与扩展名识别文件类型。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "unknown"
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC):
        return "image"
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXT:
        return "text"
    try:
        head.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "unknown"


def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _walk_input(input_dir):
    files = []
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            full = os.path.join(root, name)
            if not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, input_dir).replace(os.sep, "/")
            files.append((full, rel))
    return files


def _load_case(input_dir):
    """读取 case.json：返回 (data, parse_status, errors)。"""
    path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(path):
        return None, "missing", ["case.json 不存在"]
    try:
        text = _read_text(path)
        data = json.loads(text)
        if not isinstance(data, dict):
            return None, "bad_json", ["case.json 顶层不是对象"]
        return data, "ok", []
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad_json", ["case.json 解析失败: %s" % exc]
    except OSError as exc:
        return None, "unreadable", ["case.json 读取失败: %s" % exc]


def _load_task(input_dir):
    path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(path):
        return None, False
    try:
        return _read_text(path), True
    except OSError:
        return None, False


def _contract_fields(case_data):
    """返回 (fields: dict[key, default], raw_contract)。"""
    if case_data is None:
        return {"answer": None}, None
    contract = case_data.get("output_contract")
    if not isinstance(contract, dict) or not contract:
        return {"answer": None}, contract
    fields = {}
    for key in contract:
        spec = contract[key]
        if isinstance(spec, dict):
            hint = json.dumps(spec, ensure_ascii=False).lower()
        elif isinstance(spec, str):
            hint = spec.lower()
        else:
            hint = ""
        is_list = any(t in hint for t in ("array", "list", "列表", "多项", "sources", "references"))
        fields[key] = [] if is_list else None
    return fields, contract


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _minimal_result(case_id, status, errors, limitations):
    now = _utcnow()
    return {
        "case_id": case_id,
        "status": status,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{"ts": now, "event": "minimal_fallback",
                        "detail": "输入目录不可用，最小合法产物"}],
        "errors": errors,
        "degradations": [],
        "limitations": limitations,
        "artifacts": [],
        "evidence_map": {},
        "runtime": {"started_at": now, "finished_at": now, "phase": "bootstrap", "seconds": 0.0},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="阶段0：输入发现与结果骨架落盘")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    args = ap.parse_args(argv)

    started = _utcnow()
    t0 = time.monotonic()

    try:
        os.makedirs(args.output, exist_ok=True)
        os.makedirs(args.work, exist_ok=True)
    except OSError as exc:
        _log("无法创建输出/工作目录: %s" % exc)
        return 0  # 写不了盘时静默退出，不崩溃；由外层兜底

    if not os.path.isdir(args.input):
        _log("输入目录不存在: %s" % args.input)
        result = _minimal_result("", "input_error",
                                 ["输入目录不存在: %s" % args.input],
                                 ["input_dir_missing"])
        try:
            _write_json(os.path.join(args.output, "result.json"), result)
        except OSError as exc:
            _log("写盘失败: %s" % exc)
        return 0

    errors = []
    limitations = []

    case_data, case_parse, case_errors = _load_case(args.input)
    errors.extend(case_errors)
    task_text, task_present = _load_task(args.input)
    files = _walk_input(args.input)

    inventory = []
    for full, rel in files:
        size = _file_size(full)
        kind = _probe_kind(full)
        entry = {"path": rel, "kind": kind, "bytes": size, "status": "ok"}
        if kind == "text" and size > TEXT_SIZE_LIMIT:
            entry["status"] = "skipped_oversized"
            limitations.append("oversized_text_material: %s (%d bytes > 2MB)，只登记不读内容" % (rel, size))
        elif kind == "pdf" and size > PDF_SIZE_LIMIT:
            entry["status"] = "very_large"
            limitations.append("very_large_pdf: %s (%d bytes)" % (rel, size))
        elif kind == "unknown" and size > TEXT_SIZE_LIMIT:
            entry["status"] = "skipped_oversized"
            limitations.append("oversized_unknown: %s (%d bytes)" % (rel, size))
        inventory.append(entry)

    pdfs = [e for e in inventory if e["kind"] == "pdf"]
    if not pdfs:
        limitations.append("no_pdf_found: 未在 /input 下发现 PDF 材料")

    # 状态判定
    if case_parse in ("bad_json", "unreadable"):
        status = "input_error"
    elif case_parse == "missing":
        status = "insufficient_evidence"
        limitations.append("missing_case_json: 缺少 case.json，按缺省契约 answer 处理")
    elif not pdfs:
        status = "insufficient_evidence"
    else:
        status = "partial"

    fields, raw_contract = _contract_fields(case_data)
    case_id = ""
    if isinstance(case_data, dict):
        case_id = str(case_data.get("case_id") or case_data.get("id") or "")

    now = _utcnow()
    result = {
        "case_id": case_id,
        "status": status,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [],
        "errors": errors,
        "degradations": [],
        "limitations": limitations,
        "artifacts": [],
        "evidence_map": {},
        "runtime": {"started_at": started, "finished_at": now, "phase": "bootstrap",
                    "seconds": round(time.monotonic() - t0, 3)},
    }
    for key, default in fields.items():
        result[key] = default
    result["change_log"].append({"ts": now, "event": "bootstrap_skeleton",
                                 "detail": "阶段0骨架落盘; status=%s" % status})

    manifest = {
        "case_id": case_id,
        "input_dir": args.input,
        "case_json": {"present": case_parse == "ok",
                      "parse": case_parse,
                      "path": os.path.join(args.input, "case.json")},
        "task_md": {"present": task_present, "path": os.path.join(args.input, "task.md")},
        "output_contract": raw_contract,
        "contract_fields": fields,
        "files": inventory,
        "started_at": started,
    }

    try:
        _write_json(os.path.join(args.work, "manifest.json"), manifest)
        _write_json(os.path.join(args.output, "result.json"), result)
    except OSError as exc:
        _log("写盘失败，尝试最小产物: %s" % exc)
        try:
            _write_json(os.path.join(args.output, "result.json"),
                        _minimal_result(case_id, "partial", [str(exc)], ["write_failed"]))
        except OSError:
            pass

    _log("骨架已落盘: %s/result.json (status=%s)" % (args.output, status))
    return 0


if __name__ == "__main__":
    sys.exit(main())
