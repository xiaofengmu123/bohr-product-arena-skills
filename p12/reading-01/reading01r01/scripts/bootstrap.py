#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py —— 输入发现、契约识别、结果骨架落盘（阶段 0）。

仅依赖 Python 标准库。职责：
  1. 递归扫描输入目录，按魔数/扩展名识别 PDF、图片、文本等材料；
  2. 读取 case.json（容错 BOM/坏编码/坏 JSON）与 task.md；
  3. 解析 output_contract，生成合法的 result.json 骨架并原子落盘；
  4. 写 /app/work/manifest.json 材料清单，供后续阶段复用。

设计要点：本脚本必须在预算最早期运行并落盘一版合法 result.json，
保证任何后续中途异常都不会留下空产物；最坏情况仍写最小合法 JSON。
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

VERSION = "1.1.0"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB，超限跳过并记录

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}

# 系统保留键：契约字段若与这些键同名，则原样保留到 contract_field_conflicts，
# 不覆盖系统语义，保证 verify 时契约字段仍可被找到。
RESERVED_KEYS = {
    "case_id", "status", "sources", "evidence_map", "uncertainty",
    "pending_human", "change_log", "errors", "degradations", "limitations",
    "runtime", "output_contract", "outputs",
}


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg, sink=None):
    line = "[bootstrap] " + msg
    print(line)
    if sink is not None:
        sink.append(line)


def read_head(path, n=16):
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def detect_kind(path, head):
    """按魔数优先、扩展名兜底识别文件类型。"""
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"%!PS":
        return "ps"
    ext = os.path.splitext(path)[1].lower()
    if ext in (".json",):
        return "json"
    if ext in (".md", ".markdown"):
        return "markdown"
    if ext in (".txt",):
        return "text"
    if ext in (".csv", ".tsv"):
        return "csv"
    if ext in (".yaml", ".yml"):
        return "yaml"
    # 无魔数、非已知扩展名：按是否像文本判定
    if _is_text_head(head):
        return "text"
    return "unknown"


def _is_text_head(head):
    if not head:
        return True
    for b in head:
        if b == 9 or b == 10 or b == 13 or b >= 32:
            continue
        return False
    return True


def read_text_robust(path, max_bytes=MAX_FILE_BYTES):
    """依次尝试 utf-8-sig / utf-8 / latin-1，返回 (text, encoding, ok, err)。"""
    try:
        with open(path, "rb") as f:
            raw = f.read(max_bytes + 1)
    except OSError as e:
        return "", None, False, str(e)
    if len(raw) > max_bytes:
        return "", None, False, "size_exceeded:%d" % len(raw)
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc), enc, True, None
        except UnicodeDecodeError:
            continue
    try:
        return raw.decode("latin-1"), "latin-1", True, None
    except Exception as e:  # noqa: BLE001
        return "", None, False, str(e)


def scan_input(input_dir):
    """递归扫描输入目录，返回 (files, error)。files 每项含 relpath/path/size/kind。"""
    files = []
    if not os.path.isdir(input_dir):
        return files, "input_dir_missing"
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        for name in sorted(names):
            p = os.path.join(root, name)
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            try:
                size = os.path.getsize(p)
            except OSError as e:
                files.append({"relpath": rel, "path": p, "size": -1,
                              "kind": "unreadable", "error": str(e)})
                continue
            head = read_head(p)
            kind = detect_kind(p, head)
            files.append({
                "relpath": rel, "path": p, "size": size, "kind": kind,
                "oversize": size > MAX_FILE_BYTES,
            })
    return files, None


def pick_case(files):
    """定位 case.json：优先 basename 精确匹配，其次含 'case' 的 json，再次根目录首个 json。"""
    json_files = [f for f in files if f["kind"] == "json"]
    for f in json_files:
        if os.path.basename(f["relpath"]).lower() == "case.json":
            return f
    for f in json_files:
        b = os.path.basename(f["relpath"]).lower()
        if "case" in b:
            return f
    root_jsons = [f for f in json_files if "/" not in f["relpath"]]
    if root_jsons:
        return root_jsons[0]
    return None


def pick_task(files):
    for f in files:
        if f["kind"] not in ("markdown", "text"):
            continue
        b = os.path.basename(f["relpath"]).lower()
        if b == "task.md" or ("task" in b and b.endswith(".md")):
            return f
    return None


def load_case(case_file):
    """读取 case.json，返回 (case_dict, error)。坏 JSON/坏编码都返回可解释的 error。"""
    if case_file is None:
        return None, "case_json_missing"
    text, _enc, ok, err = read_text_robust(case_file["path"])
    if not ok:
        return None, "case_json_unreadable:%s" % err
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        return None, "case_json_bad:%s" % e
    if not isinstance(obj, dict):
        return None, "case_json_not_object"
    return obj, None


def extract_contract(case):
    """取 output_contract；缺失时缺省为 {"answer": null}。"""
    if isinstance(case, dict):
        oc = case.get("output_contract")
        if isinstance(oc, dict) and oc:
            return dict(oc), True
    return {"answer": None}, False


def case_id_of(case, case_file):
    if isinstance(case, dict):
        for key in ("case_id", "id", "challenge_id"):
            v = case.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    if case_file is not None:
        stem = os.path.splitext(os.path.basename(case_file["relpath"]))[0]
        return stem or "unknown"
    return "unknown"


def default_value(v):
    """契约字段占位：list→[]，dict→递归占位，其余→null。"""
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {k: default_value(x) for k, x in v.items()}
    return None


def build_skeleton(case_id, contract, status, files, errors, degradations,
                   limitations, not_reported):
    result = {
        "case_id": case_id,
        "status": status,
        "output_contract": contract,
        "sources": [],
        "evidence_map": {},
        "uncertainty": {
            "not_reported": not_reported,
            "conflicts": [],
            "low_confidence": [],
        },
        "pending_human": [],
        "change_log": [
            {"t": now_iso(), "event": "bootstrap_skeleton", "status": status},
        ],
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
        "runtime": {
            "tool": "bootstrap.py",
            "version": VERSION,
            "file_count": len(files),
        },
        "outputs": [],
    }
    conflicts = {}
    for key, value in contract.items():
        if key in RESERVED_KEYS:
            conflicts[key] = value
            continue
        result[key] = default_value(value)
    if conflicts:
        result["contract_field_conflicts"] = conflicts
    return result


def write_json_atomic(path, obj):
    d = os.path.dirname(path)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="阶段 0：扫描输入、识别材料、落盘 result.json 骨架与 manifest.json")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    args = ap.parse_args(argv)

    events = []
    errors = []
    degradations = []
    limitations = []
    not_reported = []

    files, scan_err = scan_input(args.input)
    if scan_err:
        errors.append(scan_err)

    case_file = pick_case(files)
    task_file = pick_task(files)

    case, case_err = load_case(case_file)
    if case_err:
        errors.append(case_err)

    contract, has_contract = extract_contract(case)
    if not has_contract:
        degradations.append("output_contract_missing_default_to_answer")

    case_id = case_id_of(case, case_file)

    # 状态判定（诚实：骨架阶段一律不超过 partial；缺材料/坏输入如实降级）
    if scan_err == "input_dir_missing" or not files:
        status = "insufficient_evidence"
        not_reported.append("input_directory_empty_or_missing")
    elif case_err is not None and case_file is None:
        status = "insufficient_evidence"
        not_reported.append("case_json_missing")
    elif case_err is not None:
        status = "input_error"
        errors.append("case_json_unusable:" + case_err)
    else:
        status = "partial"

    # 单文件超限记录为降级而非跳过输入本身
    for f in files:
        if f.get("oversize"):
            degradations.append("oversize_file_skipped:%s(%d bytes)"
                                % (f["relpath"], f["size"]))

    result = build_skeleton(case_id, contract, status, files, errors,
                            degradations, limitations, not_reported)

    manifest = {
        "generated_at": now_iso(),
        "input_dir": args.input,
        "scan_error": scan_err,
        "case_file": (case_file["relpath"] if case_file else None),
        "task_file": (task_file["relpath"] if task_file else None),
        "case_id": case_id,
        "output_contract_present": has_contract,
        "status": status,
        "files": files,
    }

    out_result = write_json_atomic(os.path.join(args.output, "result.json"), result)
    out_manifest = write_json_atomic(os.path.join(args.work, "manifest.json"), manifest)

    print(json.dumps({
        "ok": True, "status": status, "case_id": case_id,
        "result": out_result, "manifest": out_manifest,
        "file_count": len(files),
        "events": events,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
