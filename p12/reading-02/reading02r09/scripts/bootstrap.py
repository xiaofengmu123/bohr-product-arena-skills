#!/usr/bin/env python3
"""bootstrap.py -- 阶段0：扫描输入、解析契约、落盘 result.json 骨架与 manifest。

纯标准库、确定性输出。目标：在前 3 分钟内先落盘一版合法 partial 结果，
之后所有分析只做增量改进；任何中途异常都不会留下空产物。

用法：
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.0.0"
TEXT_LIMIT = 2 * 1024 * 1024        # 文本/JSON 单文件上限
BINARY_LIMIT = 50 * 1024 * 1024     # 图片/PDF 单文件上限
PDF_MAGIC = b"%PDF-"
IMAGE_MAGIC = {
    b"\x89PNG\r\n\x1a\n": "png",
    b"\xff\xd8\xff": "jpeg",
    b"GIF87a": "gif",
    b"GIF89a": "gif",
    b"BM": "bmp",
}
STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
RESERVED = {
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "limitations", "errors", "runtime", "artifacts",
}


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log_entry(event, status=None):
    entry = {"time": utcnow(), "event": event}
    if status is not None:
        entry["status"] = status
    return entry


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def sniff_kind(data):
    if data.startswith(PDF_MAGIC):
        return "pdf"
    for magic, kind in IMAGE_MAGIC.items():
        if data.startswith(magic):
            return kind
    return None


def load_json(path):
    """容错读取 JSON：BOM、坏编码、坏 JSON 均降级为 (None, error)。"""
    raw = read_bytes(path)
    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return None, "bad_encoding"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json:line%d:%s" % (exc.lineno, exc.msg)


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        return ""


def discover(input_dir):
    root = Path(input_dir)
    manifest = {
        "case_json": None,
        "case_data": None,
        "task_md": None,
        "task_text": "",
        "files": [],
        "materials": {"image": [], "pdf": [], "table_text": [], "other": []},
    }
    errors = []
    if not root.is_dir():
        errors.append("input_missing:%s" % root)
        return manifest, errors
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        try:
            size = p.stat().st_size
        except OSError as exc:
            errors.append("stat:%s:%s" % (p.name, exc))
            continue
        rel = p.relative_to(root).as_posix()
        name = p.name.lower()
        if name == "case.json":
            manifest["case_json"] = rel
            if size > TEXT_LIMIT:
                errors.append("oversize_case_json:%d" % size)
                continue
            manifest["case_data"], err = load_json(p)
            if err:
                errors.append("case_json:%s" % err)
            continue
        if name == "task.md":
            manifest["task_md"] = rel
            if size <= TEXT_LIMIT:
                manifest["task_text"] = read_text(p)
            else:
                errors.append("oversize_task_md:%d" % size)
            continue
        if size > BINARY_LIMIT:
            errors.append("oversize:%s:%d" % (rel, size))
            continue
        head = read_bytes(p)[:16]
        kind = sniff_kind(head)
        entry = {"path": rel, "size": size, "kind": kind or "other"}
        manifest["files"].append(entry)
        if kind == "pdf":
            manifest["materials"]["pdf"].append(entry)
        elif kind in ("png", "jpeg", "gif", "bmp"):
            manifest["materials"]["image"].append(entry)
        else:
            manifest["materials"]["other"].append(entry)
            if size <= TEXT_LIMIT:
                txt = read_text(p)
                if txt.strip():
                    entry["preview"] = txt[:2000]
                    manifest["materials"]["table_text"].append(entry)
    return manifest, errors


def resolve_contract(case_data):
    if isinstance(case_data, dict) and isinstance(case_data.get("output_contract"), dict):
        return case_data["output_contract"]
    if isinstance(case_data, dict) and case_data.get("output_contract"):
        # 非对象契约：保留原样作为 answer 的占位说明，不构造字段
        return {"answer": None}
    return {"answer": None}


def null_like(value):
    """镜像契约形状：dict 保留键名、list 给 []、叶子给 null。"""
    if isinstance(value, dict):
        return {k: null_like(v) for k, v in value.items()}
    if isinstance(value, list):
        return []
    return None


def merge_contract(result, contract):
    collision = [k for k in contract if k in RESERVED]
    if collision:
        result["contract"] = null_like(contract)
    else:
        for k, v in contract.items():
            result[k] = null_like(v)
    return result


def case_id_of(manifest):
    data = manifest.get("case_data")
    if isinstance(data, dict):
        for key in ("case_id", "id"):
            if data.get(key):
                return str(data[key])
    return str(manifest.get("case_json") or "unknown")


def resolve_status(manifest, errors):
    if manifest.get("case_json") is None:
        return "input_error"
    if any(e.startswith("case_json:") for e in errors):
        return "input_error"
    mat = manifest["materials"]
    if not mat["image"] and not mat["pdf"] and not mat["table_text"]:
        return "insufficient_evidence"
    return "partial"


def write_json(obj, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_skeleton(case_id, contract, manifest, errors, status, input_dir):
    result = {
        "case_id": case_id,
        "status": status,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [log_entry("bootstrap:init", status)],
        "limitations": [],
        "errors": list(errors),
        "artifacts": {
            "figure": None,
            "tables": [],
            "series_csv": [],
            "report": None,
        },
        "runtime": {
            "skill": "sci-figure-reading",
            "bootstrap": VERSION,
            "started_at": utcnow(),
            "input_dir": str(input_dir),
            "discovered": {
                "case_json": bool(manifest.get("case_json")),
                "task_md": bool(manifest.get("task_md")),
                "images": len(manifest["materials"]["image"]),
                "pdfs": len(manifest["materials"]["pdf"]),
                "table_text": len(manifest["materials"]["table_text"]),
                "other": len(manifest["materials"]["other"]),
            },
        },
    }
    return merge_contract(result, contract)


def summary(result, manifest):
    lines = [
        "case_id=%s status=%s" % (result.get("case_id"), result.get("status")),
        "discovered: images=%d pdfs=%d table_text=%d" % (
            len(manifest["materials"]["image"]),
            len(manifest["materials"]["pdf"]),
            len(manifest["materials"]["table_text"]),
        ),
    ]
    if result.get("errors"):
        lines.append("errors=%s" % "; ".join(result["errors"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="扫描输入并落盘 result.json 骨架")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args(argv)

    Path(args.output).mkdir(parents=True, exist_ok=True)
    Path(args.work).mkdir(parents=True, exist_ok=True)
    result_path = Path(args.output) / "result.json"
    manifest_path = Path(args.work) / "manifest.json"

    manifest, errors = discover(args.input)
    case_id = case_id_of(manifest)
    contract = resolve_contract(manifest.get("case_data"))
    status = resolve_status(manifest, errors)

    # 已存在 result.json：只做增量补全，不覆盖已填字段
    if result_path.exists():
        existing, err = load_json(result_path)
        if err is None and isinstance(existing, dict):
            result = existing
            result.setdefault("change_log", [])
            result["change_log"].append(log_entry("bootstrap:resume", result.get("status")))
            for k, v in contract.items():
                if k not in RESERVED:
                    result.setdefault(k, null_like(v))
            result.setdefault("sources", [])
            result.setdefault("uncertainty",
                              {"not_reported": [], "conflicts": [], "low_confidence": []})
            result.setdefault("pending_human", [])
            result.setdefault("limitations", [])
            result.setdefault("errors", [])
            write_json(result, result_path)
        else:
            result = build_skeleton(case_id, contract, manifest, errors, status, args.input)
            write_json(result, result_path)
    else:
        result = build_skeleton(case_id, contract, manifest, errors, status, args.input)
        write_json(result, result_path)

    write_json({
        "case_id": case_id,
        "status": status,
        "contract": contract,
        "errors": errors,
        "files": manifest["files"],
        "materials": manifest["materials"],
        "task_md": manifest.get("task_md"),
        "task_preview": manifest.get("task_text", "")[:2000],
    }, manifest_path)

    print(summary(result, manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
