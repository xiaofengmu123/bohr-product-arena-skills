#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 输入发现 + result.json 骨架落盘。

运行时调用：
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

职责：
  1. 扫描 /input，发现 case.json、task.md 与材料文件（PDF / 图片 / 文本）。
  2. 解析 case.json 的 case_id 与 output_contract（字段列表或字典）。
  3. 立即写出合法 result.json 骨架（status=partial/input_error/insufficient_evidence），
     保证后续任何异常都不会留下空产物。
  4. 写 /app/work/manifest.json 供后续步骤复用。

只用 Python 标准库。任何输入异常都降级，不抛出未捕获异常。
"""

import argparse
import hashlib
import json
import os
import sys
import time

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
DEFAULT_CONTRACT = ["answer"]
SIZE_LIMIT = 2 * 1024 * 1024  # 2MB


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def read_text(path, limit=SIZE_LIMIT):
    """按 utf-8-sig/utf-8/gb18030/latin-1 依次尝试解码，返回 (text, truncated, error)。"""
    try:
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    except OSError as e:
        return "", False, "read error: %s" % e
    truncated = len(data) > limit
    if truncated:
        data = data[:limit]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), truncated, None
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace"), truncated, None


def load_json(path):
    text, _trunc, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, "bad json: %s" % e


def extract_case_id(obj, path):
    if isinstance(obj, dict):
        for k in ("case_id", "id", "challenge_id", "problem_id", "caseId"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if v is not None:
                return str(v)
    base = os.path.basename(path)
    return "unknown:" + hashlib.sha1(base.encode("utf-8")).hexdigest()[:8]


def parse_contract_value(v):
    """把 output_contract 的值规整为 [(field, spec), ...] 列表。"""
    fields = []
    if isinstance(v, dict):
        for k in v.keys():
            fields.append((str(k), v[k]))
        return fields
    if isinstance(v, list):
        for item in v:
            if isinstance(item, str):
                fields.append((item, None))
            elif isinstance(item, dict):
                name = (item.get("name") or item.get("field")
                        or item.get("id") or item.get("key"))
                if name:
                    fields.append((str(name), item))
                else:
                    for k2 in item.keys():
                        fields.append((str(k2), item[k2]))
        return fields or [(f, None) for f in DEFAULT_CONTRACT]
    return [(f, None) for f in DEFAULT_CONTRACT]


def extract_contract(obj):
    if not isinstance(obj, dict):
        return [(f, None) for f in DEFAULT_CONTRACT]
    for key in ("output_contract", "output_schema", "output_fields",
                "expected_fields", "fields", "result_schema"):
        if obj.get(key) is not None:
            return parse_contract_value(obj[key])
    return [(f, None) for f in DEFAULT_CONTRACT]


def default_value(field, spec):
    if isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        if t in ("list", "array"):
            return []
        if t in ("object", "dict", "map"):
            return {}
    if field.endswith("s") and spec is None:
        return []
    return None


def sniff(path):
    """按魔数识别文件类型，返回 dict。"""
    rec = {"path": path, "name": os.path.basename(path)}
    try:
        size = os.path.getsize(path)
    except OSError as e:
        rec.update({"kind": "unreadable", "size_bytes": 0, "error": str(e)})
        return rec
    rec["size_bytes"] = size
    try:
        with open(path, "rb") as f:
            head = f.read(2048)
    except OSError as e:
        rec.update({"kind": "unreadable", "error": str(e)})
        return rec
    if head.startswith(b"%PDF-"):
        rec["kind"] = "pdf"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        rec["kind"] = "image/png"
    elif head.startswith(b"\xff\xd8"):
        rec["kind"] = "image/jpeg"
    elif head[:6] in (b"GIF87a", b"GIF89a"):
        rec["kind"] = "image/gif"
    else:
        try:
            s = head.decode("utf-8")
            printable = sum(1 for c in s if c.isprintable() or c in "\n\r\t")
            ratio = printable / max(1, len(s))
            rec["kind"] = "text" if ratio > 0.85 else "binary/unknown"
        except UnicodeDecodeError:
            rec["kind"] = "binary/unknown"
    return rec


def discover_materials(input_dir):
    out = []
    if not os.path.isdir(input_dir):
        return out
    for root, _dirs, files in os.walk(input_dir):
        for fn in files:
            if fn.lower() in ("case.json", "task.md"):
                continue
            path = os.path.join(root, fn)
            rec = sniff(path)
            if rec["size_bytes"] > SIZE_LIMIT and rec["kind"] == "text":
                rec["skipped_over_limit"] = True
            out.append(rec)
    out.sort(key=lambda r: (r["kind"], r["name"]))
    return out


def write_json(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    ap = argparse.ArgumentParser(description="bootstrap：输入发现 + result.json 骨架")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args()

    start = time.time()
    errors, degradations = [], []
    status = "partial"
    case_id = None
    contract = [(f, None) for f in DEFAULT_CONTRACT]
    case_ok, task_ok = False, False

    for d in (args.output, args.work):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            errors.append("mkdir %s failed: %s" % (d, e))

    if not os.path.isdir(args.input):
        status = "input_error"
        case_id = "unknown"
        errors.append("input dir missing: %s" % args.input)
    else:
        case_path = os.path.join(args.input, "case.json")
        task_path = os.path.join(args.input, "task.md")
        case_ok = os.path.isfile(case_path)
        task_ok = os.path.isfile(task_path)
        if case_ok:
            obj, err = load_json(case_path)
            if obj is None:
                errors.append("case.json unreadable: %s" % err)
                degradations.append("case.json bad json -> fallback contract")
            else:
                case_id = extract_case_id(obj, case_path)
                contract = extract_contract(obj)
        else:
            errors.append("case.json not found")
            degradations.append("no case.json -> default contract")

    if not case_id:
        case_id = "unknown"

    materials = discover_materials(args.input)
    if not materials and status != "input_error":
        status = "insufficient_evidence"
        degradations.append("no material files (PDF/image/text) found")

    result = {"case_id": case_id}
    # 先回填契约字段，再用固定增强字段覆盖（status/sources/... 始终反映真实值）
    for field, spec in contract:
        result[field] = default_value(field, spec)

    result["status"] = status
    result["sources"] = []
    result["uncertainty"] = {
        "not_reported": [f for f, _ in contract],
        "conflicts": [],
        "low_confidence": [],
    }
    result["change_log"] = []
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = []
    result["pending_human"] = []
    result["runtime"] = {
        "step": "bootstrap",
        "started_at": now_iso(),
        "elapsed_sec": round(time.time() - start, 3),
    }
    result["artifacts"] = {"manifest": "/app/work/manifest.json"}

    result["change_log"].append({
        "ts": now_iso(),
        "step": "bootstrap",
        "action": "skeleton_written",
        "detail": "status=%s; contract_fields=%d; material_files=%d; case_json=%s; task_md=%s"
                  % (status, len(contract), len(materials), case_ok, task_ok),
    })

    out_path = os.path.join(args.output, "result.json")
    manifest_path = os.path.join(args.work, "manifest.json")
    try:
        write_json(out_path, result)
    except OSError as e:
        errors.append("write result.json failed: %s" % e)
    try:
        write_json(manifest_path, {
            "case_id": case_id,
            "input_dir": args.input,
            "case_json": case_ok,
            "task_md": task_ok,
            "contract_fields": [f for f, _ in contract],
            "materials": materials,
            "generated_at": now_iso(),
        })
    except OSError as e:
        errors.append("write manifest.json failed: %s" % e)

    print(json.dumps({
        "case_id": case_id,
        "status": status,
        "contract_fields": [f for f, _ in contract],
        "material_count": len(materials),
        "materials": materials,
        "errors": errors,
        "degradations": degradations,
        "result_path": out_path,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
