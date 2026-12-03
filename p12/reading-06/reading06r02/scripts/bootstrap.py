#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 阶段 0：尽早落盘合法的 result.json 骨架。

扫描 /input，读取 case.json（容错 BOM/坏编码/坏 JSON）与 task.md，
解析 output_contract，写 /app/output/result.json 骨架与 /app/work/manifest.json。
任何中途异常都保证留下最小合法产物，绝不让进程崩溃；脚本确定性运行，无随机成分。

用法：
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
"""
import argparse
import json
import sys
import time
from pathlib import Path

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_READ_BYTES = 2 * 1024 * 1024  # 单文件读取上限 2MB

STATUS_ENUM = ("ok", "partial", "insufficient_evidence", "input_error")
RESERVED_KEYS = (
    "case_id", "status", "sources", "uncertainty", "pending_human",
    "change_log", "errors", "degradations", "limitations", "runtime",
)

MAGIC_CHECKS = (
    ("pdf", b"%PDF-"),
    ("png", b"\x89PNG\r\n\x1a\n"),
    ("jpeg", b"\xff\xd8\xff"),
    ("gif", b"GIF87a"),
    ("gif", b"GIF89a"),
)
CODE_EXTS = {".py", ".sh", ".ipynb", ".r", ".jl", ".m", ".c", ".cpp", ".h",
             ".java", ".js", ".ts"}
TABLE_EXTS = {".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml"}
ARCHIVE_SUFFIXES = (".zip", ".tar", ".gz", ".tgz", ".tar.gz")
TEXT_EXTS = {".md", ".txt", ".tex", ".log", ".bib", ".rst", ".toml", ".cfg",
             ".ini", ".sh"}


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_text(path, max_bytes=MAX_READ_BYTES):
    """读取 UTF-8 文本，容错 BOM 与坏编码；超限返回 (None, 'oversize')。"""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        return None, "unreadable"
    if size > max_bytes:
        return None, "oversize"
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "bad_encoding"


def suffixes_of(path):
    return "".join(Path(path).suffixes).lower()


def detect_kind(path):
    """按魔数/扩展名/可解码性给文件归类，不依赖文件名假设。"""
    p = Path(path)
    suffix = suffixes_of(p)
    if suffix.endswith(ARCHIVE_SUFFIXES):
        return "archive"
    if suffix in CODE_EXTS:
        return "code"
    if suffix in TABLE_EXTS:
        return "table"
    try:
        head = p.read_bytes()[:16]
    except OSError:
        return "unreadable"
    for kind, magic in MAGIC_CHECKS:
        if head.startswith(magic):
            return kind
    if suffix in TEXT_EXTS:
        return "text"
    if b"\x00" not in head:
        try:
            head.decode("utf-8")
            return "text"
        except UnicodeDecodeError:
            pass
    return "binary"


def discover(input_dir):
    """确定性递归扫描，按相对路径排序；超限文件标记 skipped。"""
    root = Path(input_dir)
    if not root.exists():
        return []
    files = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            size = -1
        rel = p.relative_to(root).as_posix()
        kind = detect_kind(p) if size >= 0 else "unreadable"
        entry = {"path": rel, "size": size, "kind": kind}
        if size > MAX_READ_BYTES:
            entry["skipped"] = "oversize"
        files.append(entry)
    return files


def default_for_type(t):
    t = str(t).lower()
    if t in ("list", "array"):
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def contract_from(case):
    """从 output_contract 解析契约字段，缺省为 ['answer']；未知键原样保留。"""
    if not isinstance(case, dict):
        return {"answer": None}
    oc = case.get("output_contract")
    if oc is None:
        return {"answer": None}
    if isinstance(oc, dict):
        fields = {}
        for k, v in oc.items():
            if isinstance(v, dict) and "type" in v:
                fields[str(k)] = default_for_type(v["type"])
            elif isinstance(v, str):
                fields[str(k)] = default_for_type(v)
            else:
                fields[str(k)] = None
        return fields
    if isinstance(oc, list):
        fields = {}
        for item in oc:
            if isinstance(item, str):
                fields[item] = None
            elif isinstance(item, dict):
                if "name" in item:
                    fields[str(item["name"])] = default_for_type(item.get("type"))
                else:
                    for k, v in item.items():
                        fields[str(k)] = default_for_type(v) if isinstance(v, str) else None
            else:
                fields[str(item)] = None
        return fields
    return {"answer": None}


def build_skeleton(args):
    out = Path(args.output)
    work = Path(args.work)
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    t0 = now_iso()
    errors, degradations, limitations = [], [], []

    # 1) 读取 case.json（容错）
    case = {}
    case_status = "ok"
    case_path = Path(args.input) / "case.json"
    if not case_path.exists():
        case_status = "missing"
        errors.append("missing_case_json")
    else:
        text, enc_err = read_text(case_path)
        if text is None:
            case_status = "oversize"
            degradations.append("case_json_oversize")
        elif enc_err:
            case_status = "bad_encoding"
            degradations.append("case_json_" + enc_err)
        else:
            try:
                case = json.loads(text)
                if not isinstance(case, dict):
                    raise ValueError("case.json 顶层不是对象")
            except (ValueError, json.JSONDecodeError) as exc:
                case_status = "bad_json"
                errors.append("bad_case_json:" + type(exc).__name__)

    case_id = str(case.get("case_id") or case.get("id") or "").strip() or "unknown"

    # 2) 读取 task.md（可选）
    task_path = Path(args.input) / "task.md"
    if task_path.exists():
        _, enc_err = read_text(task_path)
        if enc_err:
            degradations.append("task_md_" + enc_err)
    else:
        degradations.append("missing_task_md")

    # 3) 确定性扫描输入文件
    files = discover(args.input)

    # 4) 决定初始状态（诚实标注，骨架默认 partial）
    material_files = [f for f in files
                      if f["path"] not in ("case.json", "task.md")]
    if case_status in ("missing", "bad_json", "oversize", "bad_encoding"):
        status = "input_error"
        limitations.append("case_json:" + case_status)
    elif not material_files:
        status = "insufficient_evidence"
        limitations.append("no_material_files" if files else "empty_input")
    else:
        status = "partial"

    contract = contract_from(case)
    collisions = [k for k in contract if k in RESERVED_KEYS]
    if collisions:
        degradations.append("contract_reserved_collision:" + ",".join(sorted(collisions)))

    # 5) 组装骨架（契约字段先写，保留键后覆盖，保证保留键永远存在）
    result = {}
    for k, v in contract.items():
        result[k] = v
    result["case_id"] = case_id
    result["status"] = status
    result["sources"] = []
    result["uncertainty"] = {"not_reported": [], "conflicts": [], "low_confidence": []}
    result["pending_human"] = []
    result["change_log"] = [{
        "at": t0,
        "action": "bootstrap_skeleton",
        "detail": "case_json=%s; files=%d; contract_fields=%s" % (
            case_status, len(files), ",".join(sorted(contract.keys())) or "-",
        ),
    }]
    result["errors"] = errors
    result["degradations"] = degradations
    result["limitations"] = limitations
    result["runtime"] = {
        "budget_seconds": 900,
        "budget_requests": 64,
        "tokens_per_response": 16384,
        "started_at": t0,
    }

    # 6) 落盘（result.json 骨架 + manifest.json）
    (out / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "case_id": case_id,
        "case_status": case_status,
        "contract_fields": sorted(contract.keys()),
        "files": files,
        "created_at": t0,
    }
    (work / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return status


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="阶段0：扫描输入并尽早落盘 result.json 骨架")
    ap.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 /input）")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="产物目录（默认 /app/output）")
    ap.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 /app/work）")
    args = ap.parse_args(argv)
    try:
        status = build_skeleton(args)
    except Exception as exc:  # 兜底：绝不留下空产物
        t = now_iso()
        minimal = {
            "case_id": "unknown",
            "status": "input_error",
            "sources": [],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "pending_human": [],
            "change_log": [{"at": t, "action": "bootstrap_fallback",
                            "detail": type(exc).__name__}],
            "errors": ["bootstrap_crash:" + type(exc).__name__],
            "degradations": [],
            "limitations": ["bootstrap_crash"],
        }
        Path(args.output).mkdir(parents=True, exist_ok=True)
        (Path(args.output) / "result.json").write_text(
            json.dumps(minimal, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("fallback skeleton written:", type(exc).__name__, file=sys.stderr)
        return 2
    print("bootstrap ok: status=%s, case_id=%s" % (status, case_id_of(args)))
    return 0


def case_id_of(args):
    try:
        case = json.loads((Path(args.input) / "case.json").read_text(
            encoding="utf-8-sig"))
        return str(case.get("case_id") or case.get("id") or "unknown")
    except Exception:
        return "unknown"


if __name__ == "__main__":
    sys.exit(main())
