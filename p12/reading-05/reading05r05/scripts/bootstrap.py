#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 输入发现 + result.json 骨架 + manifest.json（仅标准库）。

职责：
  1. 扫描 /input 目录，按魔数/扩展名识别材料类型，不假设固定文件名。
  2. 读 case.json（utf-8-sig 容错，坏编码/坏 JSON 均降级不崩溃）。
  3. 写 /app/output/result.json 骨架：case_id、status、output_contract 全部字段
     （缺值 null）、sources、uncertainty、pending_human、change_log 等。
  4. 写 /app/work/manifest.json 记录发现清单与契约键。

确定性：无随机、无网络、单文件大小上限可配置。任何输入都退出码 0（写盘失败除外）。
"""
import argparse
import datetime
import json
import os
import sys

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
STATUSES = {"ok", "partial", "insufficient_evidence", "input_error"}
MAX_FILE_BYTES = 8 * 1024 * 1024  # 单文件上限，超限跳过并记录


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text_robust(path, max_bytes=MAX_FILE_BYTES):
    """按 utf-8-sig / utf-8 / latin-1 顺序容错读取文本；失败返回 None。"""
    try:
        size = os.stat(path).st_size
    except OSError:
        return None, "stat_failed"
    if size > max_bytes:
        return None, "too_large"
    blob = None
    try:
        with open(path, "rb") as fh:
            blob = fh.read()
    except OSError:
        return None, "read_failed"
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return blob.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return None, "decode_failed"


def detect_type(name, path):
    """按文件头魔数优先，其次扩展名，最后文本嗅探。"""
    head = b""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "unreadable"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:2] == b"\xff\xd8":
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    ext = os.path.splitext(name)[1].lower()
    if ext == ".xml":
        return "xml"
    if ext in (".html", ".htm", ".xhtml"):
        return "html"
    if ext == ".json":
        return "json"
    if ext in (".md", ".markdown"):
        return "markdown"
    if ext in (".txt", ".csv", ".tsv"):
        return "text"
    try:
        head.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary"


def scan_dir(root):
    """递归发现文件，返回记录列表；不存在/不可读目录返回空。"""
    records = []
    if not os.path.isdir(root):
        return records
    for cur, _dirs, names in os.walk(root):
        for n in sorted(names):
            full = os.path.join(cur, n)
            try:
                st = os.stat(full)
            except OSError:
                continue
            if st.st_size == 0:
                continue
            rel = os.path.relpath(full, root)
            records.append({
                "name": n,
                "relpath": rel.replace(os.sep, "/"),
                "path": full,
                "size": st.st_size,
                "type": detect_type(n, full),
            })
    return records


def load_case(input_dir):
    """读 case.json；返回 (case_id, output_contract, error, error_kind)。

    error_kind ∈ {missing, unreadable, invalid}，用于决定初始 status：
    missing -> insufficient_evidence，其余 -> input_error。
    """
    default_contract = {"answer": None}
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        return None, default_contract, "case.json missing", "missing"
    raw, err = read_text_robust(case_path)
    if err is not None:
        return None, default_contract, "case.json unreadable: %s" % err, "unreadable"
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        return None, default_contract, "case.json invalid JSON: %s" % exc, "invalid"
    if not isinstance(data, dict):
        return None, default_contract, "case.json is not an object", "invalid"
    case_id = data.get("case_id") or data.get("caseId") or data.get("id")
    if case_id is None:
        case_id = ""
    else:
        case_id = str(case_id)
    contract = data.get("output_contract")
    if isinstance(contract, dict) and contract:
        output_contract = contract
    else:
        output_contract = {"answer": None}
    return case_id, output_contract, None, None


def build_skeleton(case_id, contract, files, error, error_kind, work_dir):
    now = _now()
    payload = {}
    for key in contract:
        payload[key] = None
    if case_id:
        status = "partial"
    elif error_kind == "missing":
        status = "insufficient_evidence"
    else:
        status = "input_error"
    result = {
        "case_id": case_id if case_id else "",
        "status": status,
    }
    result.update(payload)
    result.update({
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{"time": now, "action": "bootstrap: skeleton written"}],
        "errors": [error] if error else [],
        "degradations": [],
        "limitations": [],
        "runtime": {
            "started_at": now,
            "work_dir": work_dir,
            "files_found": len(files),
            "oversize_skipped": [f["relpath"] for f in files if f["size"] > MAX_FILE_BYTES],
        },
    })
    return result


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="发现输入并写 result.json 骨架 + manifest.json")
    ap.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 /input）")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 /app/work）")
    args = ap.parse_args(argv)

    ensure_dir(args.output)
    ensure_dir(args.work)

    files = scan_dir(args.input)
    case_id, contract, case_err, case_kind = load_case(args.input)

    skeleton = build_skeleton(case_id, contract, files, case_err, case_kind,
                              args.work)
    manifest = {
        "generated_at": _now(),
        "case_id": skeleton["case_id"],
        "contract_keys": list(contract),
        "contract_source": "case.json" if case_err is None else "default-answer",
        "case_error": case_err,
        "files": files,
    }

    try:
        write_json(os.path.join(args.output, "result.json"), skeleton)
        write_json(os.path.join(args.work, "manifest.json"), manifest)
    except OSError as exc:
        # 写盘失败：尽量在工作目录落一个最小合法产物，不让进程崩溃。
        print("bootstrap: output write failed: %s" % exc, file=sys.stderr)
        try:
            minimal = {
                "case_id": skeleton["case_id"],
                "status": skeleton["status"],
                "sources": [],
                "uncertainty": {"not_reported": [], "conflicts": [],
                                "low_confidence": []},
                "pending_human": [],
                "change_log": [{"time": _now(),
                                "action": "bootstrap: output write failed"}],
                "limitations": ["output_dir_unwritable"],
            }
            write_json(os.path.join(args.work, "result.json"), minimal)
        except OSError:
            pass
        return 1

    print("bootstrap: case_id=%r status=%r files=%d contract=%d keys"
          % (skeleton["case_id"], skeleton["status"], len(files), len(contract)))
    if case_err:
        print("bootstrap: %s" % case_err, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
