#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 阶段 0：发现输入、写 manifest、落盘 result.json 骨架。

设计目标（本版重点：降级与不确定性显式化）：
- 任何异常都不留空产物：即使输入为空、JSON 损坏、目录缺失，也写出合法 result.json。
- output_contract 字段原样保留、未知键不改名不删除；未填一律置 null（诚实标注待填）。
- 文件按魔数识别，不信任文件名；单文件 >2MB 跳过并记入 limitations.skipped_files。
- 确定性：无随机成分，重复运行结果一致。

仅依赖 Python 标准库。
用法：
  python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB 上限

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
ALLOWED_STATUS = {STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR}

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG"
JPEG_MAGIC = b"\xff\xd8\xff"

# 骨架的保留键，其余顶层键视为 output_contract 字段
RESERVED_KEYS = {
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "limitations", "change_log", "runtime", "errors",
}

TEXT_EXT = {".md", ".markdown", ".txt", ".tex", ".csv", ".tsv",
            ".html", ".xml", ".yaml", ".yml", ".rst", ".bib"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def read_magic(path, n=8):
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def sniff_kind(path):
    """按魔数优先、扩展名次之、UTF-8 可解码性兜底，识别文件类别。"""
    magic = read_magic(path, 8)
    if magic.startswith(PDF_MAGIC):
        return "pdf"
    if magic.startswith(PNG_MAGIC):
        return "image_png"
    if magic.startswith(JPEG_MAGIC):
        return "image_jpeg"
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in {".json", ".jsonl"}:
        return "json"
    if ext in TEXT_EXT:
        return "text"
    # 兜底：能按 UTF-8 解码的前 4KB 视为文本
    try:
        with open(path, "rb") as f:
            f.read(4096).decode("utf-8")
        return "text"
    except (UnicodeDecodeError, OSError):
        return "binary"


def read_text(path):
    """容错读取：优先 utf-8-sig（吞 BOM），失败退回 latin-1（永不抛错）。"""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, OSError):
            continue
    return None


def parse_json(path):
    """解析 JSON；返回 (data_or_None, error_or_None)。坏 JSON 显式降级。"""
    text = read_text(path)
    if text is None:
        return None, "unreadable_file"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json: %s" % exc
    except Exception as exc:  # noqa: BLE001
        return None, "parse_error: %s" % exc


def extract_contract_fields(case_data):
    """从 output_contract 提取字段名，兼容 dict / list[str] / list[dict] / str 四种形态。"""
    if not isinstance(case_data, dict):
        return []
    oc = case_data.get("output_contract")
    if isinstance(oc, dict):
        return list(oc.keys())
    if isinstance(oc, list):
        out = []
        for item in oc:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                out.extend(item.keys())
        return out
    if isinstance(oc, str) and oc.strip():
        return [oc.strip()]
    return ["answer"]  # 缺省契约字段


def scan_input(input_root):
    """递归发现输入文件；返回 (files, scan_error)。"""
    files = []
    root = Path(input_root)
    if not root.exists():
        return files, "input_missing: %s" % input_root
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        skipped = "too_large" if size > MAX_FILE_BYTES else None
        files.append({
            "path": str(p),
            "relpath": str(p.relative_to(root)),
            "kind": sniff_kind(p),
            "size_bytes": size,
            "skipped": skipped,
        })
    return files, None


def identify_roles(files):
    """识别 case.json 与 task.md，其余为科研材料。不假设固定键名。"""
    case_file = None
    task_file = None
    # 第一轮：按常见文件名
    for f in files:
        if f.get("skipped"):
            continue
        base = os.path.basename(f["relpath"]).lower()
        if case_file is None and base == "case.json":
            case_file = f
        elif task_file is None and (base == "task.md" or (base.endswith((".md", ".txt")) and "task" in base)):
            task_file = f
    # 第二轮：case 兜底 —— 第一个含 case_id/output_contract 的 JSON
    if case_file is None:
        for f in files:
            if f.get("skipped") or f["kind"] != "json":
                continue
            data, _ = parse_json(Path(f["path"]))
            if isinstance(data, dict) and ("case_id" in data or "output_contract" in data):
                case_file = f
                break
    # task 兜底 —— 第一个 markdown
    if task_file is None:
        for f in files:
            if f.get("skipped") or f["kind"] != "text":
                continue
            if f["relpath"].lower().endswith(".md"):
                task_file = f
                break
    materials = [f for f in files if f is not case_file and f is not task_file and not f.get("skipped")]
    return case_file, task_file, materials


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def contract_field_names(result):
    """顶层除保留键外的键即 output_contract 字段。"""
    return [k for k in result if k not in RESERVED_KEYS]


def build_report_summary(result, files, case_id):
    lines = [
        "# 解析报告（阶段 0 骨架）",
        "",
        "- case_id：`%s`" % case_id,
        "- status：`%s`" % result["status"],
        "",
        "## 发现的输入文件",
        "",
    ]
    if files:
        for f in files:
            note = "（跳过：%s）" % f["skipped"] if f.get("skipped") else ""
            lines.append("- `%s` — %s，%dB%s" % (f["relpath"], f["kind"], f["size_bytes"], note))
    else:
        lines.append("- （无）")
    lines += ["", "## output_contract 字段", ""]
    fields = contract_field_names(result)
    if fields:
        for name in fields:
            lines.append("- `%s`" % name)
    else:
        lines.append("- （未提供 output_contract，缺省字段 `answer`）")
    lines += [
        "",
        "> 本文件为阶段 0 骨架，阶段 2 将增量填入字段值与逐字证据。",
    ]
    return "\n".join(lines) + "\n"


def build_skeleton(args):
    output = Path(args.output)
    work = Path(args.work)
    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    started = now_iso()
    files, scan_error = scan_input(args.input)
    case_file, task_file, materials = identify_roles(files)

    case_data = None
    case_error = None
    case_id = None
    contract_fields = ["answer"]

    if case_file is not None:
        case_data, case_error = parse_json(Path(case_file["path"]))
        if case_data is not None:
            case_id = case_data.get("case_id")
            got = extract_contract_fields(case_data)
            if got:
                contract_fields = got
    else:
        case_error = "missing_case_json"

    status = STATUS_PARTIAL
    limitations = {}
    errors = []

    if scan_error:
        status = STATUS_INSUFFICIENT
        limitations["input_missing"] = {"detected": True, "detail": scan_error}
        errors.append(scan_error)
    if case_error:
        status = STATUS_INPUT_ERROR
        if case_error == "missing_case_json":
            limitations["missing_case_json"] = {"detected": True, "detail": case_error}
        else:
            limitations["bad_json"] = {"detected": True, "detail": case_error}
        errors.append(case_error)
    if not materials and status != STATUS_INPUT_ERROR:
        status = STATUS_INSUFFICIENT
        limitations["no_materials"] = {"detected": True,
                                       "detail": "未发现可解析的 PDF/图片/文本材料"}
    for f in files:
        if f.get("skipped") == "too_large":
            limitations.setdefault("skipped_files", {"detected": True, "items": []})
            limitations["skipped_files"]["items"].append(f["relpath"])

    # 先写契约字段，再写保留键：即使契约字段与保留键同名，保留键也优先，
    # 保证 result.json 始终有合法的 case_id/status。
    result = {}
    for name in contract_fields:
        result[name] = None
    result["case_id"] = case_id
    result["status"] = status
    result.update({
        "sources": [],
        "uncertainty": {
            "not_reported": [], "conflicts": [], "low_confidence": [],
            "extraction_failed": [],
        },
        "pending_human": [],
        "limitations": limitations,
        "change_log": [{
            "time": started, "stage": "bootstrap", "event": "skeleton written",
            "status": status,
        }],
        "runtime": {
            "started_at": started, "stage": "bootstrap",
            "case_file": case_file["relpath"] if case_file else None,
            "task_file": task_file["relpath"] if task_file else None,
        },
        "errors": errors,
    })

    manifest = {
        "scanned_at": started,
        "input_root": str(args.input),
        "case_file": case_file["relpath"] if case_file else None,
        "task_file": task_file["relpath"] if task_file else None,
        "materials": materials,
        "all_files": files,
        "contract_fields": contract_fields,
    }

    write_json(work / "manifest.json", manifest)
    write_json(output / "result.json", result)

    report_path = output / "report.md"
    if not report_path.exists():
        report_path.write_text(build_report_summary(result, files, case_id), encoding="utf-8")

    print_summary(result, files, materials, case_file, task_file)
    return result


def print_summary(result, files, materials, case_file, task_file):
    summary = {
        "case_id": result["case_id"],
        "status": result["status"],
        "contract_fields": contract_field_names(result),
        "n_files": len(files),
        "n_materials": len(materials),
        "case_file": case_file["relpath"] if case_file else None,
        "task_file": task_file["relpath"] if task_file else None,
        "material_relpaths": [m["relpath"] for m in materials],
        "limitations": result["limitations"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="阶段 0：扫描输入目录，写 result.json 骨架与 manifest.json。")
    ap.add_argument("--input", default=DEFAULT_INPUT)
    ap.add_argument("--output", default=DEFAULT_OUTPUT)
    ap.add_argument("--work", default=DEFAULT_WORK)
    args = ap.parse_args(argv)
    try:
        build_skeleton(args)
        return 0
    except Exception as exc:  # noqa: BLE001  # 灾难性兜底：仍尝试写最小合法产物
        try:
            out = Path(args.output)
            out.mkdir(parents=True, exist_ok=True)
            minimal = {
                "case_id": None, "status": STATUS_INPUT_ERROR,
                "sources": [],
                "uncertainty": {"not_reported": [], "conflicts": [],
                                "low_confidence": [], "extraction_failed": []},
                "pending_human": [],
                "limitations": {"internal_error": {"detected": True, "detail": repr(exc)}},
                "change_log": [{"time": now_iso(), "stage": "bootstrap",
                                "event": "minimal_fallback", "status": STATUS_INPUT_ERROR}],
            }
            write_json(out / "result.json", minimal)
        except Exception:  # noqa: BLE001
            pass
        print("bootstrap error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
