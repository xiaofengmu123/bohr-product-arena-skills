#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 输入发现、契约解析与 result.json 骨架落盘。

只依赖 Python 标准库。任何异常都不应让进程崩溃：最低限度也要在
/app/output/result.json 写一份合法 JSON（case_id + status + limitations）。

用法:
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_SIZE = 2 * 1024 * 1024  # 2 MB，超出跳过并记录

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text(path):
    """utf-8-sig 优先、gb18030 兜底、latin-1 最后容错的读取。

    返回 (text, encoding, error)；读不到返回 (None, None, error)。
    """
    last = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc, None
        except (UnicodeDecodeError, OSError) as e:
            last = e
    try:
        with open(path, "r", encoding="latin-1") as f:
            return f.read(), "latin-1", "encoding-fallback"
    except OSError as e:
        return None, None, str(e)


def load_json_file(path, errors, degradations):
    """容错读取 JSON：坏 JSON 记入 errors 并返回 None，坏编码记入 degradations。"""
    text, enc, err = read_text(path)
    if text is None:
        errors.append("read_failed:%s:%s" % (path, err))
        return None
    if enc == "latin-1":
        degradations.append("encoding_fallback:%s" % path)
    try:
        return json.loads(text)
    except ValueError as e:
        errors.append("bad_json:%s:%s" % (path, e))
        return None


def sniff(path, size):
    """按魔数识别文件类型；超大文件跳过；不可读文件标记。"""
    if size > MAX_FILE_SIZE:
        return {"path": path, "size": size, "kind": "oversize", "skipped": True,
                "reason": "size_over_2MB"}
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError as e:
        return {"path": path, "size": size, "kind": "unreadable", "skipped": True,
                "reason": str(e)}
    if head.startswith(PDF_MAGIC):
        kind = "pdf"
    elif head.startswith(PNG_MAGIC):
        kind = "image/png"
    elif head.startswith(JPEG_MAGIC):
        kind = "image/jpeg"
    elif head[:6] in (b"GIF87a", b"GIF89a"):
        kind = "image/gif"
    elif head.startswith(b"BM"):
        kind = "image/bmp"
    else:
        try:
            head.decode("utf-8")
            kind = "text"
        except UnicodeDecodeError:
            kind = "binary"
    return {"path": path, "size": size, "kind": kind, "skipped": False}


def discover(input_dir):
    """确定性扫描输入目录：目录按名排序、文件按名排序。"""
    files = []
    degradations = []
    if not os.path.isdir(input_dir):
        return files, ["input_dir_missing:%s" % input_dir]
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        for name in sorted(names):
            p = os.path.join(root, name)
            try:
                size = os.path.getsize(p)
            except OSError as e:
                files.append({"path": p, "size": -1, "kind": "unreadable",
                              "skipped": True, "reason": str(e)})
                continue
            files.append(sniff(p, size))
    return files, degradations


def find_by_basename(files, target):
    for f in files:
        if os.path.basename(f["path"]).lower() == target:
            return f["path"]
    return None


def assign_roles(files, case_path, task_path, workorder_path):
    """给每个文件标注角色，并给语料分配稳定 source_document_id。"""
    corpus = []
    for f in files:
        p = f["path"]
        if p == case_path:
            f["role"] = "case"
        elif p == task_path:
            f["role"] = "task"
        elif p == workorder_path:
            f["role"] = "workorder"
        else:
            f["role"] = "corpus"
            corpus.append(f)
    corpus.sort(key=lambda x: x["path"])
    for i, f in enumerate(corpus, 1):
        f["source_document_id"] = "doc-%02d" % i
    return files


def contract_default(spec):
    """按 output_contract 里某个字段的说明，给出骨架缺省值。"""
    if spec is None:
        return None
    if isinstance(spec, dict):
        if "default" in spec:
            return spec["default"]
        t = spec.get("type")
        if t in ("list", "array"):
            return []
        if t in ("dict", "object", "map"):
            return {}
        return None
    if isinstance(spec, list):
        return []
    return None


def build_skeleton(input_dir, output_dir, work_dir):
    """发现输入并构造 result.json 骨架 + manifest。"""
    errors, degradations, not_reported = [], [], []
    files, disc_deg = discover(input_dir)
    degradations.extend(disc_deg)

    case_path = find_by_basename(files, "case.json")
    task_path = find_by_basename(files, "task.md")
    workorder_path = find_by_basename(files, "comparison-workorder.json")

    case = None
    workorder = None
    case_id = None
    contract = None
    status = "partial"

    if case_path is None:
        if files:
            status = "input_error"
        else:
            status = "insufficient_evidence"
        errors.append("case.json_missing")
        not_reported.append("case_id")
        not_reported.append("output_contract")
    else:
        case = load_json_file(case_path, errors, degradations)
        if case is None or not isinstance(case, dict):
            status = "input_error"
            not_reported.append("case_id")
            not_reported.append("output_contract")
        else:
            case_id = case.get("case_id") or case.get("id") or case.get("challenge_id")
            if case_id is None:
                case_id = ""
                not_reported.append("case_id")
            contract = case.get("output_contract")
            if not isinstance(contract, dict):
                contract = None
                not_reported.append("output_contract:absent")

    if workorder_path is not None:
        workorder = load_json_file(workorder_path, errors, degradations)
        if workorder is not None and not isinstance(workorder, dict):
            degradations.append("workorder_not_object")
            workorder = None

    files = assign_roles(files, case_path, task_path, workorder_path)
    corpus = [f for f in files
              if f.get("role") == "corpus" and not f.get("skipped")]
    for f in files:
        if f.get("kind") == "oversize":
            degradations.append("oversize_skipped:%s" % f["path"])

    if status not in ("input_error", "insufficient_evidence"):
        if not corpus:
            status = "insufficient_evidence"
            not_reported.append("corpus_documents")
        else:
            # 阶段 0 只写了骨架，尚无任何抽取，诚实标注 partial
            status = "partial"

    contract_keys = []
    contract_values = {}
    if isinstance(contract, dict):
        for k in contract:
            contract_keys.append(str(k))
            contract_values[str(k)] = contract_default(contract[k])
    else:
        contract_keys = ["answer"]
        contract_values = {"answer": None}

    result = {}
    result["case_id"] = str(case_id) if case_id is not None else ""
    result["status"] = status
    for k in contract_keys:
        result[k] = contract_values[k]
    result["comparison_matrix"] = []
    result["comparability"] = {}
    result["conclusions"] = {}
    result["sources"] = []
    result["uncertainty"] = {
        "not_reported": not_reported,
        "conflicts": [],
        "low_confidence": [],
    }
    result["pending_human"] = []
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = []
    result["runtime"] = {"started_at": now_iso(), "stage": "bootstrap"}
    result["change_log"] = [{"ts": now_iso(), "event": "bootstrap_skeleton"}]

    manifest = {
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "case_path": case_path,
        "task_path": task_path,
        "workorder_path": workorder_path,
        "case_id": result["case_id"],
        "contract_keys": contract_keys,
        "files": files,
        "corpus_ids": [f["source_document_id"] for f in corpus],
        "errors": list(errors),
        "degradations": list(degradations),
        "not_reported": list(not_reported),
        "created_at": now_iso(),
    }
    return result, manifest


def write_json(path, obj):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def safe_write_json(path, obj, ctx, minimal=False):
    """写 JSON；失败时降级为最小合法产物（若 minimal）。"""
    try:
        write_json(path, obj)
        return True
    except OSError as e:
        ctx.setdefault("errors", [])
        ctx["errors"].append("write_failed:%s:%s" % (path, e))
        if minimal:
            mini = {
                "case_id": ctx.get("case_id", ""),
                "status": "input_error",
                "errors": ctx.get("errors", []),
                "limitations": ["result.json write failed; minimal artifact"],
            }
            try:
                write_json(path, mini)
            except OSError:
                pass
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="发现输入、解析契约并落盘 result.json 骨架与 manifest.json")
    ap.add_argument("--input", default=DEFAULT_INPUT)
    ap.add_argument("--output", default=DEFAULT_OUTPUT)
    ap.add_argument("--work", default=DEFAULT_WORK)
    args = ap.parse_args(argv)

    input_dir = args.input or DEFAULT_INPUT
    output_dir = args.output or DEFAULT_OUTPUT
    work_dir = args.work or DEFAULT_WORK

    result, manifest = build_skeleton(input_dir, output_dir, work_dir)

    ok_manifest = safe_write_json(os.path.join(work_dir, "manifest.json"),
                                  manifest, result)
    ok_result = safe_write_json(os.path.join(output_dir, "result.json"),
                                result, result, minimal=True)

    corpus_n = len(manifest["corpus_ids"])
    print("bootstrap: status=%s case_id=%r corpus=%d result=%s manifest=%s"
          % (result["status"], result["case_id"], corpus_n,
             "ok" if ok_result else "fallback",
             "ok" if ok_manifest else "fallback"))
    return 0 if (ok_result and ok_manifest) else 2


if __name__ == "__main__":
    sys.exit(main())
