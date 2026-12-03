#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py — 阶段 0：输入发现、契约解析、result.json 骨架与 manifest 落盘。

本脚本只做诚实骨架与降级记录，绝不产生任何科学数据或推断结论。
仅依赖 Python 标准库，重复运行结果一致（无随机成分）。

用法：
    python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
    python3 -B scripts/bootstrap.py sortblocks --blocks BLOCKS.jsonl --output ORDERED.jsonl
    python3 -B scripts/bootstrap.py --help

退出码约定：正常完成恒为 0；绝不因输入缺失或坏 JSON 而崩溃，而是降级为合法骨架。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

SCHEMA_VERSION = "1.0.0"
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录
DEFAULT_CONTRACT = {"answer": None}

# result.json 保留键，output_contract 同名键不覆盖这些字段。
RESERVED_KEYS = {
    "case_id", "status", "artifacts", "sources", "evidence_map",
    "uncertainty", "pending_human", "limitations", "errors",
    "degradations", "change_log", "runtime",
}

LOCATOR_KINDS = {
    "text": "p{page}.col{col}.b{block}",
    "table": "p{page}.t{row}.{col}",
    "figure": "p{page}.f{n}",
    "formula": "p{page}.eq{n}",
    "code": "{file}:{line}",
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text_robust(path: str) -> tuple[str, str]:
    """读取文本，容错 BOM/坏编码。返回 (text, encoding)。"""
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def load_json_robust(path: str) -> tuple[object | None, str | None]:
    """读取 JSON，容错 BOM/坏 JSON。返回 (obj, error)。"""
    try:
        text, _ = read_text_robust(path)
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def sniff_type(path: str) -> str:
    """按魔数识别文件类型（不依据扩展名/标签）。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "unreadable"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"GIF8"):
        return "gif"
    if head.startswith(b"PK\x03\x04"):
        return "archive"
    if head.startswith(b"\x7fELF"):
        return "binary"
    return "text_or_other"


def discover_inputs(input_dir: str) -> tuple[list[dict], list[dict]]:
    """扫描输入目录。返回 (files, skipped)。"""
    files: list[dict] = []
    skipped: list[dict] = []
    if not os.path.isdir(input_dir):
        return files, [{"path": input_dir, "reason": "input_dir_missing"}]
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            rel = os.path.relpath(path, input_dir)
            if size > MAX_FILE_BYTES:
                skipped.append({"path": rel, "size": size, "reason": "oversize_gt_2MB"})
                continue
            ftype = sniff_type(path)
            entry = {"path": rel, "abs": path, "size": size, "type": ftype}
            textish = name.lower().endswith((".json", ".md", ".txt", ".yaml", ".yml", ".csv", ".py", ".log", ".sh"))
            if ftype == "text_or_other" or textish:
                try:
                    _text, enc = read_text_robust(path)
                    entry["encoding"] = enc
                    entry["readable_text"] = True
                except OSError:
                    entry["readable_text"] = False
            files.append(entry)
    return files, skipped


def find_named(files: list[dict], name: str) -> str | None:
    """按文件名（忽略大小写）查找，优先根目录直挂，其次任意深度。"""
    exact = [f for f in files if os.path.basename(f["path"]).lower() == name.lower()]
    if not exact:
        return None
    exact.sort(key=lambda f: (f["path"].count(os.sep), f["path"]))
    return exact[0]["abs"]


def extract_contract(case: dict) -> tuple[dict, bool]:
    """从 case.json 提取 output_contract。返回 (contract, defaults_used)。"""
    oc = case.get("output_contract")
    if isinstance(oc, dict):
        return dict(oc), False
    if isinstance(oc, list):
        return {str(k): None for k in oc}, False
    if isinstance(oc, str) and oc:
        return {oc: None}, False
    return dict(DEFAULT_CONTRACT), True


def build_skeleton(case_id: str, contract: dict, status: str, *, output_dir: str,
                   started_at: str | None = None,
                   errors: list | None = None,
                   degradations: list | None = None,
                   limitations: list | None = None,
                   not_reported: list | None = None) -> dict:
    """构建 result.json 骨架。契约字段原样回填（缺值 null，未知键不删）。"""
    started = started_at or utcnow()
    result: dict = {
        "case_id": case_id,
        "status": status,
        "artifacts": {
            "result_json": os.path.join(output_dir, "result.json"),
            "report_md": None,
            "full_text_md": None,
            "structure_json": None,
        },
        "sources": [],
        "evidence_map": {},
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "limitations": limitations if limitations is not None else [],
        "errors": errors if errors is not None else [],
        "degradations": degradations if degradations is not None else [],
        "change_log": [{"ts": started, "phase": "0_skeleton", "action": "bootstrap wrote honest skeleton"}],
        "runtime": {"schema_version": SCHEMA_VERSION, "started_at": started, "ended_at": None},
    }
    for key, default in contract.items():
        if key in RESERVED_KEYS:
            result["degradations"].append({"field": key, "reason": "contract_key_collides_with_reserved_key"})
            continue
        result[key] = default
    if not_reported:
        result["uncertainty"]["not_reported"].extend(not_reported)
    return result


def atomic_write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_json(path: str, obj: object) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def run_bootstrap(input_dir: str, output_dir: str, work_dir: str) -> int:
    """执行阶段 0，返回退出码（恒 0，除非参数本身非法）。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    started = utcnow()

    files, skipped = discover_inputs(input_dir)
    errors: list = []
    degradations: list = []
    limitations: list = []
    not_reported: list = []
    for s in skipped:
        degradations.append({"item": s["path"], "reason": s["reason"]})

    case_path = find_named(files, "case.json")
    task_path = find_named(files, "task.md")

    case = None
    case_error = None
    if case_path is None:
        errors.append({"item": "case.json", "reason": "missing"})
    else:
        case, case_error = load_json_robust(case_path)
        if case_error is not None:
            errors.append({"item": "case.json", "reason": "invalid_json", "detail": case_error})
        elif not isinstance(case, dict):
            errors.append({"item": "case.json", "reason": "not_a_json_object"})
            case = None

    contract, defaults_used = extract_contract(case) if isinstance(case, dict) else (dict(DEFAULT_CONTRACT), True)
    if defaults_used:
        degradations.append({"item": "output_contract", "reason": "missing_or_unrecognized", "fallback": list(DEFAULT_CONTRACT)})

    case_id = "unknown"
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("challenge_id") or "unknown"
        if not isinstance(case_id, str):
            case_id = str(case_id)
    if case_id == "unknown" and case_path:
        case_id = os.path.splitext(os.path.basename(case_path))[0]

    material_files = [
        f for f in files
        if os.path.basename(f["path"]).lower() not in ("case.json", "task.md", "manifest.json", "result.json")
    ]

    if not files and not skipped:
        status = "insufficient_evidence"
        not_reported.append({"item": "input", "reason": "input_directory_empty"})
    elif case_path is None or case_error is not None:
        status = "input_error"
    elif not material_files:
        status = "insufficient_evidence"
        not_reported.append({"item": "scientific_material", "reason": "no_material_beyond_case_and_task"})
    else:
        status = "partial"

    result = build_skeleton(
        case_id, contract, status, output_dir=output_dir, started_at=started,
        errors=errors, degradations=degradations, limitations=limitations, not_reported=not_reported,
    )

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "created_at": started,
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "files": files,
        "skipped": skipped,
        "case": {
            "case_id": case_id,
            "case_path": case_path,
            "task_path": task_path,
            "contract_fields": list(contract.keys()),
            "contract_defaults_used": defaults_used,
        },
        "degradations": degradations,
        "errors": errors,
    }

    write_json(os.path.join(work_dir, "manifest.json"), manifest)
    write_json(os.path.join(output_dir, "result.json"), result)

    summary = {
        "case_id": case_id,
        "status": status,
        "files_found": len(files),
        "material_files": len(material_files),
        "skipped": len(skipped),
        "errors": len(errors),
        "contract_fields": len(contract),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# sortblocks：确定性多栏阅读顺序启发式（无随机成分，结果可复现）。
# ---------------------------------------------------------------------------

def _column_clusters(items: list[dict], gap_pt: float = 120.0) -> list[list[dict]]:
    """按 x 中心聚类分栏，间隙超过 gap_pt 视为新栏。"""
    if not items:
        return []
    centers = sorted({round((float(b["x0"]) + float(b["x1"])) / 2.0, 1) for b in items})
    clusters: list[list[float]] = [[centers[0]]]
    for c in centers[1:]:
        if c - clusters[-1][-1] > gap_pt:
            clusters.append([c])
        else:
            clusters[-1].append(c)
    ranges: dict[float, int] = {}
    for idx, cl in enumerate(clusters):
        for c in cl:
            ranges[c] = idx
    grouped: list[list[dict]] = [[] for _ in clusters]
    for b in items:
        c = round((float(b["x0"]) + float(b["x1"])) / 2.0, 1)
        grouped[ranges.get(c, 0)].append(b)
    return [g for g in grouped if g]


def sort_blocks(blocks: list[dict]) -> list[dict]:
    """对 {page,x0,top,x1,bottom,text} 块做确定性阅读顺序排序。

    规则：按 page 升序；每页内先分栏（左栏优先），栏内按 top 升序、同 top 按 x0 升序。
    输出为追加了 locator 字段的新列表，不改动输入。
    """
    out: list[dict] = []
    pages = sorted({int(b.get("page", 1)) for b in blocks})
    for page in pages:
        page_items = [dict(b) for b in blocks if int(b.get("page", 1)) == page]
        cols = _column_clusters(page_items)
        cols.sort(key=lambda g: min(float(b["x0"]) for b in g))
        for ci, col in enumerate(cols, start=1):
            col.sort(key=lambda b: (round(float(b.get("top", 0.0)), 1), float(b.get("x0", 0.0))))
            for bi, b in enumerate(col, start=1):
                b["locator"] = f"p{page}.col{ci}.b{bi}"
                b["column"] = ci
                out.append(b)
    return out


def run_sortblocks(blocks_path: str, output_path: str) -> int:
    if not os.path.isfile(blocks_path):
        print(f"blocks file missing: {blocks_path}", file=sys.stderr)
        return 2
    try:
        with open(blocks_path, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    except UnicodeDecodeError:
        with open(blocks_path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    try:
        blocks = json.loads(text)
    except json.JSONDecodeError:
        blocks = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not isinstance(blocks, list):
        print("blocks must be a JSON array or JSONL", file=sys.stderr)
        return 2
    ordered = sort_blocks(blocks)
    atomic_write_text(output_path, "\n".join(json.dumps(b, ensure_ascii=False) for b in ordered) + "\n")
    print(f"ordered {len(ordered)} blocks -> {output_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bootstrap.py", description="phase-0 skeleton + input discovery")
    parser.add_argument("--input", default="/input", help="input dir (default /input)")
    parser.add_argument("--output", default="/app/output", help="output dir (default /app/output)")
    parser.add_argument("--work", default="/app/work", help="work dir (default /app/work)")
    sub = parser.add_subparsers(dest="cmd")

    p_sort = sub.add_parser("sortblocks", help="deterministic multi-column reading-order sort")
    p_sort.add_argument("--blocks", required=True, help="JSON array or JSONL of blocks")
    p_sort.add_argument("--output", required=True, help="output JSONL path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "sortblocks":
        return run_sortblocks(args.blocks, args.output)
    return run_bootstrap(args.input, args.output, args.work)


if __name__ == "__main__":
    raise SystemExit(main())
