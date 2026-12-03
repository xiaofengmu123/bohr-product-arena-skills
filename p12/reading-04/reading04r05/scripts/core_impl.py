#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-multidoc-compare · 阶段 0：输入发现与 result.json 骨架落盘。

用法:
  python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

职责:
  1. 扫描 /input，识别 case.json / comparison-workorder.json / task.md / PDF / 图片 / 其他；
  2. 提取 output_contract（case.json 优先，其次 workorder.json，缺省 {"answer": null}）；
  3. 把 contract 字段平铺到 result.json 顶层，缺值 null/[]，并写 sources / uncertainty /
     pending_human / change_log / errors / degradations / limitations / runtime；
  4. 写 /app/work/manifest.json。

任何降级路径都写出合法 JSON 骨架并返回 0；仅当输出目录不可写时返回非 0。
仅依赖 Python 标准库。
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

DEFAULT_CONTRACT = {"answer": None}
MAX_FILE_BYTES = 2 * 1024 * 1024
_PDF_MAGIC = b"%PDF-"


def _ts():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text(path):
    data = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path):
    try:
        return json.loads(read_text(path))
    except Exception as exc:  # noqa: BLE001
        return {"__parse_error__": str(exc)}


def _head_bytes(path, n=8):
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def is_pdf(path):
    return _head_bytes(path, 5) == _PDF_MAGIC


def is_image(path):
    head = _head_bytes(path, 8)
    return head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8") or head.startswith(b"GIF8")


def discover(input_dir):
    items = {"case_json": [], "workorder": [], "task_md": [], "pdf": [],
             "image": [], "other": [], "skipped": []}
    if not os.path.isdir(input_dir):
        return items
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        files.sort()
        for fn in files:
            path = os.path.join(root, fn)
            try:
                size = os.path.getsize(path)
            except OSError:
                items["skipped"].append({"path": path, "reason": "unreadable"})
                continue
            if size > MAX_FILE_BYTES:
                items["skipped"].append({"path": path, "reason": ">2MB", "size": size})
                continue
            low = fn.lower()
            if low == "case.json":
                items["case_json"].append(path)
            elif low in ("comparison-workorder.json", "workorder.json"):
                items["workorder"].append(path)
            elif low == "task.md":
                items["task_md"].append(path)
            elif is_pdf(path):
                items["pdf"].append({"path": path, "size": size})
            elif is_image(path):
                items["image"].append({"path": path, "size": size})
            elif low.endswith(".json"):
                items["other"].append(path)
            else:
                items["other"].append(path)
    return items


def first(items):
    return items[0] if items else None


def contract_from(doc):
    if not isinstance(doc, dict):
        return None
    for key in ("output_contract", "contract", "answer_fields", "fields"):
        val = doc.get(key)
        if isinstance(val, dict):
            return val
    return None


def case_id_from(case, workorder, task_text):
    for doc in (case, workorder):
        if isinstance(doc, dict):
            for key in ("case_id", "id", "workorder_id", "workId", "challenge_id"):
                val = doc.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    if task_text:
        for line in task_text.splitlines():
            line = line.strip()
            if line.startswith("- challenge_id"):
                parts = line.split(":", 1)
                if len(parts) == 2:
                    return parts[1].strip().strip("`").strip()
    return "unknown"


def make_defaults(contract):
    out = {}
    for key, val in contract.items():
        if isinstance(val, list):
            out[key] = []
        elif isinstance(val, dict):
            out[key] = {}
        else:
            out[key] = None
    return out


def manifest_summary(items, case_doc, workorder_doc):
    return {
        "case_json": items["case_json"],
        "workorder": items["workorder"],
        "task_md": items["task_md"],
        "pdf": items["pdf"],
        "image": items["image"],
        "other": items["other"],
        "skipped": items["skipped"],
        "case_parse_ok": isinstance(case_doc, dict) and "__parse_error__" not in case_doc,
        "workorder_parse_ok": isinstance(workorder_doc, dict) and "__parse_error__" not in workorder_doc,
    }


def build_skeleton(case_id, status, contract, defaults, manifest, errors,
                   degradations, limitations, note):
    result = dict(defaults)
    result.update({
        "case_id": case_id,
        "status": status,
        "comparison_matrix": None,
        "synthesis": None,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [{"seq": 1, "ts": _ts(), "event": "bootstrap", "detail": note}],
        "errors": errors,
        "degradations": degradations,
        "limitations": limitations,
        "runtime": {"manifest": manifest, "started_at": _ts(), "finished_at": None},
        "_output_contract_spec": contract,
        "_contract_fields": sorted(contract.keys()),
    })
    return result


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="sci-multidoc-compare phase-0 skeleton writer")
    parser.add_argument("--input", default="/input", help="输入目录 (默认 /input)")
    parser.add_argument("--output", default="/app/output", help="输出目录 (默认 /app/output)")
    parser.add_argument("--work", default="/app/work", help="工作目录 (默认 /app/work)")
    args = parser.parse_args(argv)

    errors = []
    degradations = []
    limitations = []

    items = discover(args.input)
    case_path = first(items["case_json"])
    workorder_path = first(items["workorder"])
    task_path = first(items["task_md"])

    case_doc = load_json(case_path) if case_path else None
    workorder_doc = load_json(workorder_path) if workorder_path else None
    task_text = read_text(task_path) if task_path else None

    for path, doc in ((case_path, case_doc), (workorder_path, workorder_doc)):
        if isinstance(doc, dict) and "__parse_error__" in doc:
            errors.append({"file": path, "error": doc["__parse_error__"]})

    case_ok = isinstance(case_doc, dict) and "__parse_error__" not in case_doc
    workorder_ok = isinstance(workorder_doc, dict) and "__parse_error__" not in workorder_doc
    has_spec = case_path is not None or workorder_path is not None
    spec_parseable = case_ok or workorder_ok

    contract = DEFAULT_CONTRACT
    if case_ok:
        contract = contract_from(case_doc) or DEFAULT_CONTRACT
    elif workorder_ok:
        contract = contract_from(workorder_doc) or DEFAULT_CONTRACT

    case_id = case_id_from(case_doc, workorder_doc, task_text)
    defaults = make_defaults(contract)

    n_pdf = len(items["pdf"])
    n_material = n_pdf + len(items["image"]) + len(items["other"])

    if not has_spec:
        status = "insufficient_evidence"
        limitations.append("missing_input_spec")
    elif has_spec and not spec_parseable:
        status = "input_error"
        limitations.append("unparseable_input_spec")
    elif n_material == 0:
        status = "insufficient_evidence"
        limitations.append("no_corpus_documents")
    else:
        status = "partial"

    note = "skeleton: spec={} pdf={} material={}".format(
        "ok" if spec_parseable else ("missing" if not has_spec else "bad"),
        n_pdf, n_material)

    not_reported = []
    if status in ("insufficient_evidence", "input_error"):
        not_reported = [{"field": k, "reason": "input unavailable: " + ";".join(limitations)}
                        for k in sorted(contract.keys())]

    manifest = manifest_summary(items, case_doc, workorder_doc)
    result = build_skeleton(case_id, status, contract, defaults, manifest,
                            errors, degradations, limitations, note)
    result["uncertainty"]["not_reported"] = not_reported

    try:
        ensure_dir(args.output)
        ensure_dir(args.work)
        write_json(os.path.join(args.output, "result.json"), result)
        write_json(os.path.join(args.work, "manifest.json"), manifest)
    except OSError as exc:
        sys.stderr.write("bootstrap: write failed: %s\n" % exc)
        try:
            ensure_dir(args.output)
            write_json(os.path.join(args.output, "result.json"),
                       {"case_id": case_id, "status": "input_error",
                        "limitations": ["write_failure: %s" % exc]})
        except OSError:
            pass
        return 1

    print(json.dumps({"case_id": case_id, "status": status,
                      "contract_fields": sorted(contract.keys()),
                      "pdf": n_pdf, "material": n_material}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
