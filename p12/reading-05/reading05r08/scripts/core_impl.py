#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 阶段 0：发现输入、解析契约、落盘可增量改进的 result.json 骨架。

用法:
  python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

保证: 无论输入是否缺失/损坏，都退出 0 并写一份合法的最小 result.json；
      所有错误只做增量标注，不留空产物。只用 Python 标准库，确定性输出。
"""
import argparse
import datetime
import hashlib
import json
import os
import sys

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
ALLOWED_STATUS = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)
DEFAULT_CONTRACT = ["answer"]
MAX_FILE_BYTES = 2 * 1024 * 1024

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_bytes(path, limit=64):
    try:
        with open(path, "rb") as f:
            return f.read(limit)
    except OSError:
        return b""


def read_text(path):
    """逐编码容错读取文本，返回 (text, error)。"""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), None
        except UnicodeDecodeError:
            continue
        except OSError as e:
            return None, str(e)
    return None, "unreadable_text_encoding"


def load_json(path):
    text, err = read_text(path)
    if err is not None or text is None:
        return None, err or "unreadable"
    try:
        return json.loads(text), None
    except ValueError as e:
        return None, "bad_json: %s" % e


def contract_fields(case):
    """从 case.json 提取 output_contract 字段名；未知格式降级为 ['answer']。"""
    if not isinstance(case, dict):
        return list(DEFAULT_CONTRACT), "missing_or_nonobject"
    oc = case.get("output_contract")
    if oc is None:
        return list(DEFAULT_CONTRACT), "missing_output_contract"
    if isinstance(oc, dict):
        return sorted(str(k) for k in oc.keys()), "dict"
    if isinstance(oc, list):
        out = []
        for x in oc:
            if isinstance(x, str):
                out.append(x)
            elif isinstance(x, dict) and "name" in x:
                out.append(str(x["name"]))
            elif isinstance(x, dict) and "field" in x:
                out.append(str(x["field"]))
        return out or list(DEFAULT_CONTRACT), "list"
    if isinstance(oc, str):
        return [oc], "string"
    return list(DEFAULT_CONTRACT), "unrecognized"


def classify(path, head, size):
    kind = "text"
    if head.startswith(PDF_MAGIC):
        kind = "pdf"
    elif head.startswith(PNG_MAGIC):
        kind = "png"
    elif head.startswith(JPEG_MAGIC):
        kind = "jpeg"
    else:
        low = path.lower()
        if low.endswith((".png",)):
            kind = "png"
        elif low.endswith((".jpg", ".jpeg")):
            kind = "jpeg"
        elif low.endswith((".xml",)):
            kind = "xml"
        elif low.endswith((".json",)):
            kind = "json"
        elif low.endswith((".md", ".txt", ".csv", ".yaml", ".yml")):
            kind = "text"
    # 检测 MathML 内容（未加 .xml 后缀或文本内嵌 XML）
    if kind == "text":
        sample = head.decode("utf-8", "ignore").lstrip()[:4096]
        if sample.startswith("<") and ("math" in sample.lower() or "mathml" in sample.lower()):
            kind = "xml"
    return kind


def scan_input(root):
    """递归发现输入文件，返回 manifest 列表。"""
    manifest = []
    errors = []
    if not root or not os.path.isdir(root):
        return manifest, ["input_dir_missing: %s" % root]
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            try:
                size = os.path.getsize(path)
            except OSError as e:
                errors.append("stat_failed:%s:%s" % (rel, e))
                continue
            head = read_bytes(path)
            kind = classify(path, head, size)
            item = {
                "path": path,
                "rel": rel,
                "size": size,
                "kind": kind,
                "skipped": False,
                "reason": None,
            }
            if size > MAX_FILE_BYTES:
                item["skipped"] = True
                item["reason"] = "oversize_%d_bytes" % size
                errors.append("oversize_skipped:%s" % rel)
            manifest.append(item)
    manifest.sort(key=lambda m: (m["kind"] != "json", m["rel"]))
    return manifest, errors


def build_skeleton(case, fields, status, errors, degradations, manifest, case_path):
    case_id = "unknown"
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("challenge_id") or "unknown"
    result = {}
    result["case_id"] = str(case_id)
    result["status"] = status
    for f in fields:
        result[f] = None
    result["sources"] = []
    result["uncertainty"] = {
        "not_reported": [],
        "conflicts": [],
        "low_confidence": [],
    }
    result["pending_human"] = []
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = list(degradations)
    result["change_log"] = [
        {
            "at": now_iso(),
            "stage": "0_bootstrap",
            "action": "write_partial_skeleton",
            "status": status,
            "detail": "bootstrap skeleton; contract fields=%s" % fields,
        }
    ]
    result["runtime"] = {
        "input_case": case_path,
        "input_root": os.path.dirname(case_path) if case_path else None,
        "manifest_count": len(manifest),
        "tool": "bootstrap.py",
        "deterministic": True,
    }
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="发现输入并落盘 result.json 骨架（阶段 0）",
        epilog="示例: python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work",
    )
    ap.add_argument("--input", default="/input", help="输入目录（缺省 /input）")
    ap.add_argument("--output", default="/app/output", help="产物目录（缺省 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（缺省 /app/work）")
    args = ap.parse_args(argv)

    errors = []
    degradations = []
    manifest, scan_errors = scan_input(args.input)
    errors.extend(scan_errors)

    case_json = None
    case_json_state = "missing"  # missing | bad | loaded
    case_path = os.path.join(args.input, "case.json")
    if not os.path.isfile(case_path):
        # 兜底：在 manifest 中找 case.json
        for m in manifest:
            if os.path.basename(m["path"]) == "case.json":
                case_path = m["path"]
                break
    if case_path and os.path.isfile(case_path):
        case_json, err = load_json(case_path)
        if err is not None:
            errors.append("case_json:%s" % err)
            degradations.append("case_json_unreadable")
            case_json_state = "bad"
        else:
            case_json_state = "loaded"
    else:
        errors.append("case_json_missing")
        degradations.append("case_json_missing")

    # 判断状态与契约字段
    if case_json_state == "missing":
        status = STATUS_INPUT_ERROR if not manifest else STATUS_INSUFFICIENT
        fields = list(DEFAULT_CONTRACT)
    elif case_json_state == "bad":
        status = STATUS_INPUT_ERROR
        fields = list(DEFAULT_CONTRACT)
    else:  # loaded
        if not isinstance(case_json, dict):
            status = STATUS_INPUT_ERROR
            degradations.append("case_json_not_object")
            fields = list(DEFAULT_CONTRACT)
        else:
            fields, why = contract_fields(case_json)
            if why == "missing_output_contract":
                degradations.append("output_contract_missing_default_to_answer")
            # 骨架阶段字段尚未填充，诚实标 partial；阶段 2-3 填完后由 Agent 改为 ok
            status = STATUS_PARTIAL if manifest else STATUS_INSUFFICIENT

    result = build_skeleton(case_json, fields, status, errors, degradations, manifest, case_path)

    # 写产物
    made = []
    for target_dir in (args.output, args.work):
        try:
            os.makedirs(target_dir, exist_ok=True)
        except OSError as e:
            degradations.append("mkdir_failed:%s:%s" % (target_dir, e))

    out_path = os.path.join(args.output, "result.json")
    manifest_path = os.path.join(args.work, "manifest.json")
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        made.append(out_path)
    except OSError as e:
        # 写盘失败：降级为最小合法产物
        minimal = {
            "case_id": result["case_id"],
            "status": STATUS_INPUT_ERROR,
            "limitations": ["result_write_failed:%s" % e],
            "change_log": result["change_log"],
        }
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(minimal, f, ensure_ascii=False, indent=2)
            made.append(out_path)
        except OSError:
            pass
        degradations.append("result_write_failed:%s" % e)

    try:
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(
                {"case_json": case_path, "status": status, "fields": fields, "files": manifest},
                f,
                ensure_ascii=False,
                indent=2,
            )
        made.append(manifest_path)
    except OSError as e:
        degradations.append("manifest_write_failed:%s" % e)

    # 结果摘要输出到 stdout（供 Agent 阅读）
    summary = {
        "status": status,
        "case_id": result["case_id"],
        "fields": fields,
        "files_found": [m["rel"] for m in manifest if not m["skipped"]],
        "files_skipped": [m["rel"] for m in manifest if m["skipped"]],
        "errors": errors,
        "degradations": degradations,
        "written": made,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
